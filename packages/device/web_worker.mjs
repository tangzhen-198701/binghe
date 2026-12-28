import { writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'
import { launchDedicated, launchOptions, measure } from './web_launch.mjs'
import { createInterface } from 'node:readline'
import { GameCapture, viewport, canvasPixels, loginFrame, liveView, setRenderDensity } from './web_capture.mjs'

const url = 'https://www.wanyiwan.top/game/sgbhsd'
const capture = new GameCapture()
let context, page, automated, openedAt, displaySession
let headlessSession
let crashed = false
let lastCommand
let frameCount = 0, lastLayout = '', resizeCount = 0
function watchPage(target) {
  if (headlessSession) {
    target.on('popup', popup => popup.close().catch(() => {}))
    target.on('framenavigated', frame => {
      // A redirect to sign-in and back invalidates the old input coordinates.
      if (target === page && frame === target.mainFrame()) capture.ready = false
    })
  }
  if (import.meta.main) target.once('close', () => { if (target === page) process.stdin.destroy() })
  target.once('crash', () => {
    if (target !== page) return
    crashed = true
    console.error(new Date().toISOString(), 'Game renderer crashed', lastCommand,
      'seconds since navigation', Math.round((performance.now() - openedAt) / 1000))
  })
}

// Playwright returns bounding boxes relative to the main viewport even in nested frames.
async function gameSurface(allowFit = false) {
  const view = await liveView(displaySession)
  const candidates = []
  let rejected, clipped
  for (const frame of page.frames()) {
    for (const node of await frame.locator('canvas').all()) {
      const box = await measure(node)
      if (!box || box.width < 200 || Math.abs(box.width / box.height - 9/16) > .025) continue
      if (box.x < 0 || box.y < 0 || box.x + box.width > view.viewWidth ||
          box.y + box.height > view.viewHeight) {
        rejected = box
        if (box.x >= 0 && box.y >= 0 && box.height >= 400 &&
            box.x + box.width <= view.viewWidth && box.y + box.height > view.viewHeight)
          clipped = box
        continue
      }
      candidates.push({box:{...box,...view},node,frame})
    }
  }
  // The portal sizes its game from innerHeight, including the horizontal
  // scrollbar. Reclaim only that space, then measure the entire layout anew.
  if (!candidates.length && clipped && allowFit && !headlessSession) {
    const changed = await page.evaluate(({height,bottom}) => {
      const root = document.documentElement
      if (root.clientHeight !== height || bottom > innerHeight ||
          getComputedStyle(root).scrollbarWidth === 'none')
        return false
      root.style.setProperty('scrollbar-width','none','important')
      return root.clientHeight > height
    }, {height:view.viewHeight,bottom:clipped.y+clipped.height})
    if (changed) return gameSurface()
  }
  if (!candidates.length) console.error(new Date().toISOString(),'定位失败',view,rejected ?? '无匹配画布')
  return candidates.sort((a,b) => b.box.height-a.box.height)[0]
}

async function gameBox(selected) {
  let main
  try {
    main = await gameSurface(selected != null && !selected.box)
  } finally {
    if (!main) capture.ready = false
  }
  if (!main) throw Error('未找到游戏画面，等待页面就绪')
  if (selected) {
    selected.box = main.box
    selected.node = main.node
    selected.frame = main.frame
  }
  return main.box
}

// This HTML dialog covers the canvas, so a successful canvas capture cannot
// be a prerequisite. Only an explicit request may interact with the overlay.
async function retryNetwork(activePage) {
  const source = activePage.url()
  const surface = await gameSurface()
  if (!surface) return false
  const {box,frame} = surface
  const labels = ['您的网络不稳定，请检查网络连接。','重试','重启游戏']
    .map(text => frame.getByText(text,{exact:true}).filter({visible:true}))
  const counts = await Promise.all(labels.map(node => node.count()))
  if (counts.some(count => count !== 1)) return false
  const parts = await Promise.all(labels.map(measure))
  if (!parts.every(p => p && p.x >= box.x && p.y >= box.y &&
      p.x + p.width <= box.x + box.width && p.y + p.height <= box.y + box.height)) return false
  const [notice,retry,restart] = parts
  if (notice.y + notice.height > Math.min(retry.y,restart.y) ||
      retry.x + retry.width > restart.x || Math.abs(retry.y-restart.y) > box.height*.025) return false
  if (activePage !== page || crashed || !automated || activePage.url() !== source) return false
  capture.ready = false
  await labels[1].click({timeout:1200})
  return true
}

async function navigate() {
  capture.ready = false
  openedAt = performance.now()
  await page.goto(url, {waitUntil:'commit', timeout: 115000}).catch(error => {
    if (error.name !== 'TimeoutError' && !error.message.includes('net::ERR_')) throw error
  })
}
let renderHeight = 0
async function configureDensity() {
  // A fresh login tab uses its native density. On a reused visible tab
  // clearing and restoring the override triggers a pair of resize events.
  // Mode changes already invalidate input and loginFrame checks the surface.
  if (!automated || renderHeight === capture.height) return
  capture.ready = false
  const target = capture.height
  const ratio = await setRenderDensity(displaySession,headlessSession,target)
  console.error('网页渲染密度',ratio,'目标高度',target)
  renderHeight = target
}

async function attachPage() {
  displaySession = await context.newCDPSession(page)
  renderHeight = 0
  capture.ready = false
  frameCount = resizeCount = 0
  lastLayout = ''
  if (!headlessSession && displaySession.on) {
    await displaySession.send('Page.enable')
    displaySession.on('Page.frameResized', () => { resizeCount++ })
  }
  // Keep rendering when the user returns to the assistant. Never focus the
  // desktop window, resize the page or toggle focus during a capture.
  await displaySession.send('Emulation.setFocusEmulationEnabled', {enabled:true})
  await configureDensity()
  watchPage(page)
  navigate().catch(error => console.error(error.name))
}

async function connect(mode) {
  const scale = capture.reason ? 1 : Number(process.env.ICE_WEB_SCALE ?? 1)
  const options = launchOptions(mode,capture.pixelRatio,scale)
  // Keep visibility fixed even if a page crashes or the worker reconnects.
  headlessSession ??= options.headless
  if (headlessSession !== options.headless) throw Error('不可在无窗口和可见网页之间切换')
  automated = mode !== 'login'
  const title = headlessSession ? '无窗口网页' : automated ? '可视网页' : '独立登录'
  capture.ready = false
  capture.lastBox = null
  if (page && !page.isClosed() && !crashed) {
    await configureDensity()
    // Only an explicit request to open the login window selects the tab.
    if (!automated) await page.bringToFront()
    return title
  }
  // Disconnect the old close handler before replacing a broken session.
  page = undefined
  await context?.close()
  context = undefined
  crashed = false
  try {
    context = await launchDedicated(chromium,options)
    page = context.pages()[0] ?? await context.newPage()
    await attachPage()
    return title
  } catch (error) {
    page = undefined
    await context?.close().catch(() => {})
    context = undefined
    throw error
  }
}

export function validQuantityDrag(x,y,end) {
  if (![x,y].every(Number.isInteger) || !Number.isFinite(end) || y < 330 || y > 640) return false
  if (x === 117) return Number.isInteger(end) && end >= 117 && end <= 261
  return x >= 162 && x <= 393 && end >= 162 && end <= 393 && y <= 613
}

export async function handle({ command, mode, path, x, y, direction }) {
  if (command === 'connect' || command === 'mode') return connect(mode)
  if (!page) throw Error('网页未连接，请重新连接')
  if (command === 'recover' && automated && crashed && !page.isClosed()) {
    capture.downgrade('游戏标签页崩溃')
    const old = page
    page = await context.newPage()
    crashed = false
    await old.close().catch(() => {})
    await attachPage()
    return true
  }
  if (crashed) throw Error('Target crashed')
  if (page.isClosed()) throw Error('游戏标签页已关闭，请重新连接')
  const activePage = page
  const current = new URL(page.url())
  if (['about:', 'chrome-error:', 'chrome:'].includes(current.protocol))
    throw Error('导航中，等待页面就绪')
  if (current.origin + current.pathname.replace(/\/$/, '') !== url) {
    capture.ready = false
    const message = headlessSession ? '无窗口网页已离开游戏，请手动打开登录窗口重新登录' : '网页已离开游戏地址，请检查登录状态'
    throw Object.assign(Error(message), { code: 'LOGIN_REQUIRED' })
  }
  if (command === 'retryNetwork' && automated) return retryNetwork(activePage)
  if (automated && !headlessSession && ['maximizeGame','viewStatus'].includes(command)) {
    const {windowId,bounds} = await displaySession.send('Browser.getWindowForTarget')
    if (command === 'maximizeGame') {
      capture.ready = false
      if (bounds.windowState !== 'maximized')
        await displaySession.send('Browser.setWindowBounds',{windowId,bounds:{windowState:'maximized'}})
      return true
    }
    return {state:bounds.windowState,resizeCount,...await liveView(displaySession)}
  }
  if (command === 'surfaceStatus' && automated) {
    const surface = await gameSurface()
    if (!surface) return '未定位游戏画布'
    return '游戏区域 ' + Math.round(surface.box.width) + '×' + Math.round(surface.box.height)
  }
  if (command === 'reloadMap' && automated) {
    // Only after the game URL check. Never replay an input when reloading.
    openedAt = performance.now()
    capture.ready = false
    await activePage.reload({waitUntil:'commit', timeout:12000})
    return true
  }
  const drawer = command === 'scrollTown'
  const treasure = command === 'scrollTreasure'
  const troops = command === 'scrollTraining'
  if ((command === 'cityView' || command === 'quantityDrag') && automated) {
    if (!capture.ready) throw Error('尚未获取当前画质的有效画面，已拦截操作')
    const box = await gameBox()
    const routes = {left:[317,420,113,420],right:[113,420,317,420],
                    up:[233,568,233,273],down:[233,273,233,568]}
    if (command === 'quantityDrag') {
      if (!validQuantityDrag(x,y,direction))
        throw Error('数量滑块超出操作范围')
      routes.quantity = [x,y,direction,y]
      direction = 'quantity'
    }
    if (!['out','in',...Object.keys(routes)].includes(direction)) throw Error('未知的城内移动方向')
    if (activePage !== page || crashed) throw Error('页面已切换')
    const point = (x,y)=>capture.inputPoint(box,484+x,182+y)
    if (direction === 'out' || direction === 'in') {
      await activePage.mouse.move(...point(237,420))
      await activePage.mouse.wheel(0,direction === 'out' ? 480 : -480)
    } else {
      const [x,y,u,v] = routes[direction]
      await activePage.mouse.move(...point(x,y))
      await activePage.mouse.down()
      try {
        for(let i=1;i<=16;i++) {
          await activePage.mouse.move(...point(x+(u-x)*i/16,y+(v-y)*i/16))
          await new Promise(resolve=>setTimeout(resolve,24))
        }
        await new Promise(resolve=>setTimeout(resolve,250))
      } finally { await activePage.mouse.up() }
    }
    return true
  }
  const dailyDown = command === 'scrollDaily' && direction === 'down'
  const formation = command === 'scrollFormation'
  const scroll = formation || drawer || treasure || troops || ['scrollDaily','scrollQuest','scrollSearch'].includes(command)
  if (automated && (command === 'click' || scroll) && !capture.ready)
    throw Error('尚未获取当前画质的有效画面，已拦截操作')
  if (scroll && automated) {
    const box = await gameBox()
    const quest = command === 'scrollQuest'
    const tabs = command === 'scrollSearch' || troops
    if (tabs && direction !== undefined && !['left','right'].includes(direction)) throw Error('未知的搜索栏滚动方向')
    const slideLeft = tabs && direction === 'left'
    if ((drawer || treasure || (formation && direction !== undefined)) && !['up','down'].includes(direction)) throw Error('未知的列表滚动方向')
    // Drag through the middle of the drawer, away from its right-hand action buttons.
    const steps = drawer || treasure ? 16 : tabs ? 12 : quest ? 8 : 28
    const [left,top] = formation ? capture.inputPoint(box,484+64,182+(direction === 'down' ? 385 : 590)) : troops
      ? capture.inputPoint(box, 484 + (slideLeft ? 389 : 87), 182 + 414)
      : treasure
      ? capture.inputPoint(box, 484 + 118, 182 + (direction === 'down' ? 690 : 390))
      : drawer
      ? capture.inputPoint(box, 484 + 110, 182 + (direction === 'down' ? 525 : 290))
      : capture.inputPoint(box, tabs ? (slideLeft ? 895 : 590) : 722, tabs ? 926 : 182 + 846 * (quest ? .75 : dailyDown ? .32 : .72))
    const travel = formation ? (direction === 'down' ? -205 : 205)/846 : treasure ? (direction === 'down' ? 300 : -300) / 846
      : drawer ? (direction === 'down' ? 235 : -235) / 846
      : tabs ? 0 : steps * (quest ? .041 : dailyDown ? -.014 : .014)
    if (activePage !== page || crashed) throw Error("页面已切换")
    await activePage.mouse.move(left, top)
    await activePage.mouse.down()
    try {
      for(let i=1;i<=steps;i++){
        const dx = tabs ? box.width * (slideLeft ? -1 : 1) * (troops ? .37 : .64) * i / steps : 0
        const dy = box.height * travel * i / steps
        await activePage.mouse.move(left + dx, top - dy)
        await new Promise(resolve=>setTimeout(resolve,32))
      }
      await new Promise(resolve=>setTimeout(resolve,300))
    } finally { await activePage.mouse.up() }
  } else if (command === 'screen') {
    try {
      await configureDensity()
      const before = resizeCount
      const selected = {}
      const result = automated
        ? await capture.capture(() => gameBox(selected),
            (height,sync,preferSurface) => canvasPixels(selected.node,selected.frame,height,sync,
              displaySession,selected.box,preferSurface,!headlessSession))
        : await loginFrame(displaySession)
      if (activePage !== page || crashed || page.url() !== current.href) throw Error('网页正在跳转，等待页面就绪')
      await writeFile(path, result.png)
      if (automated && !headlessSession) {
        const {viewWidth,viewHeight,x,y,width,height} = selected.box
        const layout = JSON.stringify({viewWidth,viewHeight,x,y,width,height,
          surface:result.info.surface,canvas:result.info.canvasSize,backing:result.info.backing,source:result.info.source})
        if (layout !== lastLayout) {
          lastLayout = layout
          frameCount = 0
        }
        frameCount++
        if (frameCount === 1 || frameCount % 10 === 0 || before !== resizeCount)
          console.error(new Date().toISOString(),'取帧',frameCount,'尺寸事件累计',resizeCount,
            '本帧期间',resizeCount-before,layout)
      }
      capture.ready = automated
      return result.info
    } catch (error) {
      if (!page.isClosed() && /Not attached to an active page|Session closed|Target closed/i.test(error.message))
        throw Error('截图会话已断开，等待页面就绪')
      throw error
    }
  } else if (command === 'click' && automated &&
             x >= 0 && x < viewport.width && y >= 87 && y < 1032) {
    // Convert the template-space point to the live game element.
    const box = await gameBox()
    if (activePage !== page || crashed) throw Error("页面已切换")
    await activePage.mouse.click(...capture.inputPoint(box,x,y))
  } else throw Error('禁止在登录模式或网页范围外点击')
  return true
}

if (import.meta.main) try {
  for await (const line of createInterface({ input: process.stdin })) {
    try {
      const req = JSON.parse(line)
      lastCommand = req.command
      // A crashed renderer may never answer a pending DOM or screenshot request.
      const target = page
      let onCrash
      let value
      try {
        if (target && automated && !['connect','mode','recover'].includes(req.command)) {
          const failure = new Promise((_, reject) => {
            onCrash = () => reject(Error('Target crashed'))
            target.once('crash', onCrash)
          })
          value = await Promise.race([handle(req), failure])
        } else {
          value = await handle(req)
        }
      } finally {
        if (onCrash) target.off('crash', onCrash)
      }
      if (req.capture && req.command !== 'screen') {
        await new Promise(resolve=>setTimeout(resolve,1800))
        await handle({command:'screen',path:req.capture})
      }
      console.log('ICE_RPC ' + JSON.stringify({ value }))
    } catch (e) {
      if (/Target crashed|Page crashed/i.test(e.message)) crashed = true
      if (crashed && automated) {
        console.error(new Date().toISOString(), 'PAGE_CRASHED during', lastCommand)
        console.log('ICE_RPC ' + JSON.stringify({error:'游戏标签页崩溃，请重新连接', code:'PAGE_CRASHED'}))
        continue
      }
      const message = e.message.split('\n')[0]
      console.error(new Date().toISOString(), message.replace(/https?:\/\/\S+/g, '[url]'))
      console.log('ICE_RPC ' + JSON.stringify({ error: message, code: e.code }))
    }
  }
} finally {
  await context?.close()
}


