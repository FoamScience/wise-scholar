import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Eye, EyeOff } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { AskPart, Limits } from './Figure'
import type { Teaches } from './Figure'
import { VIRIDIS, fieldRange } from './legend'
import { InlineMarkdown } from './Md'
import { ModelRoom } from './ModelRoom'
import { PART_LIT } from './parts'
import { settler } from './settle'
import { useTheme } from './theme'
import { SETTLE_MS } from './Widget'
import { build } from './modelStage'
import type { Axis, Part, Stage } from './modelStage'

/** What the file's vertex colours stand for: one field painted with viridis from min to max. */
export type Legend = { field: string; unit: string; min: number; max: number }
/** hidden: the parts' node names that start hidden. */
export type ModelData = { url: string; parts: Part[]; alt: string; teaches?: Teaches; legend?: Legend; hidden?: string[]; credit?: string }
const GRADIENT = `linear-gradient(to right, ${VIRIDIS.map(([place, colour]) => `${colour} ${place * 100}%`).join(', ')})`

function ColourBar({ legend }: { legend: Legend }) {
  const { t, i18n } = useTranslation()
  const [min, max] = fieldRange(legend.min, legend.max, legend.unit, i18n.language)
  return (
    <figure className="m-0 flex max-w-[720px] flex-col gap-1 text-sm">
      <figcaption className="wrap-anywhere text-ink-2">{t('block.modelLegend', { field: legend.field })}</figcaption>
      <div dir="ltr" className="flex items-center gap-2">
        <span className="wrap-anywhere">{min}</span>
        <div className="h-3 min-w-16 flex-1 rounded-sm border border-border" style={{ backgroundImage: GRADIENT }} />
        <span className="wrap-anywhere">{max}</span>
      </div>
    </figure>
  )
}

/** Whom the model is owed to, its web addresses as links. */
export function ModelCredit({ credit }: { credit?: string }) {
  const { t } = useTranslation()
  if (!credit) return null
  return (
    <div className="text-xs wrap-anywhere text-muted-foreground" dir="auto">
      {t('block.modelCredit', { credit })
        .split(/(https?:\/\/[^\s()<>]+)/)
        .map((piece, i) => (i % 2 ? <a key={i} href={piece} target="_blank" rel="noreferrer">{piece}</a> : piece))}
    </div>
  )
}

/** What the learner has on screen; part and hidden are node names. */
export type ModelView = { part: string | null; hidden: string[]; spread: number; cut: number; axis: Axis }
/** The part picked and the parts hidden, as indices into the parts; a picked part is never hidden. */
export type Shown = { picked: number | null; hidden: number[] }

export function pickPart(shown: Shown, part: number | null): Shown {
  return { picked: part, hidden: shown.hidden.filter((i) => i !== part) }
}

export function toggleHidden(shown: Shown, part: number): Shown {
  if (shown.hidden.includes(part)) return { ...shown, hidden: shown.hidden.filter((i) => i !== part) }
  return { picked: shown.picked === part ? null : shown.picked, hidden: [...shown.hidden, part].sort((a, b) => a - b) }
}

export function modelView(parts: Part[], shown: Shown, spread: number, cut: number, axis: Axis): ModelView {
  return { part: shown.picked === null ? null : parts[shown.picked].node, hidden: shown.hidden.map((i) => parts[i].node), spread, cut, axis }
}

/** onView hears each view the learner stops at; onAsk sends a question about a part, with the view it was asked from. */
export function ModelCard(props: { id: number; caption: string; data: unknown; disabled?: boolean; onView?: (view: ModelView) => void; onAsk?: (part: string, question: string, view: ModelView) => void }) {
  const { t } = useTranslation()
  const d = props.data as ModelData
  const card = useRef<HTMLElement | null>(null)
  const canvas = useRef<HTMLCanvasElement | null>(null)
  const [stage, setStage] = useState<Stage | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [shown, setShown] = useState<Shown>(() => ({ picked: null, hidden: d.parts.flatMap((p, i) => (d.hidden?.includes(p.node) ? [i] : [])) }))
  const { picked, hidden } = shown
  // the part a term in the lesson text points at, shown over the learner's own pick while it lasts
  const [lit, setLit] = useState<number | null>(null)
  const [spread, setSpread] = useState(0)
  const [cut, setCut] = useState(0)
  const [axis, setAxis] = useState<Axis>('x')
  const [picking, setPicking] = useState(false)
  const [asking, setAsking] = useState<number | null>(null)
  const touched = useRef(false)
  const theme = useTheme()
  const view = modelView(d.parts, shown, spread, cut, axis)

  const touch = () => (touched.current = true)
  const pick = (part: number | null) => {
    touch()
    setShown((now) => pickPart(now, part))
    if ((picking || asking !== null) && part !== null) {
      setAsking(part)
      setPicking(false)
    }
  }
  const hide = (part: number) => {
    touch()
    setShown((now) => toggleHidden(now, part))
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

  useEffect(() => stage?.paint(lit ?? picked, hidden), [stage, lit, picked, hidden, theme])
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
      {stage && (
        <ModelRoom room={stage.room} data={d} cut={cut > 0}>
          <ModelCredit credit={d.credit} />
        </ModelRoom>
      )}
      {d.legend && <ColourBar legend={d.legend} />}
      <div className="flex flex-wrap gap-2 print:hidden" role="group" aria-label={t('block.modelParts')}>
        {d.parts.map((p, i) => (
          <span key={p.node} className="flex max-w-full">
            <Button data-part={p.node} className={`h-auto min-h-9 min-w-0 shrink scroll-mb-2 rounded-e-none py-1.5 text-start wrap-anywhere whitespace-normal [&.part-on]:ring-2 [&.part-on]:ring-ring ${hidden.includes(i) ? 'text-ink-2 line-through' : ''}`} variant={picked === i ? 'default' : 'outline'} size="sm" aria-pressed={picked === i} onClick={() => pick(picked === i ? null : i)}>
              {p.label}
            </Button>
            <Button className="-ms-px h-auto rounded-s-none" variant="outline" size="icon-sm" aria-pressed={hidden.includes(i)} aria-label={t('block.modelHide', { part: p.label })} title={t('block.modelHide', { part: p.label })} onClick={() => hide(i)}>
              {hidden.includes(i) ? <EyeOff aria-hidden /> : <Eye aria-hidden />}
            </Button>
          </span>
        ))}
      </div>
      <div className="grid grid-cols-[minmax(8rem,auto)_minmax(8rem,1fr)] items-center gap-x-3 print:hidden">
        <label htmlFor={`${props.id}-spread`}>{t('block.modelExplode')}</label>
        <input id={`${props.id}-spread`} className="h-11 min-w-0 accent-primary" type="range" min={0} max={1} step={0.05} value={spread} onChange={(e) => slide(setSpread, e.target.value)} />
        <label htmlFor={`${props.id}-cut`}>{t('block.modelCut')}</label>
        <div className="flex flex-wrap items-center gap-2">
          <input id={`${props.id}-cut`} className="h-11 min-w-32 flex-1 accent-primary" type="range" min={0} max={0.95} step={0.05} value={cut} onChange={(e) => slide(setCut, e.target.value)} />
          <div className="flex gap-2">
            {(['x', 'y', 'z'] as const).map((a) => (
              <Button key={a} variant={axis === a ? 'default' : 'outline'} size="sm" aria-pressed={axis === a} aria-label={t('block.modelAxis', { axis: a })} onClick={() => (touch(), setAxis(a))}>
                {a}
              </Button>
            ))}
          </div>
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
      <ModelCredit credit={d.credit} />
    </section>
  )
}
