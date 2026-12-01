import { Download, FileText, Plus, Sparkles, Trash, UploadCloud, UserRound } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { api, download, json, type Diary, type DocumentRecord, type Family, type Locale, type Patient } from './api'
import type { Run, ViewProps } from './App'
import { formatDate, type Translate } from './i18n'
import { useResource } from './state'
import { Button, Card, Input } from './ui'
import { MemberSchedule, roles } from './MemberSchedule'

function onForm(event: FormEvent<HTMLFormElement>) {
  event.preventDefault()
  return { form: event.currentTarget, data: new FormData(event.currentTarget) }
}

function Empty({ loading, message }: { loading: boolean; message: string }) {
  return <p className="empty" role={loading ? 'status' : undefined}>{message}</p>
}

export function DiaryView({ patient, t, locale, revision, run }: ViewProps) {
  const path = `/patients/${patient.id}/diary`
  const [before, setBefore] = useState<string>()
  const entries = useResource<Diary[]>(`${path}?limit=30${before ? `&before=${before}` : ''}`, revision)
  return <>
    <Card className="form-card"><h2>{t('addNote')}</h2><form className="stack-form" onSubmit={(event) => {
      const { form, data } = onForm(event)
      void run(async () => { await api(path, json('POST', { note: data.get('note') })); form.reset(); setBefore(undefined) })
    }}>
      <label>{t('note')}<textarea name="note" className="input" maxLength={2000} required /></label>
      <Button type="submit"><Plus size={17} />{t('addNote')}</Button>
    </form></Card>
    <Card><h2>{t('diary')}</h2>
      {entries.error ? <p className="error" role="alert">{t(entries.error)}</p> :
        !entries.data?.length ? <Empty loading={!entries.data} message={t(entries.data ? 'emptyDiary' : 'loading')} /> :
        <ul className="record-list">{entries.data.map((item) => <li key={item.id}><div className="note">
          <small>{formatDate(item.created_at, locale)}</small><p>{item.note}</p></div></li>)}</ul>}
      <div className="actions">
        {before && <Button variant="ghost" onClick={() => setBefore(undefined)}>{t('activity')}</Button>}
        {entries.data?.length === 30 && <Button variant="secondary" onClick={() => setBefore(entries.data!.at(-1)!.id)}>{t('more')}</Button>}
      </div>
    </Card>
  </>
}

export function Documents({ patient, locale, t, revision, run }: ViewProps) {
  const path = `/patients/${patient.id}/documents`
  const [after, setAfter] = useState<string>()
  const entries = useResource<DocumentRecord[]>(`${path}?limit=30${after ? `&after=${after}` : ''}`, revision)
  const [remove, setRemove] = useState<string>()
  return <>
    <Card className="form-card"><h2>{t('upload')}</h2><form className="inline-form" onSubmit={(event) => {
      const { form, data } = onForm(event)
      const file = data.get('document')
      if (!(file instanceof File) || !file.size) return
      void run(async () => {
        await api(`/documents?patient_id=${patient.id}`, {
          method: 'POST',
          headers: { 'Content-Type': file.type, 'X-Document-Name': encodeURIComponent(file.name) },
          body: file,
        })
        form.reset(); setAfter(undefined)
      })
    }}>
      <label>{t('chooseFile')}<Input name="document" type="file" accept=".pdf,.png,.jpeg,.jpg,application/pdf,image/png,image/jpeg" required /></label>
      <Button type="submit"><UploadCloud size={17} />{t('upload')}</Button>
    </form></Card>
    <Card><h2>{t('documents')}</h2>
      {entries.error ? <p className="error" role="alert">{t(entries.error)}</p> :
        !entries.data?.length ? <Empty loading={!entries.data} message={t(entries.data ? 'emptyDocuments' : 'loading')} /> :
        <ul className="record-list">{entries.data.map((item) => <li key={item.id}>
          <div className="record-leading"><div className="icon-tile"><FileText size={20} /></div>
            <div><strong>{item.name}</strong><small>{formatDate(item.created_at, locale)} · {(item.size / 1024).toFixed(1)} KB</small></div></div>
          <div className="record-actions">
            <Button variant="secondary" onClick={() => void run(() => download(`/documents/${item.id}`, item.name))}><Download size={17} />{t('download')}</Button>
            {remove === item.id ? <>
              <Button onClick={() => void run(async () => { await api(`/documents/${item.id}`, json('DELETE')); setRemove(undefined) })}>{t('confirmDelete')}</Button>
              <Button variant="ghost" onClick={() => setRemove(undefined)}>{t('cancel')}</Button>
            </> : <Button variant="ghost" onClick={() => setRemove(item.id)}><Trash size={16} />{t('remove')}</Button>}
          </div>
        </li>)}</ul>}
      <div className="actions">
        {after && <Button variant="ghost" onClick={() => setAfter(undefined)}>{t('documents')}</Button>}
        {entries.data?.length === 30 && <Button variant="secondary" onClick={() => setAfter(entries.data!.at(-1)!.id)}>{t('more')}</Button>}
      </div>
    </Card>
  </>
}

export function FamilyView({ patient, revision, t, locale, run, onAccepted }: {
  patient?: Patient; revision: number; t: Translate; locale: Locale; run: Run; onAccepted: () => Promise<void>
}) {
  const [code, setCode] = useState<string>()
  const [copied, setCopied] = useState(false)
  const [editing, setEditing] = useState<string>()
  const [revoking, setRevoking] = useState<string>()
  const path = patient ? `/patients/${patient.id}/family` : null
  const members = useResource<Family[]>(path, revision)
  const bot = useResource<{ username?: string }>('/telegram', 0)
  return <div className="section-grid">
    <Card className="form-card"><h2>{t('accept')}</h2><form className="stack-form" onSubmit={(event) => {
      const { form, data } = onForm(event)
      void run(async () => {
        await api('/family/accept', json('POST', { code: String(data.get('code')).trim(), name: String(data.get('name')).trim() || null }))
        await onAccepted(); form.reset()
      })
    }}>
      <label>{t('inviteCode')}<Input name="code" minLength={43} maxLength={43} required /></label>
      <label>{t('profileName')}<Input name="name" maxLength={100} /></label>
      <Button type="submit">{t('accept')}</Button>
    </form></Card>
    {path && patient?.can_manage && <Card className="form-card"><h2>{t('invite')}</h2><form className="stack-form" onSubmit={(event) => {
      const { form, data } = onForm(event)
      void run(async () => {
        const telegramId = String(data.get('telegram_id')).trim()
        const role = data.get('role')
        const result = await api<{ code: string }>(`/patients/${patient!.id}/invites`, json('POST', {
          notify: data.has('notify'), ...(telegramId ? { telegram_id: Number(telegramId) } : {}),
          ...(role !== 'MEMBER' ? { role } : {}),
        }))
        form.reset(); setCode(result.code); setCopied(false)
      })
    }}>
      <label className="checkbox"><input name="consent" type="checkbox" required />{t('inviteConsent')}</label>
      <label>Telegram ID<Input name="telegram_id" inputMode="numeric" pattern="[1-9][0-9]{0,15}" maxLength={16} /></label>
      <label>{t('role')}<select className="input" name="role" defaultValue="MEMBER">{roles.filter((role) => role !== 'ADMIN' || patient.role === 'OWNER').map((role) => <option key={role}>{role}</option>)}</select></label>
      <small>{t('inviteTelegramId')}</small>
      <label className="checkbox"><input name="notify" type="checkbox" defaultChecked />{t('inviteNotify')}</label>
      <Button type="submit">{t('invite')}</Button>
    </form>{code && <div className="notice stack-form">
      <p>{t('inviteReady')}</p>
      {bot.data?.username && <a className="button button-secondary" target="_blank" rel="noopener noreferrer" href={`https://t.me/${bot.data.username}?start=join_${code}`}>{t('shareInvite')}</a>}
      <Input aria-label={t('inviteCode')} value={code} readOnly onFocus={(event) => event.target.select()} />
      {navigator.clipboard?.writeText && <Button variant="secondary" onClick={() => {
        void navigator.clipboard.writeText(code).then(() => setCopied(true)).catch(() => {
          // The read-only field is selectable when the Telegram WebView blocks clipboard access.
        })
      }}>{t('copyCode')}</Button>}
      {copied && <p role="status">{t('codeCopied')}</p>}
    </div>}</Card>}
    {path && <Card className="section-wide"><h2>{t('family')}</h2>
      {members.error ? <p className="error" role="alert">{t(members.error)}</p> :
        !members.data?.length ? <Empty loading={!members.data} message={t(members.data ? 'emptyFamily' : 'loading')} /> :
        <ul className="record-list">{members.data.map((member) => <li key={member.user_id} className={editing === member.user_id ? 'member-open' : undefined}>
          <div className="record-leading"><div className="icon-tile"><UserRound size={19} /></div><div>
            <strong>{member.display_name || member.user_id.slice(0, 8)}</strong>
            <small>{member.role} · {t(member.notify ? 'receivesReminders' : 'accessOnly')}</small>
            {member.telegram_connected !== undefined && <small>{t(member.telegram_connected ? 'connected' : 'notConnected')}</small>}</div></div>
          {patient?.can_manage && member.role !== 'OWNER' && (patient.role === 'OWNER' || member.role !== 'ADMIN') && <>
            <div className="actions">
              <Button variant="secondary" onClick={() => setEditing(editing === member.user_id ? undefined : member.user_id)}>{t('edit')}</Button>
              {revoking === member.user_id ? <>
                <Button onClick={() => void run(async () => { await api(`${path}/${member.user_id}`, json('DELETE')); setRevoking(undefined) })}>{t('revoke')}</Button>
                <Button variant="ghost" onClick={() => setRevoking(undefined)}>{t('cancel')}</Button>
              </> : <Button variant="ghost" onClick={() => setRevoking(member.user_id)}>{t('revoke')}</Button>}
            </div>
            {editing === member.user_id && <MemberSchedule key={member.user_id} member={member} path={`${path}/${member.user_id}`} t={t} locale={locale} run={run} owner={patient.role === 'OWNER'} onClose={() => setEditing(undefined)} />}
          </>}
        </li>)}</ul>}
    </Card>}
  </div>
}

export function Assistant({ t, run }: { t: Translate; run: Run }) {
  const [external, setExternal] = useState(false)
  const [questions, setQuestions] = useState<string[]>([])
  const status = useResource<{ external_available: boolean }>('/assistant', 0)
  return <div className="section-grid">
    <Card className="form-card"><div className="icon-tile"><Sparkles size={22} /></div>
      <h2>{t('assistant')}</h2><p className="muted">{t('assistantHint')}</p>
      <form className="stack-form" onSubmit={(event) => {
        const { form, data } = onForm(event)
        const consent = form.elements.namedItem('consent')
        if (consent instanceof HTMLInputElement) consent.checked = false
        void run(async () => {
          const result = await api<{ questions: string[] }>('/assistant/questions', json('POST', {
            topic: data.get('topic'), external, consent: data.has('consent'),
            context: external ? data.get('context') : null,
          }))
          setQuestions(result.questions)
          const context = form.elements.namedItem('context')
          if (context instanceof HTMLTextAreaElement) context.value = ''
        })
      }}>
        <label>{t('assistantTopic')}<select className="input" name="topic">
          <option value="symptoms">{t('symptoms')}</option><option value="treatment">{t('treatment')}</option><option value="monitoring">{t('monitoring')}</option>
        </select></label>
        {status.data?.external_available && <label className="checkbox"><input type="checkbox" checked={external} onChange={(event) => setExternal(event.target.checked)} />{t('external')}</label>}
        {external && <>
          <label>{t('assistantContext')}<textarea className="input" name="context" maxLength={1000} required /></label>
          <label className="checkbox"><input name="consent" type="checkbox" required />{t('externalConsent')}</label>
        </>}
        <Button type="submit">{t('prepare')}</Button>
      </form>
    </Card>
    {questions.length > 0 && <Card><h2>{t('prepare')}</h2><ol className="questions">{questions.map((question) => <li key={question}>{question}</li>)}</ol></Card>}
  </div>
}
