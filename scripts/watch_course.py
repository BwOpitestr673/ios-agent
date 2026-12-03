"""
看课脚本：进课 → 播 → 盯进度 → 卡住就点播放 → 播完退出。

用法:
    python scripts/watch_course.py --lesson 3.1
    python scripts/watch_course.py --lesson 3.1 --timeout 1800

退出码:
    0  播完
    2  遇到答题（脚本不猜答案，交给 agent/人处理）
    3  超时
    1  其他错误

设计说明（都是实测出来的）:
  - 知到切到后台会自动暂停，回来不会续播；播放键只在暂停时才出现在无障碍树里
  - 进度是 "MM:SS/MM:SS" 文本，播放中控件隐藏，只能靠这个判断
  - 播放器没有倍速控件（1x）
"""
import argparse
import re
import subprocess
import sys
import time
import os

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mcp"))
import server as ios  # noqa: E402

BID = "com.able-elec.WisdomTreeZs"
GO_IOS = r"D:\tools\ios\ios.exe"

POS_RE = re.compile(r'(?:value|name|label)="(\d{2}):(\d{2})/(\d{2}):(\d{2})"')
QUIZ_MARKERS = ("提交作答", "AI随堂练习", "单选题", "多选题", "判断题")
DONE_MARKERS = ("恭喜你又完成了一节视频的学习", "知识掌握度")


def source() -> str:
    return ios._source(force=True)


def position() -> tuple[int, int] | None:
    m = POS_RE.search(source())
    if not m:
        return None
    cur = int(m.group(1)) * 60 + int(m.group(2))
    total = int(m.group(3)) * 60 + int(m.group(4))
    return cur, total


def has(markers) -> bool:
    x = source()
    return any(k in x for k in markers)


def launch():
    subprocess.run([GO_IOS, "kill", f"--bundleid={BID}"], capture_output=True)
    time.sleep(1.5)
    ios.ios_launch(BID)


def enter_lesson(lesson: str) -> bool:
    """在课程页找到课节并进入播放器。"""
    for name in (f"{lesson} ", lesson):
        rows = ios.ios_elements(limit=60)
        hit = next((l for l in rows.splitlines() if name in l), None)
        if hit:
            label = hit.split("|")[2].strip()
            print(f"[进入] {label}")
            ios.ios_tap(text=label)
            time.sleep(4)
            # 流量确认框
            if "54M流量" in source() or "流量播放" in source():
                print("[确认] 使用流量播放")
                ios.ios_tap(text="54M流量")
                time.sleep(4)
            return True
    return False


def ensure_playing() -> bool:
    """暂停了就点中央播放键。"""
    x = source()
    if "WTCPlay Btn CenterPlay" in x:
        print("[恢复] 检测到暂停，点播放")
        ios.ios_tap(text="WTCPlay Btn CenterPlay")
        time.sleep(3)
        return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lesson", required=True, help="课节前缀，例如 3.1")
    ap.add_argument("--timeout", type=int, default=1800, help="最长等待秒数")
    ap.add_argument("--interval", type=float, default=10, help="轮询间隔")
    args = ap.parse_args()

    if not ios.ios_status().startswith("ready=True"):
        print("WDA 不在线，先跑 serve.ps1")
        return 1

    launch()
    if not enter_lesson(args.lesson):
        print(f"没找到课节 {args.lesson}（先把知到停在课程页）")
        return 1

    started = time.time()
    last_cur = -1
    stalled = 0
    print("[开始] 监控播放进度，Ctrl+C 退出")

    while time.time() - started < args.timeout:
        if has(DONE_MARKERS):
            print("[完成] 出现结课提示")
            return 0
        if has(QUIZ_MARKERS):
            print("[答题] 检测到随堂练习，需要人工/agent 处理")
            print(source()[:0])  # 占位
            return 2

        p = position()
        if p is None:
            stalled += 1
            if stalled >= 3:
                ensure_playing()
                stalled = 0
            time.sleep(args.interval)
            continue

        cur, total = p
        if cur != last_cur:
            print(f"[进度] {cur//60:02d}:{cur%60:02d}/{total//60:02d}:{total%60:02d}")
            last_cur = cur
            stalled = 0
        else:
            stalled += 1
            if stalled >= 3:
                ensure_playing()
                stalled = 0

        if cur >= total - 1:
            print("[完成] 播放到末尾")
            time.sleep(3)
            return 0

        time.sleep(args.interval)

    print("[超时] 超过设定时长")
    return 3


if __name__ == "__main__":
    sys.exit(main())
