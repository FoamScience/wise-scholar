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

/** Lights or puts out the parts named id in the block `from` points into, and the terms that name them. */
export function lit(scope: ParentNode, from: Element, id: string, on: boolean) {
  const linked = [...scope.querySelectorAll<Element>(LINKED)]
  const parts = linked.filter((e) => e.getAttribute('data-part') === id)
  const blockOf = (e: Element | undefined) => e?.closest('.block') ?? null
  const named = (term: Element) => {
    const at = linked.indexOf(term)
    return blockOf(parts.findLast((p) => linked.indexOf(p) < at) ?? parts[0])
  }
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
