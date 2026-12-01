import unittest

from thistelles import motion


class GenerationTest(unittest.TestCase):
    def test_next_generation_increments(self):
        self.assertEqual(motion.next_generation(0), 1)
        self.assertEqual(motion.next_generation(7), 8)


class CompletionTest(unittest.TestCase):
    def test_current_action_settles(self):
        # 世代替没被顶掉、状态也对：可以收尾
        self.assertTrue(motion.completion_may_settle(3, 3, action_open=True, open_now=True))
        self.assertTrue(motion.completion_may_settle(3, 3, action_open=False, open_now=False))

    def test_old_generation_does_not_settle(self):
        # 旧世代的完成不许收尾，哪怕状态看起来对
        self.assertFalse(motion.completion_may_settle(1, 2, action_open=True, open_now=True))
        self.assertFalse(motion.completion_may_settle(1, 2, action_open=False, open_now=False))

    def test_hide_completion_does_not_order_out_after_reopen(self):
        # 消失的完成：期间又被打开，不许 orderOut
        self.assertFalse(motion.completion_may_settle(2, 2, action_open=False, open_now=True))

    def test_show_completion_does_not_leave_alpha_one_when_closed(self):
        # 出现的完成：已经关上，不许把 alpha 留在 1
        self.assertFalse(motion.completion_may_settle(2, 2, action_open=True, open_now=False))


class DurationTest(unittest.TestCase):
    def test_durations_under_300ms_and_exit_shorter(self):
        for show, hide in (
            (motion.PANEL_SHOW, motion.PANEL_HIDE),
            (motion.WAVE_SHOW, motion.WAVE_HIDE),
        ):
            self.assertLess(show, 0.3)
            self.assertLess(hide, show)

    def test_control_points_are_ease_out(self):
        self.assertEqual(motion.CONTROL_POINTS, (0.23, 1.0, 0.32, 1.0))

    def test_slide_is_eight_points(self):
        self.assertEqual(motion.SLIDE, 8.0)


if __name__ == "__main__":
    unittest.main()
