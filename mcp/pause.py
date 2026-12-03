"""暂停开关：暂停期间拒绝一切动作类操作（读屏仍然允许）。

用途：你要用别的会话操作手机时，先 ios_pause(30)，巡检就会自动让路。
"""
import json
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "pause.json")


def _load() -> dict:
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def until() -> float:
    return float(_load().get("until", 0))


def paused() -> bool:
    return until() > time.time()


def remaining() -> int:
    return max(int((until() - time.time()) // 60), 0)


def pause(minutes: float) -> float:
    end = time.time() + minutes * 60
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump({"until": end}, f)
    return end


def resume() -> None:
    try:
        os.remove(PATH)
    except OSError:
        pass


def summary() -> str:
    if paused():
        return f"已暂停，还剩约 {remaining()} 分钟"
    return "未暂停"
