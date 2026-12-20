import {viewport} from './web_capture.mjs'

// "background" is the existing RPC/profile key for automation, not a visibility setting.
export function launchOptions(mode, pixelRatio) {
  if (!['background','login','headless'].includes(mode)) throw Error('未知的网页连接模式')
  const headless = mode === 'headless'
  return {
    channel: 'chrome', headless, viewport,
    deviceScaleFactor: pixelRatio, chromiumSandbox: true, timeout: 12000,
    acceptDownloads: false,
    args: [...(headless ? [] : ['--window-position=0,0']),
      '--force-device-scale-factor=1', '--no-proxy-server', '--mute-audio',
      '--disable-background-timer-throttling', '--disable-renderer-backgrounding',
      '--disable-backgrounding-occluded-windows']
  }
}

// A loading iframe may replace its canvas between enumeration and measurement.
// Skip only stale candidates. The caller still requires a fresh valid game box.
export async function measure(node) {
  try {
    return await node.boundingBox({timeout:1200})
  } catch (error) {
    if (error.name === 'TimeoutError' || /frame was detached|not attached to the DOM/i.test(error.message))
      return null
    throw error
  }
}
