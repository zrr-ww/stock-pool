#!/usr/bin/env python3
"""更新门控（gate）：决定这次运行要不要抓数、要不要重算。

设计目标：不管触发来自哪里、几点才到，都不会把「该有的收盘数据」漏掉。

- push（改规则/持仓/代码）：一定要重算；非交易时段同时抓数，交易时段只重算不抓数。
- push 只改动 trigger.txt（外部定时器/手机触发）：与 workflow_dispatch 定时同一套自愈逻辑。
- workflow_dispatch（外部定时器/手动）：按数据日期自愈；force=true 时无条件抓数重算。
- schedule：仅作兜底。GitHub 免费定时经常延迟数小时（实测到次日 00:25~01:20），
  这里不再用「现在几点」一刀切跳过，而是判断上一交易日的数据是否缺失：
  缺就补抓（凌晨抓到的仍是上一交易日收盘数据，trade_date 会如实记录）。

输出写成 GITHUB_OUTPUT 可用的 key=value：
  need=1/0   是否继续（抓数/重算/提交/部署）
  fetch=1/0  是否执行 fetch.py
  why=...    原因（日志可读）
  trade_date / generated_at 当前数据日期，方便排查
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))


def decide(now, event, force, data, trigger_only=False):
    today = now.date().isoformat()
    hm = now.strftime("%H:%M")
    wd = now.weekday()  # 0=周一
    gen = str(data.get("generated_at") or "")
    trade = str(data.get("as_of") or data.get("trade_date") or "")[:10]

    # 最近一个「应当已有收盘数据」的工作日（不含今天；周一回退到上周五）
    prev_biz = (now.date() - timedelta(days=3 if wd == 0 else 1)).isoformat()

    is_push = event == "push" and not trigger_only

    if force:
        return 1, 1, "push+force：重算并抓数" if is_push else "强制抓数（force）"

    # 以下先按「定时触发」判断数据是否需要抓取（schedule / workflow_dispatch / trigger.txt push）
    if gen[:10] == today and gen[11:16] >= "15:00":
        need, fetch, why = 0, 0, "今天收盘后已更新（generated_at=%s）" % gen
    elif wd >= 5:
        if gen[:10] == today:
            need, fetch, why = 0, 0, "周末今天已抓过（%s）" % gen
        elif trade >= prev_biz:
            need, fetch, why = 0, 0, "周末，%s 数据已最新" % trade
        else:
            need, fetch, why = 1, 1, "周末补抓缺失的 %s 收盘数据" % prev_biz
    elif "09:15" <= hm < "15:05":
        need, fetch, why = 0, 0, "盘中不抓（避免把半天行情当成收盘数据）"
    elif hm < "09:15":
        if gen[:10] == today:
            need, fetch, why = 0, 0, "今天凌晨已补抓过"
        elif trade >= prev_biz:
            need, fetch, why = 0, 0, "盘前：上一交易日 %s 数据已最新" % prev_biz
        else:
            need, fetch, why = 1, 1, "盘前补抓缺失的 %s 收盘数据" % prev_biz
    else:
        need, fetch, why = 1, 1, "收盘后更新"

    if is_push:
        # 改代码/规则/持仓一定要重算；抓不抓数沿用上面的数据新鲜度判断
        return 1, fetch, "push：重算；抓数=%d（%s）" % (fetch, why)
    return need, fetch, why


def main():
    try:
        data = json.load(open("data.json", encoding="utf-8"))
    except Exception:
        data = {}
    raw_now = os.environ.get("GATE_NOW")
    now = datetime.strptime(raw_now, "%Y-%m-%d %H:%M").replace(tzinfo=CST) if raw_now else datetime.now(CST)
    event = os.environ.get("GITHUB_EVENT_NAME", "workflow_dispatch")
    force = os.environ.get("GATE_FORCE", "").strip().lower() in ("1", "true", "yes")
    trigger_only = False
    ep = os.environ.get("GITHUB_EVENT_PATH")
    if event == "push" and ep and os.path.exists(ep):
        try:
            payload = json.load(open(ep, encoding="utf-8"))
            files = set()
            for c in payload.get("commits") or []:
                for key in ("added", "modified", "removed"):
                    files.update(c.get(key) or [])
            if files and files <= {"trigger.txt"}:
                trigger_only = True
        except Exception:
            pass
    if event == "push" and not trigger_only:
        # 兜底：直接看 HEAD 这次提交改了哪些文件（需要 checkout 时 fetch-depth: 2）
        try:
            out = subprocess.run(
                ["git", "diff", "--name-only", "HEAD^", "HEAD"],
                capture_output=True, text=True, timeout=10, check=True,
            ).stdout
            files = {x.strip() for x in out.splitlines() if x.strip()}
            if files == {"trigger.txt"}:
                trigger_only = True
        except Exception:
            pass
    need, fetch, why = decide(now, event, force, data, trigger_only)
    gen = str(data.get("generated_at") or "")
    trade = str(data.get("as_of") or data.get("trade_date") or "")[:10]
    lines = [
        "need=%d" % need,
        "fetch=%d" % fetch,
        "why=%s" % why,
        "trade_date=%s" % trade,
        "generated_at=%s" % gen,
    ]
    out = "\n".join(lines)
    # 所有日志走 stderr，stdout 只留 GITHUB_OUTPUT 内容
    print("gate: %s | event=%s%s now=%s trade_date=%s gen=%s" % (
        why, event, "(trigger)" if trigger_only else "", now.strftime("%F %H:%M"), trade, gen),
          file=sys.stderr)
    print(out)


if __name__ == "__main__":
    main()
