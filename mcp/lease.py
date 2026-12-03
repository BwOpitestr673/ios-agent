"""
手机租约：保证同一时刻只有一个进程/会话在操作 WDA。

背景：多个会话共用一个 WDA 会话，并发拉界面树会把 WDA 顶死（不报错，直接不响应）。
办法：谁要操作，先拿租约；拿不到就等一会儿，等不到就失败。

    phone.lease   {"owner": "pid", "expires": ts, "since": ts}

- TTL 内有效，每次操作自动续租
- 进程被杀 → 最多 TTL 秒后自动失效
- 读-改-写用 msvcrt 文件锁串行，避免两个进程同时抢到
"""
import json
import os
import time
from contextlib import contextmanager

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "phone.lease")
LOCK = os.path.join(HERE, "phone.lock")

TTL = float(os.environ.get("IOS_LEASE_TTL", "90"))
WAIT = float(os.environ.get("IOS_LEASE_WAIT", "10"))

try:
    import msvcrt
except ImportError:  # 非 Windows 兜底
    msvcrt = None


@contextmanager
def _mutex(timeout: float = 5.0):
    """短临界区，只保护读-改-写。"""
    if msvcrt is None:
        yield
        return
    f = open(LOCK, "a+b")
    end = time.time() + timeout
    got = False
    try:
        while time.time() < end:
            try:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                got = True
                break
            except OSError:
                time.sleep(0.03)
        if not got:
            raise TimeoutError("租约文件被占用")
        yield
    finally:
        if got:
            try:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        f.close()


def _me() -> str:
    return f"pid{os.getpid()}"


def _alive(owner: str) -> bool:
    """持有者进程还在吗？不在就允许立即接管。"""
    try:
        pid = int(str(owner).replace("pid", ""))
    except Exception:
        return True
    if pid == os.getpid():
        return True
    try:
        import psutil
        return psutil.pid_exists(pid)
    except Exception:
        return True


def _usable(d: dict, me: str) -> bool:
    return (d.get("owner") in (None, "", me)
            or float(d.get("expires", 0)) <= time.time()
            or not _alive(d.get("owner", "")))


def _read() -> dict:
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _write(d: dict) -> None:
    tmp = f"{PATH}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, PATH)


def holder() -> dict:
    d = _read()
    if float(d.get("expires", 0)) > time.time() and _alive(d.get("owner", "")):
        return d
    return {}


def remaining() -> int:
    d = holder()
    return int(float(d.get("expires", 0)) - time.time()) if d else 0


def acquire(timeout: float | None = None) -> bool:
    me = _me()
    wait = WAIT if timeout is None else timeout
    end = time.time() + wait
    while True:
        try:
            with _mutex():
                d = _read()
                now = time.time()
                if _usable(d, me):
                    d.setdefault("since", now)
                    d["owner"] = me
                    d["expires"] = now + TTL
                    _write(d)
                    return True
        except TimeoutError:
            pass
        if time.time() >= end:
            return False
        time.sleep(0.2)


def release() -> None:
    try:
        with _mutex():
            d = _read()
            if d.get("owner") == _me():
                os.remove(PATH)
    except Exception:
        pass


def summary() -> str:
    d = holder()
    if not d:
        return "空闲"
    if d.get("owner") == _me():
        return f"本会话持有（剩 {remaining()} 秒）"
    return f"{d.get('owner')} 持有（剩 {remaining()} 秒）"
