// Plain names for the ids the backend uses.
export const DEPTS = { finance: 'Finance', sales: 'Sales', marketing: 'Marketing', ops: 'Operations', hr: 'HR' }

export const CAUSES = {
  'marketing.campaign_active': 'Ad campaign paused',
  'marketing.click_fraud': 'Fake ad clicks',
  'sales.unit_price': 'Price set too low',
  'finance.payment_success_rate': 'Payments failing',
  'ops.supplier_lead_time': 'Supplier running late',
  'hr.warehouse_headcount': 'Warehouse short of staff',
}

export const FAULTS = {
  campaign_paused: 'Pause an ad campaign',
  pricing_bug: 'Break a price',
  ad_fraud: 'Start ad click fraud',
  payment_failure: 'Break a payment method',
  supplier_delay: 'Delay a supplier',
  staff_quit: 'Warehouse staff quit',
}

export const BROKEN = {
  campaign_paused: 'an ad campaign is paused', pricing_bug: 'a price is wrong', ad_fraud: 'bots are clicking ads',
  payment_failure: 'a payment method is failing', supplier_delay: 'a supplier is late', staff_quit: 'warehouse staff have quit',
}

export const PHASES = {
  watching: 'Watching', investigating: 'Investigating',
  deciding: 'Waiting for you', verifying: 'Checking recovery',
}

const spaced = (s) => s.replaceAll('_', ' ')
export const agentName = (id) => DEPTS[id] ?? (id.endsWith('_mcp') ? `${DEPTS[id.slice(0, -4)] ?? id} data` : null) ?? { monitor: 'Monitor', human: 'You', board: 'Board', learner: 'Learning', router: 'Router', mesh_service: 'Coordinator' }[id] ?? id
export const causeName = (id) => CAUSES[id] ?? id
export const metricName = (id) => spaced(id)
export const segment = (s) => (!s || s === 'all' ? 'everywhere' : s.replaceAll('=', ' ').replaceAll(',', ', '))
export const paramsText = (p) => Object.entries(p).map(([k, v]) => `${spaced(k)} ${v}`).join(', ')
export const pct = (x) => (x > 0.995 && x < 1 ? '>99%' : x > 0 && x < 0.005 ? '<1%' : `${Math.round(x * 100)}%`)
export const money = (x) => (Math.abs(x) >= 1e6 ? `$${(x / 1e6).toFixed(2)}M` : Math.abs(x) >= 1e4 ? `$${Math.round(x / 1e3)}K` : `$${Math.round(x).toLocaleString()}`)
export const change = (x) => (x == null ? '' : `${Math.abs(Math.round(x))}%`)
