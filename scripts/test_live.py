import json,subprocess,sys,time
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'packages/device'))
from browser_connection import BrowserConnection
report=[]
phone=BrowserConnection()
try:
    report.append({'connection':phone.dev.serial})
    import cv2
    for i in range(5):
        image=phone.screen()
        report.append({'capture':i,'shape':list(image.shape),'std':float(image.std())})
    source=root/'logs/test-browser-screen.png'
    cv2.imencode('.png',image)[1].tofile(source)
    target=root/'logs/test-selection.json'
    p=subprocess.run([sys.executable,str(root/'apps/desktop/capture_picker.py'),str(source),str(target),'真实游戏截图测试','--simulate'],capture_output=True,timeout=20)
    report.append({'picker_exit':p.returncode,'selection':target.read_text() if target.exists() else None,'stderr':p.stderr.decode('utf8',errors='replace')})
    image=phone.screen()
    report.append({'capture_after_picker':list(image.shape)})
finally:
    phone.close()
(root/'logs/real-test.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps(report,ensure_ascii=True))
