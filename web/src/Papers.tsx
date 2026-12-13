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
type Priced = { tokens: number; cost: number | null; model: string }
type Merge = {
  status: 'waiting' | 'due' | 'running' | 'done' | 'failed'
  estimate: Priced | null
  concepts: number | null
  budget: { units: number; hours: number; short: boolean } | null
}
type Reading = {
  papers: Paper[]
  estimate: Priced & { papers: number; cut: number }
  running: boolean
  open: boolean
  merge: Merge
}

/** A research course's papers, each read once for what it assumes and adds, then all merged into one set of concepts;
 * the learner confirms the estimate first. */
export function PapersPanel(props: { courseId: number; onError: (message: string) => void; onMerged?: (merged: boolean) => void }) {
  const { t } = useTranslation()
  const [reading, setReading] = useState<Reading | null>(null)
  const [busy, setBusy] = useState(false)
  const { courseId, onError, onMerged } = props

  useEffect(() => {
    const load = () => api<Reading>(`/api/courses/${courseId}/papers`).then(setReading, (err: Error) => onError(err.message))
    load()
    const changes = new Set(['papers.updated', 'source.updated', 'source.removed'])
    return followCourse(courseId, (ev) => changes.has(ev.type) && load(), load)
  }, [courseId, onError])

  useEffect(() => {
    onMerged?.(reading?.merge.status === 'done')
  }, [reading, onMerged])

  if (!reading || reading.papers.length === 0) return null
  const { estimate, merge } = reading
  const cost = (priced: Priced) => (priced.cost === null ? t('papers.noPrice') : t('papers.cost', { cost: dollars(priced.cost) }))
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
        merge.status === 'running' ? (
          <div className="text-sm text-muted-foreground">{t('papers.merge.running')}</div>
        ) : merge.status === 'done' && merge.budget ? (
          <>
            <div className="text-sm text-muted-foreground">{t('papers.merge.done', { count: merge.concepts ?? 0 })}</div>
            <div className="text-sm text-muted-foreground">{t('papers.merge.budget', { count: merge.budget.units, hours: merge.budget.hours })}</div>
            {merge.budget.short && <div className="rounded-md bg-warm-tint px-4 py-2 text-sm text-warm-ink">{t('papers.merge.short', { hours: merge.budget.hours })}</div>}
          </>
        ) : merge.estimate && !reading.running ? (
          <>
            {merge.status === 'failed' && <div className="rounded-md bg-warm-tint px-4 py-2 text-sm text-warm-ink">{t('papers.merge.failed')}</div>}
            <div>
              {t('papers.merge.estimate', { tokens: tokens(merge.estimate.tokens) })}
              {', '}
              {cost(merge.estimate)}
            </div>
            <Button type="button" disabled={busy} onClick={read}>
              {t('papers.merge.run')}
            </Button>
          </>
        ) : (
          !reading.running && <div className="text-sm text-muted-foreground">{t('papers.done')}</div>
        )
      ) : (
        <>
          <div className="text-sm text-muted-foreground">{t('papers.help')}</div>
          <div>
            {t('papers.estimate', { count: estimate.papers, tokens: tokens(estimate.tokens) })}
            {', '}
            {cost(estimate)}
          </div>
          {merge.estimate && (
            <div>
              {t('papers.merge.then', { tokens: tokens(merge.estimate.tokens) })}
              {', '}
              {cost(merge.estimate)}
            </div>
          )}
          {estimate.cut > 0 && <div className="text-sm text-muted-foreground">{t('papers.cutNote', { count: estimate.cut })}</div>}
          <Button type="button" disabled={busy || reading.running || reading.papers.some((p) => p.status === 'processing')} onClick={read}>
            {t('papers.read', { count: estimate.papers })}
          </Button>
        </>
      )}
    </section>
  )
}
