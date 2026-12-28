import faulthandler
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from device import cv2
faulthandler.enable()
phone=None
for line in sys.stdin:
    try:
        request=json.loads(line)
        command=request['command']
        if command=='connect':
            if phone is not None:
                raise RuntimeError("窗口已连接")
            if request.get('mode') == 'yingyongbao':
                from yingyongbao import YingYongBaoWindow
                phone=YingYongBaoWindow()
            elif request.get('mode','desktop') == 'desktop':
                from browser import BrowserWindow
                phone=BrowserWindow()
            else:
                raise ValueError("未知的窗口模式")
            value=phone.dev.serial
        elif command=='screen':
            if not cv2.imencode('.png',phone.screen())[1].tofile(request['path']) is None:
                raise RuntimeError('截图写入失败')
            value=True
        elif command=='click' and hasattr(phone, 'click'):
            phone.click(request['x'],request['y'])
            value=True
        else:
            raise ValueError(command)
        result={'value':value}
    except Exception as error:
        import traceback
        traceback.print_exc(file=sys.stderr)
        result={'error':str(error)}
    print('ICE_RPC '+json.dumps(result,ensure_ascii=True),flush=True)
if hasattr(phone, 'close'):
    phone.close()
