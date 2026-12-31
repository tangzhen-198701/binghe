"""Read-only Simplified Chinese OCR. The platform backend is loaded on first recognition."""
import logging
import sys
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


class LocalOCR:
    """Shared frame mapping and read-only retries for local OCR engines."""

    error_type = RuntimeError

    def __init__(self):
        self.engine = None

    def close(self):
        self.engine = None

    def check_available(self):
        # Exercise recognition too: creating an engine alone is not a health check.
        self.read(np.full((32, 128, 3), 255, np.uint8), (0, 0, 128, 32), 1)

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
                logging.getLogger("ice").exception(f"{self.name} OCR 识别失败，第 %d/3 次，区域 %s", attempt + 1, box)
                self.close()
                if attempt == 2:
                    raise self.error_type(f"{self.name} 文字识别连续失败 3 次，任务已停止：{exc}；详情见 logs/errors.log") from exc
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


class WindowsOCR(LocalOCR):
    name = "Windows"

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


class MacOSOCR(LocalOCR):
    """One local Vision request per frame. Never reuse previous observations."""
    name = "macOS Vision"

    def recognize(self, region, *, positions=False, bounds=None):
        try:
            import objc
            import Vision
            from Foundation import NSData
        except ImportError as exc:
            raise self.error_type("macOS Vision 依赖缺失，请重新运行 start.command") from exc
        try:
            with objc.autorelease_pool():
                request = Vision.VNRecognizeTextRequest.alloc().init()
                request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
                request.setUsesLanguageCorrection_(False)
                if self.engine is None:
                    languages, error = request.supportedRecognitionLanguagesAndReturnError_(None)
                    if error or not languages or "zh-Hans" not in languages:
                        raise self.error_type("macOS Vision 简体中文识别不可用，请检查系统版本及语言支持")
                    self.engine = [lang for lang in ("zh-Hans", "en-US") if lang in languages]
                request.setRecognitionLanguages_(self.engine)
                success, image = cv2.imencode(".png", region)
                if not success:
                    raise self.error_type("macOS Vision 无法读取当前画面")
                data = NSData.dataWithBytes_length_(image.tobytes(), image.nbytes)
                handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, {})
                success, error = handler.performRequests_error_([request], None)
                if not success or error:
                    raise self.error_type(f"macOS Vision 识别失败，任务已停止：{error}")
                return self._lines(request.results() or (), region.shape, positions, bounds)
        except self.error_type:
            raise
        except Exception as exc:
            raise self.error_type(f"macOS Vision 识别异常，任务已停止：{exc}") from exc

    @staticmethod
    def _lines(rows, shape, positions, bounds):
        lines = []
        for row in rows:
            candidates = row.topCandidates_(1)
            if not candidates:
                continue
            text = unicodedata.normalize("NFKC", str(candidates[0].string())).replace(" ", "")
            if not text:
                continue
            if not positions:
                lines.append(text)
                continue
            # Vision uses a normalized lower-left origin. Map back to the
            # same top-left logical frame used by the Windows reader.
            (x, y), (w, h) = row.boundingBox()
            if not np.isfinite([x, y, w, h]).all():
                continue
            width, height = shape[1] / positions[0], shape[0] / positions[1]
            left, right = max(0, x) * width, min(1, x + w) * width
            top, bottom = max(0, 1 - y - h) * height, min(1, 1 - y) * height
            if right <= left or bottom <= top:
                continue
            lines.append((text, round((left + right) / 2), round((top + bottom) / 2)))
            if bounds is not None:
                bounds.append((int(left), int(top), round(right), round(bottom)))
        return lines if positions else "".join(lines)


SystemOCR = MacOSOCR if sys.platform == "darwin" else WindowsOCR
