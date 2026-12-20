import tempfile
import unittest

from device import *


class TestVision(unittest.TestCase):
    def test_digits(self):
        with tempfile.TemporaryDirectory() as d:
            v = Vision(d)
            for i in range(10):
                im = np.zeros((32, 25, 3), np.uint8)
                cv2.putText(im, str(i), (2, 25), 0, 1, (255, 255, 255), 2)
                v.save(str(i), im)
            pair = np.hstack([v.load("5"), v.load("0")])
            self.assertEqual(v.number(pair, [0, 0, 50, 32]), 50)
            self.assertTrue(match(pair, pair))
            self.assertFalse(match(pair, 255 - pair))
            with self.assertRaises(ValueError):
                v.number(pair * 0, [0, 0, 50, 32])
