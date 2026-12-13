import { useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogClose, DialogContent, DialogTitle } from '@/components/ui/dialog'
import Markdown, { Citations } from './Md'
import { api } from './api'
import { sectionParts } from './sectionText'
import type { Block } from './course'

type Cited = { sections?: Record<string, string>; background?: boolean }
type Section = { title: string; text?: string; error?: string }

/** A prose or example block: its citations are chips that open the cited section; in a course built from the
 * learner's papers, a block that cites none is marked as not from them. */
export function ProseBlock({ block, label }: { block: Block; label: string }) {
  const { t } = useTranslation()
  const data = (block.data ?? {}) as Cited
  const [shown, setShown] = useState<Section | null>(null)
  // only the answer to the last chip opened, while its dialog is still open, is shown
  const asked = useRef(0)
  const close = () => {
    asked.current++
    setShown(null)
  }
  const cited = useMemo(
    () => ({
      sections: data.sections ?? {},
      open: (id: number) => {
        const ask = ++asked.current
        const title = data.sections?.[id] ?? ''
        setShown({ title })
        api<Section>(`/api/blocks/${block.id}/sections/${id}`).then(
          (section) => ask === asked.current && setShown(section),
          (err: Error) => ask === asked.current && setShown({ title, error: err.message }),
        )
      },
    }),
    [block.id, data.sections],
  )
  return (
    <section id={`block-${block.id}`} className="block border-t border-border pt-6 first:border-t-0 first:pt-0">
      <div className="mb-2 flex items-center gap-3 text-sm leading-snug font-medium text-ink-2">
        {label}
        {data.background && (
          <Badge variant="outline" className="font-normal text-muted-foreground">
            {t('cite.notFromPapers')}
          </Badge>
        )}
      </div>
      <Citations.Provider value={cited}>
        <Markdown>{block.markdown}</Markdown>
      </Citations.Provider>
      {shown !== null && <SectionText shown={shown} onClose={close} />}
    </section>
  )
}

/** The cited section as the learner's file has it, its title alone while it loads; formulas the extraction split
 * into symbols are marked, not shown. */
function SectionText({ shown, onClose }: { shown: Section; onClose: () => void }) {
  const { t } = useTranslation()
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex max-h-[85vh] w-[min(42rem,calc(100vw-2rem))] flex-col gap-3 border border-border bg-card p-6">
        <DialogTitle className="m-0 text-base" dir="auto">
          {shown.title}
        </DialogTitle>
        {shown.error ? (
          <div className="rounded-md bg-warm-tint px-4 py-3 text-warm-ink">{shown.error}</div>
        ) : (
          <div className="min-h-0 overflow-y-auto text-sm leading-relaxed whitespace-pre-wrap" dir="auto">
            {sectionParts(shown.text ?? '').map((part, i) =>
              part === null ? (
                <div key={i} className="my-2 text-muted-foreground italic">
                  {t('cite.formula')}
                </div>
              ) : (
                <span key={i}>{part}</span>
              ),
            )}
          </div>
        )}
        <DialogClose render={<Button className="self-end" />}>{t('common.done')}</DialogClose>
      </DialogContent>
    </Dialog>
  )
}
