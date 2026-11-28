import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { AskPart, Limits } from './Figure'
import type { Teaches } from './Figure'
import { InlineMarkdown } from './Md'
import { PART_LIT } from './parts'
import { settler } from './settle'
import { useTheme } from './theme'
import { SETTLE_MS } from './Widget'
import { build } from './modelStage'
import type { Axis, Part, Stage } from './modelStage'

/** What the file's vertex colours stand for: one field painted with viridis from min to max. */
export type Legend = { field: string; unit: string; min: number; max: number }
export type ModelData = { url: string; parts: Part[]; alt: string; teaches?: Teaches; legend?: Legend }
/** matplotlib's viridis, the colour map the colourmap recipe paints with. */
const VIRIDIS = 'linear-gradient(to right, #440154 0%, #472d7b 12.5%, #3b528b 25%, #2c728e 37.5%, #21918c 50%, #28ae80 62.5%, #5ec962 75%, #addc30 87.5%, #fde725 100%)'

function ColourBar({ legend }: { legend: Legend }) {
  const { t, i18n } = useTranslation()
  const value = (n: number) => [n.toLocaleString(i18n.language, { maximumSignificantDigits: 4 }), legend.unit].filter(Boolean).join(' ')
  return (
    <figure className="m-0 flex max-w-[720px] flex-col gap-1 text-sm">
      <figcaption className="text-ink-2">{t('block.modelLegend', { field: legend.field })}</figcaption>
      <div dir="ltr" className="flex items-center gap-2">
        <span>{value(legend.min)}</span>
        <div className="h-3 flex-1 rounded-sm border border-border" style={{ backgroundImage: VIRIDIS }} />
        <span>{value(legend.max)}</span>
      </div>
    </figure>
  )
}
/** What the learner has on screen; part is a node name. */
export type ModelView = { part: string | null; spread: number; cut: number; axis: Axis }

/** onView hears each view the learner stops at; onAsk sends a question about a part, with the view it was asked from. */
export function ModelCard(props: { id: number; caption: string; data: unknown; disabled?: boolean; onView?: (view: ModelView) => void; onAsk?: (part: string, question: string, view: ModelView) => void }) {
  const { t } = useTranslation()
  const d = props.data as ModelData
  const card = useRef<HTMLElement | null>(null)
  const canvas = useRef<HTMLCanvasElement | null>(null)
  const [stage, setStage] = useState<Stage | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [picked, setPicked] = useState<number | null>(null)
  // the part a term in the lesson text points at, shown over the learner's own pick while it lasts
  const [lit, setLit] = useState<number | null>(null)
  const [spread, setSpread] = useState(0)
  const [cut, setCut] = useState(0)
  const [axis, setAxis] = useState<Axis>('x')
  const [picking, setPicking] = useState(false)
  const [asking, setAsking] = useState<number | null>(null)
  const touched = useRef(false)
  const theme = useTheme()
  const view: ModelView = { part: picked === null ? null : d.parts[picked].node, spread, cut, axis }

  const touch = () => (touched.current = true)
  const pick = (part: number | null) => {
    touch()
    setPicked(part)
    if ((picking || asking !== null) && part !== null) {
      setAsking(part)
      setPicking(false)
    }
  }
  const slide = (set: (value: number) => void, value: string) => {
    touch()
    set(Number(value))
  }
  // the scene is built once and calls the pick of the latest render
  const onPick = useRef(pick)
  useEffect(() => {
    onPick.current = pick
  })
  const onView = useRef(props.onView)
  useEffect(() => {
    onView.current = props.onView
  })

  useEffect(() => {
    if (!canvas.current) return
    const abort = new AbortController()
    let dispose = () => {}
    build(canvas.current, d.url, d.parts, (part) => onPick.current(part), abort.signal)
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

  useEffect(() => {
    const el = card.current
    if (!el) return
    const hear = (e: Event) => {
      const part = d.parts.findIndex((p) => p.node === (e.target as Element).getAttribute('data-part'))
      if (part < 0) return
      setLit((now) => ((e as CustomEvent<boolean>).detail ? part : now === part ? null : now))
    }
    el.addEventListener(PART_LIT, hear)
    return () => el.removeEventListener(PART_LIT, hear)
  }, [d.parts])

  useEffect(() => stage?.paint(lit ?? picked), [stage, lit, picked, theme])
  useEffect(() => stage?.pose(spread, cut, axis), [stage, spread, cut, axis])

  // a view still waiting out its stop when the card goes is sent then
  const views = useRef<ReturnType<typeof settler<ModelView>> | null>(null)
  useEffect(() => {
    const settle = settler<ModelView>((v) => onView.current?.(v), SETTLE_MS)
    views.current = settle
    return settle.flush
  }, [])
  const settled = JSON.stringify(view)
  useEffect(() => {
    if (touched.current) views.current?.put(JSON.parse(settled) as ModelView)
  }, [settled])

  const ask = (on: boolean) => {
    setAsking(on && picked !== null ? picked : null)
    setPicking(on && picked === null)
  }

  return (
    <section ref={card} id={`block-${props.id}`} className="block flex flex-col gap-2 border-t border-border pt-6 break-inside-avoid first:border-t-0 first:pt-0">
      <div className="text-sm leading-snug font-medium text-ink-2 break-after-avoid">{t('block.model')}</div>
      {props.caption && <h2 className="m-0 text-lg"><InlineMarkdown>{props.caption}</InlineMarkdown></h2>}
      {error ? (
        <p className="text-sm text-destructive">{t('block.modelFailed', { error })}</p>
      ) : (
        <canvas ref={canvas} role="img" aria-label={d.alt} className="aspect-[16/10] w-full max-w-[720px] cursor-grab touch-none rounded border border-border bg-transparent print:hidden" />
      )}
      {d.legend && <ColourBar legend={d.legend} />}
      <div className="flex flex-wrap gap-2 print:hidden" role="group" aria-label={t('block.modelParts')}>
        {d.parts.map((p, i) => (
          <Button key={p.node} data-part={p.node} className="[&.part-on]:ring-2 [&.part-on]:ring-ring" variant={picked === i ? 'default' : 'outline'} size="sm" aria-pressed={picked === i} onClick={() => pick(picked === i ? null : i)}>
            {p.label}
          </Button>
        ))}
      </div>
      <div className="grid grid-cols-[minmax(8rem,auto)_1fr] items-center gap-x-3 print:hidden">
        <label htmlFor={`${props.id}-spread`}>{t('block.modelExplode')}</label>
        <input id={`${props.id}-spread`} className="h-11 min-w-0 accent-primary" type="range" min={0} max={1} step={0.05} value={spread} onChange={(e) => slide(setSpread, e.target.value)} />
        <label htmlFor={`${props.id}-cut`}>{t('block.modelCut')}</label>
        <div className="flex items-center gap-2">
          <input id={`${props.id}-cut`} className="h-11 min-w-0 flex-1 accent-primary" type="range" min={0} max={0.95} step={0.05} value={cut} onChange={(e) => slide(setCut, e.target.value)} />
          {(['x', 'y', 'z'] as const).map((a) => (
            <Button key={a} variant={axis === a ? 'default' : 'outline'} size="sm" aria-pressed={axis === a} aria-label={t('block.modelAxis', { axis: a })} onClick={() => (touch(), setAxis(a))}>
              {a}
            </Button>
          ))}
        </div>
      </div>
      {props.onAsk && (
        <div className="print:hidden">
          <AskPart
            picked={asking === null ? null : { id: d.parts[asking].node, label: d.parts[asking].label }}
            picking={picking}
            disabled={props.disabled}
            prompt={t('block.modelPickPart')}
            onPick={ask}
            onAsk={(question) => {
              props.onAsk!(d.parts[asking!].node, question, view)
              setAsking(null)
            }}
          />
        </div>
      )}
      <p className="hidden print:block">{d.alt}</p>
      <Limits teaches={d.teaches} />
    </section>
  )
}
