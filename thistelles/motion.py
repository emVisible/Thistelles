"""呼出/消失动画的时长、位移和世代判断。

这里不 import AppKit，单测可以直接跑。真正的动画仍由视图层执行：
时长和位移都从这里读，panel 与 waveform 不再各写一套数。

判断依据（Emil）：出现用强 ease-out（先快后慢），消失比出现更短。
"""

# 面板：出现 0.18s、消失 0.14s。
PANEL_SHOW = 0.18
PANEL_HIDE = 0.14
# 录音条：出现 0.16s、消失 0.14s。
WAVE_SHOW = 0.16
WAVE_HIDE = 0.14
# 出现时起点比最终位置低多少 pt；消失时下移同样距离。
SLIDE = 8.0
# 强 ease-out 控制点：cubic-bezier(0.23, 1, 0.32, 1)。
CONTROL_POINTS = (0.23, 1.0, 0.32, 1.0)


def next_generation(current):
    """每次真正的出现或消失把世代加一。"""
    return int(current) + 1


def completion_may_settle(generation, current_generation, action_open, open_now):
    """完成回调能不能收尾。

    只有同时满足两点才收尾：
    1. 这还是自己那次动画（世代没被后面的出现/消失顶掉）；
    2. 窗口现在的开关状态仍符合这次动作想达到的状态。

    action_open: True 表示这是一次出现，False 表示一次消失。
    open_now: 当前实际的开关状态。

    这样旧的完成不会收尾，消失的完成不会把刚重新打开的窗口藏起来，
    出现的完成也不会在已经关上时把 alpha 留在 1。
    """
    if int(generation) != int(current_generation):
        return False
    return bool(open_now) == bool(action_open)


def timing_function():
    """强 ease-out 的 CAMediaTimingFunction；QuartzCore 不可用时返回 None。"""
    try:
        from QuartzCore import CAMediaTimingFunction

        return CAMediaTimingFunction.functionWithControlPoints____(*CONTROL_POINTS)
    except Exception:
        return None
