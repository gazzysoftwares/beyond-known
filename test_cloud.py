"""Offline tests for persistence, locking, idempotency, quotas, media cleanup and reconciliation."""
import json, os, re, sqlite3, tempfile, time, unittest, unittest.mock
from pathlib import Path
from unittest.mock import patch
import os; os.environ['BK_NO_DOTENV']='1'
os.environ['QUIET_HOURS']='off'  # these tests simulate runs at the real clock time; night must not skip them
import main, store, media, music


class FakeHost:
    name = 'fake'
    def __init__(self): self.uploaded, self.deleted = [], []
    def upload(self, path, key): self.uploaded.append(key); return key, 'https://media.example/' + key
    def delete(self, keys): self.deleted.extend(keys)


class FakeIG:
    """Minimal stand-in for graph.instagram.com. Feed posts land in `published`, Stories in `stories`
    and first comments in `comments`, so each can be counted on its own."""
    def __init__(self, container_state='FINISHED', publish_error=False, story_error=False, comment_error=None, used=0, total=100):
        self.calls, self.n, self.state, self.publish_error, self.published = [], 0, container_state, publish_error, []
        self.story_error, self.comment_error, self.used, self.total = story_error, comment_error, used, total
        self.stories, self.comments, self.containers = [], [], {}
    def __call__(self, method, path, params):
        self.calls.append((method, path))
        if path.endswith('/content_publishing_limit'): return {'data': [{'quota_usage': self.used + len(self.published) + len(self.stories), 'config': {'quota_total': self.total}}]}
        if path.endswith('/media_publish'):
            if params['creation_id'].startswith('s'):
                if self.story_error: raise RuntimeError('Instagram HTTP 500 (story)')
                self.stories.append(self.containers[params['creation_id']]); return {'id': '7000' + str(len(self.stories))}
            if self.publish_error: raise RuntimeError('network dropped after request')
            self.published.append(params['creation_id']); return {'id': '9000' + str(len(self.published))}
        if path.endswith('/comments'):
            if self.comment_error: raise self.comment_error
            self.comments.append((path.split('/')[0], params['message'])); return {'id': 'cm' + str(len(self.comments))}
        if path.endswith('/media'):
            self.n += 1; cid = ('s' if params.get('media_type') == 'STORIES' else 'c') + str(self.n)
            self.containers[cid] = dict(params); return {'id': cid}
        if method == 'GET' and 'status_code' in params.get('fields', ''): return {'status_code': self.state}
        if path.endswith('/insights'): return {'data': [{'name': 'reach', 'values': [{'value': 42}]}]}
        return {}


PACKAGE = {'topic': 'Fixture topic', 'category': 'Science', 'brand_fit': 90, 'caption': 'Caption', 'brief':['How it works: A.','The key number: B.','Still unknown: C.'], 'hashtags': ['#Science'],
           'evidence_ids': [0, 1], 'slides': [{'heading': 'Heading', 'body': 'Body text'}] * 5,
           'sources': [{'url': 'https://a.example/x'}, {'url': 'https://b.example/y'}], 'review': {'approved': True}}

BASE_ENV = {'GEMINI_API_KEY': 'k', 'GEMINI_MODEL': 'm', 'IG_USER_ID': '123', 'IG_ACCESS_TOKEN': 't', 'IG_API_VERSION': 'v1.0',
            'DB_BACKEND': 'sqlite', 'GITHUB_ACTIONS': '', 'GITHUB_RUN_ID': '', 'SUPABASE_URL': '', 'SUPABASE_SECRET_KEY': '',
            'ANALYTICS_DAYS': '7', 'IG_DAILY_PUBLISH_LIMIT': '1', 'MAX_ATTEMPTS_PER_DAY': '2',
            'MEDIA_KIT_DAYS': '0'}  # the weekly media kit has its own tests


class SQLiteStoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(); self.path = Path(self.dir.name) / 's.sqlite3'
    def tearDown(self): self.dir.cleanup()

    def test_legacy_database_is_migrated_in_place(self):
        db = sqlite3.connect(self.path)
        db.execute('CREATE TABLE jobs(day TEXT PRIMARY KEY,status TEXT,topic TEXT,container TEXT,media TEXT)')
        db.execute("INSERT INTO jobs VALUES ('2026-01-01','published','Old topic','c1','m1')"); db.commit(); db.close()
        st = store.SQLiteStore(self.path)
        self.assertEqual(st.check_schema(), len(store.SQLITE_MIGRATIONS))
        self.assertEqual(st.recent_topics(), ['Old topic'])
        self.assertFalse(st.claim('2026-01-01', 'r', 60, 5)['claimed'])  # published days are final
        st.close()
        st = store.SQLiteStore(self.path); self.assertEqual(st.check_schema(), len(store.SQLITE_MIGRATIONS)); st.close()  # idempotent

    def test_claim_lock_and_retry_rules(self):
        st = store.SQLiteStore(self.path)
        self.assertTrue(st.claim('d', 'a', 60, 2)['claimed'])
        self.assertFalse(st.claim('d', 'b', 60, 2)['claimed'])          # live lease blocks a second run
        with self.assertRaises(RuntimeError): st.update_job('d', 'b', topic='x')  # non-owner cannot write
        st.update_job('d', 'a', status='failed')
        self.assertTrue(st.claim('d', 'b', 60, 2)['claimed'])           # failed -> one retry
        st.update_job('d', 'b', status='failed')
        self.assertFalse(st.claim('d', 'c', 60, 2)['claimed'])          # attempts exhausted
        self.assertTrue(st.claim('e', 'a', -1, 2)['claimed'])           # expired lease...
        self.assertTrue(st.claim('e', 'b', 60, 2)['claimed'])           # ...can be taken over
        st.update_job('e', 'b', status='publishing')
        self.assertFalse(st.claim('e', 'c', 60, 9)['claimed'])          # publishing is never re-claimed
        st.close()

    def test_quota_is_capped(self):
        st = store.SQLiteStore(self.path)
        self.assertTrue(st.consume_quota('p', 'x', 2, 3)); self.assertFalse(st.consume_quota('p', 'x', 2, 3))
        self.assertTrue(st.consume_quota('p', 'x', 1, 3)); self.assertEqual(st.quota_used('p', 'x'), 3)
        self.assertFalse(st.consume_quota('p', 'y', 5, 3)); st.close()

    def test_refuses_sqlite_on_github_actions(self):
        with patch.dict(os.environ, {'GITHUB_ACTIONS': 'true', 'DB_BACKEND': 'auto', 'SUPABASE_URL': '', 'SUPABASE_SECRET_KEY': '', 'ALLOW_EPHEMERAL_SQLITE': ''}):
            with self.assertRaises(RuntimeError): store.open_store(Path(self.dir.name))


class FakeResponse:
    def __init__(self, status=200, payload=None):
        self.status_code, self._p = status, payload; self.ok = status < 400
        self.content = b'' if payload is None else json.dumps(payload).encode(); self.text = self.content.decode()
    def json(self): return self._p


class FakeSession:
    def __init__(self, responses): self.headers, self.requests, self.responses = {}, [], list(responses)
    def request(self, method, url, **kw): self.requests.append((method, url, kw)); return self.responses.pop(0)
    def close(self): pass


class PerformanceTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(); self.st = store.SQLiteStore(Path(self.dir.name) / 's.sqlite3')
    def tearDown(self): self.st.close(); self.dir.cleanup()
    def post(self, day, cat, reach, shares=0, status='published'):
        self.st.claim(day, 'r', 60, 2)
        self.st.update_job(day, 'r', status=status, topic='T ' + day, package={'category': cat}, media='1' + day.replace('-', ''))
        self.st.upsert_analytics('1' + day.replace('-', ''), day, {'reach': reach, 'shares': shares, 'saved': 0, 'likes': 0, 'comments': 0, 'reposts': 0})
    def test_viral_niche_detected_and_passed_to_ai(self):
        today = main.now().date()
        d = lambda n: (today - main.dt.timedelta(days=n)).isoformat()
        self.post(d(1), 'Cybersecurity', 5000, 200); self.post(d(2), 'Cybersecurity', 4000, 150)
        self.post(d(3), 'Space', 600); self.post(d(4), 'Space', 500); self.post(d(5), 'Math', 400)
        self.post(d(6), 'AI', 99999, status='draft')  # unpublished: ignored
        perf = main.performance(self.st)
        self.assertEqual(perf['viral_niches'], ['Cybersecurity'])
        self.assertEqual(perf['niches'][0]['posts'], 2); self.assertEqual(perf['top_posts'][0]['category'], 'Cybersecurity')
        seen = {}
        def fake_ai(prompt, data, small=None): seen.update(data); return {'skip': True}
        with patch.object(main, 'ai', side_effect=fake_ai), self.assertRaises(ValueError):
            main.editorial([], [{'url': 'https://a.example/1', 'text': 'x — y'}, {'url': 'https://b.example/2', 'text': 'x — y'}], [], perf)
        self.assertEqual(seen['performance']['viral_niches'], ['Cybersecurity'])
    def test_too_little_data_means_no_trend(self):
        self.post(main.now().date().isoformat(), 'Space', 100)
        self.assertIsNone(main.performance(self.st))


class SupabaseStoreTests(unittest.TestCase):
    def test_rejects_publishable_key_and_plain_http(self):
        with self.assertRaises(ValueError): store.SupabaseStore('https://x.supabase.co', 'sb_publishable_abc', FakeSession([]))
        with self.assertRaises(ValueError): store.SupabaseStore('http://x.supabase.co', 'sb_secret_abc', FakeSession([]))

    def test_rpc_headers_and_lock_guard(self):
        s = FakeSession([FakeResponse(200, {'claimed': True}), FakeResponse(200, [])])
        st = store.SupabaseStore('https://x.supabase.co', 'sb_secret_abc', s)
        self.assertTrue(st.claim('2026-01-01', 'r', 60, 2)['claimed'])
        method, url, kw = s.requests[0]
        self.assertEqual((method, url), ('POST', 'https://x.supabase.co/rest/v1/rpc/bk_claim_job'))
        self.assertEqual(s.headers['apikey'], 'sb_secret_abc')
        self.assertEqual(json.loads(kw['data'])['p_max_attempts'], 2)
        with self.assertRaises(RuntimeError): st.update_job('2026-01-01', 'other', status='draft')  # 0 rows -> lock lost
        self.assertEqual(s.requests[1][2]['params'], {'day': 'eq.2026-01-01', 'run_id': 'eq.other'})

    def test_schema_version_enforced(self):
        st = store.SupabaseStore('https://x.supabase.co', 'k', FakeSession([FakeResponse(200, [])]))
        with self.assertRaises(RuntimeError): st.check_schema()

    def test_http_errors_do_not_leak_key(self):
        st = store.SupabaseStore('https://x.supabase.co', 'sb_secret_TOPSECRET', FakeSession([FakeResponse(401, {'message': 'bad'})]))
        with self.assertRaises(RuntimeError) as e: st.quota_used('p', 'r')
        self.assertNotIn('TOPSECRET', str(e.exception))


class DailyRunTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(); root = Path(self.dir.name)
        self.env = patch.dict(os.environ, {**BASE_ENV, 'SQLITE_PATH': str(root / 's.sqlite3'), 'AUTO_PUBLISH': 'true', 'CONTENT_FORMAT': 'carousel', 'REQUIRE_APPROVAL': 'false'})
        self.env.start()
        self.host = FakeHost()
        self.patches = [patch.object(main, 'OUT', root / 'out'), patch.object(main, 'collect_telegram', return_value=[]),
                        patch.object(main, 'collect_rss', return_value=[]), patch.object(main, 'editorial', side_effect=lambda *a: json.loads(json.dumps(PACKAGE))),
                        patch.object(main.media_host, 'open_media', return_value=self.host), patch.object(main.media_host, 'verify_public'),
                        patch.object(main.media_host, 'backend_name', return_value='fake'), patch.object(main.time, 'sleep')]
        for p in self.patches: p.start()
    def tearDown(self):
        for p in self.patches: p.stop()
        self.env.stop(); self.dir.cleanup()
    def job(self):
        st = store.open_store(Path(self.dir.name)); j = st.get_job(main.now().date().isoformat()); st.close(); return j

    def test_publishes_once_and_cleans_media(self):
        ig = FakeIG()
        with patch.object(main, 'ig', ig):
            main.daily(); main.daily()  # second run the same day must be a no-op
        self.assertEqual(len(ig.published), 1)
        j = self.job(); self.assertEqual((j['status'], j['media']), ('published', '90001'))
        self.assertEqual(sorted(self.host.deleted), sorted(self.host.uploaded))  # temporary media removed
        st = store.open_store(Path(self.dir.name))
        try:
            self.assertEqual(st.active_media(), []); self.assertEqual(st.quota_used('ig:' + j['day'], 'ig_publish'), 1)
            metrics = json.loads(st.db.execute('SELECT metrics FROM analytics').fetchone()[0])
            self.assertEqual((metrics['reach'], metrics['format']), (42, 'carousel'))
            self.assertEqual(metrics['_collection']['missing'], ['likes', 'comments', 'saved', 'shares', 'reposts'])
            self.assertFalse(main.scoreable_metrics(metrics))
            self.assertGreater(st.db.execute('SELECT COUNT(*) FROM run_events').fetchone()[0], 0)
        finally: st.close()

    def test_interrupted_publish_is_reconciled_not_reposted(self):
        with patch.object(main, 'ig', FakeIG(publish_error=True)):
            with self.assertRaises(RuntimeError): main.daily()
        self.assertEqual(self.job()['status'], 'publishing')  # ambiguous: never marked failed
        ig = FakeIG(container_state='PUBLISHED')            # Instagram actually published it
        with patch.object(main, 'ig', ig): main.daily()
        self.assertEqual(ig.published, []); self.assertEqual(self.job()['status'], 'published')

    def test_unpublished_finished_container_is_published_by_reconcile(self):
        with patch.object(main, 'ig', FakeIG(publish_error=True)):
            with self.assertRaises(RuntimeError): main.daily()
        ig = FakeIG(container_state='FINISHED')  # default IG_DAILY_PUBLISH_LIMIT=1: slot reused, not re-charged
        with patch.object(main, 'ig', ig): main.daily()
        self.assertEqual(len(ig.published), 1); self.assertEqual(self.job()['status'], 'published')
        st = store.open_store(Path(self.dir.name)); self.assertEqual(st.quota_used('ig:' + self.job()['day'], 'ig_publish'), 1); st.close()

    def test_stuck_old_day_does_not_block_today(self):
        st = store.open_store(Path(self.dir.name))
        st.claim('2000-01-01', 'old', 60, 2); st.update_job('2000-01-01', 'old', status='publishing', container='c-old'); st.close()
        ig = FakeIG(); real = ig.__call__
        def flaky(method, path, params):
            if path == 'c-old': raise RuntimeError('Instagram HTTP 500')
            return real(method, path, params)
        with patch.object(main, 'ig', flaky): main.daily()
        self.assertEqual(self.job()['status'], 'published')
        st = store.open_store(Path(self.dir.name)); self.assertEqual(st.get_job('2000-01-01')['status'], 'publishing'); st.close()

    def test_preflight_failure_does_not_claim_the_day(self):
        with patch.dict(os.environ, {'GEMINI_API_KEY': ''}):
            with self.assertRaises(RuntimeError): main.daily()
        self.assertIsNone(self.job())

    def test_failure_allows_one_retry_then_blocks(self):
        with patch.object(main, 'editorial', side_effect=ValueError('Editorial skip')), patch.object(main, 'ig', FakeIG()):
            for _ in range(3): main.daily()  # a skip is a judgement: no exception; one retry, then the day is done
        j = self.job(); self.assertEqual((j['status'], j['attempts']), ('failed', 2))

    def test_gemini_quota_blocks_extra_requests(self):
        st = store.open_store(Path(self.dir.name)); main.RUN['store'] = st
        try:
            with patch.dict(os.environ, {'AI_DAILY_REQUEST_LIMIT': '1'}), patch.object(main.requests, 'post') as post:
                post.return_value.ok = True
                post.return_value.json.return_value = {'candidates': [{'content': {'parts': [{'text': '{"a": 1}'}]}}]}
                self.assertEqual(main.ai('p', {}), {'a': 1})
                with self.assertRaises(main.QuotaExceeded): main.ai('p', {})
                self.assertEqual(post.call_count, 1)
        finally: main.RUN['store'] = None; st.close()

    def test_model_failover_respects_request_budget(self):
        st = store.open_store(Path(self.dir.name))
        try:
            with patch.dict(main.RUN, store=st), patch.dict(os.environ, AI_DAILY_REQUEST_LIMIT='1', GEMINI_MODEL='first,second'), \
                 patch.object(main.requests, 'post', side_effect=main.requests.ReadTimeout()) as post:
                with self.assertRaises(main.QuotaExceeded): main.ai('p', {})
                self.assertEqual(post.call_count, 1)
        finally: st.close()

    def test_deadline_stops_container_wait(self):
        main.RUN['deadline'] = time.monotonic() + 1
        try:
            with patch.object(main, 'ig', return_value={'status_code': 'IN_PROGRESS'}):
                with self.assertRaises(TimeoutError): main.wait_container('c1')
        finally: main.RUN['deadline'] = None


class ReviewFlowTests(unittest.TestCase):
    job = DailyRunTests.job
    """Telegram review: nothing posts without an approval, and what is approved is what posts."""
    TG = {'TELEGRAM_BOT_TOKEN': '123:' + 'A' * 35, 'TELEGRAM_ADMIN_CHAT_ID': '42', 'REQUIRE_APPROVAL': 'true'}
    def setUp(self):
        DailyRunTests.setUp(self)
        self.tg = patch.dict(os.environ, self.TG); self.tg.start()
        self.sent = []
        self.send = patch.object(main.review, 'send_review', side_effect=lambda *a, **k: self.sent.append(a)); self.send.start()
        self.note = patch.object(main.review, 'notify'); self.note.start()
        self.pin = patch.object(main.review, 'pin'); self.pinned = self.pin.start()
    def tearDown(self):
        self.pin.stop(); self.note.stop(); self.send.stop(); self.tg.stop(); DailyRunTests.tearDown(self)
    def store(self): return store.open_store(Path(self.dir.name))

    def test_draft_waits_for_approval_then_posts_exact_files(self):
        ig = FakeIG()
        with patch.object(main, 'ig', ig): main.daily()
        j = self.job(); self.assertEqual(j['status'], 'draft'); self.assertEqual(ig.published, [])
        self.assertEqual(len(self.sent), 1); day, token = self.sent[0][0], self.sent[0][1]
        self.assertEqual(j['media_urls'], [f'https://media.example/{k}' for k in self.host.uploaded])
        with patch.object(main, 'ig', ig): main.daily()   # still not approved: nothing posts, no new draft
        self.assertEqual(ig.published, []); self.assertEqual(len(self.sent), 1)
        st = self.store()
        self.assertEqual(st.review(day, 'wrong-token', 'approved'), 'draft')   # forged/old button: no change
        self.assertEqual(st.review(day, token, 'approved'), 'ok')
        self.assertEqual(st.review(day, token, 'rejected'), 'approved')        # second tap: no change
        st.close()
        with patch.object(main, 'ig', ig): main.daily(); main.daily()
        self.assertEqual(len(ig.published), 1); self.assertEqual(self.job()['status'], 'published')
        self.assertEqual(sorted(self.host.deleted), sorted(self.host.uploaded))

    def test_review_message_shows_progress_and_links_without_extra_messages(self):
        self.send.stop(); ref = {'chat': '42', 'id': 5, 'text': 'Draft', 'media': [3, 4]}
        self.send = patch.object(main.review, 'send_review', side_effect=lambda *a, **k: self.sent.append(a) or ref); self.send.start()
        ig = FakeIG(); real = ig.__call__
        ig_calls = lambda m, path, params: {'permalink': 'https://www.instagram.com/p/ABC/'} if params.get('fields') == 'permalink' else real(m, path, params)
        statuses = []
        with patch.dict(os.environ, {'TELEGRAM_POST_CHAT_ID': '@thebeyondknown'}), patch.object(main, 'ig', ig_calls), \
             patch.object(main.review, 'post_to_channel', return_value='77'), \
             patch.object(main.review, 'review_status', side_effect=lambda r, s, links=(): statuses.append((r, s, list(links)))):
            main.daily(); self.approve(); main.daily()
        self.assertEqual(self.job()['status'], 'published')
        main.review.notify.assert_not_called()  # no separate "Posted to ..." messages any more
        self.assertTrue(all(r == ref for r, _, _ in statuses))
        first, last = statuses[0], statuses[-1]
        self.assertIn('Telegram channel: posted at', first[1]); self.assertIn('Instagram: next', first[1])
        self.assertEqual(first[2], [('Open in channel', 'https://t.me/thebeyondknown/77')])
        self.assertIn('POSTED at', last[1])
        self.assertEqual(last[2], [('Open in channel', 'https://t.me/thebeyondknown/77'), ('Open on Instagram', 'https://www.instagram.com/p/ABC/')])

    def test_auto_publish_off_never_posts_an_approved_draft(self):
        ig = FakeIG()
        with patch.object(main, 'ig', ig): main.daily()
        st = self.store(); st.review(self.sent[0][0], self.sent[0][1], 'approved'); st.close()
        with patch.dict(os.environ, {'AUTO_PUBLISH': 'false'}), patch.object(main, 'ig', ig): main.daily()
        self.assertEqual(ig.published, []); self.assertEqual(self.job()['status'], 'approved')

    def test_missing_bot_settings_block_unreviewed_posting(self):
        with patch.dict(os.environ, {'TELEGRAM_ADMIN_CHAT_ID': ''}), patch.object(main, 'ig', FakeIG()):
            with self.assertRaisesRegex(RuntimeError, 'REQUIRE_APPROVAL'): main.daily()
        self.assertIsNone(self.job())

    def approve(self):
        st = self.store(); self.assertEqual(st.review(self.sent[0][0], self.sent[0][1], 'approved'), 'ok'); st.close()

    def test_channel_only_posts_once_without_instagram(self):
        posts = []
        with patch.dict(os.environ, {'AUTO_PUBLISH': 'false', 'TELEGRAM_POST_CHAT_ID': '@beyondknownchannel'}),              patch.object(main.review, 'post_to_channel', side_effect=lambda u, c, f, ph=None: posts.append((u, c, f)) or str(700 + len(posts))):
            main.daily(); self.approve(); main.daily(); main.daily()
        self.assertEqual(len(posts), 1)
        j = self.job(); self.assertEqual((j['status'], j['telegram_post']), ('published', '701'))
        self.assertEqual(posts[0][0], j['media_urls']); self.assertIn('<b>', posts[0][1]); self.assertIn('🔗', posts[0][1])
        self.assertEqual(sorted(self.host.deleted), sorted(self.host.uploaded))

    def test_new_channel_post_is_pinned_and_previous_unpinned(self):
        with patch.dict(os.environ, {'AUTO_PUBLISH': 'false', 'TELEGRAM_POST_CHAT_ID': '@thebeyondknown'}),              patch.object(main.review, 'post_to_channel', return_value='31'):
            st = self.store(); st.set_setting('channel_pinned', '11'); st.close()
            main.daily(); self.approve(); main.daily()
        self.pinned.assert_called_once_with('31', '11')
        st = self.store(); self.assertEqual(st.get_setting('channel_pinned')['value'], '31'); st.close()

    def test_pin_failure_never_fails_the_post(self):
        self.pinned.side_effect = RuntimeError('Telegram pinChatMessage failed: HTTP 400 not enough rights')
        with patch.dict(os.environ, {'AUTO_PUBLISH': 'false', 'TELEGRAM_POST_CHAT_ID': '@thebeyondknown'}),              patch.object(main.review, 'post_to_channel', return_value='32'):
            main.daily(); self.approve(); main.daily()
        self.assertEqual(self.job()['status'], 'published')

    def test_instagram_failure_after_channel_post_never_reposts_channel(self):
        posts, ig = [], FakeIG()
        with patch.dict(os.environ, {'TELEGRAM_POST_CHAT_ID': '-1001234567890'}),              patch.object(main.review, 'post_to_channel', side_effect=lambda u, c, f, ph=None: posts.append(1) or '55'), patch.object(main, 'ig', ig):
            main.daily(); self.approve()
            with patch.object(main, 'create_container', side_effect=RuntimeError('Instagram HTTP 500')): main.daily()
            j = self.job(); self.assertEqual((j['status'], j['telegram_post']), ('approved', '55'))
            main.daily()
        self.assertEqual(len(posts), 1); self.assertEqual(len(ig.published), 1); self.assertEqual(self.job()['status'], 'published')

    def test_bad_channel_setting_stops_in_preflight(self):
        with patch.dict(os.environ, {'TELEGRAM_POST_CHAT_ID': 'my channel'}), self.assertRaisesRegex(RuntimeError, 'TELEGRAM_POST_CHAT_ID'):
            main.daily()
        self.assertIsNone(self.job())

    def test_rejected_draft_never_posts(self):
        ig = FakeIG()
        with patch.object(main, 'ig', ig): main.daily()
        st = self.store(); self.assertEqual(st.review(self.sent[0][0], self.sent[0][1], 'rejected'), 'ok'); st.close()
        with patch.object(main, 'ig', ig): main.daily()
        self.assertEqual(ig.published, []); self.assertEqual(self.job()['status'], 'rejected')

    def test_unanswered_draft_expires_and_media_is_deleted(self):
        with patch.object(main, 'ig', FakeIG()):
            main.daily()
            st = self.store(); st.db.execute("UPDATE jobs SET review_deadline=?", ((store.utcnow() - main.dt.timedelta(minutes=1)).isoformat(),)); st.close()
            main.daily()
        self.assertEqual(self.job()['status'], 'expired')
        self.assertEqual(sorted(self.host.deleted), sorted(self.host.uploaded))
        st = self.store(); self.assertEqual(st.review(self.sent[0][0], self.sent[0][1], 'approved'), 'expired'); st.close()

    def test_telegram_failure_fails_closed(self):
        self.send.stop(); self.send = patch.object(main.review, 'send_review', side_effect=RuntimeError('Telegram down')); self.send.start()
        ig = FakeIG()
        with patch.object(main, 'ig', ig), self.assertRaises(RuntimeError): main.daily()
        self.assertEqual(self.job()['status'], 'failed'); self.assertEqual(ig.published, [])

    def test_failed_publish_stays_approved_for_retry(self):
        ig = FakeIG()
        with patch.object(main, 'ig', ig): main.daily()
        st = self.store(); st.review(self.sent[0][0], self.sent[0][1], 'approved'); st.close()
        with patch.object(main, 'create_container', side_effect=RuntimeError('Instagram HTTP 500')), patch.object(main, 'ig', ig): main.daily()
        j = self.job(); self.assertEqual(j['status'], 'approved'); self.assertIn('HTTP 500', j['error'])
        with patch.object(main, 'ig', ig): main.daily()
        self.assertEqual(self.job()['status'], 'published')


class InstagramTokenTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(); self.st = store.SQLiteStore(Path(self.dir.name) / 's.sqlite3')
    def tearDown(self): main.RUN['ig_token'] = None; self.st.close(); self.dir.cleanup()
    def age(self, days):
        d = json.loads(self.st.get_setting('ig_token')['value'])
        old = (store.utcnow() - main.dt.timedelta(days=days)).isoformat()
        d.update(renewed_at=old, first_seen=old); self.st.set_setting('ig_token', json.dumps(d))

    def test_renews_weekly_and_keeps_using_the_renewed_token(self):
        ok = unittest.mock.Mock(ok=True, content=b'1'); ok.json.return_value = {'access_token': 'IGT2', 'expires_in': 5184000}
        with patch.dict(os.environ, {'IG_ACCESS_TOKEN': 'IGT1'}), patch.object(main.requests, 'get', return_value=ok) as get:
            main.sync_ig_token(self.st); self.assertEqual(main.RUN['ig_token'], 'IGT1'); get.assert_not_called()
            self.age(8); main.sync_ig_token(self.st)
            self.assertEqual(main.RUN['ig_token'], 'IGT2'); self.assertEqual(get.call_args[1]['params']['access_token'], 'IGT1')
            main.sync_ig_token(self.st); self.assertEqual(main.RUN['ig_token'], 'IGT2'); self.assertEqual(get.call_count, 1)
        with patch.dict(os.environ, {'IG_ACCESS_TOKEN': 'IGT9'}):  # secret replaced in GitHub: it wins
            main.sync_ig_token(self.st); self.assertEqual(main.RUN['ig_token'], 'IGT9')

    def test_system_user_token_is_used_as_is_on_facebook_graph(self):
        with patch.dict(os.environ, {'IG_ACCESS_TOKEN': 'EAAsystem', 'IG_API_HOST': ''}), patch.object(main.requests, 'get') as get:
            main.sync_ig_token(self.st); get.assert_not_called()
            self.assertEqual(main.RUN['ig_token'], 'EAAsystem'); self.assertIsNone(self.st.get_setting('ig_token'))
            self.assertEqual(main.ig_host('EAAsystem'), 'graph.facebook.com'); self.assertEqual(main.ig_host('IGAAx'), 'graph.instagram.com')

    def test_failed_renewal_near_expiry_warns_without_leaking(self):
        bad = unittest.mock.Mock(ok=False, status_code=400, content=b'{}'); bad.json.return_value = {}
        with patch.dict(os.environ, {'IG_ACCESS_TOKEN': 'IGSECRET-TOKEN'}), patch.object(main.requests, 'get', return_value=bad),              patch.object(main.review, 'notify') as note:
            main.sync_ig_token(self.st)
            d = json.loads(self.st.get_setting('ig_token')['value'])
            d.update(renewed_at=(store.utcnow() - main.dt.timedelta(days=55)).isoformat(), expires_at=(store.utcnow() + main.dt.timedelta(days=5)).isoformat())
            self.st.set_setting('ig_token', json.dumps(d)); main.sync_ig_token(self.st)
        self.assertEqual(main.RUN['ig_token'], 'IGSECRET-TOKEN'); note.assert_called_once()
        self.assertNotIn('IGSECRET-TOKEN', note.call_args[0][0])


EVIDENCE = [{'kind': 'evidence', 'url': 'https://www.sciencenews.org/a', 'text': 'Riemann hypothesis appears solved with AI help — Mathematicians say a proof of the famous conjecture about prime numbers was found with AI assistance.'},
            {'kind': 'evidence', 'url': 'https://www.nature.com/b', 'text': 'AI helps crack the Riemann hypothesis — The proof concerns the distribution of prime numbers and is being checked by experts.'},
            {'kind': 'evidence', 'url': 'https://www.space.com/c', 'text': 'Bees learn puzzles — Insects solved tasks.'}]


class BasicCardTests(unittest.TestCase):
    def test_card_uses_two_sites_and_respects_limits(self):
        p = main.basic_package(EVIDENCE, [])
        self.assertTrue(p['basic']); self.assertIn(p['category'], ('AI', 'Math'))
        self.assertEqual({main.domain(x['url']) for x in p['sources']}, {'sciencenews.org', 'nature.com'})
        self.assertTrue(all(len(x['heading']) <= 65 and len(x['body']) <= 155 for x in p['slides'])); self.assertEqual(len(p['slides']), 5)
        self.assertIn('Sources:', main.caption(p))
        with self.assertRaisesRegex(ValueError, 'two different sites'):
            main.basic_package(EVIDENCE[2:], [])

    def test_mode_setting(self):
        with patch.dict(os.environ, {'CONTENT_MODE': 'nonsense'}), self.assertRaises(ValueError): main.content_mode()
        with patch.dict(os.environ, {'CONTENT_MODE': ''}): self.assertEqual(main.content_mode(), 'ai')

    def test_card_avoids_stale_or_generic_pairings_and_sets_reel_beats(self):
        stale = [{'kind': 'evidence', 'url': 'https://www.sciencenews.org/old', 'date': 'Mon, 07 Dec 2026 21:33:37 +0000',
                  'text': 'See the first images from NASA’s Roman space telescope — The telescope captures vast expanses.'},
                 {'kind': 'evidence', 'url': 'https://www.sciencedaily.com/new', 'date': 'Tue, 15 Dec 2026 06:21:03 EST',
                  'text': 'NASA’s Roman Telescope reveals the Orion Nebula — First sentence fits cleanly. Second sentence would overflow if clipped carelessly.'}]
        with self.assertRaisesRegex(ValueError, 'two different sites'):
            main.basic_package(stale, [])
        p = main.basic_package(EVIDENCE, [])
        self.assertGreaterEqual(len(p.get('reel_beats') or []), 3)
        self.assertFalse(any(s['heading'].startswith('What ') for s in p['slides']))


class BasicFallbackTests(unittest.TestCase):
    job = DailyRunTests.job
    TG = ReviewFlowTests.TG
    store = ReviewFlowTests.store
    def setUp(self):
        ReviewFlowTests.setUp(self)
        self.rss = patch.object(main, 'collect_rss', return_value=EVIDENCE); self.rss.start()
    def tearDown(self):
        self.rss.stop(); ReviewFlowTests.tearDown(self)

    def test_ai_outage_makes_a_flagged_basic_card_only_in_auto_mode(self):
        with patch.dict(os.environ, {'CONTENT_MODE': ''}), patch.object(main, 'editorial', side_effect=RuntimeError('All AI providers failed: gemini: 503')), patch.object(main, 'ig', FakeIG()):
            with self.assertRaises(RuntimeError): main.daily()
        self.assertEqual(self.job()['status'], 'failed'); self.assertEqual(self.sent, [])
        st = self.store(); st.db.execute("UPDATE jobs SET attempts=0"); st.db.commit(); st.close()
        with patch.dict(os.environ, {'CONTENT_MODE': 'auto'}), patch.object(main, 'editorial', side_effect=RuntimeError('All AI providers failed: gemini: 503')), patch.object(main, 'ig', FakeIG()):
            main.daily()
            self.assertEqual(self.job()['status'], 'failed')
            self.assertEqual(self.sent, [])
            main.daily()
        j = self.job(); self.assertEqual(j['status'], 'draft'); self.assertTrue(j['package']['basic'])
        self.assertTrue(self.sent[0][4]['basic'])  # sent to Telegram flagged as basic

    def test_ai_judgement_is_not_overridden(self):
        with patch.object(main, 'editorial', side_effect=ValueError('Fact-check gate rejected the draft')), patch.object(main, 'ig', FakeIG()):
            main.daily()  # a rejected draft is not replaced by a basic card (and doesn't fail the run)
        self.assertEqual(self.job()['status'], 'failed'); self.assertEqual(self.sent, [])
        with patch.dict(os.environ, {'CONTENT_MODE': 'ai'}), patch.object(main, 'editorial', side_effect=RuntimeError('All AI providers failed')), patch.object(main, 'ig', FakeIG()):
            with self.assertRaises(RuntimeError): main.daily()

    def test_basic_mode_needs_no_ai_but_needs_review(self):
        with patch.dict(os.environ, {'CONTENT_MODE': 'basic', 'GEMINI_API_KEY': ''}), patch.object(main, 'ig', FakeIG()):
            main.daily()
        self.assertTrue(self.job()['package']['basic'])

    def test_basic_card_without_review_never_posts(self):
        with patch.dict(os.environ, {'CONTENT_MODE': 'basic', 'TELEGRAM_BOT_TOKEN': '', 'REQUIRE_APPROVAL': 'false'}), patch.object(main, 'ig', FakeIG()) as ig:
            with self.assertRaisesRegex(RuntimeError, 'need Telegram review'): main.daily()
        self.assertEqual(self.job()['status'], 'failed')


class MusicTests(unittest.TestCase):
    def test_retry_retains_voice_without_reusing_broken_music_or_fx(self):
        p = {'voice':{'engine':'gemini'},'music':{'credit':'old'}}
        with patch.object(main,'_add_music',side_effect=[RuntimeError('mix failed'),None]) as mix:
            main.add_music(p,Path('clip.mp4'),Path('.'),True,('broken.mp3',{},{}),'voice.wav')
        self.assertEqual(mix.call_count,2)
        self.assertEqual(mix.call_args.args[4:],((None,None,{}),'voice.wav'))
        self.assertFalse(mix.call_args.kwargs['effects'])
        self.assertIn('voice',p)
        self.assertNotIn('music',p)
        self.assertEqual(p['audio_recovery'],'built-in music')

    R = [{'url': 'https://cdn.freesound.org/previews/1/a-hq.mp3', 'title': 'Space ambient music', 'license': 'cc0', 'duration': 120000, 'tags': [{'name': 'instrumental'}]},
         {'url': 'https://cdn.freesound.org/previews/2/b-hq.mp3', 'title': 'Space song with vocals', 'license': 'cc0', 'duration': 120000},
         {'url': 'https://prod-1.storage.jamendo.com/?trackid=1', 'title': 'Space ambient', 'license': 'by', 'duration': 120000},
         {'url': 'https://cdn.freesound.org/previews/3/c-hq.mp3', 'title': 'Space ambient', 'license': 'by-nc', 'duration': 120000},
         {'url': 'https://upload.wikimedia.org/x/d.ogg', 'title': 'Glitch', 'license': 'by', 'duration': 5000}]

    def test_only_safe_licensed_instrumental_tracks_from_allowed_hosts(self):
        with patch.object(music, 'search', return_value=self.R):
            c = music.candidates(['space ambient music'], 30)
        self.assertEqual([x['url'] for x in c], ['https://cdn.freesound.org/previews/1/a-hq.mp3'])  # vocals, Jamendo, NC, too short dropped

    def test_mood_defaults_and_setting(self):
        with patch.object(music, 'search', return_value=[]) as srch, patch.object(music, 'library', return_value=[]), tempfile.TemporaryDirectory() as d:
            self.assertIsNone(music.choose([], 'Cybersecurity', 30, d))
        self.assertIn('dark electronic music', [c[0][0] for c in srch.call_args_list])
        with patch.dict(os.environ, {'MUSIC': ''}): self.assertFalse(music.enabled(False)); self.assertTrue(music.enabled(True))

    def test_download_creates_missing_output_folder(self):
        class R:
            status_code = 200; url = 'https://cdn.freesound.org/previews/1/a-hq.mp3'; history = []
            headers = {'content-type': 'audio/mpeg'}
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def raise_for_status(self): pass
            def iter_content(self, n): return iter([b'ID3data'])
        with tempfile.TemporaryDirectory() as d, patch.object(music.requests, 'get', return_value=R()):
            target = Path(d) / 'nested' / '2026-12-16'
            out = music.download('https://cdn.freesound.org/previews/1/a-hq.mp3', target)
            self.assertTrue(out.exists())

    @unittest.skipUnless(__import__('shutil').which('ffmpeg'), 'needs FFmpeg')
    def test_track_is_mixed_under_the_reel_with_the_right_length(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); video, tone = d / 'reel.mp4', d / 'tone.mp3'
            subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=black:s=320x568:d=6', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-an', str(video)], check=True)
            subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=2', str(tone)], check=True)
            p = {'category': 'Space', 'slides': [{'heading': 'One two three', 'body': 'four five six'}], 'music_moods': ['space ambient']}
            meta = {'credit': '"Tone" by Tester, CC0', 'landing': 'https://freesound.org/s/1/', 'license_url': ''}
            with patch.dict(os.environ, {'MUSIC': 'true'}), patch.object(music, 'choose', return_value=(tone, meta)):
                main.add_music(p, video, d, False)
            probe = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type:format=duration', '-of', 'json', str(video)], capture_output=True, text=True).stdout
            info = json.loads(probe)
            self.assertIn('audio', [x['codec_type'] for x in info['streams']])  # 2 s tone looped under a 4 s scene
            self.assertAlmostEqual(float(info['format']['duration']), main.design.reel_seconds(p), delta=0.3)
        self.assertEqual(p['music']['credit'], '"Tone" by Tester, CC0')
        self.assertIn('Music: "Tone" by Tester, CC0', main.caption(dict(p, caption='C', sources=[], hashtags=['#Space'])))

    @unittest.skipUnless(__import__('shutil').which('ffmpeg'), 'needs FFmpeg')
    def test_reel_always_gets_audio_even_without_a_track(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); video = d / 'reel.mp4'
            subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=black:s=320x568:d=4', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-an', str(video)], check=True)
            p = {'category': 'Space', 'slides': [{'heading': 'One two', 'body': 'three four'}], 'music': {'credit': 'stale'}}
            for setting in ('true', 'false'):  # no track found / music search off: the built-in pad is used
                with patch.dict(os.environ, {'MUSIC': setting}), patch.object(music, 'choose', return_value=None):
                    main.add_music(p, video, d, True)
                self.assertTrue(main.has_audio(video)); self.assertTrue(p['has_audio']); self.assertNotIn('music', p)

    def test_library_matches_the_story_and_rotates(self):
        lib = music.library()
        self.assertGreaterEqual(len(lib), 15)
        self.assertTrue(all(t['license'] == 'by' and t['url'].startswith('https://upload.wikimedia.org/') for t in lib))
        self.assertTrue(all(main.images.credits.link(t['landing'], main.images.credits.LANDING_HOSTS) for t in lib))  # credit links survive sanitising
        cyber = music.pick_from_library(['dark electronic suspense'], 'Cybersecurity')[0]
        self.assertTrue({'dark', 'tense', 'suspense'} & set(cyber['moods']))
        space = music.pick_from_library(['space ambient music'], 'Space')[0]
        self.assertGreaterEqual(space['pulse'], music.MIN_PULSE)  # a track with a beat to cut to outranks a closer mood match without one
        again = music.pick_from_library(['space ambient music'], 'Space', recent=[space['id']])[0]
        self.assertNotEqual(again['id'], space['id'])  # recently used tracks are skipped

    @unittest.skipUnless(__import__('shutil').which('ffmpeg'), 'needs FFmpeg')
    def test_best_start_finds_the_loud_part(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            t = Path(d) / 't.wav'  # 30 s quiet intro, then 30 s loud section
            subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'sine=f=220:d=60', '-af', "volume='if(lt(t,30),0.02,0.9)':eval=frame", str(t)], check=True)
            self.assertGreaterEqual(music.best_start(t, 20), 28)

    def test_music_problems_keep_the_reel_silent(self):
        p = {'category': 'Space', 'slides': [{'heading': 'H', 'body': 'B'}]}
        with patch.dict(os.environ, {'MUSIC': 'true'}), patch.object(music, 'choose', side_effect=RuntimeError('boom')):
            main.add_music(p, Path('missing.mp4'), Path('.'), False)
        self.assertNotIn('music', p)


class ReviewFixesTests(unittest.TestCase):
    def test_caption_never_exceeds_instagram_limit(self):
        long_url = 'https://commons.wikimedia.org/wiki/File:' + 'x' * 250
        p = {'caption': 'C' * 1200, 'hashtags': ['#Space'] * 5, 'sources': [{'url': 'https://a.example/' + 'y' * 200}] * 4,
             'image': {'credit': '"T" by A, CC BY 4.0', 'landing': long_url, 'license_url': 'https://creativecommons.org/licenses/by/4.0/'},
             'music': {'credit': '"M" by B, CC BY 4.0', 'landing': long_url, 'license_url': 'https://creativecommons.org/licenses/by/4.0/'}}
        cap = main.caption(p)
        self.assertLessEqual(len(cap), main.IG_CAPTION_LIMIT)
        self.assertIn('Photo: "T" by A', cap); self.assertIn('Music: "M" by B', cap)  # credits kept, links dropped
        p['sources'] = [{'url': 'https://a.example/' + 'y' * 250}] * 6
        self.assertLessEqual(len(main.caption(p)), main.IG_CAPTION_LIMIT)  # story text shortened last

    def test_review_deadline_covers_next_publish_runs(self):
        utc = main.dt.timezone.utc
        late = main.dt.datetime(2026, 12, 3, 16, 0, tzinfo=utc)  # made by a delayed 21:17 IST run
        self.assertGreaterEqual(main.review_deadline_from(late), main.dt.datetime(2026, 12, 4, 16, 30, tzinfo=utc))
        early = main.dt.datetime(2026, 12, 3, 5, 30, tzinfo=utc)
        self.assertEqual(main.review_deadline_from(early), early + main.dt.timedelta(hours=36))

    def test_unusable_ai_reply_falls_through_to_next_provider(self):
        env = {**AIProviderTests.ENV, **AIProviderTests.OPENAI, 'GEMINI_API_KEY': 'k', 'GEMINI_MODEL': 'g'}
        blocked = unittest.mock.Mock(ok=True); blocked.json.return_value = {'promptFeedback': {'blockReason': 'SAFETY'}}
        good = unittest.mock.Mock(ok=True); good.json.return_value = {'choices': [{'message': {'content': '{"ok": true}'}}]}
        main.RUN['gemini_down'] = False
        with patch.dict(os.environ, env), patch.object(main, 'gemini_models', return_value=['g']), patch.object(main.requests, 'post', side_effect=[blocked, good]):
            self.assertEqual(main.ai('p', {}), {'ok': True})
        listy = unittest.mock.Mock(ok=True); listy.json.return_value = {'choices': [{'message': {'content': '[1, 2]'}}]}
        with patch.dict(os.environ, {**AIProviderTests.ENV, **AIProviderTests.OPENAI}), patch.object(main.requests, 'post', return_value=listy):
            with self.assertRaisesRegex(RuntimeError, 'All AI providers failed'): main.ai('p', {})
        main.RUN['gemini_down'] = False

    def test_channel_post_is_recorded_even_if_caption_message_fails(self):
        calls = []
        def call(method, data=None, files=None, timeout=60):
            calls.append(method)
            if method == 'sendMessage': raise RuntimeError('Telegram sendMessage failed: HTTP 429')
            return {'message_id': 77}
        with patch.dict(os.environ, {'TELEGRAM_POST_CHAT_ID': '@thebeyondknown'}), patch.object(main.review, 'call', side_effect=call):
            self.assertEqual(main.review.post_to_channel(['https://m/1.jpg'], 'x' * 1500, 'carousel'), '77')
        self.assertEqual(calls, ['sendPhoto', 'sendMessage'])

    def test_telegram_caption_limit_counts_emoji_like_telegram(self):
        self.assertFalse(main.review.fits_media_caption('\U0001F680' * 600))  # 1200 UTF-16 units
        self.assertTrue(main.review.fits_media_caption('a' * 1024))


class LateApprovalTests(unittest.TestCase):
    job = DailyRunTests.job
    TG = ReviewFlowTests.TG
    def setUp(self): ReviewFlowTests.setUp(self)
    def tearDown(self): ReviewFlowTests.tearDown(self)
    store = ReviewFlowTests.store

    def test_late_approval_does_not_take_the_next_days_instagram_slot(self):
        ig = FakeIG()
        with patch.object(main, 'ig', ig): main.daily()
        st = self.store(); st.review(self.sent[0][0], self.sent[0][1], 'approved')
        st.claim('2000-01-01', 'old', 60, 2)  # an older approved draft (yesterday's late approval)
        st.update_job('2000-01-01', 'old', status='approved', topic='Old', format='carousel', package=json.loads(json.dumps(PACKAGE)),
                      media_urls=['https://media.example/old.jpg'], lease_expires=None,
                      review_deadline=(store.utcnow() + main.dt.timedelta(hours=5)).isoformat())
        st.close()
        with patch.object(main, 'ig', ig): main.daily(); main.daily()
        self.assertEqual(len(ig.published), 2)  # each day's own slot
        st = self.store(); self.assertEqual(st.get_job('2000-01-01')['status'], 'published'); st.close()
        self.assertEqual(self.job()['status'], 'published')

    def test_retried_day_starts_with_a_clean_review(self):
        with patch.object(main, 'ig', FakeIG()):
            main.daily()
            old_token = self.sent[0][1]
            st = self.store(); st.db.execute("UPDATE jobs SET status='failed'"); st.close()  # attempt 1 failed after sending
            with patch.object(main.review, 'send_review', side_effect=RuntimeError('Telegram down')):
                with self.assertRaises(RuntimeError): main.daily()
        st = self.store(); j = st.get_job(main.now().date().isoformat())
        self.assertNotEqual(j['review_token'], old_token); self.assertEqual(st.review(j['day'], old_token, 'approved'), 'failed'); st.close()


class UnconfirmedAndHealthTests(unittest.TestCase):
    job = DailyRunTests.job
    TG = ReviewFlowTests.TG
    store = ReviewFlowTests.store
    def setUp(self): ReviewFlowTests.setUp(self)
    def tearDown(self): ReviewFlowTests.tearDown(self)

    def unconfirmed_run(self, delivered):
        posts, ig = [], FakeIG()
        def flaky(u, c, f, ph=None):
            posts.append(c)
            if len(posts) == 1:
                raise main.review.TelegramUnconfirmed('Telegram sendMediaGroup not confirmed: ReadTimeout')
            return '502'
        def find(want, after):  # what a look into the channel finds
            return 501 if delivered and want == main.head(re.sub(r'<[^>]+>', '', posts[0])) else None
        with patch.dict(os.environ, {'TELEGRAM_POST_CHAT_ID': '@thebeyondknown', 'CHANNEL_CONFIRM_MINUTES': '0'}), \
             patch.object(main.review, 'post_to_channel', side_effect=flaky), patch.object(main.review, 'find_in_channel', side_effect=find), \
             patch.object(main, 'ig', ig):
            main.daily()
            st = self.store(); st.review(self.sent[0][0], self.sent[0][1], 'approved'); st.close()
            main.daily()
            self.assertEqual(self.job()['status'], 'approved')  # Instagram done, channel still unconfirmed: not finished
            main.daily(); main.daily()
        return posts, ig

    def test_unconfirmed_post_that_arrived_is_confirmed_not_repeated(self):
        posts, ig = self.unconfirmed_run(delivered=True)
        self.assertEqual(len(posts), 1); self.assertEqual(len(ig.published), 1)
        j = self.job(); self.assertEqual((j['telegram_post'], j['status']), ('501', 'published'))

    def test_unconfirmed_post_that_never_arrived_is_sent_again(self):
        posts, ig = self.unconfirmed_run(delivered=False)
        self.assertEqual(len(posts), 2); self.assertEqual(len(ig.published), 1)  # channel resent once, Instagram never twice
        j = self.job(); self.assertEqual((j['telegram_post'], j['status']), ('502', 'published'))

    def test_both_destinations_timeout_then_confirm_without_resending(self):
        with patch.dict(os.environ, TELEGRAM_POST_CHAT_ID='@thebeyondknown'), \
             patch.object(main.review,'post_to_channel',side_effect=main.review.TelegramUnconfirmed('timeout')) as send, \
             patch.object(main.review,'find_in_channel',return_value=501) as find, \
             patch.object(main,'render',side_effect=fake_render):
            with patch.object(main,'ig',FakeIG(publish_error=True)):
                main.daily()
                st = self.store()
                try: st.review(self.sent[0][0], self.sent[0][1], 'approved')
                finally: st.close()
                main.daily()
            self.assertEqual(self.job()['status'],'publishing')
            ig = FakeIG(container_state='PUBLISHED')
            with patch.object(main,'ig',ig): main.daily(); main.daily()
        send.assert_called_once()
        find.assert_called_once()
        self.assertEqual(ig.published,[])
        self.assertEqual((self.job()['telegram_post'], self.job()['status']),('501','published'))

    def test_find_in_channel_forwards_compares_and_deletes(self):
        calls = []
        def call(method, data=None, files=None, timeout=60):
            calls.append((method, data.get('message_id')))
            if method == 'deleteMessage': return True
            mid = data['message_id']
            if mid == 12: return {'message_id': 900, 'caption': 'Something else'}
            if mid == 13: return {'message_id': 901, 'caption': 'Gaia uncovers hidden  black holes and more'}
            raise RuntimeError('Telegram forwardMessage failed: HTTP 400 message to forward not found')
        with patch.dict(os.environ, {'TELEGRAM_POST_CHAT_ID': '@thebeyondknown', 'TELEGRAM_ADMIN_CHAT_ID': '42'}), patch.object(main.review, 'call', side_effect=call):
            self.assertEqual(main.review.find_in_channel(main.head('Gaia uncovers hidden black holes and more'), 11), 13)
            self.assertIsNone(main.review.find_in_channel(main.head('Missing post'), 11))
        self.assertIn(('deleteMessage', 900), calls); self.assertIn(('deleteMessage', 901), calls)  # copies removed

    def test_telegram_classifies_timeouts_as_unconfirmed(self):
        with patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': '123:' + 'A' * 35}):
            with patch.object(main.review.requests, 'post', side_effect=main.requests.ReadTimeout()):
                with self.assertRaises(main.review.TelegramUnconfirmed): main.review.call('sendMessage', {})
            with patch.object(main.review.requests, 'post', side_effect=main.requests.ConnectTimeout()):
                with self.assertRaises(RuntimeError) as cm: main.review.call('sendMessage', {})
                self.assertNotIsInstance(cm.exception, main.review.TelegramUnconfirmed)  # never reached Telegram: safe to retry

    def test_gemini_moves_behind_groq_after_two_failed_runs_then_recovers(self):
        st = self.store()
        try:
            env = {'GEMINI_API_KEY': 'k', 'AI_BASE_URL': 'https://g.example/v1', 'AI_API_KEY': 'x', 'AI_MODEL': 'm', 'AI_PROVIDER': 'auto'}
            with patch.dict(os.environ, env):
                for _ in range(2):
                    main.load_gemini_health(st); main.RUN['gemini_down'] = True; main.save_gemini_health(st)
                main.load_gemini_health(st); self.assertEqual(main.ai_providers(), ['openai', 'gemini'])
                main.RUN.update(gemini_down=False, gemini_ok=True); main.save_gemini_health(st)
                main.load_gemini_health(st); self.assertEqual(main.ai_providers(), ['gemini', 'openai'])
        finally:
            main.RUN.update(gemini_down=False, gemini_ok=False, gemini_demoted=False); st.close()


class CoverPolicyTests(unittest.TestCase):
    def setUp(self):
        from PIL import Image as PILImage
        self.img = PILImage.new('RGB', (1024, 1024))
        self.env = patch.dict(os.environ, {'CF_ACCOUNT_ID': 'a' * 32, 'CF_API_TOKEN': 't', 'IMAGE_SOURCE': '', 'UNSPLASH_ACCESS_KEY': 'k', 'PIXABAY_API_KEY': ''}); self.env.start()
    def tearDown(self): self.env.stop()

    def test_space_story_prefers_a_real_nasa_photo(self):
        nasa = (self.img, {'credit': 'NASA', 'source': 'nasa'})
        with patch.object(main.images, 'choose', return_value=nasa) as ch, patch.object(main.images, 'generate_cf') as gen:
            self.assertIs(main.images.best_cover(['q'], 't', category='Space', prompt='p'), nasa)
        self.assertEqual(ch.call_args[1]['sources'], ('nasa',)); gen.assert_not_called()

    def test_studio_photo_comes_before_ai_art(self):
        studio = (self.img, {'credit': 'Jane on Unsplash', 'source': 'unsplash'})
        with patch.object(main.images, 'choose', return_value=studio) as ch, patch.object(main.images, 'generate_cf') as gen:
            self.assertIs(main.images.best_cover(['q'], 't', category='Cybersecurity', prompt='p'), studio)
        self.assertEqual(ch.call_args[1]['sources'], ('unsplash', 'pixabay')); gen.assert_not_called()
        calls = []
        with patch.object(main.images, 'choose', side_effect=lambda *a, **k: calls.append(k.get('sources')) or (studio if k.get('sources') == ('unsplash', 'pixabay') else None)):
            self.assertIs(main.images.best_cover(['q'], 't', category='Space', prompt='p'), studio)
        self.assertEqual(calls, [('nasa',), ('unsplash', 'pixabay')])  # space: the real NASA image is tried first

    def test_other_stories_get_a_labelled_ai_illustration(self):
        with patch.object(main.images, 'generate_cf', return_value=self.img), patch.object(main.images, 'choose', return_value=None) as ch:
            im, meta = main.images.best_cover(['q'], 't', category='Cybersecurity', prompt='a padlock made of light')
        self.assertEqual([c[1].get('sources') for c in ch.call_args_list], [('unsplash', 'pixabay')]); self.assertTrue(meta['ai'])
        p = {'caption': 'C', 'hashtags': ['#AI'], 'sources': [], 'image': meta}
        cap = main.caption(p); self.assertIn('Image: AI-generated illustration', cap); self.assertNotIn('Photo:', cap)

    def test_falls_back_to_stock_photos_and_respects_the_setting(self):
        stock = (self.img, {'credit': 'x'})
        with patch.object(main.images, 'generate_cf', side_effect=RuntimeError('HTTP 429')), patch.object(main.images, 'choose', side_effect=lambda *a, **k: stock if k.get('sources') == ('openverse',) else None):
            self.assertIs(main.images.best_cover(['q'], 't', category='AI', prompt='p'), stock)
        with patch.dict(os.environ, {'IMAGE_SOURCE': 'photos'}), patch.object(main.images, 'generate_cf') as gen, patch.object(main.images, 'choose', return_value=stock):
            self.assertIs(main.images.best_cover(['q'], 't', category='AI', prompt='p'), stock); gen.assert_not_called()
        with patch.dict(os.environ, {'CF_API_TOKEN': ''}), patch.object(main.images, 'choose', return_value=stock):
            self.assertIs(main.images.best_cover(['q'], 't', category='AI', prompt='p'), stock)  # not configured: photos as before


class CaptionPopTests(unittest.TestCase):
    def test_landing_word_never_grows_over_the_word_before_it(self):
        for z in main.design.SLAM:
            bx, by, w, h = main.design.pop_box(200, 80, 500, 300, z, centred=False)
            self.assertEqual(bx, 500)  # left edge fixed: the gap to the previous word stays
            self.assertAlmostEqual(by + h / 2, 340, delta=1)
        bx, _, w, _ = main.design.pop_box(200, 80, 500, 300, 1.1, centred=True)
        self.assertAlmostEqual(bx + w / 2, 600, delta=1)  # the hook settles around its centre

    def test_a_pop_never_leaves_the_safe_column(self):
        d = main.design; right = d.M + d.REEL_TEXT_W
        bx, by, w, h = d.pop_box(300, 100, right - 310, 300, 1.14, centred=False)  # a word that ends its line: no room to grow
        self.assertEqual(bx, right - 310); self.assertLessEqual(bx + w, right)
        bx, by, w, h = d.pop_box(340, 100, right - 320, 300, 1.14, centred=False, ink=(10, 10, 310, 90))  # the letters count, not the shadow around them
        self.assertLessEqual(bx + 310 * w / 340, right + 1); self.assertGreater(w, 340)
        bx, by, w, h = d.pop_box(200, 80, 300, 300, 1.14, centred=False); self.assertEqual(w, 228)  # room enough: the full slam
        bx, by, w, h = d.pop_box(800, 400, d.M, 300, 1.1, centred=True)  # a wide hook settles from as far out as the column allows
        self.assertGreaterEqual(bx, d.POP_L - 1); self.assertLessEqual(bx + w, right + 1); self.assertGreater(w, 800)
        bx, by, w, h = d.pop_box(300, 200, 100, d.POP_BOTTOM - 205, 1.14, centred=False)  # at the bottom: pushed up, not into the caption
        self.assertLessEqual(by + h, d.POP_BOTTOM + 1); self.assertEqual(w, 342)
        for z in (0.97, 1.0): self.assertEqual(d.pop_box(300, 100, right - 300, 300, z, centred=False)[2], round(300 * z))  # the dip and the rest are untouched


class CreditSanitisingTests(unittest.TestCase):
    def test_third_party_metadata_cannot_inject_mentions_tags_or_links(self):
        r = {'title': 'Calm #ad loop @spammer', 'creator': 'DJ @promo visit https://evil.example/x or bit.ly/abc #follow', 'license': 'by',
             'license_version': '4.0"; DROP', 'license_url': 'https://evil.example/cc', 'foreign_landing_url': 'http://freesound.org/s/1',
             'url': 'https://cdn.freesound.org/previews/1/a-hq.mp3', '_query': 'q'}
        for mod in (music, main.images):
            c = mod.credit(r)
            for bad in ('@', '#', 'http', 'evil', 'bit.ly', 'DROP'): self.assertNotIn(bad, c, (mod.__name__, c))
        m = main.images.meta(dict(r, url='https://x/i.jpg'), 'ai')
        self.assertEqual((m['license_url'], m['landing']), ('', ''))  # wrong host / not https -> dropped
        good = main.images.meta(dict(r, url='https://x/i.jpg', license_url='https://creativecommons.org/licenses/by/4.0/',
                                     foreign_landing_url='https://www.flickr.com/photos/a/1'), 'ai')
        self.assertEqual(good['license_url'], 'https://creativecommons.org/licenses/by/4.0/'); self.assertEqual(good['landing'], 'https://www.flickr.com/photos/a/1')
        for bad in ('https://freesound.org/s/1 #follow @x', 'https://freesound.org/s/1?ref=@x', 'https://freesound.org/s/1#frag',
                    'https://user@freesound.org/s/1', r'https://evil.example\@freesound.org/', 'https://freesound.org.evil.example/',
                    'https://freesound.org:8443/s/1', 'https://fréesound.org/s/1', 'https://freesound.org/s/‮1'):
            self.assertEqual(main.images.credits.link(bad, main.images.credits.LANDING_HOSTS), '', bad)
        self.assertEqual(main.images.credits.link('https://commons.wikimedia.org/wiki/File:A_b.ogg', main.images.credits.LANDING_HOSTS), 'https://commons.wikimedia.org/wiki/File:A_b.ogg')
        self.assertEqual(main.images.credits.link('https://freesound.org/people/a/sounds/1/', main.images.credits.LANDING_HOSTS), 'https://freesound.org/people/a/sounds/1/')
        cap = main.caption({'caption': 'C', 'sources': [], 'hashtags': ['#Space'], 'image': m, 'music': {'credit': music.credit(r), 'landing': '', 'license_url': ''}})
        self.assertEqual(cap.count('#'), 1)
        self.assertEqual(re.findall(r'@[\w.]+', cap), ['@the.beyond.known'])  # only our own handle


class TelegramClientTests(unittest.TestCase):
    def test_connection_errors_never_expose_the_token(self):
        token = '123456:' + 'S' * 35
        err = main.requests.ConnectionError(f'HTTPSConnectionPool: /bot{token}/sendMessage failed')
        with patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN': token}), patch.object(main.review.requests, 'post', side_effect=err):
            with self.assertRaises(RuntimeError) as cm: main.review.call('sendMessage', {'chat_id': 1})
        self.assertNotIn(token, str(cm.exception)); self.assertIn('ConnectionError', str(cm.exception))


class ImageTests(unittest.TestCase):
    def fake_get(self, payload):
        class R:
            ok = True
            def raise_for_status(self): pass
            def json(self): return payload
        return lambda url, params=None, headers=None, timeout=None: R()

    def test_unsplash_results_are_parsed_and_credited(self):
        hit = {'urls': {'raw': 'https://images.unsplash.com/photo-1?ixid=x', 'small': 's'}, 'links': {'html': 'https://unsplash.com/photos/abc', 'download_location': 'https://api.unsplash.com/photos/abc/download'},
               'alt_description': 'radio telescope dish at night', 'user': {'name': 'Ana Lee'}, 'width': 4000, 'height': 5000, 'tags': [{'title': 'telescope'}]}
        bad = dict(hit, urls={'raw': 'https://evil.example/x.jpg'})
        with patch.dict(os.environ, {'UNSPLASH_ACCESS_KEY': 'k'}), patch.object(main.images.requests, 'get', side_effect=self.fake_get({'results': [hit, bad]})):
            out = main.images.unsplash_search('telescope')
        self.assertEqual(len(out), 1); r = out[0]
        self.assertTrue(r['url'].startswith('https://images.unsplash.com/photo-1?ixid=x&w=2160'))
        self.assertEqual(main.images.credit(r), 'Ana Lee on Unsplash'); self.assertIn('unsplash', main.images.LICENSES)
        self.assertEqual(main.images.meta(dict(r, _query='q'), 'ai')['landing'], 'https://unsplash.com/photos/abc')

    def test_pixabay_results_are_parsed_and_credited(self):
        hit = {'largeImageURL': 'https://pixabay.com/get/abc_1280.jpg', 'webformatURL': 'w', 'tags': 'server, data center, network',
               'user': 'techphoto', 'pageURL': 'https://pixabay.com/photos/server-123/', 'imageWidth': 4000, 'imageHeight': 5000}
        hits = [hit, dict(hit, largeImageURL='http://x/y.jpg'), dict(hit, imageWidth=6000, imageHeight=4000), dict(hit, imageWidth=3000)]
        with patch.dict(os.environ, {'PIXABAY_API_KEY': 'k'}), patch.object(main.images.requests, 'get', side_effect=self.fake_get({'hits': hits})):
            out = main.images.pixabay_search('server')
        self.assertEqual([(i['width'], i['height']) for i in out], [(1024, 1280)])
        self.assertEqual(len(out), 1); self.assertEqual(main.images.credit(out[0]), 'techphoto on Pixabay')
        self.assertEqual([t['name'] for t in out[0]['tags']], ['server', 'data center', 'network'])

    def test_photo_sources_without_keys_cost_nothing(self):
        with patch.dict(os.environ, {'UNSPLASH_ACCESS_KEY': '', 'PIXABAY_API_KEY': ''}), patch.object(main.images.requests, 'get', side_effect=AssertionError('no call')):
            self.assertEqual(main.images.unsplash_search('x'), []); self.assertEqual(main.images.pixabay_search('x'), [])

    def test_only_allowed_licences_and_safe_results(self):
        results = [{'license': 'by-nd', 'url': 'https://x/1.jpg', 'title': 'Galaxy'},
                   {'license': 'by', 'url': 'https://x/2.jpg', 'title': 'Portrait of a CEO'},
                   {'license': 'cc0', 'url': 'https://x/3.jpg', 'title': 'Spiral galaxy ✨', 'creator': 'NASA'}]
        from PIL import Image as PILImage
        with patch.object(main.images, 'search', return_value=results), patch.object(main.images, 'download', return_value=PILImage.new('RGB', (1200, 900))) as dl:
            im, meta = main.images.find('spiral galaxy')
        self.assertEqual(dl.call_args[0][0], 'https://x/3.jpg')
        self.assertEqual(meta['credit'], '"Spiral galaxy" by NASA, CC0')

    R = [{'url': 'https://x/geo.jpg', 'title': 'First automatically geotagged picture', 'license': 'by', 'width': 1600, 'height': 1200},
         {'url': 'https://x/code.jpg', 'title': 'Source code on a laptop screen', 'tags': [{'name': 'programming'}], 'license': 'cc0', 'width': 1600, 'height': 1600},
         {'url': 'https://x/ceo.jpg', 'title': 'CEO portrait at software company', 'license': 'cc0', 'width': 1600, 'height': 1600},
         {'url': 'https://x/nd.jpg', 'title': 'Source code', 'license': 'by-nd', 'width': 1600, 'height': 1600}]

    def test_candidates_are_filtered_and_ranked_by_story_match(self):
        with patch.object(main.images, 'search', return_value=self.R):
            c = main.images.candidates(['source code screen'], 'Hackers stole source code')
        self.assertEqual([x['url'][10:] for x in c], ['code.jpg', 'geo.jpg'])  # portrait and ND licence dropped
        self.assertGreater(c[0]['_overlap'], c[1]['_overlap'])

    def test_ai_verdict_is_used_and_can_refuse_every_photo(self):
        from PIL import Image as PILImage
        with patch.object(main.images, 'search', return_value=self.R), patch.object(main.images, 'download', return_value=PILImage.new('RGB', (1200, 900))) as dl:
            im, m = main.images.choose(['source code screen'], 'Hackers stole source code', judge=lambda c: 1)
            self.assertEqual((dl.call_args[0][0], m['chosen_by']), ('https://x/geo.jpg', 'ai'))
            self.assertIsNone(main.images.choose(['source code screen'], 'Hackers stole source code', judge=lambda c: -1))
            def broken(c): raise RuntimeError('AI down')
            im, m = main.images.choose(['source code screen'], 'Hackers stole source code', judge=broken)  # keyword fallback
            self.assertEqual((dl.call_args[0][0], m['chosen_by']), ('https://x/code.jpg', 'keywords'))
        weak = [dict(self.R[0])]
        with patch.object(main.images, 'search', return_value=weak):  # weak keyword match and no verdict: no photo
            self.assertIsNone(main.images.choose(['source code screen'], 'Hackers stole source code'))

    def test_gemini_judge_receives_thumbnails(self):
        seen = {}
        def fake_ai(prompt, data, small=None, images=None): seen.update(data=data, images=images); return {'index': 0, 'reason': 'fits'}
        cands = [dict(self.R[1], _query='q')]
        with patch.dict(os.environ, {'GEMINI_API_KEY': 'k', 'AI_PROVIDER': 'auto'}), patch.object(main, 'ai', side_effect=fake_ai),              patch.object(main.images, 'thumbnail_b64', return_value='QUJD'):
            self.assertEqual(main.judge_photos(cands, {'topic': 'T', 'slides': [{'heading': 'H'}]}), 0)
        self.assertEqual(seen['images'], [('Image id 0:', 'QUJD')]); self.assertEqual(seen['data']['candidates'][0]['title'], 'Source code on a laptop screen')

    def test_multiple_image_queries_are_validated(self):
        p = {'topic': 'T', 'category': 'AI', 'brand_fit': 90, 'caption': 'C', 'brief': ['How it works: A.', 'The key number: B.', 'Still unknown: C.'], 'slides': [{'heading': 'H', 'body': 'B'}] * 5, 'evidence_ids': [0, 1],
             'hashtags': ['#AI'], 'image_queries': ['asteroid crater ✨', 7, 'space rock', 'x', 'y']}
        ev = [{'url': 'https://a.example/1'}, {'url': 'https://b.example/2'}]
        out = main.validate(p, ev)
        self.assertEqual(out['image_queries'], ['asteroid crater', 'space rock', 'x']); self.assertEqual(out['image_query'], 'asteroid crater')

    def test_image_problems_fall_back_to_artwork(self):
        with patch.object(main.images, 'search', side_effect=main.requests.ConnectionError()):
            self.assertIsNone(main.images.find('galaxy'))
        self.assertIsNone(main.images.find(''))
        with patch.dict(os.environ, {'IMAGES': ''}):  # auto: photos only when a human reviews drafts
            self.assertFalse(main.images.enabled(False)); self.assertTrue(main.images.enabled(True))
        with patch.dict(os.environ, {'IMAGES': 'false'}): self.assertFalse(main.images.enabled(True))

    def test_cover_slide_renders_with_photo_and_credit(self):
        from PIL import Image as PILImage
        p = dict(json.loads(json.dumps(PACKAGE)), image={'credit': '"Spiral galaxy" by NASA, CC0', 'license_url': 'https://creativecommons.org/publicdomain/zero/1.0/'})
        with tempfile.TemporaryDirectory() as d:
            paths = main.render(p, Path(d), 'carousel', PILImage.new('RGB', (1600, 1200), '#3355aa'))
            self.assertEqual(len(paths), len(p['slides']) + 1)  # + the share/save end slide
            first = PILImage.open(paths[0]); self.assertNotEqual(first.getpixel((540, 200)), PILImage.open(paths[1]).getpixel((540, 200)))
        self.assertIn('Photo: "Spiral galaxy" by NASA, CC0', main.caption(dict(p, sources=[{'url': 'https://a.example'}])))


class MediaTests(unittest.TestCase):
    def sample(self, data, suffix='.jpg'):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name)/('sample'+suffix)
        path.write_bytes(data)
        self.url = 'https://media.example/sample'+suffix
        return media.fingerprint(path,self.url)

    def response(self, data, status=200, **headers):
        r = unittest.mock.MagicMock(status_code=status,headers=headers)
        r.__enter__.return_value = r
        r.iter_content.side_effect = lambda chunk_size: iter([data[:chunk_size]])
        return r

    def test_video_range_matches_render_and_transient_timeout_retries(self):
        data = b'....ftyp'+b'x'*5000
        expected = self.sample(data,'.mp4')
        r = self.response(data,206,**{'Content-Range':f'bytes 0-4095/{len(data)}','Content-Type':'video/mp4'})
        with patch.object(media.requests,'get',side_effect=[media.requests.Timeout(),r]) as get, patch.object(media.time,'sleep'):
            media.verify_public(self.url,expected)
        self.assertEqual(get.call_count,2)
        self.assertTrue(get.call_args.kwargs['stream'])
        self.assertEqual(get.call_args.kwargs['headers']['Range'],'bytes=0-4095')
        r.__exit__.assert_called_once()

    def test_host_ignoring_range_reads_one_sample_and_rejects_changed_files(self):
        data = b'\xff\xd8\xff'+b'x'*5000
        expected = self.sample(data)
        r = self.response(data,**{'Content-Length':str(len(data))})
        r.iter_content.side_effect = lambda chunk_size: iter([data[:100],data[100:]])
        with patch.object(media.requests,'get',return_value=r) as get:
            media.verify_public(self.url,expected)
            r.iter_content.assert_called_once_with(chunk_size=4096)
            with self.assertRaisesRegex(ValueError,'order'):
                media.verify_public(self.url+'2',expected)
            get.assert_called_once()
        for response in (self.response(data,**{'Content-Type':'text/html'}),
                         self.response(data,**{'Content-Length':'100'}),
                         self.response(data,206,**{'Content-Range':'bytes 0-4095/4400'}),
                         self.response(data[:3]+b'y'*5000),self.response(data[:20])):
            with patch.object(media.requests,'get',return_value=response), self.assertRaises(ValueError):
                media.verify_public(self.url,expected)

    def test_cloudinary_signature(self):
        c = media.CloudinaryMedia('cloud', 'key', 'secret')
        signed = c._signed({'timestamp': 1, 'public_id': 'a/b'})
        import hashlib
        self.assertEqual(signed['signature'], hashlib.sha1(b'public_id=a/b&timestamp=1secret').hexdigest())

    def test_backend_auto_selection(self):
        with patch.dict(os.environ, {'MEDIA_BACKEND': 'auto', 'SUPABASE_URL': 'https://x.supabase.co', 'SUPABASE_SECRET_KEY': 's'}):
            self.assertEqual(media.backend_name(), 'supabase')
        with patch.dict(os.environ, {'MEDIA_BACKEND': 'auto', 'SUPABASE_URL': '', 'SUPABASE_SECRET_KEY': '', 'CLOUDINARY_CLOUD_NAME': '', 'S3_BUCKET': ''}):
            self.assertEqual(media.backend_name(), 'none')


class AIProviderTests(unittest.TestCase):
    ENV = {'GEMINI_API_KEY': '', 'GEMINI_MODEL': '', 'AI_PROVIDER': 'auto', 'AI_MODEL': '', 'AI_BASE_URL': '', 'AI_API_KEY': ''}
    OPENAI = {'AI_BASE_URL': 'https://api.groq.example/openai/v1', 'AI_API_KEY': 'gk', 'AI_MODEL': 'llama-x'}

    def setUp(self): main._GEMINI_MODEL.clear(); main.RUN['gemini_down'] = False

    def test_gemini_key_alone_is_enough(self):
        with patch.dict(os.environ, {**self.ENV, 'GEMINI_API_KEY': 'k'}):
            self.assertEqual(main.ai_providers(), ['gemini']); self.assertTrue(main.ai_ready())
        with patch.dict(os.environ, self.ENV): self.assertFalse(main.ai_ready())

    def test_gemini_model_discovery_prefers_newest_stable_flash(self):
        models = [{'name': 'models/' + n, 'supportedGenerationMethods': ['generateContent']} for n in
                  ['gemini-2.0-flash', 'gemini-2.5-flash', 'gemini-2.5-flash-lite', 'gemini-3.0-flash-preview',
                   'gemini-2.5-flash-image', 'gemini-2.5-pro', 'gemini-2.5-flash-preview-tts']]
        models.append({'name': 'models/text-embedding-004', 'supportedGenerationMethods': ['embedContent']})
        self.assertEqual(main.pick_gemini_model(models), 'gemini-2.5-flash')
        with patch.dict(os.environ, {**self.ENV, 'GEMINI_API_KEY': 'k'}), patch.object(main.requests, 'get') as get, patch.object(main.requests, 'post') as post:
            get.return_value.ok = True; get.return_value.json.return_value = {'models': models}
            post.return_value.ok = True
            post.return_value.json.return_value = {'candidates': [{'content': {'parts': [{'text': '{"ok": true}'}]}}]}
            self.assertEqual(main.ai('p', {}), {'ok': True})
            self.assertIn('/models/gemini-2.5-flash:generateContent', post.call_args[0][0])
        with patch.dict(os.environ, {**self.ENV, 'GEMINI_API_KEY': 'k2', 'GEMINI_MODEL': 'gemini-custom'}):
            self.assertEqual(main.gemini_model('k2'), 'gemini-custom')
        with patch.dict(os.environ, {**self.ENV, 'GEMINI_API_KEY': 'k2', 'GEMINI_MODEL': 'gemini-a, gemini-b'}):
            self.assertEqual(main.gemini_models('k2'), ['gemini-a', 'gemini-b'])

    def test_gemini_retries_busy_model_then_falls_back_to_next(self):
        models = [{'name': 'models/' + n, 'supportedGenerationMethods': ['generateContent']} for n in ['gemini-3.8-flash', 'gemini-3.5-flash']]
        busy = unittest.mock.Mock(ok=False, status_code=503, text='high demand')
        good = unittest.mock.Mock(ok=True); good.json.return_value = {'candidates': [{'content': {'parts': [{'text': '{"ok": true}'}]}}]}
        with patch.dict(os.environ, {**self.ENV, 'GEMINI_API_KEY': 'k'}), patch.object(main.requests, 'get') as get, \
             patch.object(main.requests, 'post', side_effect=[busy, busy, busy, good]) as post, patch.object(main.time, 'sleep'):
            get.return_value.ok = True; get.return_value.json.return_value = {'models': models}
            self.assertEqual(main.ai('p', {}), {'ok': True})
            urls = [c[0][0] for c in post.call_args_list]
            self.assertEqual(sum('gemini-3.8-flash' in u for u in urls), 3)  # 1 try + 2 retries
            self.assertEqual(main.time.sleep.call_count, 2)
            self.assertIn('gemini-3.5-flash', urls[-1]); self.assertEqual(main.RUN.pop('ai_model'), 'gemini-3.5-flash')

    def test_timeout_moves_directly_to_second_flash(self):
        good = unittest.mock.Mock(ok=True)
        good.json.return_value = {'candidates': [{'content': {'parts': [{'text': '{"ok":true}'}]}}]}
        env = {**self.ENV, 'GEMINI_API_KEY': 'k', 'GEMINI_MODEL': 'first, second', 'GEMINI_TIMEOUT_SECONDS': ''}
        with patch.dict(os.environ, env), patch.object(main.requests, 'post', side_effect=[main.requests.ReadTimeout(), good]) as post:
            self.assertEqual(main.ai('p', {}), {'ok': True})
            self.assertEqual([c.kwargs['timeout'] for c in post.call_args_list], [60, 60])
            self.assertEqual(main.RUN.pop('ai_model'), 'second')

    def test_openai_compatible_request_and_fenced_json(self):
        with patch.dict(os.environ, {**self.ENV, **self.OPENAI}), patch.object(main.requests, 'post') as post:
            post.return_value.ok = True
            post.return_value.json.return_value = {'choices': [{'message': {'content': '```json\n{"ok": true}\n```'}}]}
            self.assertEqual(main.ai('p', {'x': 1}), {'ok': True})
            url, kw = post.call_args[0][0], post.call_args[1]
            self.assertEqual(url, 'https://api.groq.example/openai/v1/chat/completions')
            self.assertEqual(kw['headers']['Authorization'], 'Bearer gk')
            self.assertEqual(kw['json']['response_format'], {'type': 'json_object'})

    def test_gemini_failure_falls_back_to_next_provider(self):
        with patch.dict(os.environ, {**self.ENV, **self.OPENAI, 'GEMINI_API_KEY': 'k', 'GEMINI_MODEL': 'gemini-x'}), patch.object(main.requests, 'post') as post:
            bad = unittest.mock.Mock(ok=False, status_code=429, text='quota')
            good = unittest.mock.Mock(ok=True); good.json.return_value = {'choices': [{'message': {'content': '{"ok": true}'}}]}
            post.side_effect = [bad, good]
            self.assertEqual(main.ai('p', {}), {'ok': True})
            self.assertEqual(post.call_args_list[1][0][0], 'https://api.groq.example/openai/v1/chat/completions')

    def test_spent_gemini_guard_falls_back_to_next_provider(self):
        calls=[]
        def fake(provider,prompt,data,images=None):
            calls.append(provider)
            if provider=='gemini': raise main.QuotaExceeded('gemini cap')
            return {'ok':True}
        with patch.dict(os.environ, {**self.ENV, **self.OPENAI, 'GEMINI_API_KEY':'k'}), patch.object(main,'ai_call',side_effect=fake):
            self.assertEqual(main.ai('p',{}),{'ok':True}); self.assertEqual(calls,['gemini','openai'])
        with patch.dict(os.environ, {**self.ENV, **self.OPENAI, 'GEMINI_API_KEY':'k'}), patch.object(main,'ai_call',side_effect=main.QuotaExceeded('cap')):
            with self.assertRaises(main.QuotaExceeded): main.ai('p',{})

    def test_shared_release_removed_before_drafting_and_replaced_if_selected(self):
        a = {'url':'https://a.example/1','date':'2026-12-16T10:00:00Z',
             'text':'Ancient galaxy cluster found — A telescope revealed the earliest known group of galaxies in the distant universe.'}
        b = {'url':'https://b.example/2','date':'Wed, 16 Dec 2026 15:30:00 +0530',
             'text':'Ancient galaxy cluster spotted — Different wording, same embargo.'}
        c = {'url':'https://c.example/3','text':a['text'].replace('Ancient galaxy cluster found','Deep space').replace('earliest','oldest')}
        d = {'url':'https://d.example/4','text':'Ancient galaxy cluster mapped — A second team measured distances using spectroscopy.'}
        self.assertEqual(main.rank_evidence([a,b,c,d]),[a,d])
        self.assertEqual(main.add_second_site({'evidence_ids':[0,1]},[a,b,d])['evidence_ids'],[0,2])
        self.assertEqual(main.add_second_site({'evidence_ids':[0]},[a,b])['evidence_ids'],[0])
        with self.assertRaisesRegex(ValueError,'independent'):
            main.validate(dict(PACKAGE),[a,b])
        self.assertEqual(len(main.rank_evidence([dict(a,date='2026-12-16'),dict(b,date='2026-12-16')])),2)

    def test_corroborated_evidence_ranked_first(self):
        items=[{'url':'https://a.example/1','text':'Bees learn tiny puzzles — x'},
               {'url':'https://b.example/2','text':'Giant telescope spots ancient galaxy cluster — x'},
               {'url':'https://c.example/3','text':'Ancient galaxy cluster seen by telescope — x'}]
        self.assertEqual([i['url'][8] for i in main.rank_evidence(items)],['b','c','a'])

    def test_draft_with_one_source_site_is_repaired_once(self):
        ev=[{'kind':'evidence','url':f'https://{d}.example/{i}','text':'Story — body text here'} for i,d in enumerate(['a','a','b'])]
        good={'topic':'T','category':'Science','brand_fit':90,'caption':'C','brief':['How it works: A.','The key number: B.','Still unknown: C.'],'hashtags':['#Science'],'slides':[{'heading':'H','body':'B'}]*5}
        answers=[dict(good,evidence_ids=[0,1]),dict(good,evidence_ids=[0,2]),{'approved':True,'reason':'ok'}]
        with patch.dict(os.environ, {**self.ENV, **self.OPENAI}), patch.object(main,'ai',side_effect=answers) as ai:
            p=main.editorial([],ev,[])
        self.assertEqual(p['evidence_ids'],[0,2]); self.assertEqual(ai.call_count,3)
        self.assertEqual(ai.call_args_list[0][0][1]['evidence'][2]['source'],'b.example')

    def test_second_site_added_when_ai_picks_one_site(self):
        ev=[{'url':'https://a.example/1','text':'Earliest black holes detected in young universe — x'},
            {'url':'https://a.example/2','text':'Black holes grew fast in the young universe — x'},
            {'url':'https://b.example/3','text':'Bees learn puzzles — x'},
            {'url':'https://c.example/4','text':'Webb finds earliest black holes ever seen — x'}]
        self.assertEqual(main.add_second_site({'topic':'Earliest black holes','evidence_ids':[0,1]},ev)['evidence_ids'],[0,1,3])
        self.assertEqual(main.add_second_site({'evidence_ids':[0,3]},ev)['evidence_ids'],[0,3])

    def test_gemini_gets_full_excerpts_and_fallback_gets_short_same_order(self):
        evidence = [{'kind': 'evidence', 'url': f'https://s{i}.example/a', 'text': 'x' * 3000} for i in range(60)]
        calls = {}
        def fake_ai(prompt, data, small=None):
            calls.setdefault('data', data); calls.setdefault('small', small); return {'skip': True}
        with patch.dict(os.environ, {**self.ENV, **self.OPENAI, 'GEMINI_API_KEY': 'k'}), patch.object(main, 'ai', side_effect=fake_ai):
            with self.assertRaises(ValueError): main.editorial([], evidence, [])
        self.assertEqual((len(calls['data']['evidence']), len(calls['data']['evidence'][0]['text'])), (40, 1200))
        self.assertEqual((len(calls['small']['evidence']), len(calls['small']['evidence'][0]['text'])), (20, 400))
        self.assertEqual([e['url'] for e in calls['small']['evidence']], [e['url'] for e in calls['data']['evidence'][:20]])

    def test_gemini_is_skipped_for_the_rest_of_a_run_after_it_fails(self):
        calls = []
        def post(url, **kw):
            calls.append(url)
            if 'generativelanguage' in url: raise main.requests.ReadTimeout()
            good = unittest.mock.Mock(ok=True); good.json.return_value = {'choices': [{'message': {'content': '{"ok": true}'}}]}; return good
        with patch.dict(os.environ, {**self.ENV, **self.OPENAI, 'GEMINI_API_KEY': 'k', 'GEMINI_MODEL': 'gemini-x'}), patch.object(main.requests, 'post', side_effect=post), patch.object(main, 'gemini_models', return_value=['gemini-x']):
            try:
                self.assertEqual(main.ai('p', {}), {'ok': True}); self.assertEqual(main.ai('p', {}), {'ok': True})
            finally: main.RUN['gemini_down'] = False
        self.assertEqual(sum('generativelanguage' in u for u in calls), 1, calls)  # second request went straight to Groq

    def test_small_context_providers_get_compact_input(self):
        evidence = [{'kind': 'evidence', 'url': f'https://s{i}.example/a', 'text': 'x' * 3000} for i in range(60)]
        seen = {}
        def fake_ai(prompt, data, small=None):
            if 'evidence' in data and 'draft' not in data: seen.update(data); return {'skip': True}
        with patch.dict(os.environ, {**self.ENV, **self.OPENAI}), patch.object(main, 'ai', side_effect=fake_ai):
            with self.assertRaises(ValueError): main.editorial([], evidence, [])
        self.assertEqual(len(seen['evidence']), 20); self.assertEqual(len(seen['evidence'][0]['text']), 400)
        self.assertEqual(seen['evidence'][5]['id'], 5)
        self.assertLess(len(json.dumps(seen)), 16000)  # fits small free-tier context windows




class ReviewStatusTest(unittest.TestCase):
    def test_status_replaces_buttons(self):
        calls = []
        env = {'TELEGRAM_BOT_TOKEN': '1:' + 'a' * 35, 'TELEGRAM_ADMIN_CHAT_ID': '42'}
        with patch.dict(os.environ, env), patch.object(main.review, 'call', side_effect=lambda m, d=None, f=None, timeout=60: calls.append((m, d))):
            main.review.review_status({'chat': '42', 'id': 9, 'text': 'Draft'}, 'POSTED')
            main.review.review_status(None, 'ignored')  # old drafts without a reference: nothing happens
        self.assertEqual(len(calls), 1)
        method, data = calls[0]
        self.assertEqual(method, 'editMessageText'); self.assertEqual(data['message_id'], 9)
        self.assertEqual(data['text'], 'Draft\n\nPOSTED'); self.assertEqual(json.loads(data['reply_markup']), {'inline_keyboard': []})

    def test_status_link_buttons_keep_only_https(self):
        calls = []
        env = {'TELEGRAM_BOT_TOKEN': '1:' + 'a' * 35, 'TELEGRAM_ADMIN_CHAT_ID': '42'}
        with patch.dict(os.environ, env), patch.object(main.review, 'call', side_effect=lambda m, d=None, f=None, timeout=60: calls.append((m, d))):
            main.review.review_status({'chat': '42', 'id': 9, 'text': 'Draft'}, 'POSTED',
                                      [('Open in channel', 'https://t.me/x/1'), ('Bad', 'javascript:alert(1)'), ('Empty', '')])
        self.assertEqual(json.loads(calls[0][1]['reply_markup']), {'inline_keyboard': [[{'text': 'Open in channel', 'url': 'https://t.me/x/1'}]]})

    def test_channel_links(self):
        for chat, want in (('@thebeyondknown', 'https://t.me/thebeyondknown/12'), ('-1001234567', 'https://t.me/c/1234567/12'), ('', '')):
            with patch.dict(os.environ, {'TELEGRAM_POST_CHAT_ID': chat}): self.assertEqual(main.review.channel_link('12'), want)

    def test_long_preview_is_complete_before_approval(self):
        shown = 'A'*2100 + '\n\n— Telegram channel post —\n' + 'B'*2500 + 'END'
        calls = []
        def send(method, data, *args, **kwargs):
            calls.append(data)
            return {'message_id':len(calls)}
        with tempfile.TemporaryDirectory() as tmp, patch.object(main.review,'call',side_effect=send):
            video = Path(tmp)/'video.mp4'
            video.touch()
            ref = main.review.send_review('2026-12-16','key',[video],shown,{},'reel')
        self.assertIn(shown,''.join(m['text'] for m in calls[1:-1]))
        self.assertTrue(all(len(m['text'])<=4096 for m in calls[1:]))
        self.assertEqual([i for i,m in enumerate(calls) if 'reply_markup' in m],[len(calls)-1])
        self.assertEqual(ref['media'], list(range(1,len(calls))))
        for warning in ('Brief points: 0','Voiceover: none','Clips: still'):
            self.assertIn(warning,calls[1]['text'].splitlines()[0])

    def test_send_review_keeps_preview_ids_for_reject(self):
        results = {'sendMediaGroup': [{'message_id': 30}, {'message_id': 31}], 'sendMessage': {'message_id': 32}}
        env = {'TELEGRAM_BOT_TOKEN': '1:' + 'a' * 35, 'TELEGRAM_ADMIN_CHAT_ID': '42'}
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, env), \
             patch.object(main.review, 'call', side_effect=lambda m, d=None, f=None, timeout=60: results[m]):
            paths = [Path(d) / f'{i}.png' for i in range(2)]
            for p in paths: p.write_bytes(b'x')
            ref = main.review.send_review('2026-12-08', 'tok', paths, 'Caption', {'topic': 'T'}, 'carousel')
        self.assertEqual((ref['id'], ref['media']), (32, [30, 31]))


# ---- reach and money (two formats per story, Story, first comment, funnel, sponsor, media kit)
def fake_render(p, folder, fmt, photo=None):
    """Stands in for the Pillow/FFmpeg renderers: one reel file, or three slides."""
    folder.mkdir(parents=True, exist_ok=True); out = []
    for name in (['reel.mp4'] if fmt == 'reel' else [f'slide-{i:02d}.jpg' for i in (1, 2, 3)]):
        (folder / name).write_bytes(b'x'); out.append(folder / name)
    return out


class TwoFormatTests(unittest.TestCase):
    """One approved story becomes a reel and a carousel: two posts, tracked in one job, never doubled."""
    job = DailyRunTests.job; TG = ReviewFlowTests.TG; store = ReviewFlowTests.store; approve = ReviewFlowTests.approve
    ENV = {'CONTENT_FORMAT': 'both', 'IG_DAILY_PUBLISH_LIMIT': '2'}
    def setUp(self):
        ReviewFlowTests.setUp(self)
        self.more = [patch.dict(os.environ, self.ENV), patch.object(main, 'render', side_effect=fake_render),
                     patch.object(main.quality, 'inspect_reel',return_value={'seconds':12,'peak_db':-2}),
                     patch.object(main, 'pick_music', return_value=(None, None, {})), patch.object(main, 'add_music'),
                     patch.object(main.shutil, 'which', return_value='/usr/bin/ffmpeg'),
                     patch.object(main, 'editorial', side_effect=lambda *a: dict(json.loads(json.dumps(PACKAGE)), question='Would you trust it?'))]
        for p in self.more: p.start()
    def tearDown(self):
        for p in reversed(self.more): p.stop()
        ReviewFlowTests.tearDown(self)
    def age(self, minutes=121):
        """Pretend the posts that are live went out `minutes` ago."""
        st = self.store(); j = st.get_job(main.now().date().isoformat()); p = j['package']
        for v in p['posts'].values(): v['at'] = (store.utcnow() - main.dt.timedelta(minutes=minutes)).isoformat()
        st.db.execute('UPDATE jobs SET package=? WHERE day=?', (json.dumps(p), j['day'])); st.close()
    def quota(self, resource='ig_publish'):
        st = self.store(); n = st.quota_used('ig:' + main.now().date().isoformat(), resource); st.close(); return n
    def kinds(self, ig): return [ig.containers[c].get('media_type') for c in ig.published]

    def test_missing_slide_blocks_both_destinations_before_spending_quota(self):
        ig = FakeIG()
        with patch.object(main,'ig',ig), patch.dict(os.environ,TELEGRAM_POST_CHAT_ID='@thebeyondknown'), \
             patch.object(main.review,'post_to_channel') as send:
            main.daily(); self.approve()
            job = self.job()
            urls = job['media_urls']
            urls['carousel'].pop()
            st = self.store()
            try: st.update_job(job['day'],job['run_id'],media_urls=urls)
            finally: st.close()
            main.daily()
        send.assert_not_called()
        self.assertEqual(ig.published,[])
        self.assertEqual(self.quota(),0)
        self.assertIn('expected 3, found 2',self.job()['error'])

    def test_host_failure_defers_only_remaining_format_and_recovers(self):
        ig = FakeIG()
        with patch.object(main,'ig',ig):
            main.daily(); self.approve(); main.daily(); self.age()
            with patch.object(media,'verify_public',side_effect=[None,RuntimeError('unavailable')]) as verify:
                main.daily()
            self.assertEqual(self.job()['status'],'approved')
            self.assertIn('carousel file 2/3',self.job()['error'])
            self.assertEqual(verify.call_args_list[0].args[0],self.job()['media_urls']['carousel'][0])
            self.assertEqual(self.quota(),1)
            main.daily()
        self.assertEqual(self.kinds(ig),['REELS','CAROUSEL'])
        self.assertEqual(self.quota(),2)
        self.assertEqual(self.job()['error'],'')

    def test_one_approval_posts_the_reel_first_and_the_carousel_two_hours_later(self):
        ig = FakeIG()
        with patch.object(main, 'ig', ig):
            main.daily()
            j = self.job(); self.assertEqual((j['status'], j['format']), ('draft', 'both'))
            self.assertEqual(len(self.sent), 1)  # ONE review for both formats
            self.assertEqual(self.sent[0][5], 'both'); self.assertEqual([x.name for x in self.sent[0][2]], ['reel.mp4', 'slide-01.jpg', 'slide-02.jpg', 'slide-03.jpg'])
            self.assertEqual((len(j['media_urls']['reel']), len(j['media_urls']['carousel'])), (1, 3))
            self.assertEqual(main.editorial.call_count, 1)  # one story, one AI draft
            self.approve(); main.daily()
            j = self.job(); self.assertEqual(j['status'], 'approved')  # the reel is out, the carousel is still to come
            self.assertEqual(self.kinds(ig), ['REELS']); self.assertEqual(j['package']['posts']['reel']['media'], '90001'); self.assertEqual(j['media'], '90001')
            self.assertEqual(self.host.deleted, [])  # the slides are still needed
            main.daily(); main.daily()  # a backup run minutes later: the gap holds the carousel back
            self.assertEqual(len(ig.published), 1)
            self.age(119); main.daily(); self.assertEqual(len(ig.published), 1)
            self.age(121); main.daily(); main.daily(); main.daily()
        self.assertEqual(self.kinds(ig), ['REELS', 'CAROUSEL']); j = self.job()
        self.assertEqual(j['status'], 'published'); self.assertEqual(j['package']['posts']['carousel']['media'], '90002')
        self.assertEqual(ig.containers[ig.published[0]]['video_url'], j['media_urls']['reel'][0])  # the exact files that were reviewed
        self.assertEqual(self.quota(), 2); self.assertEqual(self.quota('ig_story'), 2)
        self.assertEqual(sorted(self.host.deleted), sorted(self.host.uploaded))
        # Each feed post also went out as a Story (the reel's video, the carousel's cover) and got the question as first comment.
        self.assertEqual([('video_url' in s, 'image_url' in s) for s in ig.stories], [(True, False), (False, True)])
        self.assertEqual(ig.stories[1]['image_url'], j['media_urls']['carousel'][0])
        self.assertEqual(ig.comments, [('90001', 'Would you trust it?'), ('90002', 'Would you trust it?')])
        self.assertEqual((j['package']['posts']['reel']['story'], j['package']['posts']['reel']['comment']), ('70001', 'cm1'))
        st = self.store()  # insights are kept for both posts, each with its format
        with patch.object(main, 'ig', ig): main.collect_analytics(st)
        rows = {r[0]: json.loads(r[1]) for r in st.db.execute('SELECT media_id,metrics FROM analytics')}
        self.assertEqual({k: v['format'] for k, v in rows.items()}, {'90001': 'reel', '90002': 'carousel'})
        self.assertEqual(sorted(main.post_format(r) for r in st.post_performance('2000-01-01')), ['carousel', 'reel'])
        st.close()

    def test_review_shows_both_and_status_links_each_post(self):
        self.send.stop(); ref = {'chat': '42', 'id': 5, 'text': 'Draft', 'media': [3, 4]}
        self.send = patch.object(main.review, 'send_review', side_effect=lambda *a, **k: self.sent.append(a) or ref); self.send.start()
        ig = FakeIG(); real = ig.__call__; statuses = []
        calls = lambda m, path, params: {'permalink': f'https://www.instagram.com/p/{path}/'} if params.get('fields') == 'permalink' else real(m, path, params)
        with patch.object(main, 'ig', calls), patch.object(main.review, 'review_status', side_effect=lambda r, s, links=(): statuses.append((s, list(links)))):
            main.daily(); self.approve(); main.daily(); self.age(); main.daily()
        self.assertIn('Instagram reel: posted at', statuses[0][0]); self.assertIn('Instagram carousel: at a later run', statuses[0][0])
        self.assertEqual(statuses[0][1], [('Open on Instagram', 'https://www.instagram.com/p/90001/')])
        self.assertIn('POSTED at', statuses[-1][0]); self.assertIn('Instagram (reel and carousel)', statuses[-1][0])
        self.assertEqual(statuses[-1][1], [('Open the reel', 'https://www.instagram.com/p/90001/'), ('Open the carousel', 'https://www.instagram.com/p/90002/')])

    def test_review_message_sends_reel_and_slides_under_one_approval(self):
        results = {'sendVideo': {'message_id': 29}, 'sendMediaGroup': [{'message_id': 30}, {'message_id': 31}], 'sendMessage': {'message_id': 32}}; texts = []
        def call(m, d=None, f=None, timeout=60):
            if m == 'sendMessage': texts.append(d['text'])
            return results[m]
        self.send.stop()
        try:
            with tempfile.TemporaryDirectory() as d, patch.object(main.review, 'call', side_effect=call):
                paths = [Path(d) / n for n in ('reel.mp4', '1.jpg', '2.jpg')]
                for p in paths: p.write_bytes(b'x')
                ref = main.review.send_review('2026-12-08', 'tok', paths, 'Caption', {'topic': 'T', 'funnel': {'newsletter': 'https://news.example/join'}}, 'both')
        finally: self.send.start()
        self.assertEqual((ref['id'], ref['media']), (32, [29, 30, 31]))  # a Reject removes the reel and the slides
        self.assertIn('ONE approval covers both', texts[0]); self.assertIn('the carousel at a later run', texts[0])
        self.assertIn('Approve to post it', texts[0])  # the webhook finds the footer by these words
        self.assertIn('https://news.example/join', texts[0])

    def test_interrupted_reel_is_reconciled_and_the_carousel_still_posts_once(self):
        first = FakeIG(publish_error=True)
        with patch.object(main, 'ig', first): main.daily(); self.approve(); main.daily()
        self.assertEqual(self.job()['status'], 'publishing'); self.assertEqual(self.quota(), 1)
        ig = FakeIG(container_state='FINISHED')
        with patch.object(main, 'ig', ig):
            main.daily()  # reconcile publishes the pending reel container; the carousel waits for its gap
            j = self.job(); self.assertEqual((j['status'], j['container'], list(j['package']['posts'])), ('approved', '', ['reel']))
            self.assertEqual(len(ig.published), 1); self.assertEqual(ig.stories, [])  # no Story or comment from a reconcile
            self.age(); main.daily(); main.daily()
        self.assertEqual(len(ig.published), 2); self.assertEqual(self.job()['status'], 'published')
        self.assertEqual(self.quota(), 2)  # each post charged its slot exactly once

    def interrupted_reel(self, **fields):
        with patch.object(main, 'ig', FakeIG(publish_error=True)):
            main.daily(); self.approve(); main.daily()
        job = self.job()
        self.assertEqual(job['status'], 'publishing')
        if fields:
            st = self.store()
            try: st.update_job(job['day'], job['run_id'], **fields)
            finally: st.close()
        return job['container']

    def test_recovery_waits_for_daytime_and_auto_publish_and_keeps_files(self):
        cid = self.interrupted_reel()
        ig = FakeIG()
        with patch.object(main, 'ig', ig), patch.dict(os.environ, MEDIA_RETENTION_HOURS='0'):
            with patch.object(main,'quiet_hours',return_value=True): main.daily()
            with patch.dict(os.environ,AUTO_PUBLISH='false'): main.daily()
            self.assertEqual(self.job()['status'],'publishing')
            self.assertEqual(self.host.deleted,[])
            self.assertEqual(ig.published,[])
            main.daily()
        self.assertEqual(ig.published,[cid])
        self.assertEqual(self.quota(),1)
        self.assertEqual(self.job()['status'],'approved')

    def test_recovery_never_publishes_after_the_window(self):
        self.interrupted_reel(review_deadline='2000-01-01T00:00:00Z')
        ig = FakeIG()
        with patch.object(main,'ig',ig): main.daily(); main.daily()
        self.assertEqual(ig.published,[])
        self.assertEqual(self.job()['status'],'expired')
        self.assertEqual(main.editorial.call_count,1)

    def test_legacy_auto_publish_recovery_has_a_time_limit(self):
        self.assertTrue(main.recovery_expired({'updated_at':'2000-01-01T00:00:00Z'}))
        self.assertTrue(main.recovery_expired({}))
        self.assertFalse(main.recovery_expired({'updated_at':store.utcnow().isoformat()}))

    def test_published_before_timeout_recorded_even_when_window_closed(self):
        self.interrupted_reel(review_deadline='2000-01-01T00:00:00Z')
        ig = FakeIG(container_state='PUBLISHED')
        with patch.object(main,'ig',ig), patch.dict(os.environ,AUTO_PUBLISH='false'): main.daily()
        self.assertEqual(self.job()['status'],'published')
        self.assertEqual(list(self.job()['package']['posts']),['reel'])
        self.assertEqual(ig.published,[])

    def test_telegram_delivery_prevents_redraft_after_dead_reel(self):
        self.interrupted_reel(telegram_post='1234')
        ig = FakeIG(container_state='ERROR')
        with patch.object(main,'ig',ig): main.daily(); main.daily()
        self.assertEqual(self.job()['status'],'published')
        self.assertEqual(self.job()['telegram_post'],'1234')
        self.assertEqual(main.editorial.call_count,1)
        self.assertEqual(ig.published,[])

    def test_interrupted_carousel_that_went_out_is_recorded_not_reposted(self):
        ig = FakeIG()
        with patch.object(main, 'ig', ig): main.daily(); self.approve(); main.daily()
        self.age(); ig.publish_error = True
        with patch.object(main, 'ig', ig): main.daily()
        j = self.job(); self.assertEqual(j['status'], 'publishing'); self.assertEqual(list(j['package']['posts']), ['reel'])
        ig2 = FakeIG(container_state='PUBLISHED')  # Instagram did publish the carousel before the connection dropped
        with patch.object(main, 'ig', ig2): main.daily(); main.daily()
        j = self.job(); self.assertEqual(ig2.published, []); self.assertEqual(j['status'], 'published')
        self.assertEqual(sorted(j['package']['posts']), ['carousel', 'reel']); self.assertEqual(j['media'], '90001'); self.assertEqual(self.quota(), 2)

    def test_dead_carousel_container_never_reopens_a_day_whose_reel_is_live(self):
        ig = FakeIG()
        with patch.object(main, 'ig', ig): main.daily(); self.approve(); main.daily()
        self.age(); ig.publish_error = True
        with patch.object(main, 'ig', ig): main.daily()
        ig2 = FakeIG(container_state='ERROR')
        with patch.object(main, 'ig', ig2): main.daily(); main.daily()
        j = self.job(); self.assertEqual(j['status'], 'published'); self.assertIn('carousel container ERROR', j['error'])  # not 'failed': a failed day is drafted again
        self.assertEqual(ig2.published, []); self.assertEqual(len(self.sent), 1); self.assertEqual(main.editorial.call_count, 1)

    def test_posting_window_closing_keeps_a_half_posted_day_as_published(self):
        ig = FakeIG()
        with patch.object(main, 'ig', ig):
            main.daily(); self.approve(); main.daily()
            st = self.store(); st.db.execute('UPDATE jobs SET review_deadline=?', ((store.utcnow() - main.dt.timedelta(minutes=1)).isoformat(),)); st.close()
            main.daily()
        j = self.job(); self.assertEqual(j['status'], 'published'); self.assertEqual(len(ig.published), 1)
        self.assertEqual(sorted(self.host.deleted), sorted(self.host.uploaded))
        st = self.store(); self.assertIn('Fixture topic', st.recent_topics()); self.assertEqual(len(st.published_since('2000-01-01')), 1); st.close()

    def test_publish_limit_bounds_the_day(self):
        ig = FakeIG()
        with patch.dict(os.environ, {'IG_DAILY_PUBLISH_LIMIT': '1'}), patch.object(main, 'ig', ig):
            main.daily(); self.assertEqual(self.job()['format'], 'reel')  # a limit of 1 means one format: the reel
            self.approve(); main.daily(); main.daily()
        self.assertEqual(self.kinds(ig), ['REELS']); self.assertEqual(self.job()['status'], 'published')

    def test_quota_is_charged_per_post_and_blocks_a_third(self):
        ig = FakeIG()
        with patch.object(main, 'ig', ig):
            main.daily(); self.approve()
            st = self.store(); st.consume_quota('ig:' + main.now().date().isoformat(), 'ig_publish', 1, 2); st.close()  # one slot already used today
            main.daily(); self.age(); main.daily(); main.daily()
        self.assertEqual(self.kinds(ig), ['REELS']); self.assertEqual(self.quota(), 2); self.assertEqual(self.job()['status'], 'approved')  # the carousel waits; nothing is over the cap

    def test_without_ffmpeg_or_when_the_reel_fails_the_day_is_a_carousel(self):
        with patch.object(main.shutil, 'which', return_value=None), patch.object(main, 'ig', FakeIG()): main.daily()
        j = self.job(); self.assertEqual(j['format'], 'carousel'); self.assertIsInstance(j['media_urls'], list)
        st = self.store(); st.db.execute('DELETE FROM jobs'); st.close()
        def flaky(p, folder, fmt, photo=None):
            if fmt == 'reel': raise RuntimeError('FFmpeg could not render the reel')
            return fake_render(p, folder, fmt, photo)
        with patch.object(main, 'render', side_effect=flaky), patch.object(main, 'ig', FakeIG()): main.daily()
        self.assertEqual(self.job()['format'], 'carousel'); self.assertEqual(self.sent[-1][5], 'carousel')

    def test_failed_export_keeps_only_carousel_and_removes_audio_credits(self):
        def mix(p,*args):
            p.update(voice={'engine':'test'},music={'credit':'unused'},has_audio=True,clips=[{}])
        with patch.object(main,'ig',FakeIG()), patch.object(main,'add_music',side_effect=mix), \
             patch.object(main.quality,'inspect_reel',side_effect=ValueError('silent track')):
            main.daily()
        job=self.job()
        self.assertEqual(job['format'],'carousel')
        self.assertEqual(job['package']['reel_failure'],'silent track')
        for key in ('voice','music','has_audio','clips'):
            self.assertNotIn(key,job['package'])
        self.assertTrue(all(u.endswith('.jpg') for u in job['media_urls']))

    def test_bad_reel_only_export_never_reaches_review_or_upload(self):
        with patch.dict(os.environ,CONTENT_FORMAT='reel'), patch.object(main,'ig',FakeIG()), \
             patch.object(main.quality,'inspect_reel',side_effect=ValueError('silent track')):
            with self.assertRaisesRegex(ValueError,'silent track'): main.daily()
        self.assertFalse(self.sent)
        self.assertFalse(self.host.uploaded)

    def test_single_format_overrides_still_work(self):
        for fmt in ('reel', 'carousel'):
            with patch.dict(os.environ, {'CONTENT_FORMAT': fmt}): self.assertEqual(main.resolve_format(), fmt)
        with patch.dict(os.environ, {'CONTENT_FORMAT': ''}): self.assertEqual(main.resolve_format(), 'both')  # the default
        with patch.dict(os.environ, {'CONTENT_FORMAT': 'alternate'}): self.assertIn(main.resolve_format(), ('reel', 'carousel'))
        self.assertEqual(main.resolve_format('reel'), 'reel')
        with patch.dict(os.environ, {'CONTENT_FORMAT': 'video'}), self.assertRaises(ValueError): main.resolve_format()
        ig = FakeIG()
        with patch.dict(os.environ, {'CONTENT_FORMAT': 'reel'}), patch.object(main, 'ig', ig):
            main.daily(); self.approve(); main.daily(); main.daily()
        self.assertEqual(self.kinds(ig), ['REELS']); self.assertEqual(self.job()['status'], 'published'); self.assertEqual(len(ig.stories), 1)

    def test_without_review_the_carousel_follows_at_a_later_run(self):
        ig = FakeIG()
        with patch.dict(os.environ, {'REQUIRE_APPROVAL': 'false', 'TELEGRAM_POST_CHAT_ID': '@thebeyondknown'}), patch.object(main, 'ig', ig), \
             patch.object(main.review, 'post_to_channel', side_effect=AssertionError('no channel post without review, as before')):
            main.daily(); main.daily()
            j = self.job(); self.assertEqual(j['status'], 'approved'); self.assertEqual(self.kinds(ig), ['REELS']); self.assertEqual(self.host.deleted, [])
            self.age(); main.daily(); main.daily()
        self.assertEqual(self.kinds(ig), ['REELS', 'CAROUSEL']); self.assertEqual(self.job()['status'], 'published'); self.assertEqual(self.quota(), 2)
        self.assertEqual(self.sent, []); self.assertEqual(sorted(self.host.deleted), sorted(self.host.uploaded))

    def test_story_failure_never_touches_the_feed_post(self):
        ig = FakeIG(story_error=True)
        with patch.object(main, 'ig', ig), self.assertLogs(main.LOG, 'WARNING') as logs:
            main.daily(); self.approve(); main.daily(); self.age(); main.daily()
        self.assertEqual(len(ig.published), 2); self.assertEqual(ig.stories, []); self.assertEqual(self.job()['status'], 'published')
        self.assertTrue(any('Story for the reel' in x and 'not affected' in x for x in logs.output))
        self.assertNotIn('story', self.job()['package']['posts']['reel']); self.assertEqual(len(ig.comments), 2)  # the comment still went out
        main.review.notify.assert_not_called()

    def test_story_can_be_switched_off_and_leaves_instagrams_limit_for_feed_posts(self):
        ig = FakeIG()
        with patch.dict(os.environ, {'IG_STORIES': 'false'}), patch.object(main, 'ig', ig):
            main.daily(); self.approve(); main.daily(); self.age(); main.daily()
        self.assertEqual((len(ig.published), ig.stories), (2, []))
        st = self.store(); st.db.execute('DELETE FROM jobs'); st.db.execute('DELETE FROM quota_usage'); st.close(); self.sent.clear()
        ig = FakeIG(used=98, total=100)  # Instagram's own limit has room for exactly our two feed posts
        with patch.object(main, 'ig', ig):
            main.daily(); self.approve(); main.daily(); self.age(); main.daily()
        self.assertEqual((len(ig.published), ig.stories), (2, [])); self.assertEqual(self.quota('ig_story'), 0)
        self.assertEqual(self.quota(), 2)  # Stories never use a feed slot

    def test_first_comment_is_best_effort_and_quiet_without_the_permission(self):
        ig = FakeIG(comment_error=main.IGError('Instagram HTTP 400 (code 10: Application does not have permission for this action)', 10, 400))
        with patch.object(main, 'ig', ig), self.assertNoLogs(main.LOG, 'WARNING'):
            main.daily(); self.approve(); main.daily(); self.age(); main.daily()
        self.assertEqual(len(ig.published), 2); self.assertEqual(ig.comments, []); self.assertEqual(self.job()['status'], 'published')
        main.review.notify.assert_not_called()
        self.assertTrue(main.IGError('x', 200, 400).permission); self.assertTrue(main.IGError('x', None, 403).permission); self.assertFalse(main.IGError('x', 100, 400).permission)
        with patch.object(main, 'ig', FakeIG(comment_error=RuntimeError('Instagram HTTP 500'))), self.assertLogs(main.LOG, 'WARNING'):
            self.assertEqual(main.seed_comment('90001', 'Why?'), '')  # any other failure: a warning, still no exception
        with patch.dict(os.environ, {'IG_SEED_COMMENT': 'false'}), patch.object(main, 'ig', side_effect=AssertionError('must not call')):
            self.assertEqual(main.seed_comment('90001', 'Why?'), '')
        with patch.object(main, 'ig', side_effect=AssertionError('must not call')): self.assertEqual(main.seed_comment('90001', ''), '')

    def test_trial_reels_are_off_by_default_and_opt_in(self):
        ig = FakeIG()
        with patch.object(main, 'ig', ig): main.create_container(['https://media.example/r.mp4'], 'reel', 'Cap')
        made = ig.containers['c1']; self.assertEqual(made['share_to_feed'], 'true'); self.assertNotIn('trial_params', made)
        for value, want in (('manual', 'MANUAL'), ('auto', 'SS_PERFORMANCE')):
            ig = FakeIG()
            with patch.dict(os.environ, {'IG_TRIAL_REELS': value}), patch.object(main, 'ig', ig):
                main.create_container(['https://media.example/r.mp4'], 'reel', 'Cap')
                self.assertEqual(json.loads(ig.containers['c1']['trial_params']), {'graduation_strategy': want}); self.assertNotIn('share_to_feed', ig.containers['c1'])
                st = self.store()
                self.assertEqual(main.share_story(st, '2026-12-01', 'reel', ['https://media.example/r.mp4']), '')  # followers don't see a trial reel yet
                self.assertEqual(main.share_story(st, '2026-12-01', 'carousel', ['https://media.example/1.jpg']), '70001'); st.close()
        with patch.dict(os.environ, {'IG_TRIAL_REELS': 'sometimes'}), self.assertRaisesRegex(RuntimeError, 'IG_TRIAL_REELS'): main.preflight('reel', need_ai=False)

    def test_one_story_with_two_posts_counts_once_in_performance(self):
        rows = [{'day': f'2026-12-0{d}', 'topic': f'T{d}', 'category': 'Space', 'metrics': {'reach': 100 * d, 'format': f}} for d in (1, 2) for f in ('reel', 'carousel')]
        class St:
            def post_performance(self, day): return rows
        self.assertIsNone(main.performance(St()))  # 4 posts but only 2 stories: not enough to call a trend
        rows += [{'day': '2026-12-03', 'topic': 'T3', 'category': 'AI', 'metrics': {'reach': 900, 'format': 'reel'}}]
        self.assertIsNone(main.performance(St()))  # reach alone cannot score a story
        for row in rows: row['metrics'].update(likes=1, comments=0, saved=1, shares=2, reposts=0)
        third = rows.pop()
        self.assertIsNone(main.performance(St()))  # four scoreable posts, still only two stories
        rows.append(third)
        perf = main.performance(St()); self.assertEqual({n['category']: n['posts'] for n in perf['niches']}, {'Space': 2, 'Ai': 1})
        self.assertEqual(len({t['topic'] for t in perf['top_posts']}), 3)


class TwoFormatStoreTests(unittest.TestCase):
    def test_supabase_reads_every_live_post_without_a_new_column(self):
        rows = [{'day': '2026-12-10', 'media': '11', 'format': 'both', 'posts': {'reel': {'media': '11'}, 'carousel': {'media': '12'}}},
                {'day': '2026-12-11', 'media': '13', 'format': 'both', 'posts': {'reel': {'media': '13'}}},   # approved: its carousel is still to come
                {'day': '2026-12-09', 'media': '9', 'format': 'carousel', 'posts': None}]                    # a row from before two-format days
        s = FakeSession([FakeResponse(200, rows), FakeResponse(200, [{'day': '2026-12-10', 'topic': 'T', 'format': 'both', 'category': 'Space'}]),
                         FakeResponse(200, [{'media_id': '11', 'day': '2026-12-10', 'metrics': {'reach': 5, 'format': 'reel'}}, {'media_id': '12', 'day': '2026-12-10', 'metrics': {'reach': 3, 'format': 'carousel'}}])])
        st = store.SupabaseStore('https://x.supabase.co', 'sb_secret_k', session=s)
        jobs = st.published_since('2026-12-01'); params = s.requests[0][2]['params']
        self.assertEqual(params['status'], 'in.(published,approved)'); self.assertEqual(params['select'], 'day,media,format,posts:package->posts')
        self.assertEqual([sorted((f, v['media']) for f, v in main.job_posts(j).items()) for j in jobs],
                         [[('carousel', '12'), ('reel', '11')], [('reel', '13')], [('carousel', '9')]])
        self.assertEqual([(r['media_id'], main.post_format(r)) for r in st.post_performance('2026-12-01')], [('11', 'reel'), ('12', 'carousel')])
        self.assertEqual(store.SCHEMA_VERSION, 6)  # no migration: an un-migrated project keeps running
        # Job writes use only columns that already exist.
        self.assertEqual(store.JOB_FIELDS, {'status', 'topic', 'format', 'container', 'media', 'package', 'error', 'lease_expires', 'review_token', 'review_deadline', 'media_urls', 'telegram_post'})


class MoneyTests(unittest.TestCase):
    """Telegram funnel, sponsor slot (honestly labelled, never on health stories) and the media kit."""
    P = dict(PACKAGE, topic='Webb finds water', category='Space', headline='Webb finds water on a distant world', emoji='🔭', question='Would you go?',
             summary='A **new** signal.', slides=[{'heading': 'A **new** signal from afar', 'body': 'Body text'}] * 5)
    SPONSOR = {'SPONSOR_NAME': 'Acme Labs', 'SPONSOR_URL': 'https://acme.example/offer', 'SPONSOR_LINE': 'Lab kits for curious people.'}
    CLEAR = {'TELEGRAM_POST_CHAT_ID': '', 'NEWSLETTER_URL': '', 'FUNNEL': '', 'SPONSOR_NAME': '', 'SPONSOR_URL': '', 'SPONSOR_LINE': '', 'SPONSOR_PAID_LABEL': ''}
    def setUp(self): self.env = patch.dict(os.environ, self.CLEAR); self.env.start()
    def tearDown(self): self.env.stop()
    def pkg(self, **k): return main.monetise(dict(json.loads(json.dumps(self.P)), **k))

    def test_funnel_points_to_the_owned_channel_and_fits_the_caption_limits(self):
        with patch.dict(os.environ, {'TELEGRAM_POST_CHAT_ID': '@thebeyondknown', 'NEWSLETTER_URL': 'https://news.example/join'}):
            p = self.pkg(); cap = main.caption(p); tg = main.channel_caption(p)
            self.assertEqual(p['funnel'], {'telegram': '@thebeyondknown', 'newsletter': 'https://news.example/join'})
            self.assertEqual(sum(line in cap for line in main.FUNNEL_LINES), 1); self.assertIn('link in bio', cap.lower())
            self.assertLess(cap.index('💬'), cap.index('Telegram')); self.assertLess(cap.index('Telegram'), cap.index('Sources:'))
            self.assertEqual(len({main.funnel_line(self.pkg(topic=f'Topic {n}')) for n in range(1, 40)}), len(main.FUNNEL_LINES))  # the line rotates
            self.assertIn('<a href="https://news.example/join">', tg); self.assertTrue(main.review.fits_media_caption(tg))
            long = self.pkg(caption='C' * 1200, brief=['How it works: ' + 'x' * 150] * 4, hashtags=['#' + 'X' * 30] * 5, sources=[{'url': 'https://a.example/' + 'y' * 250}] * 6,
                            image={'credit': '"T" by A, CC BY 4.0', 'landing': 'https://commons.wikimedia.org/wiki/File:' + 'x' * 250, 'license_url': 'https://creativecommons.org/licenses/by/4.0/'})
            with patch.dict(os.environ, self.SPONSOR): long = main.monetise(long)
            cap = main.caption(long); self.assertLessEqual(len(cap), main.IG_CAPTION_LIMIT)  # Instagram's 2,200
            self.assertIn('Sponsored by Acme Labs', cap); self.assertEqual(sum(line in cap for line in main.FUNNEL_LINES), 1)
            self.assertTrue(main.review.fits_media_caption(main.channel_caption(long)))  # Telegram's 1,024: explainer points give way first
            self.assertIn('Sponsored', main.channel_caption(long)); self.assertIn('news.example', main.channel_caption(long))
        with patch.dict(os.environ, {'TELEGRAM_POST_CHAT_ID': '-1001234567890'}):
            p = self.pkg(); self.assertEqual(p['funnel'], {'telegram': 'private'}); self.assertIn('link in bio', main.caption(p).lower())
        for env in ({'TELEGRAM_POST_CHAT_ID': ''}, {'TELEGRAM_POST_CHAT_ID': '@thebeyondknown', 'FUNNEL': 'off'}, {'TELEGRAM_POST_CHAT_ID': '', 'NEWSLETTER_URL': 'http://not-https.example'}):
            with patch.dict(os.environ, env):
                p = self.pkg(); self.assertNotIn('funnel', p); self.assertFalse(any(line in main.caption(p) for line in main.FUNNEL_LINES))
        self.assertNotIn('Telegram', main.caption(self.P))  # a package without the funnel reads as before

    def test_sponsor_is_disclosed_everywhere_it_appears(self):
        with patch.dict(os.environ, {**self.SPONSOR, 'TELEGRAM_POST_CHAT_ID': '@thebeyondknown'}):
            p = self.pkg(); cap = main.caption(p); tg = main.channel_caption(p)
        lines = cap.split('\n')
        self.assertEqual(lines[2], 'Sponsored by Acme Labs: Lab kits for curious people.')  # directly under the headline, not buried
        self.assertNotIn('acme.example', cap)  # Instagram captions can't link
        self.assertIn('🤝 <b>Sponsored</b> by <a href="https://acme.example/offer">Acme Labs</a>: Lab kits for curious people.', tg)
        self.assertEqual(main.paid_label(p), {'is_paid_partnership': 'true'}); self.assertEqual(main.paid_label(self.P), {})
        with patch.dict(os.environ, {**self.SPONSOR, 'SPONSOR_PAID_LABEL': 'false', 'SPONSOR_URL': 'javascript:alert(1)', 'SPONSOR_LINE': ''}):
            q = self.pkg(); self.assertEqual(main.paid_label(q), {}); self.assertEqual(q['sponsor']['url'], '')
            self.assertIn('\n\nSponsored by Acme Labs\n\n', main.caption(q)); self.assertIn('🤝 <b>Sponsored</b> by Acme Labs', main.channel_caption(q))
        # What was approved is what posts: removing the variables later does not change an approved draft.
        self.assertIn('Sponsored by Acme Labs', main.caption(p)); self.assertNotIn('Sponsored', main.caption(self.pkg()))
        with tempfile.TemporaryDirectory() as t:  # the end slide and the reel end card draw with the sponsor and the funnel
            paths = main.design.carousel(p, Path(t)); plain = main.design.carousel(self.P, Path(t) / 'plain')
            with main.Image.open(paths[-1]) as a, main.Image.open(plain[-1]) as b:
                self.assertEqual(a.size, (main.design.W, main.design.H_POST)); self.assertNotEqual(a.tobytes(), b.tobytes())
                foot = (main.design.W // 2, main.design.H_POST - main.design.FOOT - 20, main.design.W, main.design.H_POST - main.design.FOOT + 20)
                self.assertNotEqual(a.crop(foot).tobytes(), b.crop(foot).tobytes())  # "PRESENTED BY ACME LABS" sits in the footer
        d = main.design; end = d._reel_layer(p, 4, 5, None); bare = d._reel_layer(self.P, 4, 5, None)
        self.assertNotEqual(end.tobytes(), bare.tobytes())
        box = end.crop((0, d.REEL_TOP + 80, d.W, d.H_REEL)).getbbox()
        self.assertLessEqual(box[3] + d.REEL_TOP + 80, d.REEL_SAFE_BOTTOM + 24); self.assertLessEqual(box[2], d.M + d.REEL_TEXT_W + 24)  # still inside the phone-safe zone

    def test_sponsor_never_appears_on_health_stories(self):
        with patch.dict(os.environ, {**self.SPONSOR, 'TELEGRAM_POST_CHAT_ID': '@thebeyondknown'}):
            for cat in ('Health & Mind', ' health & mind ', 'Health and Mind', 'Health', 'Psychology', 'Medicine', 'HEALTH & MIND', 'Science', '', None):  # fails closed: only known non-health categories carry a sponsor
                p = self.pkg(category=cat)
                self.assertNotIn('sponsor', p); self.assertNotIn('Sponsored', main.caption(p)); self.assertNotIn('Sponsored', main.channel_caption(p)); self.assertNotIn('Acme', json.dumps(p))
                self.assertEqual(main.paid_label(p), {}); self.assertIn('funnel', p)  # the channel pointer is ours, not an ad: it stays
            for cat in main.CATEGORIES:
                self.assertEqual('sponsor' in self.pkg(category=cat), cat != 'Health & Mind', cat)
            stale = main.monetise(dict(self.pkg(), category='Health & Mind'))  # a sponsor left over in a package is removed, too
            self.assertNotIn('sponsor', stale)
            sponsored = self.pkg(category='Space')
            health = self.pkg(category='Health & Mind')
        d = main.design
        foot = (d.W // 2, d.H_POST - d.FOOT - 20, d.W, d.H_POST - d.FOOT + 20)
        with tempfile.TemporaryDirectory() as t:
            with main.Image.open(d.carousel(health, Path(t) / 'h')[-1]) as a, main.Image.open(d.carousel(dict(health, funnel=None), Path(t) / 'n')[-1]) as b, \
                 main.Image.open(d.carousel(sponsored, Path(t) / 's')[-1]) as c:
                self.assertEqual(a.crop(foot).tobytes(), b.crop(foot).tobytes())      # nothing in the health story's footer...
                self.assertNotEqual(c.crop(foot).tobytes(), b.crop(foot).tobytes())   # ...where a sponsored story shows "PRESENTED BY"

    def test_sponsor_cannot_reach_the_writer_or_the_fact_check(self):
        seen = []
        def fake_ai(prompt, data, small=None, images=None): seen.append(prompt + json.dumps(data) + json.dumps(small)); return {'skip': True}
        with patch.dict(os.environ, {**BASE_ENV, **self.SPONSOR, 'NEWSLETTER_URL': 'https://news.example/join'}), patch.object(main, 'ai', side_effect=fake_ai), self.assertRaises(ValueError):
            main.editorial([], [{'url': 'https://a.example/1', 'text': 'x — y'}, {'url': 'https://b.example/2', 'text': 'x — y'}], [])
        self.assertTrue(seen); self.assertFalse(any(w in s for s in seen for w in ('Acme', 'acme.example', 'Lab kits', 'news.example')))
        charter = (Path(main.__file__).parent / 'editorial.md').read_text(encoding='utf-8'); self.assertNotIn('ponsor', charter)

    def test_paid_partnership_label_is_sent_and_a_refusal_never_blocks_the_post(self):
        ig = FakeIG()
        with patch.dict(os.environ, BASE_ENV), patch.object(main, 'ig', ig): main.create_container(['https://media.example/r.mp4'], 'reel', 'Cap', {'is_paid_partnership': 'true'})
        self.assertEqual(ig.containers['c1']['is_paid_partnership'], 'true')
        real = FakeIG(); seen = []
        def refuse(method, path, params):
            seen.append(dict(params))
            if params.get('is_paid_partnership'): raise main.IGError('Instagram HTTP 400 (code 100: not eligible)', 100, 400)
            return real(method, path, params)
        with patch.dict(os.environ, BASE_ENV), patch.object(main, 'ig', refuse), patch.object(main.review, 'notify') as note:
            cid = main.create_container(['https://media.example/1.jpg', 'https://media.example/2.jpg'], 'carousel', 'Cap', {'is_paid_partnership': 'true'})
        self.assertEqual(real.containers[cid]['media_type'], 'CAROUSEL'); self.assertNotIn('is_paid_partnership', real.containers[cid])
        note.assert_called_once(); self.assertIn('Paid partnership', note.call_args[0][0])
        self.assertFalse(any(x.get('is_paid_partnership') for x in seen if x.get('is_carousel_item')))  # the label belongs to the post, not its slides
        self.assertEqual(sum(1 for x in seen if x.get('is_carousel_item')), 2)  # the slides are not uploaded again for the retry
        class Processing(FakeIG):  # accepted at first, then the labelled container fails while Instagram processes it
            def __call__(self, method, path, params):
                if method == 'GET' and self.containers.get(path, {}).get('is_paid_partnership'): return {'status_code': 'ERROR'}
                return super().__call__(method, path, params)
        ig = Processing()
        with patch.dict(os.environ, BASE_ENV), patch.object(main, 'ig', ig), patch.object(main.review, 'notify') as note:
            cid = main.create_container(['https://media.example/r.mp4'], 'reel', 'Cap', {'is_paid_partnership': 'true'})
        self.assertNotIn('is_paid_partnership', ig.containers[cid]); note.assert_called_once()


class MediaKitTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(); self.st = store.SQLiteStore(Path(self.dir.name) / 's.sqlite3')
        self.env = patch.dict(os.environ, {**BASE_ENV, 'QUIET_HOURS': 'off', 'MEDIA_KIT_DAYS': '', 'TELEGRAM_BOT_TOKEN': '123:' + 'A' * 35, 'TELEGRAM_ADMIN_CHAT_ID': '42'}); self.env.start()
        self.note = patch.object(main.review, 'notify'); self.sent = self.note.start()
        today = main.now().date(); day = lambda n: (today - main.dt.timedelta(days=n)).isoformat()
        for n, (reel, car) in enumerate([(4000, 900), (2000, 700)], 1):
            self.st.claim(day(n), 'r', 60, 2)
            self.st.update_job(day(n), 'r', status='published', topic=f'Story {n}', format='both', package={'category': 'Space'})
            self.st.upsert_analytics(f'1{n}', day(n), {'likes': 0, 'comments': 0, 'reach': reel, 'views': reel * 3, 'saved': 40, 'shares': 80, 'reposts': 0, 'format': 'reel'})
            self.st.upsert_analytics(f'2{n}', day(n), {'likes': 0, 'comments': 0, 'reach': car, 'views': car * 2, 'saved': 30, 'shares': 10, 'reposts': 0, 'format': 'carousel'})
    def tearDown(self): self.note.stop(); self.env.stop(); self.st.close(); self.dir.cleanup()
    def ig(self, deny=()):
        calls = []
        def fake(method, path, params):
            calls.append((path, dict(params))); metric = params.get('metric', '')
            if any(d in path for d in deny): raise main.IGError('Instagram HTTP 400 (code 10: Application does not have permission for this action)', 10, 400)
            if path == '123': return {'id': '123', 'username': 'the.beyond.known', 'followers_count': 1500, 'media_count': 40}
            if 'follower_demographics' in metric:
                data = {'country': [('IN', 600), ('US', 300), ('GB', 100)], 'age': [('18-24', 500), ('25-34', 500)], 'gender': [('M', 700), ('F', 300)]}[params['breakdown']]
                return {'data': [{'name': 'follower_demographics', 'total_value': {'breakdowns': [{'dimension_keys': [params['breakdown']], 'results': [{'dimension_values': [k], 'value': v} for k, v in data]}]}}]}
            if path == '123/insights': return {'data': [{'name': 'reach', 'total_value': {'value': 45000}}, {'name': 'views', 'total_value': {'value': 120000}}]}
            if params.get('fields') == 'permalink': return {'permalink': f'https://www.instagram.com/p/{path}/'}
            return {}
        fake.calls = calls; return fake

    def test_kit_has_what_a_sponsor_asks_for_and_is_saved_and_sent(self):
        fake = self.ig()
        with patch.object(main, 'ig', fake): kit = main.media_kit(self.st)
        self.assertEqual(kit['profile'], {'username': 'the.beyond.known', 'followers_count': 1500, 'media_count': 40})
        self.assertEqual(kit['totals'], {'reach': 45000, 'views': 120000})
        self.assertEqual(kit['posts']['by_format'], {
            'carousel': {'posts': 2, 'posts_with_reach': 2, 'posts_missing_core_metrics': 0, 'avg_reach': 800, 'avg_views': 1600, 'avg_reposts': 0.0, 'avg_follows': None,
                         'avg_profile_visits': None, 'avg_profile_activity_api_value': None, 'follows_per_reach_pct': None,
                         'profile_visits_per_reach_pct': None, 'follows_per_profile_visit_pct': None},
            'reel': {'posts': 2, 'posts_with_reach': 2, 'posts_missing_core_metrics': 0, 'avg_reach': 3000, 'avg_views': 9000, 'avg_reposts': 0.0,
                     'avg_watch_time_api_value': None, 'avg_first_3s_skip_rate_pct': None}})
        self.assertEqual(kit['posts']['saves_shares_rate_pct'], round(100 * 320 / 7600, 2))
        self.assertEqual([(t['topic'], t['format'], t['url']) for t in kit['posts']['top_posts']][0], ('Story 2', 'reel', 'https://www.instagram.com/p/12/'))
        self.assertEqual(kit['audience'], {'country': {'IN': 60.0, 'US': 30.0, 'GB': 10.0}, 'age': {'18-24': 50.0, '25-34': 50.0}, 'gender': {'M': 70.0, 'F': 30.0}})
        self.assertEqual(kit['unavailable'], {})
        totals = next(p for path, p in fake.calls if path == '123/insights' and 'reach' in p.get('metric', ''))
        self.assertEqual((totals['period'], totals['metric_type'], totals['until'] - totals['since']), ('day', 'total_value', 30 * 86400))
        demo = next(p for path, p in fake.calls if 'follower_demographics' in p.get('metric', ''))
        self.assertEqual((demo['period'], demo['metric_type'], demo['breakdown']), ('lifetime', 'total_value', 'country'))
        self.assertEqual(json.loads(self.st.get_setting('media_kit')['value']), kit)  # kept in the store for reuse
        text = self.sent.call_args[0][0]
        for want in ('Followers: 1,500', 'Reach: 45,000', 'views: 120,000', 'Average reel: reach 3,000', 'Average carousel: reach 800', 'Saves + shares + reposts: 4.21% of reach', 'Story 1', 'IN 60.0%', '18-24 50.0%', 'M 70.0%'):
            self.assertIn(want, text)
        self.assertNotIn('Not available', text); self.assertLessEqual(len(text), 4096)

    def test_kit_degrades_section_by_section(self):
        with patch.object(main, 'ig', self.ig(deny=('insights',))): kit = main.media_kit(self.st)  # no insights permission
        self.assertEqual(sorted(kit['unavailable']), ['audience', 'totals']); self.assertIn('profile', kit); self.assertEqual(kit['posts']['posts'], 4)
        text = self.sent.call_args[0][0]; self.assertIn('Followers: 1,500', text); self.assertIn('- totals: the token needs the instagram_business_manage_insights permission', text); self.assertIn('Average reel', text)
        window = self.ig(); odd = lambda m, path, params: (_ for _ in ()).throw(main.IGError('Instagram HTTP 400 (code 100: There cannot be more than 30 days between since and until)', 100, 400)) if 'since' in params else window(m, path, params)
        with patch.object(main, 'ig', odd): kit = main.media_kit(self.st)  # any other refusal is reported as what it is, not as a missing permission
        self.assertIn('30 days', kit['unavailable']['totals']); self.assertNotIn('permission', kit['unavailable']['totals']); self.assertIn('audience', kit)
        with patch.object(main, 'ig', side_effect=RuntimeError('Instagram HTTP 500')): kit = main.media_kit(self.st)  # Instagram down: our own numbers remain
        self.assertEqual(sorted(kit['unavailable']), ['audience', 'profile', 'totals']); self.assertEqual(kit['posts']['top_posts'][0]['url'], '')
        self.assertEqual(json.loads(self.st.get_setting('media_kit')['value'])['unavailable'], kit['unavailable'])
        class Broken:
            def post_performance(self, day): raise RuntimeError('db down')
            def set_setting(self, k, v): self.saved = v
        with patch.object(main, 'ig', side_effect=RuntimeError('Instagram HTTP 500')): kit = main.media_kit(Broken())  # nothing at all: still no exception
        self.assertEqual(sorted(kit['unavailable']), ['audience', 'posts', 'profile', 'totals']); self.assertIn('Not available', self.sent.call_args[0][0])
        small = self.ig(); few = lambda m, path, params: {'data': []} if 'follower_demographics' in params.get('metric', '') else small(m, path, params)
        with patch.object(main, 'ig', few): kit = main.media_kit(self.st)  # under 100 followers Meta returns no audience
        self.assertIn('100+ followers', kit['unavailable']['audience']); self.assertIn('totals', kit)

    def test_kit_runs_once_a_week_and_never_fails_a_run(self):
        with patch.object(main, 'media_kit') as kit:
            main.weekly_media_kit(self.st); self.assertEqual(kit.call_count, 1)  # never made: make it
            self.st.set_setting('media_kit', json.dumps({'generated_at': (store.utcnow() - main.dt.timedelta(days=6)).isoformat()}))
            main.weekly_media_kit(self.st); self.assertEqual(kit.call_count, 1)
            self.st.set_setting('media_kit', json.dumps({'generated_at': (store.utcnow() - main.dt.timedelta(days=7, minutes=1)).isoformat()}))
            main.weekly_media_kit(self.st); self.assertEqual(kit.call_count, 2)
            with patch.dict(os.environ, {'MEDIA_KIT_DAYS': '0'}): main.weekly_media_kit(self.st)
            with patch.object(main, 'quiet_hours', return_value=True): main.weekly_media_kit(self.st)  # no Telegram message at night
            with patch.dict(os.environ, {'IG_ACCESS_TOKEN': ''}): main.weekly_media_kit(self.st)
            self.assertEqual(kit.call_count, 2)
            kit.side_effect = RuntimeError('boom'); main.weekly_media_kit(self.st)  # logged, not raised
            self.assertEqual(kit.call_count, 3)
        self.st.set_setting('media_kit', 'not json')
        with patch.object(main, 'media_kit') as kit: main.weekly_media_kit(self.st)  # a damaged setting is skipped, not fatal

    def test_workflow_passes_the_new_settings_and_modes(self):
        listed = (Path(main.__file__).parent / '.github/workflows/daily.yml').read_text(encoding='utf-8'); example = (Path(main.__file__).parent / '.env.example').read_text(encoding='utf-8').replace('\r', '')
        for var in ('POST_GAP_MINUTES', 'IG_STORIES', 'IG_DAILY_STORY_LIMIT', 'IG_SEED_COMMENT', 'IG_TRIAL_REELS', 'FUNNEL', 'NEWSLETTER_URL', 'SPONSOR_NAME', 'SPONSOR_URL', 'SPONSOR_LINE', 'SPONSOR_PAID_LABEL', 'MEDIA_KIT_DAYS'):
            self.assertIn(f'{var}: ${{{{ vars.{var} }}}}', listed, var); self.assertIn(f'\n{var}=', example, var)
        self.assertIn('media-kit) python main.py media-kit ;;', listed); self.assertIn('draft-test, media-kit, story-backfill]', listed); self.assertIn('options: [auto, both, carousel, reel]', listed)
        self.assertIn('\nCONTENT_FORMAT=both', example); self.assertIn('\nIG_DAILY_PUBLISH_LIMIT=2', example)


if __name__ == '__main__': unittest.main()
