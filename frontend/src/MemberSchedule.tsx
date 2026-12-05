import { useState } from 'react'
import { api, json, type Family, type Locale, type MemberRole, type Rules, type Window } from './api'
import type { Run } from './App'
import { week, type Translate } from './i18n'
import { Button, Input } from './ui'
import { wallTime } from './localTime'

const roles = ['ADMIN', 'PATIENT', 'MEMBER', 'HELPER'] as const

function Windows({ value, set, t }: { value: Window[]; set: (value: Window[]) => void; t: Translate }) {
  return <>
    {value.map((interval, index) => <div className="interval" key={index}>
      {(['start', 'end'] as const).map((name) => <Input key={name} type="time" required aria-label={t(name === 'start' ? 'fromDate' : 'untilDate')}
        value={interval[name].slice(0, 5)} onChange={(event) => set(value.map((item, position) => position === index ? { ...item, [name]: event.target.value } : item))} />)}
      <Button variant="ghost" onClick={() => set(value.filter((_, position) => position !== index))}>{t('remove')}</Button>
    </div>)}
    {value.length < 8 && <Button variant="secondary" onClick={() => set([...value, { start: '', end: '' }])}>{t('addTime')}</Button>}
  </>
}

export function MemberSchedule({ member, path, t, locale, run, onClose, owner, personal }: {
  member: Family; path: string; t: Translate; locale: Locale; run: Run; onClose: () => void; owner: boolean; personal?: boolean
}) {
  const [role, setRole] = useState<MemberRole>(member.role === 'OWNER' || member.role === 'RECIPIENT' ? 'MEMBER' : member.role ?? 'MEMBER')
  const [rules, setRules] = useState<Rules>({
    timezone: 'Asia/Tashkent', week: {}, overrides: {}, ...member.rules,
    mode: member.notify ? member.rules?.mode ?? 'ALWAYS' : 'DISABLED',
  })
  const [date, setDate] = useState('')
  const [preview, setPreview] = useState('')
  const [allowed, setAllowed] = useState<boolean>()
  const [pause, setPause] = useState('')
  const currentRules = () => ({ ...rules, pause_until: pause ? wallTime(pause, rules.timezone) : rules.pause_until })
  function setOverride(day: string, value: Window[]) {
    setRules({ ...rules, overrides: { ...rules.overrides, [day]: value } })
  }
  function todayKey() {
    try {
      return new Intl.DateTimeFormat('sv-SE', { timeZone: rules.timezone, dateStyle: 'short' }).format(new Date())
    } catch {
      return ''
    }
  }
  return <form className="stack-form member-editor" onSubmit={(event) => {
    event.preventDefault()
    void run(async () => {
      const next = currentRules()
      await api(path, json('PUT', personal ? next : { role, rules: next }))
      onClose()
    })
  }}>
    {!personal && <label>{t('role')}<select className="input" value={role} onChange={(event) => setRole(event.target.value as MemberRole)}>
      {roles.filter((value) => owner || value !== 'ADMIN').map((value) => <option key={value}>{value}</option>)}
    </select></label>}
    <label>{t('deliveryMode')}<select className="input" value={rules.mode} onChange={(event) => setRules({ ...rules, mode: event.target.value as Rules['mode'] })}>
      <option value="ALWAYS">{t('always')}</option><option value="SCHEDULED">{t('scheduledMode')}</option><option value="DISABLED">{t('inactive')}</option>
    </select></label>
    <label>{t('timezone')}<Input value={rules.timezone} required onChange={(event) => setRules({ ...rules, timezone: event.target.value })} /></label>
    {rules.mode === 'SCHEDULED' && <fieldset className="stack-form"><legend>{t('weekdays')}</legend>
      <Button variant="secondary" onClick={() => setRules({ ...rules, week: Object.fromEntries(week(locale).map((_, index) => [index, rules.week[0] ?? []])) })}>{t('copyWeek')}</Button>
      {week(locale).map((day, index) => <div className="schedule-day" key={day}><strong>{day}</strong>
        <Windows value={rules.week[index] ?? []} set={(value) => setRules({ ...rules, week: { ...rules.week, [index]: value } })} t={t} />
      </div>)}
    </fieldset>}
    <fieldset className="stack-form"><legend>{t('vacation')}</legend><div className="form-columns">
      <label>{t('fromDate')}<Input type="date" value={rules.vacation_start ?? ''} onChange={(event) => setRules({ ...rules, vacation_start: event.target.value || null })} /></label>
      <label>{t('untilDate')}<Input type="date" value={rules.vacation_end ?? ''} onChange={(event) => setRules({ ...rules, vacation_end: event.target.value || null })} /></label>
    </div></fieldset>
    <label>{t('pauseUntil')}<Input type="datetime-local" value={pause} onChange={(event) => setPause(event.target.value)} /></label>
    {rules.pause_until && <Button variant="ghost" onClick={() => { setPause(''); setRules({ ...rules, pause_until: null }) }}>{t('remove')} · {rules.pause_until}</Button>}
    <div className="actions">
      <Button variant="secondary" onClick={() => { const day = todayKey(); if (day) { setDate(day); setOverride(day, []) } }}>{t('todayOff')}</Button>
      <Button variant="secondary" onClick={() => {
        const day = todayKey()
        if (day) {
          const start = rules.week[new Date(`${day}T00:00:00Z`).getUTCDay() === 0 ? 6 : new Date(`${day}T00:00:00Z`).getUTCDay() - 1]?.[0]?.start ?? '00:00'
          setDate(day); setOverride(day, start.slice(0, 5) < '17:00' ? [{ start, end: '17:00' }] : [])
        }
      }}>{t('todayUntil')}</Button>
    </div>
    <label>{t('dateOverride')}<Input type="date" value={date} onChange={(event) => setDate(event.target.value)} /></label>
    {date && <div className="schedule-day">
      <Windows value={rules.overrides[date] ?? []} set={(value) => setOverride(date, value)} t={t} />
      <Button variant="ghost" onClick={() => setOverride(date, [])}>{t('todayOff')}</Button>
      {date in rules.overrides && <Button variant="ghost" onClick={() => {
        const next = { ...rules.overrides }; delete next[date]; setRules({ ...rules, overrides: next })
      }}>{t('remove')}</Button>}
    </div>}
    <label>{t('preview')}<Input type="datetime-local" value={preview} onChange={(event) => { setPreview(event.target.value); setAllowed(undefined) }} /></label>
    <Button variant="secondary" disabled={!preview} onClick={() => void run(async () => {
      const result = await api<{ allowed: boolean }>(`${path}/preview`, json('POST', { rules: currentRules(), at: wallTime(preview, rules.timezone) }))
      setAllowed(result.allowed)
    })}>{t('preview')}</Button>
    {allowed !== undefined && <p role="status">{t(allowed ? 'allowed' : 'denied')}</p>}
    <div className="actions"><Button type="submit">{t('save')}</Button><Button variant="ghost" onClick={onClose}>{t('cancel')}</Button></div>
  </form>
}
