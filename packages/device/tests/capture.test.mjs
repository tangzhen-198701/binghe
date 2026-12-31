import {test} from 'node:test'
import {EventEmitter} from 'node:events'
import {mkdir, mkdtemp, rm} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {launchDedicated, launchOptions, measure, profileDirectory} from '../web_launch.mjs'
import assert from 'node:assert/strict'
import {GameCapture, viewport, canvasPixels, liveView, setRenderDensity} from '../web_capture.mjs'
import {validQuantityDrag} from '../web_worker.mjs'

test('only troop sliders accept fractional destinations within the track',()=>{
  assert.ok(validQuantityDrag(390,399,278.625))
  assert.ok(validQuantityDrag(162,613,393))
  assert.ok(validQuantityDrag(117,640,261))
  for(const end of [161.9,393.01,NaN,Infinity,'280',null])
    assert.equal(validQuantityDrag(162,399,end),false)
  assert.equal(validQuantityDrag(117,399,201.5),false)
  assert.equal(validQuantityDrag(162,614,201.5),false)
})

test('small portal raises render density without forcing window dimensions',async()=>{
  const session = {async send(method,opts) {
    if (method==='Page.getLayoutMetrics') return {cssVisualViewport:{
      clientWidth:795,clientHeight:598,pageX:0,pageY:0,scale:1}}
    assert.equal(method,'Emulation.setDeviceMetricsOverride')
    assert.deepEqual([opts.width,opts.height,opts.mobile],[0,0,false])
    assert.ok(opts.deviceScaleFactor**2 * 795 * 598 <= 8000000)
  }}
  for (const target of [1280,1920]) {
    const ratio = await setRenderDensity(session,false,target)
    assert.ok(496*ratio>=target && 496*ratio<target+5)
  }
})

test('CDP checks the same canvas after reading and releases the handle',async()=>{
  let id=10, replaced=false, released=0
  const session = {async send(method,params) {
    if (method==='DOM.getNodeForLocation') return {backendNodeId:id}
    if (method==='DOM.describeNode') return {node:{nodeName:'CANVAS'}}
    if (method==='DOM.resolveNode') return {object:{objectId:'canvas'}}
    if (method==='Runtime.callFunctionOn') {
      assert.equal(params.objectId,'canvas')
      if (replaced) id++
      return {result:{value:{data:'png',backing:[720,1280]}}}
    }
    assert.equal(method,'Runtime.releaseObject')
    released++
  }}
  const read = ()=>canvasPixels({evaluate(){throw Error('this.global.eval is not a function')}},
    {parentFrame:()=>null},1920,false,session,{x:0,y:0,width:280,height:496})
  assert.deepEqual((await read()).backing,[720,1280])
  replaced=true
  assert.equal(await read(),null)
  assert.equal(released,2)
})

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
  Object.assign(surface,{width:720,height:1280})
  assert.deepEqual(await canvasPixels(node,{parentFrame:()=>null},1920),
    {data:'720x1280',backing:[720,1280]})
  // Real portal: eval is unavailable and its FileReader lacks readAsDataURL.
  const bytes = Uint8Array.from({length:70001},(_,i)=>i%256)
  globals.OffscreenCanvas.prototype.convertToBlob = async()=>new Blob([bytes])
  Object.defineProperty(globalThis,'FileReader',{value:class {},configurable:true})
  const unavailable = {evaluate(){throw Error('this.global.eval is not a function')}}
  let checks = 0
  const session = {async send(method,params) {
    if (method==='DOM.getNodeForLocation') { checks++; return {backendNodeId:10} }
    if (method==='DOM.describeNode') return {node:{nodeName:'CANVAS'}}
    if (method==='DOM.resolveNode') return {object:{objectId:'canvas'}}
    if (method==='Runtime.callFunctionOn') {
      const read = Function('return '+params.functionDeclaration)()
      return {result:{value:await read.call(surface,params.arguments[0].value)}}
    }
    assert.equal(method,'Runtime.releaseObject')
  }}
  const direct = await canvasPixels(unavailable,{parentFrame:()=>null},1920,false,session,
    {x:0,y:0,width:280,height:496},false,true)
  assert.equal(direct.data,Buffer.from(bytes).toString('base64'))
  assert.equal(checks,18)
  Object.assign(surface,{width:280,height:496})
  assert.equal(await canvasPixels(node,{parentFrame:()=>null},1920),null)
})

test('maximize moves the portal companion but never dismisses an unrelated cover', async t => {
  const box = {x:585,y:97,width:757,height:1345}
  const widget = {style:{},dataset:{},querySelector:()=>true,
    getBoundingClientRect:()=>({left:956,right:1084,top:692,bottom:820,width:128,height:128})}
  const iframe = {tagName:'IFRAME',getBoundingClientRect:()=>({...box,left:box.x,top:box.y})}
  const container = {boundingBox:()=>box,evaluate:(fn,arg)=>fn(iframe,arg),dispose(){}}
  const frame = {parentFrame:()=>({parentFrame:()=>null}),frameElement:()=>container}
  const node = {evaluate:()=>true}
  let covered = false
  const globals = {innerWidth:2566,getComputedStyle:()=>({visibility:'visible'}),
    document:{querySelectorAll:()=>[widget],elementFromPoint:()=>covered ? null : iframe}}
  for (const [key,value] of Object.entries(globals)) {
    const previous = Object.getOwnPropertyDescriptor(globalThis,key)
    t.after(()=>previous ? Object.defineProperty(globalThis,key,previous) : delete globalThis[key])
    Object.defineProperty(globalThis,key,{value,configurable:true})
  }
  const read = ()=>canvasPixels(node,frame,1920,false,null,box)
  assert.equal(await read(),true)
  assert.equal(widget.style.translate,'-511px 0')
  covered = true
  widget.querySelector = ()=>null
  assert.equal(await read(),null)
  assert.equal(widget.style.translate,'-511px 0')
})

test('only a missing page evaluator permits a verified compositor frame', async () => {
  const frame = {parentFrame:()=>null}
  const box = {x:150,y:80,width:474,height:843,viewWidth:1200,viewHeight:945}
  let cause = 'this.global.eval is not a function'
  const node = {evaluate:async()=>{throw Error(cause)}}
  let coverAt = 0, hits = 0, shots = 0
  const session = new EventEmitter()
  session.send = async(method,params)=>{
    if (method==='DOM.getNodeForLocation') return {backendNodeId:++hits===coverAt ? 20 : 10}
    if (method==='DOM.describeNode') return {node:{nodeName:'CANVAS'}}
    if (method==='DOM.resolveNode') return {object:{}}
    assert.equal(method,'Page.captureScreenshot')
    assert.deepEqual(params,{format:'png',fromSurface:true,captureBeyondViewport:false,optimizeForSpeed:true})
    shots++
    const png=Buffer.alloc(24)
    png.writeUInt32BE(1200,16)
    png.writeUInt32BE(945,20)
    return {data:png.toString('base64')}
  }
  const take = ()=>canvasPixels(node,frame,1920,false,session,box)
  const ok = await take()
  assert.equal(shots,1)
  assert.deepEqual(ok.crop,{surface:[1200,945],x:150,y:80,width:474,height:843,targetHeight:1920})
  assert.match(ok.source,/本地裁剪/)
  assert.equal(hits,18)
  coverAt=hits+5
  const before=shots
  assert.equal(await take(),null)
  assert.equal(shots,before)
  coverAt=hits+12
  assert.equal(await take(),null)
  cause='SecurityError: unavailable canvas'
  hits=0
  assert.equal(await take(),null)
  assert.equal(hits,0)
})

test('visible worker remeasures after maximize, restore, clipping and in-flight resize', async t => {
  const {chromium} = await import('playwright-core')
  const {handle} = await import('../web_worker.mjs?resize')
  const dir = await mkdtemp(join(tmpdir(),'ice-resize-'))
  t.after(()=>rm(dir,{recursive:true,force:true}))
  const normal = {clientWidth:1200,clientHeight:945}
  const large = {clientWidth:2300,clientHeight:1350}
  const smallBox = {x:360,y:60,width:474,height:843}
  const bigBox = {x:1340,y:35,width:705,height:1253}
  let view = normal, box = smallBox, duringShot, scale = 1, frames = 0
  const clicks = []
  const node = {boundingBox:async()=>box,evaluate:async()=>{throw Error('this.global.eval is not a function')}}
  const frame = {parentFrame:()=>null,locator:()=>({all:async()=>[node]})}
  const page = {
    url:()=> 'https://www.wanyiwan.top/game/sgbhsd', isClosed:()=>false,
    once(){},async goto(){},frames:()=>[frame],mouse:{click:async(...xy)=>clicks.push(xy)}
  }
  const session = new EventEmitter()
  session.send = async method=>{
    switch(method) {
      case 'Page.enable':
      case 'Emulation.setDeviceMetricsOverride':
      case 'Emulation.setFocusEmulationEnabled':
      case 'Page.screencastFrameAck':
      case 'Page.stopScreencast': return
      case 'Page.getLayoutMetrics': return {cssVisualViewport:{...view,pageX:0,pageY:0,scale}}
      case 'DOM.getNodeForLocation': return {backendNodeId:11}
      case 'DOM.describeNode': return {node:{nodeName:'CANVAS'}}
      case 'DOM.resolveNode': return {object:{}}
      case 'Page.captureScreenshot': {
        const png = Buffer.alloc(24)
        png.writeUInt32BE(view.clientWidth*2,16)
        png.writeUInt32BE(view.clientHeight*2,20)
        duringShot?.()
        frames++
        return {data:png.toString('base64')}
      }
      default: assert.fail(method)
    }
  }
  t.mock.method(chromium,'launchPersistentContext',async()=>({
    pages:()=>[page],newCDPSession:async()=>session
  }))
  const shot = ()=>handle({command:'screen',path:join(dir,'frame.png')})
  const click = ()=>handle({command:'click',x:722,y:605})
  await handle({command:'connect',mode:'background'})
  await shot()
  await click()
  view=large
  await assert.rejects(click(),/移动/)
  box=bigBox
  for(let i=0;i<6;i++) {
    const info = await shot()
    assert.deepEqual([info.x,info.y,...info.backing],[2680,70,1410,2506])
  }
  assert.equal(frames,7)
  await click()
  duringShot=()=>{view=normal;box=smallBox}
  await assert.rejects(shot(),/移动中/)
  await assert.rejects(click(),/拦截/)
  duringShot=null
  box=bigBox
  await assert.rejects(shot(),/未找到/)
  box=smallBox
  scale=1.2
  await assert.rejects(shot(),/缩放/)
  scale=1
  await shot()
  await click()
  assert.deepEqual(clicks,[[597,481.5],[1692.5,661.5],[597,481.5]])
  view = {clientWidth:780,clientHeight:583}
  box = {x:230.40625,y:97,width:279.171875,height:496}
  page.evaluate = async (_,args)=>{
    assert.deepEqual(args,{height:583,bottom:593})
    view = {...view,clientHeight:598}
    box = {...box,x:232}
    return true
  }
  await assert.rejects(click(),/未找到/)
  assert.equal((await shot()).x,464)
})

test('an HD timeout takes a fresh synchronous frame and ignores late data', async () => {
  const camera = new GameCapture()
  camera.downgrade('模拟长时间运行')
  const box = {x:10,y:20,width:450,height:800}
  const png = Buffer.alloc(24)
  png.writeUInt32BE(720,16)
  png.writeUInt32BE(1280,20)
  const pixels = {data:png.toString('base64'),backing:[1207,2145]}
  let finishOld
  const calls = []
  const read = (height,sync) => {
    calls.push([height,sync])
    return sync ? pixels : new Promise(resolve=>{finishOld=resolve})
  }
  const result = await camera.capture(()=>box,read,20)
  assert.deepEqual(calls,[[1280,false],[1280,true]])
  assert.match(result.info.source,/同步备用/)
  assert.equal(result.info.height,1280)
  finishOld(null)
  await camera.capture(()=>box,read,20)
  assert.deepEqual(calls.at(-1),[1280,true])
  assert.equal(calls.length,3)
  await assert.rejects(camera.capture(()=>box,()=>null,20),/遮挡/)
  assert.throws(()=>camera.inputPoint(box,722,605),/拦截/)
})

test('a stuck encoder or locator times out without accepting stale input', async () => {
  const camera = new GameCapture()
  const box = {x:10,y:20,width:450,height:800}
  camera.ready = true
  camera.lastBox = box
  const stuck = ()=>new Promise(()=>{})
  await assert.rejects(camera.capture(()=>box,stuck,15),{code:'CAPTURE_TIMEOUT'})
  assert.equal(camera.height,1280)
  assert.throws(()=>camera.inputPoint(box,722,605),/拦截/)
  await assert.rejects(camera.capture(stuck,()=>assert.fail(),15),{code:'CAPTURE_TIMEOUT'})
  assert.equal(camera.ready,false)
})

test('two slow frames try the synchronous path before resizing', () => {
  const camera = new GameCapture()
  const slow = {elapsed:1600,available:2 ** 31}
  camera.observe(slow)
  assert.equal(camera.sync,false)
  camera.observe(slow)
  assert.equal(camera.sync,true)
  camera.observe({...slow,elapsed:180})
  assert.equal(camera.height,1920)
  assert.equal(camera.slow,0)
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

test('portal scrollbar clipping is repaired on capture only, real clipping still blocks input',
  {skip:!process.argv.includes('--scrollbar')}, async t => {
    const {chromium} = await import('playwright-core')
    const {handle} = await import('../web_worker.mjs?scrollbar')
    const dir = await mkdtemp(join(tmpdir(),'ice-scroll-'))
    t.after(()=>rm(dir,{recursive:true,force:true}))
    const browser = await chromium.launch({channel:'chrome',ignoreDefaultArgs:['--hide-scrollbars'],
      args:['--disable-features=OverlayScrollbar','--disable-overlay-scrollbar']})
    t.after(()=>browser.close())
    const page = await browser.newPage({viewport:{width:780,height:598}})
    await page.route('**/*', route=>route.fulfill({contentType:'text/html',body:`<!doctype html>
      <style>html{overflow-x:scroll;overflow-y:hidden}body{width:1100px;margin:0}
      canvas{position:absolute;left:230.40625px;top:97px;width:279.171875px;height:496px}</style>
      <canvas width="1080" height="1920"></canvas>
      <script>
        const c=document.querySelector('canvas').getContext('2d')
        c.fillStyle='white'
        c.fillRect(0,0,1080,1920)
        c.canvas.onclick=e=>document.title=e.clientX+','+e.clientY
      </script>`}))
    t.mock.method(chromium,'launchPersistentContext',async()=>page.context())
    await handle({command:'connect',mode:'background'})
    await page.locator('canvas').waitFor()
    const shot = ()=>handle({command:'screen',path:join(dir,'frame.png')})
    const click = ()=>handle({command:'click',x:722,y:605})
    assert.equal(await page.evaluate(()=>document.documentElement.clientHeight),583)
    assert.equal(await handle({command:'surfaceStatus'}),'未定位游戏画布')
    assert.equal((await shot()).game,true)
    assert.equal(await page.evaluate(()=>document.documentElement.clientHeight),598)
    await click()
    assert.equal(await page.title(),'369,345')
    await page.evaluate(()=>document.documentElement.style.removeProperty('scrollbar-width'))
    assert.equal(await page.evaluate(()=>document.documentElement.clientHeight),583)
    await assert.rejects(click(),/未找到/)
    await page.setViewportSize({width:780,height:592})
    await assert.rejects(shot(),/未找到/)
    await assert.rejects(click(),/拦截/)
  })

test('visible Chrome keeps one game tab and stable rendering across captures and mode changes',
  {skip:!process.argv.includes('--chrome')}, async t => {
    const {chromium} = await import('playwright-core')
    const {handle} = await import('../web_worker.mjs')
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
      // Exercise the same compositor path as a game page with no evaluator.
      const unavailable = {evaluate:async()=>{throw Error('this.global.eval is not a function')}}
      for (let i=0;i<3;i++) {
        const box = {...await canvas.boundingBox(),...await liveView(session)}
        const pixels = await canvasPixels(unavailable,page.mainFrame(),1920,false,session,box)
        assert.match(pixels.source,/CDP/)
        assert.deepEqual(pixels.backing,[1080,1920])
        assert.deepEqual(await dims(),initial)
      }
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
      await assert.rejects(handle({command:'cityView',direction:'bad'}),/方向/)
      await handle({command:'cityView',direction:'out'})
      await handle({command:'cityView',direction:'in'})
      for (const direction of ['left','right','up','down']) {
        await canvas.evaluate(el=>{el.drag=[]})
        await handle({command:'cityView',direction})
        const [[x,y],[u,v]] = await canvas.evaluate(el=>el.drag)
        assert.ok(({left:x>u,right:x<u,up:y>v,down:y<v})[direction])
      }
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
      assert.deepEqual((await shot()).surface,initial.slice(0,2))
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
      // Simulate a permanently stalled PNG encoder on this isolated test page.
      await page.evaluate(()=>{ OffscreenCanvas.prototype.convertToBlob = () => new Promise(()=>{}) })
      const recovered = await shot()
      assert.equal(recovered.source,'画布直读（同步备用）')
      assert.equal((await shot()).source,recovered.source)
      assert.equal(navigations,1)
      await page.evaluate(()=> {
        const cover = document.createElement('div')
        cover.style.cssText='position:absolute;inset:0'
        document.body.append(cover)
      })
      await assert.rejects(shot(),/遮挡/)
      await assert.rejects(click(),/拦截/)
      await page.locator('div').evaluate(el=>el.remove())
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
    assert.equal(opts.viewport,null)
    assert.equal(opts.deviceScaleFactor,undefined)
    assert.deepEqual(launchOptions('login',ratio),opts)
    const quiet = launchOptions('headless',ratio)
    assert.equal(quiet.headless,true)
    assert.deepEqual(quiet.viewport,viewport)
    assert.ok(quiet.args.includes('--mute-audio'))
    assert.ok(!quiet.args.some(arg=>arg.startsWith('--window-position=')))
    assert.equal(quiet.chromiumSandbox,opts.chromiumSandbox)
    assert.equal(quiet.deviceScaleFactor,ratio)
  }
  assert.throws(()=>launchOptions('other',1))
})
test('rotation profiles reuse A/B and reject invalid keys',()=>{
  const path = key=>profileDirectory('win32',{LOCALAPPDATA:'C:\\Local',ICE_ROTATION_KEY:key})
  for(const key of ['A','B','slot-10'])
    assert.equal(path(key),'C:\\Local\\IceAgeAutoCompanion\\DualLoginTest\\'+key)
  for(const key of ['','../A','a','slot-0']) assert.throws(()=>path(key))
})
test('dedicated Chrome profiles follow the operating system and never depend on the working directory',()=>{
  const profile = 'IceAgeAutoCompanion/Chrome'
  assert.equal(profileDirectory('win32',{LOCALAPPDATA:'C:\\本地'}),'C:\\本地\\IceAgeAutoCompanion\\Chrome')
  assert.throws(()=>profileDirectory('win32',{LOCALAPPDATA:'relative'}),/LOCALAPPDATA/)
  assert.equal(profileDirectory('darwin',{HOME:'/Users/demo'}),'/Users/demo/Library/Application Support/'+profile)
  const mac = key => profileDirectory('darwin',{HOME:'/Users/本机 用户',ICE_ROTATION_KEY:key})
  for (const key of ['A','B','slot-10'])
    assert.equal(mac(key),'/Users/本机 用户/Library/Application Support/IceAgeAutoCompanion/DualLoginTest/'+key)
  for (const key of ['','../A','slot-0','a',null]) assert.throws(()=>mac(key))
  assert.throws(()=>profileDirectory('darwin',{HOME:'relative',ICE_ROTATION_KEY:'A'}))
  assert.equal(profileDirectory('linux',{HOME:'/home/demo',XDG_CONFIG_HOME:'relative'}),'/home/demo/.config/'+profile)
  assert.equal(profileDirectory('linux',{XDG_CONFIG_HOME:'/config'}),'/config/'+profile)
})

async function isolatedProfile(t) {
  const dir = await mkdtemp(join(tmpdir(),'ice-headless-'))
  t.after(()=>rm(dir,{recursive:true,force:true}))
  for (const key of ['HOME','LOCALAPPDATA','XDG_CONFIG_HOME']) {
    const previous = process.env[key]
    t.after(()=>{ if(previous===undefined) delete process.env[key]; else process.env[key]=previous })
    process.env[key]=dir
  }
  const profile = profileDirectory()
  assert.ok(profile.startsWith(dir))
  return profile
}

test('missing or occupied headless profile never falls back to a login window or another profile', async t=>{
  const {chromium} = await import('playwright-core')
  const {handle} = await import('../web_worker.mjs?profile')
  const profile = await isolatedProfile(t)
  const launch = t.mock.method(chromium,'launchPersistentContext',async (dir,options)=>{
    assert.equal(dir,profile)
    assert.equal(options.headless,true)
    throw Error('Failed to create a ProcessSingleton for your profile directory.')
  })
  const connect = ()=>handle({command:'connect',mode:'headless'})
  await assert.rejects(connect(),{code:'LOGIN_REQUIRED',message:/专用 Chrome/})
  assert.equal(launch.mock.callCount(),0)
  await mkdir(join(profile,'Default'),{recursive:true})
  await assert.rejects(connect(),{code:'PROFILE_IN_USE',message:/占用/})
  await assert.rejects(handle({command:'mode',mode:'login'}),/无窗口/)
  assert.equal(launch.mock.callCount(),1)
})

test('Chrome crash service failure is distinct from a missing login or game canvas', async t=>{
  await mkdir(join(await isolatedProfile(t),'Default'),{recursive:true})
  const chrome = {async launchPersistentContext() {
    throw Error('Target page, context or browser has been closed\ncrash server failed to launch, self-terminating')
  }}
  await assert.rejects(launchDedicated(chrome,launchOptions('headless',1)),
    {code:'CHROME_START_FAILED',message:/Crashpad/})
})

test('a headless worker cannot switch to a visible session or focus a login tab', async t => {
  await mkdir(join(await isolatedProfile(t),'Default'),{recursive:true})
  const {chromium} = await import('playwright-core')
  const {handle} = await import('../web_worker.mjs?mock-headless')
  let onPopup, crash, address='https://www.wanyiwan.top/game/sgbhsd'
  const page = {
    once(name,fn) { if(name==='crash') crash=fn },
    on(name, fn) { if (name === 'popup') onPopup = fn },
    url:()=>address, async close(){},
    isClosed:()=>false, async goto() {}, bringToFront:()=>assert.fail('unexpected focus')
  }
  const launches = t.mock.method(chromium,'launchPersistentContext',async (_,opts)=>{
    assert.equal(opts.headless,true)
    return {pages:()=>[page],newPage:async()=>({...page}),newCDPSession:async ()=>({async send(){}})}
  })
  assert.equal(await handle({command:'connect',mode:'headless'}),'无窗口网页')
  await assert.rejects(handle({command:'mode',mode:'login'}),/无窗口/)
  await assert.rejects(handle({command:'connect',mode:'background'}),/无窗口/)
  assert.equal(await handle({command:'mode',mode:'headless'}),'无窗口网页')
  assert.equal(launches.mock.callCount(),1)
  let closed = false
  await onPopup({async close(){ closed=true }})
  assert.equal(closed,true)
  address='https://www.wanyiwan.top/login'
  await assert.rejects(handle({command:'screen'}),{code:'LOGIN_REQUIRED',message:/无窗口/})
  crash()
  assert.equal(await handle({command:'recover'}),true)
  await assert.rejects(handle({command:'mode',mode:'login'}),/无窗口/)
  assert.equal(launches.mock.callCount(),1)
})

test('Chrome fallback keeps emulated pixels when the visible canvas buffer is cleared',
  {skip:!process.argv.includes('--headless-chrome')}, async ()=>{
    const {chromium} = await import('playwright-core')
    const browser = await chromium.launch({channel:'chrome',headless:true})
    try {
      const page = await browser.newPage({viewport})
      const session = await page.context().newCDPSession(page)
      await setRenderDensity(session,false,1920)
      await page.setContent('<canvas width="1213" height="2155" style="width:474.5px;height:843px"></canvas>')
      const locate = async()=>({...await page.locator('canvas').boundingBox(),...await liveView(session)})
      const box = await locate()
      const unavailable = {evaluate(){throw Error('this.global.eval is not a function')}}
      const result = await canvasPixels(unavailable,page.mainFrame(),1920,false,session,box)
      assert.deepEqual(result.crop.canvasSize,[1213,2155])
      assert.ok(result.crop.width>=1080 && result.crop.height>=1920)
      assert.deepEqual(await locate(),box)
    } finally {await browser.close()}
  })

test('offline headless Chrome captures a fresh game frame and blocks input after navigating back',
  {skip:!process.argv.includes('--headless-chrome')}, async t=>{
    const {chromium} = await import('playwright-core')
    const {handle} = await import('../web_worker.mjs?offline-headless')
    // Use a disposable browser; the worker only sees the intercepted test page.
    const browser = await chromium.launch({channel:'chrome',headless:true})
    const profile = await isolatedProfile(t)
    await mkdir(join(profile,'Default'),{recursive:true})
    let context, page
    t.mock.method(chromium,'launchPersistentContext',async (dir,options)=>{
      assert.equal(dir,profile)
      assert.equal(options.headless,true)
      const {viewport,deviceScaleFactor} = options
      context = await browser.newContext({viewport,deviceScaleFactor})
      page = await context.newPage()
      await context.route('**/*',route=>route.request().isNavigationRequest()
        ? route.fulfill({contentType:'text/html',body:`<!doctype html>
          <canvas width="1080" height="1920" style="width:450px;height:800px"></canvas>
          <script>
            const el = document.querySelector('canvas')
            const ctx = el.getContext('2d')
            ctx.fillStyle='#aa4488'
            ctx.fillRect(0,0,el.width,el.height)
            el.onclick=e=>document.title=e.offsetX+','+e.offsetY
          </script>`})
        : route.abort())
      return context
    })
    try {
      await handle({command:'connect',mode:'headless'})
      await page.locator('canvas').waitFor()
      const shot = ()=>handle({command:'screen',path:join(profile,'frame.png')})
      const click = ()=>handle({command:'click',x:722,y:605})
      assert.deepEqual(page.viewportSize(),viewport)
      assert.equal((await shot()).game,true)
      await click()
      assert.equal(await page.title(),'225,400')
      const game = page.url()
      await page.goto(new URL('/login',game).href)
      await page.goto(game)
      await assert.rejects(click(),/拦截/)
      assert.equal((await shot()).game,true)
      assert.equal(context.pages().length,1)
    } finally {
      await browser.close()
    }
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
    pages: () => [page], newCDPSession: async () => ({async send() {
      return {cssVisualViewport:{clientWidth:1200,clientHeight:945,pageX:0,pageY:0,scale:1}}
    }})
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

test('visible DPI experiment stays isolated from the headless viewport', () => {
  for (const ratio of [1.53, 2]) {
    const options = launchOptions('background', 2, ratio)
    assert.ok(options.args.includes(`--force-device-scale-factor=${ratio}`))
    assert.equal(options.viewport, null)
    assert.deepEqual(launchOptions('headless',2,ratio),launchOptions('headless',2))
  }
  for (const invalid of [-1,0,4,NaN]) {
    assert.deepEqual(launchOptions('background',2,invalid),launchOptions('background',2))
  }
})

test('slow HD fallback briefly avoids another direct read and retries after cooldown',()=>{
  const camera = new GameCapture()
  camera.downgrade('慢')
  camera.observe({elapsed:1800, cropped:true, now:1000})
  assert.equal(camera.preferSurface(1001),true)
  camera.observe({elapsed:1700, cropped:true, now:2000})
  assert.equal(camera.preferSurface(16000),false)
})
