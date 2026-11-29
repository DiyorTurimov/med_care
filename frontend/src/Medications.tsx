import { Pill, Plus } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { api, json, type Medication, type Prescription, type Schedule } from './api'
import type { ViewProps } from './App'
import { formatDate, week } from './i18n'
import { useResource } from './state'
import { Button, Card, Input } from './ui'

function submit(event: FormEvent<HTMLFormElement>) {
  event.preventDefault()
  return new FormData(event.currentTarget)
}

function stockValue(data: FormData) {
  const value = String(data.get('stock') ?? '')
  return value ? Number(value) : null
}

function Schedules({ prescription, ...view }: ViewProps & { prescription: Prescription }) {
  const { t, locale, revision, run } = view
  const path = `/prescriptions/${prescription.id}/schedules`
  const entries = useResource<Schedule[]>(`${path}?limit=100`, revision)
  const days = week(locale)
  return <div className="schedule">
    <p>{prescription.directions}</p>
    <h3>{t('schedule')}</h3>
    {entries.error && <p role="alert">{t(entries.error)}</p>}
    <ul className="record-list">
      {entries.data?.map((item) => <li key={item.id}>
        <div><strong>{item.local_time.slice(0, 5)} · {item.timezone}</strong>
          <small>{days.filter((_, index) => item.days & (1 << index)).join(', ')}{item.active && ` · ${formatDate(item.next_due_at, locale)}`}</small></div>
        {item.active ? <Button variant="ghost" onClick={() => void run(async () => {
          await api(`/schedules/${item.id}`, json('DELETE'))
        })}>{t('deactivate')}</Button> : <span className="status">{t('inactive')}</span>}
      </li>)}
    </ul>
    <details><summary>{t('addSchedule')}</summary>
      <form className="stack-form" onSubmit={(event) => {
        const form = event.currentTarget
        const data = submit(event)
        void run(async () => {
          await api(path, json('POST', {
            local_time: data.get('clock'), timezone: data.get('timezone'),
            days: data.getAll('days').map(Number), repeat: data.has('repeat'),
          }))
          form.reset()
        })
      }}>
        <div className="form-columns">
          <label>{t('clock')}<Input name="clock" type="time" required /></label>
          <label>{t('timezone')}<Input name="timezone" defaultValue={Intl.DateTimeFormat().resolvedOptions().timeZone} maxLength={80} required /></label>
        </div>
        <fieldset className="days"><legend>{t('weekdays')}</legend>
          {days.map((day, index) => <label key={day}><input type="checkbox" name="days" value={index} defaultChecked /> {day}</label>)}
        </fieldset>
        <label className="checkbox"><input name="repeat" type="checkbox" defaultChecked />{t('repeat')}</label>
        <Button type="submit">{t('save')}</Button>
      </form>
    </details>
  </div>
}

function MedicationDetails({ medication, ...view }: ViewProps & { medication: Medication }) {
  const { t, run, revision } = view
  const path = `/medications/${medication.id}/prescriptions`
  const entries = useResource<Prescription[]>(`${path}?limit=100`, revision)
  return <div className="detail-area">
    <form className="inline-form" onSubmit={(event) => {
      const data = submit(event)
      void run(async () => { await api(`/medications/${medication.id}/stock`, json('PUT', { stock: stockValue(data) })) })
    }}>
      <label>{t('stock')}<Input name="stock" type="number" min={0} max={1000000} defaultValue={medication.stock ?? ''} /></label>
      <Button type="submit" variant="secondary">{t('updateStock')}</Button>
    </form>
    {entries.error && <p role="alert">{t(entries.error)}</p>}
    {entries.data?.map((entry) => <Schedules key={entry.id} {...view} prescription={entry} />)}
    <form className="stack-form" onSubmit={(event) => {
      const form = event.currentTarget
      const data = submit(event)
      void run(async () => {
        await api(path, json('POST', { directions: data.get('directions') }))
        form.reset()
      })
    }}>
      <label>{t('directions')}<textarea className="input" name="directions" maxLength={300} required /></label>
      <Button variant="secondary" type="submit">{t('addPrescription')}</Button>
    </form>
  </div>
}

export function Medications(view: ViewProps) {
  const { t, patient, revision, run } = view
  const [adding, setAdding] = useState(false)
  const [expanded, setExpanded] = useState<string>()
  const [after, setAfter] = useState<string>()
  const path = `/patients/${patient.id}/medications`
  const entries = useResource<Medication[]>(`${path}?limit=30${after ? `&after=${after}` : ''}`, revision)
  return <>
    {patient.can_manage && <Card className="form-card"><div className="section-heading">
      <h2>{t('medications')}</h2><Button onClick={() => setAdding(!adding)} aria-expanded={adding}><Plus size={17} />{t('addMedication')}</Button></div>
      {adding && <form className="inline-form" onSubmit={(event) => {
        const data = submit(event)
        void run(async () => {
          await api(path, json('POST', { name: data.get('name'), stock: stockValue(data) }))
          setAdding(false); setAfter(undefined)
        })
      }}>
        <label>{t('medicationName')}<Input name="name" required maxLength={120} /></label>
        <label>{t('stock')}<Input name="stock" type="number" min={0} max={1000000} /></label>
        <Button type="submit">{t('save')}</Button>
      </form>}
    </Card>}
    {entries.error && <p className="error" role="alert">{t(entries.error)}</p>}
    {!entries.data && !entries.error && <p role="status">{t('loading')}</p>}
    {entries.data?.length === 0 && <Card><p className="empty">{t('emptyMedications')}</p></Card>}
    {entries.data?.map((medication) => <Card key={medication.id}>
      <div className="section-heading">
        <div className="record-leading"><div className="icon-tile"><Pill size={20} /></div>
          <div><h2>{medication.name}</h2><small>{medication.stock === null ? t('stockUnknown') : `${t('stock')}: ${medication.stock}`}</small></div></div>
        <div className="record-actions">
          {medication.stock !== null && medication.stock <= 3 && <span className="status">{t('lowStock')}</span>}
          {patient.can_manage && <Button variant="secondary" aria-expanded={expanded === medication.id} onClick={() => setExpanded(expanded === medication.id ? undefined : medication.id)}>{t('schedule')}</Button>}
        </div>
      </div>
      {expanded === medication.id && <MedicationDetails {...view} medication={medication} />}
    </Card>)}
    <div className="actions">
      {after && <Button variant="ghost" onClick={() => setAfter(undefined)}>{t('medications')}</Button>}
      {entries.data?.length === 30 && <Button variant="secondary" onClick={() => setAfter(entries.data!.at(-1)!.id)}>{t('more')}</Button>}
    </div>
  </>
}
