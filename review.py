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


class TelegramUnconfirmed(RuntimeError):
    """Telegram may or may not have carried out the request (timeout or dropped connection after sending)."""


def call(method, data=None, files=None, timeout=60):
    token = _env('TELEGRAM_BOT_TOKEN')
    if not re.fullmatch(r'\d+:[A-Za-z0-9_-]{30,}', token): raise RuntimeError('TELEGRAM_BOT_TOKEN is missing or malformed')
    try: r = requests.post(API.format(token=token, method=method), data=data, files=files, timeout=timeout)
    except requests.ConnectTimeout:
        raise RuntimeError(f'Telegram {method} failed: ConnectTimeout') from None  # never reached Telegram
    except (requests.ReadTimeout, requests.ConnectionError) as e:
        # The request may have been delivered before the connection dropped: the caller must not repeat it blindly.
        # (Exception text would contain the URL, which contains the token: report the type only.)
        raise TelegramUnconfirmed(f'Telegram {method} not confirmed: {type(e).__name__}') from None
    except requests.RequestException as e:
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
    paths = [Path(p) for p in paths]; both = fmt == 'both'; sent = []
    # fmt 'both': the reel (first file) and then the slides. One story, two formats, ONE approval.
    if fmt in ('reel', 'both'):
        with paths[0].open('rb') as f: sent.append(call('sendVideo', {'chat_id': chat, 'supports_streaming': 'true'}, {'video': f}, timeout=180))
    if fmt != 'reel':
        handles = [p.open('rb') for p in (paths[1:] if both else paths)[:10]]
        try:
            media = [{'type': 'photo', 'media': f'attach://p{i}'} for i in range(len(handles))]
            group = call('sendMediaGroup', {'chat_id': chat, 'media': json.dumps(media)}, {f'p{i}': h for i, h in enumerate(handles)}, timeout=180)
            sent += group if isinstance(group, list) else [group]
        finally:
            for h in handles: h.close()
    # The preview's message ids, so a Reject can delete the whole draft (reel, slides and buttons) at once.
    media_ids = [m['message_id'] for m in sent if isinstance(m, dict) and m.get('message_id')]
    image = package.get('image') or {}; sponsor = package.get('sponsor') or {}; funnel = package.get('funnel') or {}
    brief = len(package.get('brief') or [])
    status = [f'Brief points: {brief}']
    warn = brief < 2
    if package.get('reel_failure'):
        status.append('Carousel only · Reel failed: '+package['reel_failure'])
        warn = True
    if fmt in ('reel', 'both'):
        engine = (package.get('voice') or {}).get('engine')
        clips = len(package.get('clips') or [])
        background = 'motion art' if package.get('motion_art') else 'still photo' if image else 'still artwork'
        status += [f"Voiceover: {engine.capitalize() if engine else 'none'}", f"Clips: {clips or background}"]
        warn = warn or not engine or not clips
        check = package.get('reel_check')
        if check: status.append(f"Export checked · {check['seconds']}s · peak {check['peak_db']} dBFS")
        if package.get('audio_recovery'): status.append('Audio fallback: '+package['audio_recovery'])
        if clips:
            opening = package['clips'][0].get('query')
            if opening: status.append(f'Opening search: {opening}')
        if package.get('experiment_start'): status.append(f"Hook: {package.get('hook_style', 'other')}")
    header = (("⚠️ BASIC CARD (made without AI, NOT fact-checked): check the quotes before approving\n" if package.get('basic') else '')
              + ('⚠️ ' if warn else '') + ' · '.join(status) + '\n'
              + f"📝 Beyond Known draft for {day}\n{package.get('category', '')} · {package.get('topic', '')}\n"
              + ("🎬 + 🖼 Reel and carousel of the same story: ONE approval covers both.\n" if both else '')
              + ''.join(f"⚠️ {note}\n" for note in package.get('copy_notes') or [])
              + (f"First comment: {package['first_comment']}\n" if package.get('first_comment') else '')
              + f"Fact-check: {str((package.get('review') or {}).get('reason', ''))[:300]}\n"
              + (f"Image: {image.get('credit', '')}\n" if image else '')
              + (f"Music: {(package.get('music') or {}).get('credit', '')}\n" if package.get('music') else '')
              + (f"Sponsor: {sponsor['name']} (labelled in the caption, the channel post and on the end slide)"
                 + (f" · {sponsor['url']}" if sponsor.get('url') else '') + '\n' if sponsor.get('name') else '')
              + (f"Newsletter link (channel post): {funnel['newsletter']}\n" if funnel.get('newsletter') else '')
              + '\n— Caption' + (' (same on the reel and the carousel)' if both else '') + ' —\n')
    footer = ('\n\nApprove to post it: the reel goes out at the next scheduled run (18:53 or 21:17 IST), the carousel at a later run, at least 2 hours after. No answer = not posted.'
              if both else '\n\nApprove to post it at the next scheduled run (18:53 or 21:17 IST). No answer = not posted.')
    text = header + caption_text + footer
    # Send overflow before exposing approval buttons. Include those IDs in reject cleanup.
    if len(text) > CAPTION_LIMIT:
        preview = header + caption_text
        while preview:
            end = len(preview)
            if end > CAPTION_LIMIT:
                end = preview.rfind('\n', 1, CAPTION_LIMIT)
                end = end + 1 if end > 0 else CAPTION_LIMIT
            part, preview = preview[:end], preview[end:]
            if not part.strip(): continue
            result = call('sendMessage', {'chat_id': chat, 'text': part, 'disable_web_page_preview': 'true'})
            media_ids.append(result['message_id'])
        text = f"Beyond Known draft for {day} · {package.get('topic', '')}\n" + ' · '.join(status) + '\nFull preview above.' + footer
    buttons = {'inline_keyboard': [[{'text': '✅ Approve', 'callback_data': f'a:{day}:{token}'},
                                    {'text': '❌ Reject', 'callback_data': f'r:{day}:{token}'}]]}
    msg = call('sendMessage', {'chat_id': chat, 'text': text, 'disable_web_page_preview': 'true', 'reply_markup': json.dumps(buttons)})
    # The message id and text (without the footer) let later runs show the posting status on this message.
    return {'chat': str(chat), 'id': (msg or {}).get('message_id') if isinstance(msg, dict) else None, 'text': text[:len(text) - len(footer)],
            'media': media_ids}


def review_status(ref, status, links=()):
    """Best effort: replace the review message's footer/status with `status`. Its decision buttons are
    replaced by link buttons (label, https url), or removed when there are none."""
    if not configured() or not isinstance(ref, dict) or not ref.get('id') or not ref.get('text'): return
    row = [{'text': t, 'url': u} for t, u in links if t and str(u or '').startswith('https://')]
    status = status[:600]  # the status line always survives; the draft text above it is shortened instead
    try: call('editMessageText', {'chat_id': ref.get('chat') or _env('TELEGRAM_ADMIN_CHAT_ID'), 'message_id': int(ref['id']),
                                  'text': ref['text'][:CAPTION_LIMIT - len(status) - 2] + '\n\n' + status, 'disable_web_page_preview': 'true',
                                  'reply_markup': json.dumps({'inline_keyboard': [row] if row else []})}, timeout=20)
    except Exception: pass


def channel_link(message_id):
    """https link to a channel post: t.me/<name>/<id> for a public channel, t.me/c/<id>/<id> (members only) otherwise."""
    try: c, mid = channel(), int(message_id)
    except (RuntimeError, TypeError, ValueError): return ''
    if c.startswith('@'): return f'https://t.me/{c[1:]}/{mid}'
    if c.startswith('-100'): return f'https://t.me/c/{c[4:]}/{mid}'
    return ''


def channel():
    """Public channel to post approved drafts to: @username or -100... id (TELEGRAM_POST_CHAT_ID)."""
    c = _env('TELEGRAM_POST_CHAT_ID')
    if c and not re.fullmatch(r'@[A-Za-z][A-Za-z0-9_]{4,31}|-100\d{5,15}', c): raise RuntimeError('TELEGRAM_POST_CHAT_ID must be @channelname or -100... id')
    return c


def post_to_channel(urls, caption_html, fmt, photo_url=None):
    """Post the approved draft to the channel in the house style: ONE image (the clean photo when there
    is one, otherwise the cover slide) or the reel, with the HTML caption. Returns the message id.
    A caption over Telegram's 1024-unit media limit follows as a separate message."""
    chat = channel()
    short = fits_media_caption(caption_html)
    cap = {'caption': caption_html, 'parse_mode': 'HTML'} if short else {}
    if fmt == 'reel':
        first = call('sendVideo', {'chat_id': chat, 'video': urls[0], 'supports_streaming': 'true', **cap}, timeout=180)['message_id']
    else:
        first = call('sendPhoto', {'chat_id': chat, 'photo': photo_url or urls[0], **cap}, timeout=180)['message_id']
    if not short:
        # The media is already public: record it even if the follow-up caption message fails.
        try: call('sendMessage', {'chat_id': chat, 'text': caption_html[:CAPTION_LIMIT], 'parse_mode': 'HTML', 'disable_web_page_preview': 'true'})
        except RuntimeError as e: notify(f'⚠️ Channel post went out, but its caption message failed ({e}). Add the caption by hand if needed.'[:300])
    return str(first)


def pin(message_id, previous=None):
    """Pin our post in the channel (silently) and unpin the previous one, so only the latest is pinned.
    Telegram requires the bot's 'Edit messages' admin right to pin in a channel."""
    chat = channel()
    call('pinChatMessage', {'chat_id': chat, 'message_id': int(message_id), 'disable_notification': 'true'}, timeout=20)
    if previous and str(previous) != str(message_id):
        try: call('unpinChatMessage', {'chat_id': chat, 'message_id': int(previous)}, timeout=20)
        except RuntimeError: pass  # already unpinned or deleted


def find_in_channel(want_head, after_id, span=30, head=lambda t: ' '.join(str(t or '').split())[:60].casefold()):
    """Find our post in the channel. Bots never receive their own channel posts as updates, so look
    directly: forward each message after the last known one (silently) to the admin chat, compare
    its text, and delete the copy at once. Returns the matching message id or None."""
    chat, admin, misses = channel(), _env('TELEGRAM_ADMIN_CHAT_ID'), 0
    for mid in range(int(after_id) + 1, int(after_id) + 1 + span):
        try: msg = call('forwardMessage', {'chat_id': admin, 'from_chat_id': chat, 'message_id': mid, 'disable_notification': 'true'}, timeout=20)
        except RuntimeError:
            misses += 1
            if misses >= 5: break  # past the end of the channel
            continue
        misses = 0
        try: call('deleteMessage', {'chat_id': admin, 'message_id': msg['message_id']}, timeout=20)
        except RuntimeError: pass
        if want_head and head(msg.get('caption') or msg.get('text')) == want_head: return mid
    return None


def fits_media_caption(text):
    """Telegram limits media captions to 1024 UTF-16 code units (emoji count as 2) of visible text:
    the limit applies after entity parsing, so HTML tags and link addresses don't count."""
    import html
    visible = html.unescape(re.sub(r'<[^>]+>', '', str(text or '')))
    return len(visible.encode('utf-16-le')) // 2 <= 1024


def notify(text):
    """Best-effort status message to the admin (failures, publishes). Never raises."""
    if not configured(): return False
    try:
        call('sendMessage', {'chat_id': _env('TELEGRAM_ADMIN_CHAT_ID'), 'text': text[:CAPTION_LIMIT], 'disable_web_page_preview': 'true'}, timeout=20)
        return True
    except Exception: return False


def setup(function_url):
    """One-time setup, run from GitHub Actions (Telegram may be unreachable elsewhere).
    Without TELEGRAM_ADMIN_CHAT_ID: lists private chats that messaged the bot, so the admin's chat ID
    can be stored. With it: points the bot's webhook at the Edge Function and sends a test message."""
    me = call('getMe')
    out = {'bot': '@' + me.get('username', '')}
    if not _env('TELEGRAM_ADMIN_CHAT_ID') and _env('TELEGRAM_WEBHOOK_SECRET'):
        # The webhook function answers any private message with the sender's ID, so the owner sees
        # immediately whether the message reached this bot.
        call('setWebhook', {'url': function_url, 'secret_token': _env('TELEGRAM_WEBHOOK_SECRET'), 'drop_pending_updates': 'true',
                            'allowed_updates': json.dumps(['callback_query', 'message', 'channel_post'])})
        out['next'] = 'Message the bot from the approver account: it replies with that account\'s Telegram ID'
        return out
    if not _env('TELEGRAM_ADMIN_CHAT_ID'):
        call('deleteWebhook')  # getUpdates only works without a webhook
        chats = {}
        updates = call('getUpdates', {'timeout': '0'})
        out['updates_received'] = len(updates)
        info = call('getWebhookInfo')
        out['webhook_after_delete'] = {'url_set': bool(info.get('url')), 'pending': info.get('pending_update_count')}
        for u in updates:
            m = u.get('message') or u.get('my_chat_member') or (u.get('callback_query') or {}).get('message') or {}
            c = m.get('chat') or {}
            if c.get('type') == 'private': chats[str(c['id'])] = '@' + (c.get('username') or c.get('first_name') or '?')
        out['private_chats'] = chats or 'none yet: open the bot in Telegram, press Start, then run telegram-setup again'
        return out
    secret = _env('TELEGRAM_WEBHOOK_SECRET')
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,256}', secret): raise RuntimeError('TELEGRAM_WEBHOOK_SECRET must be 16-256 of A-Z a-z 0-9 _ -')
    call('setWebhook', {'url': function_url, 'secret_token': secret, 'drop_pending_updates': 'true',
                        'allowed_updates': json.dumps(['callback_query', 'message', 'channel_post'])})
    info = call('getWebhookInfo')
    out['webhook'] = {'url_set': info.get('url') == function_url, 'pending': info.get('pending_update_count'), 'last_error': info.get('last_error_message', '')}
    call('sendMessage', {'chat_id': _env('TELEGRAM_ADMIN_CHAT_ID'), 'text': '✅ Beyond Known is connected. Daily drafts will arrive here for approval.'})
    out['test_message'] = 'sent'
    if channel():
        chat = call('getChat', {'chat_id': channel()})
        member = call('getChatMember', {'chat_id': chat['id'], 'user_id': me['id']})
        can_post = member.get('status') == 'creator' or (member.get('status') == 'administrator' and member.get('can_post_messages', chat.get('type') != 'channel'))
        can_pin = member.get('status') == 'creator' or (member.get('status') == 'administrator' and bool(member.get('can_edit_messages')))
        out['channel'] = {'title': chat.get('title'), 'type': chat.get('type'), 'id': chat['id'], 'bot_status': member.get('status'), 'can_post': bool(can_post), 'can_pin': bool(can_pin)}
        if not can_pin: out['channel']['pin_fix'] = 'Give @' + me.get('username', '') + ' the "Edit messages of others" admin right in the channel so it can pin posts'
        if not can_post: out['channel']['fix'] = 'Add @' + me.get('username', '') + ' as an administrator of the channel with "Post messages" permission'
    return out
