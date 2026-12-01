import { Activity, Bell, CalendarDays, Check, ChevronRight, Clock3, Download, Pill, Users } from 'lucide-react'
import { lazy, Suspense, useState } from 'react'
import { api, download, json, type Analytics, type Course, type Dose, type DoseStatus, type Family } from './api'
import type { ViewProps } from './App'
import { formatDate, type Label } from './i18n'
import { useResource } from './state'
import { dateKey, wallTime } from './localTime'
import { Button, Card, Input } from './ui'

const Chart = lazy(() => import('./Chart'))
const statusLabels: Record<DoseStatus, Label> = {
  SCHEDULED: 'recorded', PENDING: 'pendingDose', TAKEN: 'confirmed', NEEDS_REVIEW: 'review', MISSED: 'missed', CANCELLED: 'cancelled',
}

function DoseRows({ items, ...view }: ViewProps & { items?: Dose[] }) {
  const { t, locale, patient, run, timezone } = view
  const [confirming, setConfirming] = useState<Dose>()
  if (!items) return <p className="muted" role="status">{t('loading')}</p>
  if (!items.length) return <p className="empty">{t('emptyDoses')}</p>
  return <ul className="record-list">
    {items.map((dose) => {
      const status = dose.status ?? (dose.taken_at ? 'TAKEN' : 'PENDING')
      const actionable = status === 'PENDING' || status === 'NEEDS_REVIEW'
      return <li key={dose.id}>
      <div className="record-leading"><div className="icon-tile"><Pill size={19} /></div>
        <div><strong>{dose.medication_name}</strong><small>{formatDate(dose.due_at, locale, timezone)}</small>
          {dose.actual_at && <small>{t('actualTime')} · {formatDate(dose.actual_at, locale, timezone)}</small>}
          {dose.confirmed_name && <small>{dose.confirmed_name}</small>}{dose.comment && <small>{dose.comment}</small>}
        </div></div>
      <div className="record-actions">
        <span className={status === 'TAKEN' ? 'status status-success' : 'status'}>{status === 'TAKEN' ? <Check size={14} /> : <Clock3 size={14} />}{t(statusLabels[status])}</span>
        {(actionable || patient.can_manage && status !== 'SCHEDULED') && <Button variant="secondary" onClick={() => setConfirming(dose)}>{t(actionable ? 'confirm' : 'edit')}</Button>}
      </div>
    </li>})}
    {confirming && <li><form className="stack-form" onSubmit={(event) => {
      event.preventDefault()
      const fields = new FormData(event.currentTarget)
      const actual = String(fields.get('actual'))
      const correction = !['PENDING', 'NEEDS_REVIEW'].includes(confirming.status ?? 'PENDING')
      void run(async () => {
        await api(`/doses/${confirming.id}/status?correct=${correction}`, json('PUT', {
          status: fields.get('status'), actual_at: actual ? wallTime(actual, timezone) : null, comment: fields.get('comment') || null,
        }))
        setConfirming(undefined)
      })
    }}>
      <p>{t('verifyIntake')} · {confirming.medication_name}</p>
      <select className="input" name="status" aria-label={t('schedule')} defaultValue="TAKEN">
        {(['TAKEN', 'MISSED', 'NEEDS_REVIEW', ...(patient.can_manage ? ['CANCELLED'] : [])] as DoseStatus[]).map((status) => <option key={status} value={status}>{t(statusLabels[status])}</option>)}
      </select>
      <label>{t('actualTime')}<Input type="datetime-local" name="actual" /></label>
      <label>{t('comment')}<Input name="comment" maxLength={300} /></label>
      <div className="actions"><Button type="submit">{t('confirm')}</Button><Button variant="ghost" onClick={() => setConfirming(undefined)}>{t('cancel')}</Button></div>
    </form></li>}
  </ul>
}

export function Dashboard({ onHistory, onReminders, onFamily, onAdd, ...view }: ViewProps & {
  onHistory: () => void; onReminders: () => void; onFamily: () => void; onAdd: () => void
}) {
  const { t, patient, revision } = view
  const analytics = useResource<Analytics>(`/patients/${patient.id}/analytics`, revision)
  const activity = useResource<Dose[]>(`/patients/${patient.id}/doses?limit=4`, revision)
  const today = useResource<{ date: string; members: number; entries: Dose[] }>(`/patients/${patient.id}/today`, revision)
  const entries = Array.isArray(today.data?.entries) ? today.data.entries : []
  const taken = entries.filter((entry) => entry.status === 'TAKEN').length
  const progress = entries.length ? Math.round(100 * taken / entries.length) : 0
  const next = entries.find((entry) => entry.status === 'SCHEDULED')
  const hour = new Intl.DateTimeFormat('en-GB', { timeZone: view.timezone, hour: '2-digit', hourCycle: 'h23' })
  const grouped = new Map<Label, Dose[]>()
  for (const item of entries) {
    const time = Number(hour.format(new Date(item.due_at)))
    const key = time < 6 ? 'night' : time < 12 ? 'morning' : time < 18 ? 'afternoon' : 'evening'
    grouped.set(key, [...(grouped.get(key) ?? []), item])
  }
  const stats = [
    { id: 'recorded', Icon: CalendarDays }, { id: 'confirmed', Icon: Check }, { id: 'unconfirmed', Icon: Clock3 }, { id: 'missed', Icon: Clock3 },
  ] as const
  return <>
    <section className="dashboard-hero">
      <div><p className="eyebrow"><Activity size={17} /> {today.data?.date || t('today')}</p><h2 className="patient-title">{patient.has_photo ? <img className="avatar-photo" src={`/api/patients/${patient.id}/photo?v=${revision}`} alt="" /> : patient.avatar} {patient.name}</h2>
        {next && <p>{t('nextIntake')} · {next.medication_name} · {formatDate(next.due_at, view.locale, view.timezone)}</p>}
        <div className="actions">
          {patient.can_manage && <Button variant="secondary" onClick={onAdd}><Pill size={17} />{t('addMedication')}</Button>}
          <Button variant="secondary" onClick={onReminders}><Bell size={17} />{t('reminders')}</Button>
          <Button variant="secondary" onClick={onHistory}><CalendarDays size={17} />{t('doses')}</Button>
          <Button variant="secondary" onClick={onFamily}><Users size={17} />{t('family')}</Button>
        </div></div>
      <div className="intake-ring" role="progressbar" aria-label={t('confirmed')} aria-valuenow={progress} style={{ background: `conic-gradient(#caffdf ${progress}%, #ffffff35 0)` }}><span>{taken}/{entries.length}</span></div>
    </section>
    <Card><div className="section-heading"><h2>{t('today')}</h2><span>{t('family')} · {today.data?.members ?? '—'}</span></div>
      <div className="time-chips"><span>{t('pendingDose')} · {entries.filter((item) => item.status === 'PENDING').length}</span><span>{t('review')} · {entries.filter((item) => item.status === 'NEEDS_REVIEW').length}</span></div>
      {today.error ? <p role="alert">{t(today.error)}</p> :
        grouped.size ? [...grouped].map(([label, items]) => <section key={label}><h3>{t(label)}</h3><DoseRows {...view} items={items} /></section>) :
          <DoseRows {...view} items={today.data ? entries : undefined} />}
    </Card>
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
  const [filters, setFilters] = useState({ start: '', end: '', medication: '', status: '', confirmed_by: '' })
  const meds = useResource<Course[]>(`/patients/${patient.id}/courses`, revision)
  const members = useResource<Family[]>(`/patients/${patient.id}/family`, revision)
  const params = new URLSearchParams({ limit: '30' })
  for (const [field, value] of Object.entries(filters)) if (value) {
    if (field === 'end') {
      const date = new Date(`${value}T00:00:00Z`)
      date.setUTCDate(date.getUTCDate() + 1)
      params.set(field, wallTime(`${date.toISOString().slice(0, 10)}T00:00`, view.timezone))
    } else {
      params.set(field, field === 'start' ? wallTime(`${value}T00:00`, view.timezone) : value)
    }
  }
  if (cursor) params.set('before', cursor)
  const rows = useResource<Dose[]>(`/patients/${patient.id}/doses?${params}`, revision)
  const update = (field: keyof typeof filters, value: string) => { setFilters({ ...filters, [field]: value }); setCursor(null) }
  return <Card>
    <div className="section-heading"><h2>{t('doses')}</h2>
      {patient.can_manage && <Button variant="secondary" onClick={() => void run(() => download(`/patients/${patient.id}/reports/doses.csv`, 'medcare-dose-report.csv'))}><Download size={17} />{t('export')}</Button>}
    </div>
    <div className="actions">
      {([['today', 1], ['lastWeek', 7], ['lastMonth', 30]] as const).map(([label, days]) => <Button key={label} variant="secondary" onClick={() => {
        const end = dateKey(new Date(), view.timezone)
        const start = new Date(`${end}T00:00:00Z`)
        start.setUTCDate(start.getUTCDate() - days + 1)
        setFilters({ ...filters, start: start.toISOString().slice(0, 10), end }); setCursor(null)
      }}>{t(label)}</Button>)}
    </div>
    <details className="history-filters"><summary>{t('filters')}</summary><div className="form-columns">
      <label>{t('fromDate')}<Input type="date" value={filters.start} onChange={(event) => update('start', event.target.value)} /></label>
      <label>{t('untilDate')}<Input type="date" value={filters.end} onChange={(event) => update('end', event.target.value)} /></label>
      <label>{t('medications')}<select className="input" value={filters.medication} onChange={(event) => update('medication', event.target.value)}>
        <option value="">—</option>{meds.data?.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></label>
      <label>{t('schedule')}<select className="input" value={filters.status} onChange={(event) => update('status', event.target.value)}>
        <option value="">—</option>{Object.entries(statusLabels).map(([status, label]) => <option key={status} value={status}>{t(label)}</option>)}
      </select></label>
      <label>{t('member')}<select className="input" value={filters.confirmed_by} onChange={(event) => update('confirmed_by', event.target.value)}>
        <option value="">—</option>{members.data?.map((item) => <option key={item.user_id} value={item.user_id}>{item.display_name || item.user_id.slice(0, 8)}</option>)}
      </select></label>
    </div></details>
    {rows.error ? <p className="error" role="alert">{t(rows.error)}</p> : <DoseRows {...view} items={rows.data} />}
    <div className="actions">
      {cursor && <Button variant="ghost" onClick={() => setCursor(null)}>{t('activity')}</Button>}
      {rows.data?.length === 30 && <Button variant="secondary" onClick={() => setCursor(rows.data!.at(-1)!.id)}>{t('more')}</Button>}
    </div>
  </Card>
}
