import { Cell, Pie, PieChart, ResponsiveContainer } from 'recharts'
import type { Analytics } from './api'
import type { Translate } from './i18n'

export default function Chart({ data, t }: { data: Analytics; t: Translate }) {
  const points = [
    { value: data.confirmed, fill: '#24856b' }, { value: data.unconfirmed, fill: '#d6e7df' },
    { value: data.missed ?? 0, fill: '#d95050' }, { value: data.cancelled ?? 0, fill: '#818d86' },
  ]
  const percent = Math.round(data.confirmed * 100 / data.recorded)
  return <div className="chart" role="img" aria-label={`${t('confirmed')} ${percent}%`}>
    <ResponsiveContainer width="100%" height={164}>
      <PieChart><Pie data={points} dataKey="value" innerRadius={57} outerRadius={72} stroke="none" startAngle={90} endAngle={-270} isAnimationActive={false}>
        {points.map((point) => <Cell key={point.fill} fill={point.fill} />)}
      </Pie></PieChart>
    </ResponsiveContainer>
    <strong>{percent}%</strong>
  </div>
}
