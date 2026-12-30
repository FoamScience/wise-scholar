import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import i18n from '../src/i18n.ts'
import { ModelCredit } from '../src/Model.tsx'

await i18n.changeLanguage('en')

test('a model credit shows its web addresses as links and all else as text', () => {
  const credit = 'heart: A Library (https://example.org/a), CC BY (https://creativecommons.org/licenses/by/4.0/) <img src=x> javascript:x'
  const html = renderToStaticMarkup(createElement(ModelCredit, { credit }))
  assert.deepEqual([...html.matchAll(/href="([^"]+)"/g)].map((m) => m[1]), ['https://example.org/a', 'https://creativecommons.org/licenses/by/4.0/'])
  assert.ok(!html.includes('<img') && html.includes('Model: heart'))
  assert.equal(renderToStaticMarkup(createElement(ModelCredit, {})), '')
})
