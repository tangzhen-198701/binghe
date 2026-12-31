from pathlib import Path
import sys
import unittest
sys.path[:0] = [str(Path(__file__).resolve().parents[2]/p) for p in ("apps/desktop","packages/core")]
from learning_center.lab import batch, summarize, validate_reply
from gui_agent.validation import examples


class LabTests(unittest.TestCase):
    def test_damaged_or_nonfinite_curve_is_ignored(self):
        from learning_center.lab import read_metrics
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "metrics.json"
            for value in ('{', 'null', '{"best_epoch":1,"macro_f1":0,"val_accuracy":NaN}',
                          '{"best_epoch":1,"macro_f1":0,"val_accuracy":0,"history":[{}]}'):
                path.write_text(value, encoding="utf8")
                self.assertIsNone(read_metrics(path))
            path.write_text('{"best_epoch":1,"macro_f1":0,"val_accuracy":0}', encoding="utf8")
            self.assertEqual(read_metrics(path)["best_epoch"], 1)

    def test_risk_frames_stay_in_parent(self):
        cases = list(examples())
        payload = batch(cases)
        self.assertEqual(len(payload),28)
        self.assertEqual(len(cases),37)
        fake = [[c.scene, .99, c.scene, .99] for c in cases if c.crop]
        report = validate_reply(cases, fake)
        self.assertEqual(summarize(report), (28,28,28,28,9))
        fake[0][-1] = .6
        self.assertEqual(validate_reply(cases, fake)[0]["decision"], "abstain")
        for data in ([], fake + fake, [[1]*4]*28, [["city",.5,"pay",.99]]*28,
                     [["city",.5,"city",float("nan")]]*28):
            with self.assertRaises(ValueError):
                validate_reply(cases,data)
