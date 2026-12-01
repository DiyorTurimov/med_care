import { Archive, Pill, Plus } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { api, json, type Course } from './api'
import type { ViewProps } from './App'
import { week } from './i18n'
import { useResource } from './state'
import { Button, Card, Input } from './ui'

function CourseForm({ item, onClose, ...view }: ViewProps & { item?: Course; onClose: () => void }) {
  const { patient, locale, t, run } = view
  const slot = item?.slots[0]
  const [times, setTimes] = useState(item?.slots.length ? item.slots.map((entry) => entry.local_time.slice(0, 5)) : [''])
  const [continuous, setContinuous] = useState(!slot?.ends_on)
  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const field = (name: string) => String(form.get(name) ?? '').trim() || null
    void run(async () => {
      await api(item ? `/medications/${item.id}/course` : `/patients/${patient.id}/courses`, json(item ? 'PUT' : 'POST', {
        name: field('name'), dosage: field('dosage'), unit: field('unit'), food: field('food'),
        comment: field('comment'), times, timezone: field('timezone'), days: form.getAll('day').map(Number),
        starts_on: field('starts'), ends_on: continuous ? null : field('ends'),
        repeat_minutes: field('repeat') ? Number(field('repeat')) : null, active: form.has('active'),
        repeat_count: Number(field('repeatCount')),
      }))
      onClose()
    })
  }
  return <Card><form onSubmit={save} className="stack-form">
    <label>{t('medicationName')}<Input name="name" maxLength={120} defaultValue={item?.name} required /></label>
    <div className="form-columns">
      <label>{t('dosage')}<Input name="dosage" maxLength={60} defaultValue={item?.dosage} /></label>
      <label>{t('unit')}<Input name="unit" maxLength={40} defaultValue={item?.unit} /></label>
    </div>
    <label>{t('timesPerDay')}<select className="input" value={times.length} onChange={(event) => {
      setTimes(Array.from({ length: Number(event.target.value) }, (_, index) => times[index] ?? ''))
    }}>{Array.from({ length: 12 }, (_, index) => <option key={index}>{index + 1}</option>)}</select></label>
    <div className="form-columns">{times.map((clock, index) => <label key={index}>{t('clock')} {index + 1}
      <Input type="time" value={clock} required onChange={(event) => setTimes(times.map((value, position) => position === index ? event.target.value : value))} />
    </label>)}</div>
    <fieldset className="days"><legend>{t('weekdays')}</legend>
      {week(locale).map((day, index) => <label key={day}><input type="checkbox" name="day" value={index} defaultChecked={Boolean((slot?.days ?? 127) & (1 << index))} />{day}</label>)}
    </fieldset>
    <div className="form-columns">
      <label>{t('courseStart')}<Input type="date" name="starts" defaultValue={slot?.starts_on} /></label>
      {!continuous && <label>{t('courseEnd')}<Input type="date" name="ends" defaultValue={slot?.ends_on} required /></label>}
    </div>
    <label className="checkbox"><input type="checkbox" checked={continuous} onChange={(event) => setContinuous(event.target.checked)} />{t('continuous')}</label>
    <label>{t('food')}<Input name="food" maxLength={120} defaultValue={item?.food} /></label>
    <label>{t('comment')}<textarea className="input" name="comment" maxLength={300} defaultValue={item?.comment} /></label>
    <div className="form-columns">
      <label>{t('timezone')}<Input name="timezone" defaultValue={slot?.timezone ?? view.timezone ?? 'Asia/Tashkent'} required /></label>
      <label>{t('repeatMinutes')}<Input type="number" name="repeat" min={5} max={110} defaultValue={slot?.repeat ? slot.repeat_minutes : undefined} /></label>
      <label>{t('repeatCount')}<Input type="number" name="repeatCount" min={1} max={3} defaultValue={slot?.repeat_count ?? 1} required /></label>
    </div>
    <label className="checkbox"><input type="checkbox" name="active" defaultChecked={item?.active ?? true} />{t('active')}</label>
    <div className="actions"><Button type="submit">{t('save')}</Button><Button variant="ghost" onClick={onClose}>{t('cancel')}</Button></div>
  </form></Card>
}

export function Courses(view: ViewProps & { quickAdd?: boolean }) {
  const { patient, t, revision, run } = view
  const records = useResource<Course[]>(`/patients/${patient.id}/courses`, revision)
  const [editing, setEditing] = useState<Course | 'new' | null>(view.quickAdd ? 'new' : null)
  const [query, setQuery] = useState('')
  const [showArchived, setShowArchived] = useState(false)
  const [archive, setArchive] = useState<string>()
  const visible = records.data?.filter((item) => Boolean(item.archived_at) === showArchived && item.name.toLocaleLowerCase().includes(query.toLocaleLowerCase()))
  return <>
    <Card className="course-toolbar"><Input aria-label={t('search')} placeholder={t('search')} value={query} onChange={(event) => setQuery(event.target.value)} />
      {patient.can_manage && <Button onClick={() => setEditing('new')}><Plus size={17} />{t('addMedication')}</Button>}
      <Button variant="ghost" onClick={() => setShowArchived(!showArchived)}>{t(showArchived ? 'active' : 'archived')}</Button>
    </Card>
    {editing && patient.can_manage && <CourseForm key={editing === 'new' ? editing : editing.id} {...view} item={editing === 'new' ? undefined : editing} onClose={() => setEditing(null)} />}
    {records.error ? <p role="alert">{t(records.error)}</p> : !records.data ? <div className="skeleton" role="status" aria-label={t('loading')} /> : !visible?.length && <Card>{t('emptyMedications')}</Card>}
    {visible?.map((item) => <Card key={item.id}>
      <div className="section-heading"><div className="record-leading">{item.has_photo ? <img loading="lazy" className="avatar-photo" src={`/api/medications/${item.id}/photo?v=${revision}`} alt="" /> : <div className="icon-tile"><Pill size={20} /></div>}
        <div><h2>{item.name}</h2><small>{[item.dosage, item.unit].filter(Boolean).join(' ')}</small></div></div>
        <span className="status">{t(item.active ? 'active' : 'inactive')}</span>
      </div>
      {item.slots.length > 0 && <div className="time-chips">{item.slots.map((slot) => <span key={slot.id}>{slot.local_time.slice(0, 5)}</span>)}</div>}
      {patient.can_manage && !item.archived_at && <div className="actions">
        <Button variant="secondary" onClick={() => setEditing(item)}>{t('edit')}</Button>
        {archive === item.id ? <><Button onClick={() => void run(async () => { await api(`/medications/${item.id}/course`, json('DELETE')); setArchive(undefined) })}>{t('confirmArchive')}</Button>
          <Button variant="ghost" onClick={() => setArchive(undefined)}>{t('cancel')}</Button></> :
          <Button variant="ghost" onClick={() => setArchive(item.id)}><Archive size={16} />{t('archive')}</Button>}
      </div>}
      {patient.can_manage && !item.archived_at && editing && editing !== 'new' && editing.id === item.id && <label>{t('photo')}<Input type="file" accept="image/png,image/jpeg" onChange={(event) => {
        const file = event.target.files?.[0]
        if (file) void run(async () => { await api(`/medications/${item.id}/photo`, { method: 'PUT', body: file }) })
      }} /></label>}
    </Card>)}
  </>
}
