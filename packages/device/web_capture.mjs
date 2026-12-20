import { freemem } from 'node:os'
import { once } from 'node:events'

export const viewport = { width: 1200, height: 945 }
const baseHeight = 846

// Run in the document containing the visible element. Never touch the game's own
// drawing context. Reject overlays, cleared WebGL buffers and cross-origin pixels.
async function visibleSurface(el, targetHeight) {
  const rect = el.getBoundingClientRect()
  if (!rect.width || !rect.height || getComputedStyle(el).visibility !== 'visible') return null
  for (const u of [.08,.5,.92]) {
    for (const v of [.08,.5,.92]) {
      if (document.elementFromPoint(rect.left+rect.width*u,rect.top+rect.height*v) !== el) return null
    }
  }
  if (!targetHeight) return true
  if (el.tagName !== 'CANVAS' || el.height < targetHeight-8 ||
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
  const height = targetHeight === 1280 ? Math.min(el.height, targetHeight) : el.height
  const copy = new OffscreenCanvas(Math.round(el.width * height / el.height), height)
  copy.getContext('2d').drawImage(el,0,0,copy.width,copy.height)
  const blob = await copy.convertToBlob({type:'image/png'})
  if (!blob) return null
  const reader = new FileReader()
  const data = await new Promise((resolve,reject) => {
    reader.onload = () => resolve(reader.result.split(',')[1])
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(blob)
  })
  return {data,backing}
}

export async function canvasPixels(node, frame, height) {
  try {
    for (let f=frame;f.parentFrame();f=f.parentFrame()) {
      const container = await f.frameElement()
      try {
        if (!await container.evaluate(visibleSurface,0)) return null
      } finally {
        await container.dispose()
      }
    }
    return await node.evaluate(visibleSurface,height,{timeout:1200})
  } catch {
    // Do not fall back to a browser screenshot on an inaccessible canvas.
    return null
  }
}

// Manual template recording in login mode needs the whole tab. Receive one
// composited frame without changing the viewport or touching the desktop.
export async function loginFrame(session) {
  const signal = AbortSignal.timeout(6000)
  const frame = once(session,'Page.screencastFrame',{signal})
  try {
    const [[{sessionId,data}]] = await Promise.all([
      frame, session.send('Page.startScreencast',{format:'png'})
    ])
    await session.send('Page.screencastFrameAck',{sessionId})
    const png = Buffer.from(data,'base64')
    const surface = [png.readUInt32BE(16),png.readUInt32BE(20)]
    if (surface[0] !== viewport.width || surface[1] !== viewport.height)
      throw Error('网页尺寸调整中，等待页面就绪')
    return {png,info:{surface}}
  } finally {
    await session.send('Page.stopScreencast').catch(()=>{})
  }
}

export class GameCapture {
  height = 1920
  reason = ''
  slow = 0
  timeouts = 0
  ready = false

  downgrade(reason) {
    if (this.height === 1280) return false
    this.height = 1280
    this.reason = reason
    this.ready = false
    console.error(new Date().toISOString(), '自动降至高清 1280p ·', reason)
    return true
  }

  observe({timeout = false, elapsed = 0, available = freemem()}) {
    this.timeouts = timeout ? this.timeouts + 1 : 0
    this.slow = !timeout && elapsed >= 1500 ? this.slow + 1 : 0
    if (this.timeouts >= 2) return this.downgrade('连续两次截图超时')
    if (this.slow >= 3) return this.downgrade('连续三次截图耗时过长')
    if (available < 1024 ** 3) return this.downgrade('系统可用内存不足 1 GB')
    return false
  }

  inputPoint(box,x,y) {
    if (!this.ready) throw Error('尚未获取当前画质的有效画面，已拦截操作')
    if (!this.lastBox || ['x','y','width','height'].some(k=>Math.abs(box[k]-this.lastBox[k])>.5))
      throw Error('游戏区域已移动，已拦截操作')
    const u = (x - 484) / 476, v = (y - 182) / 846
    if (u < 0 || u >= 1 || v < 0 || v >= 1) throw Error('点击超出游戏画面')
    return [box.x + u * box.width,box.y + v * box.height]
  }

  get pixelRatio() {
    return this.height / baseHeight
  }

  async capture(locate, readCanvas) {
    this.ready = false
    const box = await locate()
    if (box.height < 400) throw Error('游戏区域过小，等待页面就绪')
    const started = performance.now()
    const timeout = Error('网页截图超时，等待页面就绪')
    let timer
    try {
      const pixels = await Promise.race([
        readCanvas(this.height),
        new Promise((_,reject) => { timer = setTimeout(() => reject(timeout), 6000) })
      ])
      if (!pixels) throw Error('游戏画布未就绪或被遮挡，等待页面就绪')
      const png = Buffer.from(pixels.data,'base64')
      if (this.observe({elapsed:performance.now() - started}))
        throw Error('已自动降至高清，等待页面就绪')
      const width = png.readUInt32BE(16), height = png.readUInt32BE(20)
      if (height < this.height-8 || Math.abs(width/height-9/16)>.026)
        throw Error('游戏画面正在调整，等待页面就绪')
      const position = await locate()
      if (['x','y','width','height'].some(k=>Math.abs(position[k]-box[k])>.5))
        throw Error('游戏区域移动中，等待页面就绪')
      this.lastBox = box
      return {png,info:{game:true,width,height,reason:this.reason,backing:pixels.backing,source:'画布直读'}}
    } catch (error) {
      if (error === timeout) this.observe({timeout:true})
      throw error
    } finally {
      clearTimeout(timer)
    }
  }
}
