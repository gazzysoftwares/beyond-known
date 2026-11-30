"""Human review through a private Telegram bot (free Bot API).

The daily run sends the rendered draft with Approve / Reject buttons. A tap goes to the
`telegram-review` Supabase Edge Function (webhook, no polling), which records the decision with the
bk_review RPC. A later scheduled run publishes approved drafts. Fail closed: if the draft can't be
sent, it is never approved and never published.
"""
from __future__ import annotations
import json, os, re
from pathlib import Path
import requests

API = 'https://api.telegram.org/bot{token}/{method}'
CAPTION_LIMIT = 4096


def _env(name, default=''): return (os.getenv(name) or default).strip()
def configured(): return bool(_env('TELEGRAM_BOT_TOKEN') and _env('TELEGRAM_ADMIN_CHAT_ID'))


def call(method, data=None, files=None, timeout=60):
    token = _env('TELEGRAM_BOT_TOKEN')
    if not re.fullmatch(r'\d+:[A-Za-z0-9_-]{30,}', token): raise RuntimeError('TELEGRAM_BOT_TOKEN is missing or malformed')
    try: r = requests.post(API.format(token=token, method=method), data=data, files=files, timeout=timeout)
    except requests.RequestException as e:
        # The exception text usually contains the URL, which contains the token: report the type only.
        raise RuntimeError(f'Telegram {method} failed: {type(e).__name__}') from None
    try: body = r.json()
    except ValueError: body = {}
    if not r.ok or not body.get('ok'):
        # Never echo the URL (it contains the token).
        raise RuntimeError(f'Telegram {method} failed: HTTP {r.status_code} {str(body.get("description", ""))[:160]}')
    return body['result']


def send_review(day, token, paths, caption_text, package, fmt, chat_id=None):
    """Send the draft exactly as it would be posted, then a message with the decision buttons."""
    chat = chat_id or _env('TELEGRAM_ADMIN_CHAT_ID')
    paths = [Path(p) for p in paths]
    if fmt == 'reel':
        with paths[0].open('rb') as f: call('sendVideo', {'chat_id': chat, 'supports_streaming': 'true'}, {'video': f}, timeout=180)
    else:
        handles = [p.open('rb') for p in paths[:10]]
        try:
            media = [{'type': 'photo', 'media': f'attach://p{i}'} for i in range(len(handles))]
            call('sendMediaGroup', {'chat_id': chat, 'media': json.dumps(media)}, {f'p{i}': h for i, h in enumerate(handles)}, timeout=180)
        finally:
            for h in handles: h.close()
    image = package.get('image') or {}
    header = (f"📝 Beyond Known draft for {day}\n{package.get('category', '')} · {package.get('topic', '')}\n"
              f"Fact-check: {(package.get('review') or {}).get('reason', '')}\n"
              + (f"Image: {image.get('credit', '')}\n" if image else '')
              + '\n— Caption —\n')
    footer = '\n\nApprove to post it at the next scheduled run (18:53 or 21:17 IST). No answer = not posted.'
    text = header + caption_text[:CAPTION_LIMIT - len(header) - len(footer)] + footer
    buttons = {'inline_keyboard': [[{'text': '✅ Approve', 'callback_data': f'a:{day}:{token}'},
                                    {'text': '❌ Reject', 'callback_data': f'r:{day}:{token}'}]]}
    call('sendMessage', {'chat_id': chat, 'text': text, 'disable_web_page_preview': 'true', 'reply_markup': json.dumps(buttons)})


def notify(text):
    """Best-effort status message to the admin (failures, publishes). Never raises."""
    if not configured(): return
    try: call('sendMessage', {'chat_id': _env('TELEGRAM_ADMIN_CHAT_ID'), 'text': text[:CAPTION_LIMIT], 'disable_web_page_preview': 'true'}, timeout=20)
    except Exception: pass


def setup(function_url):
    """One-time setup, run from GitHub Actions (Telegram may be unreachable elsewhere).
    Without TELEGRAM_ADMIN_CHAT_ID: lists private chats that messaged the bot, so the admin's chat ID
    can be stored. With it: points the bot's webhook at the Edge Function and sends a test message."""
    me = call('getMe')
    out = {'bot': '@' + me.get('username', '')}
    if not _env('TELEGRAM_ADMIN_CHAT_ID'):
        call('deleteWebhook')  # getUpdates only works without a webhook
        chats = {}
        updates = call('getUpdates', {'timeout': '0'})
        out['updates_received'] = len(updates)
        for u in updates:
            m = u.get('message') or u.get('my_chat_member') or (u.get('callback_query') or {}).get('message') or {}
            c = m.get('chat') or {}
            if c.get('type') == 'private': chats[str(c['id'])] = '@' + (c.get('username') or c.get('first_name') or '?')
        out['private_chats'] = chats or 'none yet: open the bot in Telegram, press Start, then run telegram-setup again'
        return out
    secret = _env('TELEGRAM_WEBHOOK_SECRET')
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,256}', secret): raise RuntimeError('TELEGRAM_WEBHOOK_SECRET must be 16-256 of A-Z a-z 0-9 _ -')
    call('setWebhook', {'url': function_url, 'secret_token': secret, 'drop_pending_updates': 'true',
                        'allowed_updates': json.dumps(['callback_query'])})
    info = call('getWebhookInfo')
    out['webhook'] = {'url_set': info.get('url') == function_url, 'pending': info.get('pending_update_count'), 'last_error': info.get('last_error_message', '')}
    call('sendMessage', {'chat_id': _env('TELEGRAM_ADMIN_CHAT_ID'), 'text': '✅ Beyond Known is connected. Daily drafts will arrive here for approval.'})
    out['test_message'] = 'sent'
    return out
