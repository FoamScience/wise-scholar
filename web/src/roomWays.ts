/** How this browser can show a model in the learner's surroundings: AR through WebXR or iOS Quick Look, and VR. */
export type RoomWays = { ar: 'webxr' | 'quicklook' | null; vr: boolean }

type Browser = { xr?: Pick<XRSystem, 'isSessionSupported'>; userAgent: string }

// a phone's browser may offer VR for cardboard viewers; the VR button is for headsets
const PHONE = /Android(?!.*(Quest|Oculus|Pico|\bVR\b)).*\bMobile\b/

/** WebXR is there in a secure context only; quickLook says whether links may carry rel="ar". */
export async function roomWays(browser: Browser, quickLook: boolean): Promise<RoomWays> {
  const can = (mode: XRSessionMode) => browser.xr?.isSessionSupported(mode).catch(() => false) ?? Promise.resolve(false)
  const [ar, vr] = await Promise.all([can('immersive-ar'), can('immersive-vr')])
  return { ar: ar ? 'webxr' : quickLook ? 'quicklook' : null, vr: vr && !PHONE.test(browser.userAgent) }
}

/** What the dialog says above Start, as the end of a string's key; null when an error says it. */
export function roomStatus(now: { empty: boolean; asking: boolean; ready: boolean; failed: boolean }) {
  if (now.empty) return 'Empty'
  if (now.asking) return 'Asked'
  if (now.ready) return 'Size'
  return now.failed ? null : 'Wait'
}
