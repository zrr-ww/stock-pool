# 外部定时器：Cloudflare Worker

GitHub 免费的 `schedule` 不可靠（实测延迟 8 小时到次日凌晨，还会被跳过）。
这里用 Cloudflare Workers 的 Cron Triggers 做主触发：工作日 16:30 / 16:50 / 17:15
自动更新仓库里的 `trigger.txt`，push 事件立即启动 `update` 工作流。

> GitHub Actions 里的 `schedule` 仍然保留，仅作兜底；`gate.py` 已经能自愈，
> 延迟到凌晨也只会补抓缺失的上一交易日收盘数据。

## 部署步骤（手机浏览器也能做）

1. 登录 <https://dash.cloudflare.com/>（没有账号就注册一个，免费）。
2. 左侧 **Workers & Pages** → **Create** → **Create Worker**，名字填 `stock-pool-cron`，先 Deploy。
3. 点 **Edit code**，把本目录 `worker.js` 的内容整段粘贴进去，Deploy。
4. 进入该 Worker → **Settings** → **Variables and Secrets** → **Add**：
   - Type：**Secret**
   - Variable name：`GITHUB_TOKEN`
   - Value：仓库专用 fine-grained PAT（对 `zrr-ww/stock-pool` 只有 **Contents: Read and write** 即可，本机 `/root/.config/github/stock-pool.token` 那个就是）
5. 进入 **Settings** → **Triggers** → **Cron Triggers** → **Add Cron Trigger**，依次添加（UTC 时间，北京时间 = UTC+8）：
   - `30 8 * * 1-5`  → 16:30
   - `50 8 * * 1-5`  → 16:50
   - `15 9 * * 1-5`  → 17:15
6. 验证：Cron 改成 `*/1 * * * *` 等一两分钟，在 Worker 的 **Logs** 看到 `{"skipped":"今天收盘后已更新…"}` 或 `{"triggered":"…"}` 就说明通了，然后把验证用的 cron 删掉。

也可以命令行部署：`npx wrangler deploy`，然后 `npx wrangler secret put GITHUB_TOKEN`。

## 它怎么判断要不要触发

- 北京时间 15:00 前：不触发。
- 读出仓库 `data.json` 的 `generated_at`，如果已经是今天 15:00 以后更新的：不触发（省一次 commit）。
- 否则提交一次 `trigger.txt`，push 事件会跑 `update.yml`；`gate.py` 再判断抓数/重算。

## 为什么不用 workflow_dispatch

现有仓库 token 只有 Contents 权限，调用 `workflow_dispatch` 会 403。
改用提交 `trigger.txt` 触发 push，权限不变，效果一样是立即启动。
如果以后新建了带 **Actions: write** 权限的 fine-grained PAT，也可以直接把
`worker.js` 里的触发方式换成 POST `.../actions/workflows/update.yml/dispatches`。
