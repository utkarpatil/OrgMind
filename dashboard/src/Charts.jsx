import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { money } from './words.js'

const axis = { tick: { fill: 'var(--ink-2)', fontSize: 11 }, tickLine: false, axisLine: { stroke: 'var(--line)' } }
const tip = {
  contentStyle: { background: 'var(--surface)', border: '1px solid var(--line)', borderRadius: 8, fontSize: 12, color: 'var(--ink)' },
  labelStyle: { color: 'var(--ink-2)' }, itemStyle: { color: 'var(--ink)' }, isAnimationActive: false,
}

const KPIS = [
  ['Revenue', (k) => k.revenue, money], ['Profit', (k) => k.profit, money],
  ['Orders', (k) => k.orders_placed, (x) => Math.round(x).toLocaleString()],
  ['Units in stock', (k) => Object.values(k.stock).reduce((a, b) => a + b, 0), (x) => Math.round(x).toLocaleString()],
  ['Cash', (k) => k.cash, money], ['Headcount', (k) => k.headcount, (x) => Math.round(x)],
]

export function Kpis({ kpis, onset }) {
  const recent = kpis.slice(-60)
  return (
    <section className="kpis" aria-label="Company figures">
      {KPIS.map(([name, value, format]) => {
        const data = recent.map((k) => ({ day: k.day, v: value(k) }))
        return (
          <div className="card kpi" key={name}>
            <div className="label">{name}</div>
            <div className="value">{format(data.at(-1)?.v ?? 0)}</div>
            <ResponsiveContainer width="100%" height={44}>
              <LineChart data={data} margin={{ top: 4, right: 4, bottom: 2, left: 4 }}>
                <XAxis dataKey="day" type="number" domain={['dataMin', 'dataMax']} hide />
                <YAxis hide domain={['auto', 'auto']} />
                {onset >= data[0]?.day && <ReferenceLine x={onset} stroke="var(--ink-2)" strokeDasharray="6 4" strokeWidth={1.5} />}
                <Tooltip {...tip} formatter={(x) => [format(x), name]} labelFormatter={(d) => `Day ${d}`} />
                <Line dataKey="v" stroke="var(--s1)" strokeWidth={2} dot={false} activeDot={{ r: 4 }} isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        )
      })}
    </section>
  )
}

// One measure, one line per setup.
export function CurveChart({ title, data, series, format, domain }) {
  return (
    <div className="card">
      <h3>{title}</h3>
      <div className="legend">{series.map((s) => <span key={s.key}><i style={{ background: s.color }} />{s.name}</span>)}</div>
      <ResponsiveContainer width="100%" height={210}>
        <LineChart data={data} margin={{ top: 8, right: 16, bottom: 4, left: 0 }}>
          <CartesianGrid stroke="var(--line)" vertical={false} />
          <XAxis dataKey="label" {...axis} />
          <YAxis {...axis} axisLine={false} tickFormatter={format} domain={domain} width={48} />
          <Tooltip {...tip} formatter={(x, name) => [format(x), name]} />
          {series.map((s) => (
            <Line key={s.key} dataKey={s.key} name={s.name} stroke={s.color} strokeWidth={2} isAnimationActive={false}
              dot={{ r: 4, fill: s.color, stroke: 'var(--surface)', strokeWidth: 2 }} />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  )
}
