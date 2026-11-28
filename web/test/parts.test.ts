import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import i18n from '../src/i18n.ts'
import { ModelCard } from '../src/Model.tsx'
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
