import { useEffect, useState } from 'react'
import { get } from './api.js'
import { agentName } from './words.js'

export default function Privacy({ day, onError }) {
  const [p, setP] = useState(null)
  useEffect(() => { get('/api/privacy').then(setP).catch((e) => onError(e.message)) }, [day])
  if (!p) return <p className="quiet">Loading…</p>
  const ok = p.leaks === 0
  const intact = p.broken_at == null
  return (
    <main className="stack">
      <section className="kpis">
        <div className="card kpi"><div className="label">Planted secrets leaked</div><div className="value">{p.leaks}</div>
          <div className={ok ? 'good' : 'bad'}>{ok ? '✓ None seen in any message' : '× A secret left its department'}</div></div>
        <div className="card kpi"><div className="label">Activity log</div><div className="value">{p.events.toLocaleString()}</div>
          <div className={intact ? 'good' : 'bad'}>{intact ? '✓ Not tampered with' : `× Altered at entry ${p.broken_at}`}</div></div>
        <div className="card kpi"><div className="label">Requests blocked</div><div className="value">{p.blocked.toLocaleString()}</div></div>
        <div className="card kpi"><div className="label">Attack test</div>
          <div className="value">{p.attacks ? `${p.attacks.blocked} of ${p.attacks.total}` : '–'}</div>
          <div className="quiet">{p.attacks ? 'attacks blocked' : 'not run yet'}</div></div>
      </section>
      {p.attacks && <div className="card scroll"><h2>Attacks tried</h2><table><thead><tr><th>Kind</th><th>What was tried</th><th>Result</th></tr></thead>
        <tbody>{p.attacks.results.map((a) => <tr key={a.name}><td>{a.kind}</td><td>{a.name}</td><td>{a.blocked ? '✓ Blocked' : '× Got through'}</td></tr>)}</tbody></table></div>}
      <div className="card scroll"><h2>Latest activity</h2><table><thead><tr><th>#</th><th>Time</th><th>Who</th><th>What</th><th>Tool</th><th>Result</th></tr></thead>
        <tbody>{p.recent.map((e) => <tr key={e.seq}><td>{e.seq}</td><td>{new Date(e.ts).toLocaleTimeString()}</td><td>{agentName(e.actor)}</td><td>{e.kind.replaceAll('_', ' ')}</td><td>{e.tool_name ?? ''}</td><td>{e.status}</td></tr>)}</tbody></table></div>
    </main>
  )
}
