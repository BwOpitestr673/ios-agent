"""
iPhone 控制 MCP server（走 WebDriverAgent，不需要 Mac、不需要 Appium）

前置条件：
  1. .\\scripts\\serve.ps1 -BundleId <id> 已跑通，http://127.0.0.1:8100/status 返回 ready
  2. pip install mcp requests

注册到 OpenCode / Claude 等客户端：见仓库 README。
"""
import base64
import os
import re
import xml.etree.ElementTree as ET
from typing import Any

import requests
from mcp.server.fastmcp import FastMCP, Image

WDA = os.environ.get("IOS_WDA_URL", "http://127.0.0.1:8100")
SESSION_FILE = os.path.join(os.path.dirname(__file__), ".session")

mcp = FastMCP("ios-agent")
_sess: str | None = None


def _session() -> str:
    global _sess
    if _sess:
        return _sess
    if os.path.exists(SESSION_FILE):
        sid = open(SESSION_FILE).read().strip()
        r = requests.get(f"{WDA}/session/{sid}/window/size", timeout=5)
        if r.status_code == 200:
            _sess = sid
            return sid
    r = requests.post(f"{WDA}/session", json={"capabilities": {"alwaysMatch": {}}}, timeout=60)
    data = r.json()
    sid = data.get("sessionId") or data["value"]["sessionId"]
    _sess = sid
    open(SESSION_FILE, "w").write(sid)
    return sid


def _req(method: str, path: str, **kw) -> Any:
    url = f"{WDA}/session/{_session()}{path}"
    r = requests.request(method, url, timeout=kw.pop("timeout", 60), **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
    try:
        return r.json().get("value")
    except Exception:
        return r.text


@mcp.tool()
def ios_status() -> str:
    """检查 WDA 是否在线，返回设备与 WDA 版本。"""
    try:
        d = requests.get(f"{WDA}/status", timeout=5).json()["value"]
        dev = d.get("device")
        dev = dev if isinstance(dev, str) else (dev or {}).get("name")
        return (
            f"ready={d.get('ready')} state={d.get('state')}\n"
            f"WDA={d.get('build', {}).get('version')} "
            f"iOS={d.get('os', {}).get('version')} "
            f"model={dev}"
        )
    except Exception as e:
        return f"WDA 不可用: {e}"


@mcp.tool()
def ios_screen() -> Image:
    """截取当前屏幕。返回的图片坐标就是点击坐标（逻辑点）。"""
    b64 = _req("GET", "/screenshot")
    return Image(data=base64.b64decode(b64), format="png")


@mcp.tool()
def ios_elements(visible_only: bool = True, limit: int = 80) -> str:
    """列出当前界面上带文字/标签的元素，每行：序号 | 类型 | 标签 | 中心坐标。"""
    xml = _req("GET", "/source", timeout=60)
    root = ET.fromstring(xml)
    rows, idx = [], 0
    for el in root.iter():
        name = el.get("name") or el.get("label") or ""
        name = (name or "").strip()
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
        rows.append(f"{idx:2d} | {el.tag.replace('XCUIElementType',''):12s} | {name[:40]:40s} | ({x + w/2:.0f}, {y + h/2:.0f})")
        if idx >= limit:
            break
    return "\n".join(rows) or "（没有带标签的元素，试试截图）"


@mcp.tool()
def ios_tap(text: str = "", x: float = -1, y: float = -1, index: int = 1) -> str:
    """点击。给 text 就按文字找（同名的第 index 个），否则用 x/y 坐标。"""
    if text:
        r = requests.post(
            f"{WDA}/session/{_session()}/elements",
            json={"using": "accessibility id", "value": text}, timeout=30,
        )
        els = r.json().get("value") or []
        if not els:
            r = requests.post(
                f"{WDA}/session/{_session()}/elements",
                json={"using": "link text", "value": text}, timeout=30,
            )
            els = r.json().get("value") or []
        if not els:
            return f"没找到「{text}」"
        eid = els[min(index, len(els)) - 1]["ELEMENT"]
        requests.post(f"{WDA}/session/{_session()}/element/{eid}/click", timeout=30)
        return f"已点击「{text}」（第 {index} 个，共 {len(els)} 个）"
    if x < 0 or y < 0:
        return "需要 text 或 x/y"
    _req("POST", "/actions", json={"actions": [{
        "type": "pointer", "id": "finger1", "parameters": {"pointerType": "touch"},
        "actions": [
            {"type": "pointerMove", "duration": 0, "x": int(x), "y": int(y)},
            {"type": "pointerDown", "button": 0},
            {"type": "pause", "duration": 80},
            {"type": "pointerUp", "button": 0},
        ]}]})
    return f"已点击 ({x:.0f}, {y:.0f})"


@mcp.tool()
def ios_swipe(x1: float, y1: float, x2: float, y2: float, duration_ms: int = 300) -> str:
    """从 (x1,y1) 滑到 (x2,y2)，默认 300 毫秒。"""
    _req("POST", "/actions", json={"actions": [{
        "type": "pointer", "id": "finger1", "parameters": {"pointerType": "touch"},
        "actions": [
            {"type": "pointerMove", "duration": 0, "x": int(x1), "y": int(y1)},
            {"type": "pointerDown", "button": 0},
            {"type": "pause", "duration": 50},
            {"type": "pointerMove", "duration": duration_ms, "x": int(x2), "y": int(y2)},
            {"type": "pointerUp", "button": 0},
        ]}]})
    return f"已滑动 ({x1:.0f},{y1:.0f}) -> ({x2:.0f},{y2:.0f})"


def _focused_element() -> str | None:
    """找当前聚焦的输入元素：先试 /element/active，失败就从源码里找 focused=true。"""
    try:
        el = _req("POST", "/element/active", timeout=10)
        if isinstance(el, dict) and el.get("ELEMENT"):
            return el["ELEMENT"]
    except Exception:
        pass
    try:
        xml = _req("GET", "/source", timeout=60)
        for e in ET.fromstring(xml).iter():
            if e.get("focused") == "true":
                nm = (e.get("name") or e.get("label") or "").strip()
                if not nm:
                    continue
                r = requests.post(
                    f"{WDA}/session/{_session()}/elements",
                    json={"using": "accessibility id", "value": nm}, timeout=20,
                )
                els = r.json().get("value") or []
                if els:
                    return els[0]["ELEMENT"]
    except Exception:
        pass
    return None


@mcp.tool()
def ios_type(text: str) -> str:
    """向当前焦点输入框输入文本。ASCII 走 HID 键盘，含中文则走 setValue。"""
    if all(ord(c) < 128 for c in text):
        _req("POST", "/wda/keys", json={"value": list(text)})
        return f"已输入 {len(text)} 个字符（HID）"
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
    _req("POST", f"/element/{eid}/value", json={"text": text, "value": list(text)})
    try:
        got = _req("GET", f"/element/{eid}/attribute/value")
    except Exception:
        got = "(读取失败)"
    return f"已写入（setValue），字段当前值: {got}"


@mcp.tool()
def ios_paste(text: str) -> str:
    """把文本写入设备剪贴板（含中文），之后长按输入框点「粘贴」。"""
    try:
        _req("POST", "/wda/setPasteboard", json={"content": base64.b64encode(text.encode()).decode()}, timeout=20)
        return "已写入剪贴板，长按输入框选择「粘贴」"
    except Exception as e:
        return f"写入剪贴板失败（WDA 版本不支持？）: {e}"


@mcp.tool()
def ios_launch(bundle_id: str) -> str:
    """启动指定 App，例如 com.apple.Preferences。"""
    _req("POST", "/wda/apps/launch", json={"bundleId": bundle_id})
    return f"已启动 {bundle_id}"


@mcp.tool()
def ios_home() -> str:
    """回到主屏幕。"""
    try:
        _req("POST", "/wda/pressButton", json={"name": "home"})
    except Exception:
        _req("POST", "/wda/homescreen")
    return "已回到主屏幕"


@mcp.tool()
def ios_apps(keyword: str = "") -> str:
    """列出设备上已安装的 App（可按关键字过滤）。"""
    active = _req("GET", "/wda/activeAppInfo", timeout=20)
    try:
        apps = _req("POST", "/wda/apps/list", json={}, timeout=60) or {}
        items = [f"{k}  {v.get('CFBundleDisplayName','')}" if isinstance(v, dict) else f"{k}"
                 for k, v in apps.items()]
    except Exception:
        items = [f"当前前台: {active}"]
    if keyword:
        items = [i for i in items if keyword.lower() in i.lower()]
    return f"当前前台: {active}\n" + "\n".join(sorted(items)[:120])


if __name__ == "__main__":
    mcp.run()
