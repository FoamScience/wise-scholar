import assert from 'node:assert/strict'
import { test } from 'node:test'
import * as three from 'three'
import { USDZExporter } from 'three/examples/jsm/exporters/USDZExporter.js'
import { unzipSync } from 'three/examples/jsm/libs/fflate.module.js'
import { VIRIDIS, fieldRange } from '../src/legend.ts'
import { ahead, enterRoom, placement, quickLookModel, roomScale, roomSize, subject, twoSided, viridisPlaces } from '../src/roomView.ts'
import type { Room } from '../src/modelStage.ts'
import { roomStatus, roomWays } from '../src/roomWays.ts'
import { visits } from '../src/visit.ts'

const box = (x: number, y: number, z: number) => new three.Box3(new three.Vector3(0, 0, 0), new three.Vector3(x, y, z))
const near = (a: three.Vector3, b: number[]) => a.toArray().forEach((v, i) => assert.ok(Math.abs(v - b[i]) < 1e-6, `${a.toArray()} is not ${b}`))

/** A page scene with a hub, 2 units wide on the floor, and a shroud above it; the renderer runs a session the test steps. */
function scene() {
  const hub = new three.Mesh(new three.BoxGeometry(2, 1, 1), new three.MeshStandardMaterial({ color: '#888888' }))
  const shroud = new three.Mesh(new three.BoxGeometry(8, 8, 8), new three.MeshStandardMaterial())
  hub.position.set(10, 0.5, 0)
  shroud.position.set(10, 4, 0)
  const model = new three.Group().add(hub, shroud)
  const page = new three.Scene().add(model)
  const camera = new three.PerspectiveCamera()
  camera.position.set(10, 0, 5)
  const session = Object.assign(new EventTarget(), { enabledFeatures: ['hit-test'], environmentBlendMode: 'opaque', end: async () => {
    pageLoop = true
    xr.dispatchEvent({ type: 'sessionend' } as never)
  } })
  // as in three.js: its own setter starts the window's loop too, a session's start stops that one and its end starts it
  let loop: ((time: number, frame?: unknown) => void) | null = null
  let pageLoop = false
  const xr = Object.assign(new three.EventDispatcher(), { enabled: false, isPresenting: false, setReferenceSpaceType() {}, setSession: async () => void (pageLoop = false), setAnimationLoop: (f: typeof loop) => void (loop = f), getReferenceSpace: () => 'local' })
  const renderer = { xr, setAnimationLoop: (f: typeof loop) => {
    loop = f
    pageLoop = f !== null
  }, render() {} }
  let redrawn = 0
  const room = { three, renderer, scene: page, sun: new three.DirectionalLight(), camera, model, plane: new three.Plane(new three.Vector3(-1, 0, 0), 10), redraw: () => redrawn++ } as unknown as Room
  return { room, hub, shroud, session, page, model, xr, redrawn: () => redrawn, frame: (f: unknown) => loop!(0, f), looping: () => loop !== null, pageLooping: () => pageLoop }
}

test('AR and VR are offered only where the browser has them, and VR not on a phone', async () => {
  const xr = (...modes: string[]) => ({ isSessionSupported: async (m: string) => modes.includes(m) })
  const phone = 'Mozilla/5.0 (Linux; Android 16; Pixel 9) AppleWebKit/537.36 Chrome/140.0.0.0 Mobile Safari/537.36'
  const quest = 'Mozilla/5.0 (Linux; Android 14; Quest 3) AppleWebKit/537.36 OculusBrowser/40.0 Chrome/140.0.0.0 Mobile VR Safari/537.36'
  assert.deepEqual(await roomWays({ userAgent: phone, xr: xr('immersive-ar', 'immersive-vr') }, false), { ar: 'webxr', vr: false })
  assert.deepEqual(await roomWays({ userAgent: quest, xr: xr('immersive-ar', 'immersive-vr') }, false), { ar: 'webxr', vr: true })
  assert.deepEqual(await roomWays({ userAgent: 'iPhone' }, true), { ar: 'quicklook', vr: false })
  // outside a secure context a browser has no navigator.xr
  assert.deepEqual(await roomWays({ userAgent: phone }, false), { ar: null, vr: false })
  assert.deepEqual(await roomWays({ userAgent: 'Chrome', xr: { isSessionSupported: async () => Promise.reject(new Error('blocked')) } }, false), { ar: null, vr: false })
})

test('a model of a believable size in metres keeps it, one in another unit is brought to half a metre', () => {
  assert.deepEqual([roomScale(box(0.3, 0.2, 0.1)), roomSize(box(0.3, 0.2, 0.1))], [1, 0.3])
  for (const longest of [0.002, 1.6, 250]) assert.ok(Math.abs(roomSize(box(longest / 2, longest, longest / 3))! - 0.5) < 1e-9)
  assert.equal(roomScale(new three.Box3()), 1)
})

test('with every part hidden there is no size to show', () => {
  const { room, hub, shroud } = scene()
  hub.visible = shroud.visible = false
  assert.equal(roomSize(subject(room).box), null)
})

test('the model stands on the spot with the side the learner had in view turned to them', () => {
  const what = { box: new three.Box3(new three.Vector3(-100, 50, -100), new three.Vector3(100, 150, 100)), facing: Math.PI / 2 }
  const place = placement(three, what, new three.Vector3(1, 0.7, -2), 0)
  near(new three.Vector3(0, 50, 0).applyMatrix4(place), [1, 0.7, -2])
  near(new three.Vector3(100, 50, 0).applyMatrix4(place), [1, 0.7, -1.75])
  const down = new three.Quaternion().setFromEuler(new three.Euler(-0.6, 0, 0))
  const at = ahead(three, what, new three.Vector3(0, 1.6, 0), down)
  assert.ok(at.z < -0.8 && Math.abs(at.x) < 1e-9)
  assert.ok(Math.abs(at.y + 0.125 - 1.3) < 1e-9)
})

test('a hidden part counts neither for the size nor in the Quick Look file', async () => {
  const { room, shroud } = scene()
  assert.equal(subject(room).box.getSize(new three.Vector3()).x, 8)
  shroud.visible = false
  assert.equal(subject(room).box.getSize(new three.Vector3()).x, 2)
  const stand = quickLookModel(three, room, null)
  assert.equal(stand.children.length, 1)
  const usdz = unzipSync(await new USDZExporter().parseAsync(stand))
  assert.equal(Object.keys(usdz).filter((f) => f.startsWith('geometries/')).length, 1)
})

test('a field keeps its colours in the Quick Look file: each vertex reads its own from the colour map', () => {
  const colours = new three.BufferAttribute(new Float32Array(VIRIDIS.flatMap(([, c]) => new three.Color(c).toArray())), 3)
  const places = viridisPlaces(three, colours)
  VIRIDIS.forEach(([place], v) => assert.ok(Math.abs(places.getX(v) - place) < 0.005))

  const { room, hub, shroud } = scene()
  shroud.visible = false
  hub.material = new three.MeshBasicMaterial({ vertexColors: true }) as never
  hub.geometry.setAttribute('color', new three.Float32BufferAttribute(Array.from({ length: hub.geometry.attributes.position.count }, () => new three.Color('#21918c').toArray()).flat(), 3))
  const strip = new three.Texture()
  const part = quickLookModel(three, room, strip).children[0] as three.Mesh<three.BufferGeometry, three.MeshStandardMaterial>
  assert.deepEqual([part.material.emissiveMap, part.material.color.getHex(), part.material.emissive.getHex()], [strip, 0, 0xffffff])
  assert.ok(Math.abs(part.geometry.attributes.uv.getX(0) - 0.5) < 0.005)
  const plain = quickLookModel(three, room, null).children[0] as three.Mesh<three.BufferGeometry, three.MeshStandardMaterial>
  assert.equal(plain.material.emissive.getHexString(), '21918c')
})

test('a very large or very small end of a field range is written as a power of ten', () => {
  assert.deepEqual(fieldRange(0, 12500, 'Pa', 'en'), ['0 Pa', '12,500 Pa'])
  assert.deepEqual(fieldRange(-1.2345e-300, 1.2345e300, 'Pa', 'en'), ['-1.235E-300 Pa', '1.235E300 Pa'])
})

test('the ends of a field range take as many digits as tell them apart', () => {
  assert.deepEqual(fieldRange(1000.01, 1000.04, 'K', 'en'), ['1,000.01 K', '1,000.04 K'])
  assert.deepEqual(fieldRange(1e9, 1e9 + 1, '', 'en'), ['1E9', '1.000000001E9'])
  assert.deepEqual(fieldRange(1.23456, 2.5, '', 'en'), ['1.235', '2.5'])
  assert.ok(fieldRange(0.1 + 0.2, 0.1 + 0.2 + 2 ** -54, '', 'en').every((v) => v.length < 20))
})

test('an open surface can be seen from behind in the Quick Look file', () => {
  const twice = twoSided(three, new three.PlaneGeometry(1, 1))
  assert.deepEqual([twice.index!.count, twice.attributes.position.count], [12, 8])
  assert.deepEqual([twice.attributes.normal.getZ(0), twice.attributes.normal.getZ(4)], [1, -1])
  const solid = new three.Mesh(twice, new three.MeshBasicMaterial())
  const seen = (z: number) => new three.Raycaster(new three.Vector3(0.1, 0.2, z), new three.Vector3(0, 0, -Math.sign(z))).intersectObject(solid).length
  assert.deepEqual([seen(1), seen(-1)], [1, 1])
})

test('in a session the model waits in front, goes where a tap finds a floor but not a wall, and the page gets its scene back', async () => {
  const { room, hub, shroud, session, page, model, xr, redrawn, frame, looping, pageLooping } = scene()
  shroud.visible = false
  const upright = new three.Matrix4().makeTranslation(1, -1.4, -2)
  let surface: three.Matrix4 | null = null
  Object.assign(session, { requestReferenceSpace: async () => 'viewer', requestHitTestSource: async () => 'hits' })
  const eye = { transform: { position: { x: 0, y: 0, z: 0 }, orientation: { x: 0, y: 0, z: 0, w: 1 } } }
  const now = { getViewerPose: () => eye, getHitTestResults: () => (surface ? [{ getPose: () => ({ transform: { matrix: surface!.toArray() } }) }] : []) }
  const heard: boolean[] = []
  const done = enterRoom(room, session as unknown as XRSession, { rtl: false }, (found) => heard.push(found))
  await new Promise((r) => setTimeout(r))
  const tap = () => session.dispatchEvent(new Event('select'))
  const foot = () => {
    page.updateMatrixWorld(true)
    return hub.localToWorld(new three.Vector3(0, -0.5, 0))
  }

  frame(now)
  assert.ok(foot().z < -0.8 && Math.abs(foot().x) < 1e-9 && foot().y < -0.3)
  assert.equal(shroud.visible, false)
  surface = new three.Matrix4().makeRotationX(Math.PI / 2).setPosition(0, 0, -1)
  frame(now)
  assert.deepEqual(heard, [])
  assert.ok(page.background)
  assert.deepEqual([looping(), pageLooping()], [true, false])
  surface = upright
  frame(now)
  tap()
  assert.deepEqual(heard, [true])
  near(foot(), [1, -1.4, -2])
  // the cut goes through the model's middle on the page and in the room
  assert.ok(Math.abs(room.plane.distanceToPoint(foot())) < 1e-6)

  await session.end()
  await done
  near(foot(), [10, 0, 0])
  assert.deepEqual([room.plane.constant, room.plane.normal.x, model.parent === page, page.children.length], [10, -1, true, 1])
  assert.deepEqual([page.background, xr.enabled, looping(), pageLooping(), redrawn()], [null, false, false, false, 1])
})

test('leaving before the setup is finished is no failure, and the page draws again', async () => {
  const over = () => Promise.reject(new Error('the session has ended'))
  // the setup breaks off, or three.js finishes it after the session is over
  for (const rest of [over, async () => {}]) {
    const { room, session, page, model, xr, looping, pageLooping, redrawn } = scene()
    let resume = () => {}
    const paused = new Promise<void>((go) => (resume = go))
    Object.assign(xr, {
      setSession: async () => {
        await paused
        await rest()
        xr.isPresenting = true
      },
    })
    Object.assign(session, { requestReferenceSpace: over })
    const done = enterRoom(room, session as unknown as XRSession, { rtl: false }, () => {})
    await session.end()
    Object.assign(session, { end: over })
    resume()
    await done
    assert.deepEqual([model.parent === page, page.children.length, xr.enabled, xr.isPresenting, looping(), pageLooping(), redrawn()], [true, 1, false, false, false, false, 1])
  }
})

test('a session that cannot start leaves the page as it was and says why', async () => {
  const { room, session, page, model, xr, looping } = scene()
  Object.assign(xr, { setSession: async () => Promise.reject(new Error('no layer')) })
  await assert.rejects(enterRoom(room, session as unknown as XRSession, { rtl: false }, () => {}), /no layer/)
  assert.deepEqual([model.parent === page, page.children.length, xr.enabled, looping()], [true, 1, false, false])
})

/** A session request the test answers, and what became of its session. */
function request() {
  const seen = { asked: 0, ended: 0, inside: 0 }
  let finish = () => {}
  const session = { end: async () => void (seen.ended++, finish()) } as unknown as XRSession
  let answer: (session: XRSession) => void = () => {}
  let refuse: (e: Error) => void = () => {}
  const ask = () => {
    seen.asked++
    return new Promise<XRSession>((yes, no) => ([answer, refuse] = [yes, no]))
  }
  const inside = () => {
    seen.inside++
    return new Promise<void>((done) => (finish = done))
  }
  return { seen, ask, inside, answer: () => answer(session), refuse: () => refuse(new Error('denied')) }
}
const settle = () => new Promise((r) => setTimeout(r))

test('a session that comes after its dialog was closed ends at once, and a late refusal is not shown', async () => {
  const visit = visits()
  const first = request()
  const done = visit.start(first.ask, first.inside)
  visit.cancel()
  first.answer()
  await done
  assert.deepEqual(first.seen, { asked: 1, ended: 1, inside: 0 })
  const second = request()
  const refused = visit.start(second.ask, second.inside)
  visit.cancel()
  second.refuse()
  await refused
  const third = request()
  const shown = visit.start(third.ask, third.inside)
  third.refuse()
  await assert.rejects(shown, /denied/)
})

test('a second start while one waits or runs asks for nothing, and leaving still ends the first', async () => {
  const visit = visits()
  const first = request()
  const second = request()
  const done = visit.start(first.ask, first.inside)
  await visit.start(second.ask, second.inside)
  first.answer()
  await settle()
  await visit.start(second.ask, second.inside)
  assert.deepEqual([first.seen, second.seen.asked], [{ asked: 1, ended: 0, inside: 1 }, 0])
  visit.leave()
  await done
  assert.equal(first.seen.ended, 1)
  const again = visit.start(second.ask, second.inside)
  second.answer()
  await settle()
  visit.cancel()
  await again
  assert.deepEqual(second.seen, { asked: 1, ended: 1, inside: 1 })
})

test('the dialog says why Start is off, also while the browser waits for a permission asked for earlier', () => {
  const now = { empty: false, asking: false, ready: true, failed: false }
  assert.deepEqual([now, { ...now, ready: false }, { ...now, ready: false, failed: true }, { ...now, empty: true }].map(roomStatus), ['Size', 'Wait', null, 'Empty'])
  assert.equal(roomStatus({ ...now, asking: true }), 'Asked')
  assert.equal(roomStatus({ ...now, asking: true, ready: false }), 'Asked')
})
