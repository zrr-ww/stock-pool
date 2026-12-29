#!/usr/bin/env python3
"""手机端定时触发 GitHub Actions 更新（stock-pool）。

逻辑：
1. 读仓库里 data.json 的 generated_at；若已是今天（北京时间）就直接退出；
2. 否则通过 GitHub API 更新 trigger.txt 并提交（push 事件会立刻启动 update 工作流）；
3. 轮询本次运行，等待完成并输出结果。
只用 /root/.config/github/stock-pool.token 里的 fine-grained token。
"""
import base64, datetime, json, sys, time, urllib.error, urllib.request

TOKEN_PATH = "/root/.config/github/stock-pool.token"
OWNER, REPO, BRANCH = "zrr-ww", "stock-pool", "main"
API = f"https://api.github.com/repos/{OWNER}/{REPO}"
CST = datetime.timezone(datetime.timedelta(hours=8))


def token():
    return open(TOKEN_PATH).read().strip()


def api(url, method="GET", data=None, raw=False):
    req = urllib.request.Request(
        url, method=method,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"User-Agent": "stock-pool-auto-trigger",
                 "Authorization": "Bearer " + token(),
                 "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            body = r.read().decode()
            return r.status, (body if raw else json.loads(body))
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]


def data_generated_at():
    s, b = api(f"{API}/contents/data.json?ref={BRANCH}")
    if s != 200:
        return None
    try:
        d = json.loads(base64.b64decode(b["content"]))
        return str(d.get("generated_at", ""))
    except Exception:
        return None


def main():
    now = datetime.datetime.now(CST)
    today = now.strftime("%Y-%m-%d")
    gen = data_generated_at() or ""
    # 只认“今天收盘后(>=15:00)抓的数”；凌晨/盘中抓的不算，避免挡掉收盘后更新
    if gen.startswith(today) and gen[11:16] >= "15:00":
        print(f"今日收盘后已更新（generated_at={gen}）")
        return 0
    if now.hour < 15:
        print("未到收盘更新时间（15:00 后），本次不触发")
        return 0

    # 更新 trigger.txt 触发 push 事件
    s, cur = api(f"{API}/contents/trigger.txt?ref={BRANCH}")
    sha = cur.get("sha") if s == 200 and isinstance(cur, dict) else None
    content = now.strftime("%Y-%m-%d %H:%M:%S") + "\n"
    payload = {"message": f"chore: 定时触发更新 {content.strip()}",
               "content": base64.b64encode(content.encode()).decode(),
               "branch": BRANCH}
    if sha:
        payload["sha"] = sha
    s, b = api(f"{API}/contents/trigger.txt", "PUT", payload)
    if s not in (200, 201):
        print(f"触发失败：{s} {b}")
        return 1
    start = datetime.datetime.now(datetime.UTC) - datetime.timedelta(seconds=30)

    # 轮询本次运行
    for _ in range(40):  # 最多 ~8 分钟
        time.sleep(12)
        s, runs = api(f"{API}/actions/workflows/update.yml/runs?per_page=5")
        if s != 200:
            continue
        mine = None
        for r in runs.get("workflow_runs", []):
            created = datetime.datetime.fromisoformat(r["created_at"].replace("Z", "+00:00"))
            if r["event"] == "push" and created >= start:
                mine = r
                break
        if not mine:
            continue
        if mine["status"] == "completed":
            gen2 = data_generated_at() or ""
            ok = mine["conclusion"] == "success" and gen2.startswith(today)
            print(("更新完成：" if ok else "更新异常：") +
                  f"run={mine['conclusion']} generated_at={gen2} {mine['html_url']}")
            return 0 if ok else 2
    print("已触发但 8 分钟内未跑完，稍后会自动完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
