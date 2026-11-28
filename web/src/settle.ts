/** Hands on the newest value once it has stood still for `wait` ms; flush hands on one still waiting at once. */
export function settler<T>(send: (value: T) => void, wait: number) {
  let timer: ReturnType<typeof setTimeout> | undefined
  let pending: { value: T } | null = null
  const flush = () => {
    clearTimeout(timer)
    if (pending) send(pending.value)
    pending = null
  }
  const put = (value: T) => {
    clearTimeout(timer)
    pending = { value }
    timer = setTimeout(flush, wait)
  }
  return { put, flush }
}
