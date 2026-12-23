// page.waitForFunction(async () => ...) returns at once: Playwright takes the Promise for a truthy value (checked with Chrome and
// playwright-core in this repo). Anything that has to wait for an API answer uses this helper, which polls from node and awaits the page.
export async function until(page, fn, timeout = 30000, every = 300) {
  const end = Date.now() + timeout;
  for (;;) {
    if (await page.evaluate(fn)) return;
    if (Date.now() > end) throw new Error(`time-out na ${timeout} ms bij: ${String(fn).replace(/\s+/g, ' ').slice(0, 140)}`);
    await page.waitForTimeout(every);
  }
}

/** Waits until the scan is done. A scan that failed, was cancelled or never started ends the wait at once, with the reason the app gives. */
export async function scanDone(page, timeout = 150000) {
  const seen = () => page.evaluate(async () => (await (await fetch('/api/state')).json()).jobs.filter((j) => j.kind === 'scan').map((j) => ({ state: j.state, step: j.step, error: j.error, log: j.log })));
  const end = Date.now() + timeout;
  for (let first = Date.now() + 15000; ;) {
    const jobs = await seen();
    if (jobs.some((j) => j.state === 'done')) return;
    const why = JSON.stringify(jobs).slice(0, 900);
    if (jobs.length && jobs.every((j) => j.state !== 'running')) throw new Error(`de scan is niet gelukt: ${why}`);
    if (!jobs.length && Date.now() > first) throw new Error('de scan is niet gestart');
    if (Date.now() > end) throw new Error(`de scan is na ${timeout} ms nog bezig: ${why}`);
    await page.waitForTimeout(300);
  }
}
