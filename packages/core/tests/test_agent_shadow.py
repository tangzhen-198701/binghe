"""Shadow responses can be compared offline, never sent to an input device."""
import json
import unittest

from gui_agent.contracts import FrameRef
from gui_agent.extensions import ModelView
from gui_agent.shadow import ShadowRequest


class ShadowRequestTest(unittest.TestCase):
    def setUp(self):
        self.ref = FrameRef("offline", 7)
        self.view = ModelView("req_7", ("notice",), (("notice.close", "tap", "notice.x"),),
                              ("title", "cross"))
        self.data = json.dumps({"request_id": "req_7", "action": "tap", "skill_id": "notice.close",
                                "control_id": "notice.x", "evidence_ids": ["cross"]}).encode()

    def test_once_only_and_no_coordinates(self):
        request = ShadowRequest(self.view, self.ref, deadline=5.)
        suggestion = request.consume(self.data, current=self.ref, now=4.)
        self.assertEqual(suggestion.skill_id, "notice.close")
        self.assertFalse(hasattr(suggestion, "point"))
        self.assertIsNone(request.consume(self.data, current=self.ref, now=4.))

    def test_timeout_stale_frame_and_invalid_reply_never_revive(self):
        for response, frame, now in ((None, self.ref, 3.), (self.data, self.ref, 5.),
                                     (self.data, self.ref, float("nan")),
                                     (self.data, FrameRef("offline", 8), 3.),
                                     (self.data, FrameRef("offline", 7, 1), 3.),
                                     (b"invalid", self.ref, 3.),
                                     (self.data.replace(b"notice.x", b"drawer.expand"), self.ref, 3.)):
            with self.subTest(now=now, frame=frame):
                request = ShadowRequest(self.view, self.ref, deadline=5.)
                self.assertIsNone(request.consume(response, current=frame, now=now))
                self.assertIsNone(request.consume(self.data, current=self.ref, now=4.))
