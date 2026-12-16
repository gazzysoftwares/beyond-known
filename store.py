"""Persistent state: SQLite locally, Supabase (PostgreSQL via the Data API) in the cloud.

Both backends expose the same operations. Every write that belongs to a run is guarded by the
run_id that owns the day's lease, so a stale or concurrent run can never overwrite another's state.
"""
from __future__ import annotations
import datetime as dt, json, os, sqlite3, time
from pathlib import Path

SCHEMA_VERSION = 6  # Supabase migration version this code expects (supabase/migrations)
TOPIC_STATUSES = ('published', 'publishing', 'draft', 'approved', 'rejected')  # topics not to repeat


def _env(name, default=''): return (os.getenv(name) or default).strip()
def utcnow(): return dt.datetime.now(dt.timezone.utc)


def open_store(root: Path):
    backend = _env('DB_BACKEND', 'auto').lower()
    have_supabase = bool(_env('SUPABASE_URL') and _env('SUPABASE_SECRET_KEY'))
    if backend == 'supabase' or (backend == 'auto' and have_supabase):
        if not have_supabase: raise RuntimeError('Set SUPABASE_URL and SUPABASE_SECRET_KEY')
        return SupabaseStore(_env('SUPABASE_URL'), _env('SUPABASE_SECRET_KEY'))
    if backend not in ('auto', 'sqlite'): raise ValueError('DB_BACKEND must be auto, sqlite or supabase')
    if _env('GITHUB_ACTIONS') == 'true' and _env('ALLOW_EPHEMERAL_SQLITE').lower() != 'true':
        # The runner filesystem is discarded after every job: SQLite there would forget that a post
        # was already published and break idempotency.
        raise RuntimeError('Refusing SQLite on GitHub Actions: configure SUPABASE_URL and SUPABASE_SECRET_KEY')
    return SQLiteStore(Path(_env('SQLITE_PATH') or root / 'state.sqlite3'))


# --------------------------------------------------------------------------- SQLite

SQLITE_MIGRATIONS = [
    # 1: the original schema (kept so existing state.sqlite3 files upgrade in place)
    ["CREATE TABLE IF NOT EXISTS jobs(day TEXT PRIMARY KEY,status TEXT,topic TEXT,container TEXT,media TEXT)"],
    # 2: serverless-era columns and tables, mirroring supabase/migrations
    ["ALTER TABLE jobs ADD COLUMN format TEXT NOT NULL DEFAULT ''",
     "ALTER TABLE jobs ADD COLUMN run_id TEXT NOT NULL DEFAULT ''",
     "ALTER TABLE jobs ADD COLUMN lease_expires REAL",
     "ALTER TABLE jobs ADD COLUMN attempts INTEGER NOT NULL DEFAULT 1",
     "ALTER TABLE jobs ADD COLUMN package TEXT",
     "ALTER TABLE jobs ADD COLUMN error TEXT NOT NULL DEFAULT ''",
     "ALTER TABLE jobs ADD COLUMN updated_at TEXT",
     "CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY,day TEXT NOT NULL,trigger TEXT NOT NULL DEFAULT '',started_at TEXT NOT NULL,finished_at TEXT,duration_seconds INTEGER,outcome TEXT NOT NULL DEFAULT 'running')",
     "CREATE TABLE IF NOT EXISTS quota_usage(period TEXT NOT NULL,resource TEXT NOT NULL,used INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(period,resource))",
     "CREATE TABLE IF NOT EXISTS media_objects(id INTEGER PRIMARY KEY AUTOINCREMENT,day TEXT NOT NULL,backend TEXT NOT NULL,object_key TEXT NOT NULL,public_url TEXT NOT NULL,bytes INTEGER NOT NULL DEFAULT 0,status TEXT NOT NULL DEFAULT 'active',created_at TEXT NOT NULL,deleted_at TEXT,UNIQUE(backend,object_key))",
     "CREATE TABLE IF NOT EXISTS analytics(media_id TEXT PRIMARY KEY,day TEXT NOT NULL,metrics TEXT NOT NULL DEFAULT '{}',fetched_at TEXT NOT NULL)",
     "CREATE TABLE IF NOT EXISTS run_events(id INTEGER PRIMARY KEY AUTOINCREMENT,run_id TEXT NOT NULL DEFAULT '',day TEXT,level TEXT NOT NULL,message TEXT NOT NULL,created_at TEXT NOT NULL)"],
    # 3: Telegram review (mirrors supabase/migrations/20261130100000_review_flow.sql)
    ["ALTER TABLE jobs ADD COLUMN review_token TEXT NOT NULL DEFAULT ''",
     "ALTER TABLE jobs ADD COLUMN review_deadline TEXT",
     "ALTER TABLE jobs ADD COLUMN reviewed_at TEXT",
     "ALTER TABLE jobs ADD COLUMN media_urls TEXT"],
    # 4: Telegram channel posting (mirrors 20261130120000_telegram_channel.sql)
    ["ALTER TABLE jobs ADD COLUMN telegram_post TEXT NOT NULL DEFAULT ''"],
    # 5: settings maintained by the runs (mirrors 20261130140000_settings.sql)
    ["CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL,updated_at TEXT NOT NULL)"],
    # 6: posts seen in our Telegram channel (mirrors 20261203120000_channel_posts.sql)
    ["CREATE TABLE IF NOT EXISTS channel_posts(id INTEGER PRIMARY KEY AUTOINCREMENT,chat TEXT NOT NULL,message_id INTEGER NOT NULL,media_group_id TEXT NOT NULL DEFAULT '',text_head TEXT NOT NULL DEFAULT '',posted_at TEXT NOT NULL,UNIQUE(chat,message_id))"],
]
JOB_FIELDS = {'status', 'topic', 'format', 'container', 'media', 'package', 'error', 'lease_expires', 'review_token', 'review_deadline', 'media_urls', 'telegram_post'}
JSON_FIELDS = ('package', 'media_urls')


class SQLiteStore:
    name = 'sqlite'

    def __init__(self, path: Path):
        self.path = path
        self.db = sqlite3.connect(path, timeout=15, isolation_level=None)  # explicit transactions
        self.db.row_factory = sqlite3.Row
        self.migrate()

    def close(self): self.db.close()

    def migrate(self):
        version = self.db.execute('PRAGMA user_version').fetchone()[0]
        for number, statements in enumerate(SQLITE_MIGRATIONS[version:], start=version + 1):
            self.db.execute('BEGIN IMMEDIATE')
            try:
                for sql in statements:
                    try: self.db.execute(sql)
                    except sqlite3.OperationalError as e:
                        if 'duplicate column' not in str(e): raise
                self.db.execute(f'PRAGMA user_version={number}')
                self.db.execute('COMMIT')
            except Exception:
                self.db.execute('ROLLBACK'); raise
        return self.db.execute('PRAGMA user_version').fetchone()[0]

    def check_schema(self): return self.migrate()

    def claim(self, day, run_id, lease_seconds, max_attempts):
        self.db.execute('BEGIN IMMEDIATE')  # serialises concurrent local runs
        try:
            row = self.db.execute('SELECT status,lease_expires,attempts FROM jobs WHERE day=?', (day,)).fetchone()
            lease = time.time() + lease_seconds
            if row is None:
                self.db.execute("INSERT INTO jobs(day,status,topic,container,media,run_id,lease_expires,attempts,updated_at) VALUES (?,?,?,?,?,?,?,1,?)",
                                (day, 'running', '', '', '', run_id, lease, utcnow().isoformat()))
                result = {'claimed': True, 'status': 'running', 'attempts': 1}
            elif (row['status'] == 'failed' or (row['status'] == 'running' and (row['lease_expires'] or 0) < time.time())) and row['attempts'] < max_attempts:
                self.db.execute("UPDATE jobs SET status='running',run_id=?,lease_expires=?,attempts=attempts+1,error='',updated_at=? WHERE day=?",
                                (run_id, lease, utcnow().isoformat(), day))
                result = {'claimed': True, 'status': 'running', 'attempts': row['attempts'] + 1}
            else:
                result = {'claimed': False, 'status': row['status'], 'attempts': row['attempts']}
            self.db.execute('COMMIT'); return result
        except Exception:
            self.db.execute('ROLLBACK'); raise

    def _set(self, fields):
        bad = set(fields) - JOB_FIELDS
        if bad: raise ValueError('Unknown job fields: ' + ', '.join(sorted(bad)))
        fields = {k: (json.dumps(v, ensure_ascii=False) if k in JSON_FIELDS and v is not None else v) for k, v in fields.items()}
        fields['updated_at'] = utcnow().isoformat()
        return ','.join(f'{k}=?' for k in fields), list(fields.values())

    def update_job(self, day, run_id, **fields):
        sql, values = self._set(fields)
        cur = self.db.execute(f'UPDATE jobs SET {sql} WHERE day=? AND run_id=?', (*values, day, run_id))
        if cur.rowcount != 1: raise RuntimeError('Lost the job lock for ' + day)

    def transition(self, day, from_status, run_id=None, **fields):
        """Compare-and-set on status (and optionally the owning run_id)."""
        sql, values = self._set(fields)
        where, args = 'day=? AND status=?', [day, from_status]
        if run_id is not None: where += ' AND run_id=?'; args.append(run_id)
        return self.db.execute(f'UPDATE jobs SET {sql} WHERE {where}', (*values, *args)).rowcount == 1

    @staticmethod
    def _job(r):
        d = dict(r)
        for k in JSON_FIELDS:
            if isinstance(d.get(k), str) and d[k]:
                try: d[k] = json.loads(d[k])
                except ValueError: pass
        return d

    def jobs_with_status(self, status):
        return [self._job(r) for r in self.db.execute('SELECT * FROM jobs WHERE status=? ORDER BY day', (status,))]

    def get_job(self, day):
        r = self.db.execute('SELECT * FROM jobs WHERE day=?', (day,)).fetchone()
        return self._job(r) if r else None

    def recent_topics(self, limit=30):
        marks = ','.join('?' * len(TOPIC_STATUSES))
        return [r[0] for r in self.db.execute(f"SELECT topic FROM jobs WHERE status IN ({marks}) AND topic<>'' ORDER BY day DESC LIMIT ?", (*TOPIC_STATUSES, limit))]

    def channel_posts(self, since):
        return [dict(r) for r in self.db.execute('SELECT message_id,text_head,posted_at FROM channel_posts WHERE posted_at>=? ORDER BY posted_at', (since,))]

    def add_channel_post(self, chat, message_id, text_head, media_group_id=''):
        self.db.execute('INSERT OR IGNORE INTO channel_posts(chat,message_id,media_group_id,text_head,posted_at) VALUES (?,?,?,?,?)', (chat, message_id, media_group_id, text_head, utcnow().isoformat()))

    def prune_channel_posts(self, before):
        self.db.execute('DELETE FROM channel_posts WHERE posted_at<?', (before,))

    def get_setting(self, key):
        r = self.db.execute('SELECT value,updated_at FROM settings WHERE key=?', (key,)).fetchone()
        return dict(r) if r else None

    def set_setting(self, key, value):
        self.db.execute('INSERT INTO settings(key,value,updated_at) VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at', (key, value, utcnow().isoformat()))

    def review(self, day, token, decision):
        """Same contract as the bk_review RPC (used by tests and local runs)."""
        if decision not in ('approved', 'rejected') or not token: return 'invalid'
        now = utcnow(); keep = (now + dt.timedelta(hours=24)).isoformat()  # same rule as bk_review v5
        cur = self.db.execute("UPDATE jobs SET status=?,reviewed_at=?,review_deadline=CASE WHEN ?='approved' THEN MAX(COALESCE(review_deadline,?),?) ELSE review_deadline END "
                              "WHERE day=? AND status='draft' AND review_token=? AND (review_deadline IS NULL OR review_deadline>?)",
                              (decision, now.isoformat(), decision, keep, keep, day, token, now.isoformat()))
        if cur.rowcount == 1: return 'ok'
        row = self.db.execute('SELECT status FROM jobs WHERE day=?', (day,)).fetchone()
        return row[0] if row else 'not_found'

    def begin_publish(self, day, run_id, lease_seconds):
        cur = self.db.execute("UPDATE jobs SET run_id=?,lease_expires=?,error='',updated_at=? WHERE day=? AND status='approved' AND (lease_expires IS NULL OR lease_expires<?) AND (review_deadline IS NULL OR review_deadline>?)",
                              (run_id, time.time() + lease_seconds, utcnow().isoformat(), day, time.time(), utcnow().isoformat()))
        return cur.rowcount == 1

    def quality_jobs(self, day):
        rows = self.db.execute("SELECT day,status,format,media,attempts,package FROM jobs WHERE day>=? ORDER BY day", (day,))
        return [self._job(r) for r in rows]

    def analytics_since(self, day):
        rows = self.db.execute("SELECT media_id,metrics FROM analytics WHERE day>=?", (day,))
        return {str(r['media_id']): json.loads(r['metrics'] or '{}') for r in rows}

    def published_since(self, day):
        """Jobs with something live on Instagram since `day`: published ones, and approved ones still waiting
        to post their second format. The package carries each post's media id (package['posts'])."""
        return [self._job(r) for r in self.db.execute("SELECT day,media,format,package FROM jobs WHERE status IN ('published','approved') AND day>=? ORDER BY day", (day,))]

    def post_performance(self, day):
        """Published posts since `day` with their topic, category and latest Instagram metrics: one row per
        Instagram post, so a day with a reel and a carousel gives two."""
        rows = self.db.execute("SELECT j.day,j.topic,j.format,j.package,a.media_id,a.metrics FROM analytics a JOIN jobs j ON j.day=a.day WHERE j.status='published' AND j.day>=? ORDER BY j.day", (day,))
        out = []
        for r in rows:
            try: pkg = json.loads(r['package'] or '{}')
            except ValueError: pkg = {}
            cat = pkg.get('category', '') if isinstance(pkg, dict) else ''
            slides = pkg.get('slides') if isinstance(pkg, dict) else []
            slides = slides if isinstance(slides, list) else []
            hook = (pkg.get('hook') if isinstance(pkg, dict) else '') or next((s.get('heading') for s in slides if isinstance(s, dict)), '')
            out.append({'day': r['day'], 'topic': r['topic'], 'category': cat, 'hook': hook,
                        'reel_beats': pkg.get('reel_beats', []) if isinstance(pkg, dict) else [],
                        'slide_sequence': [s.get('heading','') for s in slides if isinstance(s,dict)],
                        'format': r['format'], 'media_id': r['media_id'], 'metrics': json.loads(r['metrics'] or '{}')})
        return out

    def consume_quota(self, period, resource, amount, limit):
        if amount > limit: return False
        self.db.execute('BEGIN IMMEDIATE')
        try:
            used = self.quota_used(period, resource)
            ok = used + amount <= limit
            if ok: self.db.execute('INSERT INTO quota_usage(period,resource,used) VALUES (?,?,?) ON CONFLICT(period,resource) DO UPDATE SET used=used+excluded.used', (period, resource, amount))
            self.db.execute('COMMIT'); return ok
        except Exception:
            self.db.execute('ROLLBACK'); raise

    def quota_used(self, period, resource):
        r = self.db.execute('SELECT used FROM quota_usage WHERE period=? AND resource=?', (period, resource)).fetchone()
        return r[0] if r else 0

    def add_media(self, day, backend, key, url, size):
        self.db.execute('INSERT INTO media_objects(day,backend,object_key,public_url,bytes,created_at) VALUES (?,?,?,?,?,?)', (day, backend, key, url, size, utcnow().isoformat()))

    def active_media(self, day=None, older_than=None):
        sql, args = "SELECT * FROM media_objects WHERE status='active'", []
        if day: sql += ' AND day=?'; args.append(day)
        if older_than: sql += ' AND created_at<?'; args.append(older_than.isoformat())
        return [dict(r) for r in self.db.execute(sql, args)]

    def active_media_bytes(self):
        return self.db.execute("SELECT COALESCE(SUM(bytes),0) FROM media_objects WHERE status='active'").fetchone()[0]

    def mark_media_deleted(self, ids):
        for i in ids: self.db.execute("UPDATE media_objects SET status='deleted',deleted_at=? WHERE id=?", (utcnow().isoformat(), i))

    def upsert_analytics(self, media_id, day, metrics):
        self.db.execute('INSERT INTO analytics(media_id,day,metrics,fetched_at) VALUES (?,?,?,?) ON CONFLICT(media_id) DO UPDATE SET metrics=excluded.metrics,fetched_at=excluded.fetched_at',
                        (media_id, day, json.dumps(metrics), utcnow().isoformat()))

    def start_run(self, run_id, day, trigger):
        self.db.execute('INSERT OR IGNORE INTO runs(run_id,day,trigger,started_at) VALUES (?,?,?,?)', (run_id, day, trigger, utcnow().isoformat()))

    def finish_run(self, run_id, outcome, seconds):
        self.db.execute('UPDATE runs SET finished_at=?,duration_seconds=?,outcome=? WHERE run_id=?', (utcnow().isoformat(), seconds, outcome, run_id))

    def add_events(self, events):
        for e in events: self.db.execute('INSERT INTO run_events(run_id,day,level,message,created_at) VALUES (?,?,?,?,?)', (e['run_id'], e['day'], e['level'], e['message'], e['created_at']))

    def prune_events(self, before):
        self.db.execute('DELETE FROM run_events WHERE created_at<?', (before.isoformat(),))

    def db_size(self): return None  # local disk: no free-tier cap


# --------------------------------------------------------------------------- Supabase

class SupabaseStore:
    """Talks to Supabase over HTTPS (PostgREST). Needs only the server-side secret key, which must
    never be shipped to a browser; the bk_* tables deny the publishable/anon key entirely."""
    name = 'supabase'

    def __init__(self, url, key, session=None):
        import requests
        if not url.startswith('https://'): raise ValueError('SUPABASE_URL must be https://')
        if key.startswith('sb_publishable_'): raise ValueError('SUPABASE_SECRET_KEY must be a secret/service_role key, not the publishable key')
        self.base = url.rstrip('/') + '/rest/v1'
        self.http = session or requests.Session()
        # Same headers supabase-js sends; works for sb_secret_ keys and legacy service_role JWTs.
        self.http.headers.update({'apikey': key, 'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})

    def close(self): self.http.close()

    def _req(self, method, path, params=None, body=None, prefer=None):
        headers = {'Prefer': prefer} if prefer else {}
        r = self.http.request(method, self.base + path, params=params, data=None if body is None else json.dumps(body, ensure_ascii=False, default=str), headers=headers, timeout=30)
        if not r.ok: raise RuntimeError(f'Supabase {method} {path.split("?")[0]} failed: HTTP {r.status_code} {r.text[:200]}')
        return r.json() if r.content else None

    def rpc(self, fn, **args): return self._req('POST', '/rpc/' + fn, body=args)

    def check_schema(self):
        rows = self._req('GET', '/bk_schema_info', {'select': 'version'})
        version = rows[0]['version'] if rows else 0
        if version < SCHEMA_VERSION: raise RuntimeError(f'Supabase schema v{version} < v{SCHEMA_VERSION}: apply supabase/migrations')
        return version

    def claim(self, day, run_id, lease_seconds, max_attempts):
        return self.rpc('bk_claim_job', p_day=day, p_run_id=run_id, p_lease_seconds=lease_seconds, p_max_attempts=max_attempts)

    @staticmethod
    def _fields(fields):
        bad = set(fields) - JOB_FIELDS
        if bad: raise ValueError('Unknown job fields: ' + ', '.join(sorted(bad)))
        out = dict(fields)
        if 'lease_expires' in out and isinstance(out['lease_expires'], (int, float)):
            out['lease_expires'] = dt.datetime.fromtimestamp(out['lease_expires'], dt.timezone.utc).isoformat()
        return out

    def update_job(self, day, run_id, **fields):
        rows = self._req('PATCH', '/bk_jobs', {'day': 'eq.' + day, 'run_id': 'eq.' + run_id}, self._fields(fields), 'return=representation')
        if len(rows or []) != 1: raise RuntimeError('Lost the job lock for ' + day)

    def transition(self, day, from_status, run_id=None, **fields):
        params = {'day': 'eq.' + day, 'status': 'eq.' + from_status}
        if run_id is not None: params['run_id'] = 'eq.' + run_id
        rows = self._req('PATCH', '/bk_jobs', params, self._fields(fields), 'return=representation')
        return len(rows or []) == 1

    def jobs_with_status(self, status):
        return self._req('GET', '/bk_jobs', {'status': 'eq.' + status, 'order': 'day.asc', 'select': '*'})

    def get_job(self, day):
        rows = self._req('GET', '/bk_jobs', {'day': 'eq.' + day, 'select': '*'})
        return rows[0] if rows else None

    def recent_topics(self, limit=30):
        rows = self._req('GET', '/bk_jobs', {'select': 'topic', 'status': 'in.(' + ','.join(TOPIC_STATUSES) + ')', 'topic': 'neq.', 'order': 'day.desc', 'limit': str(limit)})
        return [r['topic'] for r in rows]

    def channel_posts(self, since):
        return self._req('GET', '/bk_channel_posts', {'select': 'message_id,text_head,posted_at', 'posted_at': 'gte.' + since, 'order': 'posted_at.asc'})

    def prune_channel_posts(self, before):
        self._req('DELETE', '/bk_channel_posts', {'posted_at': 'lt.' + before}, prefer='return=minimal')

    def get_setting(self, key):
        rows = self._req('GET', '/bk_settings', {'key': 'eq.' + key, 'select': 'value,updated_at'})
        return rows[0] if rows else None

    def set_setting(self, key, value):
        self._req('POST', '/bk_settings', {'on_conflict': 'key'}, {'key': key, 'value': value, 'updated_at': utcnow().isoformat()}, 'resolution=merge-duplicates,return=minimal')

    def review(self, day, token, decision):
        return self.rpc('bk_review', p_day=day, p_token=token, p_decision=decision)

    def begin_publish(self, day, run_id, lease_seconds):
        return self.rpc('bk_begin_publish', p_day=day, p_run_id=run_id, p_lease_seconds=lease_seconds) is True

    def quality_jobs(self, day):
        return self._req('GET', '/bk_jobs', {'select': 'day,status,format,media,attempts,package', 'day': 'gte.' + day, 'order': 'day.asc'})

    def analytics_since(self, day):
        rows = self._req('GET', '/bk_analytics', {'select': 'media_id,metrics', 'day': 'gte.' + day})
        return {str(r['media_id']): r.get('metrics') or {} for r in rows}

    def published_since(self, day):
        rows = self._req('GET', '/bk_jobs', {'select': 'day,media,format,posts:package->posts', 'status': 'in.(published,approved)', 'day': 'gte.' + day, 'order': 'day.asc'})
        return [{'day': r['day'], 'media': r.get('media') or '', 'format': r.get('format') or '', 'package': {'posts': r.get('posts')}} for r in rows or []]

    def post_performance(self, day):
        jobs = {str(j['day']): j for j in self._req('GET', '/bk_jobs', {'select': 'day,topic,format,category:package->>category,hook:package->>hook,reel_beats:package->reel_beats,slides:package->slides', 'status': 'eq.published', 'day': 'gte.' + day})}
        out = []
        for a in self._req('GET', '/bk_analytics', {'select': 'media_id,day,metrics', 'day': 'gte.' + day, 'order': 'day.asc'}):
            j = jobs.get(str(a['day']))
            if j: out.append({'day': str(a['day']), 'topic': j.get('topic') or '', 'category': j.get('category') or '', 'hook': j.get('hook') or '',
                              'reel_beats': j.get('reel_beats') or [],
                              'slide_sequence': [s.get('heading','') for s in (j.get('slides') or []) if isinstance(s,dict)], 'format': j.get('format') or '',
                              'media_id': a.get('media_id') or '', 'metrics': a.get('metrics') or {}})
        return out

    def consume_quota(self, period, resource, amount, limit):
        return self.rpc('bk_consume_quota', p_period=period, p_resource=resource, p_amount=amount, p_limit=limit) is True

    def quota_used(self, period, resource):
        rows = self._req('GET', '/bk_quota_usage', {'select': 'used', 'period': 'eq.' + period, 'resource': 'eq.' + resource})
        return rows[0]['used'] if rows else 0

    def add_media(self, day, backend, key, url, size):
        self._req('POST', '/bk_media_objects', body={'day': day, 'backend': backend, 'object_key': key, 'public_url': url, 'bytes': size}, prefer='return=minimal')

    def active_media(self, day=None, older_than=None):
        params = {'status': 'eq.active', 'select': '*'}
        if day: params['day'] = 'eq.' + day
        if older_than: params['created_at'] = 'lt.' + older_than.isoformat()
        return self._req('GET', '/bk_media_objects', params)

    def active_media_bytes(self):
        return sum(r['bytes'] for r in self._req('GET', '/bk_media_objects', {'status': 'eq.active', 'select': 'bytes'}))

    def mark_media_deleted(self, ids):
        if ids: self._req('PATCH', '/bk_media_objects', {'id': 'in.(' + ','.join(str(int(i)) for i in ids) + ')'}, {'status': 'deleted', 'deleted_at': utcnow().isoformat()}, 'return=minimal')

    def upsert_analytics(self, media_id, day, metrics):
        self._req('POST', '/bk_analytics', {'on_conflict': 'media_id'}, {'media_id': media_id, 'day': day, 'metrics': metrics, 'fetched_at': utcnow().isoformat()}, 'resolution=merge-duplicates,return=minimal')

    def start_run(self, run_id, day, trigger):
        self._req('POST', '/bk_runs', {'on_conflict': 'run_id'}, {'run_id': run_id, 'day': day, 'trigger': trigger}, 'resolution=ignore-duplicates,return=minimal')

    def finish_run(self, run_id, outcome, seconds):
        self._req('PATCH', '/bk_runs', {'run_id': 'eq.' + run_id}, {'finished_at': utcnow().isoformat(), 'duration_seconds': seconds, 'outcome': outcome}, 'return=minimal')

    def add_events(self, events):
        if events: self._req('POST', '/bk_run_events', body=events, prefer='return=minimal')

    def prune_events(self, before):
        self._req('DELETE', '/bk_run_events', {'created_at': 'lt.' + before.isoformat()}, prefer='return=minimal')

    def db_size(self): return int(self.rpc('bk_db_size'))
