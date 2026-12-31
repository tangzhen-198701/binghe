import sys
import os
import atexit
import faulthandler
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / p) for p in ('packages/core', 'packages/device', 'apps/desktop')]
from infrastructure.diagnostics import configure
logger = configure(root / 'logs')
fault_log = (root / 'logs/native-crash.log').open('a', encoding='utf8')
faulthandler.enable(file=fault_log)
if sys.stdout is None:
    sys.stdout = fault_log
if sys.stderr is None:
    sys.stderr = fault_log
logger.info('启动桌面应用 pid=%s python=%s', os.getpid(), sys.version)
atexit.register(lambda: logger.info('进程正常清理 pid=%s', os.getpid()))
import runpy
try:
    runpy.run_path(str(root / 'apps/desktop/app.py'), run_name='__main__')
except BaseException:
    logger.exception('桌面主入口退出')
    raise
