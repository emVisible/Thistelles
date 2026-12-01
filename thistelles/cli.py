import os
import subprocess
import sys

try:
    from importlib.metadata import version as _version
    _VER = _version("thistelles")
except Exception:
    _VER = "?"

APP_BUNDLE = "/Applications/Thistelles.app"


def _in_bundle() -> bool:
    """当前进程是否已有 Thistelles 的 bundle 身份。

    这个判断必须和「有没有 .app」分开：从 .app 启动时进程已经在 bundle 里，
    此时 `_forward_to_bundle` 不再需要转发，但**绝不能**因此被当成「没装」。
    （这里踩过：早先把两者合成一个 bool，导致 .app 启动即退出。）
    """
    try:
        from Foundation import NSBundle

        return bool(NSBundle.mainBundle().bundleIdentifier())
    except Exception:
        return False


def _forward_to_bundle() -> bool:
    """CLI 裸 python 无 bundle 身份：系统弹窗（TCC 授权/通知）会显示
    「Python3」+空白图标。已安装 .app 时转发给 bundle 启动，
    让进程获得 Thistelles 身份；THISTELLES_FORCE_CLI=1 可跳过（开发用）。
    """
    if os.environ.get("THISTELLES_FORCE_CLI") == "1":
        return False
    if _in_bundle():
        return False  # 已经在 .app 里，直接往下走 main()
    if not os.path.isdir(APP_BUNDLE):
        return False
    subprocess.Popen(["open", APP_BUNDLE])
    print("thistelles: launched from /Applications/Thistelles.app "
          "(CLI 运行无应用身份；如需 CLI 调试请设 THISTELLES_FORCE_CLI=1)")
    return True


def entry():
    if len(sys.argv) > 1 and sys.argv[1] in ("--version", "-v"):
        print(f"thistelles {_VER}")
        return
    if _forward_to_bundle():
        return

    # 已经在 .app 内（LaunchServices 启动）：正常进入主程序。
    if _in_bundle():
        from .main import main

        main()
        return 0

    # 走到这里说明既不在 bundle 里、也没有 .app。此时若直接 main()，
    # 进程会带着启动它的终端
    # （Warp / Terminal）的 TCC 身份跑起来：日志里 bundle=dev.warp.Warp-Stable，
    # 热键永远建不起来，而用户看到的是「装了但没反应」——极难自查。
    # 默认明确报错；开发者要调试再显式设 THISTELLES_FORCE_CLI=1。
    if os.environ.get("THISTELLES_FORCE_CLI") != "1":
        sys.stderr.write(
            f"thistelles: 没有找到 {APP_BUNDLE}。\n"
            "\n"
            "  直接跑 CLI 时，进程会继承终端的辅助功能身份，热键不会生效——\n"
            "  这不是 bug，是 macOS 的 TCC 按「可执行文件身份」授权。\n"
            "\n"
            "  装应用：   bash guide.sh install\n"
            "  只想看版本：thistelles --version\n"
            "  确实要在终端里调试：THISTELLES_FORCE_CLI=1 thistelles\n"
        )
        return 1

    from .main import main

    main()
    return 0
