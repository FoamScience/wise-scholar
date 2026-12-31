/** Keeps to one WebXR session at a time, from the request until it ends. */
export function visits() {
  let busy = false
  let turn = 0
  let session: XRSession | null = null
  // a session may be ending by itself already
  const end = (s: XRSession | null) => s?.end().catch(() => {})
  return {
    /** Asks for a session and stays inside while it lasts; does nothing while another is asked for or runs. */
    async start(ask: () => Promise<XRSession>, inside: (session: XRSession) => Promise<void>) {
      if (busy) return
      busy = true
      const mine = turn
      try {
        const got = await ask()
        if (mine !== turn) return void (await end(got))
        session = got
        await inside(got)
      } catch (e) {
        if (mine === turn) throw e
      } finally {
        busy = false
        session = null
      }
    },
    leave: () => void end(session),
    /** Leaves, and ends a session still being asked for as soon as it comes. */
    cancel() {
      turn++
      end(session)
    },
  }
}
