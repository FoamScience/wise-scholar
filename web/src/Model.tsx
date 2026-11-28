import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { Limits } from './Figure'
import type { Teaches } from './Figure'
import { InlineMarkdown } from './Md'
import { useTheme } from './theme'
import { build } from './modelStage'
import type { Axis, Part, Stage } from './modelStage'

export type ModelData = { url: string; parts: Part[]; alt: string; teaches?: Teaches }

export function ModelCard(props: { id: number; caption: string; data: unknown }) {
  const { t } = useTranslation()
  const d = props.data as ModelData
  const canvas = useRef<HTMLCanvasElement | null>(null)
  const [stage, setStage] = useState<Stage | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [picked, setPicked] = useState<number | null>(null)
  const [spread, setSpread] = useState(0)
  const [cut, setCut] = useState(0)
  const [axis, setAxis] = useState<Axis>('x')
  const theme = useTheme()

  useEffect(() => {
    if (!canvas.current) return
    const abort = new AbortController()
    let dispose = () => {}
    build(canvas.current, d.url, d.parts, setPicked, abort.signal)
      .then((built) => {
        if (!built) return
        dispose = built.dispose
        setStage(built.stage)
      })
      .catch((e: Error) => setError(e.message))
    return () => {
      abort.abort()
      dispose()
    }
    // a block's parts never change, so a refetched lesson keeps the scene
  }, [d.url]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => stage?.paint(picked), [stage, picked, theme])
  useEffect(() => stage?.pose(spread, cut, axis), [stage, spread, cut, axis])

  return (
    <section id={`block-${props.id}`} className="block flex flex-col gap-2 border-t border-border pt-6 break-inside-avoid first:border-t-0 first:pt-0">
      <div className="text-sm leading-snug font-medium text-ink-2 break-after-avoid">{t('block.model')}</div>
      {props.caption && <h2 className="m-0 text-lg"><InlineMarkdown>{props.caption}</InlineMarkdown></h2>}
      {error ? (
        <p className="text-sm text-destructive">{t('block.modelFailed', { error })}</p>
      ) : (
        <canvas ref={canvas} role="img" aria-label={d.alt} className="aspect-[16/10] w-full max-w-[720px] cursor-grab touch-none rounded border border-border bg-transparent print:hidden" />
      )}
      <div className="flex flex-wrap gap-2 print:hidden" role="group" aria-label={t('block.modelParts')}>
        {d.parts.map((p, i) => (
          <Button key={p.node} variant={picked === i ? 'default' : 'outline'} size="sm" aria-pressed={picked === i} onClick={() => setPicked(picked === i ? null : i)}>
            {p.label}
          </Button>
        ))}
      </div>
      <div className="grid grid-cols-[minmax(8rem,auto)_1fr] items-center gap-x-3 print:hidden">
        <label htmlFor={`${props.id}-spread`}>{t('block.modelExplode')}</label>
        <input id={`${props.id}-spread`} className="h-11 min-w-0 accent-primary" type="range" min={0} max={1} step={0.05} value={spread} onChange={(e) => setSpread(Number(e.target.value))} />
        <label htmlFor={`${props.id}-cut`}>{t('block.modelCut')}</label>
        <div className="flex items-center gap-2">
          <input id={`${props.id}-cut`} className="h-11 min-w-0 flex-1 accent-primary" type="range" min={0} max={0.95} step={0.05} value={cut} onChange={(e) => setCut(Number(e.target.value))} />
          {(['x', 'y', 'z'] as const).map((a) => (
            <Button key={a} variant={axis === a ? 'default' : 'outline'} size="sm" aria-pressed={axis === a} aria-label={t('block.modelAxis', { axis: a })} onClick={() => setAxis(a)}>
              {a}
            </Button>
          ))}
        </div>
      </div>
      <p className="hidden print:block">{d.alt}</p>
      <Limits teaches={d.teaches} />
    </section>
  )
}
