"""模式区分：人与 AI 要的不是同一件东西。

早先把它俩当成「快 / 全」两档，是设计错误。它们要的产物根本不同：
- human：图（框选、贴图），不读文字
- ai   ：结构（整窗 + DSL），要文字
"""

import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles.map import runtime as rt  # noqa: E402


class ModeResolution(unittest.TestCase):
    def test_ai_invocation_gets_ai_mode(self):
        self.assertEqual(rt.resolve_mode("human", invoked_by="ai"), rt.MODE_AI)

    def test_human_follows_config(self):
        self.assertEqual(rt.resolve_mode("ai", invoked_by="human"), rt.MODE_AI)
        self.assertEqual(rt.resolve_mode("human", invoked_by="human"), rt.MODE_HUMAN)

    def test_invalid_config_falls_back_to_human(self):
        # 人按键是最常见的入口，配置写错不能让他掉进 AI 模式等 700ms
        self.assertEqual(rt.resolve_mode("bogus", invoked_by="human"), rt.MODE_HUMAN)

    def test_only_two_modes(self):
        self.assertEqual(set(rt.MODES), {rt.MODE_HUMAN, rt.MODE_AI})


class VisionByMode(unittest.TestCase):
    """human 模式不跑 OCR——这是两种模式在成本上的具体差别。"""

    def test_human_skips_ocr(self):
        self.assertEqual(rt.vision_level_for(rt.MODE_HUMAN), "skip")

    def test_ai_reads_text(self):
        self.assertIn(rt.vision_level_for(rt.MODE_AI), ("fast", "full"))

    def test_ai_respects_configured_level(self):
        self.assertEqual(rt.vision_level_for(rt.MODE_AI, "full"), "full")
        self.assertEqual(rt.vision_level_for(rt.MODE_AI, "fast"), "fast")

    def test_invalid_level_becomes_full(self):
        # AI 模式宁可慢也要读全，因为它的消费者是模型不是人
        self.assertEqual(rt.vision_level_for(rt.MODE_AI, "bogus"), "full")


class StatusByMode(unittest.TestCase):
    def test_human_status_does_not_claim_text(self):
        out = rt.MapOutcome(ok=True, mode=rt.MODE_HUMAN, source="image",
                            regions=0, text_rows=0, elapsed_ms=40)
        line = out.status_line()
        self.assertNotIn("文本", line)

    def test_ai_status_reports_regions_and_text(self):
        out = rt.MapOutcome(ok=True, mode=rt.MODE_AI, source="both",
                            regions=4, text_rows=19, elapsed_ms=430)
        line = out.status_line()
        self.assertIn("4 区", line)
        self.assertIn("19 文本", line)


class WindowSelectionByZOrder(unittest.TestCase):
    """窗口列表的顺序就是 z-order，必须用它，不能用面积。

    实测事故：开着 Clash Verge 时去截 Chrome，因为 Clash Verge 面积更大，
    结果截到的是后台的它。用户得先把 Clash Verge 最小化才能截对。
    """

    SELF = 999

    def test_first_in_list_wins_not_largest(self):
        # 列表顺序 = 前面在上。小的那个才是前台。
        front_small = rt.WindowInfo(pid=1, app="Chrome", title="t",
                                    x=0, y=0, width=800, height=600)
        back_large = rt.WindowInfo(pid=2, app="Clash", title="c",
                                   x=0, y=0, width=2400, height=1400)
        got = rt.pick_window([front_small, back_large], self_pid=self.SELF)
        self.assertEqual(got.app, "Chrome")

    def test_offscreen_windows_are_skipped(self):
        hidden = rt.WindowInfo(pid=1, app="Hidden", title="h",
                               x=0, y=0, width=2000, height=1000, is_on_screen=False)
        visible = rt.WindowInfo(pid=2, app="Visible", title="v",
                                x=0, y=0, width=900, height=700, is_on_screen=True)
        got = rt.pick_window([hidden, visible], self_pid=self.SELF)
        self.assertEqual(got.app, "Visible")

    def test_mouse_still_wins_over_zorder(self):
        # 人指哪看哪，即使它不是 z 轴最上
        front = rt.WindowInfo(pid=1, app="Front", title="f",
                              x=0, y=0, width=2400, height=1400)
        pointed = rt.WindowInfo(pid=2, app="Pointed", title="p",
                                x=2500, y=1200, width=400, height=200)
        got = rt.pick_window([front, pointed], self_pid=self.SELF, mouse=(2600, 1300))
        self.assertEqual(got.app, "Pointed")


if __name__ == "__main__":
    unittest.main()
