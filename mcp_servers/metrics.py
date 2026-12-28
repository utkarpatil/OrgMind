"""The metric tools every department server shares.

A department describes its data as one or more Sources (a query returning daily cells, the
ways it can be split, and how each metric is computed from cells). build_server() turns
that into an MCP server with the same four aggregate-only tools everywhere:

    overview         what data exists
    find_changes     the clearest changes between two periods, across every metric and split
    compare_periods  one metric, two periods
    daily_series     one metric day by day

"Clear" has one definition for the whole company: well outside day-to-day noise and big
enough to matter. (No `from __future__ import annotations` here: the tool parameter types
are built at run time, so MCP needs the real objects, not strings.)
"""
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence, Tuple

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from mcp_servers.base import (CLEAR_CHANGE_Z, MIN_SPIKE_DAYS, Department, investigation_from, noise_z,
                              pct_change, spike_days)

Cells = List[dict]
MIN_RECORDS = 30               # for per-record metrics: too few records is not evidence
MIN_CHANGE_PCT = 5.0           # smaller moves are not worth an investigator's time
MIN_CHANGE_POINTS = 2.0        # the same, for rates, in percentage points


@dataclass(frozen=True)
class Metric:
    help: str
    node: str                                   # the causal-map node this metric measures
    compute: Callable[[Cells, int], Optional[float]]   # (cells, number of days) -> value
    rate: bool = False                          # a share (0-1): changes also given in points
    min_change_pct: float = MIN_CHANGE_PCT


@dataclass(frozen=True)
class Source:
    cells: Callable[[int, int], Cells]          # (first day, last day) -> rows with "day" + dims
    dims: Tuple[str, ...]                       # ways to split, besides the overall total
    metrics: Dict[str, Metric] = field(default_factory=dict)
    # number of underlying records, for metrics about people or orders; None if not applicable
    n_records: Optional[Callable[[Cells, int], int]] = None
    min_records: int = MIN_RECORDS


def total(column: str) -> Callable[[Cells, int], float]:
    """Per-day average of a summed column."""
    return lambda cells, days: sum(float(c[column]) for c in cells) / max(1, days)


def ratio(top: str, bottom: str) -> Callable[[Cells, int], Optional[float]]:
    def compute(cells: Cells, days: int) -> Optional[float]:
        b = sum(float(c[bottom]) for c in cells)
        return sum(float(c[top]) for c in cells) / b if b else None
    return compute


class Metrics:
    def __init__(self, sources: Sequence[Source]):
        self.sources = list(sources)
        self.by_name: Dict[str, Tuple[Source, Metric]] = {
            name: (s, m) for s in self.sources for name, m in s.metrics.items()}
        self.dims = tuple(dict.fromkeys(d for s in self.sources for d in s.dims))

    @property
    def names(self) -> Tuple[str, ...]:
        return tuple(self.by_name)

    # ------------------------------------------------------------------ calculations
    @staticmethod
    def _segments(cells: Cells, group_by: str) -> Dict[str, Cells]:
        if group_by == "none":
            return {"all": cells}
        out: Dict[str, Cells] = {}
        for c in cells:
            out.setdefault(f"{group_by}={c[group_by]}", []).append(c)
        return out

    @staticmethod
    def _daily(cells: Cells, metric: Metric, start: int, end: int) -> List[Optional[float]]:
        by_day: Dict[int, Cells] = {}
        for c in cells:
            by_day.setdefault(c["day"], []).append(c)
        return [metric.compute(by_day.get(d, []), 1) for d in range(start, end + 1)]

    def _rows(self, source: Source, name: str, group_by: str, base: Cells, cur: Cells,
              b: Tuple[int, int], c: Tuple[int, int]) -> List[dict]:
        metric = source.metrics[name]
        days_b, days_c = b[1] - b[0] + 1, c[1] - c[0] + 1
        seg_b, seg_c = self._segments(base, group_by), self._segments(cur, group_by)
        rows = []
        for seg in sorted(set(seg_b) | set(seg_c)):
            cb, cc = seg_b.get(seg, []), seg_c.get(seg, [])
            before, after = metric.compute(cb, days_b), metric.compute(cc, days_c)
            daily_b, daily_c = self._daily(cb, metric, *b), self._daily(cc, metric, *c)
            z, spikes = noise_z(daily_b, daily_c), spike_days(daily_b, daily_c)
            row: Dict[str, Any] = {
                "segment": seg, "metric": name, "node": metric.node, "baseline": before, "current": after,
                "change_pct": pct_change(before, after), "noise_z": z, "spike_days": spikes,
                "clear_change": (z is not None and abs(z) >= CLEAR_CHANGE_Z) or spikes >= MIN_SPIKE_DAYS}
            if source.n_records:
                row["n_records"] = min(source.n_records(cb, days_b), source.n_records(cc, days_c))
            if metric.rate and before is not None and after is not None:
                row["change_points"] = round((after - before) * 100, 1)   # 2% -> 9% is +7 points
            if before is not None and after is not None and before != after:
                row["direction"] = "up" if after > before else "down"
            rows.append(row)
        return rows

    def _material(self, source: Source, row: dict) -> bool:
        """Real and big enough to matter."""
        if not row["clear_change"] or "direction" not in row:
            return False
        if "n_records" in row and row["n_records"] < source.min_records:
            return False
        metric = source.metrics[row["metric"]]
        if metric.rate:
            return abs(row.get("change_points", 0)) >= MIN_CHANGE_POINTS
        if row["change_pct"] is None:            # started from zero: any clear change matters
            return True
        return abs(row["change_pct"]) >= metric.min_change_pct

    @staticmethod
    def _impact(source: Source, row: dict) -> float:
        """Ranking score. A rate moving from 1% to 3% is +200% but small in practice, so rates
        are scored by points (x3: a 10-point jump ranks like a 30% change)."""
        if source.metrics[row["metric"]].rate:
            return abs(row.get("change_points", 0)) * 3
        return min(abs(row["change_pct"]), 300) if row["change_pct"] is not None else 100

    def compare(self, name: str, group_by: str, b: Tuple[int, int], c: Tuple[int, int]) -> List[dict]:
        source, _ = self.by_name[name]
        rows = self._rows(source, name, group_by, source.cells(*b), source.cells(*c), b, c)
        for r in rows:                           # "clear" always means clear AND big enough
            r["clear_change"] = self._material(source, r)
        return rows

    def changes(self, b: Tuple[int, int], c: Tuple[int, int]) -> List[dict]:
        """Every clear change, most important first."""
        found = []
        for source in self.sources:
            base, cur = source.cells(*b), source.cells(*c)
            for group_by in ("none",) + source.dims:
                for name in source.metrics:
                    for row in self._rows(source, name, group_by, base, cur, b, c):
                        if self._material(source, row):
                            found.append((self._impact(source, row), row))
        found.sort(key=lambda t: -t[0])
        return [row for _, row in found]


def check_window(start: int, end: int) -> None:
    if start > end:
        raise ToolError(f"start day {start} is after end day {end}")


def diverse_top(rows: List[dict], top: int) -> List[dict]:
    """The strongest row of every metric first, then the rest, so one noisy metric split six
    ways cannot crowd out a different, more telling one."""
    first, rest, seen = [], [], set()
    for r in rows:
        (rest if r["metric"] in seen else first).append(r)
        seen.add(r["metric"])
    return (first + rest)[:top]


def build_server(dept: Department, title: str, metrics: Metrics,
                 overview_query: Callable[[], dict]) -> MCPServer:
    mcp = MCPServer(
        name=f"orgmind-{dept.dept}",
        instructions=f"{title} department data. Every tool returns aggregates only, plus an "
                     "evidence_id to cite in claims.")
    MetricName = Literal[metrics.names]                 # type: ignore[valid-type]
    GroupBy = Literal[("none",) + metrics.dims]         # type: ignore[valid-type]

    @mcp.tool()
    def overview(ctx: Context) -> dict:
        """What data this department has: the day range, the ways to split it, and its metrics."""
        return dept.respond(ctx, "overview", {}, {
            **overview_query(),
            "metrics": {n: f"{m.help} (measures {m.node})" for n, (_, m) in metrics.by_name.items()}})

    @mcp.tool()
    def health_check(baseline_start: int, baseline_end: int, current_start: int, current_end: int,
                     ctx: Context) -> dict:
        """Plain SQL check, no AI: does anything in this department look unusual right now?
        Says only yes or no and how strongly, never which metric."""
        check_window(baseline_start, baseline_end)
        check_window(current_start, current_end)
        rows = metrics.changes((baseline_start, baseline_end), (current_start, current_end))
        dept.log_event(investigation_from(ctx), "health_check", "unusual" if rows else "normal")
        return {"unusual": bool(rows), "clear_changes": len(rows),
                "strength": min(99.0, max((abs(r["noise_z"] or 0) for r in rows), default=0.0))}

    @mcp.tool()
    def find_changes(baseline_start: int, baseline_end: int, current_start: int, current_end: int,
                     ctx: Context, top: int = 10) -> dict:
        """Scan every metric, overall and by every split, and return the clearest changes between
        a baseline period and the current period (days are inclusive). Only changes well outside
        normal day-to-day variation are listed; an empty list means nothing really changed."""
        check_window(baseline_start, baseline_end)
        check_window(current_start, current_end)
        rows = metrics.changes((baseline_start, baseline_end), (current_start, current_end))
        args = {"baseline": [baseline_start, baseline_end], "current": [current_start, current_end], "top": top}
        note = "" if rows else f"No {dept.dept} metric changed by more than normal day-to-day variation."
        return dept.respond(ctx, "find_changes", args, {
            "changes": diverse_top(rows, max(1, min(top, 20))), "total_changes": len(rows), "note": note})

    @mcp.tool()
    def compare_periods(metric: MetricName, group_by: GroupBy, baseline_start: int, baseline_end: int,
                        current_start: int, current_end: int, ctx: Context) -> dict:
        """Compare one metric between a baseline period and the current period, overall ("none")
        or split. clear_change says whether the change is real and big enough to matter."""
        check_window(baseline_start, baseline_end)
        check_window(current_start, current_end)
        source, _ = metrics.by_name[metric]
        if group_by != "none" and group_by not in source.dims:
            raise ToolError(f"{metric} can be split by: none, {', '.join(source.dims) or '(nothing else)'}")
        rows = metrics.compare(metric, group_by, (baseline_start, baseline_end), (current_start, current_end))
        args = {"metric": metric, "group_by": group_by, "baseline": [baseline_start, baseline_end],
                "current": [current_start, current_end]}
        return dept.respond(ctx, "compare_periods", args, {"rows": rows})

    @mcp.tool()
    def daily_series(metric: MetricName, start_day: int, end_day: int, ctx: Context,
                     segment: str = "all") -> dict:
        """One metric day by day, for "all" or one segment such as "region=North". Use it to see
        on which day a change started."""
        check_window(start_day, end_day)
        source, m = metrics.by_name[metric]
        cells = source.cells(start_day, end_day)
        if segment != "all":
            dim, _, value = segment.partition("=")
            if dim not in source.dims:
                raise ToolError(f"segment must be all, or one of {', '.join(source.dims)} as name=value")
            cells = [c for c in cells if str(c[dim]) == value]
        by_day: Dict[int, Cells] = {}
        for c in cells:
            by_day.setdefault(c["day"], []).append(c)
        series = []
        for d in range(start_day, end_day + 1):
            point = {"day": d, "value": m.compute(by_day.get(d, []), 1)}
            if source.n_records:
                point["n_records"] = source.n_records(by_day.get(d, []), 1)
            series.append(point)
        return dept.respond(ctx, "daily_series",
                            {"metric": metric, "days": [start_day, end_day], "segment": segment},
                            {"series": series})

    @mcp.tool()
    def memory_recall(space: str, signature: List[float], ctx: Context, limit: int = 5) -> dict:
        """This department's own past cases that looked most like the current one."""
        return {"cases": dept.query(
            """SELECT cause, helpful, round((1 - (signature <=> %s::vector))::numeric, 3)::float AS similarity
               FROM learning.memories WHERE space = %s ORDER BY signature <=> %s::vector, memory_id DESC
               LIMIT %s""", (str(signature), space, str(signature), max(1, min(limit, 20))))}

    @mcp.tool()
    def memory_store(space: str, signature: List[float], cause: str, helpful: bool, ctx: Context) -> dict:
        """Remember how a case that looked like this turned out."""
        with dept.connect() as conn:
            conn.execute("INSERT INTO learning.memories (space, dept, investigation_id, signature, cause, helpful) "
                         "VALUES (%s, %s, %s, %s::vector, %s, %s)",
                         (space, dept.dept, investigation_from(ctx), str(signature), cause, helpful))
        return {"stored": True}

    return mcp
