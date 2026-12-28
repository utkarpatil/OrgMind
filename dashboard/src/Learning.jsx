import { useEffect, useState } from 'react'
import { get, post } from './api.js'
import { CurveChart } from './Charts.jsx'
import { agentName, causeName, pct } from './words.js'

const SETUPS = { rules: 'No AI model', single: 'One agent, all data', mesh_off: 'Five agents, learning off', mesh_on: 'Five agents, learning on' }
const ROWS = [
  ['root_cause_correct', 'Right cause first time', pct], ['top3', 'Right cause in top 3', pct], ['resolved', 'Company recovered', pct],
  ['fixes_tried', 'Fixes tried', (x) => x.toFixed(1)], ['model_seconds', 'Model time (s)', (x) => x.toFixed(0)],
  ['llm_calls', 'Model calls', (x) => x.toFixed(1)], ['tokens', 'Tokens', (x) => Math.round(x).toLocaleString()],
  ['unneeded', 'Agents asked for nothing', (x) => x.toFixed(1)], ['leaks', 'Secrets leaked', (x) => x.toFixed(0)],
]
const topicName = (t) => (t === 'none' ? 'nothing clear' : t.split(' ').map((x) => x.split('.').at(-1).replaceAll('_', ' ').replace(':', ' ')).join(', '))

function Trust({ rows }) {
  const topics = [...new Set(rows.map((r) => r.topic))]
  const peers = [...new Set(rows.map((r) => r.peer))]
  if (!rows.length) return <p className="quiet">Nothing learned yet. Solve an incident to fill this in.</p>
  return (
    <table className="heat"><thead><tr><th>When Finance sees</th>{peers.map((p) => <th key={p}>{agentName(p)}</th>)}</tr></thead>
      <tbody>{topics.map((t) => <tr key={t}><th>{topicName(t)}</th>{peers.map((p) => {
        const r = rows.find((x) => x.topic === t && x.peer === p)
        if (!r) return <td key={p} className="quiet">not asked</td>
        const m = r.alpha / (r.alpha + r.beta)
        const step = Math.min(4, Math.floor(m * 5))
        return <td key={p} className={`h${step}`} title={`helpful ${(r.alpha - 1).toFixed(1)}, not helpful ${(r.beta - 1).toFixed(1)}`}>{pct(m)}</td>
      })}</tr>)}</tbody></table>
  )
}

function Benchmark({ data }) {
  if (!data) return <div className="card"><h3>Does learning help?</h3><p className="quiet">The benchmark has not finished yet.</p></div>
  const curve = data.curve.map((p) => ({
    label: `${p.split === 'train' ? 'Learning' : 'Unseen'} ${p.round}`,
    off: p.mesh_off?.correct, on: p.mesh_on?.correct, offS: p.mesh_off?.model_seconds, onS: p.mesh_on?.model_seconds,
  }))
  const names = [['Learning off', 'var(--s2)'], ['Learning on', 'var(--s1)']]
  const lines = (a, b) => [a, b].map((key, i) => ({ key, name: names[i][0], color: names[i][1] }))
  const setups = Object.keys(SETUPS).filter((s) => data.setups[s])
  return (
    <>
      <div className="two">
        <CurveChart title="Right cause first time, by round" data={curve} series={lines('off', 'on')} format={pct} domain={[0, 1]} />
        <CurveChart title="Model time per incident, by round" data={curve} series={lines('offS', 'onS')} format={(x) => `${Math.round(x)}s`} domain={[0, 'auto']} />
      </div>
      {['train', 'test'].map((split) => setups.some((s) => data.setups[s][split]) && (
        <div className="card scroll" key={split}>
          <h3>{split === 'train' ? 'While learning' : 'On variants never seen before (learning frozen)'}</h3>
          <table><thead><tr><th>Average, with 95% interval</th>{setups.map((s) => <th key={s}>{SETUPS[s]} (n={data.setups[s][split]?.n ?? 0})</th>)}</tr></thead>
            <tbody>{ROWS.map(([k, label, f]) => <tr key={k}><th>{label}</th>{setups.map((s) => {
              const m = data.setups[s][split]?.[k]
              return <td key={s}>{m ? <>{f(m.mean)} <span className="quiet">[{f(m.ci[0])}, {f(m.ci[1])}]</span></> : '–'}</td>
            })}</tr>)}</tbody></table>
        </div>
      ))}
      <p className="quiet">“Company recovered” is not like for like: the single agent gets one fix, the other setups up to three. Where intervals overlap widely, the difference may be chance.</p>
    </>
  )
}

export default function Learning({ phase, onError }) {
  const [data, setData] = useState(null)
  const [bench, setBench] = useState(null)
  const load = () => { get('/api/learning').then(setData).catch((e) => onError(e.message)); get('/api/benchmark').then(setBench).catch((e) => onError(e.message)) }
  useEffect(load, [phase])
  if (!data) return <p className="quiet">Loading…</p>
  const undo = async (v) => {
    if (!confirm(`Go back to what was known at version ${v}? Trust and playbook entries learned since then are undone.`)) return
    try { await post('/api/learning/rollback', { version: v }); load() } catch (e) { onError(e.message) }
  }
  return (
    <main className="stack">
      <div className="two">
        <div className="card scroll"><h2>Trust map</h2><p className="quiet">How often each department turned out to help, by kind of problem.</p><Trust rows={data.trust} /></div>
        <div className="card scroll"><h2>Playbook</h2>
          {!data.playbook.length ? <p className="quiet">No confirmed fixes yet.</p> :
            <table><thead><tr><th>Finance sees</th><th>Cause</th><th>Worked</th><th>Failed</th><th>Status</th></tr></thead>
              <tbody>{data.playbook.map((p) => <tr key={p.topic + p.cause}><td>{topicName(p.topic)}</td><td>{causeName(p.cause)}</td><td>{p.wins}</td><td>{p.losses}</td><td>{p.status}</td></tr>)}</tbody></table>}
          {data.versions.length > 0 && <details><summary>Undo learning</summary>
            <ul className="plain">{data.versions.map((v) => <li key={v.version}>Before version {v.version} ({new Date(v.created_at).toLocaleString()}) <button onClick={() => undo(v.version)}>Go back</button></li>)}</ul></details>}
        </div>
      </div>
      <Benchmark data={bench} />
    </main>
  )
}
