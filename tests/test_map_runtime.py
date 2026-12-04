"""运行时编排的纯逻辑：选窗口、裁决档位、来源标记、状态行文案。

这些判断最容易出错（抓错窗口 = 抓到自己的浮层；档位写错 = 人按键却等 700ms），
而采集那半边在 CI 里跑不了（要屏幕录制权限），所以必须能脱离环境单测。
"""

import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from thistelles.map import runtime as rt  # noqa: E402


def win(pid=100, app="Xcode", title="t", x=0, y=0, w=1000, h=800, layer=0):
    return rt.WindowInfo(pid=pid, app=app, title=title, x=x, y=y,
                         width=w, height=h, layer=layer)


class PickingWindow(unittest.TestCase):
    SELF = 999

    def test_excludes_self(self):
        # 抓到自己 = 截到 Map 自己的浮层，必须排除
        got = rt.pick_window([win(pid=self.SELF, app="Thistelles")], self_pid=self.SELF)
        self.assertIsNone(got)

    def test_excludes_nonzero_layer(self):
        got = rt.pick_window(
            [win(app="Menubar", layer=1), win(app="Dock", layer=2)],
            self_pid=self.SELF,
        )
        self.assertIsNone(got)

    def test_excludes_tiny_windows(self):
        tiny = win(app="Toast", w=120, h=40)
        self.assertIsNone(rt.pick_window([tiny], self_pid=self.SELF))

    def test_zorder_first_wins_without_mouse(self):
        # 列表顺序 = z-order（前面在上）。不再按面积挑——那是 Clash Verge 事故的根因。
        front = win(app="Chrome", w=800, h=600)
        back = win(app="Clash", w=2400, h=1400)
        self.assertEqual(rt.pick_window([front, back], self_pid=self.SELF).app, "Chrome")

    def test_mouse_inside_beats_size(self):
        # 人指哪看哪：鼠标在小的那个窗口里，就抓它
        small = win(app="Preview", x=0, y=0, w=400, h=300)
        big = win(app="Xcode", x=500, y=0, w=2000, h=1400)
        got = rt.pick_window([small, big], self_pid=self.SELF, mouse=(100, 100))
        self.assertEqual(got.app, "Preview")

    def test_mouse_in_no_window_falls_back_to_zorder(self):
        front = win(app="Front", x=0, y=0, w=400, h=300)
        back = win(app="Back", x=500, y=0, w=2000, h=1400)
        got = rt.pick_window([front, back], self_pid=self.SELF, mouse=(10, 1300))
        self.assertEqual(got.app, "Front")

    def test_zorder_wins_when_mouse_hits_several(self):
        # 鼠标下有多个窗口时，取 z-order 最前的（列表靠前 = 视觉最上层），
        # 而不是面积最小的。后者会让「铺满屏的窗口」永远输给一个小浮窗。
        overlay = win(app="Overlay", x=0, y=0, w=2560, h=1400)
        behind = win(app="Preview", x=100, y=100, w=600, h=400)
        got = rt.pick_window([overlay, behind], self_pid=self.SELF, mouse=(200, 200))
        self.assertEqual(got.app, "Overlay")


class SourceMarking(unittest.TestCase):
    def test_all_four_combinations(self):
        self.assertEqual(rt.combine_source(True, True), "both")
        self.assertEqual(rt.combine_source(True, False), "vision")
        self.assertEqual(rt.combine_source(False, True), "ax")
        self.assertEqual(rt.combine_source(False, False), "none")


class StatusLine(unittest.TestCase):
    def test_success_line_has_the_three_numbers(self):
        got = rt.MapOutcome(ok=True, mode="full", source="vision+ax",
                            regions=4, text_rows=38, elapsed_ms=620).status_line()
        self.assertIn("4 区", got)
        self.assertIn("38 文本", got)
        self.assertIn("620ms", got)

    def test_source_is_visible(self):
        # 人靠这个判断「这个应用 AX 读不到」
        line = rt.MapOutcome(ok=True, mode="fast", source="vision",
                             regions=2, text_rows=5, elapsed_ms=90).status_line()
        self.assertIn("vision", line)

    def test_failure_line_says_the_reason(self):
        got = rt.failure_status(rt.REASON_NO_SCREEN_PERMISSION)
        self.assertFalse(got.ok)
        self.assertIn("屏幕录制权限", got.status_line())

    def test_three_failures_have_three_different_lines(self):
        lines = {
            rt.failure_status(r).status_line()
            for r in (
                rt.REASON_NO_SCREEN_PERMISSION,
                rt.REASON_NO_WINDOW,
                rt.REASON_EMPTY,
            )
        }
        self.assertEqual(len(lines), 3)

    def test_failure_never_claims_success_numbers(self):
        line = rt.failure_status(rt.REASON_NO_WINDOW).status_line()
        self.assertNotIn("区", line)


class ScreenBounds(unittest.TestCase):
    """窗口有一部分在屏幕外时，截图必然缺一截——必须让人知道。

    实测三种真实情况：
    - Finder 右边界 2770 > 屏幕 2560（超出右侧 210px）
    - Clash Verge 左边界 -15（超出左侧）
    - Proxyman 右边界 2562（超出 2px）
    """

    SCREEN_W, SCREEN_H = 2560, 1440

    def test_fully_visible(self):
        from thistelles.map.capture import clipped_ratio

        w = win(x=0, y=30, w=2560, h=1349)
        self.assertAlmostEqual(clipped_ratio(w, self.SCREEN_W, self.SCREEN_H), 1.0, places=3)

    def test_overflowing_right(self):
        from thistelles.map.capture import clipped_ratio

        w = win(x=1347, y=583, w=1423, h=540)  # 右=2770
        ratio = clipped_ratio(w, self.SCREEN_W, self.SCREEN_H)
        self.assertLess(ratio, 1.0)
        self.assertGreater(ratio, 0.8)  # 只缺右侧一条

    def test_overflowing_left(self):
        from thistelles.map.capture import clipped_ratio

        w = win(x=-15, y=403, w=1490, h=873)
        ratio = clipped_ratio(w, self.SCREEN_W, self.SCREEN_H)
        self.assertLess(ratio, 1.0)

    def test_overflowing_by_two_pixels(self):
        from thistelles.map.capture import clipped_ratio

        w = win(x=2, y=30, w=2560, h=1349)  # 右=2562
        ratio = clipped_ratio(w, self.SCREEN_W, self.SCREEN_H)
        self.assertLess(ratio, 0.9999, "2px 超出也应被识别")

    def test_entirely_offscreen(self):
        from thistelles.map.capture import clipped_ratio

        w = win(x=3000, y=100, w=400, h=300)
        self.assertEqual(clipped_ratio(w, self.SCREEN_W, self.SCREEN_H), 0.0)

    def test_status_line_reports_partial(self):
        # 缺一截必须在状态行里说出来
        partial = rt.MapOutcome(ok=True, mode="full", source="vision",
                                regions=3, text_rows=10, elapsed_ms=400,
                                visible_ratio=0.87)
        self.assertIn("仅屏幕内 87%", partial.status_line())

    def test_status_line_quiet_when_full(self):
        full = rt.MapOutcome(ok=True, mode="full", source="vision",
                             regions=3, text_rows=10, elapsed_ms=400,
                             visible_ratio=1.0)
        self.assertNotIn("仅屏幕内", full.status_line())


class OcclusionReasoning(unittest.TestCase):
    """被挡住的窗口不能靠「全屏抓 + 裁剪」。

    实测：屏幕上排在前面的窗口会把后面的挡到 100%，那时全屏截图拿到的是
    遮挡者的画面——这才是「截不全」的真正原因（比超出屏幕更常见）。

    修法是首选 `SCContentFilter(desktopIndependentWindow:)`，只抓那个窗口
    的图层。这条测试锁住「优先走独立窗口、失败才退回全屏裁剪」的顺序。
    """

    def test_prefers_independent_then_falls_back(self):
        from thistelles.map import capture

        calls = []

        def fake_indep(window, content, timeout):
            calls.append("independent")
            return None  # 模拟不可用

        def fake_shareable():
            calls.append("shareable")
            return None  # 让退路也走不下去

        orig_i, orig_s = capture._grab_independent, capture._shareable_sync
        capture._grab_independent = fake_indep
        capture._shareable_sync = fake_shareable
        try:
            out = capture.grab_window(win(w=500, h=400))
        finally:
            capture._grab_independent, capture._shareable_sync = orig_i, orig_s
        self.assertIsNone(out)
        # 先拿 content（无内容就无从匹配窗口），再尝试独立窗口模式
        self.assertEqual(calls[0], "shareable")

    def test_independent_result_is_marked_complete(self):
        from thistelles.map import capture

        orig_s = capture._shareable_sync
        capture._shareable_sync = lambda: object()
        try:
            got = capture._grab_independent(win(w=500, h=400), None, 1.0)
        finally:
            capture._shareable_sync = orig_s
        # content 是假对象，匹配不到窗口 → 返回 None，不该抛
        self.assertIsNone(got)


if __name__ == "__main__":
    unittest.main()
