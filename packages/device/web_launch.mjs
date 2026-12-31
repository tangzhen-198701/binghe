import {stat} from 'node:fs/promises'
import {homedir} from 'node:os'
import {join, posix, win32} from 'node:path'
import {viewport} from './web_capture.mjs'

// Single-account modes share a dedicated profile. A missing base path must never
// silently create a new Chrome profile relative to the current directory.
export function profileDirectory(platform = process.platform, env = process.env) {
  const suffix = ['IceAgeAutoCompanion','Chrome']
  if (env.ICE_ROTATION_KEY !== undefined) {
    if (!['win32','darwin'].includes(platform) || typeof env.ICE_ROTATION_KEY !== 'string' ||
        !/^(A|B|slot-[1-9][0-9]*)$/.test(env.ICE_ROTATION_KEY))
      throw Error('多账号目录编号无效')
    suffix.splice(1, 1, 'DualLoginTest', env.ICE_ROTATION_KEY)
  }
  if (platform === 'win32') {
    if (!win32.isAbsolute(env.LOCALAPPDATA ?? '')) throw Error('无法定位专用 Chrome 配置，请检查 LOCALAPPDATA')
    return win32.join(env.LOCALAPPDATA,...suffix)
  }
  if (platform === 'linux' && posix.isAbsolute(env.XDG_CONFIG_HOME ?? ''))
    return posix.join(env.XDG_CONFIG_HOME,...suffix)
  const home = env.HOME || homedir()
  if (!posix.isAbsolute(home)) throw Error('无法定位专用 Chrome 配置，请检查 HOME')
  return posix.join(home,platform === 'darwin' ? 'Library/Application Support' : '.config',...suffix)
}

export async function launchDedicated(chromium, options) {
  const profile = profileDirectory()
  if (options.headless) {
    // Chrome would create a blank profile here, leaving no way to sign in.
    const saved = await stat(join(profile,'Default')).catch(error=>{
      if (error.code !== 'ENOENT' && error.code !== 'ENOTDIR') throw error
    })
    if (!saved?.isDirectory())
      throw Object.assign(Error('未找到专用 Chrome 配置，请先打开登录窗口进入游戏，再连接无窗口网页'),
                          {code:'LOGIN_REQUIRED'})
  }
  try {
    // Let Chrome acquire its own profile lock. Never delete singleton files,
    // terminate the other browser or relaunch with a different profile.
    return await chromium.launchPersistentContext(profile,options)
  } catch (error) {
    if (/crash server failed to launch|crashpad_client_win\.cc.*self-terminating/i.test(error.message))
      throw Object.assign(Error('专用 Chrome 启动失败，Crashpad 崩溃报告进程无法启动。请检查系统是否允许 Chrome 启动子进程，游戏网页尚未打开。'),
                          {code:'CHROME_START_FAILED'})
    if (/ProcessSingleton|SingletonLock|Opening in existing browser session|(?:profile|user data directory).*already in use|exitCode=21\b/i.test(error.message))
      throw Object.assign(Error('专用 Chrome 配置可能已被占用，请关闭其他冰河助手游戏窗口或无窗口任务后重试'),
                          {code:'PROFILE_IN_USE'})
    throw error
  }
}

// "background" is the existing RPC/profile key for automation, not a visibility setting.
export function launchOptions(mode, pixelRatio, visibleScale = 1) {
  if (!['background','login','headless'].includes(mode)) throw Error('未知的网页连接模式')
  const headless = mode === 'headless'
  // Optional test of true compositor density at launch. Never resize during a gesture.
  const scale = !headless && [1, 1.53, 2].includes(visibleScale) ? visibleScale : 1
  return {
    channel: 'chrome', headless,
    // A fixed emulated viewport can disagree with the real compositor after maximize.
    ...(headless ? {viewport, deviceScaleFactor:pixelRatio} : {viewport:null}),
    chromiumSandbox: true, timeout: 12000,
    acceptDownloads: false,
    args: [...(headless ? [] : ['--window-position=0,0','--window-size=1216,1040']),
      `--force-device-scale-factor=${scale}`, '--no-proxy-server', '--mute-audio',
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
