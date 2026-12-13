import assert from 'node:assert/strict'
import { test } from 'node:test'
import { sectionParts } from '../src/sectionText.ts'

// As pymupdf extracts a paper whose math font maps its glyphs to control and private-use code points.
const extracted = [
  'W\x01r,h\x02 = \x04\x08',
  '\t3 −3',
  'r',
  'h \x0b',
  '5',
  '',
  ' \x07 h,',
  '\x018\x02',
  'where \x04=63/478\x08h2 in two spatial dimensions.',
  'The motion of each particle is governed by momentum',
  'dvi\x01t\x02',
  'dt',
  '= −\x01Pi\x01t\x02 + ',
  'and mass conservation �represented by',
  'II.',
  'Results',
].join('\n')

test('a cited section shows its prose without missing glyphs and each run of formula lines as one mark', () => {
  assert.deepEqual(sectionParts(extracted), [
    null,
    'where =63/478h2 in two spatial dimensions.\nThe motion of each particle is governed by momentum',
    null,
    'and mass conservation represented by\nII.\nResults',
  ])
})

test('a section with no formula stays as it is', () => {
  assert.deepEqual(sectionParts('Contact angle\n\nThe drop spreads until 42°.'), ['Contact angle\n\nThe drop spreads until 42°.'])
  assert.deepEqual(sectionParts('接触角の測定方法について述べる。\n5'), ['接触角の測定方法について述べる。\n5'])
})

test('tables, numbers, short CJK words and short prose lines without broken glyphs stay readable', () => {
  for (const text of [
    'Table 1\nRun\tAngle\n1\t42\n2\t57\n3\t61\nThe table shows angles.',
    '接触角\n液滴\n濡れ\n液滴の濡れ性を測定した。',
    'Contact angle\nof the\nin a\nthe drop spreads on the wall.',
    'Results\n12.5\n13.1\n14.0\nmore text follows here.',
  ])
    assert.deepEqual(sectionParts(text), [text])
})

test('blank lines around a formula keep the paragraph breaks whether it is marked or not', () => {
  assert.deepEqual(sectionParts('Before.\n\nW\x01r\x02\nh \x0b\n\nAfter.'), ['Before.\n', null, '\nAfter.'])
  assert.deepEqual(sectionParts('Before.\n\nh \x0b\n\nAfter.'), ['Before.\n\nh \n\nAfter.'])
})
