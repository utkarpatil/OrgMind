import { useEffect, useMemo, useRef, useState } from 'react'
import { Background, Handle, Position, ReactFlow } from '@xyflow/react'
import { agentName, causeName, CAUSES, DEPTS, pct } from './words.js'

const fixed = {
  nodesDraggable: false, nodesConnectable: false, elementsSelectable: false, zoomOnScroll: false,
  panOnScroll: false, preventScrolling: false, fitView: true, minZoom: 0.2, proOptions: { hideAttribution: false },
}

// A graph that always fits its card, also after the window changes size.
function Flow({ className, children, ...props }) {
  const box = useRef(null)
  const [flow, setFlow] = useState(null)
  useEffect(() => {
    if (!flow) return
    const watch = new ResizeObserver(() => requestAnimationFrame(() => flow.fitView({ padding: 0.04 })))
    watch.observe(box.current)
    return () => watch.disconnect()
  }, [flow])
  return <div className={`flow ${className}`} ref={box}><ReactFlow onInit={setFlow} nodeTypes={nodeTypes} {...fixed} {...props}>{children}</ReactFlow></div>
}

const STATES = {
  idle: ['○', 'Idle'], normal: ['✓', 'Data looks normal'], awake: ['!', 'Sees something unusual'],
  thinking: ['…', 'Investigating'], answered: ['●', 'Answered'], nothing: ['–', 'Found nothing'],
  unavailable: ['×', 'Not reachable'],
}

function AgentNode({ data }) {
  const [icon, text] = STATES[data.state]
  return (
    <div className={`agent ${data.state}`}>
      <Handle type="target" position={Position.Top} /><Handle type="source" position={Position.Bottom} />
      <b>{data.name}</b><span><i aria-hidden>{icon}</i> {text}</span>
    </div>
  )
}

function CauseNode({ data }) {
  return (
    <div className={`fact ${data.root ? 'root' : ''} ${data.leading ? 'leading' : ''} ${data.moved ? 'moved' : ''}`} title={data.full}>
      <Handle type="target" position={Position.Left} /><Handle type="source" position={Position.Right} />
      {data.moved && <em aria-label={`went ${data.moved}`}>{data.moved === 'up' ? '▲' : '▼'}</em>} <span>{data.name}</span>
      {data.confidence != null && <strong>{pct(data.confidence)}</strong>}
    </div>
  )
}

const nodeTypes = { agent: AgentNode, fact: CauseNode }

export function AgentGraph({ agents, view }) {
  const { nodes, edges } = useMemo(() => {
    const peers = agents.filter((a) => a.name !== 'finance')
    const nodes = agents.map((a) => {
      const i = peers.indexOf(a)
      return {
        id: a.name, type: 'agent', width: 170, height: 56,      // fixed sizes: unmeasured nodes are not drawn
        position: i < 0 ? { x: ((peers.length - 1) * 190) / 2, y: 0 } : { x: i * 190, y: 150 },
        data: { name: a.outside ? `${a.title} (outside)` : agentName(a.name), state: view.agents[a.name]?.state ?? 'idle' },
      }
    })
    const edges = peers.map((a) => {
      const asked = view.asks.some((x) => x.to === a.name)
      return {
        id: a.name, source: 'finance', target: a.name, animated: view.thinking === a.name,
        style: { stroke: asked ? 'var(--s1)' : 'var(--line)', strokeWidth: asked ? 2 : 1 },
      }
    })
    return { nodes, edges }
  }, [agents, view])
  return <Flow className="agents" key={agents.length} nodes={nodes} edges={edges} />
}

const SHORT = { payment_success_rate: 'payments ok', warehouse_headcount: 'warehouse staff', supplier_lead_time: 'supplier time' }
const factName = (id) => SHORT[id.split('.')[1]] ?? id.split('.')[1].replaceAll('_', ' ')

export function CausalMap({ map, view }) {
  const places = useMemo(() => {
    // column = longest path from a starting cause, so effects always sit to the right
    const depth = Object.fromEntries(map.nodes.map((n) => [n.id, 0]))
    for (let i = 0; i < map.nodes.length; i++) map.edges.forEach((e) => { depth[e.dst] = Math.max(depth[e.dst], depth[e.src] + 1) })
    const columns = {}
    map.nodes.forEach((n) => (columns[depth[n.id]] ??= []).push(n.id))
    return Object.fromEntries(Object.entries(columns).flatMap(([d, ids]) =>
      ids.map((id, i) => [id, { x: d * 225, y: (i - (ids.length - 1) / 2) * 52 }])))
  }, [map])
  const conf = Object.fromEntries(view.hypotheses.map((h) => [h.cause, h]))
  const top = view.hypotheses[0]?.cause
  const nodes = map.nodes.map((n) => ({
    id: n.id, type: 'fact', width: 172, height: 32, position: places[n.id],
    data: {
      name: factName(n.id), full: `${DEPTS[n.dept]}: ${n.label}`, root: n.id in CAUSES, moved: view.observed[n.id],
      confidence: conf[n.id]?.confidence, leading: n.id === top,
    },
  }))
  const lit = (id) => id === top || view.observed[id]
  const edges = map.edges.map((e) => ({
    id: `${e.src}>${e.dst}`, source: e.src, target: e.dst,
    style: { stroke: lit(e.src) && lit(e.dst) ? 'var(--s1)' : 'var(--line)', strokeWidth: lit(e.src) && lit(e.dst) ? 2 : 1 },
  }))
  return <Flow className="map" nodes={nodes} edges={edges}><Background color="var(--line)" /></Flow>
}

export function Board({ hypotheses }) {
  if (!hypotheses.length) return <p className="quiet">Possible causes appear here once an investigation starts.</p>
  const item = (e, i) => <li key={i}>{agentName(e.source)}: {e.metric.replaceAll('_', ' ')} {e.direction}{e.direct ? ' (seen directly)' : ''}</li>
  return (
    <ol className="board">
      {hypotheses.map((h) => (
        <li key={h.cause} className={h.status}>
          <div className="row"><b>{causeName(h.cause)}</b>
            <span>{h.status === 'refuted' ? '× Tried or refused' : pct(h.confidence)}</span></div>
          <div className="meter"><i style={{ width: `${h.confidence * 100}%` }} /></div>
          {(h.supporting.length > 0 || h.contradicting.length > 0 || h.found_normal) && (
            <details><summary>{h.supporting.length} for, {h.contradicting.length + (h.found_normal ? 1 : 0)} against</summary>
              {h.supporting.length > 0 && <><small>For</small><ul>{h.supporting.map(item)}</ul></>}
              {(h.contradicting.length > 0 || h.found_normal) && <><small>Against</small>
                <ul>{h.contradicting.map(item)}{h.found_normal && <li>Its own department found it unchanged</li>}</ul></>}
            </details>)}
        </li>
      ))}
    </ol>
  )
}
