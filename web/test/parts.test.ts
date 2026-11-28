import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import i18n from '../src/i18n.ts'
import { ModelCard, modelView, pickPart, toggleHidden } from '../src/Model.tsx'
import type { Shown } from '../src/Model.tsx'
import { drawn, dress, tint } from '../src/modelStage.ts'
import { PART_LIT, lit } from '../src/parts.ts'

await i18n.changeLanguage('en')

// Just what lit() reads: attributes, the enclosing block, classes and the events it sends.
class Node {
  classes = new Set<string>()
  sent: boolean[] = []
  attrs: Record<string, string>
  block: Node | null
  constructor(attrs: Record<string, string>, block: Node | null = null) {
    this.attrs = attrs
    this.block = block
  }
  getAttribute(k: string) {
    return this.attrs[k] ?? null
  }
  hasAttribute(k: string) {
    return k in this.attrs
  }
  closest(sel: string) {
    return sel === '.block' ? this.block : null
  }
  classList = { toggle: (c: string, on: boolean) => (on ? this.classes.add(c) : this.classes.delete(c)) }
  dispatchEvent(e: CustomEvent<boolean>) {
    if (e.type === PART_LIT) this.sent.push(e.detail)
    return true
  }
}

test('a term lights the part in the nearest block above it that has one, not a same-named part elsewhere', () => {
  const figure = new Node({})
  const model = new Node({})
  const figureHub = new Node({ 'data-part': 'hub' }, figure)
  const termOnFigure = new Node({ 'data-ref': 'hub' })
  const modelHub = new Node({ 'data-part': 'hub' }, model)
  const termOnModel = new Node({ 'data-ref': 'hub' })
  const order = [figureHub, termOnFigure, modelHub, termOnModel]
  const scope = { querySelectorAll: () => order } as unknown as ParentNode
  const on = (n: Node) => [n.classes.has('part-on') || n.classes.has('term-on'), n.sent]

  lit(scope, termOnModel as unknown as Element, 'hub', true)
  assert.deepEqual(on(modelHub), [true, [true]])
  assert.deepEqual(on(termOnModel), [true, []])
  assert.deepEqual(on(figureHub), [false, []])
  assert.deepEqual(on(termOnFigure), [false, []])
  lit(scope, termOnModel as unknown as Element, 'hub', false)
  assert.deepEqual(on(modelHub), [false, [true, false]])

  lit(scope, figureHub as unknown as Element, 'hub', true)
  assert.deepEqual([on(figureHub)[0], on(termOnFigure)[0], on(modelHub)[0], on(termOnModel)[0]], [true, true, false, false])
})

test('a model card names its parts for the lesson text and offers to ask about one only when it can', () => {
  const data = { url: '/m.glb', alt: 'a pump', parts: [{ node: 'hub', label: 'Hub' }] }
  const html = renderToStaticMarkup(createElement(ModelCard, { id: 7, caption: 'Pump', data, onAsk: () => {} }))
  assert.ok(html.includes('id="block-7" class="block'))
  assert.ok(html.includes('data-part="hub"'))
  assert.ok(html.includes('Ask about a part'))
  assert.ok(!renderToStaticMarkup(createElement(ModelCard, { id: 7, caption: 'Pump', data })).includes('Ask about a part'))
})

test('a field part shows its vertex colours as the file gives them, picked or not, and a pick outlines it instead', async () => {
  const three = await import('three')
  const plane = new three.Plane()
  const flat = new three.Mesh(new three.BoxGeometry())
  const painted = new three.Mesh(new three.BoxGeometry())
  const viridisMid = new three.Color(0.13, 0.57, 0.55)
  painted.geometry.setAttribute('color', new three.Float32BufferAttribute(Array.from({ length: painted.geometry.attributes.position.count }, () => viridisMid.toArray()).flat(), 3))
  const colours = { part: '#888888', picked: '#00aaaa' }
  const a = dress(three, flat, plane)
  const b = dress(three, painted, plane) as InstanceType<typeof three.MeshBasicMaterial>
  flat.material = a
  painted.material = b
  // unlit and untouched by tone mapping, a vertex shows the material's colour times its own: it must stay the file's
  const shown = () => viridisMid.clone().multiply(b.color).getHexString()
  const outline = () => painted.children.find((c) => c.type === 'LineSegments') as InstanceType<typeof three.LineSegments>
  assert.ok(a instanceof three.MeshStandardMaterial && !a.vertexColors)
  assert.ok(b instanceof three.MeshBasicMaterial && b.vertexColors && !b.toneMapped)
  assert.deepEqual([b.clippingPlanes, (outline().material as InstanceType<typeof three.LineBasicMaterial>).clippingPlanes], [[plane], [plane]])

  tint(flat, 0, null, colours)
  tint(painted, 1, null, colours)
  assert.deepEqual([a.color.getHexString(), shown(), b.opacity, outline().visible], ['888888', viridisMid.getHexString(), 1, false])
  tint(flat, 0, 1, colours)
  tint(painted, 1, 1, colours)
  assert.deepEqual([shown(), b.opacity, outline().visible], [viridisMid.getHexString(), 1, true])
  assert.equal((outline().material as InstanceType<typeof three.LineBasicMaterial>).color.getHexString(), '00aaaa')
  assert.deepEqual([a.transparent, a.opacity < 1], [true, true])
  tint(flat, 0, 0, colours)
  tint(painted, 1, 0, colours)
  assert.deepEqual([a.color.getHexString(), shown(), b.transparent, b.opacity < 1, b.depthWrite, outline().visible], ['00aaaa', viridisMid.getHexString(), true, true, false, false])
})

test('the eye hides a part and unpicks it, picking a hidden part shows it, and the posted view names the hidden parts', () => {
  const parts = [{ node: 'blade', label: 'Blade' }, { node: 'hub', label: 'Hub' }, { node: 'shroud', label: 'Shroud' }]
  let shown: Shown = { picked: 0, hidden: [2] }
  assert.deepEqual([drawn(2, shown.hidden), drawn(0, shown.hidden), drawn(null, [0, 1, 2])], [false, true, true])
  shown = toggleHidden(shown, 0)
  assert.deepEqual(shown, { picked: null, hidden: [0, 2] })
  assert.deepEqual(modelView(parts, shown, 0.5, 0, 'x'), { part: null, hidden: ['blade', 'shroud'], spread: 0.5, cut: 0, axis: 'x' })
  shown = pickPart(shown, 2)
  assert.deepEqual(shown, { picked: 2, hidden: [0] })
  assert.deepEqual(modelView(parts, shown, 0, 0, 'y'), { part: 'shroud', hidden: ['blade'], spread: 0, cut: 0, axis: 'y' })
  assert.deepEqual(toggleHidden(toggleHidden(shown, 1), 1), shown)
  assert.deepEqual(pickPart(shown, null), { picked: null, hidden: [0] })
})

test('a model card starts with the parts hidden as given, their eyes pressed', () => {
  const data = { url: '/m.glb', alt: 'a pump', parts: [{ node: 'blade', label: 'Blade' }, { node: 'shroud', label: 'Shroud' }], hidden: ['shroud'] }
  const html = renderToStaticMarkup(createElement(ModelCard, { id: 7, caption: 'Pump', data }))
  assert.ok(html.includes('aria-pressed="true" aria-label="Hide Shroud"'))
  assert.ok(html.includes('aria-pressed="false" aria-label="Hide Blade"'))
})

test('a model card with a legend shows the field and the range the colours span, in its unit', () => {
  const data = { url: '/m.glb', alt: 'flow', parts: [{ node: 'slice', label: 'Slice' }], legend: { field: 'speed', unit: 'm/s', min: 0, max: 2.5 } }
  const html = renderToStaticMarkup(createElement(ModelCard, { id: 7, caption: 'Flow', data }))
  assert.ok(html.includes('Colours show speed'))
  assert.ok(html.includes('0 m/s') && html.includes('2.5 m/s'))
  assert.ok(html.includes('#440154'))
  assert.ok(!renderToStaticMarkup(createElement(ModelCard, { id: 7, caption: 'Flow', data: { ...data, legend: undefined } })).includes('Colours show'))
})
