import {test} from 'node:test'
import {launchOptions, measure} from '../web_launch.mjs'
import assert from 'node:assert/strict'
import {GameCapture, viewport, canvasPixels} from '../web_capture.mjs'

test('a busy document encoder cannot stall collection of an already drawn frame', async t => {
  const surface = {tagName:'CANVAS',width:1080,height:1920,
    getBoundingClientRect:()=>({left:0,top:0,width:450,height:800})}
  const preview = {clearRect(){},drawImage(){},getImageData:()=>({data:new Uint8Array(1024).fill(255)})}
  const globals = {
    document: {elementFromPoint:()=>surface, createElement:()=>({
      getContext:()=>preview, toBlob(){} // The document never receives an idle callback.
    })},
    getComputedStyle:()=>({visibility:'visible'}),
    OffscreenCanvas: class {
      constructor(width,height){ this.width=width; this.height=height }
      getContext(){ return preview }
      async convertToBlob(){ return this.width+'x'+this.height }
    },
    FileReader: class {
      readAsDataURL(value){ this.result='data:image/png;base64,'+value; this.onload() }
    }
  }
  for (const [key,value] of Object.entries(globals)) {
    const previous = Object.getOwnPropertyDescriptor(globalThis,key)
    t.after(()=>previous ? Object.defineProperty(globalThis,key,previous) : delete globalThis[key])
    Object.defineProperty(globalThis,key,{value,configurable:true})
  }
  const node = {evaluate:(fn,height)=>fn(surface,height)}
  const result = await Promise.race([canvasPixels(node,{parentFrame:()=>null},1280),
    new Promise(resolve=>setTimeout(()=>resolve(null),200))])
  assert.deepEqual(result,{data:'720x1280',backing:[1080,1920]})
})

test('only sustained slow capture or consecutive timeouts lower the quality', () => {
  const ok = {available: 8 * 1024 ** 3}
  const slow = {...ok,elapsed:1600}
  const timeout = {...ok,timeout:true}
  for (const [event,count] of [[slow,3],[timeout,2]]) {
    const camera = new GameCapture()
    camera.ready = true
    camera.observe(event)
    camera.observe(ok)
    for(let i=1;i<count;i++) assert.equal(camera.observe(event),false)
    assert.equal(camera.height,1920)
    assert.equal(camera.observe(event),true)
    assert.equal(camera.height,1280)
    assert.throws(()=>camera.inputPoint({},722,605),/拦截/)
    assert.equal(camera.downgrade('再次崩溃'),false)
    assert.equal(camera.height,1280)
  }
})

test('low memory and renderer recovery never select a low-res preset', () => {
  const a = new GameCapture()
  a.observe({available:512*1024**2})
  assert.equal(a.height,1280)
  const b = new GameCapture()
  assert.ok(b.downgrade('游戏标签页崩溃'))
  assert.equal(b.height,1280)
})

test('visible Chrome keeps one game tab and stable rendering across captures and mode changes',
  {skip:!process.argv.includes('--chrome')}, async t => {
    const {chromium} = await import('playwright-core')
    const {handle} = await import('../web_worker.mjs')
    const {mkdtemp,rm} = await import('node:fs/promises')
    const {tmpdir} = await import('node:os')
    const {join} = await import('node:path')
    const dir = await mkdtemp(join(tmpdir(),'ice-capture-'))
    const path = join(dir,'frame.png')
    const launch = chromium.launchPersistentContext.bind(chromium)
    let context, page, navigations = 0
    // Always use a new temporary profile and intercept every network request.
    const launches = t.mock.method(chromium,'launchPersistentContext',async (_,options) => {
      context = await launch('',options)
      page = context.pages()[0]
      await context.route('**/*', route => route.request().isNavigationRequest()
        ? route.fulfill({contentType:'text/html',body:`
            <style>body { background:#142b39; color:#cef7e7; font:20px system-ui }
              canvas { position:absolute; left:360px; top:60px; width:476px; height:846px }</style>
            冰河助手 · 本地画面稳定性测试
            <canvas width="1080" height="1920"></canvas>
            <script>
              const el = document.querySelector('canvas')
              const c = el.getContext('2d')
              c.fillStyle='#245366'
              c.fillRect(0,0,el.width,el.height)
              c.font='bold 30px Arial'
              c.fillStyle='white'
              c.fillText('01:33:00',490,940)
              el.onclick=e=>el.textContent=e.offsetX+','+e.offsetY
            </script>`})
        : route.abort())
      page.on('framenavigated',()=>navigations++)
      return context
    })
    try {
      assert.equal(await handle({command:'connect',mode:'background'}),'可视网页')
      const canvas = page.locator('canvas')
      await canvas.waitFor()
      const session = await context.newCDPSession(page)
      assert.doesNotMatch((await session.send('Browser.getVersion')).userAgent,/HeadlessChrome/)
      const bounds = () => session.send('Browser.getWindowForTarget').then(r=>r.bounds)
      const before = await bounds()
      assert.equal(before.windowState,'normal')
      await page.evaluate(()=>{
        window.changes = []
        for (const event of ['resize','scroll','blur','focus','pagehide','visibilitychange'])
          window.addEventListener(event,()=>changes.push(event))
        visualViewport.addEventListener('resize',()=>changes.push('visual viewport'))
        new MutationObserver(()=>changes.push('canvas attributes'))
          .observe(document.querySelector('canvas'),{attributes:true})
      })
      const shot = () => handle({command:'screen',path})
      const click = () => handle({command:'click',x:722,y:605})
      const dims = () => page.evaluate(()=>[innerWidth,innerHeight,devicePixelRatio,
        document.querySelector('canvas').width,document.querySelector('canvas').height])
      const initial = await dims()
      for (let i=0;i<4;i++) {
        const info = await shot()
        assert.equal(info.source,'画布直读')
        assert.deepEqual([info.width,info.height],[1080,1920])
      }
      await canvas.evaluate(el=>{
        el.drag = []
        el.onpointerdown = el.onpointerup = e=>el.drag.push([e.offsetX,e.offsetY])
      })
      await handle({command:'scrollSearch'})
      const drag = await canvas.evaluate(el=>el.drag)
      assert.equal(drag.length,2)
      for (const [i,[x,y]] of drag.entries()) {
        assert.ok(Math.abs(x-[106,411][i]) <= 1 && Math.abs(y-744) <= 1)
      }
      await assert.rejects(handle({command:'scrollTown',direction:'left'}),/方向/)
      await assert.rejects(handle({command:'scrollTreasure',direction:'left'}),/方向/)
      await assert.rejects(handle({command:'scrollSearch',direction:'up'}),/方向/)
      await assert.rejects(handle({command:'scrollTraining',direction:'down'}),/方向/)
      await canvas.evaluate(el=>{el.drag=[]})
      await handle({command:'scrollTraining',direction:'left'})
      const levels = await canvas.evaluate(el=>el.drag)
      assert.equal(levels.length,2)
      for (const [i,[x,y]] of levels.entries()) {
        assert.ok(Math.abs(x-[389,213][i]) <= 1 && Math.abs(y-414) <= 1)
      }
      await canvas.evaluate(el=>{el.drag=[]})
      await handle({command:'scrollSearch',direction:'left'})
      const reverse = await canvas.evaluate(el=>el.drag)
      assert.equal(reverse.length,2)
      for (const [i,[x,y]] of reverse.entries()) {
        assert.ok(Math.abs(x-[411,106][i]) <= 1 && Math.abs(y-744) <= 1)
      }
      for (const direction of ['down','up']) {
        await canvas.evaluate(el=>{el.drag=[]})
        await handle({command:'scrollTown',direction})
        const path = await canvas.evaluate(el=>el.drag)
        assert.equal(path.length,2)
        const ys = direction === 'down' ? [525,290] : [290,525]
        for (const [i,[x,y]] of path.entries()) {
          assert.ok(Math.abs(x-110)<=1 && Math.abs(y-ys[i])<=1)
        }
        await canvas.evaluate(el=>{el.drag=[]})
        await handle({command:'scrollTreasure',direction})
        const rows = await canvas.evaluate(el=>el.drag)
        assert.equal(rows.length,2)
        const ends = direction === 'down' ? [690,390] : [390,690]
        for (const [i,[x,y]] of rows.entries()) {
          assert.ok(Math.abs(x-118)<=1 && Math.abs(y-ends[i])<=1)
        }
      }
      await click()
      assert.equal(await canvas.textContent(),'238,423')
      await handle({command:'mode',mode:'login'})
      await assert.rejects(handle({command:'scrollTown',direction:'down'}),/禁止/)
      await assert.rejects(click(),/禁止/)
      assert.deepEqual((await shot()).surface,[viewport.width,viewport.height])
      await handle({command:'mode',mode:'background'})
      await assert.rejects(click(),/拦截/)
      await shot()
      await handle({command:'connect',mode:'background'})
      assert.equal(launches.mock.callCount(),1)
      assert.equal(navigations,1)
      assert.equal(await canvas.textContent(),'238,423')

      const camera = new GameCapture()
      const locate = () => canvas.boundingBox()
      const direct = height => canvasPixels(canvas,page.mainFrame(),height)
      const full = await camera.capture(locate,direct)
      const original = await canvas.evaluate(el=>el.toDataURL('image/png').split(',')[1])
      assert.ok(full.png.equals(Buffer.from(original,'base64')))
      camera.downgrade('模拟超时')
      assert.throws(()=>camera.inputPoint({},722,605),/拦截/)
      const hd = await camera.capture(locate,direct)
      assert.deepEqual([hd.info.width,hd.info.height],[720,1280])
      assert.deepEqual(hd.info.backing,[1080,1920])
      camera.ready = true
      await page.mouse.click(...camera.inputPoint(await locate(),722,605))
      assert.equal(await canvas.textContent(),'238,423')
      assert.throws(()=>camera.inputPoint(camera.lastBox,960,605),/超出/)
      assert.throws(()=>camera.inputPoint({...camera.lastBox,x:200},722,605),/移动/)

      await page.evaluate(()=>{
        const cover = document.createElement('div')
        cover.style.cssText='position:absolute;inset:0'
        document.body.append(cover)
      })
      await assert.rejects(shot(),/遮挡/)
      await assert.rejects(click(),/拦截/)
      await page.locator('div').evaluate(el=>el.remove())
      await canvas.evaluate(el=>el.getContext('2d').clearRect(0,0,el.width,el.height))
      await assert.rejects(shot(),/等待页面就绪/)
      await assert.rejects(click(),/拦截/)
      await canvas.evaluate(el=>{
        setTimeout(()=>el.getContext('2d').fillRect(0,0,el.width,el.height),100)
      })
      assert.equal((await shot()).source,'画布直读')
      assert.deepEqual(await dims(),initial)
      assert.deepEqual(await bounds(),before)
      assert.deepEqual(await page.evaluate(()=>changes),[])
    } finally {
      await context?.close()
      await rm(dir,{recursive:true,force:true})
    }
  })

test('a missing frame or layout drift blocks input until a valid capture',async()=>{
  const camera = new GameCapture()
  const png = Buffer.alloc(24)
  png.writeUInt32BE(1080,16)
  png.writeUInt32BE(1920,20)
  const pixels = {data:png.toString('base64'),backing:[1080,1920]}
  const box = {x:15,y:20,width:450,height:800}
  const {info} = await camera.capture(async()=>box,async()=>pixels)
  assert.equal(info.height,1920)
  camera.ready=true
  await assert.rejects(camera.capture(async()=>box,async()=>null),/等待页面就绪/)
  assert.throws(()=>camera.inputPoint(box,722,605),/拦截/)
  let offset=0
  await assert.rejects(camera.capture(async()=>({...box,x:offset++}),async()=>pixels),/移动中/)
  assert.equal(camera.ready,false)
})

test('desktop modes remain visible and headless is explicit and muted',()=>{
  for (const ratio of [1920/846,1280/846]) {
    const opts = launchOptions('background',ratio)
    assert.equal(opts.headless,false)
    assert.equal(opts.deviceScaleFactor,ratio)
    assert.deepEqual(launchOptions('login',ratio),opts)
    const quiet = launchOptions('headless',ratio)
    assert.equal(quiet.headless,true)
    assert.ok(quiet.args.includes('--mute-audio'))
    assert.ok(!quiet.args.some(arg=>arg.startsWith('--window-position=')))
    assert.equal(quiet.chromiumSandbox,opts.chromiumSandbox)
    assert.equal(quiet.deviceScaleFactor,ratio)
  }
  assert.throws(()=>launchOptions('other',1))
})
test('a headless worker cannot switch to a visible session or focus a login tab', async t => {
  const {chromium} = await import('playwright-core')
  const {handle} = await import('../web_worker.mjs?mock-headless')
  let onPopup
  const page = {
    once() {}, on(name, fn) { if (name === 'popup') onPopup = fn },
    isClosed:()=>false, async goto() {}, bringToFront:()=>assert.fail('unexpected focus')
  }
  const launches = t.mock.method(chromium,'launchPersistentContext',async (_,opts)=>{
    assert.equal(opts.headless,true)
    return {pages:()=>[page],newCDPSession:async ()=>({async send(){}})}
  })
  assert.equal(await handle({command:'connect',mode:'headless'}),'无窗口网页')
  await assert.rejects(handle({command:'mode',mode:'login'}),/无窗口/)
  await assert.rejects(handle({command:'connect',mode:'background'}),/无窗口/)
  assert.equal(await handle({command:'mode',mode:'headless'}),'无窗口网页')
  assert.equal(launches.mock.callCount(),1)
  let closed = false
  await onPopup({async close(){ closed=true }})
  assert.equal(closed,true)
})
test('stale game frames can be located again without retrying input',async()=>{
  const stale = {boundingBox:async()=>{ throw Object.assign(Error('timeout'),{name:'TimeoutError'}) }}
  assert.equal(await measure(stale),null)
  const crash = {boundingBox:async()=>{ throw Error('Target crashed') }}
  await assert.rejects(measure(crash),/Target crashed/)
})

test('only an explicit network retry in the game frame clicks the exact left action', async t => {
  const {chromium} = await import('playwright-core')
  const {handle} = await import('../web_worker.mjs?mock-network')
  const canvas = {x:360,y:60,width:476,height:846}
  const warning = '您的网络不稳定，请检查网络连接。'
  const prompt = {
    [warning]: {x:450,y:450,width:296,height:36},
    重试: {x:465,y:508,width:112,height:42},
    重启游戏: {x:608,y:508,width:112,height:42}
  }
  let labels = {}
  const clicks = []
  const game = {
    locator: () => ({all: async () => [{boundingBox: async () => canvas}]}),
    getByText(text, {exact}) {
      assert.equal(exact, true)
      return {
        filter({visible}) { assert.equal(visible, true); return this },
        count: async () => Array.isArray(labels[text]) ? labels[text].length : Number(!!labels[text]),
        boundingBox: async () => labels[text],
        click: async options => { assert.ok(!options?.force); clicks.push(text) }
      }
    }
  }
  const outer = {locator: () => ({all: async () => []})}
  let frames = [outer]
  const page = {
    url: () => 'https://www.wanyiwan.top/game/sgbhsd', isClosed: () => false,
    frames: () => frames, once() {}, async goto() {}, async bringToFront() {}
  }
  t.mock.method(chromium, 'launchPersistentContext', async () => ({
    pages: () => [page], newCDPSession: async () => ({async send() {}})
  }))
  const retry = () => handle({command:'retryNetwork'})
  await handle({command:'connect',mode:'background'})
  assert.equal(await retry(), false)
  frames = [outer,game]
  for (labels of [{}, {...prompt, [warning]:null}, {...prompt, 重启游戏:null},
    {...prompt, 重试:[prompt.重试,prompt.重试]}, {...prompt, 重试:{...prompt.重试,x:20}},
    {...prompt, 重试:prompt.重启游戏, 重启游戏:prompt.重试}]) {
    assert.equal(await retry(), false)
  }
  labels = prompt
  assert.equal(await retry(), true)
  assert.deepEqual(clicks, ['重试'])
  await handle({command:'mode',mode:'login'})
  await assert.rejects(retry(), /禁止/)
  assert.deepEqual(clicks, ['重试'])
})
