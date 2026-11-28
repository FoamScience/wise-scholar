import './app.css'
import { build } from './modelStage'

// The page the server photographs for a model's snapshot (#<sha256> of the stored GLB): the model whole, from the
// angle the learner first sees, no part picked. body[data-drawn] tells the server the picture is final.
const canvas = document.querySelector('canvas')!
const frame = () => new Promise(requestAnimationFrame)
// the renderer takes the canvas's laid-out size when it first observes it, a frame or more after it is built
const sized = () => canvas.width === Math.floor(canvas.clientWidth * devicePixelRatio) && canvas.height === Math.floor(canvas.clientHeight * devicePixelRatio)

build(canvas, `/api/models/${location.hash.slice(1)}.glb`, [], () => {}, new AbortController().signal)
  .then(async (built) => {
    while (!sized()) await frame()
    built!.stage.paint(null, [])
    built!.stage.pose(0, 0, 'x')
  })
  .catch((e: Error) => (document.body.dataset.error = e.message || String(e)))
  .finally(() => (document.body.dataset.drawn = 'yes'))
