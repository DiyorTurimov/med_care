export class ApiError extends Error {
  constructor(readonly status: number) {
    super(`HTTP ${status}`)
  }
}

async function request(path: string, init?: RequestInit) {
  const response = await fetch(`/api${path}`, {
    ...init,
    cache: 'no-store',
    credentials: 'same-origin',
  })
  if (!response.ok) throw new ApiError(response.status)
  return response
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  return response.status === 204 ? undefined as T : response.json()
}

export function json(method: string, body?: unknown): RequestInit {
  if (body === undefined) return { method }
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
}

export async function download(path: string, filename: string) {
  const response = await request(path)
  const url = URL.createObjectURL(await response.blob())
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export type Locale = 'ru' | 'uz-Latn' | 'uz-Cyrl'
export type Preferences = { locale: Locale; private_notices: boolean; senior_mode: boolean }
export type Patient = { id: string; name: string; can_manage: boolean }
export type Medication = { id: string; name: string; stock: number | null }
export type Prescription = { id: string; medication_id: string; directions: string }
export type Schedule = { id: string; local_time: string; timezone: string; days: number; repeat: boolean; active: boolean; next_due_at: string }
export type Dose = { id: string; due_at: string; taken_at: string | null; medication_name: string }
export type Diary = { id: string; note: string; created_at: string }
export type Family = { user_id: string; notify: boolean; display_name?: string }
export type Analytics = { recorded: number; confirmed: number; unconfirmed: number }
export type DocumentRecord = { id: string; name: string; size: number; created_at: string }
