"""The simulator: deterministic, healthy by default, and every fault leaves a clear,
recoverable mark in the right departments' data. No database needed."""
from __future__ import annotations

import pytest

from sim import config as C
from sim.causal_map import EDGES, NODES, reaches
from sim.engine import TABLE_COLUMNS, run
from sim.faults import FAULTS

SEED, DAYS, FAULT_DAY = 11, 60, 35
AFTER = (FAULT_DAY + 5, DAYS)          # window where the fault's effect has built up
HURT = 0.9    # a fault must cut profit by 10%+; healthy daily noise is about +/-8%,
              # so over 15+ days a 10% drop is far outside luck (see test_incident.py)


def mean(kpis, key, start, end):
    rows = kpis[start:end]
    return sum(r[key] for r in rows) / len(rows)


def make(fault_type, split="train", fix_day=None, variant=0):
    cls = FAULTS[fault_type]
    return cls(start_day=FAULT_DAY, fix_day=fix_day, **cls.variants(split)[variant])


@pytest.fixture(scope="module")
def baseline():
    return run(SEED, DAYS)


@pytest.fixture(scope="module")
def faulted():
    return {t: run(SEED, DAYS, make(t)) for t in FAULTS}


# ---------------------------------------------------------------- determinism and health
def test_same_seed_gives_identical_company():
    a, b = run(5, 30), run(5, 30)
    assert a.tables == b.tables and a.kpis == b.kpis


def test_different_seeds_differ():
    assert run(5, 30).kpis != run(6, 30).kpis


def test_baseline_is_healthy_and_stable(baseline):
    k = baseline.kpis
    assert mean(k, "profit", 0, DAYS) > 5000
    first, second = mean(k, "revenue", 0, DAYS // 2), mean(k, "revenue", DAYS // 2, DAYS)
    assert abs(second / first - 1) < 0.10
    assert sum(r["refunds"] for r in k) == 0
    assert mean(k, "orders_cancelled", 0, DAYS) / mean(k, "orders_placed", 0, DAYS) < 0.05


def test_rows_match_table_columns(baseline):
    for table, columns in TABLE_COLUMNS.items():
        assert baseline.tables[table], f"{table} is empty"
        assert all(len(row) == len(columns) for row in baseline.tables[table]), table


# ---------------------------------------------------------------- every fault
@pytest.mark.parametrize("fault_type", list(FAULTS))
def test_fault_does_not_change_the_past(baseline, faulted, fault_type):
    assert faulted[fault_type].kpis[:FAULT_DAY] == baseline.kpis[:FAULT_DAY]


@pytest.mark.parametrize("fault_type", list(FAULTS))
def test_fault_hurts_profit(baseline, faulted, fault_type):
    healthy = mean(baseline.kpis, "profit", *AFTER)
    broken = mean(faulted[fault_type].kpis, "profit", *AFTER)
    assert broken < HURT * healthy, f"{fault_type}: profit {healthy:.0f} -> {broken:.0f}"


@pytest.mark.parametrize("fault_type", list(FAULTS))
@pytest.mark.parametrize("split", ["train", "test"])
def test_every_variant_hurts_profit(baseline, fault_type, split):
    healthy = mean(baseline.kpis, "profit", *AFTER)
    for i, _ in enumerate(FAULTS[fault_type].variants(split)):
        broken = mean(run(SEED, DAYS, make(fault_type, split, variant=i)).kpis, "profit", *AFTER)
        assert broken < HURT * healthy, f"{fault_type} {split} variant {i}"


@pytest.mark.parametrize("fault_type", list(FAULTS))
def test_fix_restores_profit(baseline, fault_type):
    fixed = run(SEED, DAYS, make(fault_type, fix_day=FAULT_DAY + 8))
    healthy = mean(baseline.kpis, "profit", DAYS - 7, DAYS)
    assert mean(fixed.kpis, "profit", DAYS - 7, DAYS) > 0.9 * healthy


@pytest.mark.parametrize("fault_type", list(FAULTS))
def test_variant_splits_do_not_overlap(fault_type):
    cls = FAULTS[fault_type]
    train, test = cls.variants("train"), cls.variants("test")
    assert train and test
    assert not [v for v in train if v in test]
    assert all(cls(**v).split() == "train" for v in train)
    assert all(cls(**v).split() == "test" for v in test)


@pytest.mark.parametrize("fault_type", list(FAULTS))
def test_answer_key_is_consistent_with_causal_map(fault_type):
    answer = make(fault_type).answer(SEED, DAYS)
    assert answer["root_node"] in NODES
    assert NODES[answer["root_node"]][0] == answer["root_dept"]
    assert answer["root_dept"] in answer["signal_depts"]
    assert reaches(answer["root_node"], "finance.profit")
    assert fault_type not in answer["scenario_id"]            # scenario ids must not leak the fault


def test_causal_map_edges_use_known_nodes():
    assert all(a in NODES and b in NODES for a, b, _ in EDGES)


# ---------------------------------------------------------------- each fault's signature
def test_campaign_paused_hits_one_region(baseline, faulted):
    fault = make("campaign_paused")
    base, hit = baseline.kpis, faulted["campaign_paused"].kpis
    for region in ("North", "South", "East", "West"):
        before = sum(r["region_orders"][region] for r in base[AFTER[0]:])
        after = sum(r["region_orders"][region] for r in hit[AFTER[0]:])
        if region == fault.region:
            assert after < 0.7 * before
        else:
            assert abs(after / before - 1) < 0.05


def test_pricing_bug_raises_orders_but_cuts_revenue_per_order(baseline, faulted):
    base, hit = baseline.kpis, faulted["pricing_bug"].kpis
    assert mean(hit, "orders_placed", *AFTER) > 1.1 * mean(base, "orders_placed", *AFTER)
    per_order = lambda k: mean(k, "revenue", *AFTER) / mean(k, "orders_placed", *AFTER)
    assert per_order(hit) < 0.85 * per_order(base)


def test_ad_fraud_raises_spend_without_more_orders(baseline, faulted):
    base, hit = baseline.kpis, faulted["ad_fraud"].kpis
    assert mean(hit, "marketing_spend", *AFTER) > 1.25 * mean(base, "marketing_spend", *AFTER)
    assert abs(mean(hit, "orders_placed", *AFTER) / mean(base, "orders_placed", *AFTER) - 1) < 0.03


def test_payment_failure_cancels_orders(baseline, faulted):
    base, hit = baseline.kpis, faulted["payment_failure"].kpis
    assert mean(hit, "orders_cancelled", *AFTER) > 4 * mean(base, "orders_cancelled", *AFTER)
    assert mean(hit, "backlog_units", *AFTER) <= mean(base, "backlog_units", *AFTER) + 5


def test_supplier_delay_empties_stock(faulted):
    fault = make("supplier_delay")
    products = {p for p, prod in C.PRODUCTS.items() if prod.supplier == fault.supplier}
    hit = faulted["supplier_delay"].kpis
    assert any(r["stock"][p] < 3 for r in hit[FAULT_DAY:] for p in products)


def test_staff_quit_builds_backlog(baseline, faulted):
    base, hit = baseline.kpis, faulted["staff_quit"].kpis
    assert mean(hit, "backlog_units", *AFTER) > 200 > mean(base, "backlog_units", *AFTER)
    assert hit[FAULT_DAY]["headcount"] == base[FAULT_DAY]["headcount"] - make("staff_quit").count
