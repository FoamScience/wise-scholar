import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import i18n from '../src/i18n.ts'
import { LicenceChoice, licenceOptions, openLicence } from '../src/Publish.tsx'
import type { Licence } from '../src/Publish.tsx'

await i18n.changeLanguage('en')

const licences: Licence[] = ['CC-BY-SA-4.0', 'CC-BY-4.0', 'CC-BY-NC-SA-4.0', 'all-rights-reserved']
const preview = { licences, clashes: { 'CC-BY-SA-4.0': ['Onion cells'], 'CC-BY-4.0': ['Onion cells', 'Leaf'], 'all-rights-reserved': ['Leaf'] } }

test('the licences the redrawn images do not allow cannot be chosen, and the images are named', () => {
  assert.deepEqual(
    licenceOptions(preview).map((o) => [o.licence, o.disabled]),
    [['CC-BY-SA-4.0', true], ['CC-BY-4.0', true], ['CC-BY-NC-SA-4.0', false], ['all-rights-reserved', true]],
  )
  const html = renderToStaticMarkup(createElement(LicenceChoice, { preview, licence: openLicence(preview, 'CC-BY-SA-4.0'), onLicence: () => {} }))
  assert.match(html, /<span data-slot="select-value"[^>]*>CC BY-NC-SA 4.0: not for commercial use<\/span>/)
  assert.match(html, /only the licences they allow can be chosen: Onion cells, Leaf<\/p>/)
  assert.equal(renderToStaticMarkup(createElement(LicenceChoice, { preview: { licences, clashes: {} }, licence: 'CC-BY-SA-4.0', onLicence: () => {} })).includes('only the licences they allow'), false)
})

test('the first licence every redrawn image allows is picked in place of one they do not', () => {
  assert.equal(openLicence(preview, 'CC-BY-SA-4.0'), 'CC-BY-NC-SA-4.0')
  assert.equal(openLicence(preview, 'CC-BY-NC-SA-4.0'), 'CC-BY-NC-SA-4.0')
  assert.equal(openLicence({ licences, clashes: {} }, 'CC-BY-SA-4.0'), 'CC-BY-SA-4.0')
})
