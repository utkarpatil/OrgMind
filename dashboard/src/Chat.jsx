import { useEffect, useRef } from 'react'
import { agentName, causeName, change, metricName, money, pct, segment } from './words.js'

function claim(c, i) {
  return (
    <li key={i}>
      {metricName(c.metric)} {c.direction} {change(c.change_pct)} <span className="quiet">({segment(c.segment)})</span>
    </li>
  )
}

const LINES = {
  incident: (p) => <>Profit fell from {money(p.profit_before)} to {money(p.profit_now)} a day since day {p.current[0]}.</>,
  health: (p) => (p.unusual ? <>My data looks unusual: {p.clear_changes} clear change{p.clear_changes === 1 ? '' : 's'}.</> : <>My data looks normal.</>),
  router: (p) => <>Waking {p.woken.map(agentName).join(', ')}.{p.sleeping.length > 0 && <> Letting {p.sleeping.map(agentName).join(', ')} sleep.</>}</>,
  ask: (p) => <>Asking {agentName(p.to)}: {p.reason}.</>,
  unavailable: () => <>Could not be reached. Carrying on without it.</>,
  playbook: (p) => <>Seen something like this before. Last time it was: {causeName(typeof p.suggests === 'string' ? p.suggests : p.suggests.cause)}.</>,
  reply: (p) => (
    <>
      {p.suspected_cause !== 'unknown' ? <>I suspect: <b>{causeName(p.suspected_cause)}</b>.</> : p.signal_found ? <>I see effects, but the cause is not in my data.</> : <>Nothing unusual on my side.</>}
      {p.claims.length > 0 && <ul>{p.claims.map(claim)}</ul>}
      <div className="quiet">
        {p.used_memory && 'Used memory of a past case. '}
        {p.tools_used.length > 0 && <>Tools: {p.tools_used.join(', ')}. </>}
        {p.llm_calls} model call{p.llm_calls === 1 ? '' : 's'}, {Math.round(p.model_seconds)}s
      </div>
    </>
  ),
  proposal: (p) => <>Proposed fix ({pct(p.confidence)} sure): {p.description}{p.target && <> ({p.target})</>}.</>,
  decision: (p) => (p.approved ? <>Approved the fix.</> : <>Refused the fix.</>),
  recovery: (p) => (p.recovered ? <>Profit is back to {money(p.after)} a day. The fix worked.</> : <>Profit is still {money(p.after)} a day. The fix did not work.</>),
  rollback: (p) => <>Undid the fix for: {causeName(p.cause)}.</>,
  replay: (p) => <>Replayed the case. The smallest team that would have solved it: {p.smallest_team.map(agentName).join(', ')}.</>,
  closed: (p) => (p.resolved ? <>Case closed: {causeName(p.cause)}. {p.llm_calls} model calls.</> : <>Case closed without a cause.</>),
}

export default function Chat({ steps, thinking }) {
  const end = useRef(null)
  useEffect(() => { if (end.current) end.current.scrollTop = end.current.scrollHeight }, [steps.length])
  const shown = steps.filter((s) => LINES[s.kind])
  return (
    <div className="chat" ref={end} tabIndex={0} aria-label="Agent messages">
      {!shown.length && <p className="quiet">Agents talk here during an investigation.</p>}
      {shown.map((s, i) => <div key={i} className={`msg ${s.actor}`}><small>{agentName(s.actor)}</small><div>{LINES[s.kind](s.payload)}</div></div>)}
      {thinking && <p className="quiet">{agentName(thinking)} is investigating…</p>}
    </div>
  )
}
