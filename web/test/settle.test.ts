import assert from 'node:assert/strict'
import { mock, test } from 'node:test'
import { settler } from '../src/settle.ts'

test('a model view is sent once it stands still, and one still waiting is sent when the card goes', () => {
  mock.timers.enable({ apis: ['setTimeout'] })
  try {
    const sent: number[] = []
    const views = settler<number>((v) => sent.push(v), 1200)
    views.put(1)
    mock.timers.tick(1000)
    views.put(2)
    mock.timers.tick(1000)
    assert.deepEqual(sent, [])
    mock.timers.tick(200)
    assert.deepEqual(sent, [2])
    views.put(3)
    views.flush()
    views.flush()
    mock.timers.tick(5000)
    assert.deepEqual(sent, [2, 3])
  } finally {
    mock.timers.reset()
  }
})
