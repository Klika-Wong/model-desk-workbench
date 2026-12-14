// A visibility change cancels the in-flight read as well as its next timer.
export function pollWhileVisible(
  read: (signal: AbortSignal) => Promise<number | undefined>,
  onError: (error: Error) => void,
  retryMs: number,
) {
  let current: AbortController | undefined;
  let timer: number | undefined;
  let failures = 0;
  async function poll() {
    const controller = new AbortController();
    current = controller;
    let delay: number | undefined;
    try {
      delay = await read(controller.signal);
      if (!controller.signal.aborted) failures = 0;
    } catch (error) {
      if (!controller.signal.aborted) {
        onError(error instanceof Error ? error : new Error(String(error)));
        delay = Math.min(15000, retryMs * 2 ** Math.min(++failures, 5));
      }
    }
    if (!controller.signal.aborted && !document.hidden && delay !== undefined) {
      timer = window.setTimeout(poll, delay);
    }
  }
  function stop() {
    current?.abort();
    window.clearTimeout(timer);
  }
  function visibility() {
    stop();
    if (!document.hidden) void poll();
  }
  document.addEventListener('visibilitychange', visibility);
  visibility();
  return () => {
    stop();
    document.removeEventListener('visibilitychange', visibility);
  };
}
