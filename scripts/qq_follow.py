"""
在 QQ 聊天窗口里等新消息：有新消息立即返回，超时返回 1。

只读，不发送任何东西。用法:
    python scripts/qq_follow.py --seconds 180
    python scripts/qq_follow.py --seconds 180 --interval 6

退出码: 0 有新消息 / 1 超时 / 2 不在聊天页
"""
import argparse
import re
import sys
import time
import os

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mcp"))
import server as ios  # noqa: E402

BUBBLE = re.compile(r'XCUIElementTypeOther[^>]*name="NTAIORich')


def bubbles() -> int:
    return len(BUBBLE.findall(ios._source(force=True)))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=180)
    ap.add_argument("--interval", type=float, default=6)
    args = ap.parse_args()

    if "聊天设置" not in ios._source(force=True):
        print("不在聊天页")
        return 2

    base = bubbles()
    print(f"[监听] 起始气泡数 {base}，最多等 {args.seconds:.0f}s")
    end = time.time() + args.seconds
    while time.time() < end:
        time.sleep(args.interval)
        n = bubbles()
        if n != base:
            print(f"[新消息] 气泡数 {base} -> {n}")
            return 0
    print("[超时] 没有新消息")
    return 1


if __name__ == "__main__":
    sys.exit(main())
