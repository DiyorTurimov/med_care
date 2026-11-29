import {
  Activity, Bell, CalendarDays, ChevronDown, CircleCheck, ClipboardList, FileText, HeartHandshake,
  LayoutGrid, LockKeyhole, LogOut, Menu, Pill, Plus, Settings, ShieldCheck, Sparkles, Users, X,
} from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import { api, ApiError, json, type Locale, type Patient, type Preferences } from './api'
import { translator, type Label, type Translate } from './i18n'
import { errorLabel } from './state'
import { Button, Card, Input, cn } from './ui'
import { Dashboard, DoseHistory } from './Dashboard'
import { Medications } from './Medications'
import { Reminders } from './Reminders'
import { Assistant, DiaryView, Documents, FamilyView } from './Sections'

const sections = [
  { id: 'overview', Icon: LayoutGrid }, { id: 'reminders', Icon: Bell }, { id: 'doses', Icon: CalendarDays },
  { id: 'medications', Icon: Pill }, { id: 'diary', Icon: ClipboardList },
  { id: 'documents', Icon: FileText }, { id: 'family', Icon: Users },
  { id: 'assistant', Icon: Sparkles }, { id: 'settings', Icon: Settings },
] as const
type Section = typeof sections[number]['id']
export type Run = (operation: () => Promise<void>) => Promise<void>
export type ViewProps = { patient: Patient; locale: Locale; t: Translate; revision: number; run: Run }

const localeOptions = [
  { value: 'ru', label: 'Русский' }, { value: 'uz-Latn', label: 'O‘zbekcha' },
  { value: 'uz-Cyrl', label: 'Ўзбекча' },
] as const

function Brand() {
  return <div className="brand"><img src="/icon.svg" alt="" width="42" height="42" /><span>MedCare <strong>Family</strong></span></div>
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
    <label className="checkbox"><input type="checkbox" checked={value.private_notices} onChange={(event) => setValue({ ...value, private_notices: event.target.checked })} />
      <span><strong>{t('private')}</strong><small>{t('privateHelp')}</small></span></label>
    <label className="checkbox"><input type="checkbox" checked={value.senior_mode} onChange={(event) => setValue({ ...value, senior_mode: event.target.checked })} />
      <span><strong>{t('senior')}</strong></span></label>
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
        if (!telegram?.initData) return
        try {
          await api('/auth/telegram', json('POST', { init_data: telegram.initData }))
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

  const run: Run = async (operation) => {
    setError(undefined)
    setBusy(true)
    try {
      await operation()
      setRevision((previous) => previous + 1)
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
  const view = patient ? { patient, locale, t, revision, run } : null
  function newPatient(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const name = new FormData(event.currentTarget).get('name')
    void run(async () => {
      const result = await api<Patient>('/patients', json('POST', { name }))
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
        {prefs.private_notices && <div className="privacy-chip"><ShieldCheck size={17} /> {t('privacy')}</div>}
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
        <div className="breadcrumb"><Activity size={17} /> {t('workspace')}</div>
        <div className="toolbar">
          {profiles.length > 0 && <label className="select-wrap profile-select"><span className="sr-only">{t('profiles')}</span>
            <select className="input" value={patientId} onChange={(event) => { setPatientId(event.target.value); setError(undefined) }}>
              {profiles.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select><ChevronDown size={16} aria-hidden />
          </label>}
          <Language t={t} locale={locale} onChange={(next) => savePreferences({ ...prefs, locale: next })} />
        </div>
      </header>
      <div className="workspace-body">
        <div className="page-heading"><div><h1>{t(activeTab)}</h1>
          {patient && <p><span className="profile-dot" /> {patient.name} <span>·</span> {t(patient.can_manage ? 'ownProfile' : 'sharedProfile')}</p>}</div>
          <Button variant="secondary" onClick={() => setAdding(!adding)}><Plus size={18} /> {t('addProfile')}</Button>
        </div>
        {adding && <Card className="form-card"><form onSubmit={newPatient} className="inline-form">
          <label>{t('profileName')}<Input name="name" maxLength={100} required autoFocus /></label>
          <Button type="submit" disabled={busy}>{t('add')}</Button>
          <Button variant="ghost" onClick={() => setAdding(false)} aria-label={t('cancel')}><X size={18} /></Button>
        </form></Card>}
        {error && <div className="notice error" role="alert">{t(error)}</div>}
        <fieldset className="workspace-content" disabled={busy} key={patient?.id ?? 'empty'}>
          {activeTab === 'settings' && <SettingsView t={t} prefs={prefs} onSave={savePreferences} key={`${prefs.locale}:${prefs.private_notices}:${prefs.senior_mode}`} />}
          {activeTab === 'family' && <FamilyView {...{ patient, t, run, revision }} onAccepted={loadProfiles} />}
          {activeTab === 'assistant' && <Assistant t={t} run={run} />}
          {!patient && !['family', 'settings', 'assistant'].includes(activeTab) && <Card className="empty-state">
            <div className="icon-tile"><Users size={25} /></div>
            <p>{t('emptyProfile')}</p>
            <div className="actions"><Button onClick={() => setAdding(true)}><Plus size={17} />{t('addProfile')}</Button>
              <Button variant="secondary" onClick={() => setTab('family')}>{t('accept')}</Button></div>
          </Card>}
          {view && activeTab === 'overview' && <Dashboard {...view} onHistory={() => setTab('doses')} onReminders={() => setTab('reminders')} onFamily={() => setTab('family')} />}
          {view && activeTab === 'reminders' && <Reminders {...view} />}
          {view && activeTab === 'doses' && <DoseHistory {...view} />}
          {view && activeTab === 'medications' && <Medications {...view} />}
          {view && activeTab === 'diary' && <DiaryView {...view} />}
          {view && activeTab === 'documents' && <Documents {...view} />}
        </fieldset>
        <footer className="app-footer"><CircleCheck size={15} /> MedCare Family</footer>
      </div>
    </main>
  </div>
}
