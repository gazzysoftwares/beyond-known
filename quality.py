"""Bounded post observations and private, story-level Instagram feedback."""
import datetime as dt
import json
import math
import re
import subprocess
from statistics import median


def inspect_reel(path, seconds):
    """Decode the finished export before upload. Measure the actual mix, including fades."""
    probe = subprocess.run(['ffprobe', '-v', 'error', '-show_entries',
                            'stream=codec_type,width,height,duration', '-of', 'json', str(path)],
                           capture_output=True, text=True, timeout=20, check=True)
    streams = {s['codec_type']: s for s in json.loads(probe.stdout)['streams']}
    video = streams.get('video', {})
    if (video.get('width'), video.get('height')) != (1080, 1920):
        raise ValueError('Expected a 1080×1920 Reel')
    if 'audio' not in streams:
        raise ValueError('Reel has no audio track')
    for kind in ('video', 'audio'):
        length = float(streams[kind].get('duration') or 0)
        if not math.isfinite(length) or abs(length - seconds) > 0.25:
            raise ValueError(f'Reel {kind} duration differs from the edit by over 0.25s')
    decoded = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-nostats', '-xerror',
                              '-i', str(path), '-map', '0:v:0', '-map', '0:a:0',
                              '-vf', 'scale=180:320,blackdetect=d=0.8:pix_th=0.04',
                              '-af', 'volumedetect', '-f', 'null', '-'],
                             capture_output=True, text=True, errors='replace', timeout=90)
    if decoded.returncode:
        raise ValueError('Reel failed to decode')
    peak = re.search(r'max_volume:\s*(-?[\d.]+) dB', decoded.stderr)
    if not peak or float(peak[1]) < -45:
        raise ValueError('Reel audio is silent or nearly silent')
    black = re.search(r'black_start:([\d.]+)', decoded.stderr)
    if black:
        raise ValueError(f'Black video for at least 0.8s starting at {black[1]}s')
    return {'seconds': round(float(video['duration']), 2), 'peak_db': float(peak[1])}


def observation(previous, current, published, now, scoreable):
    """Keep whole observations together. Never combine counters from different fetches."""
    current = dict(current, observed_at=now.isoformat())
    snapshots = dict(previous.get('_snapshots') or {})
    if published:
        age = (now - published).total_seconds() / 3600
        for label, start in [('24h', 24), ('7d', 168)]:
            if start <= age < start + 24:
                old = snapshots.get(label)
                if not old or (not scoreable(old) and scoreable(current)):
                    snapshots[label] = dict(current, age_hours=round(age, 2))
    if scoreable(previous) and not scoreable(current):
        # Retain the complete row for scoring, and record the unsuccessful refresh separately.
        result = dict(previous, _last_partial=current)
    else:
        result = current
    return dict(result, _snapshots=snapshots)


def experiment_jobs(jobs, start):
    return [j for j in jobs if (j.get('package') or {}).get('experiment_start') == start
            and (j['package'].get('posts') or {}).get('reel', {}).get('media')][:14]


def assignment(jobs, start):
    count = len(experiment_jobs(jobs, start))
    if count < 14:
        return ('number', 'consequence')[count % 2]


def rate(row, key, denominator='reach'):
    value, base = row.get(key), row.get(denominator)
    if not all(type(n) in (int, float) and math.isfinite(n) and n >= 0 for n in (value, base)) or not base:
        return None
    return value / base


def measured(values, scale=1):
    nums = [v * scale for v in values if type(v) in (int, float) and math.isfinite(v) and v >= 0]
    return f'{median(nums):.2f} (n={len(nums)})' if nums else 'unavailable'


def production_breakdown(jobs, analytics, today, job_posts):
    """Group published Reels by the edit that actually rendered, using one age window."""
    first = (today - dt.timedelta(days=30)).isoformat()
    groups = {}
    live = observed = 0
    for job in jobs:
        if not first <= str(job['day']) < today.isoformat():
            continue
        mid = (job_posts(job).get('reel') or {}).get('media')
        if not mid:
            continue
        live += 1
        row = (analytics.get(str(mid), {}).get('_snapshots') or {}).get('24h')
        if not row:
            continue
        observed += 1
        p = job.get('package') or {}
        style = 'Footage' if p.get('clips') else 'Motion art' if p.get('motion_art') else 'Still'
        groups.setdefault(style, []).append(row)
        seconds = p.get('reel_seconds')
        if type(seconds) in (int, float) and math.isfinite(seconds) and seconds > 0:
            band = 'Under 15s' if seconds < 15 else '15–24s' if seconds < 25 else '25s+'
            groups.setdefault(band, []).append(row)
    if not live:
        return []
    lines = [f'30-day Reel breakdown · {observed}/{live} sampled at 24–48h']
    for label in ('Footage', 'Motion art', 'Still', 'Under 15s', '15–24s', '25s+'):
        rows = groups.get(label, [])
        shares = [v for row in rows if (v := rate(row, 'shares')) is not None]
        skips = [v for row in rows if type(v := row.get('reels_skip_rate')) in (int, float) and 0 <= v <= 100]
        parts = []
        if len(shares) >= 3:
            parts.append('shares/1k ' + measured(shares, 1000))
        if len(skips) >= 3:
            parts.append('skip % ' + measured(skips))
        if parts:
            lines.append(' · '.join([label] + parts))
    if len(lines) == 1:
        lines.append('Waiting for three readings per metric and group.')
    return lines


def report(jobs, analytics, today, job_posts, start=''):
    first = (today - dt.timedelta(days=7)).isoformat()
    week = [j for j in jobs if first <= str(j['day']) < today.isoformat()]
    drafts = [j for j in week if j.get('package') and j['status'] not in ('running', 'failed')]
    reels = [j['package'] for j in drafts if j['format'] in ('reel', 'both')]
    checked = sum((j['package'].get('review') or {}).get('approved') is True for j in drafts)
    basic = sum(bool(j['package'].get('basic')) for j in drafts)
    posted = [job_posts(j) for j in week]
    def ids(part):
        return [str(row[part]['media']) for row in posted if (row.get(part) or {}).get('media')]
    def snapshot(mid, label):
        return (analytics.get(mid, {}).get('_snapshots') or {}).get(label, {})
    moving = sum(bool(p.get('clips')) for p in reels)
    animated = sum(bool(p.get('motion_art')) and not p.get('clips') for p in reels)
    narrated = sum(bool(p.get('voice')) for p in reels)
    ready = sum(bool(p.get('voice') and p.get('clips') and (p.get('review') or {}).get('approved')) for p in reels)
    lines = [
        f"Beyond Known · {first} to {today - dt.timedelta(days=1)}",
        f"Story days · {checked} checked · {basic} basic · {7-len(drafts)} without a draft",
        f"Draft attempts · {sum(j.get('attempts') or 0 for j in week)}",
        f"Reel drafts · {len(reels)} total · {narrated} narrated · {moving} moving clips · {animated} motion art · {len(reels)-moving-animated} still",
        f"Checked with voice and footage · {ready}/7 days",
        f"Live from these stories · {len(ids('reel'))} Reels · {len(ids('carousel'))} carousels",
        "Medians at 24–48 hours · missing observations excluded",
    ]
    rows = [snapshot(mid, '24h') for mid in ids('reel')]
    lines.append('Reel shares per 1,000 reached · ' + measured((rate(r, 'shares') for r in rows), 1000))
    lines.append('Three-second skip rate (%) · ' + measured(r.get('reels_skip_rate') for r in rows))
    rows = [snapshot(mid, '24h') for mid in ids('carousel')]
    lines.append('Carousel saves per 1,000 reached · ' + measured((rate(r, 'saved') for r in rows), 1000))
    lines.append('Follows per profile visit (%) · ' + measured((rate(r, 'follows', 'profile_visits') for r in rows), 100))
    lines.extend(production_breakdown(jobs, analytics, today, job_posts))
    if start:
        trial = experiment_jobs(jobs, start)
        lines.append(f"Hook comparison · {len(trial)}/14 live · directional only")
        for style in ('number', 'consequence'):
            group = [j['package']['posts']['reel']['media'] for j in trial if j['package'].get('hook_style') == style]
            for label in ('24h', '7d'):
                rows = [snapshot(str(mid), label) for mid in group]
                lines.append(f"{style} · {label} · shares/1k {measured((rate(r,'shares') for r in rows),1000)}"
                             f" · skip % {measured(r.get('reels_skip_rate') for r in rows)}")
    return '\n'.join(lines)
