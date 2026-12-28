import { useEffect, useMemo, useState } from 'react'
import { get, post, useLive } from './api.js'
import { Kpis } from './Charts.jsx'
import Chat from './Chat.jsx'
import { AgentGraph, Board, CausalMap } from './Graphs.jsx'
import Learning from './Learning.jsx'
import Privacy from './Privacy.jsx'
import { viewOf } from './view.js'
import { BROKEN, causeName, FAULTS, paramsText, pct, PHASES } from './words.js'

function Chaos({ state, act }) {
  const [fault, setFault] = useState(state.faults[0].type)
  const [variant, setVariant] = useState(0)
  const variants = state.faults.find((f) => f.type === fault).variants
  const busy = state.phase !== 'watching' || state.broken
  return (
    <div className="card">
      <h2>Inject chaos</h2>
      <div className="row wrap">
        <select aria-label="What to break" value={fault} onChange={(e) => { setFault(e.target.value); setVariant(0) }}>
          {state.faults.map((f) => <option key={f.type} value={f.type}>{FAULTS[f.type]}</option>)}
        </select>
        <select aria-label="Where" value={variant} onChange={(e) => setVariant(+e.target.value)}>
          {variants.map((v, i) => <option key={i} value={i}>{paramsText(v)}</option>)}
        </select>
        <button className="danger" disabled={busy} onClick={() => act('/api/inject', { fault, params: variants[variant] })}>Break it</button>
      </div>
      <p className="quiet">{state.broken ? `Broken now: ${BROKEN[state.broken]}. The agents are not told.` : 'The agents only ever see their own data, never what you broke.'}</p>
    </div>
  )
}

function Approval({ state, act }) {
  const p = state.proposal
  const [sent, setSent] = useState(false)
  useEffect(() => setSent(false), [state.investigation_id, p?.cause])
  const decide = async (approved) => { setSent(true); if (!await act('/api/decision', { investigation_id: state.investigation_id, approved })) setSent(false) }
  return (
    <div className="card approval" role="alert">
      <div><h2>Approve this fix?</h2>
        <p><b>{causeName(p.cause)}</b>, {pct(p.confidence)} sure. {p.description}{p.target && <> (<b>{p.target}</b>)</>}.</p>
        <p className="quiet">If profit does not recover within 15 days, the fix is undone automatically.</p></div>
      <div className="row"><button disabled={sent} onClick={() => decide(false)}>Refuse</button>
        <button className="primary" disabled={sent} onClick={() => decide(true)}>Approve</button></div>
    </div>
  )
}

function Room({ state, live, act }) {
  const [list, setList] = useState([])
  const [past, setPast] = useState(null)          // { id, rows } of an older case, or null for the live one
  const [at, setAt] = useState(null)              // number of steps shown, or null to follow the end
  const [url, setUrl] = useState('')
  useEffect(() => { get('/api/investigations').then(setList).catch(() => {}) }, [state.phase])
  const source = past ?? live
  const steps = useMemo(() => (at == null ? source.rows : source.rows.slice(0, at)), [source, at])
  const view = useMemo(() => viewOf(steps), [steps])
  const pick = async (id) => {
    setAt(null)
    if (!id) return setPast(null)
    try { setPast({ id, rows: await get(`/api/investigations/${id}`) }) } catch { setPast(null) }
  }
  const total = source.rows.length
  const onset = live.rows.find((r) => r.kind === 'incident')?.payload.current[0]
  return (
    <main className="stack">
      <Kpis kpis={state.kpis} onset={onset} />
      {onset != null && <p className="quiet">Dashed line: day {onset}, when profit began to drop.</p>}
      {state.proposal && <Approval state={state} act={act} />}
      <div className="card row wrap replay">
        <label>Case <select value={past?.id ?? ''} onChange={(e) => pick(e.target.value)}>
          <option value="">Live</option>
          {list.map((i) => <option key={i.investigation_id} value={i.investigation_id}>
            {new Date(i.created_at).toLocaleString()}: {i.outcome?.cause ? causeName(i.outcome.cause) : i.status.replaceAll('_', ' ')}</option>)}
        </select></label>
        <input type="range" aria-label="Step through the case" min={total ? 1 : 0} max={total} value={at ?? total} disabled={!total}
          onChange={(e) => setAt(+e.target.value === total ? null : +e.target.value)} />
        <span className="quiet">{total ? `Step ${at ?? total} of ${total}` : 'No steps yet'}</span>
        {(past || at != null) && <button onClick={() => pick('')}>Back to live</button>}
      </div>
      <div className="room">
        <div className="stack">
          <Chaos state={state} act={act} />
          <div className="card"><h2>Agents</h2><AgentGraph agents={state.agents} view={view} />
            <details><summary>Add an outside agent</summary>
              <form className="row" onSubmit={async (e) => { e.preventDefault(); if (await act('/api/agents', { url })) setUrl('') }}>
                <input type="url" required placeholder="http://127.0.0.1:8300" aria-label="Agent address" value={url} onChange={(e) => setUrl(e.target.value)} /><button>Add</button></form>
              <p className="quiet">It joins over A2A. It only ever sees the typed messages, and its claims count for less.</p></details></div>
        </div>
        <div className="card"><h2>Hypothesis board</h2><Board hypotheses={view.hypotheses} /></div>
        <div className="card"><h2>Agent chat</h2><Chat steps={steps} thinking={!past && at == null && state.phase === 'investigating' ? view.thinking : null} /></div>
      </div>
      <div className="card"><h2>Causes and effects</h2><CausalMap map={state.map} view={view} />
        <p className="quiet">Problems start at the dashed boxes on the left and travel right to profit. ▲ and ▼ mark what an agent saw move. Percentages show how likely each starting cause is.</p></div>
    </main>
  )
}

export default function App() {
  const { state, steps, connected } = useLive()
  const [tab, setTab] = useState('room')
  const [error, setError] = useState(null)
  const act = async (path, body) => { try { await post(path, body); setError(null); return true } catch (e) { setError(e.message); return false } }
  if (!state) return <p className="loading">Connecting to the company…</p>
  return (
    <div className="app">
      <header>
        <h1>OrgMind</h1>
        <nav>{[['room', 'War room'], ['learning', 'Learning'], ['privacy', 'Privacy']].map(([k, t]) =>
          <button key={k} aria-current={tab === k ? 'page' : undefined} onClick={() => setTab(k)}>{t}</button>)}</nav>
        <span className="grow" />
        {!state.ai && <span className="badge">Stand-in mode: no AI model</span>}
        <span className={`phase ${state.phase}`}>{PHASES[state.phase]}</span>
        <span className="day">Day {state.day}</span>
        <button onClick={() => act('/api/clock', { running: !state.running })}>{state.running ? 'Pause' : 'Run'}</button>
      </header>
      {!connected && <p className="notice">Connection lost. Trying again…</p>}
      {(error || state.error) && <p className="notice bad" role="alert">{error || state.error} {error && <button onClick={() => setError(null)}>Dismiss</button>}</p>}
      {tab === 'room' && <Room state={state} live={steps} act={act} />}
      {tab === 'learning' && <Learning phase={state.phase} onError={setError} />}
      {tab === 'privacy' && <Privacy day={state.day} onError={setError} />}
    </div>
  )
}
