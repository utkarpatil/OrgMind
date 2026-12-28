// Turns the first steps of an investigation into what the screen shows. Because it is a pure
// function of the recorded steps, live view and time travel are the same code.
export function viewOf(steps) {
  const v = { agents: {}, asks: [], hypotheses: [], observed: {}, incident: null, proposal: null, closed: null, thinking: null }
  const agent = (n) => (v.agents[n] ??= { state: 'idle' })
  for (const { kind, actor, payload: p } of steps) {
    if (kind === 'incident') v.incident = p
    if (kind === 'health') agent(actor).state = p.unusual ? 'awake' : 'normal'
    if (kind === 'router') p.woken.forEach((n) => { agent(n).state = 'awake' })
    if (kind === 'ask') { agent(p.to).state = 'thinking'; v.thinking = p.to; if (actor !== 'monitor') v.asks.push({ from: actor, to: p.to }) }
    if (kind === 'unavailable') { agent(actor).state = 'unavailable'; if (v.thinking === actor) v.thinking = null }
    if (kind === 'reply') {
      agent(actor).state = p.signal_found ? 'answered' : 'nothing'
      v.thinking = null
      p.claims.forEach((c) => { v.observed[c.node] = c.direction })
    }
    if (kind === 'board') v.hypotheses = p.hypotheses
    if (kind === 'proposal') v.proposal = p
    if (kind === 'closed') v.closed = p
  }
  return v
}
