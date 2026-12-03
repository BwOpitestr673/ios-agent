"""
防止 iPhone 空闲变暗：每隔 N 秒在界面"空点"位置轻点一下。

iOS 没有"禁止空闲变暗"的开关，只能靠注入一个无副作用的输入来重置计时。
默认点在导航栏标题处（实测不触发任何操作），不同 App 若该位置有按钮，
用 --x/--y 换一个安全点。

用法:
    python scripts/keepawake.py                 # 每 25 秒点一下
    python scripts/keepawake.py --interval 15
    python scripts/keepawake.py --x 195 --y 838 # 换到底部 home 指示条区域
"""
import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "mcp"))
import server as ios  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=float, default=25, help="间隔秒数，默认 25")
    ap.add_argument("--x", type=float, default=195, help="点击 x，默认屏幕水平中心")
    ap.add_argument("--y", type=float, default=68, help="点击 y，默认导航栏标题处")
    ap.add_argument("--count", type=int, default=0, help="点几次后退出，0 表示一直跑")
    args = ap.parse_args()

    if not ios.ios_status().startswith("ready=True"):
        print("WDA 不在线，先跑 serve.ps1", flush=True)
        return 1

    print(f"每 {args.interval:.0f} 秒点一下 ({args.x:.0f}, {args.y:.0f})，Ctrl+C 退出", flush=True)
    fails = 0
    done = 0
    while True:
        try:
            ios.ios_tap(x=args.x, y=args.y)
            fails = 0
            done += 1
            print(f"[{time.strftime('%H:%M:%S')}] 第 {done} 次", flush=True)
            if args.count and done >= args.count:
                break
        except KeyboardInterrupt:
            break
        except Exception as e:
            fails += 1
            print(f"[{time.strftime('%H:%M:%S')}] 失败({fails}): {str(e)[:80]}")
            if fails >= 5:
                print("连续失败，退出")
                return 1
            time.sleep(5)
        time.sleep(args.interval)
    return 0


if __name__ == "__main__":
    sys.exit(main())
