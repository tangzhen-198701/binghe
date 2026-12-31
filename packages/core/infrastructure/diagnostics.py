import json
import logging
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path


def configure(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger('ice')
    if not logger.handlers:
        handler = RotatingFileHandler(directory / 'errors.log', maxBytes=2_000_000,
                                      backupCount=5, encoding='utf8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(threadName)s %(message)s'))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    def exception(cls, error, tb):
        logger.critical('未捕获异常', exc_info=(cls, error, tb))
        sys.__excepthook__(cls, error, tb)
    sys.excepthook = exception
    threading.excepthook = lambda args: exception(args.exc_type, args.exc_value, args.exc_traceback)
    return logger


def diagnose(message):
    rules = [
        ('文字识别服务中断', '旧版 OCR 子进程未返回结果，请完全退出助手并重新启动，确保加载本机 WinRT 识别代码'),
        ('文字识别依赖', '关闭助手后运行 pnpm run setup，使用项目 .venv 启动'),
        ('中文 OCR 语言包', '在 Windows 语言设置中安装简体中文的光学字符识别组件'),
        ('Windows 文字识别连续失败', '查看 logs/errors.log 中的 Windows OCR 原始异常，停止任务后重启助手，不要重复出征'),
        ('ModuleNotFoundError', '依赖或工作区链接缺失，运行 pnpm install 和 pnpm run setup'),
        ('JSONDecodeError', '配置 JSON 格式错误，保留原文件后修复 profiles/tasks.json'),
        ('完成凭据', '任务流程尚未录入完整，检查出征步骤和完成标记'),
        ('PermissionError', '文件或窗口权限受限，检查占用及程序权限'),
        ('前台', '游戏窗口需要置于前台'),
        ('模板', '检查当前窗口尺寸和已采集模板'),
    ]
    return next((hint for key, hint in rules if key in message), '查看完整异常堆栈定位，勿仅依据 pnpm 退出码判断')
