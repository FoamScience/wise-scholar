import assert from 'node:assert/strict'
import { test } from 'node:test'
import i18n from '../src/i18n.ts'
import { moduleDone, unitDone } from '../src/course.ts'
import type { Block, Capstone, Concept, Lesson } from '../src/course.ts'
import { conceptStats } from '../src/mapStats.ts'

const block = (id: number, kind: string): Block => ({ id, lesson_id: 1, kind, markdown: '', data: null, created: '', position: id })
const concept = (extra: Partial<Concept> = {}): Concept => ({ id: 1, module: 'M', title: 'U1', known: 0, mastery: null, kind: 'concept', due: 0, needs: [], placed_out: false, skipped: 0, ...extra })
const lesson = (...kinds: string[]): Lesson => ({ id: 1, title: '', phase: 'lesson', concept_id: 1, messages: [], blocks: kinds.map((k, i) => block(i + 1, k)), running: false })

test('a known unit of a replay its reader never touched is done and placed out, though its imported lesson is there', async () => {
  await i18n.changeLanguage('en')
  const untouched = concept({ known: 1, placed_out: true })
  assert.equal(unitDone(untouched, lesson('prose', 'quiz')), true)
  assert.equal(conceptStats(untouched, lesson('prose', 'quiz'), i18n.t), 'placed out')
})

test('a known unit whose lesson was begun is done only once that lesson is finished', async () => {
  await i18n.changeLanguage('en')
  const begun = concept({ known: 1 })
  assert.equal(unitDone(begun, lesson('prose')), false)
  assert.equal(conceptStats(begun, lesson('prose'), i18n.t), 'started')
  assert.equal(unitDone(begun, lesson('prose', 'done')), true)
  assert.equal(unitDone(concept({ known: 1, placed_out: true }), undefined), true)
  assert.equal(unitDone(concept(), undefined), false)
})

test('a module is finished with a practice unit that has nothing left, whose own row still says not started', async () => {
  await i18n.changeLanguage('en')
  const known = concept({ id: 1, known: 1, placed_out: true })
  const spent = concept({ id: 2, kind: 'practice', nothing_left: true, unwritten: 1 })
  const opened = { ...lesson(), id: 2, concept_id: 2 }
  assert.equal(moduleDone([known, spent], [], []), true)
  assert.equal(unitDone(spent, undefined), false)
  assert.equal(conceptStats(spent, undefined, i18n.t), 'not started')
  assert.equal(moduleDone([known, spent], [opened], []), false)
  assert.equal(moduleDone([known, { ...spent, nothing_left: false }], [], []), false)
  const project = { done: 1, milestones: [{}] } as Capstone
  assert.equal(moduleDone([concept()], [], [project]), true)
  assert.equal(moduleDone([concept()], [], [{ ...project, done: 0 }]), false)
})
