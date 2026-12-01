import threading
import time
import unittest
from unittest import mock

from thistelles import inserter as ins


class InserterTest(unittest.TestCase):
    def setUp(self):
        self.clipboard = {}
        self.paste_calls = []

        patchers = [
            mock.patch.object(ins, "get_clipboard", side_effect=lambda: self.clipboard.get("v")),
            mock.patch.object(ins, "set_clipboard", side_effect=lambda t: self.clipboard.__setitem__("v", t)),
            mock.patch.object(
                ins, "paste_at_cursor", side_effect=lambda: self.paste_calls.append(1) or True
            ),
            # 权限状态是平台相关的环境依赖，测试中显式注入而非依赖宿主机
            mock.patch.object(ins, "accessibility_trusted", return_value=True),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)

    def _run(self, mode):
        return ins.deliver("hello", mode, 1)

    def test_clipboard_mode_never_pastes(self):
        pasted, eff = self._run("clipboard")
        self.assertFalse(self.paste_calls)
        self.assertEqual((pasted, eff), (False, "clipboard"))
        self.assertEqual(self.clipboard["v"], "hello")

    def test_paste_mode_pastes_and_restores(self):
        self.clipboard["v"] = "previous"
        ins._RESTORE_DELAY_S = 0.05
        try:
            pasted, eff = self._run("paste")
        finally:
            restore_delay = ins._RESTORE_DELAY_S
        self.assertTrue(pasted)
        self.assertEqual(eff, "paste")
        self.assertEqual(len(self.paste_calls), 1)
        self.assertEqual(self.clipboard["v"], "hello")
        deadline = time.time() + 2
        while time.time() < deadline and self.clipboard["v"] != "previous":
            time.sleep(0.02)
        self.assertEqual(self.clipboard["v"], "previous")

    def test_both_mode_keeps_text_in_clipboard(self):
        pasted, eff = self._run("both")
        self.assertTrue(pasted)
        self.assertEqual(eff, "both")
        self.assertEqual(len(self.paste_calls), 1)
        self.assertEqual(self.clipboard["v"], "hello")

    def test_no_accessibility_falls_back_to_clipboard_only(self):
        with mock.patch.object(ins, "accessibility_trusted", return_value=False):
            pasted, eff = self._run("paste")
        self.assertEqual((pasted, eff), (False, "clipboard"))
        self.assertFalse(self.paste_calls)

    def test_empty_prev_clipboard_restore_is_noop(self):
        ins._RESTORE_DELAY_S = 0.05
        self._run("paste")  # clipboard was empty before; nothing to restore
        time.sleep(0.2)
        self.assertEqual(self.clipboard["v"], "hello")

    def test_restore_leaves_newer_clipboard_alone(self):
        # 等待期间剪贴板被别人换掉了：醒来时该留下新内容，而不是写回 previous。
        self.clipboard["v"] = "previous"
        old_delay = ins._RESTORE_DELAY_S
        ins._RESTORE_DELAY_S = 0.05
        try:
            pasted, eff = self._run("paste")
            self.assertEqual((pasted, eff), (True, "paste"))
            self.clipboard["v"] = "user typed something else"
            time.sleep(0.2)
        finally:
            ins._RESTORE_DELAY_S = old_delay
        self.assertEqual(self.clipboard["v"], "user typed something else")

    def test_second_paste_supersedes_first_restore(self):
        # 连续两次粘贴：第一次的写回线程必须放弃，最终留下第二次的 prev
        # （也就是第一次贴出的句子），不能被第一次线程换回更早的内容。
        self.clipboard["v"] = "zero"
        old_delay = ins._RESTORE_DELAY_S
        ins._RESTORE_DELAY_S = 0.05
        try:
            ins.deliver("one", "paste", 1)
            ins.deliver("two", "paste", 1)
            time.sleep(0.3)
        finally:
            ins._RESTORE_DELAY_S = old_delay
        self.assertEqual(self.clipboard["v"], "one")

    def test_failed_paste_puts_previous_clipboard_back_immediately(self):
        # 粘贴事件没发出去：文字没到光标处，剪贴板里也不该留着它。
        # 写回必须是同步的——0.6 秒线程是给「粘贴成功后还原」用的，
        # 这里根本没人会来消费这次粘贴，等于把上一份永久弄丢。
        writes = []

        def record(text):
            writes.append(text)
            self.clipboard["v"] = text
            return True

        self.clipboard["v"] = "previous"
        with mock.patch.object(ins, "set_clipboard", side_effect=record), \
             mock.patch.object(ins, "paste_at_cursor", return_value=False):
            pasted, eff = self._run("paste")
        # reverted 才是真话：文字没到光标处，剪贴板也写回了，两头落空。
        self.assertEqual((pasted, eff), (False, "reverted"))
        # 返回前就已经写完：hello 写进去，previous 立刻写回
        self.assertEqual(writes, ["hello", "previous"])
        self.assertEqual(self.clipboard["v"], "previous")

    def test_failed_paste_with_empty_previous_clipboard_writes_once(self):
        # 上一份是空的：没有什么可写回的，也不要多此一举。
        # 此时新文本还在剪贴板上，仍然算送达——不是 reverted。
        writes = []
        with mock.patch.object(
            ins, "set_clipboard", side_effect=lambda t: writes.append(t) or True
        ), mock.patch.object(ins, "paste_at_cursor", return_value=False):
            pasted, eff = self._run("paste")
        self.assertEqual((pasted, eff), (False, "clipboard"))
        self.assertEqual(writes, ["hello"])

    def test_both_mode_failure_keeps_text_for_manual_paste(self):
        # 'both' 本来就要把文字留在剪贴板里，粘贴失败也一样。
        self.clipboard["v"] = "previous"
        with mock.patch.object(ins, "paste_at_cursor", return_value=False):
            pasted, eff = self._run("both")
        self.assertEqual((pasted, eff), (False, "both"))
        self.assertEqual(self.clipboard["v"], "hello")


class LandedTest(unittest.TestCase):
    """landed() 是「这句话到底送没送到」的唯一判据，调用方据此记账/通知。

    它不碰 AppKit，可以纯值测试。
    """

    def test_delivered_modes_report_landed(self):
        for eff in ("clipboard", "paste", "both"):
            self.assertTrue(ins.landed(eff), f"{eff} 应算送达")

    def test_reverted_is_not_landed(self):
        # 粘贴没发出去、剪贴板也写回了：这句话哪儿都不在。
        self.assertFalse(ins.landed("reverted"))

    def test_unknown_mode_is_not_landed(self):
        # 保守：认不出的结果不能当作已送达去记账。
        self.assertFalse(ins.landed(""))
        self.assertFalse(ins.landed("something-else"))


if __name__ == "__main__":
    unittest.main()
