import unittest
from unittest.mock import Mock, patch
from game_packs.sgbh.tasks.city.building_memory import labels, on_city


class BuildingTest(unittest.TestCase):
    def test_current(self):
        self.assertEqual(labels("火炉等级10→11\n厨房8级\n伐木场Lv.9\n猎人小屋等级12"),
                         {"火炉":10,"厨房":8,"伐木厂":9,"猎人小屋":12})

    def test_reject(self):
        self.assertFalse(labels("需要火炉10级\n厨房升级到9级\n火炉8级\n火炉9级"))

    @patch("game_packs.sgbh.tasks.city.building_memory.remember")
    def test_record(self, save):
        reader = Mock()
        reader.labels.return_value = [("厨房8级",220,320),("火炉10级",230,397)]
        reader.read.side_effect = ["厨房8级","火炉11级"]
        log = Mock()
        on_city(reader,Mock(shape=(846,476,3)),log)
        save.assert_called_once_with({"厨房":8},"进城",log)
