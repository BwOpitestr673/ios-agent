"""
iPhone 控制 MCP server（走 WebDriverAgent，不需要 Mac、不需要 Appium）

前置条件：
  .\\scripts\\serve.ps1 -BundleId <id> 已跑通，http://127.0.0.1:8100/status 返回 ready

设计要点（都是实测出来的）：
  - 复用一条 HTTP 长连接，省掉每次建连
  - 界面树缓存 1.5 秒：连续"看→点"不会拉两遍
  - 找元素用 predicate string（比 xpath 快约 30%）
  - ios_actions 一次调用连做多步，省掉模型的来回开销
"""
import base64
import json
import os
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from typing import Any

import requests
from mcp.server.fastmcp import FastMCP, Image

WDA = os.environ.get("IOS_WDA_URL", "http://127.0.0.1:8100")
SESSION_FILE = os.path.join(os.path.dirname(__file__), ".session")
TTL = float(os.environ.get("IOS_SNAPSHOT_TTL", "1.5"))
IDLE = float(os.environ.get("IOS_IDLE_TIMEOUT", "60"))

mcp = FastMCP(
    "ios-agent",
    instructions=(
        "操作 iPhone 时优先用元素而非截图：先 ios_elements 拿文字和坐标，"
        "再 ios_tap(text=...) 点击。要读全屏完整文字（不截断）用 ios_screen_text；"
        "截图（ios_screen）只在元素树为空或纯图形界面"
        "（游戏、画布、视频）时才用，因为它更慢也更耗 token。"
        "坐标一律是**逻辑点**（iPhone 12 是 390×844），截图是 3 倍像素，照截图填的数要除以 3；"
        "越界坐标点了不生效，还可能把后面的输入挂死。"
        "连续多步用 ios_actions 一次下发；等界面变化用 ios_wait_for 而不是盲目 sleep。"
        "往 Flutter/WebView 输入框填中文：直接 ios_type 会被拒绝（setValue 会把 WDA 卡死），"
        "改用 ios_paste_into(text)：自己定位输入框、写剪贴板、用系统「粘贴」菜单贴进去并读回校验。"
        "**发消息优先用 ios_send(text)**：中英自动选路径，内部完成定位/输入/发送/校验，"
        "默认还会等回复并把正文返回（wait=False 只发不等）。"
        "要直接发出去就加 send=True，省掉一次往返。约 15 秒，不用先 ios_elements 拿坐标。"
        "发完之后用 ios_wait_reply 等 AI 回完（会直接把回复内容返回），不要用 sleep 硬等。"
        "所有调用都超时（Read timed out）说明 WDA 卡死了，用 ios_restart 重启链路。"
    ),
)

_http = requests.Session()
_sess: str | None = None
_cache: tuple[float, str] | None = None
_fg_cache: tuple[float, dict] | None = None
_guard_xml: tuple[float, str] | None = None
_SIZE: tuple[float, float] | None = None
# 发送动作发生前的回复区指纹，供随后单独调用 wait_reply 时当基线用
_last_send_base: tuple[float, Any] | None = None
_last_used = 0.0


def _session(renew: bool = False) -> str:
    global _sess, _last_used
    now = time.time()
    # 空闲太久就结束会话：iOS 的“Automation Running”提示只在会话期间显示
    if _sess and not renew and IDLE > 0 and now - _last_used > IDLE:
        try:
            _http.delete(f"{WDA}/session/{_sess}", timeout=4)
        except Exception:
            pass
        _sess = None
    if _sess and not renew:
        _last_used = now
        return _sess
    _last_used = now
    if not renew and os.path.exists(SESSION_FILE):
        sid = open(SESSION_FILE).read().strip()
        try:
            if _http.get(f"{WDA}/session/{sid}/window/size", timeout=4).status_code == 200:
                _sess = sid
                return sid
        except Exception:
            pass
    r = _http.post(f"{WDA}/session", json={"capabilities": {"alwaysMatch": {}}}, timeout=60)
    data = r.json()
    sid = data.get("sessionId") or data["value"]["sessionId"]
    _sess = sid
    open(SESSION_FILE, "w").write(sid)
    # 关掉"等界面静止"，动态页面上能省几百毫秒
    try:
        _http.post(f"{WDA}/session/{sid}/appium/settings",
                   json={"settings": {"waitForQuiescence": False,
                                      "animationCoolOffTimeout": 0,
                                      "useFirstMatch": True}},
                   timeout=10)
    except Exception:
        pass
    return sid


def _req(method: str, path: str, **kw) -> Any:
    timeout = kw.pop("timeout", 60)
    r = None
    for attempt in (0, 1):
        sid = _session(renew=(attempt == 1))
        r = _http.request(method, f"{WDA}/session/{sid}{path}", timeout=timeout, **kw)
        dead = r.status_code == 404 and ("Session does not exist" in r.text or "invalid session id" in r.text)
        if dead and attempt == 0:
            globals()["_sess"] = None
            continue
        break
    if r.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
    try:
        return r.json().get("value")
    except Exception:
        return r.text


def _source(force: bool = False) -> str:
    global _cache
    now = time.time()
    if not force and _cache and now - _cache[0] < TTL:
        return _cache[1]
    xml = _req("GET", "/source", timeout=60)
    _cache = (now, xml)
    return xml


def _invalidate():
    global _cache, _fg_cache, _guard_xml
    _cache = None
    _fg_cache = None
    _guard_xml = None


# ---------------- 访问策略 ----------------
import policy as pol  # noqa: E402
import budget  # noqa: E402
import pause  # noqa: E402
import lease  # noqa: E402
import functools  # noqa: E402

_depth = 0


def _leased(fn):
    """同一时刻只允许一个进程操作手机。返回内部自己持有则直接放行（重入）。"""
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        global _depth
        if _depth > 0:
            _depth += 1
            try:
                return fn(*a, **kw)
            finally:
                _depth -= 1
        if not lease.acquire():
            raise RuntimeError(
                f"手机正被另一个会话使用（剩 {lease.remaining()} 秒），稍后再试")
        _depth = 1
        try:
            return fn(*a, **kw)
        finally:
            _depth = 0
            lease.release()
    return wrapper


def _chat_partner() -> str | None:
    """在 QQ 聊天页时返回对方名字，否则 None。"""
    try:
        xml = _source()
        if "聊天设置" not in xml:
            return None
        root = ET.fromstring(xml)
    except Exception:
        return None
    for el in root.iter("XCUIElementTypeStaticText"):
        try:
            x = float(el.get("x", 0)); y = float(el.get("y", 999))
            w = float(el.get("width", 0))
        except ValueError:
            continue
        if 40 <= y <= 95 and x > 20 and w > 0:
            nm = (el.get("name") or "").strip()
            if nm and "C2CAIOChat" not in nm:
                return nm
    return None


def _foreground() -> dict:
    global _fg_cache
    now = time.time()
    if _fg_cache and now - _fg_cache[0] < 1.0:
        return _fg_cache[1]
    try:
        d = _http.get(f"{WDA}/session/{_session()}/wda/activeAppInfo", timeout=10).json().get("value") or {}
    except Exception:
        d = {}
    _fg_cache = (now, d)
    return d


def _alert_buttons() -> list[str] | None:
    """界面上有系统弹窗时，返回它的按钮文字；没有返回 None。"""
    try:
        root = ET.fromstring(_source())
    except Exception:
        return None
    for el in root.iter():
        if el.tag == "XCUIElementTypeAlert":
            btns = []
            for b in el.iter():
                if b.tag in ("XCUIElementTypeButton", "XCUIElementTypeLink"):
                    nm = (b.get("name") or b.get("label") or "").strip()
                    if nm:
                        btns.append(nm)
            return btns
    return None


def _guard(kind: str = "action", text: str = "") -> str | None:
    """返回拒绝原因；None 表示放行。kind 决定检查强度。"""
    global _guard_xml
    if pol.disabled():
        return None
    if kind in ("action", "input", "longpress") and pause.paused():
        return f"⛔ 手机已暂停操作（还剩约 {pause.remaining()} 分钟），等主人解除后再试。"
    fg = _foreground()
    why = pol.check_app(fg.get("bundleId", ""), fg.get("name", ""))
    if why:
        return f"⛔ 已拦截：当前前台 {why}。先用 ios_home 离开。"
    if text:
        why = pol.check_action_text(text)
        if why:
            return f"⛔ 已拦截：{why}。"
    try:
        xml = _source()
        _guard_xml = (time.time(), xml)      # 给同一轮后续步骤复用，省一次 1.4 秒的树读取
        why = pol.check_screen(xml)
        if why:
            return f"⛔ 已拦截：{why}。"
        if kind == "input":
            why = pol.check_input_screen(xml)
            if why:
                return f"⛔ 已拦截：{why}。"
            # 回复额度：非主人联系人按次数限流
            if "tencent.mqq" in fg.get("bundleId", ""):
                partner = _chat_partner()
                if partner and not pol.is_owner(partner) and budget.blocked(partner):
                    return ("⛔ 「%s」今天已回复 %d 次，达到每日上限 %d，不再回复。"
                            % (partner, budget.count(partner), budget.LIMIT))
        if kind in ("action", "input"):
            btns = _alert_buttons()
            if btns is not None:
                safe = pol.alert_safe_buttons()
                if not (text and any(s in text for s in safe)):
                    opts = " / ".join(btns[:6]) or "（读不到按钮）"
                    return ("⛔ 检测到系统弹窗，需人工确认。"
                            f"弹窗按钮：{opts}。"
                            f"只允许点「{'」「'.join(safe[:4])}」这类否定项；"
                            "需要授权的话，请让用户手动处理。")
        why = pol.check_app_action(fg.get("bundleId", ""), text, kind, xml) if kind in ("action", "input") else None
        if why:
            return f"⛔ 已拦截：{why}。"
    except Exception:
        pass
    return None


def _find(text: str) -> str | None:
    """一次 predicate 查询同时匹配 name / label，返回元素 id。"""
    pred = f'name == "{text}" OR label == "{text}"'
    try:
        els = _req("POST", "/elements", json={"using": "predicate string", "value": pred}, timeout=30) or []
        if els:
            return els[0]["ELEMENT"]
    except Exception:
        pass
    return None


def _center_from_cache(text: str) -> tuple[float, float] | None:
    """在缓存的树里按文字找中心点，省一次服务端查询。"""
    try:
        root = ET.fromstring(_source())
    except Exception:
        return None
    for el in root.iter():
        nm = (el.get("name") or "")
        lb = (el.get("label") or "")
        if text in nm or text in lb:
            try:
                x, y = float(el.get("x", 0)), float(el.get("y", 0))
                w, h = float(el.get("width", 0)), float(el.get("height", 0))
            except ValueError:
                continue
            if w > 0 and h > 0:
                return x + w / 2, y + h / 2
    return None


def _tap_xy(x: float, y: float):
    _req("POST", "/actions", json={"actions": [{
        "type": "pointer", "id": "finger1", "parameters": {"pointerType": "touch"},
        "actions": [
            {"type": "pointerMove", "duration": 0, "x": int(x), "y": int(y)},
            {"type": "pointerDown", "button": 0},
            {"type": "pause", "duration": 60},
            {"type": "pointerUp", "button": 0},
        ]}]})
    _invalidate()


def _screen_size() -> tuple[float, float]:
    """屏幕逻辑尺寸（WDA 的坐标单位，不是截图像素）。"""
    global _SIZE
    if _SIZE:
        return _SIZE
    try:
        d = _req("GET", "/window/size", timeout=10)
        _SIZE = (float(d["width"]), float(d["height"]))
    except Exception:
        _SIZE = (390.0, 844.0)
    return _SIZE


def _xy_problem(x: float, y: float) -> str | None:
    """坐标越界检查。越界的点击不生效，还可能把后续输入挂死。"""
    w, h = _screen_size()
    if 0 <= x <= w and 0 <= y <= h:
        return None
    return (f"⛔ 坐标 ({x:.0f}, {y:.0f}) 超出屏幕 {w:.0f}×{h:.0f}，点了也不会生效。\n"
            f"WDA 用的是逻辑点；截图是 3 倍像素（{w*3:.0f}×{h*3:.0f}），照截图填的数要除以 3。\n"
            "优先用 ios_tap(text=\"按钮文字\")，或直接用 ios_elements 返回的坐标。")


def _input_ready() -> bool:
    """输入框有没有真正拿到焦点。

    判据：软键盘在，或者有一个 focused 的**文本类**控件（接硬件键盘时软键盘会隐藏）。
    没焦点就发 HID 按键，WDA 会一直等，最后整条链路无响应。
    """
    try:
        xml = _source()
    except Exception:
        return False
    if "XCUIElementTypeKeyboard" in xml:
        return True
    NATIVE = {"XCUIElementTypeTextField", "XCUIElementTypeTextView",
              "XCUIElementTypeSearchField", "XCUIElementTypeSecureTextField"}
    try:
        root = ET.fromstring(xml)
    except Exception:
        return False
    for e in root.iter():
        if e.get("focused") == "true" and e.tag in NATIVE:
            return True
    return False


def _press_xy(x: float, y: float, ms: int = 900):
    """在 (x, y) 按住 ms 毫秒。

    用 WDA 自带的 touchAndHold：实测每次都生效。
    早先用 W3C /actions 手搓按压，第一次长按必被系统吃掉，
    害得每个菜单都要重按一遍（多花 1 秒多，还容易点空）。
    """
    try:
        _req("POST", "/wda/touchAndHold",
             json={"x": int(x), "y": int(y), "duration": round(ms / 1000.0, 2)},
             timeout=20)
    except Exception:
        _req("POST", "/actions", json={"actions": [{
            "type": "pointer", "id": "finger1", "parameters": {"pointerType": "touch"},
            "actions": [
                {"type": "pointerMove", "duration": 0, "x": int(x), "y": int(y)},
                {"type": "pointerDown", "button": 0},
                {"type": "pause", "duration": int(ms)},
                {"type": "pointerUp", "button": 0},
            ]}]})
    _invalidate()


def _menu_click(text: str, tries: int = 5, gap: float = 0.2, settle: float = 0.35) -> bool:
    """点系统编辑菜单里的一项。

    用 predicate 查元素（约 0.18s）比拉整棵界面树（约 1s）快得多；
    settle 是等菜单弹出的动画落定，点太早会落空。
    """
    if settle:
        time.sleep(settle)
    for _ in range(tries):
        eid = _find(text)
        if eid:
            try:
                r = _req("GET", f"/element/{eid}/rect", timeout=15)
            except Exception:
                r = None
            if r:
                _tap_xy(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2)
                return True
        time.sleep(gap)
    return False


def _input_box_rect() -> tuple[float, float, float, float] | None:
    """当前界面输入框的矩形 (x, y, w, h)。

    优先认占位符（「发消息」「说点什么」…），其次取最靠下、
    高度不像整页文本的那个输入控件。省掉模型每次先拉元素树的开销。
    """
    try:
        # 同一轮里 guard 刚读过树，直接复用，省一次 1.4 秒
        if _guard_xml and time.time() - _guard_xml[0] < 10:
            root = ET.fromstring(_guard_xml[1])
        else:
            root = ET.fromstring(_source())
    except Exception:
        return None

    def rect_of(el):
        try:
            x = float(el.get("x", 0) or 0)
            y = float(el.get("y", 0) or 0)
            w = float(el.get("width", 0) or 0)
            h = float(el.get("height", 0) or 0)
        except ValueError:
            return None
        if w <= 0 or h <= 0:
            return None
        sw, sh = _screen_size()
        # 收起的侧边栏还在树里，坐标会跑到屏幕外（比如 x=507），必须排除
        if not (0 <= x + w / 2 <= sw and 0 <= y + h / 2 <= sh):
            return None
        return (x, y, w, h)

    PH = ("发消息", "说点什么", "输入消息", "发送消息", "问点什么", "Message")
    for el in root.iter():
        if el.tag not in ("XCUIElementTypeStaticText", "XCUIElementTypeOther",
                          "XCUIElementTypeTextView", "XCUIElementTypeTextField"):
            continue
        nm = (el.get("name") or el.get("label") or el.get("value") or "")
        if not nm or len(nm) > 20:
            continue
        if any(p in nm for p in PH):
            r = rect_of(el)
            if r:
                return r

    best = None
    for el in root.iter():
        if el.tag not in ("XCUIElementTypeTextView", "XCUIElementTypeTextField",
                          "XCUIElementTypeSearchField"):
            continue
        try:
            y = float(el.get("y", 0) or 0)
            w = float(el.get("width", 0) or 0)
            h = float(el.get("height", 0) or 0)
        except ValueError:
            continue
        if w < 120 or h < 18 or h > 320:
            continue          # 整页正文、长消息气泡之类不算输入框
        r = rect_of(el)
        if r and (best is None or y > best[0]):
            best = (y, r)
    return best[1] if best else None


def _find_input_box() -> tuple[float, float] | None:
    """输入框中心点。"""
    r = _input_box_rect()
    if not r:
        return None
    return (r[0] + r[2] / 2, r[1] + r[3] / 2)


def _tree() -> ET.Element | None:
    """拉一次完整界面树，失败返回 None。"""
    try:
        return ET.fromstring(_source(force=True))
    except Exception:
        return None


def _keyboard_up() -> bool:
    """软键盘是不是已经在屏幕上（命中缓存，几乎不花时间）。"""
    try:
        return "XCUIElementTypeKeyboard" in _source()
    except Exception:
        return False


def _find_in_tree(root, name: str, prefer=("XCUIElementTypeButton",)) -> tuple[float, float] | None:
    """在树里按名字找元素，优先按钮类，返回中心点。"""
    if root is None:
        return None
    hits = []
    for el in root.iter():
        nm = (el.get("name") or el.get("label") or "").strip()
        if nm != name:
            continue
        try:
            x = float(el.get("x", 0) or 0)
            y = float(el.get("y", 0) or 0)
            w = float(el.get("width", 0) or 0)
            h = float(el.get("height", 0) or 0)
        except ValueError:
            continue
        if w <= 0 or h <= 0:
            continue
        hits.append((1 if el.tag in prefer else 0, x + w / 2, y + h / 2))
    if not hits:
        return None
    hits.sort(key=lambda t: t[0], reverse=True)
    return (hits[0][1], hits[0][2])


SEND_LABELS = ("发送", "Send")


def _send_button(root=None):
    """找「发送」按钮。Kelivo 是英文 Send，DeepSeek 是「发送」。"""
    if root is None:
        root = _tree()
    for name in SEND_LABELS:
        c = _find_in_tree(root, name)
        if c:
            return c
    return None


def _has_leftover(x: float | None = None, y: float | None = None) -> bool:
    """输入框里是不是还有没发出去的字。

    能读到 value 就直接看；读不到（Flutter / Kelivo）就看**有没有「发送」按钮**——
    这类 App 都是「有内容才出现发送键」，所以它就是一个可靠的残留信号。
    """
    if x is not None and y is not None:
        t = _textview_at(x, y)
        if t and t.strip():
            return True
    return _send_button() is not None


def _textview_at(x: float, y: float, root=None) -> str | None:
    """(x, y) 落在哪个输入框里，返回它的当前文本（取面积最小的那个）。

    Flutter 里输入框有时是 TextField 而不是 TextView（Kelivo 就是），两个都查。
    """
    if root is None:
        root = _tree()
    if root is None:
        return None
    best = None
    for tag in ("XCUIElementTypeTextView", "XCUIElementTypeTextField"):
        for el in root.iter(tag):
            try:
                ex, ey = float(el.get("x", 0) or 0), float(el.get("y", 0) or 0)
                ew, eh = float(el.get("width", 0) or 0), float(el.get("height", 0) or 0)
            except ValueError:
                continue
            if ex <= x <= ex + ew and ey <= y <= ey + eh:
                area = ew * eh
                if best is None or area < best[0]:
                    best = (area, el.get("value") or "")
    return best[1] if best else None


def _wait_fg(bundle: str, timeout: float = 6.0) -> bool:
    """等某个 App 到前台。比固定 sleep 快，也不会等过头。"""
    global _fg_cache
    t0 = time.time()
    while time.time() - t0 < timeout:
        _fg_cache = None
        if _foreground().get("bundleId") == bundle:
            return True
        time.sleep(0.2)
    return False


def _launch_soft(bundle: str, wait: float = 8.0) -> bool:
    """启动 App，但**不信任 `/wda/apps/launch` 的返回**。

    这个接口要等 App 完全空闲才肯返回，备忘录这类加载慢的会直接超时
    （`read timeout=30`），可 App 其实已经在起来了。所以超时按成功处理，
    再用「前台到底是谁」来确认。
    """
    try:
        _req("POST", "/wda/apps/launch", json={"bundleId": bundle}, timeout=12)
    except Exception:
        _invalidate()
    return _wait_fg(bundle, wait)


def _note_body() -> tuple[str, float, float, float, float, str] | None:
    """备忘录正文：(元素 id, x, y, 宽, 高, 当前文本)。"""
    try:
        els = _req("POST", "/elements",
                   json={"using": "class name", "value": "XCUIElementTypeTextView"},
                   timeout=20) or []
    except Exception:
        els = []
    for e in els:
        try:
            r = _req("GET", f"/element/{e['ELEMENT']}/rect", timeout=15)
        except Exception:
            continue
        if float(r.get("width", 0)) >= 380 and float(r.get("height", 0)) >= 300:
            try:
                v = _req("GET", f"/element/{e['ELEMENT']}/attribute/value", timeout=15)
            except Exception:
                v = ""
            return (e["ELEMENT"], float(r["x"]), float(r["y"]),
                    float(r["width"]), float(r["height"]), v or "")
    return None


def _long_press_menu(x: float, y: float, item: str, rounds: int = 5) -> bool:
    """长按 (x, y) 直到菜单里出现 item 并点掉它。

    WDA 的第一次长按经常被系统吃掉，第二次才生效，所以连按；
    中间不要点屏幕，点了会把这个状态重置掉。
    """
    for _ in range(rounds):
        _press_xy(x, y, 900)
        if _menu_click(item, tries=2, gap=0.15, settle=0.3):
            return True
        time.sleep(0.2)
    return False


def _select_all(mx: float, my: float) -> bool:
    """在备忘录里「全选」。

    长按右侧页边距会弹「选择 / 全选 / 粘贴」，跟文本多长无关；
    按在文字上则只会选中一个词。
    """
    return _long_press_menu(mx, my, "全选")


def _swipe_xy(x1: float, y1: float, x2: float, y2: float, ms: int = 250):
    """内滑动手势（不走 guard，供备忘录中转这类系统 App 使用）。"""
    _req("POST", "/actions", json={"actions": [{
        "type": "pointer", "id": "finger1", "parameters": {"pointerType": "touch"},
        "actions": [
            {"type": "pointerMove", "duration": 0, "x": int(x1), "y": int(y1)},
            {"type": "pointerDown", "button": 0},
            {"type": "pause", "duration": 30},
            {"type": "pointerMove", "duration": ms, "x": int(x2), "y": int(y2)},
            {"type": "pointerUp", "button": 0},
        ]}]}, timeout=15)
    _invalidate()


def _notes_back() -> bool:
    """点备忘录左上角的返回键，回到笔记列表。

    不用左缘滑动：在编辑器里那个手势会被正文的滚动/选择手势吃掉。
    左上角按钮位置固定（x<120, 40≤y≤110），跟语言无关。
    """
    root = _tree()
    if root is None:
        return False
    hit = None
    for el in root.iter("XCUIElementTypeButton"):
        try:
            x = float(el.get("x", 0) or 0)
            y = float(el.get("y", 0) or 0)
            w = float(el.get("width", 0) or 0)
            h = float(el.get("height", 0) or 0)
        except ValueError:
            continue
        if w <= 0 or h <= 0:
            continue
        if x < 120 and 40 <= y <= 110:
            hit = (x + w / 2, y + h / 2)
            break
    if not hit:
        return False
    _tap_xy(*hit)
    time.sleep(0.8)
    return True


def _blank_note() -> tuple[str, float, float, float, float, str] | None:
    """拿一篇**空白**备忘录当草稿纸。

    绝不写入任何已有内容的笔记：打开的是用户的笔记就退回列表另开一篇。
    返回 (元素 id, x, y, w, h, 文本)，文本保证为空字符串。
    """
    body = _note_body()
    if body and not body[5].strip():
        return body
    for _ in range(4):
        if body:                       # 编辑器里是已有内容 → 退出去，一个字都不碰
            if not _notes_back():
                return None
            body = _note_body()
            continue
        c = None
        for name in ("新建", "Compose", "新备忘录", "New Note"):
            c = _find_in_tree(_tree(), name)
            if c:
                break
        if c:
            _tap_xy(*c)
            time.sleep(0.9)
            body = _note_body()
            if body and not body[5].strip():
                return body
            continue
        # 列表里也没有「新建」：可能停在「最近删除」这类文件夹，再退一级
        if not _notes_back():
            return None
        body = _note_body()
    return None


def _fill_clipboard(text: str) -> str:
    """借备忘录把文本塞进系统剪贴板：新建空白笔记 → 写入 → 全选 → 拷贝。"""
    if not _launch_soft("com.apple.mobilenotes", 12):
        return "备忘录没切到前台"
    body = _blank_note()
    if not body:
        return ("⛔ 备忘录里拿不到空白草稿（不会覆盖你已有的笔记）。"
                "请打开备忘录手动新建一篇空笔记再重试")
    eid, bx, by, bw, bh, _old = body
    # 右侧页边距：长按不会选中词，直接弹「选择 / 全选 / 粘贴」，跟文本多长无关
    mx, my = bx + bw - 12, by + bh / 2
    try:
        _req("POST", f"/element/{eid}/value",
             json={"text": text, "value": list(text)}, timeout=25)
    except Exception as e:
        _invalidate()
        return f"写入中转笔记失败: {e}"
    _invalidate()
    if not _select_all(mx, my):
        return "选中新文本失败"
    if not _menu_click("拷贝", tries=6, settle=0.4):
        return "没找到「拷贝」菜单"
    time.sleep(0.25)
    # 这篇是确认过「写之前是空的」才写的草稿，清空是安全的
    try:
        k = _find("delete")
        if k:
            r = _req("GET", f"/element/{k}/rect", timeout=15)
            _tap_xy(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2)
    except Exception:
        pass
    time.sleep(0.2)
    return "已写入剪贴板"


@mcp.tool(name="status")
def ios_status() -> str:
    """检查 WDA 是否在线，返回设备与 WDA 版本。"""
    try:
        d = _http.get(f"{WDA}/status", timeout=5).json()["value"]
        dev = d.get("device")
        dev = dev if isinstance(dev, str) else (dev or {}).get("name")
        return (f"ready={d.get('ready')} state={d.get('state')}\n"
                f"WDA={d.get('build', {}).get('version')} "
                f"iOS={d.get('os', {}).get('version')} model={dev}\n"
                f"暂停状态: {pause.summary()}\n"
                f"租约: {lease.summary()}")
    except Exception as e:
        return f"WDA 不可用: {e}\n（如果是超时或 Read timed out，用 ios_restart 重启链路）"


@mcp.tool(name="restart")
def ios_restart(bundle_id: str = "") -> str:
    """WDA 卡死（所有调用都超时）时重启整条链路。

    直接用 go-ios 起进程，不走 PowerShell——用 subprocess 调 serve.ps1 会挂住：
    `ios runwda` / `ios forward` 是常驻进程，会继承父进程的管道句柄，
    `capture_output` 就得等它们退出才返回，等于永远不返回。

    杀 ios.exe → 重挂开发者镜像 → 拉起 WDA → 转发 8100。约 20–60 秒。
    """
    global _sess, _cache, _fg_cache, _guard_xml, _SIZE
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    exe = os.environ.get("IOS_EXE", r"D:\tools\ios\ios.exe")
    root = os.path.dirname(exe)
    udid = os.environ.get("IOS_UDID", "00008101-000D29C41151003A")
    bundle = (bundle_id or os.environ.get("IOS_WDA_BUNDLE", "")
              or "com.facebook.WebDriverAgentRunner.xctrunner.Q2C9U5CQWJ")
    if not os.path.isfile(exe):
        return f"⛔ 找不到 go-ios: {exe}"
    logs = os.path.join(here, "logs")
    os.makedirs(logs, exist_ok=True)

    # 1) 杀掉旧的 ios.exe（forward / runwda 都在里面）
    killed = 0
    try:
        import psutil
        for p in psutil.process_iter(["pid", "name"]):
            if (p.info.get("name") or "").lower() == "ios.exe":
                try:
                    p.kill()
                    killed += 1
                except Exception:
                    pass
    except Exception:
        pass
    time.sleep(1.5)

    def spawn(args, tag):
        out = open(os.path.join(logs, f"{tag}.log"), "wb")
        err = open(os.path.join(logs, f"{tag}.err"), "wb")
        return subprocess.Popen([exe] + args, cwd=root,
                                stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                creationflags=0x08000000)   # CREATE_NO_WINDOW

    # 2) 开发者镜像
    try:
        img = subprocess.run([exe, "image", "auto", f"--udid={udid}"],
                             cwd=root, capture_output=True, text=True, timeout=120)
    except Exception as e:
        return f"⛔ 挂载开发者镜像失败: {e}"

    # 3) WDA + 端口转发
    wda = spawn(["runwda", f"--udid={udid}", f"--bundleid={bundle}",
                 f"--testrunnerbundleid={bundle}",
                 "--xctestconfig=WebDriverAgentRunner.xctest"], "wda")
    fwd = spawn(["forward", "8100", "8100", f"--udid={udid}"], "forward")

    # 4) 等就绪
    deadline = time.time() + 90
    state = ""
    while time.time() < deadline:
        if wda.poll() is not None:
            break
        try:
            d = _http.get(f"{WDA}/status", timeout=3).json().get("value", {})
            if d.get("ready"):
                state = d.get("state", "")
                break
        except Exception:
            pass
        time.sleep(2)

    _sess = None
    _cache = None
    _fg_cache = None
    _guard_xml = None
    _SIZE = None

    if state:
        return (f"✅ WDA 已重启（state={state}）\n"
                f"pid wda={wda.pid} forward={fwd.pid}，杀掉旧进程 {killed} 个")
    hint = ""
    try:
        err = open(os.path.join(logs, "wda.err"), encoding="utf-8", errors="replace").read()
        err = err.strip().splitlines()[-3:]
        hint = "\n" + "\n".join(err)
    except Exception:
        pass
    return ("⛔ WDA 没起来。常见原因：手机锁屏 / 签名过期 / bundle id 不对\n"
            f"日志: {logs}\\wda.log，wda.err{hint}")


@mcp.tool(name="screen")
@_leased
def ios_screen() -> Image:
    """截取当前屏幕。返回图片的坐标就是点击坐标（逻辑点）。"""
    why = _guard(kind="view")
    if why:
        raise RuntimeError(why)
    b64 = _req("GET", "/screenshot")
    return Image(data=base64.b64decode(b64), format="png")


@mcp.tool(name="elements")
@_leased
def ios_elements(visible_only: bool = True, limit: int = 60) -> str:
    """列出界面元素：序号 | 类型 | 文字 | 中心坐标。1.5 秒内重复调用走缓存。"""
    why = _guard(kind="view")
    if why:
        return why
    root = ET.fromstring(_source())
    rows, idx = [], 0
    for el in root.iter():
        name = (el.get("name") or el.get("label") or "").strip()
        if not name:
            continue
        if visible_only and el.get("visible") == "false":
            continue
        try:
            x, y = float(el.get("x", 0)), float(el.get("y", 0))
            w, h = float(el.get("width", 0)), float(el.get("height", 0))
        except ValueError:
            continue
        if w <= 0 or h <= 0:
            continue
        idx += 1
        rows.append(f"{idx:2d} | {el.tag.replace('XCUIElementType',''):12s} | "
                    f"{name[:38]:38s} | ({x + w/2:.0f}, {y + h/2:.0f})")
        if idx >= limit:
            break
    return "\n".join(rows) or "（没有带标签的元素，用 ios_screen 看）"


def _count_if_sent(text: str, result: str) -> str:
    """QQ 里发出消息时自动计数。返回带计数的结果文案。"""
    try:
        if not text:
            return result
        is_send = ("发送" in text) or ("\n" in text)
        if not is_send:
            return result
        if "tencent.mqq" not in _foreground().get("bundleId", ""):
            return result
        partner = _chat_partner()
        if not partner or pol.is_owner(partner):
            return result
        s = budget.charge(partner)
        return f"{result}（「{s['contact']}」今日 {s['used']}/{s['limit']} 次）"
    except Exception:
        return result


@mcp.tool(name="tap")
@_leased
def ios_tap(text: str = "", x: float = -1, y: float = -1, index: int = 1) -> str:
    """点击。给 text 按文字找，否则用 x/y 坐标。"""
    text = pol.resolve_alias(text)
    why = _guard(text=text if isinstance(text, str) else "")
    if why:
        return why
    if text:
        eid = _find(text)
        if eid:
            # 先按元素中心点做真实触摸。Flutter 里很多「文字」只是行里的一个标签，
            # 无障碍 click 有时不触发父级手势（侧边栏点会话标题就踩过），坐标点更可靠。
            try:
                r = _req("GET", f"/element/{eid}/rect", timeout=15)
            except Exception:
                r = None
            sw, sh = _screen_size()
            if (r and 0 <= r["x"] + r["width"] / 2 <= sw
                    and 0 <= r["y"] + r["height"] / 2 <= sh):
                _tap_xy(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2)
                return _count_if_sent(text, f"已点击「{text}」")
            _req("POST", f"/element/{eid}/click", timeout=30)
            _invalidate()
            return _count_if_sent(text, f"已点击「{text}」")
        c = _center_from_cache(text)
        if c:
            _tap_xy(*c)
            return _count_if_sent(text, f"已点击「{text}」({c[0]:.0f}, {c[1]:.0f})")
        return f"没找到「{text}」"
    if x < 0 or y < 0:
        return "需要 text 或 x/y"
    bad = _xy_problem(x, y)
    if bad:
        return bad
    _tap_xy(x, y)
    return f"已点击 ({x:.0f}, {y:.0f})"


@mcp.tool(name="longpress")
@_leased
def ios_longpress(x: float = -1, y: float = -1, text: str = "", duration_ms: int = 900) -> str:
    """长按。给 text 就按文字找，否则用坐标。用于调出上下文菜单。"""
    why = _guard(kind="longpress")
    if why:
        return why
    tx, ty = x, y
    if text:
        eid = _find(text)
        if not eid:
            c = _center_from_cache(text)
            if not c:
                return f"没找到「{text}」"
            tx, ty = c
        else:
            r = _req("GET", f"/element/{eid}/rect")
            tx = r["x"] + r["width"] / 2
            ty = r["y"] + r["height"] / 2
    if tx < 0 or ty < 0:
        return "需要 text 或 x/y"
    bad = _xy_problem(tx, ty)
    if bad:
        return bad
    _press_xy(tx, ty, duration_ms)
    return f"已长按 ({tx:.0f}, {ty:.0f}) {duration_ms}ms"


@mcp.tool(name="swipe")
@_leased
def ios_swipe(x1: float, y1: float, x2: float, y2: float, duration_ms: int = 250) -> str:
    """从 (x1,y1) 滑到 (x2,y2)。"""
    why = _guard()
    if why:
        return why
    for x, y in ((x1, y1), (x2, y2)):
        bad = _xy_problem(x, y)
        if bad:
            return bad
    _req("POST", "/actions", json={"actions": [{
        "type": "pointer", "id": "finger1", "parameters": {"pointerType": "touch"},
        "actions": [
            {"type": "pointerMove", "duration": 0, "x": int(x1), "y": int(y1)},
            {"type": "pointerDown", "button": 0},
            {"type": "pause", "duration": 30},
            {"type": "pointerMove", "duration": duration_ms, "x": int(x2), "y": int(y2)},
            {"type": "pointerUp", "button": 0},
        ]}]})
    _invalidate()
    return f"已滑动 ({x1:.0f},{y1:.0f}) -> ({x2:.0f},{y2:.0f})"


def _secure_focused() -> bool:
    """当前焦点是不是密码框。"""
    try:
        for e in ET.fromstring(_source()).iter():
            if e.get("focused") == "true" and e.tag == "XCUIElementTypeSecureTextField":
                return True
    except Exception:
        pass
    return False


def _focused_native() -> tuple[str, str] | None:
    """返回 (元素id, 控件类型)。只认原生输入控件，避免把 WDA 卡死。"""
    try:
        xml = _source()
        root = ET.fromstring(xml)
    except Exception:
        return None
    NATIVE = {"XCUIElementTypeTextField", "XCUIElementTypeSecureTextField",
              "XCUIElementTypeTextView", "XCUIElementTypeSearchField"}
    for e in root.iter():
        if e.get("focused") != "true":
            continue
        if e.tag not in NATIVE:
            return None
        nm = (e.get("name") or e.get("label") or "").strip()
        if nm:
            eid = _find(nm)
            if eid:
                return eid, e.tag
    return None


def _focused_element() -> str | None:
    try:
        el = _req("POST", "/element/active", timeout=8)
        if isinstance(el, dict) and el.get("ELEMENT"):
            return el["ELEMENT"]
    except Exception:
        pass
    try:
        for e in ET.fromstring(_source()).iter():
            if e.get("focused") == "true":
                nm = (e.get("name") or e.get("label") or "").strip()
                if nm:
                    eid = _find(nm)
                    if eid:
                        return eid
    except Exception:
        pass
    return None


@mcp.tool(name="type")
@_leased
def ios_type(text: str) -> str:
    """输入文本。纯 ASCII 走 HID 键盘，含中文走 setValue。"""
    why = _guard(kind="input")
    if why:
        return why
    if not pol.allow_secure_text() and _secure_focused():
        return "⛔ 已拦截：当前是密码输入框，策略禁止自动输入。"
    if all(ord(c) < 128 or 0xE000 <= ord(c) <= 0xF8FF for c in text):
        if not _input_ready():
            return ("⛔ 当前没有输入焦点（软键盘没弹、也没有 focused 控件）。\n"
                    "这时候发 HID 按键会一直等，最后把 WDA 拖死。\n"
                    "先 ios_tap(text=\"发消息或按住说话\") 或点输入框坐标，确认键盘弹起来再输入。")
        try:
            _req("POST", "/wda/keys", json={"value": list(text)}, timeout=20)
        except Exception:
            _invalidate()
            return ("⛔ 输入超时（20 秒），WDA 可能已经卡死。\n"
                    "用 ios_restart 重启链路；之后先点输入框确认焦点，再输入。")
        _invalidate()
        return _count_if_sent(text, f"已输入 {len(text)} 个字符（HID）")
    eid = _focused_element()
    if not eid:
        for cls in ("XCUIElementTypeSearchField", "XCUIElementTypeTextField", "XCUIElementTypeTextView"):
            try:
                els = _req("POST", "/elements", json={"using": "class name", "value": cls}, timeout=20) or []
            except Exception:
                els = []
            if els:
                eid = els[0]["ELEMENT"]
                break
    if not eid:
        return "页面上没有可输入的控件"
    # 非原生输入框（Flutter/WebView）不支持 setValue，硬写会把 WDA 卡死
    native = _focused_native()
    if native is None:
        return ("⛔ 当前输入框不是原生控件（可能来自 Flutter/WebView），"
                "写中文会让 WDA 卡死，已拒绝。"
                "中文改用 ios_paste_into(text, x, y)（走系统「粘贴」菜单），"
                "英文照常 ios_type。")
    eid = native[0]
    try:
        _req("POST", f"/element/{eid}/value", json={"text": text, "value": list(text)}, timeout=8)
    except Exception:
        _invalidate()
        return "⛔ 写入超时（8 秒），这个输入框可能不支持程序化输入。改用英文或手动粘贴。"
    try:
        got = _req("GET", f"/element/{eid}/attribute/value")
    except Exception:
        got = "(读取失败)"
    _invalidate()
    return f"已写入（setValue），字段当前值: {got}"


@mcp.tool(name="paste")
@_leased
def ios_paste(text: str) -> str:
    """把文本（含中文）放进手机剪贴板，之后在目标输入框长按选「粘贴」。

    注意：WDA 的 setPasteboard 在 iOS 15 上不生效（返回成功但剪贴板没变），
    这里改用备忘录中转：写入 → 全选 → 拷贝。
    """
    why = _guard(kind="input", text=text)
    if why:
        return why
    try:
        r = _fill_clipboard(text)
    except Exception as e:
        _invalidate()
        return f"写剪贴板失败: {e}"
    if "已写入" not in r:
        return f"⛔ {r}（剪贴板没写入）"
    return f"{r}（{len(text)} 字），到目标输入框长按选「粘贴」"


@mcp.tool(name="paste_into")
@_leased
def ios_paste_into(text: str, x: float = -1, y: float = -1, send: bool = False) -> str:
    """把文本一步粘贴进输入框：写剪贴板 → 回原 App → 定位 → 点一下 → 长按 → 点「粘贴」。

    不给 x/y 时自动找输入框，而且是在**切换回目标 App 之后**才定位——
    因为切 App 时键盘状态会变，输入框会上下移动约 200pt，提前量的坐标一定会点空。

    send=True 时，粘贴校验通过后顺手点「发送」（QQ 会计入每日额度）。

    Flutter/WebView 的输入框写不进中文（setValue 会卡死 WDA），但支持系统「粘贴」菜单，
    这是目前唯一能自动填中文的路子。
    """
    text = pol.resolve_alias(text) if text else text
    why = _guard(kind="input", text=text)
    if why:
        return why
    return _paste_into_body(text, x, y, send)


def _paste_into_body(text: str, x: float, y: float, send: bool) -> str:
    fg = _foreground().get("bundleId", "")
    tail = text.strip()[-20:]
    last = "?"
    for attempt in range(2):
        try:
            r = _fill_clipboard(text)
        except Exception as e:
            _invalidate()
            return f"写剪贴板失败: {e}"
        if "已写入" not in r:
            last = r
            continue
        if fg and "mobilenotes" not in fg:
            _launch_soft(fg, 8)
            time.sleep(0.45)          # 等窗口恢复、键盘归位

        # 坐标在切回来之后再量
        if x < 0 or y < 0:
            pos = _find_input_box()
            if not pos:
                last = "没找到输入框"
                continue
            x, y = pos
        elif attempt > 0:
            pos = _find_input_box()
            if pos:
                x, y = pos

        kb = _keyboard_up()
        _tap_xy(x, y)
        if not kb:
            # 键盘是点下去才弹的，弹起来会把输入框顶上去，得重新量
            time.sleep(0.7)
            pos = _find_input_box()
            if pos and abs(pos[1] - y) > 20:
                x, y = pos
        time.sleep(0.15)

        # 有残留先清掉，否则新内容会接在旧的后面一起发出去
        if _has_leftover(x, y):
            rect = _input_box_rect()
            if rect and _clear_field(rect):
                time.sleep(0.35)
                pos = _find_input_box()
                if pos:
                    x, y = pos

        ok = _long_press_menu(x, y, "粘贴")
        if not ok:
            # 自愈：位置可能又变了，重新定位再按一次
            pos = _find_input_box()
            if pos and (abs(pos[0] - x) > 8 or abs(pos[1] - y) > 8):
                x, y = pos
                ok = _long_press_menu(x, y, "粘贴")
        if not ok:
            last = "没弹出「粘贴」菜单"
            continue

        time.sleep(0.35)
        root = _tree()
        got = _textview_at(x, y, root)
        # Flutter 的输入框往往读不到 value（Kelivo 就是）。读不到就不校验，但**照样往下走**，
        # 不能因为「看不见」就不发。
        checked = bool(got and got.strip())
        if checked and not ((tail and tail in got) or len(got) >= 500):
            last = f"粘贴后内容对不上（框里 {len(got)} 字）"
            _invalidate()
            continue

        if not send:
            return (f"已粘贴 {len(text)} 字" if checked
                    else f"已粘贴 {len(text)} 字（这个输入框读不到内容，没校验）")

        btn = _send_button(root)
        if not btn:
            btn = _send_button(_tree())
        if not btn:
            return f"已粘贴 {len(text)} 字，但没找到「发送」按钮，请手动点一下"
        _mark_send_base()
        _tap_xy(*btn)
        time.sleep(0.3)
        return _count_if_sent("发送", f"已粘贴并发送 {len(text)} 字")
    return f"⛔ 粘贴失败：{last}（重试过一次）"


def _clear_field(rect) -> bool:
    """把输入框里的残留文字清掉（全选 → 删除键）。"""
    x, y, w, h = rect
    if not _long_press_menu(x + w - 12, y + h / 2, "全选"):
        return False
    time.sleep(0.25)
    k = _find("delete")
    if not k:
        return False
    try:
        r = _req("GET", f"/element/{k}/rect", timeout=15)
    except Exception:
        return False
    _tap_xy(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2)
    time.sleep(0.35)
    return True


def _mark_send_base():
    """记下发消息前的回复区指纹，供随后单独调用 wait_reply 当基线。"""
    global _last_send_base
    try:
        _last_send_base = (time.time(), _reply_signature(_source(force=True)))
    except Exception:
        _last_send_base = None


def _send_hid(text: str) -> str:
    """ASCII 走键盘：定位 → 点开 → 验焦点 → 打字 → 点发送 → 确认框已空。

    失败时**不重试发送**，只报错——重试可能把同一条消息发两遍。
    """
    for _ in range(3):
        rect = _input_box_rect()
        if not rect:
            return "⛔ 没找到输入框"
        cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
        _tap_xy(cx, cy)
        time.sleep(0.5)
        if not _input_ready():
            time.sleep(0.5)
            if not _input_ready():
                continue                      # 键盘没起来，重来
        if _has_leftover(cx, cy):
            _clear_field(rect)                # 有残留，先清掉，否则会拼在一起
            time.sleep(0.3)
        try:
            _req("POST", "/wda/keys", json={"value": list(text)}, timeout=20)
        except Exception:
            _invalidate()
            return "⛔ 输入超时，WDA 可能卡死，用 ios_restart"
        _invalidate()
        time.sleep(0.35)
        btn = _send_button(_tree())
        if not btn:
            time.sleep(0.8)
            btn = _send_button(_tree())
        if not btn:
            return "⛔ 字打好了但没找到「发送」按钮（可能还在生成中，稍后再试）"
        _mark_send_base()
        _tap_xy(*btn)
        time.sleep(0.7)
        r2 = _input_box_rect()
        left = _textview_at(r2[0] + r2[2] / 2, r2[1] + r2[3] / 2) if r2 else ""
        if not left:
            return _count_if_sent("发送", f"已发送 {len(text)} 字（HID）")
        return (f"⛔ 没发出去（框里还剩 {len(left)} 字），不重试以免发两遍。"
                "先 ios_screen_text 看看界面")
    return "⛔ 输入框没拿到焦点（点了 3 次键盘都没起来）"


@mcp.tool(name="send")
@_leased
def ios_send(text: str, wait: bool = True, timeout: float = 120.0) -> str:
    """发一条消息：中文自动走粘贴，英文走键盘，默认等回复并返回正文。

    一次调用覆盖「定位输入框 → 输入 → 点发送 → 校验 → 等回复」，
    不用自己拼 ios_tap / ios_type / ios_tap("发送") / ios_wait_reply。

    wait=False 只发不等。
    """
    text = pol.resolve_alias(text) if text else text
    if not text or not text.strip():
        return "文本是空的"
    why = _guard(kind="input", text=text)
    if why:
        return why
    # 发送前先记下回复区指纹，否则回复来得快会被当成"本来就有"
    base = None
    try:
        base = _reply_signature(_source(force=True))
    except Exception:
        pass
    if all(ord(c) < 128 for c in text):
        r = _send_hid(text)
    else:
        r = _paste_into_body(text, -1, -1, True)
    if not r.startswith("已"):
        return r
    if not wait:
        return r
    time.sleep(0.3)
    return f"{r}\n{_wait_reply_body(timeout, 2.0, 4000, base)}"


@mcp.tool(name="screen_text")
@_leased
def ios_screen_text(include_hidden: bool = False, min_len: int = 2, limit: int = 120) -> str:
    """把当前屏幕上的文字一次性列出来：完整、不截断、带坐标（按从上到下排序）。

    和 ios_elements 的区别：
      - 不截断（elements 只给 38 字）
      - 会读 value 属性（有些文字只在 value 里）
      - include_hidden=True 时连 visible="false" 的也列出来（滚出屏幕但还在树里的内容）
    """
    why = _guard(kind="view")
    if why:
        return why
    try:
        root = ET.fromstring(_source())
    except Exception as e:
        return f"读不到界面树: {e}"
    seen = set()
    rows = []
    for el in root.iter():
        txt = (el.get("name") or el.get("label") or el.get("value") or "").strip()
        if len(txt) < max(1, int(min_len)):
            continue
        if not include_hidden and el.get("visible") == "false":
            continue
        try:
            x = float(el.get("x", 0) or 0)
            y = float(el.get("y", 0) or 0)
            w = float(el.get("width", 0) or 0)
            h = float(el.get("height", 0) or 0)
        except ValueError:
            continue
        if w <= 0 or h <= 0:
            continue
        key = (round(y), round(x), txt)
        if key in seen:
            continue
        seen.add(key)
        rows.append((y, x, w, h, el.tag.replace("XCUIElementType", ""), txt))
    rows.sort(key=lambda r: (r[0], r[1]))
    out = []
    for y, x, w, h, tag, txt in rows[:limit]:
        out.append(f"({x + w / 2:.0f}, {y + h / 2:.0f}) {tag}: {txt}")
    body = "\n".join(out) or "（这个屏幕上没有文字，用 ios_screen 看）"
    if len(rows) > limit:
        body += f"\n…（还有 {len(rows) - limit} 条，调大 limit 或加 min_len）"
    return body


@mcp.tool(name="wait_reply")
def ios_wait_reply(timeout: float = 120.0, quiet: float = 2.0, max_chars: int = 4000) -> str:
    """等 AI 回复生成完，并把回复正文返回（省掉一次 ios_elements）。

    DeepSeek 生成时会有一个「正在思考」按钮，结束就变成「已思考（用时 N 秒）」；
    没有深思考的回复则靠文字稳定性判断（连续两次快照一致）。
    max_chars 控制最多返回多少字，超了会截断并注明总长度。
    """
    return _wait_reply_body(timeout, quiet, max_chars)


def _wait_reply_body(timeout: float, quiet: float, max_chars: int,
                     base_sig=None) -> str:
    global _last_send_base
    t0 = time.time()
    deadline = t0 + timeout
    if base_sig is None:
        # 刚发过消息的话，用发送前记下的指纹，避免把已经出现的回复当基线
        if _last_send_base and time.time() - _last_send_base[0] < 300:
            base_sig = _last_send_base[1]
            _last_send_base = None        # 只用一次，否则连着调会重复返回同一条
        else:
            try:
                base_sig = _reply_signature(_source(force=True))
            except Exception:
                base_sig = None
    last_sig = None
    stable_since = None
    while time.time() < deadline:
        try:
            xml = _source(force=True)
        except Exception:
            time.sleep(1.0)
            continue
        thinking = "正在思考" in xml
        sig = _reply_signature(xml)
        now = time.time()
        fresh = sig is not None and sig != base_sig   # 必须出现"新"的回复，避免返回上一条
        if not thinking and fresh and sig == last_sig:
            if stable_since is None:
                stable_since = now
            elif now - stable_since >= quiet:
                body = (_last_reply_text(xml) or "").strip() or "(没读到内容)"
                total = len(body)
                if max_chars and total > max_chars:
                    body = body[:max_chars] + f"…（共 {total} 字，已截断）"
                return f"已回复（{now - t0:.1f}s，{total} 字）：{body}"
        else:
            stable_since = None
        prev_sig = last_sig
        last_sig = sig
        # 一直没检测到"新"回复：可能调用前就已经生成完了，别干等到超时
        if (not thinking and not fresh and sig is not None
                and sig == prev_sig and now - t0 >= 40):
            body = (_last_reply_text(xml) or "").strip()
            if body:
                total = len(body)
                if max_chars and total > max_chars:
                    body = body[:max_chars] + f"…（共 {total} 字，已截断）"
                return (f"没检测到新回复（可能已经生成完了）；"
                        f"当前最新一条（{total} 字）：{body}")
        time.sleep(0.4)
    return f"⛔ 等了 {timeout:.0f} 秒还没回复完（可能还在生成，或网络卡住）"


def _ai_texts(xml: str) -> list[tuple[float, str]]:
    """AI 回复正文的候选，按界面实测结构筛：

      - 用户消息：右对齐窄气泡，x≈89–135，宽 219–297
      - AI 回复： 左对齐，**x≈24，宽≈342**
      - 深度思考的推理：宽 0、高 0（不可见）
      - 输入框/提示语/免责声明：y > 690 或 x=0 宽 390

    不这么筛，就会把用户自己说的话、推理过程、甚至「发消息或按住说话」当成回复。
    """
    try:
        root = ET.fromstring(xml)
    except Exception:
        return []
    if "关闭侧边栏" in xml:
        # 侧边栏展开时它自己的「今天」分组名也符合几何条件，会被误认成回复
        return []
    SKIP = ("发消息或按住说话", "回答由 AI 生成", "本回答由 AI 生成",
            "深度思考", "智能搜索")
    out = []
    for el in root.iter():
        if el.tag not in ("XCUIElementTypeOther", "XCUIElementTypeStaticText"):
            continue
        t = (el.get("value") or el.get("name") or el.get("label") or "").strip()
        if not t or any(s in t for s in SKIP):
            continue
        try:
            x = float(el.get("x", 0) or 0)
            y = float(el.get("y", 0) or 0)
            w = float(el.get("width", 0) or 0)
            h = float(el.get("height", 0) or 0)
        except ValueError:
            continue
        if h <= 0 or x > 30 or not (300 <= w <= 350):
            continue
        if y > 690:            # 输入区/底部工具条，不是聊天内容
            continue
        out.append((y, t))
    out.sort(key=lambda v: v[0])
    return out


_KELIVO_TS = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


def _kelivo_bodies(xml: str) -> list[tuple[float, str]]:
    """Kelivo 的消息正文：每条消息是一个元素，`name` 形如 `说话人\\n时间\\n正文`。

    用户消息的正文在子节点里，父节点只有「用户\\n时间」两行，所以要求 **≥3 行**，
    正好把用户消息滤掉，只留 AI 回复。
    """
    try:
        root = ET.fromstring(xml)
    except Exception:
        return []
    out, seen = [], set()
    for el in root.iter():
        nm = (el.get("name") or el.get("label") or "").strip()
        if "\n" not in nm:
            continue
        lines = [s.strip() for s in nm.split("\n")]
        if len(lines) < 3 or not _KELIVO_TS.match(lines[1]):
            continue
        body = "\n".join(lines[2:]).strip()
        if not body:
            continue
        try:
            y = float(el.get("y", 0) or 0)
        except ValueError:
            y = 0.0
        key = (round(y), body)
        if key in seen:
            continue
        seen.add(key)
        out.append((y, body))
    out.sort(key=lambda v: v[0])
    return out


def _reply_signature(xml: str):
    """回复区的指纹。

    Kelivo 只按**最后一条**的正文算：会话变长后老消息会滚出屏幕，
    条数会变，但那不代表有新回复。
    """
    kel = _kelivo_bodies(xml)
    if kel:
        last = kel[-1][1]
        return ("k", len(last), last[:16], last[-16:])
    texts = _ai_texts(xml)
    if not texts:
        return None
    return (len(texts), sum(len(t) for _, t in texts), len(texts[-1][1]))


def _last_reply_text(xml: str) -> str | None:
    """最新一条 AI 回复（最靠下的整宽文本）。"""
    texts = _kelivo_bodies(xml) or _ai_texts(xml)
    return texts[-1][1] if texts else None


@mcp.tool(name="toggle")
@_leased
def ios_toggle(name: str, on: bool | None = None) -> str:
    """读取 / 切换「深度思考」「智能搜索」这类开关。

    这类开关在元素树里没有状态属性，只能看图标颜色（开=蓝色，关=灰色）。
    on=None 只读；on=True/False 需要时才点一下，点完会复查一遍。
    """
    import base64 as _b64
    import io as _io
    ALLOWED = ("深度思考", "智能搜索")
    if name not in ALLOWED:
        return f"⛔ 只支持 {'、'.join(ALLOWED)}"

    def rect():
        try:
            root = ET.fromstring(_source(force=True))
        except Exception:
            return None
        for el in root.iter("XCUIElementTypeButton"):
            if (el.get("name") or el.get("label") or "") != name:
                continue
            try:
                return (float(el.get("x", 0) or 0), float(el.get("y", 0) or 0),
                        float(el.get("width", 0) or 0), float(el.get("height", 0) or 0))
            except ValueError:
                return None
        return None

    def state() -> bool | None:
        r = rect()
        if not r:
            return None
        try:
            from PIL import Image
        except Exception:
            return None
        try:
            b64 = _req("GET", "/screenshot", timeout=20)
            img = Image.open(_io.BytesIO(_b64.b64decode(b64))).convert("RGB")
        except Exception:
            return None
        x, y, w, h = r
        s = img.width / 390.0
        box = (int(x * s), int((y + 6) * s), int((x + 24) * s), int((y + h - 6) * s))
        px = list(img.crop(box).getdata())
        n = max(len(px), 1)
        red = sum(p[0] for p in px) // n
        blue = sum(p[2] for p in px) // n
        return blue > red + 8          # 开：图标是蓝色；关：灰

    cur = state()
    if cur is None:
        return f"⛔ 读不到「{name}」的状态（图标区域或截图失败）"
    if on is None:
        return f"「{name}」当前是 {'开' if cur else '关'}"

    target = bool(on)
    if cur == target:
        return f"「{name}」本来就已经是{'开' if target else '关'}"
    _tap_xy(rect()[0] + rect()[2] / 2, rect()[1] + rect()[3] / 2)
    time.sleep(0.9)
    now = state()
    if now is None:
        return f"点了「{name}」，但复查失败"
    if now == target:
        return f"「{name}」已{'开启' if target else '关闭'}"
    return f"⛔ 点了「{name}」但状态没变（现在 {'开' if now else '关'}）"


@mcp.tool(name="launch")
@_leased
def ios_launch(bundle_id: str) -> str:
    """启动指定 App，例如 com.apple.Preferences。"""
    why = pol.check_app(bundle_id)
    if why:
        return f"⛔ 已拦截：{why}。"
    if _launch_soft(bundle_id, 8):
        return f"已启动 {bundle_id}"
    return f"⛔ 启动 {bundle_id} 后前台不是它（可能被锁屏或系统弹窗挡住）"


@mcp.tool(name="home")
@_leased
def ios_home() -> str:
    """回到主屏幕。"""
    try:
        _req("POST", "/wda/pressButton", json={"name": "home"})
    except Exception:
        _req("POST", "/wda/homescreen")
    _invalidate()
    return "已回到主屏幕"


@mcp.tool(name="apps")
def ios_apps(keyword: str = "") -> str:
    """列出设备上已安装的 App（可按关键字过滤）。"""
    active = _req("GET", "/wda/activeAppInfo", timeout=20)
    cur = active.get("bundleId") if isinstance(active, dict) else active
    try:
        apps = _req("POST", "/wda/apps/list", json={}, timeout=60) or {}
        items = [f"{k}  {v.get('CFBundleDisplayName','')}" if isinstance(v, dict) else str(k)
                 for k, v in apps.items()]
    except Exception:
        items = []
    if keyword:
        items = [i for i in items if keyword.lower() in i.lower()]
    body = "\n".join(sorted(items)[:120]) or "（拿不到列表）"
    return f"当前前台: {cur}\n{body}"


@mcp.tool(name="wait_for")
def ios_wait_for(text: str, timeout: float = 10.0) -> str:
    """等到界面上出现包含 text 的文字为止（轮询），超时返回当前元素列表。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            root = ET.fromstring(_source(force=True))
            for el in root.iter():
                nm = (el.get("name") or el.get("label") or "")
                if text in nm:
                    return f"出现了：「{nm.strip()[:60]}」（用时 {timeout - (deadline - time.time()):.1f}s）"
        except Exception:
            pass
        time.sleep(0.4)
    return f"等了 {timeout:.0f}s 没等到「{text}」\n当前界面：\n{ios_elements(limit=20)}"


@mcp.tool(name="actions")
@_leased
def ios_actions(steps: list[dict]) -> str:
    """一次调用连做多步，减少来回开销。

    steps 是列表，每项形如：
      {"tap": "文字"} 或 {"tap": [x, y]}
      {"type": "要输入的字"}
      {"swipe": [x1, y1, x2, y2]} 或 {"swipe": [x1,y1,x2,y2,duration_ms]}
      {"launch": "com.apple.Preferences"}
      {"home": true}
      {"wait": 0.5}
    """
    log = []
    for i, st in enumerate(steps, 1):
        try:
            if "tap" in st:
                v = st["tap"]
                if isinstance(v, (list, tuple)):
                    log.append(f"{i}. tap({v[0]},{v[1]}) {ios_tap(x=float(v[0]), y=float(v[1]))}")
                else:
                    log.append(f"{i}. {ios_tap(text=str(v))}")
            elif "type" in st:
                log.append(f"{i}. {ios_type(str(st['type']))}")
            elif "swipe" in st:
                v = st["swipe"]
                d = int(v[4]) if len(v) > 4 else 250
                log.append(f"{i}. {ios_swipe(*[float(v[0]), float(v[1]), float(v[2]), float(v[3])], duration_ms=d)}")
            elif "launch" in st:
                log.append(f"{i}. {ios_launch(str(st['launch']))}")
            elif "home" in st:
                log.append(f"{i}. {ios_home()}")
            elif "wait" in st:
                time.sleep(float(st["wait"]))
                log.append(f"{i}. wait {st['wait']}s")
            else:
                log.append(f"{i}. 无法识别的步骤: {st}")
        except Exception as e:
            log.append(f"{i}. 失败: {e}")
            break
    return "\n".join(log)


@mcp.tool(name="budget")
def ios_budget(contact: str = "") -> str:
    """查看今日自动回复次数（按联系人）。给 contact 只看那一个。"""
    return budget.summary(contact)


@mcp.tool(name="budget_charge")
def ios_budget_charge(contact: str) -> str:
    """记一次回复。回复完某个非主人联系人的消息后调用，contact 填对方名字。"""
    s = budget.charge(contact)
    tail = "，已到上限" if s["blocked"] else ""
    return f"「{s['contact']}」今日 {s['used']}/{s['limit']} 次{tail}"


@mcp.tool(name="pause")
def ios_pause(minutes: float = 30) -> str:
    """暂停自动操作（我要自己用手机时调用）。期间读屏可用，点击/输入被拒。"""
    pause.pause(minutes)
    return f"已暂停 {minutes:.0f} 分钟（{pause.summary()}）"


@mcp.tool(name="resume")
def ios_resume() -> str:
    """解除暂停。"""
    pause.resume()
    return "已解除暂停"


@mcp.tool(name="macros")
def ios_macros() -> str:
    """列出可用的宏（macros/*.json）。"""
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "macros")
    if not os.path.isdir(d):
        return "没有 macros 目录"
    rows = []
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".json"):
            continue
        try:
            with open(os.path.join(d, fn), encoding="utf-8") as f:
                m = json.load(f)
            rows.append(f"{fn[:-5]:24s} {m.get('description', '')}  ({len(m.get('steps', []))} 步)")
        except Exception:
            rows.append(f"{fn[:-5]:24s} （解析失败）")
    return "\n".join(rows) or "（空）"


@mcp.tool(name="macro")
def ios_macro(name: str, text: str = "") -> str:
    """执行一个宏。name 是 macros 目录里的文件名（不含 .json），text 会替换 @@TEXT@@。"""
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "macros")
    path = os.path.join(d, f"{name}.json")
    if not os.path.isfile(path):
        return f"没找到宏「{name}」，用 ios_macros 看看有哪些"
    with open(path, encoding="utf-8") as f:
        m = json.load(f)
    steps = m.get("steps", [])
    if text:
        steps = json.loads(json.dumps(steps).replace("@@TEXT@@", text.replace('"', '\\"')))
    if pause.paused():
        return f"⛔ 手机已暂停（剩 {pause.remaining()} 分钟），先 ios_resume"
    out = ios_actions(steps)
    return f"[宏 {name}] {m.get('description', '')}\n{out}"


@mcp.tool(name="policy")
def ios_policy() -> str:
    """查看当前的访问限制规则。改 mcp/policy.json 后立即生效。"""
    return pol.summary()


if __name__ == "__main__":
    mcp.run()

