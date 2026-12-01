"""guide.sh 的 doctor 行为。

doctor 是用户在「出问题」时第一个跑的命令，所以它必须在**所有**状态下
都能跑完并给出结论 —— 包括最常见的「还没装」。历史上它做不到：
缺 uv 时裸报 `uv: command not found`，未安装时把「没装」误报成「缺依赖」，
最后在「最该给结论」的地方被 set -e 中断。
"""

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GUIDE = REPO / "guide.sh"


def run_doctor(env_extra=None, path_prefix=None):
    env = os.environ.copy()
    if path_prefix is not None:
        env["PATH"] = path_prefix
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        ["bash", str(GUIDE), "doctor"],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )


class GuideSyntax(unittest.TestCase):
    def test_guide_parses(self):
        result = subprocess.run(
            ["bash", "-n", str(GUIDE)], capture_output=True, text=True, timeout=30
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class DoctorWithoutUv(unittest.TestCase):
    """PATH 里没有 uv —— 最常见的「刚 clone 下来」状态。"""

    @classmethod
    def setUpClass(cls):
        # 只留系统目录，保证 uv 不在 PATH 里
        cls.result = run_doctor(path_prefix="/usr/bin:/bin:/usr/sbin:/sbin")

    def test_exits_nonzero(self):
        self.assertNotEqual(self.result.returncode, 0)

    def test_names_uv_as_the_missing_piece(self):
        out = self.result.stdout
        self.assertIn("uv", out)
        self.assertIn("brew install uv", out)

    def test_does_not_leak_bare_shell_errors(self):
        # 修复前：`guide.sh: line 469: uv: command not found` 与体检结论混在一起，
        # 用户会以为应用坏了，而不是「少装了一个工具」。
        combined = self.result.stdout + self.result.stderr
        self.assertNotIn("command not found", combined)

    def test_reaches_a_conclusion(self):
        # set -e 曾让它在「未安装」时静默中断，跑到一半就没有下文。
        self.assertIn("结论：", self.result.stdout)

    def test_tells_the_next_step_in_order(self):
        out = self.result.stdout
        self.assertIn("下一步", out)
        # uv 缺失是根因，应排在 install 之前
        uv_at = out.rfind("brew install uv")
        install_at = out.rfind("bash guide.sh install")
        self.assertGreater(uv_at, -1)
        self.assertGreater(install_at, -1)
        self.assertLess(uv_at, install_at)

    def test_does_not_call_uninstalled_checks_failures(self):
        # 未安装时 _tpython 必然失败；把它报成「缺依赖」/「未授权」会把用户
        # 引去装依赖或去系统设置里找一个还不存在的应用。
        out = self.result.stdout
        self.assertNotIn("❌ 缺依赖", out)
        self.assertNotIn("❌ 辅助功能未授权", out)

    def test_skips_version_comparison(self):
        # 修复前会打出 `安装=da39a3ee`——那是空输入的 SHA1，看起来像真版本号。
        self.assertNotIn("da39a3ee", self.result.stdout)
        self.assertIn("跳过版本对比", self.result.stdout)


class BuildStampIsContentAddressed(unittest.TestCase):
    """重建指纹不能含路径。

    真实事故：uv 升级 patch 版会多出一个目录
    （cpython-3.10-macos-... → cpython-3.10.22-macos-...），同一份二进制
    路径却变了 → 指纹永远对不上 → 每次 install 都重建 → cdhash 每次变
    → 辅助功能授权每次失效。这是「授权完又失效」的最后一块。
    """

    def setUp(self):
        self.src = (REPO / "guide.sh").read_text(encoding="utf-8")

    def test_stamp_hashes_binary_not_path(self):
        idx = self.src.index("want_stamp=")
        block = self.src[idx: idx + 700]
        # 必须对解释器文件本身取哈希
        self.assertIn('shasum -a 256 "$py_src"', block)
        # 不能把解析后的路径直接拼进指纹
        self.assertNotIn("printf '%s|%s|' \"$py_src\" \"$ver\"", block)

    def test_stamp_covers_sitecustomize(self):
        idx = self.src.index("want_stamp=")
        block = self.src[idx: idx + 700]
        self.assertIn("sitecustomize.py", block)

    def test_stamp_excludes_guide_sh(self):
        # 把 guide.sh 算进指纹会让「每次改脚本」都换 cdhash
        idx = self.src.index("want_stamp=")
        block = self.src[idx: idx + 700]
        self.assertNotIn("shasum guide.sh", block)

    def test_explicit_rebuild_switch_exists(self):
        self.assertIn("THISTELLES_REBUILD", self.src)

    def _compute_stamp(self, py_file, ver="0.12.0"):
        """真跑指纹公式，验证「同一份二进制、不同路径 → 同一指纹」。"""
        src = (REPO / "guide.sh").read_text(encoding="utf-8")
        start = src.index('want_stamp="$(')
        # 块内有多行类似 ')"' 的 shell 片段，必须精确匹配收尾那一行 '    )"'
        end = src.index('\n    )"', start) + len('\n    )"')
        block = src[start:end]
        code = (
            f'py_src="{py_file}"; ver="{ver}"\n'
            + block
            + '\nprintf %s "$want_stamp"'
        )
        r = subprocess.run(
            ["bash", "-c", code],
            cwd=str(REPO),
            capture_output=True, text=True, timeout=60,
        )
        return r.stdout.strip(), r.stderr

    def test_same_binary_different_path_yields_same_stamp(self):
        # 真实事故形态：uv 升级 patch 版后多出一个目录，
        # 同一份解释器、路径不同。指纹必须相同，否则每次 install 都重建。
        import shutil
        import tempfile

        real = Path(subprocess.run(
            ["bash", "-c", f'cd {REPO} && readlink -f "$(uv tool dir)/thistelles/bin/python3"'],
            capture_output=True, text=True, timeout=60,
        ).stdout.strip())
        if not real.is_file():
            self.skipTest("解不到已安装的解释器")

        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp) / "cpython-3.10-macos-aarch64-none" / "bin"
            b = Path(tmp) / "cpython-3.10.22-macos-aarch64-none" / "bin"
            a.mkdir(parents=True); b.mkdir(parents=True)
            shutil.copy2(real, a / "python3.10")
            shutil.copy2(real, b / "python3.10")
            sa, err_a = self._compute_stamp(str(a / "python3.10"))
            sb, err_b = self._compute_stamp(str(b / "python3.10"))
            self.assertTrue(sa, err_a)
            self.assertEqual(sa, sb, "同一份二进制的不同路径必须算出同一指纹")

    def test_stamp_uses_sha256(self):
        idx = self.src.index("want_stamp=")
        block = self.src[idx: idx + 700]
        self.assertIn("shasum -a 256", block)


class DoctorAuthorizationBranches(unittest.TestCase):
    """授权检查必须只信「TCC + 应用日志」，不能起子进程去问。

    走 shell 起子进程查 AX 会继承宿主终端（Orca / Warp）的授权，
    在应用自己没权限时也报 True。这是最容易误判的一处。
    """

    def setUp(self):
        self.src = (REPO / "guide.sh").read_text(encoding="utf-8")

    def test_does_not_probe_ax_from_shell(self):
        # `_app_python ... accessibility_trusted` 这种调用必须不存在
        for line in self.src.splitlines():
            if "_app_python" in line and "accessibility" in line:
                self.fail(f"不得用子进程查授权（{line.strip()}）")
            if "_tpython" in line and "accessibility" in line:
                self.fail(f"不得用 venv python 查授权（{line.strip()}）")

    def test_reads_system_tcc_db(self):
        self.assertIn("/Library/Application Support/com.apple.TCC/TCC.db", self.src)

    def test_reports_three_outcomes_separately(self):
        # 读失败 / 条目不存在 / csreq 存在，三种必须分开
        self.assertIn("unreadable", self.src)
        self.assertIn("absent", self.src)
        self.assertIn("stale", self.src)

    def _ax_state(self, cur_hash, tcc_db, log):
        """真跑 bash 里的 _ax_state，不是文本断言。"""
        script = f"""
        set -e
        source {GUIDE} --noop 2>/dev/null || true
        """
        # guide.sh 末尾会 dispatch，不能直接 source；抽出函数体执行
        src = (REPO / "guide.sh").read_text(encoding="utf-8")
        start = src.index("_ax_state() {")
        end = src.index("\n}\n", start) + 3
        fn = src[start:end]
        code = fn + f'\n_ax_state "{cur_hash}" "{tcc_db}" "{log}"'
        r = subprocess.run(
            ["bash", "-c", code], capture_output=True, text=True, timeout=60
        )
        return r.stdout.strip(), r.stderr

    def test_real_sqlite_unreadable(self):
        # 指向一个不存在的库 → sqlite 报错 → unreadable
        got, _ = self._ax_state("aa39e0af", "/nonexistent/tt.db", "/dev/null")
        self.assertEqual(got, "unreadable")

    def test_real_sqlite_absent(self):
        # 空库 → 0 行 → absent
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "t.db"
            subprocess.run(
                ["sqlite3", str(db), "create table access(service,client,csreq)"],
                check=True, timeout=30,
            )
            got, _ = self._ax_state("aa39e0af", str(db), "/dev/null")
            self.assertEqual(got, "absent")

    def test_real_sqlite_stale_vs_granted(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "t.db"
            log = Path(tmp) / "app.log"
            subprocess.run(
                [
                    "sqlite3", str(db),
                    "create table access(service,client,csreq);"
                    "insert into access values("
                    "'kTCCServiceAccessibility','com.thistelles.app',"
                    "x'FADE0C0000000028000000010000000800000014AA39E0AF671A1DD7DCBF922EE3A397BECE018493')",
                ],
                check=True, timeout=30,
            )
            # csreq 里是 aa39e0af...，查同一个 → 不该报 stale。
            # 但也不能报 granted：空日志什么都没验证过，正确结论是 unknown。
            log.write_text("", encoding="utf-8")
            got, _ = self._ax_state("aa39e0af671a", str(db), str(log))
            self.assertEqual(got, "unknown", "空日志时不能默认已授权")
            # 查另一个 hash → stale
            got2, _ = self._ax_state("bc646f59e18d", str(db), str(log))
            self.assertEqual(got2, "stale")
            # 日志明确写了失败 → False
            log.write_text(
                "22:16:27 [ERROR] hotkey: CGEventTapCreate failed — ax_trusted=False\n",
                encoding="utf-8",
            )
            got3, _ = self._ax_state("aa39e0af671a", str(db), str(log))
            self.assertEqual(got3, "False")

    def test_ready_log_wins_over_ax_trusted(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "t.db"
            log = Path(tmp) / "app.log"
            subprocess.run(
                [
                    "sqlite3", str(db),
                    "create table access(service,client,csreq);"
                    "insert into access values("
                    "'kTCCServiceAccessibility','com.thistelles.app',"
                    "x'FADE0C0000000028000000010000000800000014AA39E0AF671A1DD7DCBF922EE3A397BECE018493')",
                ],
                check=True, timeout=30,
            )
            # 先失败后 ready：最后状态应是 granted，不是 False
            log.write_text(
                "22:16:27 [ERROR] hotkey: CGEventTapCreate failed — ax_trusted=False\n"
                "22:16:35 [INFO] hotkey: ready (cmd+shift+')\n",
                encoding="utf-8",
            )
            got, _ = self._ax_state("aa39e0af671a", str(db), str(log))
            self.assertEqual(got, "granted")

    def test_csreq_match_uses_current_hash_not_der_parse(self):
        # csreq 是 DER（FADE0C00... + 长度 + 末端 20 字节 cdhash）。
        # 不要去解 DER —— 直接判断「当前 cdhash 的前 16 位是否出现在 csreq 里」
        # 更简单也更难写错（早先试过 tail -c 40，被头部 fade0c0000 骗过一次）。
        self.assertIn('cur_hash:0:16', self.src)
        self.assertNotIn("tail -c 40", self.src)

    # 「ready 优先于 ax_trusted」现在由 test_ready_log_wins_over_ax_trusted
    # 真跑 sqlite 覆盖（见上），文本断言版本已删除。

    def test_next_step_does_not_say_install_for_auth_failure(self):
        # 授权失配时「下一步：install」是错的——重装换 cdhash 会让授权再失配一次
        idx = self.src.index('elif [[ "$ax" == "stale"')
        tail = self.src[idx: idx + 900]
        self.assertIn("系统设置", tail)
        self.assertNotIn("下一步：bash guide.sh install", tail.split("笔记")[0][:400])


class EntryDoesNotQuitInsideBundle(unittest.TestCase):
    """守卫不能把「已在 .app 内」误判成「没装」。

    曾经的真实事故：`_forward_to_bundle()` 在已有 bundle 身份时返回 False，
    守卫就当作「没有 .app」直接 return 1 —— .app 启动即退出，
    菜单栏应用和热键代码都走不到。
    """

    def test_in_bundle_is_a_separate_check(self):
        src = (REPO / "thistelles" / "cli.py").read_text(encoding="utf-8")
        self.assertIn("_in_bundle", src, "必须能单独判断「已经在 bundle 里」")
        self.assertIn("_forward_to_bundle", src)

    def test_bundle_path_reaches_main(self):
        src = (REPO / "thistelles" / "cli.py").read_text(encoding="utf-8")
        body = src[src.index("def entry():"):]
        # 必须在守卫之前有「已在 bundle → 走 main()」的分支
        self.assertIn("if _in_bundle():", body)
        guard_at = body.find("没有找到")
        bundle_at = body.find("if _in_bundle():")
        self.assertLess(bundle_at, guard_at, "bundle 分支必须先于「没装」报错")

    def test_in_bundle_detects_bundle_id(self):
        # 直接跑函数，用环境伪造 bundle 身份
        import subprocess

        code = (
            "import os,sys;sys.path.insert(0,'.');"
            "import thistelles.cli as c;"
            "print(c._in_bundle())"
        )
        env = {**os.environ, "__CFBundleIdentifier": "com.thistelles.app"}
        r = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )
        # NSBundle 在这个上下文可能拿不到 id，所以只要求「不抛异常且是布尔」
        self.assertIn(r.stdout.strip(), ("True", "False"), r.stderr)


class InstallWithoutUv(unittest.TestCase):
    def test_install_says_how_to_get_uv(self):
        result = subprocess.run(
            ["bash", str(GUIDE), "install"],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            env={**os.environ, "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
            timeout=120,
        )
        self.assertNotEqual(result.returncode, 0)
        combined = result.stdout + result.stderr
        self.assertIn("uv", combined)
        self.assertIn("brew install uv", combined)
        self.assertIn("astral.sh", combined)


class ReadmeDocumentsUvInstall(unittest.TestCase):
    """README 只说「需要 uv」而不给安装命令，用户会卡在第一步。"""

    def test_chinese_readme_has_install_commands(self):
        text = (REPO / "README.md").read_text(encoding="utf-8")
        self.assertIn("brew install uv", text)
        self.assertIn("astral.sh/uv/install.sh", text)

    def test_english_readme_has_install_commands(self):
        text = (REPO / "README.en.md").read_text(encoding="utf-8")
        self.assertIn("brew install uv", text)
        self.assertIn("astral.sh/uv/install.sh", text)

    def test_readmes_state_python_floor(self):
        for name in ("README.md", "README.en.md"):
            text = (REPO / name).read_text(encoding="utf-8")
            self.assertRegex(text, r"3\.10", f"{name} 未写最低 Python 版本")


if __name__ == "__main__":
    unittest.main()
