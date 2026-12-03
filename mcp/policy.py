"""
访问策略：限制 agent 能碰哪些 App、哪些界面、哪些操作。

规则放在 policy.json，每次调用重新读（按 mtime 判断），改完立即生效。
设置环境变量 IOS_ALLOW_UNSAFE=1 可以临时整体关闭（自己调试时用）。
"""
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "policy.json")

_mtime = None
_pol = {}


def _load() -> dict:
    global _mtime, _pol
    try:
        m = os.path.getmtime(PATH)
    except OSError:
        return {}
    if m != _mtime:
        try:
            with open(PATH, encoding="utf-8") as f:
                _pol = json.load(f)
            _mtime = m
        except Exception:
            pass
    return _pol


def rel_path() -> str:
    return PATH


def disabled() -> bool:
    return os.environ.get("IOS_ALLOW_UNSAFE") == "1"


def check_app(bundle: str, name: str = "") -> str | None:
    """返回拒绝原因，None 表示放行。黑名单优先，其次才是白名单模式。"""
    if disabled():
        return None
    p = _load()
    if bundle in (p.get("blocked_bundle_exact") or []):
        return f"「{name or bundle}」在禁止名单里"
    for pat in p.get("blocked_bundle_patterns") or []:
        if re.search(pat, bundle or "", re.I):
            return f"「{name or bundle}」命中禁用规则 `{pat}`"
    if (p.get("mode") or "denylist").lower() == "allowlist":
        for pat in p.get("allowed_bundle_patterns") or []:
            if re.search(pat, bundle or "", re.I):
                return None
        return f"「{name or bundle}」不在白名单里（当前是 allowlist 模式）"
    return None


def check_action_text(text: str) -> str | None:
    if disabled():
        return None
    for bad in (_load().get("dangerous_action_texts") or []):
        if bad and bad in (text or ""):
            return f"操作文字里含高危词「{bad}」"
    return None


def check_screen(xml: str) -> str | None:
    """整屏级拦截：只放破坏性内容，命中后一切操作停止。"""
    if disabled():
        return None
    for bad in (_load().get("blocked_screen_phrases") or []):
        if bad and bad in xml:
            return f"当前界面出现破坏性内容「{bad}」"
    return None


def check_input_screen(xml: str) -> str | None:
    """输入级拦截：界面出现验证码/密码类提示时，禁止自动输入。"""
    if disabled():
        return None
    for bad in (_load().get("sensitive_input_phrases") or []):
        if bad and bad in xml:
            return f"当前界面涉及「{bad}」，禁止自动输入"
    return None


def allow_secure_text() -> bool:
    if disabled():
        return True
    return bool(_load().get("allow_secure_text_input"))


def is_owner(name: str) -> bool:
    """是不是主人自己的账号（不受回复预算限制）。"""
    for o in (_load().get("owner_contacts") or []):
        if o and (o in (name or "") or (name or "") in o):
            return True
    return False


def resolve_alias(text: str) -> str:
    """把好记的别名换成真实元素名（收藏表情是哈希文件名）。"""
    if not text:
        return text
    for k, v in (_load().get("aliases") or {}).items():
        if k in text:
            return v
    return text


def alert_safe_buttons() -> list[str]:
    return _load().get("alert_safe_buttons") or []


def app_rule(bundle: str) -> dict | None:
    if disabled():
        return None
    rules = _load().get("app_rules") or {}
    for pat, rule in rules.items():
        if re.search(pat, bundle or "", re.I):
            return rule
    return None


def check_app_action(bundle: str, text: str, kind: str = "action", xml: str = "") -> str | None:
    """App 级白名单：例如 QQ 只允许发消息给指定联系人。"""
    rule = app_rule(bundle)
    if not rule:
        return None
    exact = rule.get("blocked_exact_texts") or []
    if text and text.strip() in exact:
        return f"该 App 禁止进入「{text.strip()}」"
    block = rule.get("blocked_texts") or []
    if text and any(b in text for b in block):
        return f"该 App 禁止操作含「{next(b for b in block if b in text)}」的内容"
    if rule.get("mode") != "only":
        return None
    allow = rule.get("allow_texts") or []
    if kind == "swipe":
        return None
    if kind == "longpress":
        # 长按本身不产生效果，后续菜单项仍受文字白名单限制
        return None
    if not text:
        if kind == "action":
            return "该 App 只允许按文字操作，坐标点击已禁用"
        return None
    if any(a in text for a in allow):
        return None
    # 表情面板打开时，面板里的格子放行（但仍挡掉危险入口）
    markers = rule.get("panel_markers") or []
    if markers and any(m in xml for m in markers):
        block = rule.get("panel_block_texts") or []
        if any(b in text for b in block):
            return "表情面板里这个入口不允许"
        return None
    return f"该 App 只允许：{'、'.join(allow[:3])} 等操作"


def summary() -> str:
    p = _load()
    mode = (p.get("mode") or "denylist").lower()
    lines = [f"策略文件: {PATH}", f"模式: {mode}"]
    if mode == "allowlist":
        lines.append("白名单: " + (", ".join(p.get("allowed_bundle_patterns") or []) or "（空，什么都做不了）"))
    lines.append("疏名单: " + (", ".join(p.get("blocked_bundle_patterns") or []) or "（无）"))
    lines.append("禁用操作词: " + (", ".join(p.get("dangerous_action_texts") or []) or "（无）"))
    lines.append("破坏性界面词: " + (", ".join(p.get("blocked_screen_phrases") or []) or "（无）"))
    lines.append("禁止输入的界面: " + (", ".join(p.get("sensitive_input_phrases") or []) or "（无）"))
    lines.append(f"允许向密码框输入: {allow_secure_text()}")
    lines.append(f"当前是否被临时关闭: {disabled()}")
    cr = p.get("contact_rules") or {}
    if cr:
        lines.append("联系人规则:")
        for k, v in cr.items():
            lines.append(f"  {k} — {v}")
    return "\n".join(lines)
