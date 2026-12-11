#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

APP="Thistelles"
APP_BUNDLE="/Applications/Thistelles.app"
DATA_DIR="$HOME/.voice-input"
# 稳定代码签名身份。ad-hoc 签名的 designated requirement 是 cdhash，
# 每次重建都变；Keychain ACL 与辅助功能授权都因此失效。
# 用一张本地自签名证书签，requirement 变成 identifier + 证书，跨重建稳定。
SIGN_ID="Thistelles Local"
SIGN_DIR="$HOME/.thistelles/signing"
# 双引擎时代的旧 CT2 large-v3 缓存保留在 purge 列表中，便于一次性释放磁盘
MODEL_CACHES=(
    "$HOME/.cache/huggingface/hub/models--Systran--faster-whisper-large-v3"
    "$HOME/.cache/huggingface/hub/models--mlx-community--whisper-large-v3-turbo"
    "$HOME/.cache/huggingface/hub/models--mlx-community--whisper-base-mlx"
)

# ── helpers ──────────────────────────────────────────────────────────

_uv()      { command -v uv &>/dev/null; }
_python()  { uv python find &>/dev/null; }
_ensure_uv(){
    _uv && return 0
    cat >&2 <<'EOF'
Error: 'uv' not found —— 本项目的构建与安装都用它，且它自带 Python 管理。

  brew install uv
  # 或（无需 Homebrew）
  curl -LsSf https://astral.sh/uv/install.sh | sh

装完确认：uv --version
文档：https://docs.astral.sh/uv/
EOF
    exit 1
}
_ensure_py(){
    _python && return 0
    cat >&2 <<'EOF'
Error: uv 找不到 Python 3.10+（pyproject 要求 >=3.10）。

  uv python install 3.12

装完重跑本命令即可；uv 会自动选用已装的版本。
EOF
    exit 1
}

_tpython() {
    # 通过已安装的 venv python 查询「代码/依赖」状态；未安装时静默失败。
    # 注意：**不要用它查辅助功能授权**——它的 TCC 身份是 venv 里那个 python
    # （Identifier=-），与实际运行的 .app 内 PythonRuntime（com.thistelles.app）
    # 是两个不同身份，会报出「已授权」而热键仍然起不来。查授权用 _app_python。
    command -v uv &>/dev/null || return 1
    local p; p="$(uv tool dir)/thistelles/bin/python3" || return 1
    [[ -x "$p" ]] || return 1
    "$p" "$@"
}

_app_python() {
    # 用 .app 内的解释器执行——它才是系统实际授权的那个可执行文件。
    local p="$APP_BUNDLE/Contents/MacOS/PythonRuntime"
    [[ -x "$p" ]] || return 1
    local venv; venv="$(uv tool dir)/thistelles" 2>/dev/null || return 1
    __PYVENV_LAUNCHER__="$venv/bin/python3" VIRTUAL_ENV="$venv" "$p" "$@"
}

# 引擎感知的模型缓存判定：单一真相源在 transcriber 内部
_model() {
    _tpython -c 'import sys
from thistelles.transcriber import max_model_cached as m
sys.exit(0 if m() else 1)' &>/dev/null
}

_model_status(){
    local out
    if out=$(_tpython -c 'from thistelles.transcriber import cache_summary_line
print(cache_summary_line())' 2>/dev/null); then
        echo "$out"
    else
        echo "unknown (app not installed)"
    fi
}

_model_sz(){ du -sch "${MODEL_CACHES[@]}" 2>/dev/null | tail -1 | cut -f1 || echo "?"; }
_model_rm(){ echo "  Removing whisper model caches..."; rm -rf "${MODEL_CACHES[@]}"; echo "  Done."; }

# ── build & install ──────────────────────────────────────────────────

_build_and_install() {
    _ensure_uv; _ensure_py
    echo "==> Building $APP"
    rm -rf dist   # 清掉历史 wheel，防止字母序选中旧版本
    uv build 2>&1
    echo "==> Installing $APP"
    local wheel; wheel=$(ls -t dist/thistelles-*.whl 2>/dev/null | head -1 || true)
    [[ -n "$wheel" ]] || { echo "Error: no wheel in dist/"; exit 1; }
    uv tool install --reinstall "$wheel" 2>&1
}

_do_prefetch() {
    local py; py=$(uv tool dir)/thistelles/bin/python3
    [[ -f "$py" ]] || { echo "Error: $APP not installed. Run 'bash guide.sh install' first."; exit 1; }
    echo "==> Downloading models (base + large-v3-turbo, ~1.8GB)..."
    "$py" -c "
import json
from thistelles.transcriber import prefetch_all
print('  prefetch:', json.dumps(prefetch_all()))
" 2>&1
}

# ── .app bundle ──────────────────────────────────────────────────────

_resolve_path() {
    # 跟随符号链接解析真实路径（macOS 兼容，不依赖 coreutils）
    local p="$1"
    while [[ -L "$p" ]]; do
        local d; d="$(cd "$(dirname "$p")" && pwd)"
        p="$(readlink "$p")"
        [[ "$p" != /* ]] && p="$d/$p"
    done
    echo "$p"
}

_signing_identity() {
    local ids
    ids="$(security find-identity -v -p codesigning \
        "$HOME/Library/Keychains/login.keychain-db" 2>/dev/null || true)"
    [[ "$ids" == *"\"${SIGN_ID}\""* ]]
}

_signature_authority() {
    codesign -dv --verbose=4 "$APP_BUNDLE" 2>&1 \
        | awk -F= '/^Authority=/{a=$2} END{print a}'
}

_ensure_signing_identity() {
    _signing_identity && return 0
    mkdir -p "$SIGN_DIR" && chmod 700 "$SIGN_DIR"
    if [[ ! -f "$SIGN_DIR/cert.pem" || ! -f "$SIGN_DIR/key.pem" ]]; then
        echo "==> 生成本地签名证书（${SIGN_ID}）"
        openssl req -x509 -newkey rsa:2048 -keyout "$SIGN_DIR/key.pem" \
            -out "$SIGN_DIR/cert.pem" -days 3650 -nodes \
            -subj "/CN=${SIGN_ID}" \
            -addext "keyUsage=critical,digitalSignature" \
            -addext "extendedKeyUsage=codeSigning" \
            -addext "basicConstraints=critical,CA:false" >/dev/null 2>&1 || return 1
        openssl pkcs12 -export -out "$SIGN_DIR/id.p12" \
            -inkey "$SIGN_DIR/key.pem" -in "$SIGN_DIR/cert.pem" \
            -passout pass:thistelles >/dev/null 2>&1 || return 1
    fi
    chmod 600 "$SIGN_DIR/key.pem" "$SIGN_DIR/id.p12" 2>/dev/null || true
    if ! _signing_identity; then
        # 只信任 codeSign 这一种用途，不给整张证书系统级信任。
        security add-trusted-cert -r trustRoot -p codeSign \
            -k "$HOME/Library/Keychains/login.keychain-db" "$SIGN_DIR/cert.pem" || true
        security import "$SIGN_DIR/id.p12" \
            -k "$HOME/Library/Keychains/login.keychain-db" \
            -P thistelles -T /usr/bin/codesign >/dev/null 2>&1 || return 1
    fi
    _signing_identity
}

_rm_app_bundle() {
    # 上一次安装会把 stdlib 设成只读（让 cdhash 稳定）。直接 rm -rf 会因为
    # Permission denied 中途退出，留下一个只有 Contents/lib 的半截 bundle——
    # 下一次 install 又会在同一个地方失败，看起来就是「装完自己退了」。
    [[ -d "$APP_BUNDLE" ]] || return 0
    chmod -R u+w "$APP_BUNDLE" 2>/dev/null || true
    rm -rf "$APP_BUNDLE"
}

_make_app() {
    _ensure_uv
    local pybin; pybin="$(uv tool dir)/thistelles/bin/python3"
    [[ -x "$pybin" ]] || { echo "Error: $APP not installed. Run 'bash guide.sh install' first."; exit 1; }
    local ver; ver=$(thistelles --version 2>/dev/null | awk '{print $2}'); [[ -n "$ver" ]] || ver="0.0.0"
    local venv_root; venv_root="$(dirname "$(dirname "$pybin")")"

    # ── 幂等重建 ────────────────────────────────────────────────────────
    # 绝不无条件 rm -rf。ad-hoc 签名的 cdhash 覆盖整个 bundle：重建 →
    # 新 cdhash → 系统设置里那条辅助功能授权立刻失效。用户「移除再添加」
    # 多少次都没用，因为下次 install 又把它废掉。
    #
    # 而 .app 里**不含业务代码**（代码在 site-packages，包外）：
    # 只有 Python 运行时 + 图标 + 一个静态 sitecustomize。
    # 所以只有当「运行时换了」或「bundle 不存在」时才需要重建；
    # 代码更新只换 site-packages，bundle 保持字节不变，cdhash 因此稳定。
    local stamp_file="$APP_BUNDLE/Contents/Resources/.build-stamp"
    local py_src; py_src="$(_resolve_path "$pybin")"
    # 指纹必须覆盖「会进 bundle 的每一个输入」，但**不能含路径**。
    #
    # 踩过两次：
    #   1) 只含「运行时路径 + 版本」时，改 sitecustomize.py 会跳过重建，用户拿到旧 bundle；
    #   2) 用解析后的解释器**路径**做指纹时，uv 升级 patch 版会多出一个目录
    #      （cpython-3.10-macos-... → cpython-3.10.22-macos-...），同一份二进制
    #      路径却变了 → 指纹永远对不上 → **每次 install 都重建 → cdhash 每次变
    #      → 辅助功能授权每次失效**。这才是「授权完又失效」的最后一块。
    #
    # 所以改成对**二进制内容**取哈希：同一份解释器、不同目录，指纹相同。
    # 打包逻辑本身若变了（改 plist 等），用 THISTELLES_REBUILD=1 显式重建，
    # 不把 guide.sh 算进指纹——那会让每次改脚本都换 cdhash。
    local want_stamp
    want_stamp="$(
        {
            printf '%s|' "$ver"
            shasum -a 256 "$py_src" 2>/dev/null | awk '{print $1}'
            shasum -a 256 packaging/sitecustomize.py 2>/dev/null | awk '{print $1}'
        } | tr '\n' '|'
    )"

    if [[ "${THISTELLES_REBUILD:-0}" == "1" ]]; then
        echo "==> THISTELLES_REBUILD=1 → 强制重建"
    elif [[ -d "$APP_BUNDLE" && -f "$stamp_file" ]] && [[ "$(cat "$stamp_file" 2>/dev/null)" == "$want_stamp" ]]; then
        local same_hash; same_hash="$(codesign -dv --verbose=4 "$APP_BUNDLE" 2>&1 | awk -F= '/^CDHash=/ {print $2}' || true)"
        if codesign --verify --deep --strict "$APP_BUNDLE" >/dev/null 2>&1 \
            && [[ "$(_signature_authority)" == "${SIGN_ID}" ]]; then
            echo "==> $APP 无需重建（运行时与版本未变，cdhash ${same_hash:0:12} 保持不变）"
            echo "    代码更新已通过 site-packages 生效；辅助功能授权仍然有效。"
            return 0
        fi
        echo "==> 签名损坏或仍是 ad-hoc 身份，重建"
    fi

    echo "==> Building $APP_BUNDLE (v$ver)"
    _rm_app_bundle
    mkdir -p "$APP_BUNDLE/Contents/MacOS" "$APP_BUNDLE/Contents/Resources"

    # 关键：把解释器「实体拷贝」进包内（而非符号链接——链接会被内核
    # 解析回 uv 目录，TCC 授权弹窗就会显示 Python3.12 + 空白图标）。
    # 拷贝后可执行文件落在 .app 内部，系统弹窗/Dock 显示应用名与图标；
    # 运行时身份仍由 __PYVENV_LAUNCHER__ 定位原 venv 的 site-packages。
    local real_py; real_py="$(_resolve_path "$pybin")"
    cp -f "$real_py" "$APP_BUNDLE/Contents/MacOS/PythonRuntime"
    chmod +x "$APP_BUNDLE/Contents/MacOS/PythonRuntime"

    # 标准库必须一起拷：uv 的 standalone CPython 靠 **相对 sys.executable** 定位
    # lib/python3.x/，只拷二进制会让它在 init_fs_encoding 阶段就崩：
    #   Fatal Python error: init_fs_encoding: failed to get the Python codec
    #   ModuleNotFoundError: No module named 'encodings'
    # 这时 __PYVENV_LAUNCHER__ 还没被读到（它在解释器初始化之后才生效），所以
    # 光加那个变量救不了。解法是把运行时拷全，让相对路径重新成立。
    local py_home
    py_home="$(cd "$(dirname "$real_py")/.." && pwd)"
    local py_lib=""
    # 逐个人工找，不用 ls|head（set -e 下管道提前关闭会让整个命令替换失败）
    local cand
    for cand in "$py_home"/lib/python3.*; do
        [[ -d "$cand/encodings" ]] || continue
        py_lib="lib/$(basename "$cand")"
        break
    done
    if [[ -z "$py_lib" ]]; then
        echo "Error: 找不到标准库（$py_home/lib/python3.x/encodings），无法生成可用的 .app" >&2
        exit 1
    fi
    mkdir -p "$APP_BUNDLE/Contents/lib"
    # -R 保留符号链接（uv 的运行时里可能有指向同目录的软链，全解引用会翻倍）
    cp -R "$py_home/$py_lib" "$APP_BUNDLE/Contents/lib/"
    echo "==> Bundled stdlib: $py_lib ($(du -sh "$APP_BUNDLE/Contents/$py_lib" | cut -f1))"

    # 携带其私有动态库（约定 @executable_path/../lib/libpython*.dylib）
    mkdir -p "$APP_BUNDLE/Contents/lib"
    local dep src
    while read -r dep; do
        src="$(dirname "$real_py")/../lib/$(basename "$dep")"
        [[ -f "$src" ]] && cp -f "$src" "$APP_BUNDLE/Contents/lib/"
    done < <(otool -L "$APP_BUNDLE/Contents/MacOS/PythonRuntime" \
             | awk '$1 ~ /^@executable_path\// {print $1}')

    # ── 生成 App 图标 ──
    # 优先级：assets/app_icon.icns > assets/app_icon.png > 由 mic_idle.png 合成。
    # mic_idle 是纯黑镂空模板字形，直接缩放在 Dock/授权弹窗里近乎隐形，
    # 故默认以其为中心合成圆角底板的标准图标。
    local src_icon="thistelles/assets/mic_idle.png"
    local icon_master="$APP_BUNDLE/Contents/Resources/app_icon_master.png"

    if [[ -f "assets/app_icon.icns" ]]; then
        cp -f "assets/app_icon.icns" "$APP_BUNDLE/Contents/Resources/AppIcon.icns"
        echo "==> Using custom app_icon.icns"
        icon_done=true
    elif [[ -f "assets/app_icon.png" ]]; then
        cp -f "assets/app_icon.png" "$icon_master"
        echo "==> Using custom app_icon.png"
    fi

    if [[ ! -f "$icon_master" && "$src_icon" != "" && -f "$src_icon" ]]; then
        __PYVENV_LAUNCHER__="$pybin" VIRTUAL_ENV="$venv_root" \
        ICON_SRC="$(cd "$(dirname "$src_icon")" && pwd)/$(basename "$src_icon")" \
        ICON_OUT="$icon_master" \
        "$APP_BUNDLE/Contents/MacOS/PythonRuntime" - <<'PYGEN' || true
import os
from AppKit import (
    NSImage, NSBitmapImageRep, NSPNGFileType, NSBezierPath, NSColor,
    NSGraphicsContext,
)
from Foundation import NSMakeRect

S = 1024
src = NSImage.alloc().initWithContentsOfFile_(os.environ["ICON_SRC"])

canvas = NSImage.alloc().initWithSize_((S, S))
canvas.lockFocus()
pad = int(S * 0.10); tile = S - 2 * pad
plate = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
    NSMakeRect(pad, pad, tile, tile), int(tile * 0.225), int(tile * 0.225))
NSColor.colorWithCalibratedRed_green_blue_alpha_(0.94, 0.94, 0.96, 1.0).set()
plate.fill()
# 细描边增加层次（浅色模式下的轮廓感）
NSColor.colorWithCalibratedRed_green_blue_alpha_(0.82, 0.82, 0.85, 1.0).set()
plate.setLineWidth_(max(2, S // 340))
plate.stroke()

glyph_side = tile * 0.60
x = pad + (tile - glyph_side) / 2; y = pad + (tile - glyph_side) / 2
src.drawInRect_fromRect_operation_fraction_(
    NSMakeRect(x, y, glyph_side, glyph_side), ((0, 0), (0, 0)),
    getattr(__import__("AppKit"), "NSCompositingOperationSourceOver", 2), 1.0)
canvas.unlockFocus()

rep = NSBitmapImageRep.imageRepWithData_(canvas.TIFFRepresentation())
png = rep.representationUsingType_properties_(NSPNGFileType, None)
png.writeToFile_atomically_(os.environ["ICON_OUT"], True)
print("==> Icon master composed")
PYGEN
        if [[ -f "$icon_master" ]]; then
            local iconset="$APP_BUNDLE/Contents/Resources/AppIcon.iconset"
            mkdir -p "$iconset"
            local s d
            for s in 16 32 128 256 512; do
                d=$((s * 2))
                sips -z "$s" "$s" "$icon_master" --out "$iconset/icon_${s}x${s}.png" >/dev/null 2>&1 || true
                sips -z "$d" "$d" "$icon_master" --out "$iconset/icon_${s}x${s}@2x.png" >/dev/null 2>&1 || true
            done
            if iconutil -c icns "$iconset" -o "$APP_BUNDLE/Contents/Resources/AppIcon.icns" >/dev/null 2>&1; then
                echo "==> App icon generated"
            else
                echo "==> Warning: iconutil failed, bundle will use default icon"
            fi
            rm -rf "$iconset"
        fi
    fi

    cat > "$APP_BUNDLE/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key><string>zh-CN</string>
    <key>CFBundleExecutable</key><string>PythonRuntime</string>
    <key>CFBundleIdentifier</key><string>com.thistelles.app</string>
    <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
    <key>CFBundleName</key><string>Thistelles</string>
    <key>CFBundleDisplayName</key><string>Thistelles</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleIconFile</key><string>AppIcon</string>
    <key>CFBundleShortVersionString</key><string>$ver</string>
    <key>CFBundleVersion</key><string>1</string>
    <key>LSMinimumSystemVersion</key><string>12.0</string>
    <key>LSUIElement</key><true/>
    <key>LSEnvironment</key>
    <dict>
        <key>__PYVENV_LAUNCHER__</key><string>$pybin</string>
        <key>VIRTUAL_ENV</key><string>$venv_root</string>
        <key>PYTHONPATH</key><string>$APP_BUNDLE/Contents/Resources</string>
        <key>PYTHONDONTWRITEBYTECODE</key><string>1</string>
        <key>PYTHONPYCACHEPREFIX</key><string>$HOME/Library/Caches/Thistelles/pycache</string>
    </dict>
    <key>NSMicrophoneUsageDescription</key><string>语音输入需要使用麦克风录音并在本地转写。</string>
</dict>
</plist>
PLIST

    # 主程序必须是监听快捷键的那个 Mach-O。外壳脚本的签名和进程对不上，
    # 系统设置里勾着辅助功能，热键仍然创建失败。
    cp -f packaging/sitecustomize.py "$APP_BUNDLE/Contents/Resources/sitecustomize.py"

    # 清掉随包 pycache：Python 启动时会往 Resources/ 写 .pyc（含源码 mtime 头），
    # 那是 **每次重装 cdhash 都会变** 的真正原因——cdhash 覆盖 bundle 内所有文件，
    # 而 .pyc 的内容随生成时刻变。签名前清一次 + 运行时禁写（见 plist），
    # cdhash 才稳定，辅助功能授权才不会每次重装都失效。
    # 删掉 pycache 再签名。
    #
    # 光靠 PYTHONDONTWRITEBYTECODE / PYTHONPYCACHEPREFIX 不够：那两个环境变量由
    # LaunchServices 注入，但 Python **在解释器引导阶段**就会编译 encodings 等模块，
    # 那时还没轮到它们生效。实测：启动瞬间往 bundle 内写 109 个 .pyc，
    # 签名 seal 立即失效 → TCC 认为应用被篡改 → 辅助功能被拒 → 热键永远起不来。
    #
    # 真正可靠的解法是把 stdlib 设为只读：写不进去，pyc 自然不会出现。
    find "$APP_BUNDLE" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true

    # 记录重建指纹（必须在签名**之前**写，否则会破坏 seal）
    printf '%s' "$want_stamp" > "$stamp_file"

    # stdlib 只读（见上：这是让 cdhash 稳定的关键，不是洁癖）
    chmod -R a-w "$APP_BUNDLE/Contents/lib" 2>/dev/null || true

    # ── ad-hoc 深签名：赋予 bundle 稳定代码身份 ──
    # 未签名的 bundle 在新版 macOS 上无法被 TCC 稳定归属（授权弹窗显示
    # 解释器名、辅助功能授权不生效）。ad-hoc 签名以 Info.plist 的
    # CFBundleIdentifier 作为身份锚点；重装会更换 cdhash，故每次安装后
    # 首次启动需重新授权一次（应用会主动弹窗引导）。
    if command -v codesign &>/dev/null; then
        local cs_log; cs_log="$(mktemp)"
        local sign_with="-"
        if _ensure_signing_identity; then
            sign_with="${SIGN_ID}"
            echo "==> Signing with stable identity: ${SIGN_ID}"
        else
            echo "==> Warning: 稳定签名证书不可用，退回 ad-hoc"
            echo "    后果：每次重建后辅助功能与 Keychain 授权都会失效。"
        fi
        # 内层解释器必须携带与 bundle 一致的标识符——TCC 按发起调用的
        # 可执行文件身份匹配授权，--deep 自动派生的随机标识会导致
        # 「列表已勾选却始终未授权」的身份漂移。
        if ! codesign --force --sign "$sign_with" --identifier com.thistelles.app \
                "$APP_BUNDLE/Contents/MacOS/PythonRuntime" 2>"$cs_log"; then
            echo "==> Warning: inner codesign failed:"; sed 's/^/    /' "$cs_log"
        fi
        if codesign --force --deep --sign "$sign_with" "$APP_BUNDLE" 2>>"$cs_log"; then
            if [[ "$sign_with" != "-" ]]; then
                echo "==> Bundle signed (${SIGN_ID})"
            else
                echo "==> Bundle ad-hoc signed (id=com.thistelles.app)"
            fi
        else
            echo "==> Warning: codesign failed:"
            sed 's/^/    /' "$cs_log"
        fi
        rm -f "$cs_log"
    fi

    # kill old instance (含包内形态), relaunch fresh (-n 防止 open 仅激活旧实例)
    _kill_app
    open -n "$APP_BUNDLE"
    echo "==> $APP launched from $APP_BUNDLE"
}

_login_item() {
    osascript -e "tell application \"System Events\" to get the name of every login item" 2>/dev/null | grep -qw "$APP"
}

_login_disable() {
    osascript -e "tell application \"System Events\" to delete login item \"$APP\"" >/dev/null
}

_kill_app() {
    # 同时覆盖 CLI(venv 解释器) 与 .app(包内拷贝) 两种进程形态
    pkill -f "/uv/tools/thistelles" 2>/dev/null || true
    pkill -f "Thistelles.app/Contents/MacOS/PythonRuntime" 2>/dev/null || true
    sleep 1
}

# ── TUI 选择器 ───────────────────────────────────────────────────────
# 现代交互惯例（create-vite / bun init 风格）：
# ↑↓ 移动高亮，Enter 仅用于最终确认，Esc/q 返回上一级。

SELECT_RESULT=""

_select() {
    # 用法: _select "提示" "选项A" "选项B" ...
    # 层级导航（主流 TUI 惯例）：
    #   ↑↓/j/k 移动高亮；→/l/Enter = 确认或进入子级；←/h/Esc/q = 返回上级。
    # 确认时选中项写入全局 SELECT_RESULT；返回时为空串。
    local prompt="$1"; shift
    local -a opts=("$@")
    local n=${#opts[@]}
    local idx=0 key seq drawn=0 i confirmed=0
    SELECT_RESULT=""
    trap 'tput cnorm 2>/dev/null || true' EXIT INT TERM
    printf '%s\n' "$prompt"
    tput civis 2>/dev/null || true
    while true; do
        ((drawn)) && printf '\033[%dA' "$n"
        for ((i = 0; i < n; i++)); do
            if ((i == idx)); then
                printf '  \033[1;36m❯ %s\033[0m\033[K\n' "${opts[$i]}"
            else
                printf '    %s\033[K\n' "${opts[$i]}"
            fi
        done
        drawn=1
        key=""
        if ! IFS= read -rsn1 key; then
            break                    # EOF/读错误：视为返回，绝不误确认
        fi
        if [[ "$key" == $'\x1b' ]]; then
            seq=""
            # -t 1：箭头序列立即到达不受影响；仅单独按 Esc/h 时最多等 1s
            if IFS= read -rsn2 -t 1 seq; then
                case "$seq" in
                    "[A") idx=$(( (idx - 1 + n) % n )) ;;
                    "[B") idx=$(( (idx + 1) % n )) ;;
                    "[C") confirmed=1; break ;;   # → 确认 / 进入
                    "[D") break ;;                # ← 返回上级
                    *) : ;;                       # 其它序列（如 Shift+Tab）忽略
                esac
            else
                break                             # 单独 Esc = 返回
            fi
        elif [[ -z "$key" ]]; then
            confirmed=1                           # Enter = 确认 / 进入
            break
        elif [[ "$key" == "l" ]]; then
            confirmed=1; break                    # vim l = 右
        elif [[ "$key" == "h" ]]; then
            break                                 # vim h = 左
        elif [[ "$key" == "j" ]]; then
            idx=$(( (idx + 1) % n ))
        elif [[ "$key" == "k" ]]; then
            idx=$(( (idx - 1 + n) % n ))
        elif [[ "$key" == "q" || "$key" == "Q" ]]; then
            break
        fi
    done
    tput cnorm 2>/dev/null || true
    # 关键：退出前擦除本菜单块（提示行 + 选项行），光标回到提示行起始处。
    # 上级重绘或下级菜单都从同一位置「原位替换」，任何层级切换都不残留。
    printf '\033[%dA\033[J' "$((n + 1))"
    if ((confirmed)); then
        SELECT_RESULT="${opts[$idx]}"
    fi
}

# ── commands（对外仅 4 个；开机自启在应用「设置」窗口开关）──────────

cmd_install() {
    # 一站式入口：构建 wheel → 安装到 uv tool 环境 → 生成 .app 并启动。
    # 幂等：重复执行即「重装/升级」——覆盖旧版、保留模型缓存，
    # 应用重启后加载新代码。取代旧版 install / reinstall / app / full。
    _build_and_install

    if _model; then
        echo ""
        echo "  Max-mode models already cached."
    elif [[ -t 0 ]]; then
        local yn
        echo ""
        read -rp "  Download transcription models for Max mode (~1.8GB)? [y/N] " yn
        case "$yn" in y|Y|yes|Yes) echo ""; _do_prefetch ;; esac
    fi

    echo ""
    _make_app
}

_uninstall_common() {
    _ensure_uv
    _kill_app
    echo "==> Uninstalling $APP"
    uv tool uninstall thistelles 2>&1 || echo "  (not installed)"

    if _login_item; then
        _login_disable 2>/dev/null || true
        echo "==> Removed login item"
    fi
    if [[ -d "$APP_BUNDLE" ]]; then
        _rm_app_bundle
        echo "==> Removed $APP_BUNDLE"
    fi

    echo "==> Cleaning up build artifacts"
    rm -rf dist/ build/ *.egg-info thistelles.egg-info/
}

_uninstall_half() {
    # 半卸载：移除应用本体；模型缓存与个人数据保留，重装即恢复
    _uninstall_common
    echo ""
    echo "  $APP has been uninstalled (models & data kept)."
}

_uninstall_full() {
    # 全卸载：应用 + 模型缓存 + ~/.voice-input（配置/历史/自定义词典）
    #
    # 数据先备份再删。开发/测试期反复装卸载是常态，一次手滑把几个月的历史
    # 删掉，比多留一个 tar 包糟糕得多。备份不自动清理，由用户自己决定去留。
    _uninstall_common
    if _model; then _model_rm; fi
    if [[ -d "$DATA_DIR" ]]; then
        local stamp backup
        stamp="$(date +%Y%m%d-%H%M%S)"
        backup="${DATA_DIR%/}.backup-${stamp}.tar.gz"
        if tar -czf "$backup" -C "$(dirname "$DATA_DIR")" "$(basename "$DATA_DIR")" 2>/dev/null; then
            echo "==> 数据已备份到 $backup"
        else
            echo "!! 备份失败，已停止删除。请手动处理 $DATA_DIR" >&2
            return 1
        fi
        rm -rf "$DATA_DIR"
        echo "==> Removed $DATA_DIR (backup kept at $backup)"
    fi
    echo ""
    echo "  $APP has been fully removed."
}

uninstall_flow() {
    while true; do
        _select "卸载范围 · ↑↓ 移动 · →/Enter 确认 · ←/Esc 返回:" \
            "半卸载 · 移除应用；保留模型缓存与个人数据（重装即恢复）" \
            "全卸载 · 连同模型缓存与个人数据一并清除（不可恢复）"
        case "$SELECT_RESULT" in
            半*)
                _uninstall_half
                echo ""
                read -rp "按 Enter 返回…" _
                return ;;
            全*)
                _select "全卸载将删除：应用、模型缓存 (~/.cache/huggingface)、${DATA_DIR}（配置 / 历史 / 自定义词典）。数据会先打包备份，但备份也需要你自己清理。确认？ · →/Enter 确认 · ←/Esc 取消" \
                    "确认，全部清除" \
                    "取消"
                if [[ "$SELECT_RESULT" == 确认* ]]; then
                    _uninstall_full
                    echo ""
                    read -rp "按 Enter 返回…" _
                fi
                return ;;
            "")
                return ;;   # ← / Esc 返回上级
        esac
    done
}

menu_install() {
    # 安装与升级子菜单：功能解耦，避免顶级入口一步触发长流程
    while true; do
        _select "安装与升级 · ↑↓ 移动 · →/Enter 执行 · ←/Esc 返回:" \
            "安装 / 升级并启动 · 构建安装 + /Applications 启动（幂等重装）" \
            "仅下载转写模型 · base + turbo 约 1.8GB（已缓存自动跳过）"
        case "$SELECT_RESULT" in
            安装*)
                cmd_install
                echo ""
                read -rp "按 Enter 返回…" _
                ;;
            仅下载*)
                cmd_models
                echo ""
                read -rp "按 Enter 返回…" _
                ;;
            "")
                return ;;   # ← / Esc 返回主菜单
        esac
    done
}

cmd_models() {
    _ensure_uv
    if _model; then
        echo "  Max-mode models already cached. Nothing to do."
        return
    fi
    _do_prefetch
    echo ""
    echo "  Max mode is ready."
}

# ── 自检：把历史事故逐类变成体检项 ───────────────────────────────────

_stamp_pkg() {  # $1 = thistelles 包目录 → 核心模块内容指纹
    for f in main.py hotkeys.py settings_window.py vocab.py; do
        [[ -f "$1/$f" ]] && shasum "$1/$f" | awk '{print $1}'
    done | shasum | cut -c1-8
}

# 判断辅助功能授权状态。抽成函数是为了能真测——文本断言查不出 sqlite 分支。
# 用法: _ax_state <cdhash> <tcc_db> <app_log> → unreadable/absent/stale/granted/True/False/unknown
_ax_state() {
    local cur_hash="$1" tcc_db="$2" log="$3" cert_hash="${4:-}"
    local out err
    out="$(sqlite3 "$tcc_db" \
        "select hex(csreq) from access where service='kTCCServiceAccessibility' and client='com.thistelles.app'" 2>/tmp/tt_ax_err)"
    err="$(cat /tmp/tt_ax_err 2>/dev/null)"; rm -f /tmp/tt_ax_err
    if [[ -n "$err" ]]; then
        echo "unreadable"; return
    fi
    if [[ -z "$out" ]]; then
        echo "absent"; return
    fi
    # 稳定签名后，TCC 的 csreq 里存的是证书 leaf 的 SHA-1，不再是 cdhash。
    # 两种都认：老 ad-hoc 条目看 cdhash，新证书条目看 cert_hash。
    if ! printf '%s' "$out" | tr 'A-F' 'a-f' | grep -qi "${cur_hash:0:16}"; then
        if [[ -z "$cert_hash" ]] || ! printf '%s' "$out" | tr 'A-F' 'a-f' | grep -qi "${cert_hash:0:16}"; then
            echo "stale"; return
        fi
    fi
    # TCC 条目对得上。ax_trusted 只在失败分支写，不能用「最后一条」判断当前状态；
    # 以 hotkey 是否 ready 为准（ready 意味着 tap 真的建起来了）。
    if grep -E "hotkey: (ready|failed)" "$log" 2>/dev/null | tail -1 | grep -q "ready"; then
        echo "granted"; return
    fi
    local log_ax
    log_ax="$(grep -o 'ax_trusted=[A-Za-z]*' "$log" 2>/dev/null | tail -1 | cut -d= -f2)"
    # 没有 ready、也没有 ax_trusted 记录 → **状态未知**，不能当成已授权。
    # 早先这里默认 granted 是乐观假设：空日志（应用没起过）会被报成「已授权」，
    # 而实际上什么都没验证过。
    echo "${log_ax:-unknown}"
}

cmd_doctor() {
    local fail=0 warn=0
    local inst_site=""

    echo "== Thistelles 体检 =="

    # doctor 的职责是「诊断」而不是「中断」：uv 缺失时应该说清楚缺什么，
    # 而不是让 bash 在下面裸报 `uv: command not found`（那行错误和体检结论混在一起，
    # 用户会以为应用坏了）。所以这里只记一条 ❌，不 exit。
    if ! _uv; then
        echo "❌ 未找到 uv —— 安装：https://docs.astral.sh/uv/#installation"
        echo "   macOS: brew install uv"
        fail=1
    elif ! _python; then
        echo "❌ uv 找不到 Python 3.10+（pyproject 要求 >=3.10）"
        echo "   uv python install 3.12"
        fail=1
    else
        inst_site="$("$(uv tool dir)/thistelles/bin/python3" \
            -c "import sysconfig, os; print(os.path.join(sysconfig.get_paths()['purelib'], 'thistelles'))" 2>/dev/null)"
    fi
    local n_proc=""  # 应用进程在 open 后需 1-2 秒完成 exec 链，稍候再查

    # 1) 安装与版本漂移
    local ver; ver="$(thistelles --version 2>/dev/null || true)"
    if [[ -n "$ver" ]]; then
        echo "✅ 已安装 $ver"
    else
        echo "❌ 未安装 —— bash guide.sh install"; fail=1
    fi
    # 没装就没有「已装版本」可比。空 $inst_site 会让 _stamp_pkg 读到 /main.py 之类的
    # 不存在路径，shasum 收到空输入，吐出空串的 SHA1 前缀 da39a3ee ——
    # 那看起来像一个真实版本号，其实是无意义的。所以未安装时直接跳过这条。
    if [[ -z "$inst_site" ]]; then
        echo "⚠️  跳过版本对比 —— 未安装（先 bash guide.sh install）"
    else
        local s_src s_inst
        s_src="$(_stamp_pkg "$PWD/thistelles")"
        s_inst="$(_stamp_pkg "$inst_site")"
        if [[ "$s_src" == "$s_inst" ]]; then
            echo "✅ 运行代码与源码一致 ($s_inst)"
        else
            echo "❌ 源码有改动未重装（安装=${s_inst:-?} 源码=${s_src}）—— bash guide.sh install"; fail=1
        fi
    fi

    # 2) 进程与单实例
    # macOS pgrep 无 -c 旗标：以 pgrep -fl | grep -c 计数（排除 resource_tracker）
    local n_proc=0 i
    for i in 1 2 3; do
        n_proc=$(( \
            $(pgrep -fl "Thistelles.app/Contents/MacOS/PythonRuntime" 2>/dev/null | grep -vc resource_tracker || true) + \
            $(pgrep -fl "/uv/tools/thistelles/bin/python3.*thistelles.cli" 2>/dev/null | grep -vc resource_tracker || true) ))
        ((n_proc > 0)) && break
        sleep 2
    done
    case "$n_proc" in
        1) echo "✅ 进程运行中" ;;
        0) echo "⚠️  应用未运行 —— open -n /Applications/Thistelles.app"; warn=$((warn+1)) ;;
        *) echo "❌ 存在 $n_proc 个实例（多实例会争抢单例锁）—— pkill -f thistelles 后重启"; fail=1 ;;
    esac

    # 3) 依赖完整性（历史事故：ApplicationServices 缺失导致授权检查静默失效）
    local dep_missing=""
    for m in ApplicationServices Quartz rumps pyaudio; do
        _tpython -c "import $m" 2>/dev/null || dep_missing="$dep_missing $m"
    done
    if [[ -z "$ver" ]]; then
        # 未安装时 _tpython 必然失败，逐个 import 只会把「没装」伪装成「缺依赖」，
        # 把用户引向错误的下一步。
        echo "⚠️  跳过依赖检查 —— 未安装"
    elif [[ -z "$dep_missing" ]]; then
        echo "✅ 关键依赖完整"
    else
        echo "❌ 缺依赖:$dep_missing —— bash guide.sh install 重装"; fail=1
    fi

    # 4) 辅助功能授权（热键与插入的生命线）
    #
    # 绝不能在这里用 `_app_python`/`_tpython` 起子进程去查——那是 doctor 从
    # 当前 shell 起的进程，会**继承宿主终端（Orca / Warp）的辅助功能授权**，
    # 于是在「应用自己明明没权限」时也报 True。拿父进程的权限冒充应用进程的
    # 权限，是这个脚本里最容易犯、也最难自查的错。
    #
    # 唯一可信的两个来源：
    #   a) TCC 数据库里这条 entry 的 csreq 是否包含当前 cdhash；
    #   b) 应用自己写的日志（ax_trusted=...）。
    local cur_hash; cur_hash="$(codesign -dv --verbose=4 "$APP_BUNDLE" 2>&1 | awk -F= '/^CDHash=/ {print $2}' 2>/dev/null || true)"
    local ax="unknown"
    if [[ -z "$ver" || ! -d "$APP_BUNDLE" ]]; then
        ax="skip"
    else
        local cert_hash=""
        cert_hash="$(security find-identity -v -p codesigning \
            "$HOME/Library/Keychains/login.keychain-db" 2>/dev/null \
            | awk -v id="${SIGN_ID}" 'index($0,id) {print $2; exit}' || true)"
        ax="$(_ax_state "$cur_hash" "/Library/Application Support/com.apple.TCC/TCC.db" "$HOME/.voice-input/app.log" "$cert_hash")"
    fi
    case "$ax" in
        skip)      echo "⚠️  跳过授权检查 —— 未安装" ;;
        unreadable) echo "⚠️  读不了 TCC 系统库，无法确认授权状态" ;;
        absent)    echo "❌ TCC 里没有 Thistelles 的辅助功能条目 —— 系统设置里添加一次"; fail=1 ;;
        stale)     echo "❌ 辅助功能授权指向旧 cdhash（当前 ${cur_hash:0:12}）—— 开关是开的也不生效"; fail=1 ;;
        True)      echo "✅ 辅助功能已授权（TCC 与运行进程一致）" ;;
        False)     echo "❌ 辅助功能未生效：TCC 条目对得上，但应用进程内 AX=False"; fail=1 ;;
        granted)   echo "✅ 辅助功能已授权（TCC 条目对应当前签名）" ;;
        *)         echo "⚠️  授权状态未知（TCC 对得上，但应用还没写过 ax_trusted 日志）" ;;
    esac

    # 4b) 签名身份：ad-hoc 的 designated requirement 是 cdhash，
    #     重建一次就换身份，辅助功能与 Keychain 授权都会跟着失效。
    local auth; auth="$(_signature_authority)"
    if [[ "$auth" == "${SIGN_ID}" ]]; then
        echo "✅ 稳定签名（${auth}）—— 重建不会让授权失效"
    else
        echo "⚠️  签名身份是 ${auth:-ad-hoc} —— 每次重建都会让辅助功能/Keychain 授权失效"
        warn=$((warn+1))
    fi

    # 5) 热键注册状态（取最近日志判定）
    local hk_line=""; hk_line="$(grep "hotkey:" ~/.voice-input/app.log 2>/dev/null | tail -5 | grep -E "ready|updated|failed" | tail -1 || true)"
    if [[ "$hk_line" == *"ready"* || "$hk_line" == *"updated"* ]]; then
        echo "✅ 热键已注册：${hk_line#*[INFO] }"
    elif [[ "$hk_line" == *"failed"* ]]; then
        # AXIsProcessTrusted 与 CGEventTapCreate 会不一致，这是 ad-hoc 签名的已知形态：
        # 每次重装 cdhash 都变，系统设置里那条旧授权对应的已不是这个二进制，
        # 但 AXIsProcessTrusted 只看 client 名、仍可能返回 True。
        # 所以这两条不能分开报（会自相矛盾），要合成一句给可执行的下一步。
        echo "❌ 热键注册失败（CGEventTapCreate 被拒）"
        # 不要在这里用 `_app_python` 再探一次 AX —— 那是 doctor 从 shell 起的子进程，
        # 会**继承终端（Orca/Warp）的辅助功能授权**，报出 True 而应用日志是 False。
        # 拿父进程的权限冒充应用进程的权限，是这里最容易犯的错。只信应用自己写的日志。
        local cur_hash; cur_hash="$(codesign -dv --verbose=4 "$APP_BUNDLE" 2>&1 | awk -F= '/^CDHash=/ {print $2}' || true)"
        # ax_trusted 只在失败分支写，所以这里它必然是 False —— 只用来解释原因，
        # 不用来判断「当前是否已恢复」。恢复与否看 hotkey 是否 ready（上一段已判）。
        local app_ax=""
        app_ax="$(grep -o 'ax_trusted=[A-Za-z]*' ~/.voice-input/app.log 2>/dev/null | tail -1 | cut -d= -f2)"
        case "$app_ax" in
            False)
                echo "   应用进程内 AX 信任=False（应用日志，当前 cdhash ${cur_hash:0:12}）。"
                echo "   系统设置里那条授权对应的不是这个二进制 —— 移除再添加即可刷新："
                echo "     系统设置 → 隐私与安全性 → 辅助功能 → 选中 Thistelles → 点 − → 点 + 重新添加"
                echo "     然后：pkill -f Thistelles.app; open -n /Applications/Thistelles.app"
                ;;
            True)
                echo "   应用进程内 AX 信任=True，但主动 tap 建不起来 —— 不是授权问题。"
                echo "   下一步查 CGEventTapCreate 的选项/线程，而不是系统设置。"
                ;;
            *)
                echo "   应用日志里没有 ax_trusted 记录（应用可能没起来，或版本旧）。"
                echo "   先启动一次：open -n /Applications/Thistelles.app，再跑 bash guide.sh doctor。"
                ;;
        esac
        fail=1
    else
        echo "⚠️  热键状态未知（日志不足）"; warn=$((warn+1))
    fi

    # 6) 麦克风权限
    local mic=""; mic="$(_tpython -c '
from AVFoundation import AVMediaTypeAudio, AVCaptureDevice
s = int(AVCaptureDevice.authorizationStatusForMediaType_(AVMediaTypeAudio))
print({0:"not_determined",1:"granted",2:"denied",3:"restricted"}.get(s,"unknown"))
' 2>/dev/null || echo unknown)"
    case "$mic" in
        granted)   echo "✅ 麦克风已授权" ;;
        not_determined) echo "⚠️  麦克风尚未请求（首次录音时系统会询问）"; warn=$((warn+1)) ;;
        *)         echo "⚠️  麦克风权限=${mic}（依赖或状态异常，不影响已授权用户）"; warn=$((warn+1)) ;;
    esac

    # 7) 签名完整性与 cdhash —— 这是「授权开关是开的但热键没反应」的根因所在。
    #    两件事必须同时成立：bundle 签名没被破坏、TCC 里那条 entry 的 csreq 匹配当前 cdhash。
    #    前者能查；后者只能靠「移除再添加」刷新，所以这里至少要把当前 cdhash 打出来，
    #    让用户下次排查时能对上系统设置里那条记录。
    if [[ -d "$APP_BUNDLE" ]]; then
        local cdhash; cdhash="$(codesign -dv --verbose=4 "$APP_BUNDLE" 2>&1 | awk -F= '/^CDHash=/ {print $2}' || true)"
        if codesign --verify --deep --strict "$APP_BUNDLE" >/dev/null 2>&1; then
            echo "✅ 签名完整 (cdhash ${cdhash:0:12})"
        else
            # 最常见原因：运行时往 bundle 里写了东西（.pyc / 缓存），seal 因此失效。
            # 另一种：bundle 被手工改过。两种都靠重装解决（幂等重建会跳过未变的 bundle）。
            echo "❌ bundle 签名已被破坏 —— seal 覆盖的文件在签名后被改动"
            echo "   常见来源：bundle 内生成的 .pyc。重建：bash guide.sh install"
            fail=1
        fi
    fi

    # 7b) bundle 身份与图标声明
    if [[ -d "$APP_BUNDLE" ]]; then
        local ident; ident="$(codesign -dv "$APP_BUNDLE" 2>&1 | awk '/^Identifier=/ {sub(/^Identifier=/,""); print}' || true)"
        if [[ "$ident" == "com.thistelles.app" ]]; then
            echo "✅ bundle 身份正确 ($ident)"
        else
            echo "❌ bundle 身份异常（${ident}）—— 重跑 bash guide.sh install"; fail=1
        fi
        if grep -q CFBundleIconFile "$APP_BUNDLE/Contents/Info.plist" 2>/dev/null; then
            echo "✅ 图标声明存在"
        else
            echo "❌ Info.plist 缺少 CFBundleIconFile —— 重跑 install"; fail=1
        fi
    else
        echo "⚠️  未安装 .app（CLI 模式无应用身份）—— bash guide.sh install"; warn=$((warn+1))
    fi

    echo ""
    if ((fail)); then
        echo "结论：$fail 项需处理 ❌${warn:+，$warn 项提醒 ⚠️}"
        # 给出「先做哪一步」。缺 uv 时下面所有 ❌ 都是它的下游，
        # 让用户从 install 开始会白跑一次。
        if ! _uv; then
            echo ""
            echo "下一步（按顺序）："
            echo "  1. brew install uv        # 或 curl -LsSf https://astral.sh/uv/install.sh | sh"
            echo "  2. bash guide.sh install"
        elif [[ "$ax" == "stale" || "$ax" == "absent" || "$ax" == "False" ]]; then
            # 重装治不了授权——它只会在 bundle 需要重建时换 cdhash，
            # 让授权再失配一次。唯一有效动作是在系统设置里移除再添加。
            echo ""
            echo "下一步（只有系统设置里能做）："
            echo "  1. 系统设置 → 隐私与安全性 → 辅助功能"
            echo "  2. 选中 Thistelles → 点 − 移除 → 确认列表里已没有它"
            echo "  3. ⌘Q 完全退出系统设置（不是关窗口）"
            echo "  4. 重新打开系统设置 → + 添加 /Applications/Thistelles.app → 打开开关"
            echo "  5. pkill -f Thistelles.app; open -n /Applications/Thistelles.app"
            echo ""
            echo "  注意：install 不会修授权。bundle 只在运行时/版本变化时才重建，"
            echo "  所以这次授权之后，后续 install 不会再让它失效。"
        else
            echo ""
            echo "下一步：bash guide.sh install"
        fi
        return 1
    fi
    echo "结论：核心链路健康 ✓${warn:+（$warn 项提醒）}"
}

# ── help / menu ──────────────────────────────────────────────────────

usage() {
    cat <<EOF
$APP — macOS menu-bar voice input

用法: bash guide.sh <命令>

  install     一站式安装：
                1) 构建 wheel 并安装到 uv tool 环境（uv tool install --reinstall）
                2) 生成 /Applications/Thistelles.app 并启动
              幂等——重复执行即「重装 / 升级」：自动覆盖旧版、保留模型缓存，
              应用重启后加载新代码。改完源码跑一次即可，无需其它命令。
              终端下交互询问是否下载转写模型（已缓存自动跳过）。
              开机自启在应用「设置」窗口中开关。
  uninstall   卸载，交互区分两档（↑↓ 选择）：
                半卸载 — 移除应用，保留模型缓存与 ~/.voice-input 个人数据
                全卸载 — 额外清除模型缓存与个人数据（需二次确认，不可恢复）
              非交互环境（管道/脚本调用）默认执行半卸载。
  models      仅预下载转写模型（base + large-v3-turbo 约 1.8GB，已缓存自动跳过）。
  doctor      系统自检：版本漂移/进程/依赖/辅助功能/热键注册/麦克风/bundle 身份。

直接运行 bash guide.sh 进入交互菜单：
  ↑↓/j/k 移动 · →/l/Enter 进入或执行 · ←/h/Esc 返回上级（主层级为退出）。
开发与测试命令见 CONTRIBUTING.md。
EOF
}

interactive_menu() {
    if ! [[ -t 0 ]]; then usage; exit 0; fi  # 非交互环境直接打印用法，避免 read 挂死
    # 备用屏幕缓冲区（同 fzf/htop）：菜单只在备用屏内重绘，
    # 层级切换不残留、不堆叠，退出后原终端内容完整还原
    printf '\033[?1049h'
    trap 'tput cnorm 2>/dev/null || true; printf "\033[?1049l"' EXIT INT TERM
    local run=1
    while ((run)); do
        printf '\033[H\033[J'   # 每轮从屏幕顶部清起重绘，杜绝任何残留
        echo "== $APP =="
        printf "  %-14s %s\n" "thistelles:" "$(thistelles --version 2>/dev/null || echo 'not installed')"
        printf "  %-14s %s\n" "models:" "$(_model_status)"
        printf "  %-14s %s\n" "app bundle:" "$( [[ -d "$APP_BUNDLE" ]] && echo "$APP_BUNDLE" || echo 'not installed')"
        printf "  %-14s %s\n" "launch at login:" "$( _login_item && echo enabled || echo disabled )"
        echo ""
        _select "↑↓ 移动 · →/Enter 进入 · ←/Esc 退出:" \
            "安装与升级" \
            "卸载" \
            "查看用法" \
            "退出"
        case "$SELECT_RESULT" in
            安装*) menu_install ;;
            卸载*) uninstall_flow ;;
            查看*)
                usage
                echo ""
                read -rp "按 Enter 返回…" _ ;;
            ""|退出)
                run=0 ;;   # 主层级没有更上级：← / Esc / 退出 即结束
        esac
    done
    tput cnorm 2>/dev/null || true
    printf '\033[?1049l'    # 先还原终端，再在主屏显示告别语
    trap - EXIT INT TERM
    echo "  Bye."
}

# ── dispatch ─────────────────────────────────────────────────────────

case "${1:-}" in
    install|i|reinstall|r) cmd_install ;;   # reinstall 为旧称：install 幂等即重装
    uninstall|u|remove)
        if [[ -t 0 ]]; then
            uninstall_flow
        else
            _uninstall_half   # 脚本/管道场景安全默认：半卸载
            echo "  (非交互环境默认半卸载；终端运行 bash guide.sh 可选择全卸载)"
        fi ;;
    models|m|prefetch|p) cmd_models ;;      # prefetch 为旧称，兼容保留
    doctor|d)            cmd_doctor ;;
    help|h|--help|-h)    usage ;;
    "")                  interactive_menu ;;
    *)
        echo "未知命令: $1 （运行 bash guide.sh 查看可用命令）" >&2
        exit 2 ;;
esac
