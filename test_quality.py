"""Offline checks for post-age comparisons, opening footage and the admin digest."""
import datetime as dt
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ['BK_NO_DOTENV'] = '1'
import main
import quality
import store


FULL = dict(reach=500, shares=5, saved=7, likes=3, comments=0, reposts=0, reels_skip_rate=18)


class QualityTests(unittest.TestCase):
    def test_export_checks_streams_timing_and_decoded_signal(self):
        import json
        video = dict(codec_type='video',width=1080,height=1920,duration='12')
        audio = dict(codec_type='audio',duration='12')
        def inspect(streams, log='max_volume: -1.7 dB', code=0):
            with patch.object(quality.subprocess,'run',side_effect=[
                    Mock(stdout=json.dumps({'streams':streams})),Mock(returncode=code,stderr=log)]):
                return quality.inspect_reel('export.mp4',12)
        self.assertEqual(inspect([video,audio]),{'seconds':12,'peak_db':-1.7})
        for streams in ([video],[dict(video,width=720),audio],[video,dict(audio,duration='11.5')]):
            with self.assertRaises(ValueError): inspect(streams)
        for signal in ('max_volume: -91 dB','max_volume: -2 dB black_start:1.2',''):
            with self.assertRaises(ValueError): inspect([video,audio],signal)
        with self.assertRaisesRegex(ValueError,'decode'): inspect([video,audio],code=1)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.st = store.SQLiteStore(Path(folder.name) / 'quality.sqlite3')
        self.addCleanup(self.st.close)
        self.today = main.now().date()
        self.day = (self.today - dt.timedelta(days=2)).isoformat()

    def publish(self):
        self.st.claim(self.day, 'run', 60, 3)
        pkg = dict(review={'approved':True}, voice={'engine':'gemini'}, clips=[{'query':'moon'}],
                   experiment_start=self.day, hook_style='number',
                   posts={'reel':{'media':'11','at':(store.utcnow()-dt.timedelta(hours=31)).isoformat()},
                          'carousel':{'media':'12','at':(store.utcnow()-dt.timedelta(hours=12)).isoformat()}})
        self.st.update_job(self.day, 'run', status='published', package=pkg, format='both')

    def test_age_is_relative_to_each_publication_and_partial_refresh_preserves_complete(self):
        self.publish()
        with patch.object(main,'ig_configured',return_value=True), patch.object(main,'ig',return_value={}), \
             patch.object(main,'insights',side_effect=[FULL,FULL,{'reach':999},FULL]):
            main.collect_analytics(self.st)
            main.collect_analytics(self.st)
        rows = self.st.analytics_since(self.day)
        self.assertEqual(rows['11']['reach'],500)
        self.assertEqual(rows['11']['_last_partial']['reach'],999)
        self.assertEqual(rows['11']['_snapshots']['24h']['shares'],5)
        self.assertEqual(rows['12']['_snapshots'],{})

    def test_windows_exclude_early_and_late_samples_and_keep_first_complete(self):
        published = store.utcnow()
        previous = {}
        for h in (23,24,35,48,167,168,171,192):
            row = dict(FULL,reach=h) if h != 24 else {'reach':24}
            previous = quality.observation(previous,row,published,published+dt.timedelta(hours=h),main.scoreable_metrics)
        self.assertEqual({k:v['reach'] for k,v in previous['_snapshots'].items()},{'24h':35,'7d':168})
        self.assertNotIn('_snapshots',previous['_snapshots']['7d'])
        self.assertEqual(previous['reach'],192)

    def test_admin_summary_once_and_only_when_awake(self):
        self.publish()
        self.st.upsert_analytics('11',self.day,dict(FULL,_snapshots={'24h':FULL}))
        with patch.dict(os.environ,QUALITY_REPORT='on',HOOK_EXPERIMENT_START=self.day), \
             patch.object(main.review,'configured',return_value=True),patch.object(main.review,'notify') as send, \
             patch.object(main,'quiet_hours',side_effect=[True,False,False]):
            main.weekly_quality(self.st)
            send.assert_not_called()
            main.weekly_quality(self.st)
            main.weekly_quality(self.st)
            send.assert_called_once()
        text = send.call_args.args[0]
        for s in ('1 checked','6 without a draft','1 narrated','1 moving','1/7 days','10.00 (n=1)','number · 24h','1/14 live'):
            self.assertIn(s,text)
        self.assertNotIn('gemini',text)
        self.assertLess(len(text),4096)

    def test_experiment_counts_only_live_reels_and_stops_at_fourteen(self):
        self.publish()
        jobs = self.st.quality_jobs(self.day)
        self.assertEqual(quality.assignment([],self.day),'number')
        self.assertEqual(quality.assignment(jobs,self.day),'consequence')
        self.assertEqual(quality.assignment([{'package':{'experiment_start':self.day}}],self.day),'number')
        self.assertIsNone(quality.assignment(jobs*14,self.day))
        self.assertIsNone(quality.rate({'reach':0,'shares':4},'shares'))
        self.assertIsNone(quality.rate({'reach':100},'shares'))

    def test_hook_match_keeps_later_shot_cues(self):
        clips = [{'title':'stars', '_shot':[0,3]}, {'title':'lunar crater', '_shot':[2]}]
        order = main.footage.opening_order(clips,'A new lunar crater',['moon'])
        self.assertEqual([c['_shot'] for c in order],[[0,2],[3]])
        self.assertEqual(order[0]['title'],'lunar crater')
        self.assertEqual(main.footage.opening_order(clips,'unexpected result',[]),clips)

    def test_cloud_checkout_includes_quality_module(self):
        workflow = (main.ROOT/'.github/workflows/daily.yml').read_text(encoding='utf-8')
        self.assertIn('            quality.py',workflow)
        for name in ('QUALITY_REPORT','HOOK_EXPERIMENT_START','MAX_ATTEMPTS_PER_DAY','GEMINI_TIMEOUT_SECONDS'):
            self.assertIn('vars.'+name,workflow)


class FeedbackTests(unittest.TestCase):
    def rows(self, samples, fmt='reel'):
        return [dict(day=str(i), topic=str(i), category='Space', hook=f'Hook {i}',
                     metrics=dict(FULL, format=fmt, shares=500-i, _snapshots=sample))
                for i, sample in enumerate(samples)]

    def feedback(self, rows):
        st = Mock(spec=store.SQLiteStore)
        st.post_performance.return_value = rows
        return main.performance(st)

    def test_age_matched_results_ignore_newer_totals_and_partial_windows(self):
        rows = self.rows([{'24h':dict(FULL, shares=i)} for i in range(3)]+[{}])
        result = self.feedback(rows)
        self.assertEqual(result['observation_window'],'24h')
        self.assertEqual(result['analytics_coverage_pct'],75)
        self.assertEqual(result['top_posts'][0]['topic'],'2')
        self.assertEqual(result['creative_guidance']['reel']['top_share_examples'][0]['hook'],'Hook 2')
        self.assertIsNone(self.feedback(rows[:2]+self.rows([{'7d':FULL}])))

    def test_partial_data_can_inform_copy_but_cannot_rank_topics(self):
        for fmt,metric,key in [('reel','shares','top_share_examples'),('carousel','saved','top_save_examples')]:
            rows = self.rows([{'7d':{'reach':200,metric:i}} for i in range(3)],fmt)
            result = self.feedback(rows)
            self.assertNotIn('niches',result)
            self.assertEqual(result['observation_window'],'7d')
            self.assertEqual(result['creative_guidance'][fmt][key][0]['hook'],'Hook 2')

    def test_skip_ranking_needs_three_valid_readings_and_variation(self):
        def skips(values):
            return self.feedback(self.rows([{'24h':dict(reach=50,reels_skip_rate=v)} for v in values]))
        self.assertIsNone(skips([10,10,10]))
        self.assertIsNone(skips([0,10,True,-1,101,None,float('nan')]))
        result = skips([30,0,10])['creative_guidance']['reel']
        self.assertEqual(result['lowest_skip_examples'][0]['hook'],'Hook 1')

    def test_breakdown_uses_only_live_reels_and_real_durations(self):
        today = dt.date(2026,12,16)
        jobs = [dict(day=(today-dt.timedelta(days=i+8)).isoformat(),
                     package=dict(clips=[{}],reel_seconds=sec),mid=str(i))
                for i,sec in enumerate([15,20,24.9,25,None])]
        analytics = {j['mid']:dict(_snapshots={'24h':FULL}) for j in jobs}
        jobs[-1]['mid']=None
        text = '\n'.join(quality.production_breakdown(jobs,analytics,today,lambda j:{'reel':{'media':j['mid']}}))
        self.assertIn('4/4',text)
        self.assertIn('Footage · shares/1k 10.00 (n=4)',text)
        self.assertIn('15–24s · shares/1k 10.00 (n=3)',text)
        self.assertNotIn('25s+',text)
