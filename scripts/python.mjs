import {spawn,spawnSync} from 'node:child_process'
import {appendFileSync,mkdirSync,existsSync, realpathSync} from 'node:fs'
import {resolve,delimiter} from 'node:path'
import {fileURLToPath} from 'node:url'

const root=fileURLToPath(new URL('../',import.meta.url))
const python=resolve(root,'.venv',process.platform==='win32'?(process.argv[2]==='start'?'Scripts/pythonw.exe':'Scripts/python.exe'):'bin/python')
const [action]=process.argv.slice(2)
function run(bin,args,env=process.env,recovered=false){
  mkdirSync(resolve(root,'logs'),{recursive:true})
  if(args.some(arg=>(arg.endsWith('desktop.py') || arg.endsWith('monitor.py') || arg.endsWith('run_daily.py')))){
    const log=resolve(root,'logs/launcher.log')
    appendFileSync(log,new Date().toISOString()+' start '+JSON.stringify({bin,args,cwd:process.cwd()})+'\n')
    let sawError=false
    const child=spawn(bin,['-u','-X','faulthandler',...args],{stdio:['inherit','pipe','pipe'],env})
    for(const [source,target] of [[child.stdout,process.stdout],[child.stderr,process.stderr]]){
      source.on('data',chunk=>{if(source===child.stderr) sawError=true;target.write(chunk);appendFileSync(log,chunk)})
    }
    child.on('spawn',()=>appendFileSync(log,'pid='+child.pid+'\n'))
    child.on('error',error=>{appendFileSync(log,error.stack+'\n');console.error(error);process.exitCode=1})
    child.on('close',(code,signal)=>{
      const text=new Date().toISOString()+' desktop exit='+code+' signal='+signal+'\n'
      appendFileSync(log,text)
      if(code===1 && !signal && !sawError && !recovered && action==='start'){
        const notice='桌面进程意外退出，恢复一次空闲窗口，不自动继续任务。请核对游戏状态。'
        console.warn(text+notice)
        appendFileSync(log,notice+'\n')
        setTimeout(()=>run(bin,args,{...env,ICE_RECOVERY:'1'},true),1200)
        return
      }
      if(code!==0){console.error(text+'See logs/errors.log and logs/launcher.log');process.exitCode=code??1}
    })
    return
  }
  const child=spawnSync(bin,args,{stdio:['inherit','pipe','pipe'],env,encoding:'utf8'})
  for(const [text,stream] of [[child.stdout,process.stdout],[child.stderr,process.stderr]]) {
    if(text){stream.write(text);appendFileSync(resolve(root,'logs/launcher.log'),text)}
  }
  appendFileSync(resolve(root,'logs/launcher.log'),new Date().toISOString()+' exit='+child.status+' '+(child.error?.message??'')+'\n')
  if(child.error) throw child.error
  if(child.status!==0) process.exit(child.status??1)
}
if(action==='setup' && process.platform==='darwin'){
  run('/bin/bash',[resolve(root,'scripts/macos.sh'),'setup'])
}else if(action==='setup'){
  if(!existsSync(python)) run('python',['-m','venv',resolve(root,'.venv')])
  run(python,['-m','pip','install','-r',resolve(root,'requirements.txt')])
}else{
  if(!existsSync(python)) throw Error('Run pnpm run setup first')
  const commands={
    replay:['scripts/replay_daily.py'],
    daily:['scripts/run_daily.py'],
    preview:['scripts/run_daily.py','--preview'],
    coverage:['scripts/measure.py'],
    monitor:['scripts/monitor.py'],
    start:[resolve(root,'scripts/desktop.py')],
    build:['-m','compileall','-q','-x','node_modules','.'],
    test:['-m','unittest','discover','-s','tests','-v']
  }
  if(!Object.hasOwn(commands,action)) throw Error('Unknown action')
  const paths=[process.cwd()]
  for(const name of ['core','device']){
    const link=resolve('node_modules','@ice',name)
    if(existsSync(link)) paths.push(realpathSync(link))
  }
  run(python,commands[action],{...process.env,PYTHONPATH:paths.join(delimiter),PYTHONUTF8:'1'})
}

