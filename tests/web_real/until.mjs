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
