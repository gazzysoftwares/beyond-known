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

function same(a: string, b: string): boolean {
  if (!a || !b || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

Deno.serve(async (req) => {
  if (req.method !== "POST") return new Response("ok");
  const secret = Deno.env.get("TELEGRAM_WEBHOOK_SECRET") ?? "";
  if (!same(req.headers.get("x-telegram-bot-api-secret-token") ?? "", secret)) {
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

  if (result === "ok") {
    return answer(cq.id, decision === "approved"
      ? `✅ Approved. ${m[2]} will be posted at the next scheduled run.`
      : `❌ Rejected. Nothing will be posted for ${m[2]}.`);
  }
  return answer(cq.id, `No change: this draft is ${result}.`);
});
