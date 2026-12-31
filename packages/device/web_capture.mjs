import { freemem } from 'node:os'
import { once } from 'node:events'
import { area } from './sgbh_adapter/web.mjs'

export const viewport = { width: 1200, height: 945 }
const baseHeight = area.height

// Run in the document containing the visible element. Never touch the game's own
// drawing context. Reject overlays, cleared WebGL buffers and cross-origin pixels.
async function visibleSurface(el, options) {
  const rect = el.getBoundingClientRect()
  if (!rect.width || !rect.height || getComputedStyle(el).visibility !== 'visible') return null
  const area = options?.area ?? {x:0,y:0,width:1,height:1}
  // Keep the portal companion and its controls together outside the game.
  if (options?.area && el.tagName === 'IFRAME') {
    const left = rect.left+rect.width*area.x, right = left+rect.width*area.width
    const top = rect.top+rect.height*area.y, bottom = top+rect.height*area.height
    for (const widget of document.querySelectorAll('div[class^="companion-"]')) {
      const r = widget.getBoundingClientRect()
      if (r.width !== 128 || r.height !== 128 || r.right <= left || r.left >= right ||
          r.bottom <= top || r.top >= bottom ||
          !widget.querySelector('[class*="spriteClip-"] [class*="spriteImage-"]')) continue
      const target = left >= r.width+12 ? left-r.width-12 : right+12
      if (target+r.width > innerWidth) continue
      const previous = Number(widget.dataset.iceOffset || 0)
      if (widget.style.translate && !widget.dataset.iceOffset) continue
      const offset = previous+target-r.left
      widget.style.translate = offset+'px 0'
      widget.dataset.iceOffset = String(offset)
    }
  }
  for (const u of [.08,.5,.92]) {
    for (const v of [.08,.5,.92]) {
      const x = rect.left+rect.width*(area.x+area.width*u)
      const y = rect.top+rect.height*(area.y+area.height*v)
      const hit = document.elementFromPoint(x,y)
      if (hit !== el) {
        if (!options?.area || !hit) return null
        const r = hit.getBoundingClientRect()
        return {tag:hit.tagName,classes:[...hit.classList].slice(0,4),x,y,
          bounds:[r.x,r.y,r.width,r.height],opacity:getComputedStyle(hit).opacity}
      }
    }
  }
  if (!options || options.area) return true
  const {height:targetHeight, sync} = options
  if (el.tagName !== 'CANVAS' || el.height < 1280 || el.width < 720 ||
      Math.abs(el.width/el.height-rect.width/rect.height) > .006) return null
  const sample = document.createElement('canvas')
  sample.width = sample.height = 16
  const preview = sample.getContext('2d',{willReadFrequently:true})
  function hasPixels() {
    preview.clearRect(0,0,16,16)
    preview.drawImage(el,0,0,16,16)
    const rgba = preview.getImageData(0,0,16,16).data
    let lit = 0
    for (let i=0;i<rgba.length;i+=4) {
      if (rgba[i+3] < 250) return false
      if (rgba[i]+rgba[i+1]+rgba[i+2] > 36) lit++
    }
    return lit >= 16
  }
  // WebGL can discard the buffer after presentation. Wait for a rendered frame
  // without modifying the game's context, render loop or visible DOM.
  const deadline = performance.now() + 350
  while (!hasPixels()) {
    if (performance.now() >= deadline || !el.isConnected) return null
    await new Promise(resolve=>{
      const id = requestAnimationFrame(()=>{ clearTimeout(timer); resolve() })
      const timer = setTimeout(()=>{ cancelAnimationFrame(id); resolve() },120)
    })
  }
  // Snapshot synchronously before the next composite. Encode asynchronously
  // so a large PNG does not block rendering. Only the detached copy can resize.
  const backing = [el.width,el.height]
  // A continuously animating map can starve HTMLCanvasElement.toBlob's idle work.
  // Encode a detached snapshot without waiting for the visible document to idle.
  const height = Math.min(el.height, targetHeight)
  if (sync) {
    // A busy renderer may not finish convertToBlob/FileReader. Take a fresh
    // snapshot after the same visibility checks, without either async queue.
    sample.width = Math.round(el.width * height / el.height)
    sample.height = height
    preview.drawImage(el,0,0,sample.width,height)
    const url = sample.toDataURL('image/png')
    if (!url.startsWith('data:image/png;base64,')) return null
    return {data:url.split(',')[1],backing}
  }
  const copy = new OffscreenCanvas(Math.round(el.width * height / el.height), height)
  copy.getContext('2d').drawImage(el,0,0,copy.width,copy.height)
  const blob = await copy.convertToBlob({type:'image/png'})
  if (!blob) return null
  const reader = typeof FileReader === 'function' ? new FileReader() : null
  // The portal can supply a partial FileReader. Encode the same PNG bytes
  // without taking another snapshot or touching the live WebGL canvas.
  if (options.visibleTab && typeof reader?.readAsDataURL !== 'function') {
    const bytes = new Uint8Array(await blob.arrayBuffer())
    if (!bytes.length) return null
    if (typeof bytes.toBase64 === 'function') return {data:bytes.toBase64(),backing}
    let binary = ''
    for (let i=0;i<bytes.length;i+=32768)
      binary += String.fromCharCode(...bytes.subarray(i,i+32768))
    return {data:btoa(binary),backing}
  }
  const data = await new Promise((resolve,reject) => {
    reader.onload = () => resolve(reader.result.split(',')[1])
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(blob)
  })
  return {data,backing}
}

// A page can lack the JS evaluator used by Playwright. In that case only,
// ask Chrome for the visible game rectangle. Never use a covered canvas.
async function visibleCanvas(session, box, details) {
  const points = [.08,.5,.92].flatMap(u => [.08,.5,.92].map(v => ({
    x: Math.round(box.x + u*box.width), y: Math.round(box.y + v*box.height)
  })))
  const hits = await Promise.all(points.map(p => session.send('DOM.getNodeForLocation',p)))
  const id = hits[0].backendNodeId
  if (!id || hits.some(h => h.backendNodeId !== id)) {
    const tags = await Promise.all(hits.map(async hit=>{
      const {node} = await session.send('DOM.describeNode',{backendNodeId:hit.backendNodeId,depth:0})
      return node.nodeName
    }))
    console.error('游戏区域命中多个元素',box,tags)
    return null
  }
  const {node} = await session.send('DOM.describeNode',{backendNodeId:id,depth:0})
  if (details && node.attributes) {
    const attrs = new Map()
    for (let i=0;i<node.attributes.length;i+=2) attrs.set(node.attributes[i],node.attributes[i+1])
    const size = ['width','height'].map(k=>Number(attrs.get(k)))
    if (size.every(n=>Number.isInteger(n) && n>0)) details.canvasSize = size
  }
  if (node.nodeName !== 'CANVAS') console.error('游戏区域被遮挡',node.nodeName,box)
  return node.nodeName === 'CANVAS' ? id : null
}

export async function liveView(session) {
  const {cssVisualViewport:v} = await session.send('Page.getLayoutMetrics')
  if (!v || v.scale !== 1 || v.pageX !== 0 || v.pageY !== 0 ||
      !Number.isFinite(v.clientWidth) || !Number.isFinite(v.clientHeight) ||
      v.clientWidth <= 0 || v.clientHeight <= 0)
    throw Error('网页视口滚动或缩放中，等待页面就绪')
  return {viewWidth:v.clientWidth,viewHeight:v.clientHeight}
}

export async function setRenderDensity(displaySession, headlessSession, target) {
  // The portal reserves about 102 CSS pixels above/below the game. Keep
  // CSS geometry responsive and bound the cost of rendering the whole tab.
  const {viewWidth:w,viewHeight:h} = headlessSession
    ? {viewWidth:viewport.width,viewHeight:viewport.height} : await liveView(displaySession)
  const gameHeight = Math.max(400,Math.min(h-102,w*16/9))
  const ratio = Math.max(1,Math.min(4,Math.sqrt(8000000/(w*h)),Math.ceil(target/gameHeight*100)/100))
  await displaySession.send('Emulation.setDeviceMetricsOverride',{
    width:headlessSession ? w : 0,height:headlessSession ? h : 0,
    mobile:false,deviceScaleFactor:ratio
  })
  return ratio
}

function moved(a,b) {
  return ['x','y','width','height','viewWidth','viewHeight'].some(k=>
    a[k] !== b[k] && !(Math.abs(a[k]-b[k]) <= .5))
}

// Use the same visibility and pixel tests when the page lacks Playwright's
// evaluator. The handle belongs to the canvas hit by Chrome, never a hidden one.
async function readVisibleNode(session, id, height, sync, visibleTab) {
  let objectId
  try {
    const {object} = await session.send('DOM.resolveNode',{backendNodeId:id})
    objectId = object?.objectId
    if (!objectId) return null
    const {result,exceptionDetails} = await session.send('Runtime.callFunctionOn',{
      objectId, functionDeclaration:`function(opts){return (${visibleSurface})(this,opts)}`,
      arguments:[{value:{height,sync,visibleTab}}],awaitPromise:true,returnByValue:true
    })
    if (!exceptionDetails && result.value?.data) return result.value
  } catch (error) {
    if (!/Protocol error/.test(error.message)) throw error
  } finally {
    if (objectId) await session.send('Runtime.releaseObject',{objectId}).catch(()=>{})
  }
  return null
}

async function composite(session, box, height, sync, preferSurface, visibleTab) {
  const details = {}
  const id = await visibleCanvas(session,box,details)
  if (!id) return null
  const direct = !preferSurface && await readVisibleNode(session,id,height,sync,visibleTab)
  if (direct) return await visibleCanvas(session,box) === id
    ? {...direct,source:'可见画布直读（CDP）'} : null
  // Screencast drops emulated DPR on visible Chrome. Capture the entire surface
  // without a clip or a viewport change, then crop in physical pixels locally.
  const {data} = await session.send('Page.captureScreenshot',{
    format:'png',fromSurface:true,captureBeyondViewport:false,optimizeForSpeed:true
  })
  const png = Buffer.from(data,'base64')
  const surface = [png.readUInt32BE(16),png.readUInt32BE(20)]
  const sx = surface[0]/box.viewWidth, sy = surface[1]/box.viewHeight
  if (![sx,sy].every(n=>Number.isFinite(n) && n>0) || Math.abs(sx/sy-1)>.003) {
    console.error(new Date().toISOString(),'视口与合成帧不匹配',box,surface)
    return null
  }
  const x = Math.round(box.x*sx), y = Math.round(box.y*sy)
  const w = Math.round((box.x+box.width)*sx)-x
  const h = Math.round((box.y+box.height)*sy)-y
  if (x<0 || y<0 || x+w>surface[0] || y+h>surface[1] || h<400 ||
      Math.abs(w/h-9/16)>.026) return null
  if (await visibleCanvas(session,box) !== id) return null
  return {png,backing:[w,h],source:'浏览器合成画面（本地裁剪）',
    crop:{...details,surface,x,y,width:w,height:h,targetHeight:height}}
}

export async function canvasPixels(node, frame, height, sync = false, session, box, preferSurface = false, visibleTab = false) {
  try {
    for (let f=frame;f.parentFrame();f=f.parentFrame()) {
      const container = await f.frameElement()
      try {
        // A wide iframe may contain margins under the platform's sidebar.
        // Check the game itself in every ancestor, not unrelated margins.
        const outer = box && await container.boundingBox()
        if (box && !outer) return null
        const area = box && {x:(box.x-outer.x)/outer.width,y:(box.y-outer.y)/outer.height,
          width:box.width/outer.width,height:box.height/outer.height}
        const visible = await container.evaluate(visibleSurface,area ? {area} : 0)
        if (visible !== true) {
          console.error('游戏外框遮挡或越界',outer,box,visible)
          return null
        }
      } finally {
        await container.dispose()
      }
    }
    const result = await node.evaluate(visibleSurface,{height,sync,visibleTab},{timeout:1200})
    if (!result && box) console.error('画布直读无有效像素',box)
    return result
  } catch (error) {
    if (session && box && /this\.global\.eval is not a function/.test(error.message))
      return composite(session,box,height,sync,preferSurface,visibleTab)
    // All other read errors, overlays and empty frames still block input.
    if (box) console.error('画布读取异常',error.name,box)
    return null
  }
}

// Receive one composited frame without changing the viewport or touching the desktop.
async function tabFrame(session) {
  const signal = AbortSignal.timeout(4500)
  const frame = once(session,'Page.screencastFrame',{signal})
  try {
    const [[{sessionId,data}]] = await Promise.all([
      frame, session.send('Page.startScreencast',{format:'png'})
    ])
    await session.send('Page.screencastFrameAck',{sessionId})
    const png = Buffer.from(data,'base64')
    const surface = [png.readUInt32BE(16),png.readUInt32BE(20)]
    return {png,info:{surface}}
  } catch (error) {
    if (error.name === 'AbortError')
      throw Object.assign(Error('网页截图超时，等待页面就绪'), {code:'CAPTURE_TIMEOUT'})
    throw error
  } finally {
    await session.send('Page.stopScreencast').catch(()=>{})
  }
}

export async function loginFrame(session) {
  const before = await liveView(session)
  const frame = await tabFrame(session)
  const [w,h] = frame.info.surface
  if (moved(before,await liveView(session)) || Math.abs(w-before.viewWidth)>1 || Math.abs(h-before.viewHeight)>1)
    throw Error('网页尺寸调整中，等待页面就绪')
  return frame
}

export class GameCapture {
  height = 1920
  reason = ''
  slow = 0
  timeouts = 0
  ready = false
  sync = false

  downgrade(reason) {
    if (this.height === 1280) return false
    this.height = 1280
    this.reason = reason
    this.ready = false
    console.error(new Date().toISOString(), '自动降至高清 1280p ·', reason)
    return true
  }

  surfaceUntil = 0

  preferSurface(now = performance.now()) {
    return now < this.surfaceUntil
  }

  observe({timeout = false, elapsed = 0, available = freemem(), cropped = false, now = performance.now()}) {
    // Only skip an expensive failed direct read, never the visibility checks.
    if (cropped && this.height === 1280 && elapsed >= 1500 && !this.preferSurface(now))
      this.surfaceUntil = now + 15000
    this.timeouts = timeout ? this.timeouts + 1 : 0
    this.slow = !timeout && elapsed >= 1500 ? this.slow + 1 : 0
    // Retry with synchronous canvas encoding before paying for another slow
    // full-surface screenshot or changing the game's render density.
    if (this.slow === 2) this.sync = true
    if (this.timeouts >= 2) return this.downgrade('连续两次截图超时')
    if (this.slow >= 3) return this.downgrade('连续三次截图耗时过长')
    if (available < 1024 ** 3) return this.downgrade('系统可用内存不足 1 GB')
    return false
  }

  inputPoint(box,x,y) {
    if (!this.ready) throw Error('尚未获取当前画质的有效画面，已拦截操作')
    if (!this.lastBox || moved(box,this.lastBox)) {
      this.ready = false
      throw Error('游戏区域已移动，已拦截操作')
    }
    const u = (x - area.left) / area.width, v = (y - area.top) / area.height
    if (u < 0 || u >= 1 || v < 0 || v >= 1) throw Error('点击超出游戏画面')
    return [box.x + u * box.width,box.y + v * box.height]
  }

  get pixelRatio() {
    return this.height / baseHeight
  }

  async capture(locate, readCanvas, timeoutMs = 6000) {
    this.ready = false
    const timeout = Object.assign(Error('网页截图超时，等待页面就绪'), {code:'CAPTURE_TIMEOUT'})
    let stage = '定位画布'
    let timer
    const deadline = new Promise((_,reject) => { timer = setTimeout(() => reject(timeout), timeoutMs) })
    try {
      // Bound all three awaits, including the geometry checks. A late result
      // cannot reach writeFile, change the last box, or enable input.
      const box = await Promise.race([locate(), deadline])
      if (box.height < 400) throw Error('游戏区域过小，等待页面就绪')
      stage = this.sync ? '同步读取画布' : '异步读取画布'
      const started = performance.now()
      const pixels = await Promise.race([readCanvas(this.height, this.sync, this.preferSurface()), deadline])
      if (!pixels) throw Error('游戏画布未就绪或被遮挡，等待页面就绪')
      const png = pixels.png ?? Buffer.from(pixels.data,'base64')
      if (this.observe({elapsed:performance.now() - started, cropped:!!pixels.crop}))
        throw Error('已自动降至高清，等待页面就绪')
      const width = pixels.crop?.width ?? png.readUInt32BE(16)
      const height = pixels.crop?.height ?? png.readUInt32BE(20)
      if ((!pixels.crop && (height < 1280 || width < 720)) || Math.abs(width/height-9/16)>.026) {
        if (pixels.source) console.error('合成画面尺寸',width,height,'原始',pixels.backing)
        throw Error('游戏画面正在调整，等待页面就绪')
      }
      stage = '复核画布位置'
      const position = await Promise.race([locate(), deadline])
      if (moved(position,box))
        throw Error('游戏区域移动中，等待页面就绪')
      this.lastBox = box
      return {png,info:{game:true,width,height,...pixels.crop,reason:this.reason,backing:pixels.backing,
        source:pixels.source ?? (this.sync ? '画布直读（同步备用）' : '画布直读')}}
    } catch (error) {
      if (error.code === 'CAPTURE_TIMEOUT') {
        console.error(new Date().toISOString(), '网页截图超时', stage, this.height)
        this.observe({timeout:true})
        if (error === timeout && stage === '异步读取画布') {
          this.sync = true
          return this.capture(locate, readCanvas, timeoutMs)
        }
      }
      throw error
    } finally {
      clearTimeout(timer)
    }
  }
}
