import {chromium} from 'playwright-core'
import {readFile,writeFile} from 'node:fs/promises'
import {createInterface} from 'node:readline'
import {GameCapture, canvasPixels, liveView, setRenderDensity} from '../web_capture.mjs'

const browser = await chromium.launch({channel:'chrome',headless:true})
try {
  const page = await browser.newPage({viewport:{width:795,height:598}})
  const session = await page.context().newCDPSession(page)
  const camera = new GameCapture()
  const unavailable = {evaluate(){throw Error('this.global.eval is not a function')}}
  const canvas = page.locator('canvas')
  const locate = async()=>({...await canvas.boundingBox(),...await liveView(session)})
  for await (const line of createInterface({input:process.stdin})) {
    const {height,path,chart} = JSON.parse(line)
    if (chart) {
      if (height>=1280) await setRenderDensity(session,false,height)
      await page.setContent('<canvas style="width:280px;height:496px"></canvas>')
      const data = (await readFile(chart)).toString('base64')
      const dpr = await canvas.evaluate(async (el,data)=>{
        const image = new Image()
        image.src='data:image/png;base64,'+data
        await image.decode()
        if (Math.floor(496*devicePixelRatio)<image.height) throw Error('insufficient density '+devicePixelRatio)
        el.width=image.width
        el.height=image.height
        el.getContext('2d').drawImage(image,0,0)
        return devicePixelRatio
      },data)
      console.error('CSS 280x496 DPR',dpr)
      camera.height = height===1280 ? 1280 : 1920
    }
    const result = await camera.capture(locate,async (h,sync)=>
      canvasPixels(unavailable,page.mainFrame(),h,sync,session,await locate()))
    await writeFile(path,result.png)
    console.log(JSON.stringify(result.info))
  }
} finally {await browser.close()}
