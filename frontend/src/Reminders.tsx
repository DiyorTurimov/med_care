import { Bell, Plus } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { api, json, type Schedule } from './api'
import type { ViewProps } from './App'
import { week } from './i18n'
import { useResource } from './state'
import { Button, Card, Input } from './ui'

type Reminder = Schedule & { medication_name: string }

export function Reminders({ patient, locale, t, revision, run }: ViewProps) {
  const [adding, setAdding] = useState(false)
  const [times, setTimes] = useState(1)
  const [name, setName] = useState('')
  const defaultTimezone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Tashkent'
  const [timezone, setTimezone] = useState(defaultTimezone)
  const [after, setAfter] = useState<string>()
  const path = `/patients/${patient.id}/reminders`
  const entries = useResource<Reminder[]>(`${path}?limit=31${after ? `&after=${after}` : ''}`, revision)
  const days = week(locale)

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const form = event.currentTarget
    const again = (event.nativeEvent as SubmitEvent).submitter?.getAttribute('value') === 'again'
    void run(async () => {
      await api(path, json('POST', {
        name: data.get('name'), times: data.getAll('clock'), timezone: data.get('timezone'),
      }))
      form.reset()
      setName('')
      setTimezone(defaultTimezone)
      setAdding(again)
      setTimes(1)
      setAfter(undefined)
    })
  }

  return <Card>
    <div className="section-heading">
      <h2>{t('activeReminders')}</h2>
      {patient.can_manage && <Button aria-expanded={adding} onClick={() => setAdding(!adding)}>
        <Plus size={17} />{t('addSchedule')}
      </Button>}
    </div>
    {adding && <form className="stack-form reminder-form" onSubmit={save}>
      <label>{t('medicationName')}<Input name="name" value={name} onChange={(event) => setName(event.target.value)} maxLength={120} required autoFocus /></label>
      <label>{t('timesPerDay')}<select className="input" value={times} onChange={(event) => setTimes(Number(event.target.value))}>
        {[1, 2, 3].map((count) => <option key={count} value={count}>{count}</option>)}
      </select></label>
      <div className="form-columns">
        {Array.from({ length: times }, (_, index) => <label key={index}>{t('clock')} {index + 1}
          <Input name="clock" type="time" required />
        </label>)}
      </div>
      <details><summary>{t('timezone')}</summary>
        <label>{t('timezone')}<Input name="timezone" value={timezone} onChange={(event) => setTimezone(event.target.value)} maxLength={80} required /></label>
      </details>
      <div className="actions">
        <Button type="submit">{t('save')}</Button>
        <Button type="submit" value="again" variant="secondary">{t('saveAndAdd')}</Button>
      </div>
    </form>}
    {entries.error ? <p className="error" role="alert">{t(entries.error)}</p> :
      !entries.data ? <p role="status">{t('loading')}</p> :
      !entries.data.length ? <p className="empty">{t('emptyReminders')}</p> :
      <ul className="record-list">{entries.data.slice(0, 30).map((item) => <li key={item.id}>
        <div className="record-leading"><div className="icon-tile"><Bell size={18} /></div><div>
          <strong>{item.medication_name} · {item.local_time.slice(0, 5)}</strong>
          <small>{item.days === 127 ? t('daily') : days.filter((_, index) => item.days & (1 << index)).join(', ')} · {item.timezone}</small>
        </div></div>
        {patient.can_manage && <div className="record-actions">
          <Button variant="secondary" onClick={() => {
            setName(item.medication_name); setTimezone(item.timezone); setAdding(true)
          }}>{t('addTime')}</Button>
          <Button variant="ghost" onClick={() => void run(async () => {
          await api(`/schedules/${item.id}`, json('DELETE'))
          })}>{t('deactivate')}</Button>
        </div>}
      </li>)}</ul>}
    <div className="actions">
      {after && <Button variant="ghost" onClick={() => setAfter(undefined)}>{t('activeReminders')}</Button>}
      {entries.data?.length === 31 && <Button variant="secondary" onClick={() => setAfter(entries.data![29].id)}>{t('more')}</Button>}
    </div>
  </Card>
}
