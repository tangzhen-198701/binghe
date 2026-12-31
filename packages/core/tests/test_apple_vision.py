"""Exercise the Vision bridge with synthetic pixels on every build host."""
import sys
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

import numpy as np

from infrastructure.ocr import MacOSOCR, SystemOCR, WindowsOCR


class AppleVisionTests(unittest.TestCase):
    def setUp(self):
        self.ocr = MacOSOCR()
        self.frame = np.zeros((80, 160, 3), np.uint8)
        vision = Mock()
        self.request = vision.VNRecognizeTextRequest.alloc().init()
        self.languages = self.request.supportedRecognitionLanguagesAndReturnError_
        self.languages.return_value = (["zh-Hans", "en-US"], None)
        self.handler = vision.VNImageRequestHandler.alloc().initWithData_options_.return_value
        self.handler.performRequests_error_.return_value = (True, None)
        self.row = Mock()
        self.row.boundingBox.return_value = ((.25, .625), (.5, .25))
        self.row.topCandidates_.return_value = [Mock()]
        self.row.topCandidates_.return_value[0].string.return_value = "出 征 ２／３"
        self.request.results.return_value = [self.row]
        modules = {"Vision": vision, "Foundation": Mock(), "objc": Mock(autorelease_pool=nullcontext)}
        mocks = patch.dict(sys.modules, modules)
        mocks.start()
        self.addCleanup(mocks.stop)

    def test_system_backend_and_top_left_coordinates(self):
        self.assertIs(SystemOCR, MacOSOCR if sys.platform == "darwin" else WindowsOCR)
        bounds = []
        self.assertEqual(self.ocr.labels(self.frame, bounds=bounds), [("出征2/3", 80, 20)])
        self.assertEqual(bounds, [(40, 10, 120, 30)])
        self.request.setRecognitionLanguages_.assert_called_with(["zh-Hans", "en-US"])
        self.request.setUsesLanguageCorrection_.assert_called_with(False)
        self.assertEqual(self.ocr.read(self.frame, (0, 0, 100, 50), threshold=175), "出征2/3")

    def test_unavailable_chinese_or_failed_request_stops(self):
        self.languages.return_value = (["en-US"], None)
        with self.assertRaisesRegex(RuntimeError, "简体中文"):
            self.ocr.check_available()
        self.handler.performRequests_error_.assert_not_called()
        self.languages.return_value = (["zh-Hans"], None)
        self.handler.performRequests_error_.return_value = (False, "failure")
        with self.assertRaisesRegex(RuntimeError, "Vision"):
            self.ocr.check_available()
        self.request.results.assert_not_called()

    def test_invalid_boxes_or_blank_candidates_do_not_produce_targets(self):
        self.row.boundingBox.return_value = ((2, .2), (.5, .5))
        self.assertEqual(self.ocr.labels(self.frame), [])
        self.row.topCandidates_.return_value = []
        self.assertEqual(self.ocr.read(self.frame, (0, 0, 80, 50)), "")

    def test_missing_bridge(self):
        with patch.dict(sys.modules, {"Vision": None}):
            with self.assertRaisesRegex(RuntimeError, "start.command"):
                self.ocr.check_available()
