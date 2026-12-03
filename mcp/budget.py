"""
每日回复额度：按"每个联系人每天最多回复 N 次"限流（默认 80 次）。

- 只约束非主人联系人
- 0 点自动重置（按 date 判断）
- 计数存在 budget.json，可按联系人单独查看

用法：
    ios_budget()                  # 看所有联系人今日已用次数
    ios_budget("忏2.0...")        # 看某个人
    ios_budget_charge("忏2.0...") # 回完一条记一次
"""
import json
import os
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "budget.json")

LIMIT = int(os.environ.get("IOS_REPLY_LIMIT", "80"))


def _load() -> dict:
    today = date.today().isoformat()
    try:
        with open(PATH, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        d = {}
    if d.get("date") != today or not isinstance(d.get("counts"), dict):
        d = {"date": today, "counts": {}}
        _save(d)
    return d


def _save(d: dict) -> None:
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


def _key(contact: str) -> str:
    return (contact or "").strip()


def count(contact: str) -> int:
    return int(_load()["counts"].get(_key(contact), 0))


def status(contact: str = "") -> dict:
    d = _load()
    if contact:
        n = int(d["counts"].get(_key(contact), 0))
        return {"date": d["date"], "contact": _key(contact), "used": n,
                "limit": LIMIT, "remaining": max(LIMIT - n, 0),
                "blocked": n >= LIMIT}
    return {"date": d["date"], "limit": LIMIT, "counts": d["counts"]}


def blocked(contact: str) -> bool:
    return count(contact) >= LIMIT


def charge(contact: str) -> dict:
    d = _load()
    k = _key(contact)
    d["counts"][k] = int(d["counts"].get(k, 0)) + 1
    _save(d)
    return status(k)


def summary(contact: str = "") -> str:
    if contact:
        s = status(contact)
        flag = "已到上限，今天不再回复" if s["blocked"] else "可继续回复"
        return (f"{s['date']} 「{s['contact']}」已回复 {s['used']}/{s['limit']} 次"
                f"（剩余 {s['remaining']} 次，{flag}）")
    s = status()
    if not s["counts"]:
        return f"{s['date']} 今天还没有回复记录（每人上限 {s['limit']} 次）"
    lines = [f"{s['date']}（每人上限 {s['limit']} 次）"]
    for k, v in sorted(s["counts"].items(), key=lambda x: -x[1]):
        lines.append(f"  {k}: {v}/{s['limit']}" + ("  已满" if v >= s["limit"] else ""))
    return "\n".join(lines)
