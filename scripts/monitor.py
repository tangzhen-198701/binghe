import argparse
import time
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'packages/core'))
from infrastructure.diagnostics import diagnose

parser=argparse.ArgumentParser()
parser.add_argument('--once',action='store_true')
args=parser.parse_args()
root=Path(__file__).resolve().parents[1]
positions={}
print('监控本地错误日志，Ctrl+C 停止',flush=True)
try:
    while True:
        for name in ('errors.log','launcher.log'):
            path=root/'logs'/name
            if not path.exists(): continue
            size=path.stat().st_size
            position=positions.get(name,0)
            if size<position: position=0
            with path.open('rb') as stream:
                stream.seek(position)
                text=stream.read().decode('utf8',errors='replace')
                positions[name]=stream.tell()
            if text and any(key in text for key in ('ERROR','CRITICAL','Traceback','exit=1','Error:')):
                result=name+'\n'+text+'\n诊断：'+diagnose(text)
                print(result,flush=True)
                with (root/'logs/diagnosis.log').open('a',encoding='utf8') as output:
                    output.write(result+'\n')
        if args.once: break
        time.sleep(1)
except KeyboardInterrupt:
    pass
