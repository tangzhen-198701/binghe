import logging
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from infrastructure.diagnostics import configure, diagnose

class DiagnosticsTest(unittest.TestCase):
    def test_traceback(self):
        logger=logging.getLogger('ice')
        old=list(logger.handlers)
        logger.handlers=[]
        hooks=(sys.excepthook,threading.excepthook)
        try:
            with tempfile.TemporaryDirectory() as directory:
                try:
                    logger=configure(directory)
                    try: raise ValueError('test failure')
                    except ValueError: logger.exception('test')
                    for handler in logger.handlers: handler.flush()
                    text=(Path(directory)/'errors.log').read_text(encoding='utf8')
                    self.assertIn('Traceback',text)
                    self.assertIn('ValueError: test failure',text)
                finally:
                    for handler in logger.handlers: handler.close()
        finally:
            logger.handlers=old
            sys.excepthook,threading.excepthook=hooks
        self.assertIn('pnpm install',diagnose('ModuleNotFoundError'))
        self.assertIn('流程',diagnose('完成凭据'))
        self.assertIn('堆栈',diagnose('unknown'))

    def test_ocr_hints(self):
        self.assertIn('重新启动', diagnose('文字识别服务中断，任务已停止'))
        self.assertIn('pnpm run setup', diagnose('Windows 文字识别依赖缺失'))
        self.assertIn('光学字符识别', diagnose('请安装中文 OCR 语言包'))
        self.assertIn('原始异常', diagnose('Windows 文字识别连续失败 3 次'))
