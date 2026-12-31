import {createInterface} from 'node:readline'
import { createServer, connect } from 'node:net'
import { execFileSync, spawn } from 'node:child_process'
import { existsSync, appendFileSync, mkdirSync } from 'node:fs'
import { setTimeout as sleep } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'

process.chdir(fileURLToPath(new URL('../',import.meta.url)))
const windows = process.platform === 'win32'
const python = windows ? '.venv/Scripts/python.exe' : '.venv/bin/python'
const pipe = windows ? '\\\\.\\pipe\\IceAgeAutoCompanionRaid' : './logs/raid.sock'
if (process.argv.includes('--stop')) {
  connect(pipe).on('error',()=>console.log('未在运行')).end('stop')
} else {
  mkdirSync('logs',{recursive:true})
  const web = process.argv.includes('--web')
  // Use the same validated policy as the desktop. One budget covers every web round.
  const hours = web ? Number(execFileSync(python,
    ['-X','utf8','scripts/raid_round.py','--print-report-hours'],
    {encoding:'utf8',windowsHide:true})) : 1
  const deadline = performance.now() + hours * 3600000
  let stopped=false, child, browser, lines
  function log(msg) {
    console.log(msg)
    appendFileSync('logs/auto.log',new Date().toISOString()+' '+msg+'\n')
  }
  function stop(){
    if(stopped) return
    stopped=true
    child?.stdin.end('stop\n')
  }
  process.on('SIGINT',stop)
  const server=createServer(socket=>socket.once('data',data=>{
    if(data.toString().trim()==='stop') stop()
    socket.end()
  }))
  server.on('error',e=>{console.error(e.message);process.exitCode=1})
  server.listen(pipe, async ()=>{
    const timer = web ? setTimeout(stop, Math.max(0, deadline - performance.now())) : null
    try {
      log(`流寇自动模式启动，运行窗口 ${hours} 小时，停止命令 pnpm run auto:stop`)
      if(web){
        browser=spawn(process.execPath,['packages/device/web_worker.mjs'],{stdio:['pipe','pipe','inherit']})
        browser.stdin.on('error',stop)
        lines=createInterface({input:browser.stdout})[Symbol.asyncIterator]()
        browser.stdin.write(JSON.stringify({command:'connect',mode:'background'})+'\n')
        const first=await lines.next()
        if(!first.value?.startsWith('ICE_RPC ') || JSON.parse(first.value.slice(8)).error)
          throw Error('可视网页连接失败，请检查是否有其他助手占用专用 Chrome 窗口')
        log('已连接可视网页，等待主城加载')
        for(let i=0;i<50&&!stopped;i++) await sleep(500)
      }
      let failures = 0
      while(!stopped && performance.now()<deadline-(web ? 0 : 60000)) {
        if(existsSync('profiles/dispatch.pending')) {
          log('出征状态待人工核对，不再点击')
          break
        }
        const started=performance.now()
        let errorOutput=false
        const result=await new Promise((resolve,reject)=>{
          child=spawn(web && windows ? '.venv/Scripts/pythonw.exe' : python,['-u','-X','utf8','scripts/raid_round.py',...(web?['--web']:[])],{stdio:'pipe'})
          child.stdin.on('error',()=>{})
          if(web){
            const current=child
            createInterface({input:current.stdout}).on('line',async line=>{
              if(!line.startsWith('WEB ')) return log(line)
              if(stopped || child!==current) return
              try{
                const req=JSON.parse(line.slice(4))
                if(req.command==='click' && req.x===720 && req.y===997) log('已接收出征指令'); browser.stdin.write(JSON.stringify({...req,path:'logs/screen.png'})+'\n')
                const reply=await lines.next()
                if(reply.done) return stop()
                if(!stopped && child===current) current.stdin.write(reply.value+'\n')
              }catch{stop()}
            })
          }
          for(const stream of web?[child.stderr]:[child.stdout,child.stderr]){
            stream.setEncoding('utf8')
            stream.on('data',s=>{ if(stream===child.stderr) errorOutput=true; log(s.trimEnd()) })
          }
          child.once('error',reject)
          child.once('close',resolve)
        })
        child=null
        if(stopped) break
        if(result===1 && !errorOutput && !existsSync('profiles/dispatch.pending') && ++failures<=2) {
          log('进程提前退出，下一轮重新核验地图')
        } else if(result!==0) {
          log('轮次已停止，退出码 '+result)
          break
        } else {
          failures=0
          log('本轮完成，按两分钟周期复查')
        }
        const next=Math.max(started+120000,performance.now()+60000)
        while(!stopped && performance.now()<next) await sleep(500)
      }
    } finally {clearTimeout(timer);browser?.stdin.end();server.close();log('自动模式已停止')}
  })
}


