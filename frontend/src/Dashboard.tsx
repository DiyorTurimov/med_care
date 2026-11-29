import { Activity, Bell, CalendarDays, Check, ChevronRight, Clock3, Download, HeartPulse, Pill, Users } from 'lucide-react'
import { lazy, Suspense, useState } from 'react'
import { api, download, json, type Analytics, type Dose } from './api'
import type { ViewProps } from './App'
import { formatDate } from './i18n'
import { useResource } from './state'
import { Button, Card } from './ui'

const Chart = lazy(() => import('./Chart'))

function DoseRows({ items, ...view }: ViewProps & { items?: Dose[] }) {
  const { t, locale, patient, run } = view
  if (!items) return <p className="muted" role="status">{t('loading')}</p>
  if (!items.length) return <p className="empty">{t('emptyDoses')}</p>
  return <ul className="record-list">
    {items.map((dose) => <li key={dose.id}>
      <div className="record-leading"><div className="icon-tile"><Pill size={19} /></div>
        <div><strong>{dose.medication_name}</strong><small>{formatDate(dose.due_at, locale)}</small></div></div>
      <div className="record-actions">
        <span className={dose.taken_at ? 'status status-success' : 'status'}>{dose.taken_at ? <Check size={14} /> : <Clock3 size={14} />}{t(dose.taken_at ? 'confirmed' : 'unconfirmed')}</span>
        {patient.can_manage && !dose.taken_at && <Button variant="secondary" onClick={() => void run(async () => {
          await api(`/doses/${dose.id}/confirm`, json('POST'))
        })}>{t('confirm')}</Button>}
      </div>
    </li>)}
  </ul>
}

export function Dashboard({ onHistory, onReminders, onFamily, ...view }: ViewProps & {
  onHistory: () => void; onReminders: () => void; onFamily: () => void
}) {
  const { t, patient, revision } = view
  const analytics = useResource<Analytics>(`/patients/${patient.id}/analytics`, revision)
  const activity = useResource<Dose[]>(`/patients/${patient.id}/doses?limit=4`, revision)
  const stats = [
    { id: 'recorded', Icon: CalendarDays }, { id: 'confirmed', Icon: Check }, { id: 'unconfirmed', Icon: Clock3 },
  ] as const
  return <>
    <section className="dashboard-hero">
      <div><p className="eyebrow"><Activity size={17} /> {t('workspace')}</p><h2>{t('welcome')}</h2>
        <p>{t('description')}</p><div className="actions">
          <Button variant="secondary" onClick={onReminders}><Bell size={17} />{t('reminders')}</Button>
          <Button variant="secondary" onClick={onHistory}><CalendarDays size={17} />{t('doses')}</Button>
          <Button variant="secondary" onClick={onFamily}><Users size={17} />{t('family')}</Button>
        </div></div>
      <div className="dashboard-emblem" aria-hidden><HeartPulse size={112} strokeWidth={1.05} /></div>
    </section>
    <div className="section-heading"><h2>{t('last30')}</h2></div>
    {analytics.error && <p className="error" role="alert">{t(analytics.error)}</p>}
    <div className="stats-grid">{stats.map(({ id, Icon }) => <Card className="stat-card" key={id}>
      <div className={`icon-tile tile-${id}`}><Icon size={21} /></div>
      <div><strong>{analytics.data?.[id] ?? '—'}</strong><span>{t(id)}</span></div>
    </Card>)}</div>
    <div className="dashboard-grid">
      <Card><div className="section-heading"><h2>{t('activity')}</h2>
        <Button variant="ghost" onClick={onHistory}>{t('goHistory')} <ChevronRight size={17} /></Button></div>
        {activity.error ? <p className="error" role="alert">{t(activity.error)}</p> : <DoseRows {...view} items={activity.data} />}
      </Card>
      {analytics.data && analytics.data.recorded > 0 && <Card className="chart-card">
        <h2>{t('confirmed')}</h2>
        <Suspense fallback={<p>{t('loading')}</p>}><Chart data={analytics.data} t={t} /></Suspense>
      </Card>}
    </div>
  </>
}

export function DoseHistory(view: ViewProps) {
  const { patient, revision, t, run } = view
  const [cursor, setCursor] = useState<string | null>(null)
  const rows = useResource<Dose[]>(`/patients/${patient.id}/doses?limit=30${cursor ? `&before=${cursor}` : ''}`, revision)
  return <Card>
    <div className="section-heading"><h2>{t('doses')}</h2>
      {patient.can_manage && <Button variant="secondary" onClick={() => void run(() => download(`/patients/${patient.id}/reports/doses.csv`, 'medcare-dose-report.csv'))}><Download size={17} />{t('export')}</Button>}
    </div>
    {rows.error ? <p className="error" role="alert">{t(rows.error)}</p> : <DoseRows {...view} items={rows.data} />}
    <div className="actions">
      {cursor && <Button variant="ghost" onClick={() => setCursor(null)}>{t('activity')}</Button>}
      {rows.data?.length === 30 && <Button variant="secondary" onClick={() => setCursor(rows.data!.at(-1)!.id)}>{t('more')}</Button>}
    </div>
  </Card>
}
