import './app.css'
import { build } from './modelStage'

// The page the server photographs for a model's snapshot, as the learner first sees it: #<sha256 of the stored GLB>, then
// /<JSON of the part and hidden nodes> when parts start hidden. body[data-drawn] tells the server the picture is final.
const [digest, view] = location.hash.slice(1).split('/')
const { parts, hidden }: { parts: string[]; hidden: string[] } = view ? JSON.parse(decodeURIComponent(view)) : { parts: [], hidden: [] }
const canvas = document.querySelector('canvas')!
const frame = () => new Promise(requestAnimationFrame)
// the renderer takes the canvas's laid-out size when it first observes it, a frame or more after it is built
const sized = () => canvas.width === Math.floor(canvas.clientWidth * devicePixelRatio) && canvas.height === Math.floor(canvas.clientHeight * devicePixelRatio)

build(canvas, `/api/models/${digest}.glb`, parts.map((node) => ({ node, label: '' })), () => {}, new AbortController().signal)
  .then(async (built) => {
    while (!sized()) await frame()
    built!.stage.paint(null, hidden.map((node) => parts.indexOf(node)))
    built!.stage.pose(0, 0, 'x')
  })
  .catch((e: Error) => (document.body.dataset.error = e.message || String(e)))
  .finally(() => (document.body.dataset.drawn = 'yes'))
