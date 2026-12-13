// Telegram webhook for Beyond Known draft review (Supabase Edge Function, free tier).
// Telegram calls this when the admin taps Approve / Reject. It records the decision through the
// bk_review RPC (compare-and-set on a one-time token) and answers the tap in the webhook response,
// so the function needs no bot token. Secrets: TELEGRAM_WEBHOOK_SECRET, TELEGRAM_ADMIN_CHAT_ID,
// BK_SECRET_KEY (the project's sb_secret_ key; never exposed to a browser).
// Deployed with --no-verify-jwt because Telegram can't send a Supabase JWT; the secret header is checked instead.

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const answer = (id: string, text: string) =>
  json({ method: "answerCallbackQuery", callback_query_id: id, text, show_alert: true });

// The scheduled runs (UTC) that post approved drafts; keep in sync with .github/workflows/daily.yml.
const RUNS = [[4, 25], [13, 23], [15, 47]];

function nextRun(now = new Date()): string {
  const mins = now.getUTCHours() * 60 + now.getUTCMinutes();
  const next = RUNS.find(([h, m]) => h * 60 + m > mins + 2) ?? RUNS[0];
  const ist = (next[0] * 60 + next[1] + 330) % 1440; // IST = UTC+5:30
  const when = `${String(Math.floor(ist / 60)).padStart(2, "0")}:${String(ist % 60).padStart(2, "0")} IST`;
  return (RUNS.find(([h, m]) => h * 60 + m > mins + 2) ? "today ~" : "tomorrow ~") + when;
}

// The review message with its buttons removed and a status line in place of the "Approve to post" footer.
function withStatus(cq: any, status: string) {
  const msg = cq.message;
  if (!msg?.chat?.id || !msg.message_id || typeof msg.text !== "string") return null;
  const base = msg.text.replace(/\s*Approve to post it[\s\S]*$/, "").replace(/\s*(✅ APPROVED|❌ REJECTED|ℹ️ No longer open)[\s\S]*$/, "").trimEnd();
  return { method: "editMessageText", chat_id: msg.chat.id, message_id: msg.message_id,
           text: `${base.slice(0, 4096 - status.length - 2)}\n\n${status}`, disable_web_page_preview: true,
           reply_markup: { inline_keyboard: [] } };
}

// The draft's preview message ids (slides or reel), stored by the pipeline with the review message.
async function previewIds(day: string): Promise<number[]> {
  const key = Deno.env.get("BK_SECRET_KEY") ?? "";
  try {
    const r = await fetch(`${Deno.env.get("SUPABASE_URL")}/rest/v1/bk_jobs?day=eq.${day}&select=review:package->review_msg->media`,
      { headers: { apikey: key, Authorization: `Bearer ${key}` } });
    if (!r.ok) return [];
    const ids = (await r.json())?.[0]?.review;
    return Array.isArray(ids) ? ids.filter((x: unknown) => Number.isInteger(x) && (x as number) > 0).slice(0, 20) : [];
  } catch (_) { return []; }
}

// Answers the tap (toast) through the Bot API, so the webhook response itself can edit the message.
// Without TELEGRAM_BOT_TOKEN the tap spinner simply times out; the message still updates.
async function toast(id: string, text: string): Promise<boolean> {
  const token = Deno.env.get("TELEGRAM_BOT_TOKEN") ?? "";
  if (!/^\d+:[A-Za-z0-9_-]{30,}$/.test(token)) return false;
  try {
    const r = await fetch(`https://api.telegram.org/bot${token}/answerCallbackQuery`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ callback_query_id: id, text }),
    });
    return r.ok;
  } catch (_) { return false; }
}

function same(a: string, b: string): boolean {
  if (!a || !b || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

Deno.serve(async (req) => {
  if (req.method !== "POST") return new Response("ok");
  const secret = Deno.env.get("TELEGRAM_WEBHOOK_SECRET") ?? "";
  if (!secret || !same(req.headers.get("x-telegram-bot-api-secret-token") ?? "", secret)) {
    return new Response("forbidden", { status: 403 });
  }
  let update: any;
  try { update = await req.json(); } catch { return new Response("ok"); }
  const post = update?.channel_post;
  if (post?.chat?.id) {
    // Record what appears in OUR channel, so a run can confirm an unconfirmed send instead of repeating it.
    const want = (Deno.env.get("TELEGRAM_POST_CHAT_ID") ?? "").replace(/^@/, "").toLowerCase();
    const isOurs = want && (String(post.chat.id) === want || String(post.chat.username ?? "").toLowerCase() === want);
    if (isOurs) {
      const key = Deno.env.get("BK_SECRET_KEY") ?? "";
      try {
        await fetch(`${Deno.env.get("SUPABASE_URL")}/rest/v1/bk_channel_posts?on_conflict=chat,message_id`, {
          method: "POST",
          headers: { apikey: key, Authorization: `Bearer ${key}`, "content-type": "application/json",
                     Prefer: "resolution=ignore-duplicates,return=minimal" },
          body: JSON.stringify({ chat: want, message_id: post.message_id, media_group_id: String(post.media_group_id ?? ""),
                                 text_head: String(post.caption ?? post.text ?? "").slice(0, 120) }),
        });
      } catch (_) { /* best effort; Telegram must still get a 200 */ }
    }
    return new Response("ok");
  }
  const msg = update?.message;
  if (msg?.chat?.type === "private" && msg.chat.id) {
    // Lets the bot owner find the ID to set as TELEGRAM_ADMIN_CHAT_ID. Reveals only the sender's own ID.
    const admin = String(msg.chat.id) === (Deno.env.get("TELEGRAM_ADMIN_CHAT_ID") ?? "x");
    return json({ method: "sendMessage", chat_id: msg.chat.id,
      text: `👋 Beyond Known review bot. Your Telegram ID: ${msg.chat.id}` +
        (admin ? "\n✅ You are the approver: daily drafts arrive here." : "\nSend this ID to whoever runs Beyond Known to become the approver.") });
  }
  const cq = update?.callback_query;
  if (!cq?.id) return new Response("ok"); // ignore everything else

  if (String(cq.from?.id ?? "") !== (Deno.env.get("TELEGRAM_ADMIN_CHAT_ID") ?? "x")) {
    return answer(cq.id, "Only the Beyond Known admin can review drafts.");
  }
  const m = /^(a|r):(\d{4}-\d{2}-\d{2}):([A-Za-z0-9_-]{8,40})$/.exec(String(cq.data ?? ""));
  if (!m) return answer(cq.id, "Unknown button.");
  const decision = m[1] === "a" ? "approved" : "rejected";

  const key = Deno.env.get("BK_SECRET_KEY") ?? "";
  let result = "error";
  try {
    const r = await fetch(`${Deno.env.get("SUPABASE_URL")}/rest/v1/rpc/bk_review`, {
      method: "POST",
      headers: { apikey: key, Authorization: `Bearer ${key}`, "content-type": "application/json" },
      body: JSON.stringify({ p_day: m[2], p_token: m[3], p_decision: decision }),
    });
    result = r.ok ? String(await r.json()) : `error ${r.status}`;
  } catch (_) { /* answered below */ }

  const stamp = new Date(Date.now() + 330 * 60000).toISOString().slice(11, 16) + " IST";
  let status = "", reply = "";
  if (result === "ok" && decision === "approved") {
    status = `✅ APPROVED at ${stamp}
⏳ Posting ${nextRun()} to Instagram and the Telegram channel. This message updates with the links once it's live.`;
    reply = `✅ Approved. Posting ${nextRun()}.`;
  } else if (result === "ok") {
    // Rejected: remove the whole draft (preview and this message) so the chat keeps only what matters.
    reply = `❌ Rejected. Nothing will be posted for ${m[2]}; the draft was removed.`;
    const chat = cq.message?.chat?.id, own = cq.message?.message_id;
    if (chat && own) {
      await toast(cq.id, reply);
      const ids = [...new Set([...(await previewIds(m[2])), own])];
      return json({ method: "deleteMessages", chat_id: chat, message_ids: ids });
    }
    status = `❌ REJECTED at ${stamp}. Nothing will be posted for ${m[2]}.`;
  } else if (/^(draft|approved|publishing|published|rejected|expired|failed|stale|not_found)$/.test(result)) {
    if (result === "draft" || result === "not_found") result = "replaced by a newer draft";
    status = `ℹ️ No longer open: this draft is ${result}.`;
    reply = `No change: this draft is ${result}.`;
  } else {
    return answer(cq.id, `Could not record your answer (${result}). Try again in a minute.`); // buttons stay
  }
  const edit = withStatus(cq, status);
  if (!edit) return answer(cq.id, reply);
  await toast(cq.id, reply);
  return json(edit);
});
