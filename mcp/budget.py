"""
每日回复预算（只约束"非主人联系人"的自动回复）。

规则：
  - 每天 0 点自动重置（按 date 字段判断）
  - 默认上限 2.00 元，每次回复记一个预估成本（默认 0.10 元）
  - 超限后 blocked() 为 True，server 会拒绝往非主人会话里输入文字

为什么是"预估"：模型调用成本要问 OpenCode 的服务端才知道（$/次），
在手机侧拿不到。用固定值可预测，且能保证"不会无限烧钱"。
"""
import json
import os
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "budget.json")

LIMIT = float(os.environ.get("IOS_BUDGET_CNY", "2.0"))
REPLY_COST = float(os.environ.get("IOS_REPLY_COST", "0.10"))


def _load() -> dict:
    today = date.today().isoformat()
    try:
        with open(PATH, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        d = {}
    if d.get("date") != today:
        d = {"date": today, "spent": 0.0, "replies": 0}
        _save(d)
    d.setdefault("spent", 0.0)
    d.setdefault("replies", 0)
    return d


def _save(d: dict) -> None:
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


def status() -> dict:
    d = _load()
    spent = float(d.get("spent", 0.0))
    return {
        "date": d.get("date"),
        "spent": round(spent, 2),
        "limit": LIMIT,
        "remaining": round(max(LIMIT - spent, 0.0), 2),
        "replies": int(d.get("replies", 0)),
        "blocked": spent >= LIMIT,
        "reply_cost": REPLY_COST,
    }


def blocked() -> bool:
    return status()["blocked"]


def charge(cny: float | None = None) -> dict:
    d = _load()
    amount = REPLY_COST if cny is None else float(cny)
    d["spent"] = round(float(d.get("spent", 0.0)) + amount, 4)
    d["replies"] = int(d.get("replies", 0)) + 1
    _save(d)
    return status()


def summary() -> str:
    s = status()
    flag = "已超限，停止回复" if s["blocked"] else "可继续回复"
    return (f"今日预算 {s['date']}: 已用 ¥{s['spent']:.2f} / ¥{s['limit']:.2f}"
            f"（剩余 ¥{s['remaining']:.2f}，{s['replies']} 次回复，{flag}）")
