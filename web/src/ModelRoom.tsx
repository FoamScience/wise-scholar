import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import { fieldRange } from './legend'
import type { ModelData } from './Model'
import type { Sign } from './roomView'
import type { Room } from './modelStage'
import { roomStatus, roomWays } from './roomWays'
import type { RoomWays } from './roomWays'
import { visits } from './visit'

type Kind = 'ar' | 'vr'
type Code = typeof import('./roomView')

// writing the iPhone file holds the page up, so it waits until the dialog has faded in
const SHOWN_MS = 250

/** The buttons that show the model in the learner's room or in VR, each only where the browser can; the code loads with the
 * first one used. children is read before the start: whom the model is owed to. */
export function ModelRoom({ room, data, cut, children }: { room: Room; data: ModelData; cut: boolean; children: ReactNode }) {
  const { t, i18n } = useTranslation()
  const [ways, setWays] = useState<RoomWays | null>(null)
  const [kind, setKind] = useState<Kind | null>(null)
  const [code, setCode] = useState<Code | null>(null)
  const [file, setFile] = useState<string | null>(null)
  // null when every part is hidden
  const [size, setSize] = useState<string | null>('')
  const [error, setError] = useState<string | null>(null)
  const [inside, setInside] = useState(false)
  const [asking, setAsking] = useState(false)
  // null until the overlay is on screen, so that its hint is announced
  const [surface, setSurface] = useState<boolean | null>(null)
  const overlay = useRef<HTMLDivElement | null>(null)
  const leave = useRef<HTMLButtonElement | null>(null)
  const begin = useRef<HTMLButtonElement | null>(null)
  const arButton = useRef<HTMLButtonElement | null>(null)
  const [visit] = useState(visits)
  const gone = useRef(false)
  const opened = useRef(0)

  useEffect(() => {
    gone.current = false
    roomWays(navigator, document.createElement('a').relList.supports('ar')).then((found) => gone.current || setWays(found))
    return () => {
      gone.current = true
      visit.cancel()
    }
  }, [visit])
  useEffect(() => () => void (file && URL.revokeObjectURL(file)), [file])

  const quickLook = kind === 'ar' && ways?.ar === 'quicklook'
  const { legend, credit } = data
  const [min, max] = legend ? fieldRange(legend.min, legend.max, legend.unit, i18n.language) : ['', '']
  const ready = !!code && !!size && (!quickLook || !!file)
  const sign: Sign = {
    legend: legend && { title: t('block.modelLegend', { field: legend.field }), min, max },
    credit: credit && t('block.modelCredit', { credit }),
    rtl: i18n.dir() === 'rtl',
  }

  const status = roomStatus({ empty: size === null, asking, ready, failed: error !== null })

  const open = async (next: Kind) => {
    const turn = ++opened.current
    const late = () => gone.current || turn !== opened.current
    setKind(next)
    setError(null)
    setFile(null)
    setSize('')
    try {
      const loaded = await import('./roomView')
      const metres = loaded.roomSize(loaded.subject(room).box)
      if (late()) return
      if (metres === null) return setSize(null)
      setSize(new Intl.NumberFormat(i18n.language, { style: 'unit', unit: 'centimeter', maximumFractionDigits: 0 }).format(metres * 100))
      if (next === 'ar' && ways?.ar === 'quicklook') {
        await new Promise((shown) => setTimeout(shown, SHOWN_MS))
        if (late()) return
        const made = URL.createObjectURL(await loaded.quickLookFile(room, sign))
        if (late()) return URL.revokeObjectURL(made)
        setFile(made)
      }
      setCode(loaded)
    } catch (e) {
      if (!late()) setError((e as Error).message)
    }
  }
  const close = () => {
    opened.current++
    visit.cancel()
    setKind(null)
    setFile(null)
  }

  const start = async () => {
    if (quickLook) {
      // Safari opens Quick Look only for a link around a picture
      const link = Object.assign(document.createElement('a'), { rel: 'ar', href: file!, download: 'model.usdz' })
      link.append(new Image())
      return link.click()
    }
    const options: XRSessionInit = kind === 'ar' ? { optionalFeatures: ['hit-test', 'dom-overlay'], domOverlay: { root: overlay.current! } } : {}
    setError(null)
    setAsking(true)
    try {
      await visit.start(
        () => navigator.xr!.requestSession(kind === 'ar' ? 'immersive-ar' : 'immersive-vr', options),
        async (session) => {
          setSurface(null)
          setInside(true)
          await code!.enterRoom(room, session, sign, setSurface)
          setKind(null)
          // the dialog has given the focus back to the VR button already; the overlay's goes with it
          if (kind === 'ar') arButton.current?.focus()
        },
      )
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setAsking(false)
      setInside(false)
    }
  }

  useEffect(() => {
    if (!inside) return
    leave.current?.focus()
    const shown = setTimeout(() => setSurface((now) => now ?? false), 100)
    return () => clearTimeout(shown)
  }, [inside])

  // a tap on the button must not also move the model
  useEffect(() => {
    const root = overlay.current
    const keep = (e: Event) => (e.target as Element).closest('button') && e.preventDefault()
    root?.addEventListener('beforexrselect', keep)
    return () => root?.removeEventListener('beforexrselect', keep)
  }, [kind])

  if (!ways?.ar && !ways?.vr) return null
  return (
    <div className="flex flex-wrap gap-2 print:hidden">
      {ways.ar && <Button ref={arButton} variant="outline" size="sm" onClick={() => open('ar')}>{t('block.modelRoom')}</Button>}
      {ways.vr && <Button variant="outline" size="sm" onClick={() => open('vr')}>{t('block.modelVr')}</Button>}
      <Dialog open={kind !== null && !inside} onOpenChange={(on) => on || close()}>
        <DialogContent initialFocus={begin} finalFocus={inside && kind === 'ar' ? leave : undefined}>
          <DialogTitle>{t(kind === 'vr' ? 'block.modelVr' : 'block.modelRoom')}</DialogTitle>
          <p className="m-0" role="status">
            {status && t(`block.modelRoom${status}`, { size })}
          </p>
          {quickLook && cut && <p className="m-0">{t('block.modelRoomWhole')}</p>}
          {kind === 'vr' && <p className="m-0">{t('block.modelVrUse')}</p>}
          {kind === 'ar' && !quickLook && <p className="m-0">{t('block.modelRoomUse')}</p>}
          {children}
          {error && <p className="m-0 text-destructive" role="alert">{t('block.modelRoomFailed', { error })}</p>}
          <Button ref={begin} className="data-disabled:cursor-not-allowed data-disabled:opacity-50" disabled={!ready || asking} focusableWhenDisabled onClick={start}>{t('block.modelRoomStart')}</Button>
        </DialogContent>
      </Dialog>
      {kind === 'ar' &&
        createPortal(
          <div ref={overlay} className={inside ? 'fixed inset-0 z-50 flex flex-col items-center justify-between p-4' : 'hidden'}>
            <Button ref={leave} className="self-end" onClick={visit.leave}>{t('block.modelRoomLeave')}</Button>
            <p className="m-0 rounded bg-card px-3 py-2 text-card-foreground empty:bg-transparent" aria-live="polite">
              {surface !== null && t(surface ? 'block.modelRoomTap' : 'block.modelRoomFind')}
            </p>
          </div>,
          document.body,
        )}
    </div>
  )
}
