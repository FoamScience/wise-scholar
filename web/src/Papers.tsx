import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api } from './api'
import { followCourse } from './courseEvents'
import { dollars, tokens } from './Usage'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { cn } from 'cn'

type Paper = {
  id: number
  name: string
  status: 'processing' | 'unread' | 'reading' | 'read' | 'failed'
  concepts: number
  cut: boolean
  error: 'turn' | 'unrecorded' | null
}
type Reading = {
  papers: Paper[]
  estimate: { papers: number; tokens: number; cost: number | null; model: string; cut: number }
  running: boolean
  open: boolean
}

/** A research course's papers, each read once for what it assumes and adds; the learner confirms the estimate first. */
export function PapersPanel(props: { courseId: number; onError: (message: string) => void }) {
  const { t } = useTranslation()
  const [reading, setReading] = useState<Reading | null>(null)
  const [busy, setBusy] = useState(false)
  const { courseId, onError } = props

  useEffect(() => {
    const load = () => api<Reading>(`/api/courses/${courseId}/papers`).then(setReading, (err: Error) => onError(err.message))
    load()
    const changes = new Set(['papers.updated', 'source.updated', 'source.removed'])
    return followCourse(courseId, (ev) => changes.has(ev.type) && load(), load)
  }, [courseId, onError])

  if (!reading || reading.papers.length === 0) return null
  const { estimate } = reading
  const waiting = reading.papers.filter((p) => p.status === 'unread' || p.status === 'failed').map((p) => p.id)

  function read() {
    setBusy(true)
    api<Reading>(`/api/courses/${courseId}/papers/read`, { papers: waiting })
      .then(setReading, (err: Error) => onError(err.message))
      .finally(() => setBusy(false))
  }

  return (
    <section className="block space-y-2 border-t border-border pt-6">
      <div className="text-sm leading-snug font-medium text-ink-2">{t('papers.label')}</div>
      <ul className="m-0 flex list-none flex-col gap-1 p-0">
        {reading.papers.map((p) => (
          <li key={p.id} className="flex items-center gap-2 text-sm break-words">
            <span className="grow">
              <span dir="auto">{p.name}</span>
              {p.cut && <span className="text-muted-foreground"> ({t('papers.cut')})</span>}
            </span>
            <Badge className={cn('h-auto rounded-sm px-2 py-0.5 text-sm', p.status === 'failed' ? 'bg-warm-tint text-warm' : 'bg-accent text-accent-foreground')}>
              {p.status === 'read'
                ? t('papers.concepts', { count: p.concepts })
                : p.status === 'failed'
                  ? t(`papers.reason.${p.error ?? 'turn'}`)
                  : t(`papers.status.${p.status}`)}
            </Badge>
          </li>
        ))}
      </ul>
      {!reading.open ? (
        <div className="text-sm text-muted-foreground">{t('papers.settled')}</div>
      ) : estimate.papers === 0 ? (
        !reading.running && <div className="text-sm text-muted-foreground">{t('papers.done')}</div>
      ) : (
        <>
          <div className="text-sm text-muted-foreground">{t('papers.help')}</div>
          <div>
            {t('papers.estimate', { count: estimate.papers, tokens: tokens(estimate.tokens) })}
            {', '}
            {estimate.cost === null ? t('papers.noPrice') : t('papers.cost', { cost: dollars(estimate.cost) })}
          </div>
          {estimate.cut > 0 && <div className="text-sm text-muted-foreground">{t('papers.cutNote', { count: estimate.cut })}</div>}
          <Button type="button" disabled={busy || reading.running || reading.papers.some((p) => p.status === 'processing')} onClick={read}>
            {t('papers.read', { count: estimate.papers })}
          </Button>
        </>
      )}
    </section>
  )
}
