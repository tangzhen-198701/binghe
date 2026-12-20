"""Live read-only integration test using isolated temporary profiles."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

base=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(base/p) for p in ('apps/desktop','packages/core','packages/device')]
import app
from browser_connection import BrowserConnection

report=[]
print('stage connect',flush=True)
phone=BrowserConnection()
print('stage connected',flush=True)
launch=subprocess.Popen
original_select=app.select
state={'cancel':False}

def spawn(args,**kwargs):
    if any('capture_picker.py' in str(a) for a in args):
        if state['cancel']:
            # Exercise closing the actual Tk picker before a selection is made.
            result=args[3]
            code="""import sys,json
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import capture_picker as p
original=p.tk.Tk
def root():
    win=original()
    win.after(150,lambda:win.event_generate('<Escape>'))
    win.after(500,win.destroy)
    return win
p.tk.Tk=root
Path(sys.argv[3]).write_text(json.dumps(p.pick(sys.argv[2],'取消测试')),encoding='utf8')
"""
            return launch([sys.executable,'-c',code,str(base/'apps/desktop'),args[2],result],**kwargs)
        args=args+['--simulate']
    return launch(args,**kwargs)

try:
    for i in range(5):
        im=phone.screen()
        assert im.std()>10
    report.append('连续5次真实游戏截图通过')
    with tempfile.TemporaryDirectory(prefix='ice-live-profile-') as directory:
        print('stage Tk create',flush=True)
        window=app.Tk()
        window.withdraw()
        with patch.object(app,'file',Path(directory)/'tasks.json'),patch.object(app,'vision',app.Vision(directory)):
            print('stage App create',flush=True)
            ui=app.App(window)
            ui.phone=phone
            ui.connected_target=ui.target.current()
            ui.board.move("烽火台",-3)
            ui.board.toggle("每日任务")
            assert ui.board.order[0]=="烽火台"
            with patch('subprocess.Popen',side_effect=spawn):
                assert app.select(window,im,"核对截图选区")
            assert json.loads(app.file.read_text(encoding='utf8'))==ui.tasks
            assert phone.process.poll() is None
            report.append('任务排序、折叠、配置保存及截图选区通过')
            before=json.dumps(ui.tasks)
            state['cancel']=True
            with patch('subprocess.Popen',side_effect=spawn):
                try:
                    print('stage cancel begin',flush=True)
                    app.select(window,im,"取消测试")
                    raise AssertionError('取消未生效')
                except app.CaptureCancelled:
                    pass
            assert json.dumps(ui.tasks)==before
            assert window.winfo_exists()
            assert phone.screen().std()>10
            report.append('取消框选：配置未变、主界面存活、后续截图通过')
            phone.process.terminate()
            phone.process.wait(timeout=5)
            try:
                phone.screen()
                raise AssertionError('未检测控制进程退出')
            except RuntimeError:
                assert window.winfo_exists()
            report.append('控制进程异常退出：主界面存活并收到错误通过')
            window.destroy()
finally:
    phone.close()
(base/'logs/live-integration-result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps(report,ensure_ascii=True))


