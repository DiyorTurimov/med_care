import {
  Activity, Bell, CalendarDays, ChevronDown, CircleCheck, ClipboardList, FileText, HeartHandshake,
  LayoutGrid, LockKeyhole, LogOut, Menu, Pill, Plus, Settings, ShieldCheck, Sparkles, Users, X,
} from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import { api, ApiError, json, type Locale, type Patient, type Preferences, type Rules } from './api'
import { translator, type Label, type Translate } from './i18n'
import { errorLabel, useResource } from './state'
import { Button, Card, Input, cn } from './ui'
import { Dashboard, DoseHistory } from './Dashboard'
import { Medications } from './Medications'
import { Courses } from './Courses'
import { Reminders } from './Reminders'
import { Assistant, DiaryView, Documents, FamilyView } from './Sections'
import { MemberSchedule } from './MemberSchedule'

const sections = [
  { id: 'overview', Icon: LayoutGrid }, { id: 'reminders', Icon: Bell }, { id: 'doses', Icon: CalendarDays },
  { id: 'medications', Icon: Pill }, { id: 'stock', Icon: ClipboardList }, { id: 'diary', Icon: ClipboardList },
  { id: 'documents', Icon: FileText }, { id: 'family', Icon: Users },
  { id: 'assistant', Icon: Sparkles }, { id: 'settings', Icon: Settings },
] as const
type Section = typeof sections[number]['id']
export type Run = (operation: () => Promise<void>) => Promise<void>
export type ViewProps = { patient: Patient; locale: Locale; t: Translate; revision: number; run: Run; timezone?: string }

const localeOptions = [
  { value: 'ru', label: 'Русский' }, { value: 'uz-Latn', label: 'O‘zbekcha' },
  { value: 'uz-Cyrl', label: 'Ўзбекча' },
] as const

function Brand() {
  return <div className="brand"><img src="/icon.svg" alt="" width="42" height="42" /><span>Family <strong>Health</strong></span></div>
}

function Language({ t, locale, onChange }: { t: Translate; locale: Locale; onChange: (locale: Locale) => void }) {
  return <label className="select-wrap">
    <span className="sr-only">{t('language')}</span>
    <select className="input" value={locale} onChange={(event) => onChange(event.target.value as Locale)}>
      {localeOptions.map((language) => <option key={language.value} value={language.value}>{language.label}</option>)}
    </select>
    <ChevronDown aria-hidden size={16} />
  </label>
}

function Login({ t, locale, setLocale, onLogin, error, busy }: {
  t: Translate; locale: Locale; setLocale: (value: Locale) => void; onLogin: (code: string) => void; error?: Label; busy: boolean
}) {
  return <main className="sign-in">
    <header className="sign-in-header"><Brand /><Language t={t} locale={locale} onChange={setLocale} /></header>
    <div className="sign-in-content">
      <section className="sign-in-story">
        <div className="hero-emblem" aria-hidden><HeartHandshake size={86} strokeWidth={1.05} /></div>
        <div><p className="eyebrow"><ShieldCheck size={17} /> {t('workspace')}</p>
          <h1>{t('welcome')}</h1><p className="hero-copy">{t('description')}</p>
        </div>
      </section>
      <Card className="sign-in-form">
        <div className="icon-tile"><LockKeyhole size={24} /></div>
        <h2>{t('loginTitle')}</h2>
        <p className="muted">{t('loginHint')}</p>
        <form onSubmit={(event) => {
          event.preventDefault()
          onLogin(String(new FormData(event.currentTarget).get('code')).trim())
        }}>
          <label>{t('loginCode')}<Input name="code" autoComplete="one-time-code" minLength={43} maxLength={43} required /></label>
          {error && <p className="error" role="alert">{t(error)}</p>}
          <Button type="submit" disabled={busy}>{t(busy ? 'loading' : 'login')}</Button>
        </form>
      </Card>
    </div>
    <footer className="sign-in-footer"><LockKeyhole size={16} /> MedCare Family</footer>
  </main>
}

function SettingsView({ t, prefs, onSave }: { t: Translate; prefs: Preferences; onSave: (prefs: Preferences) => void }) {
  const [value, setValue] = useState(prefs)
  return <Card className="form-card">
    <h2>{t('settings')}</h2>
    <label className="checkbox"><input type="checkbox" checked={value.senior_mode} onChange={(event) => setValue({ ...value, senior_mode: event.target.checked })} />
      <span><strong>{t('senior')}</strong></span></label>
    <label>{t('theme')}<select className="input" value={value.theme ?? 'system'} onChange={(event) => setValue({ ...value, theme: event.target.value as Preferences['theme'] })}>
      <option value="system">{t('systemTheme')}</option><option value="light">{t('lightTheme')}</option><option value="dark">{t('darkTheme')}</option>
    </select></label>
    <label>{t('timezone')}<Input value={value.timezone ?? 'Asia/Tashkent'} onChange={(event) => setValue({ ...value, timezone: event.target.value })} /></label>
    <Button onClick={() => onSave(value)}>{t('save')}</Button>
  </Card>
}

export function App() {
  const [prefs, setPrefs] = useState<Preferences | null>(null)
  const [locale, setLocale] = useState<Locale>('ru')
  const [profiles, setProfiles] = useState<Patient[]>([])
  const [patientId, setPatientId] = useState('')
  const [tab, setTab] = useState<Section>('overview')
  const [pending, setPending] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Label>()
  const [revision, setRevision] = useState(0)
  const [adding, setAdding] = useState(false)
  const [menu, setMenu] = useState(false)
  const [quickAdd, setQuickAdd] = useState(false)
  const [profileEdit, setProfileEdit] = useState(false)
  const [archive, setArchive] = useState(false)
  const [leaving, setLeaving] = useState(false)
  const [saved, setSaved] = useState(0)
  const [online, setOnline] = useState(navigator.onLine)
  const [telegram, setTelegram] = useState<typeof import('@twa-dev/sdk').default | null>(null)
  const [telegramTheme, setTelegramTheme] = useState<string>()
  const [editingNotices, setEditingNotices] = useState(false)
  const notices = useResource<Rules>(prefs && tab === 'settings' && editingNotices ? '/me/notifications' : null, revision)
  const t = translator(locale)

  async function loadProfiles() {
    const page = await api<Patient[]>('/patients?limit=100')
    setProfiles(page)
    setPatientId((previous) => page.some((item) => item.id === previous) ? previous : page[0]?.id ?? '')
  }

  async function loadSession() {
    const user = await api<Preferences>('/me')
    await loadProfiles()
    setPrefs(user)
    setLocale(user.locale)
  }

  useEffect(() => {
    async function boot() {
      const telegramPresent = /(?:^|[&#])tgWebAppData=/.test(window.location.hash)
        || Boolean((window as Window & { Telegram?: { WebApp?: { initData?: string } } }).Telegram?.WebApp?.initData)
      const telegram = telegramPresent
        ? await import('@twa-dev/sdk').then(({ default: webApp }) => {
            webApp.ready()
            webApp.expand()
            setTelegram(webApp)
            try { sessionStorage.removeItem('__telegram__initParams') } catch { /* Storage can be disabled. */ }
            return webApp
          }).catch(() => null)
        : null
      try {
        await loadSession()
      } catch (err) {
        if (!(err instanceof ApiError && err.status === 401)) {
          setError(errorLabel(err))
          return
        }
        const devLogin = import.meta.env.DEV && new URLSearchParams(location.search).get('dev_login') === '1'
        if (!telegram?.initData && !devLogin) return
        try {
          if (telegram?.initData) await api('/auth/telegram', json('POST', { init_data: telegram.initData }))
          else await api('/auth/development', json('POST'))
          await loadSession()
        } catch (error) {
          setError(errorLabel(error))
        }
      } finally {
        setPending(false)
      }
    }
    void boot()
  }, [])

  useEffect(() => { document.documentElement.lang = locale }, [locale])
  useEffect(() => { document.documentElement.classList.toggle('senior', Boolean(prefs?.senior_mode)) }, [prefs?.senior_mode])
  useEffect(() => {
    document.documentElement.dataset.theme = !prefs?.theme || prefs.theme === 'system' ? telegramTheme ?? 'system' : prefs.theme
  }, [prefs?.theme, telegramTheme])
  useEffect(() => {
    if (!telegram) return
    const theme = () => setTelegramTheme(telegram.colorScheme)
    const back = () => { setTab('overview'); setMenu(false) }
    theme()
    telegram.onEvent('themeChanged', theme)
    telegram.BackButton.onClick(back)
    if (tab === 'overview') telegram.BackButton.hide()
    else telegram.BackButton.show()
    return () => { telegram.offEvent('themeChanged', theme); telegram.BackButton.offClick(back) }
  }, [telegram, tab])
  useEffect(() => {
    const refresh = () => {
      setOnline(navigator.onLine)
      if (navigator.onLine && !document.hidden) setRevision((previous) => previous + 1)
    }
    const timer = window.setInterval(() => {
      if (navigator.onLine && !document.hidden && ['overview', 'doses'].includes(tab)) refresh()
    }, 30_000)
    window.addEventListener('online', refresh)
    window.addEventListener('offline', refresh)
    document.addEventListener('visibilitychange', refresh)
    return () => {
      clearInterval(timer)
      window.removeEventListener('online', refresh)
      window.removeEventListener('offline', refresh)
      document.removeEventListener('visibilitychange', refresh)
    }
  }, [tab])
  useEffect(() => {
    if (!saved) return
    const timer = window.setTimeout(() => setSaved(0), 2200)
    return () => clearTimeout(timer)
  }, [saved])

  const run: Run = async (operation) => {
    setError(undefined)
    setBusy(true)
    try {
      await operation()
      setRevision((previous) => previous + 1)
      setSaved(Date.now())
      try { telegram?.HapticFeedback.notificationOccurred('success') } catch { /* Older clients can omit haptics. */ }
    } catch (failure) {
      if (prefs && failure instanceof ApiError && failure.status === 401) {
        setPrefs(null)
        setProfiles([])
        setPatientId('')
      }
      setError(errorLabel(failure))
    } finally {
      setBusy(false)
    }
  }

  function savePreferences(value: Preferences) {
    void run(async () => {
      setPrefs(await api<Preferences>('/me', json('PUT', value)))
      setLocale(value.locale)
    })
  }

  if (pending) return <main className="splash"><Brand /><p role="status">{t('loading')}</p></main>
  if (!prefs) return <Login t={t} locale={locale} setLocale={setLocale} error={error} busy={busy} onLogin={(code) => {
    void run(async () => { await api('/auth/browser', json('POST', { code })); await loadSession() })
  }} />

  const patient = profiles.find((item) => item.id === patientId)
  const activeTab = patient && !patient.can_manage && ['diary', 'documents'].includes(tab) ? 'overview' : tab
  const allowedSections = sections.filter((item) => patient?.can_manage || !['diary', 'documents'].includes(item.id))
  const view = patient ? { patient, locale, t, revision, run, timezone: prefs.timezone } : null
  function newPatient(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    void run(async () => {
      const data = { name: form.get('name'), avatar: form.get('avatar') || null }
      if (profileEdit && patient) {
        await api(`/patients/${patient.id}`, json('PUT', data))
        await loadProfiles()
        setProfileEdit(false)
        return
      }
      const result = await api<Patient>('/patients', json('POST', data))
      await loadProfiles()
      setPatientId(result.id)
      setAdding(false)
      setTab('overview')
    })
  }

  return <div className="app-shell">
    <aside className={cn('sidebar', menu && 'sidebar-open')}>
      <Brand />
      <nav aria-label={t('menu')}>
        {allowedSections.map(({ id, Icon }) => <button key={id} type="button" className={cn('nav-item', activeTab === id && 'nav-active')} aria-current={activeTab === id ? 'page' : undefined} onClick={() => { setTab(id); setMenu(false) }}>
          <Icon size={20} aria-hidden /> {t(id)}
        </button>)}
      </nav>
      <div className="sidebar-bottom">
        <button type="button" className="nav-item" disabled={busy} onClick={() => void run(async () => {
          await api('/auth/logout', json('POST'))
          setPrefs(null); setProfiles([]); setPatientId(''); setTab('overview')
        })}><LogOut size={20} /> {t('logout')}</button>
      </div>
    </aside>
    {menu && <button className="mobile-overlay" aria-label={t('cancel')} onClick={() => setMenu(false)} />}
    <main className="workspace" aria-busy={busy}>
      <header className="topbar">
        <Button variant="ghost" className="mobile-menu" aria-label={t('menu')} aria-expanded={menu} onClick={() => setMenu(!menu)}><Menu size={23} /></Button>
        <div className="breadcrumb"><Activity size={17} /> Family Health</div>
        <div className="toolbar">
          {profiles.length > 0 && <label className="select-wrap profile-select"><span className="sr-only">{t('profiles')}</span>
            <select className="input" value={patientId} onChange={(event) => { setPatientId(event.target.value); setError(undefined); setProfileEdit(false); setArchive(false); setQuickAdd(false); setLeaving(false) }}>
              {profiles.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select><ChevronDown size={16} aria-hidden />
          </label>}
          <Language t={t} locale={locale} onChange={(next) => savePreferences({ ...prefs, locale: next })} />
          <Button variant="ghost" aria-label={t('settings')} onClick={() => setTab('settings')}><Settings size={19} /></Button>
        </div>
      </header>
      <div className="workspace-body">
        <div className="page-heading"><div><h1>{t(activeTab)}</h1>
          {patient && <p>{patient.avatar || <span className="profile-dot" />} {patient.name} <span>·</span> {t(patient.role === 'OWNER' ? 'ownProfile' : 'sharedProfile')}</p>}</div>
          <Button variant="secondary" onClick={() => setAdding(!adding)}><Plus size={18} /> {t('addProfile')}</Button>
        </div>
        {(adding || profileEdit) && <Card className="form-card"><form key={profileEdit ? patient?.id : 'new'} onSubmit={newPatient} className="inline-form">
          <label>{t('profileName')}<Input name="name" maxLength={100} defaultValue={profileEdit ? patient?.name : undefined} required autoFocus /></label>
          <label>{t('avatar')}<Input name="avatar" maxLength={12} defaultValue={profileEdit ? patient?.avatar : undefined} /></label>
          <Button type="submit" disabled={busy}>{t(profileEdit ? 'save' : 'add')}</Button>
          <Button variant="ghost" onClick={() => { setAdding(false); setProfileEdit(false) }} aria-label={t('cancel')}><X size={18} /></Button>
        </form></Card>}
        {!online && <p className="notice" role="status">{t('offline')}</p>}
        {saved > 0 && <div className="toast" role="status"><CircleCheck size={18} />{t('saved')}</div>}
        {error && <div className="notice error" role="alert">{t(error)}</div>}
        <fieldset className="workspace-content" disabled={busy} key={patient?.id ?? 'empty'}>
          {activeTab === 'settings' && <>
            <SettingsView t={t} prefs={prefs} onSave={savePreferences} key={JSON.stringify(prefs)} />
            <Card>
              <Button variant="secondary" onClick={() => setEditingNotices(!editingNotices)}>{t('myNotices')}</Button>
              {editingNotices && (notices.error ? <p role="alert">{t(notices.error)}</p> :
                notices.data ? <MemberSchedule personal member={{ user_id: '', notify: notices.data.mode !== 'DISABLED', rules: notices.data }} path="/me/notifications" t={t} locale={locale} run={run} onClose={() => setEditingNotices(false)} owner={false} /> :
                  <p role="status">{t('loading')}</p>)}
            </Card>
            {patient?.can_manage && <Card className="actions">
              <Button variant="secondary" onClick={() => { setAdding(false); setProfileEdit(true) }}>{t('edit')} · {patient.name}</Button>
              <label>{t('photo')}<Input type="file" accept="image/png,image/jpeg" onChange={(event) => {
                const file = event.target.files?.[0]
                if (file) void run(async () => { await api(`/patients/${patient.id}/photo`, { method: 'PUT', body: file }); await loadProfiles() })
              }} /></label>
              {patient.role === 'OWNER' && !archive && <Button variant="ghost" onClick={() => setArchive(true)}>{t('archive')}</Button>}
              {archive && patient.role === 'OWNER' && <>
                <Button onClick={() => void run(async () => { await api(`/patients/${patient.id}`, json('DELETE')); setArchive(false); await loadProfiles() })}>{t('confirmArchive')}</Button>
                <Button variant="ghost" onClick={() => setArchive(false)}>{t('cancel')}</Button>
              </>}
            </Card>}
            {patient?.role === 'PATIENT' && <Card><Button variant="secondary" onClick={() => void run(async () => {
              await api(`/patients/${patient.id}/sharing`, json('PUT', { allowed: patient.sharing_allowed === false }))
              await loadProfiles()
            })}>{t(patient.sharing_allowed === false ? 'allowSharing' : 'stopSharing')}</Button></Card>}
            {patient && !patient.can_manage || patient?.role === 'ADMIN' ? <Card className="actions">
              {leaving ? <>
                <Button onClick={() => void run(async () => {
                  if (!patient) return
                  await api(`/patients/${patient.id}/membership`, json('DELETE')); await loadProfiles(); setLeaving(false); setTab('overview')
                })}>{t('confirmLeave')}</Button><Button variant="ghost" onClick={() => setLeaving(false)}>{t('cancel')}</Button>
              </> : <Button variant="ghost" onClick={() => setLeaving(true)}>{t('leaveProfile')}</Button>}
            </Card> : null}
          </>}
          {activeTab === 'family' && <FamilyView {...{ patient, t, locale, run, revision }} onAccepted={loadProfiles} />}
          {activeTab === 'assistant' && <Assistant t={t} run={run} />}
          {!patient && !['family', 'settings', 'assistant'].includes(activeTab) && <Card className="empty-state">
            <div className="icon-tile"><Users size={25} /></div>
            <p>{t('emptyProfile')}</p>
            <div className="actions"><Button onClick={() => setAdding(true)}><Plus size={17} />{t('addProfile')}</Button>
              <Button variant="secondary" onClick={() => setTab('family')}>{t('accept')}</Button></div>
          </Card>}
          {view && activeTab === 'overview' && <Dashboard {...view} onHistory={() => setTab('doses')} onReminders={() => setTab('reminders')} onFamily={() => setTab('family')} onAdd={() => { setQuickAdd(true); setTab('medications') }} />}
          {view && activeTab === 'reminders' && <Reminders {...view} />}
          {view && activeTab === 'doses' && <DoseHistory {...view} />}
          {view && activeTab === 'medications' && <Courses {...view} quickAdd={quickAdd} />}
          {view && activeTab === 'stock' && <Medications {...view} />}
          {view && activeTab === 'diary' && <DiaryView {...view} />}
          {view && activeTab === 'documents' && <Documents {...view} />}
        </fieldset>
      </div>
    </main>
    <nav className="bottom-nav" aria-label={t('workspace')}>
      {(['overview', 'medications', 'family', 'doses'] as const).map((id) => {
        const Icon = sections.find((section) => section.id === id)!.Icon
        return <button key={id} type="button" aria-current={activeTab === id ? 'page' : undefined} onClick={() => { setQuickAdd(false); setTab(id); setMenu(false) }}>
          <Icon size={21} aria-hidden /><span>{t(id)}</span>
        </button>
      })}
    </nav>
  </div>
}
