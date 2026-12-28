import { useEffect, useRef, useState } from 'react'

export async function get(path) {
  const r = await fetch(path)
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? 'The server did not answer.')
  return r.json()
}

export async function post(path, body) {
  const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  const data = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'That did not work.')
  return data
}

// The live company: status, daily figures and the steps of the current investigation.
export function useLive() {
  const [state, setState] = useState(null)
  const [steps, setSteps] = useState({ id: null, rows: [] })
  const [connected, setConnected] = useState(false)
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    let socket, retry
    // The stored timeline is the truth; live steps only keep the screen moving in between.
    const reload = (id) => id && get(`/api/investigations/${id}`)
      .then((rows) => alive.current && setSteps((s) => (s.id === id && s.rows.length > rows.length ? s : { id, rows })))
      .catch(() => {})
    const connect = () => {
      socket = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`)
      socket.onopen = async () => {
        try {
          const s = await get('/api/state')
          if (!alive.current) return
          setState(s); setConnected(true); reload(s.investigation_id)
        } catch { socket.close() }
      }
      socket.onmessage = (e) => {
        const m = JSON.parse(e.data)
        if (m.type === 'kpi') setState((s) => s && (s.kpis.at(-1)?.day >= m.kpi.day ? s : { ...s, day: m.kpi.day + 1, kpis: [...s.kpis, m.kpi] }))
        if (m.type === 'status') { const { type, ...rest } = m; setState((s) => s && { ...s, ...rest }); reload(m.investigation_id) }
        if (m.type === 'step') setSteps((s) => (s.id === m.investigation_id ? { id: s.id, rows: [...s.rows, m] } : { id: m.investigation_id, rows: [m] }))
      }
      socket.onclose = () => { if (alive.current) { setConnected(false); retry = setTimeout(connect, 1500) } }
    }
    connect()
    return () => { alive.current = false; clearTimeout(retry); socket.close() }
  }, [])
  return { state, steps, connected }
}
