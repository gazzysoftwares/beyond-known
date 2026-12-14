// Beyond Known scheduler: starts the GitHub "Daily post" workflow at the exact times.
// GitHub's own schedule often starts runs hours late (one run started 8 hours late), so a
// Cloudflare cron trigger, which fires on time, dispatches the workflow instead. GitHub's schedule
// stays in daily.yml as a backup: runs are serialised and idempotent, so a second run that day
// finds nothing left to do.
//
// Secret: GH_TOKEN, a fine-grained GitHub token for this one repository with
// "Actions: Read and write" and nothing else.
// Primary cron triggers (UTC); GitHub Actions has delayed backup crons in daily.yml:
//   25 4 * * *   09:55 IST  make today's draft; it reaches Telegram around 10:00 IST
//   23 13 * * *  18:53 IST  post the draft if it was approved
//   47 15 * * *  21:17 IST  backup: post a late approval

const REPO = "gazzysoftwares/beyond-known";
const WORKFLOW = "daily.yml";

async function dispatch(env) {
  if (!env.GH_TOKEN) throw new Error("GH_TOKEN secret is not set");
  let last = "";
  for (let attempt = 1; attempt <= 3; attempt++) {
    try {
      const r = await fetch(`https://api.github.com/repos/${REPO}/actions/workflows/${WORKFLOW}/dispatches`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${env.GH_TOKEN}`,
          Accept: "application/vnd.github+json",
          "X-GitHub-Api-Version": "2022-11-28",
          "User-Agent": "beyond-known-scheduler",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ ref: "main", inputs: { mode: "run", format: "auto" } }),
      });
      if (r.status === 204) { console.log(`Dispatched ${WORKFLOW} (attempt ${attempt})`); return; }
      last = `HTTP ${r.status}: ${(await r.text()).slice(0, 200)}`;
      if (r.status === 401 || r.status === 403 || r.status === 404 || r.status === 422) break; // retrying won't help
    } catch (e) {
      last = `Network error: ${e instanceof Error ? e.message : String(e)}`;
    }
    if (attempt < 3) await new Promise((ok) => setTimeout(ok, 5000 * attempt));
  }
  throw new Error(`Dispatch failed: ${last}`);
}

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(dispatch(env));
  },
  async fetch() {
    return new Response("Not found", { status: 404 });
  },
};
