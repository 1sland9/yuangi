#!/usr/bin/env python3
"""元气打卡 —— 核心算法单元测试（unittest，零额外依赖）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "vendor"))

import app  # noqa: E402


class TestRecommendBreakfast(unittest.TestCase):
    """推荐引擎：标签匹配 + 补足。"""

    def test_constipation_gets_fiber(self):
        names = [b["name"] for b in app.recommend_breakfast(["便秘"])]
        self.assertIn("水果/燕麦", names)

    def test_stomach_gets_mild(self):
        names = [b["name"] for b in app.recommend_breakfast(["胃敏感"])]
        self.assertIn("粥/稀饭", names)
        self.assertIn("面条/粉", names)

    def test_normal_recommended_first(self):
        r = app.recommend_breakfast(["正常"])
        # 返回全部 7 个类别，推荐的排前面并标记 recommended
        self.assertEqual(len(r), 7)
        self.assertTrue(r[0]["recommended"])
        self.assertIn("正常", r[0]["tags"])
        self.assertTrue(any(not b["recommended"] for b in r))

    def test_empty_returns_normal(self):
        r = app.recommend_breakfast([])
        self.assertTrue(len(r) >= 1)


class TestDayScore(unittest.TestCase):
    """健康分计算：早餐40 + 喝水30 + 夜宵克制30。"""

    def test_full_score_100(self):
        breakfast = {"detail": "燕麦粥"}
        snack = {"detail": "克制成功"}
        self.assertEqual(app.day_score_simple(breakfast, 8, snack, 8), 100)

    def test_skip_breakfast_and_no_snack_scores_0(self):
        breakfast = {"detail": "今天不吃了"}
        # 早餐跳过 0 + 喝水 0 + 夜宵未记录 0
        self.assertEqual(app.day_score_simple(breakfast, 0, None, 8), 0)

    def test_snack_skipped_scores_30(self):
        # 明确记录「克制成功」才加夜宵分
        snack = {"detail": "克制成功"}
        self.assertEqual(app.day_score_simple(None, 0, snack, 8), 30)

    def test_eat_snack_loses_30(self):
        breakfast = {"detail": "燕麦粥"}
        snack = {"detail": "吃了夜宵"}
        self.assertEqual(app.day_score_simple(breakfast, 8, snack, 8), 70)

    def test_water_not_enough(self):
        breakfast = {"detail": "燕麦粥"}
        snack = {"detail": "克制成功"}
        self.assertEqual(app.day_score_simple(breakfast, 5, snack, 8), 70)


class TestReminder(unittest.TestCase):
    """提醒模块：窗口判断（可注入 hour）。"""

    def test_breakfast_in_window(self):
        r = app.reminders({"schedule": "normal"}, hour=8)
        self.assertTrue(any("早餐" in x for x in r))

    def test_breakfast_off_window(self):
        r = app.reminders({"schedule": "normal"}, hour=14)
        self.assertFalse(any("早餐" in x for x in r))

    def test_snack_in_window(self):
        r = app.reminders({"schedule": "normal"}, hour=23)
        self.assertTrue(any("夜宵" in x for x in r))

    def test_snack_off_window(self):
        r = app.reminders({"schedule": "normal"}, hour=15)
        self.assertFalse(any("夜宵" in x for x in r))

    def test_early_schedule_breakfast(self):
        r = app.reminders({"schedule": "early"}, hour=6)
        self.assertTrue(any("早餐" in x for x in r))

    def test_no_profile_defaults(self):
        r = app.reminders(None, hour=8)
        self.assertTrue(any("早餐" in x for x in r))


if __name__ == "__main__":
    unittest.main(verbosity=2)
