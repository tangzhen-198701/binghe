from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts.devtools.check_recognition import Score, compare


class RecognitionTest(TestCase):
    def test_exact_boundary_and_independent_lower_bound(self):
        self.assertFalse(Score(0,0,0,0,0).passes())
        self.assertTrue(Score(50,1,100,2,0).passes())
        self.assertFalse(Score(49,1,100,2,0).passes())
        self.assertFalse(Score(50,1,99,2,0).passes())
        self.assertFalse(Score(500,1,900,0,1).passes())
        self.assertFalse(Score(148,0,148,0,0).passes(True))
        self.assertTrue(Score(149,0,149,0,0).passes(True))
        self.assertFalse(Score(162,1,815,1,0).passes(True))
        self.assertFalse(Score(235,1,815,1,0).passes(True))
        self.assertTrue(Score(236,1,815,1,0).passes(True))

    def test_frozen_labels_ignore_result_flags_and_multiple_errors_count_as_one_screen(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        labels,results = directory/"labels.csv",directory/"results.csv"
        header = "截图编号,相对路径,检查项,抽样单元,人工标注,实际读数,结果\n"
        first = "a,a.png,装备,1,头盔,,正确\na,a.png,强化值,1,12,13,正确\n"
        second = "b,b.png,强化值,1,15,15,正确\n"
        labels.write_text(header+first+second,encoding="utf-8")
        results.write_text(header+first.replace(",12,",",13,")+second,encoding="utf-8")
        self.assertEqual(compare(labels,results)[0],Score(2,1,3,1,1))
        with self.assertRaises(ValueError):
            compare(labels,results,independent=True)
        for data in (first, first+second+second, first+second.replace("b.png","a.png")):
            results.write_text(header+data,encoding="utf-8")
            with self.assertRaises(ValueError):
                compare(labels,results)
