// Opt-in offline smoke fixture. Only serve a local canvas in a fresh test root.
import { chromium } from 'playwright-core'
import { join } from 'node:path'
import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'

const root = process.env.ICE_FAKE_ROOT
const key = process.env.ICE_ROTATION_KEY
assert.ok(root && root === process.env.LOCALAPPDATA && ['A', 'B'].includes(key))
const mac = process.platform === 'darwin'
if (mac) assert.equal(root, process.env.HOME)
const base = mac ? join(root, 'Library', 'Application Support') : root
const launch = chromium.launchPersistentContext.bind(chromium)
chromium.launchPersistentContext = async (path, options) => {
  assert.equal(path, join(base, 'IceAgeAutoCompanion', 'DualLoginTest', key))
  assert.equal(options.headless, process.env.ICE_EXPECT_HEADLESS === '1')
  const context = await launch(path, {...options, serviceWorkers:'block'})
  await context.route('**/*', async route => {
    if (route.request().resourceType() !== 'document') return route.abort()
    await route.fulfill({contentType:'text/html', body:`<canvas width="1080" height="1920" style="width:476px;height:846px"></canvas>
      <script>
        const c = document.querySelector('canvas').getContext('2d')
        c.fillStyle = '${key === 'A' ? 'steelblue' : 'coral'}'
        c.fillRect(0,0,1080,1920)
        c.fillStyle = 'white'
        c.fillRect(0,0,200,200)
        document.title = localStorage.getItem('account') || 'fresh'
        localStorage.setItem('account', '${key}')
      </script>`})
  })
  const observe = page => page.on('load', async () => {
    if (page.url() !== 'about:blank')
      await writeFile(join(root, key + '.state'), await page.title())
  })
  context.pages().forEach(observe)
  context.on('page', observe)
  return context
}
