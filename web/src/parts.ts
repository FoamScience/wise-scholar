// A term in the lesson text (`[left ventricle](#part-ventricle)`) and the figure part it names
// (`data-part="ventricle"`) light up together: pointing at either marks both, and the figure dims its other parts.
// A term names the part in one block: the nearest one above it that has the part, else the first one below.
const SCOPE = '.lesson, .book-chapter'

// `[the peak](#plot-12-x=3.2)` in the lesson text pins the point of plot 12 nearest x = 3.2.
export const PIN_PLOT = 'ws:pin-plot'

export function pinPlot(id: number, x: number) {
  document.getElementById(`block-${id}`)?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  document.dispatchEvent(new CustomEvent(PIN_PLOT, { detail: { id, x } }))
}
const LINKED = '[data-ref], [data-part]'

// Sent from a part as it lights up or goes out (detail: on), for drawings the classes cannot reach, such as a 3D model.
export const PART_LIT = 'ws:part-lit'

const blockOf = (e: Element | undefined) => e?.closest('.block') ?? null

function partNamed(linked: Element[], term: Element, id: string): Element | undefined {
  const parts = linked.filter((e) => e.getAttribute('data-part') === id)
  const at = linked.indexOf(term)
  return parts.findLast((p) => linked.indexOf(p) < at) ?? parts[0]
}

/** Scrolls the block with the part a term names into view: whole, else from its top, else as far down as the part.
 * Returns the part, or undefined when the lesson has none of that name. */
export function showPart(term: Element): Element | undefined {
  const scope = term.closest(SCOPE) ?? document
  const part = partNamed([...scope.querySelectorAll(LINKED)], term, term.getAttribute('data-ref')!)
  const block = blockOf(part)
  if (!part || !block) return undefined
  const pane = block.closest('main')?.clientHeight ?? window.innerHeight
  const top = block.getBoundingClientRect().top
  const fits = (e: Element) => e.getBoundingClientRect().bottom - top <= pane
  const [shown, at]: [Element, ScrollLogicalPosition] = fits(block) ? [block, 'nearest'] : fits(part) ? [block, 'start'] : [part, 'end']
  const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  shown.scrollIntoView({ block: at, behavior: still ? 'instant' : 'smooth' })
  return part
}

/** Moves the focus to a part. One that takes none, as in a drawn figure, can hold it until it leaves. */
export function focusPart(part: HTMLElement | SVGElement) {
  if (part.tabIndex < 0 && !part.hasAttribute('tabindex')) {
    part.setAttribute('tabindex', '-1')
    part.addEventListener('blur', () => part.removeAttribute('tabindex'), { once: true })
  }
  part.focus({ preventScroll: true })
}

/** Lights or puts out the parts named id in the block `from` points into, and the terms that name them. */
export function lit(scope: ParentNode, from: Element, id: string, on: boolean) {
  const linked = [...scope.querySelectorAll<Element>(LINKED)]
  const parts = linked.filter((e) => e.getAttribute('data-part') === id)
  const named = (term: Element) => blockOf(partNamed(linked, term, id))
  const block = from.hasAttribute('data-part') ? blockOf(from) : named(from)
  for (const part of parts) {
    if (blockOf(part) !== block) continue
    part.classList.toggle('part-on', on)
    part.closest('.figure-box')?.classList.toggle('parts-focus', on)
    part.dispatchEvent(new CustomEvent(PART_LIT, { bubbles: true, detail: on }))
  }
  for (const term of linked) {
    if (term.getAttribute('data-ref') === id && named(term) === block) term.classList.toggle('term-on', on)
  }
}

function target(e: Event): { scope: ParentNode; el: Element; id: string } | null {
  const el = (e.target as Element | null)?.closest?.(LINKED)
  const id = el?.getAttribute('data-ref') ?? el?.getAttribute('data-part')
  if (!el || !id) return null
  return { scope: el.closest(SCOPE) ?? document, el, id }
}

/** Listens once for the whole page, so figures and text rendered later link without wiring of their own. */
export function linkParts() {
  const show = (e: Event) => {
    const t = target(e)
    if (t) lit(t.scope, t.el, t.id, true)
  }
  const hide = (e: Event) => {
    const t = target(e)
    // The pointer leaving a term the keyboard is on leaves it lit, and so does focus leaving one under the pointer.
    const held = e.type === 'pointerout' ? t?.el.contains(document.activeElement) : t?.el.matches(':hover')
    if (t && !held) lit(t.scope, t.el, t.id, false)
  }
  document.addEventListener('pointerover', show)
  document.addEventListener('pointerout', hide)
  document.addEventListener('focusin', show)
  document.addEventListener('focusout', hide)
}
