// Cloudflare Worker 外部定时器（stock-pool）
// 作用：每个工作日 16:30 / 16:50 / 17:15（北京时间）由 Cloudflare Cron 触发，
//       通过 GitHub Contents API 更新仓库里的 trigger.txt，
//       push 事件会立即启动 update 工作流（不经过 GitHub 那套会延迟的 schedule）。
//
// 需要的 Secret：GITHUB_TOKEN
//   仓库专用的 fine-grained PAT，权限只需要 Contents: Read and write（现有 token 即可）。
//
// Cron 配置（UTC，北京时间减 8 小时）：
//   30 8 * * 1-5   → 16:30
//   50 8 * * 1-5   → 16:50 补跑（当天已更新会自动跳过）
//   15 9 * * 1-5   → 17:15 补跑

const OWNER = "zrr-ww";
const REPO = "stock-pool";
const BRANCH = "main";
const FILE = "trigger.txt";

async function gh(env, path, init = {}) {
  const res = await fetch(`https://api.github.com/repos/${OWNER}/${REPO}/${path}`, {
    ...init,
    headers: {
      "User-Agent": "stock-pool-scheduler",
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      "Content-Type": "application/json",
      ...(init.headers || {}),
    },
  });
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch (_) {}
  return { ok: res.ok, status: res.status, data, text };
}

function decodeBase64Utf8(b64) {
  const bin = atob((b64 || "").replace(/\n/g, ""));
  const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}

// 北京时间（固定 UTC+8）
function cstParts() {
  const iso = new Date(Date.now() + 8 * 3600 * 1000).toISOString();
  return { date: iso.slice(0, 10), hm: iso.slice(11, 16), stamp: `${iso.slice(0, 10)} ${iso.slice(11, 19)}` };
}

async function trigger(env) {
  const cst = cstParts();
  if (cst.hm < "15:00") return { skipped: "未到 15:00（北京时间），不触发" };

  // 今天收盘后已经更新过就不重复触发
  const dj = await gh(env, `contents/data.json?ref=${BRANCH}`);
  if (dj.ok && dj.data && dj.data.content) {
    try {
      const data = JSON.parse(decodeBase64Utf8(dj.data.content));
      const gen = String(data.generated_at || "");
      if (gen.slice(0, 10) === cst.date && gen.slice(11, 16) >= "15:00") {
        return { skipped: `今天收盘后已更新（generated_at=${gen}）` };
      }
    } catch (_) {}
  }

  const cur = await gh(env, `contents/${FILE}?ref=${BRANCH}`);
  if (!cur.ok || !cur.data || !cur.data.sha) {
    throw new Error(`读取 ${FILE} 失败：HTTP ${cur.status} ${cur.text.slice(0, 200)}`);
  }
  const content = `${cst.stamp}\n`;
  const put = await gh(env, `contents/${FILE}`, {
    method: "PUT",
    body: JSON.stringify({
      message: `chore: 外部定时触发更新 ${cst.stamp}`,
      content: btoa(content), // 纯 ASCII 时间戳，btoa 足够
      sha: cur.data.sha,
      branch: BRANCH,
    }),
  });
  if (!put.ok) throw new Error(`更新 ${FILE} 失败：HTTP ${put.status} ${put.text.slice(0, 300)}`);
  return { triggered: cst.stamp, commit: put.data?.commit?.sha };
}

export default {
  async scheduled(controller, env, ctx) {
    try {
      const r = await trigger(env);
      console.log(JSON.stringify(r));
    } catch (e) {
      console.error("trigger failed:", e && e.stack ? e.stack : String(e));
      throw e;
    }
  },
};
