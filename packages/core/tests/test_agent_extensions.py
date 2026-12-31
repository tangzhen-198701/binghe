"""Only synthetic configuration and model responses. No model or device needed."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from gui_agent.extensions import (
    Correction, Experience, ModelView, Sample, Suggestion, parse_suggestion,
)
from gui_agent.settings import Settings, load_settings, strict_json


def encode(value):
    return json.dumps(value).encode()


class AgentSettingsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "agent.json"

    def load(self, data):
        self.path.write_bytes(data)
        return load_settings(self.path)

    def test_missing_stays_off_and_file_is_never_created(self):
        self.assertEqual(load_settings(self.path), Settings())
        self.assertFalse(Settings().enabled)
        self.assertEqual(Settings().mode, "shadow")
        self.assertFalse(self.path.exists())

    def test_tightened_permissions_and_budgets(self):
        config = dict(version=1, enabled=True, mode="replay", allowed_goals=[],
                      allowed_skills=["queue.read"], max_inputs=0,
                      max_samples_per_check=2, max_replans=0, deadline_ms=1)
        self.assertEqual(self.load(encode(config)), Settings(
            enabled=True, mode="replay", allowed_goals=(), allowed_skills=("queue.read",),
            max_inputs=0, max_samples_per_check=2, max_replans=0, deadline_ms=1))
        for mode in ("shadow", "simulator", "replay"):
            self.assertEqual(self.load(encode(dict(version=1, enabled=True, mode=mode))),
                             Settings(enabled=True, mode=mode))

    def test_reject_bad_schema_and_unsupported_capabilities(self):
        base = dict(version=1, enabled=False, mode="shadow")
        for data in (b"{}", b"null", b"[]", b'{"enabled":true,"version":1}',
                     b'{"enabled":true,"mode":"shadow"}', b'{"version":1,"mode":"simulator"}',
                     encode(base) + b" " * 16384):
            with self.subTest(data=data[:48]), self.assertRaises(ValueError):
                self.load(data)
        for override in ({"version": True}, {"version": 1.0}, {"version": 2},
                         {"enabled": 0}, {"enabled": "false"}, {"mode": "authorized_test"},
                         {"mode": []}, {"environment": "browser"}, {"allow_click": True},
                         {"allowed_skills": "queue.read"}, {"allowed_skills": [{}]},
                         {"allowed_skills": ["queue.read", "queue.read"]},
                         {"allowed_goals": ["queue.pay"]}, {"models": False},
                         {"models": {"scene": 0}}, {"models": {"remote": False}},
                         {"models": {"vlm": True}}, {"models": {"detector": True}},
                         {"training": True}, {"collection": True}, {"memory": True},
                         {"teaching": True}, {"training": 0}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.load(encode(base | override))

    def test_python_api_cannot_bypass_limits(self):
        for field, values in {
            "enabled": [0, 1, "yes"], "mode": ["browser", None],
            "allowed_skills": [[], ("pay",), (None,), ("queue.read",) * 2],
            "allowed_goals": ["queue.inspect", ("unknown",)],
            "max_inputs": [-1, 5, True], "max_replans": [-1, 3, 1.0],
            "max_samples_per_check": [1, 5, "2"], "deadline_ms": [0, 30001, False],
        }.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    Settings(**{field: value})

    def test_json_rejects_ambiguous_or_excessive_input(self):
        for data in (b'{"v":{"a":1,"a":2}}', b'{"a":1,"\\u0061":2}',
                     b"NaN", b"Infinity", b"-Infinity", b"1e9999", b"{}{}",
                     b'"\\ud800"', b"\xff", b"[" * 20 + b"]" * 20,
                     b"[" * 2000 + b"]" * 2000, "{}", None):
            with self.subTest(data=str(data)[:48]), self.assertRaises(ValueError):
                strict_json(data)
        self.assertEqual(strict_json(b'{"value":[true,null,1.25]}'),
                         {"value": [True, None, 1.25]})


class AgentExtensionsTest(unittest.TestCase):
    def setUp(self):
        self.view = ModelView("req-18", ("notice",), (("notice.close", "tap", "notice.x"),),
                              ("title", "body", "cross"))
        self.answer = dict(request_id="req-18", skill_id="notice.close", action="tap",
                           control_id="notice.x", evidence_ids=["title", "cross"])

    def test_only_the_requested_suggestion_or_abstention(self):
        answer = parse_suggestion(encode(self.answer), self.view)
        self.assertEqual(answer, Suggestion("req-18", "notice.close", "tap", "notice.x",
                                           ("title", "cross")))
        self.assertFalse(hasattr(answer, "point"))
        self.assertFalse(hasattr(answer, "ref"))
        abstain = {"request_id": "req-18", "action": "abstain"}
        self.assertIsNone(parse_suggestion(encode(abstain), self.view))
        with self.assertRaises(ValueError):
            parse_suggestion(encode(abstain), replace(self.view, request_id="req-19"))

    def test_model_view_cannot_include_raw_content_or_unreviewed_actions(self):
        class LabelWithMetadata(str):
            text = "raw OCR"

        for override in ({"safe_tokens": ("account=alice",)}, {"safe_tokens": ["notice"]},
                         {"request_id": "https://example.invalid"}, {"evidence_ids": ("秘密",)},
                         {"options": (("drawer.open", "tap", "notice.x"),)},
                         {"options": (("payment", "tap", "ok"),)},
                         {"options": (("notice.close", "exec", "notice.x"),)},
                         {"options": (("notice.close", "tap", LabelWithMetadata("notice.x")),)},
                         {"options": (("notice.close", "tap", (20, 30)),)}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                replace(self.view, **override)

    def test_all_fields_must_belong_to_one_current_option(self):
        view = replace(self.view, options=(*self.view.options, ("drawer.open", "tap", "drawer.expand")))
        for change in ({"control_id": "drawer.expand"}, {"evidence_ids": ["arrow"]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                parse_suggestion(encode(self.answer | change), view)

    def test_reject_forged_or_overbroad_suggestions(self):
        invalid = [{"request_id": "old"}, {"action": "abstain"}, {"action": "exec"},
                   {"evidence_ids": []}, {"evidence_ids": ["unknown"]}, {"evidence_ids": "title"},
                   {"evidence_ids": ["title"] * 2}, {"evidence_ids": [{}]}, {"point": [10, 5]},
                   {"script": "pass"}, {"control_id": ["notice.x"]}, {"control_id": "drawer.expand"},
                   {"skill_id": "drawer.open", "control_id": "drawer.expand"}]
        for override in invalid:
            with self.subTest(override=override), self.assertRaises(ValueError):
                parse_suggestion(encode(self.answer | override), self.view)
        valid = encode(self.answer)
        for data in (b"{}", b"null", valid.replace(b'"tap"', b'"tap","action":"tap"'),
                     valid + b" " * 2048, valid + valid, b"```json" + valid + b"```",
                     encode([self.answer]), valid.replace(b'"tap"', b"NaN")):
            with self.subTest(data=data[:40]), self.assertRaises(ValueError):
                parse_suggestion(data, self.view)

    def test_samples_accept_only_opaque_redacted_references(self):
        sample = Sample("grant-1", "episode-1", "step-1", ("before-id", "after-id"),
                        "mask-2", "label-1")
        for override in ({"grant_id": ""}, {"mask_rev": ""}, {"redacted_refs": ()},
                         {"redacted_refs": ("../account/file.png",)},
                         {"redacted_refs": (b"screenshot",)}, {"redacted_refs": ["frame"]}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                replace(sample, **override)

    def test_direct_suggestion_construction_stays_within_reviewed_vocabulary(self):
        suggestion = Suggestion("req-18", "queue.read", "observe", None, ("count",))
        for override in ({"request_id": ""}, {"action": "tap"}, {"skill_id": "buy"},
                         {"control_id": "notice.x"}, {"evidence_ids": ()},
                         {"evidence_ids": ["count"]}, {"evidence_ids": ("聊天正文",)},
                         {"evidence_ids": ("count", "count")}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                replace(suggestion, **override)

    def test_teaching_needs_distinct_redacted_before_and_after_refs(self):
        sample = Sample("grant-1", "episode-1", "step-1", ("before", "after"),
                        "mask-2", "label-1")
        original = parse_suggestion(encode(self.answer), self.view)
        correction = Correction(sample, original, None, "unsafe", "handoff", "review-1")
        replace(correction, selected_control_id="drawer.expand", reason_code="wrong_control",
                expected_condition_id="drawer", original=None)
        for refs in (("same", "same"), ("before",), ("one", "two", "three")):
            with self.subTest(refs=refs), self.assertRaises(ValueError):
                replace(correction, sample=replace(sample, redacted_refs=refs))
        for override in ({"sample": "raw.png"}, {"original": self.answer},
                         {"reason_code": "客户账号"}, {"expected_condition_id": "pay"},
                         {"selected_control_id": "payment"}, {"selected_control_id": (10, 20)},
                         {"review_rev": None}, {"review_rev": "C:/private"}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                replace(correction, **override)

    def test_memory_needs_revisioned_scoped_and_reviewed_experience(self):
        record = Experience("grant-1", "evidence-1", "queue.inspect", "map",
                            "drawer.open", "drawer.expand", "verified", "ui-1", "rules-1")
        replace(record, scene="drawer", skill_id="queue.read", control_id=None, verdict="forbidden")
        for override in ({"grant_id": ""}, {"evidence_id": b"raw"}, {"ui_rev": "../path"},
                         {"task_key": "change.account"}, {"scene": "联系我"},
                         {"skill_id": "pay"}, {"control_id": "drawer.collapse"},
                         {"verdict": "pending"}, {"rules_rev": None}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                replace(record, **override)
