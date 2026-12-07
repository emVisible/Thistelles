#!/usr/bin/env bash
# 按改动范围跑测试。
#
# ## 为什么不是「每次都跑全量」
#
# 全量 624 条只要 6 秒，时间不是问题。问题在**信号**：
# 改一行文案也会跑全部测试，跑完看见绿色，你没法从输出判断
# 这次改动到底碰到了什么。全量跑得多，反而让人不再看输出。
#
# 更重要的是成本在别处：每次起新进程建 AppKit、建窗口，
# 一堆副作用（Dock 图标就是这么来的）。
#
# ## 用法
#
#   ./run-tests.sh              只跑和当前 git 改动相关的
#   ./run-tests.sh all          全量（提交前、改公共模块时用）
#   ./run-tests.sh tests/test_snippets.py   指定文件
#
# ## 什么时候该用 all
#
# - 改 `palette.py` / `capabilities.py` / `editor_capabilities.py`（几乎所有测试都碰）
# - 提交之前
# - 不确定改了什么的时候
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-/tmp/tt-venv/bin/python}"
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"

# 模块 → 需要跑的测试文件。手写映射会过期，所以只列「强关联」的几条，
# 其余靠下方默认规则兜底。
select_by_change() {
  local changed
  changed=$( { git diff --name-only; git diff --cached --name-only; } | sort -u )

  if [ -z "$changed" ]; then
    echo "没有未提交的改动。" >&2
    echo "要跑全量：./run-tests.sh all" >&2
    return 1
  fi

  local files=()
  add() { for x in "$@"; do [ -f "$x" ] && files+=("$x"); done; }

  while IFS= read -r f; do
    case "$f" in
      thistelles/snippets.py)       add tests/test_snippets.py tests/test_palette_snippet_tag.py ;;
      thistelles/templates.py)      add tests/test_templates.py tests/test_palette_template.py ;;
      thistelles/capabilities.py|thistelles/editor_capabilities.py)
                                    add tests/test_capabilities.py ;;
      thistelles/keymap.py)         add tests/test_keymap.py tests/test_tok.py ;;
      thistelles/tok.py)            add tests/test_tok.py ;;
      thistelles/pipe.py)           add tests/test_pipe.py ;;
      thistelles/palette.py)        add tests/test_capabilities.py tests/test_palette_template.py \
                                        tests/test_palette_snippet_tag.py tests/test_keymap.py \
                                        tests/test_tok.py ;;
      thistelles/map/*)             add tests/test_map_selection.py tests/test_map_cache.py \
                                        tests/test_map_runtime.py tests/test_map_vision.py \
                                        tests/test_map_dsl.py tests/test_map_pin.py ;;
      thistelles/settings_window.py) add tests/test_pyobjc_selectors.py ;;
      thistelles/templates_window.py) add tests/test_templates_window.py ;;
      thistelles/main.py)           add tests/test_wiring.py tests/test_routing.py ;;
      thistelles/config.py)         add tests/test_wiring.py ;;
      tests/*)                      add "$f" ;;
    esac
  done <<< "$changed"

  if [ ${#files[@]} -eq 0 ]; then
    echo "改动没匹配到测试，按全量跑。" >&2
    return 2
  fi

  printf '相关的 %d 个测试文件：\n' "${#files[@]}" >&2
  printf '  %s\n' "${files[@]}" >&2
  printf '%s\n' "${files[@]}"
}

case "${1:-}" in
  all)
    exec "$PY" -m unittest discover -s tests
    ;;
  "")
    selected=$(select_by_change) || {
      code=$?
      [ "$code" = 2 ] && exec "$PY" -m unittest discover -s tests
      exit 0
    }
    exec "$PY" -m unittest $selected
    ;;
  *)
    exec "$PY" -m unittest "$@"
    ;;
esac
