"""由 .app 的 PYTHONPATH 加载，只在 Launch Services 直接启动时进入菜单栏应用。

辅助功能授权记的是包内主程序的 cdhash。主程序必须是真正调用事件监听的
那个 Mach-O；若外面包一层 shell 再 exec，系统设置里的勾选对不上进程。
"""

import os
import sys

_BUNDLE_BIN = "/Thistelles.app/Contents/MacOS/PythonRuntime"


def should_launch(orig_argv, base_executable, launched) -> bool:
    if launched == "1":
        return False
    argv = [a for a in (orig_argv or []) if isinstance(a, str)]
    base = base_executable or ""
    in_bundle = base.endswith(_BUNDLE_BIN) or (argv and argv[0].endswith(_BUNDLE_BIN))
    # 带参数是安装脚本在借用这个解释器（python -、python -c、python script）。
    return bool(in_bundle and len(argv) <= 1)


def launch() -> None:
    if not should_launch(
        getattr(sys, "orig_argv", None),
        getattr(sys, "_base_executable", ""),
        os.environ.get("THISTELLES_LAUNCHED"),
    ):
        return
    os.environ["THISTELLES_LAUNCHED"] = "1"
    try:
        from thistelles.cli import entry

        entry()
    except SystemExit as exc:
        os._exit(exc.code if isinstance(exc.code, int) else 0)
    except Exception:
        import traceback

        try:
            path = os.path.expanduser("~/.voice-input/bundle-launch.log")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                traceback.print_exc(file=fh)
        except Exception:
            pass
        os._exit(1)
    os._exit(0)


if __name__ == "sitecustomize":
    launch()
