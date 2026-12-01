export function dateKey(instant: Date, timezone?: string) {
  const fields = new Intl.DateTimeFormat('en-CA', {
    timeZone: timezone, year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(instant)
  return ['year', 'month', 'day'].map((field) => fields.find((part) => part.type === field)?.value).join('-')
}

export function wallTime(value: string, timezone?: string) {
  if (!timezone) return new Date(value).toISOString()
  const local = new Date(`${value}Z`).getTime()
  const formatter = new Intl.DateTimeFormat('en', { timeZone: timezone, timeZoneName: 'longOffset' })
  const offsetAt = (instant: number) => {
    const offset = formatter.formatToParts(instant).find((part) => part.type === 'timeZoneName')?.value ?? ''
    const match = /^GMT([+-])(\d{2}):(\d{2})$/.exec(offset)
    return match ? (match[1] === '-' ? -1 : 1) * (Number(match[2]) * 60 + Number(match[3])) * 60_000 : 0
  }
  const previous = offsetAt(local - 86_400_000)
  const next = offsetAt(local + 86_400_000)
  const candidate = [local - previous, local - next]
    .filter((instant) => instant + offsetAt(instant) === local)
    .sort((a, b) => a - b)[0]
  return new Date(candidate ?? local - previous).toISOString()
}
