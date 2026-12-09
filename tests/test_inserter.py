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
                ins, "paste_at_cursor", side_effect=lambda pid=0: self.paste_calls.append(pid) or True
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

    def _clipboard_changes_after_first_read(self, value):
        # 第一次读（deliver 开头取 prev）：返回当时的内容；
        # 第二次读（sleep 之后）：剪贴板已被别人换成 value。
        state = {"n": 0}

        def read():
            state["n"] += 1
            if state["n"] >= 2:
                self.clipboard["v"] = value
            return self.clipboard.get("v")

        return mock.patch.object(ins, "get_clipboard", side_effect=read)

    def test_paste_superseded_when_clipboard_changed_during_wait(self):
        # 等待期间剪贴板被换掉：此刻 Cmd+V 贴的是那份新内容，
        # 收手不粘、不写回，留下别人放上的字符串，如实回报 superseded。
        self.clipboard["v"] = "previous"
        with self._clipboard_changes_after_first_read("somebody else"):
            pasted, eff = self._run("paste")
        self.assertEqual((pasted, eff), (False, "superseded"))
        self.assertEqual(self.paste_calls, [], "被换掉就不能粘贴")
        self.assertEqual(self.clipboard["v"], "somebody else", "不能写回 prev")

    def test_both_superseded_does_not_paste_or_touch_clipboard(self):
        self.clipboard["v"] = "previous"
        with self._clipboard_changes_after_first_read("somebody else"):
            pasted, eff = self._run("both")
        self.assertEqual((pasted, eff), (False, "superseded"))
        self.assertEqual(self.paste_calls, [], "被换掉就不能粘贴")
        self.assertEqual(self.clipboard["v"], "somebody else", "不能写回 prev")

    def test_none_clipboard_read_is_not_superseded(self):
        # pbpaste 读失败（None）不是「被换掉」：照旧去粘贴。
        old_delay = ins._RESTORE_DELAY_S
        ins._RESTORE_DELAY_S = 0.05
        try:
            with mock.patch.object(ins, "get_clipboard", return_value=None):
                pasted, eff = self._run("paste")
        finally:
            ins._RESTORE_DELAY_S = old_delay
        self.assertEqual((pasted, eff), (True, "paste"))
        self.assertEqual(len(self.paste_calls), 1)


class PasteTargetTest(unittest.TestCase):
    """按键要发给记下的那个 pid，而不是「谁在前台谁收到」。

    不碰真实 Quartz：这里替换的是模块里的符号（inserter 在导入时绑定）。
    宿主机的 venv 没有 pyobjc 时这些符号根本不存在，所以一律 create=True。
    """

    HID = "HID-TAP-SENTINEL"

    def setUp(self):
        self.posts = []
        self.targeted = []
        self.post_to_pid = mock.Mock(side_effect=lambda pid, ev: self.targeted.append(pid))

        patchers = [
            mock.patch.object(ins, "_QUARTZ_OK", True, create=True),
            mock.patch.object(
                ins, "CGEventCreateKeyboardEvent",
                side_effect=lambda *a: object(), create=True,
            ),
            mock.patch.object(ins, "CGEventSetFlags", side_effect=lambda *a: None, create=True),
            mock.patch.object(
                ins, "kCGEventFlagMaskCommand", 1 << 20, create=True
            ),
            mock.patch.object(
                ins, "CGEventPost",
                side_effect=lambda tap, ev: self.posts.append(tap), create=True,
            ),
            mock.patch.object(ins, "CGEventPostToPid", self.post_to_pid, create=True),
            mock.patch.object(ins, "kCGHIDEventTap", self.HID, create=True),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)

    def test_pid_posts_only_to_that_pid(self):
        self.assertTrue(ins.paste_at_cursor(42))
        # 按下 + 抬起都定向到 42，一次 HID 都不能有——HID 会打进新前台。
        self.assertEqual(self.targeted, [42, 42])
        self.assertEqual(self.posts, [])
        for call in self.post_to_pid.call_args_list:
            self.assertEqual(call.args[0], 42)

    def test_zero_pid_posts_to_hid(self):
        self.assertTrue(ins.paste_at_cursor(0))
        self.assertEqual(self.posts, [self.HID, self.HID])
        self.assertEqual(self.targeted, [])
        self.post_to_pid.assert_not_called()

    def test_default_argument_is_global_hid(self):
        self.assertTrue(ins.paste_at_cursor())
        self.assertEqual(self.posts, [self.HID, self.HID])
        self.post_to_pid.assert_not_called()

    def test_missing_symbol_falls_back_to_hid(self):
        # 老系统没有 CGEventPostToPid：保持原来的全局投递。
        with mock.patch.object(ins, "CGEventPostToPid", None):
            self.assertTrue(ins.paste_at_cursor(42))
        self.assertEqual(self.posts, [self.HID, self.HID])

    def test_post_to_pid_error_never_reroutes_to_hid(self):
        # 定向投递失败 ≠ 改成全局投递：那会把按键打进别的应用。
        self.post_to_pid.side_effect = RuntimeError("pid gone")
        self.assertFalse(ins.paste_at_cursor(42))
        self.assertEqual(self.posts, [])

    def test_deliver_forwards_pid_in_paste_mode(self):
        calls = []
        with mock.patch.object(ins, "accessibility_trusted", return_value=True), \
             mock.patch.object(ins, "get_clipboard", return_value=None), \
             mock.patch.object(ins, "set_clipboard", return_value=True), \
             mock.patch.object(
                 ins, "paste_at_cursor",
                 side_effect=lambda pid=0: calls.append(pid) or True,
             ):
            pasted, eff = ins.deliver("hello", "paste", 1, pid=42)
        self.assertEqual((pasted, eff), (True, "paste"))
        self.assertEqual(calls, [42])

    def test_deliver_clipboard_mode_never_pastes_with_pid(self):
        calls = []
        with mock.patch.object(ins, "accessibility_trusted", return_value=True), \
             mock.patch.object(ins, "get_clipboard", return_value=None), \
             mock.patch.object(ins, "set_clipboard", return_value=True), \
             mock.patch.object(
                 ins, "paste_at_cursor",
                 side_effect=lambda pid=0: calls.append(pid) or True,
             ):
            pasted, eff = ins.deliver("hello", "clipboard", 1, pid=42)
        self.assertEqual((pasted, eff), (False, "clipboard"))
        self.assertEqual(calls, [])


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

    def test_superseded_is_not_landed(self):
        # 等待期间剪贴板被换掉、我们收手没粘：这句话没到光标处。
        self.assertFalse(ins.landed("superseded"))

    def test_unknown_mode_is_not_landed(self):
        # 保守：认不出的结果不能当作已送达去记账。
        self.assertFalse(ins.landed(""))
        self.assertFalse(ins.landed("something-else"))


class RichDeliverTest(unittest.TestCase):
    """带图投递：`deliver_rich` 的三条出口。

    这条链上的真实事故：`commit_palette_rich` 把 (bundle id, 应用名)
    当成 pid 去 `int()`，抛 ValueError 后被 except 吞掉，粘贴一次都没发。
    所以这里锁住「pid 原样传给 paste_at_cursor」，以及无权限时只说真话。
    """

    def _run(self, trusted=True, pasted=True, writes_ok=True, pid=7):
        calls = []
        writes = []
        with mock.patch.object(
            ins, "set_rich_clipboard",
            side_effect=lambda text, rtfd, pngs=None: writes.append((text, rtfd, pngs)) or writes_ok,
        ), mock.patch.object(ins, "accessibility_trusted", return_value=trusted), \
             mock.patch.object(
                 ins, "paste_at_cursor",
                 side_effect=lambda p=0: calls.append(p) or pasted,
             ):
            ok = ins.deliver_rich("说明", b"rtfd\x00data", [b"\x89PNG"], 0, pid)
        return ok, calls, writes

    def test_pastes_with_given_pid(self):
        ok, calls, writes = self._run()
        self.assertTrue(ok)
        self.assertEqual(calls, [7], "pid 必须原样传到粘贴事件")
        self.assertEqual(writes[0][0], "说明")
        self.assertEqual(writes[0][1], b"rtfd\x00data")

    def test_without_accessibility_writes_clipboard_but_says_not_pasted(self):
        ok, calls, writes = self._run(trusted=False)
        self.assertFalse(ok, "没粘上就不能谎称已插入")
        self.assertEqual(calls, [])
        self.assertTrue(writes, "图必须留在剪贴板，人还能手动 ⌘V")

    def test_clipboard_failure_does_not_paste(self):
        ok, calls, _writes = self._run(writes_ok=False)
        self.assertFalse(ok)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
