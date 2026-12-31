"""Read-only Simplified Chinese OCR. WinRT is loaded on first recognition."""
import logging
import time
import unicodedata

import cv2
import numpy as np


def text_pixels(frame, box):
    """Map both edges from template coordinates into this frame's native pixels."""
    x,y,w,h = box
    native = getattr(frame,"source_pixels",getattr(frame,"native",None))
    if native is None:
        return frame[y:y+h,x:x+w]
    sx = native.shape[1] / frame.shape[1]
    sy = native.shape[0] / frame.shape[0]
    return native[round(y*sy):round((y+h)*sy),round(x*sx):round((x+w)*sx)]


class WindowsOCR:
    """Use the local WinRT API, not a PowerShell stdin/stdout worker."""

    error_type = RuntimeError

    def __init__(self):
        self.engine = None

    def close(self):
        self.engine = None

    @classmethod
    def _create_engine(cls):
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine

        # Use the configured Simplified Chinese engine regardless of the system locale.
        language = Language("zh-Hans")
        if not OcrEngine.is_language_supported(language):
            raise cls.error_type("Windows 简体中文文字识别不可用，请在 Windows 语言设置中安装中文 OCR 语言包")
        engine = OcrEngine.try_create_from_language(language)
        if engine is None:
            raise cls.error_type("Windows 简体中文文字识别引擎初始化失败，请检查中文 OCR 语言包")
        return engine

    def check_available(self):
        # Exercise recognition too: creating an engine alone is not a health check.
        self.read(np.full((32, 128, 3), 255, np.uint8), (0, 0, 128, 32), 1)

    def recognize(self, region, *, positions=False, bounds=None):
        try:
            from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
            from winrt.windows.storage.streams import Buffer

            if self.engine is None:
                self.engine = self._create_engine()
        except ImportError as exc:
            raise self.error_type("Windows 文字识别依赖缺失或无法加载，请关闭助手后运行 pnpm run setup") from exc
        pixels = cv2.cvtColor(region, cv2.COLOR_GRAY2BGRA if region.ndim == 2 else cv2.COLOR_BGR2BGRA)
        buffer = Buffer(pixels.nbytes)
        buffer.length = pixels.nbytes
        memoryview(buffer).cast("B")[:] = pixels.tobytes()
        height, width = pixels.shape[:2]
        bitmap = SoftwareBitmap.create_copy_from_buffer(buffer, BitmapPixelFormat.BGRA8, width, height)
        try:
            result = self.engine.recognize_async(bitmap).get()
            if positions:
                sx,sy = positions
                lines = []
                for line in result.lines:
                    words = list(line.words)
                    if not words:
                        continue
                    boxes = [word.bounding_rect for word in words]
                    x = min(b.x for b in boxes)
                    y = min(b.y for b in boxes)
                    right = max(b.x+b.width for b in boxes)
                    bottom = max(b.y+b.height for b in boxes)
                    text = unicodedata.normalize("NFKC", "".join(w.text for w in words)).replace(" ", "")
                    lines.append((text, round((x+right)/(2*sx)), round((y+bottom)/(2*sy))))
                    if bounds is not None:
                        bounds.append((int(x/sx), int(y/sy), round(right/sx), round(bottom/sy)))
                return lines
            return "".join(word.text for line in result.lines for word in line.words)
        finally:
            bitmap.close()

    def labels(self, frame, *, bounds=None):
        pixels = getattr(frame,"native",None)
        if pixels is None:
            pixels = cv2.resize(frame,None,fx=2,fy=2)
        options = {} if bounds is None else {"bounds": bounds}
        return self._recognize(pixels, frame.shape, positions=(pixels.shape[1]/frame.shape[1],
                                                               pixels.shape[0]/frame.shape[0]), **options)

    def _recognize(self, region, box, **options):
        """Retry OCR on the same pixels only. Never repeat an input action."""
        for attempt in range(3):
            try:
                return self.recognize(region, **options)
            except OSError as exc:
                logging.getLogger("ice").exception("Windows OCR 识别失败，第 %d/3 次，区域 %s", attempt + 1, box)
                self.close()
                if attempt == 2:
                    raise self.error_type(f"Windows 文字识别连续失败 3 次，任务已停止：{exc}；详情见 logs/errors.log") from exc
                time.sleep(.3)

    def read(self, frame, box, scale=3, threshold=None):
        x, y, w, h = box
        if (frame is None or frame.ndim not in (2, 3) or scale <= 0 or
                min(x, y) < 0 or min(w, h) <= 0 or
                x + w > frame.shape[1] or y + h > frame.shape[0]):
            raise self.error_type("文字识别区域无效或超出截图范围，请核对游戏窗口尺寸")
        # Scale only the requested patch, directly from the native capture.
        pixels = text_pixels(frame,box)
        size = (round(w*scale),round(h*scale))
        region = cv2.resize(pixels,size,interpolation=cv2.INTER_CUBIC)
        if threshold is not None:
            gray = region if region.ndim == 2 else cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
            region = cv2.threshold(gray, threshold, 255, cv2.THRESH_BINARY)[1]
            if threshold > 140:
                region = 255 - region
        value = self._recognize(region, box)
        if not value and threshold is None and getattr(frame,"native",None) is not None:
            # Keep the retry on this exact frame. Isolate thin strokes when colour OCR is blank.
            gray = region if region.ndim == 2 else cv2.cvtColor(region,cv2.COLOR_BGR2GRAY)
            _,binary = cv2.threshold(gray,0,255,cv2.THRESH_BINARY | cv2.THRESH_OTSU)
            value = self._recognize(binary if binary.mean() >= 127 else 255-binary, box)
        return unicodedata.normalize("NFKC", value).replace(" ", "")
