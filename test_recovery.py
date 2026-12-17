"""Offline regression tests for the scheduled draft provider chain."""
import json
import os
import unittest
from unittest.mock import Mock, patch

os.environ['BK_NO_DOTENV']='1'
import main


class AlternateStoryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,MIN_BRAND_FIT='80'))
        self.enterContext(patch.dict(main.RUN,deadline=None))
        self.evidence=[{'url':f'https://{n}.example/article','text':title} for n,title in enumerate([
            'Router firmware patches released','New router firmware patches',
            'Bees master tiny puzzles','Insects solve puzzles in a lab'])]
        self.low=dict(topic='Router firmware patches',brand_fit=78,evidence_ids=[0,1])
        self.good=dict(topic='Bees master puzzles',brand_fit=90,evidence_ids=[0,1],category='Biology',
                       caption='Bees solved a puzzle.',hashtags=['#Bees'],
                       brief=['How it works: A.','The key number: B.','Still unknown: C.'],
                       slides=[dict(heading='Heading',body='Body text')]*5)

    def test_replacement_uses_fresh_ids_and_must_pass_fact_check(self):
        with patch.object(main,'ai',side_effect=[self.low,self.good,{'approved':True}]) as ai:
            draft=main.editorial([],self.evidence,[])
        self.assertEqual(draft['topic'],self.good['topic'])
        second=ai.call_args_list[1].kwargs['small']
        self.assertEqual(second['recent_topics'][0],self.low['topic'])
        self.assertEqual([e['id'] for e in second['evidence']],[0,1])
        self.assertEqual(ai.call_args.args[0],main.FACT_CHECK)
        self.assertEqual(ai.call_args.args[1]['evidence'],self.evidence[2:])

    def test_component_total_triggers_alternate_and_cannot_rescue_a_low_rating(self):
        low=dict(self.low,brand_fit=93,fit_scores=dict(relevance=20,impact=10,evidence=20,clarity=15,novelty=13))
        with patch.object(main,'ai',side_effect=[low,self.good,{'approved':True}]) as ai:
            draft=main.editorial([],self.evidence,[])
        self.assertEqual(draft['topic'],self.good['topic'])
        self.assertEqual(ai.call_args.args[0],main.FACT_CHECK)
        self.assertEqual(main.assess_fit(dict(self.low,fit_scores=dict.fromkeys(main.FIT_FIELDS,20)))['brand_fit'],78)

    def test_invalid_breakdown_is_rejected_and_legacy_scores_are_preserved(self):
        for bad in [True,21,-1,'15',None]:
            scores=dict.fromkeys(main.FIT_FIELDS,19)
            scores['impact']=bad
            with self.assertRaisesRegex(ValueError,'Editorial skip'):
                main.assess_fit(dict(self.good,fit_scores=scores))
        self.assertEqual(main.assess_fit(self.low),self.low)
        self.assertEqual(main.assess_fit(dict(fit_scores=dict.fromkeys(main.FIT_FIELDS,16)))['brand_fit'],80)

    def test_rewrite_cannot_increase_rating(self):
        with patch.object(main,'ai',side_effect=[dict(self.good,slides=[]),dict(self.good,brand_fit=99),{'approved':True}]):
            draft=main.editorial([],self.evidence,[])
        self.assertEqual(draft['brand_fit'],90)

    def test_writer_must_supply_a_breakdown_and_fact_check_still_runs_at_80(self):
        scored=dict(self.good,fit_scores=dict.fromkeys(main.FIT_FIELDS,16))
        del scored['brand_fit']
        with (patch.dict(os.environ,AI_PROVIDER='gemini',GEMINI_API_KEY='test'),
              patch.dict(main.RUN,gemini_down=False),
              patch.object(main,'ai_call',side_effect=[self.low,scored,{'approved':True}]) as call):
            with self.assertRaisesRegex(ValueError,'omitted brand fit breakdown'):
                main.editorial([],self.evidence,[])
            result=main.editorial([],self.evidence,[])
        self.assertEqual(result['brand_fit'],80)
        self.assertEqual(call.call_args.args[1],main.FACT_CHECK)
        self.assertNotIn('brand_fit (integer',call.call_args_list[1].args[1])

    def test_late_partner_reaches_groq_and_full_fact_check_on_retry(self):
        filler=[dict(url=f'https://feed.example/{i}',text=f'Bulletin{i}') for i in range(45)]
        a=dict(url='https://a.example/1',text='Bees master puzzles — Bumblebees learned to move colored blocks. '+'a'*550)
        b=dict(url='https://b.example/2',text='How bees solve puzzles — Insects copied a trained partner. '+'b'*550)
        reports=self.evidence[:2]+filler+[a,b]
        with patch.dict(os.environ,GEMINI_API_KEY='test',AI_PROVIDER='gemini'), \
             patch.object(main,'ai',side_effect=[self.low,self.good,{'approved':True}]) as ai:
            draft=main.editorial([],reports,[])
        second=ai.call_args_list[1]
        compact=main.groq_draft(second.kwargs['small'])['evidence']
        self.assertEqual([e['source'] for e in compact[:2]],['a.example','b.example'])
        self.assertEqual([e['id'] for e in compact[:2]],[0,1])
        self.assertEqual(len(compact),10)
        self.assertEqual(draft['sources'],[a,b])
        self.assertEqual(ai.call_args.args[1]['evidence'],[a,b])

    def test_pairing_rejects_same_site_copies_stale_and_generic_matches(self):
        filler=[dict(url=f'https://feed.example/{i}',text=f'Bulletin{i}') for i in range(11)]
        a=dict(url='https://a.example/1',text='Lunar rover explores crater — A new vehicle landed near the southern rim.',date='2026-12-16')
        for b in [dict(a,url='https://a.example/2',text='Lunar rover explores crater'),
                  dict(a,url='https://b.example/2'),
                  dict(a,url='https://b.example/2',text='Lunar rover explores crater',date='2026-12-01')]:
            self.assertEqual(main.pair_reports(filler+[a,b]),filler+[a,b])
        generic=[dict(url=f'https://{i}.example/',text='Space telescope discovery') for i in range(2)]
        self.assertEqual(main.pair_reports(filler+generic),filler+generic)

    def test_intro_can_link_headlines_and_distinct_stories_share_the_window(self):
        reports=[dict(url=f'https://{i}.example/',text='Lunar rover explores crater') for i in range(12)]
        pair=[dict(url='https://a.example/',text='Bees learn tricks — Colored blocks reveal insect learning'),
              dict(url='https://b.example/',text='Teaching bees — Researchers moved colored blocks in a lab')]
        ranked=main.pair_reports(reports+pair)
        self.assertEqual(ranked[:4],reports[:2]+pair)
        self.assertCountEqual(ranked,reports+pair)

    def test_retry_prefers_a_different_subject_if_matches_are_equally_strong(self):
        titles=['Moon rocket landing','Orbital sample returns','Quantum sensor milestone']
        reports=[dict(url=f'https://site{i}.example/{j}',text=title+' — '+body)
                 for j,title in enumerate(titles)
                 for i,body in enumerate(['Reporting by one team','Separate analysis by another'])]
        reports.extend(dict(url=f'https://feed.example/{i}',text=f'Bulletin{i}') for i in range(6))
        ranked=main.pair_reports(reports)
        self.assertEqual(ranked[:4],reports[:2]+reports[4:6])
        retry=main.pair_reports(reports,excluded_topic='A different moon mission')
        self.assertEqual(retry[:2],reports[4:6])
        self.assertCountEqual(retry,reports)

    def test_substantial_excerpts_beat_equal_headline_only_matches(self):
        reports=[dict(url=f'https://{i}.example/',text='Lunar rover mission') for i in range(10)]
        detailed=[dict(url=f'https://other{i}.example/',text='Pollinators navigate flowers — '+word*22)
                  for i,word in enumerate(['garden ','meadow '])]
        self.assertEqual(main.pair_reports(reports+detailed)[:2],detailed)

    def test_retry_is_bounded_and_cannot_rescore_the_same_topic(self):
        for result in [dict(self.good,brand_fit=79),dict(self.good,topic=self.low['topic']),
                       main.QuotaExceeded('cap'),RuntimeError('All AI providers failed')]:
            with self.subTest(result=result),patch.object(main,'ai',side_effect=[self.low,result]) as ai:
                with self.assertRaisesRegex(ValueError,'Brand fit below threshold'):
                    main.editorial([],self.evidence,[])
                self.assertEqual(ai.call_count,2)

    def test_no_retry_without_time_or_sources_or_after_explicit_skip(self):
        for n,seconds,response in [(3,300,self.low),(4,60,self.low),(4,300,dict(self.low,skip=True))]:
            with patch.object(main,'time_left',return_value=seconds),patch.object(main,'ai',return_value=response) as ai:
                with self.assertRaisesRegex(ValueError,'Brand fit below threshold|Editorial skip'):
                    main.editorial([],self.evidence[:n],[])
                ai.assert_called_once()


def reply(value):
    response=Mock(ok=True,status_code=200)
    response.json.return_value={'choices':[{'message':{'content':json.dumps(value)}}]}
    return response


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        env=dict(AI_PROVIDER='auto',GEMINI_API_KEY='test',GEMINI_MODEL='one,two,three',
                 GEMINI_TIMEOUT_SECONDS='',AI_BASE_URL='https://api.groq.com/openai/v1',
                 AI_MODEL='openai/gpt-oss-120b',AI_API_KEY='test')
        self.enterContext(patch.dict(os.environ,env))
        self.enterContext(patch.dict(main.RUN,store=None,deadline=None,gemini_down=False,gemini_demoted=False,groq_cooldowns={}))

    def test_fact_check_respects_retry_after_then_primary_recovers(self):
        busy=Mock(ok=False,status_code=429,headers={'retry-after':'90'})
        responses=[busy,reply({'draft':True}),reply({'approved':True}),reply({'ok':True})]
        with patch.dict(main.RUN,gemini_down=True),patch.object(main.time,'monotonic',return_value=10) as clock, \
             patch.object(main.requests,'post',side_effect=responses) as post,patch.object(main.time,'sleep') as sleep:
            main.ai('draft',{})
            self.assertTrue(main.ai(main.FACT_CHECK,{'draft':{},'evidence':[]})['approved'])
            clock.return_value=101
            main.ai('next',{})
        models=[c.kwargs['json']['model'] for c in post.call_args_list]
        self.assertEqual(models,['openai/gpt-oss-120b','qwen/qwen3.8-27b','qwen/qwen3.8-27b','openai/gpt-oss-120b'])
        sleep.assert_not_called()

    def test_when_both_groq_models_throttle_try_gemini_without_sleep(self):
        busy=Mock(ok=False,status_code=429,headers={'retry-after':'50'})
        good=Mock(ok=True)
        good.json.return_value={'candidates':[{'content':{'parts':[{'text':'{"ok":true}'}]}}]}
        with patch.dict(main.RUN,gemini_demoted=True),patch.object(main.time,'sleep') as sleep, \
             patch.object(main.requests,'post',side_effect=[busy,busy,good]) as post:
            self.assertTrue(main.ai('draft',{})['ok'])
        self.assertIn('generativelanguage',post.call_args.args[0])
        sleep.assert_not_called()

    def test_timeout_then_throttle_then_qwen(self):
        busy=Mock(ok=False,status_code=429)
        with patch.object(main.requests,'post',side_effect=[main.requests.ReadTimeout(),busy,reply({'ok':True})]) as post:
            self.assertTrue(main.ai('draft',{})['ok'])
        first,second,third=post.call_args_list
        self.assertEqual(first.kwargs['timeout'],40)
        self.assertEqual(second.kwargs['json']['model'],'openai/gpt-oss-120b')
        self.assertEqual(third.kwargs['json']['reasoning_effort'],'none')
        self.assertEqual(third.kwargs['json']['model'],'qwen/qwen3.8-27b')
        self.assertTrue(main.RUN['gemini_down'])

    def test_malformed_gemini_is_skipped_for_fact_check(self):
        invalid=Mock(ok=True)
        invalid.json.return_value={}
        with patch.object(main.requests,'post',side_effect=[invalid,reply({'ok':1}),reply({'approved':True})]) as post:
            main.ai('draft',{})
            evidence=[{'text':'important detail '*60}]
            main.ai(main.FACT_CHECK,{'draft':{},'evidence':evidence})
        last=post.call_args.kwargs['json']['messages']
        self.assertIn(main.FACT_CHECK,last[0]['content'])
        self.assertNotIn(main.FIT_PROMPT,last[0]['content'])
        self.assertEqual(json.loads(last[1]['content'])['evidence'],evidence)

    def test_gemini_draft_uses_the_same_rubric(self):
        response=Mock(ok=True)
        response.json.return_value={'candidates':[{'content':{'parts':[{'text':'{"skip":true}'}]}}]}
        with patch.object(main.requests,'post',return_value=response) as post:
            main.ai('draft',dict(primary='news',evidence=[]))
        instructions=post.call_args.kwargs['json']['systemInstruction']['parts'][0]['text']
        self.assertIn(main.FIT_PROMPT,instructions)

    def test_short_request_keeps_late_second_source_and_ids(self):
        data=dict(primary='news',evidence=[dict(id=i,source='b' if i==16 else 'a',text='x'*1200)
                                          for i in range(20)],telegram=[dict(text='y'*1000)]*10)
        with patch.dict(main.RUN,gemini_demoted=True),patch.object(main.requests,'post',return_value=reply({'skip':True})) as post:
            self.assertTrue(main.ai('large prompt',data)['skip'])
        messages=post.call_args.kwargs['json']['messages']
        self.assertIn(main.FIT_PROMPT,messages[0]['content'])
        self.assertLess(len(json.dumps(messages)),12000)
        self.assertEqual([e['id'] for e in json.loads(messages[1]['content'])['evidence']],list(range(9))+[16])
        self.assertEqual(post.call_count,1)

    def test_writer_gets_extra_context_without_increasing_the_evidence_budget(self):
        long='Observations '*35+'Only preliminary results. '+'Follow-up needed. '*60
        items=[dict(url=f'https://{i}.example/news',text=long if i%2 else 'Short report') for i in range(10)]
        original=[e.copy() for e in items]
        for provider in ['auto','openai']:
            with patch.dict(os.environ,AI_PROVIDER=provider,AI_EXCERPT_CHARS=''), \
                 patch.dict(main.RUN,gemini_demoted=True),patch.object(main.requests,'post',return_value=reply({'skip':True})) as post:
                with self.assertRaisesRegex(ValueError,'Editorial skip'): main.editorial([],items,[])
            reports=json.loads(post.call_args.kwargs['json']['messages'][1]['content'])['evidence']
            self.assertEqual([e['id'] for e in reports],list(range(10)))
            self.assertLessEqual(sum(len(e['text']) for e in reports),4000)
            self.assertEqual(reports[0]['text'],'Short report')
            self.assertIn('Only preliminary results.',reports[1]['text'])
            self.assertTrue(reports[1]['text'].endswith('…'))
            self.assertEqual(items,original)

    def test_custom_excerpt_limit_still_applies(self):
        items=[dict(url=f'https://{i}.example/news',text='report '*100) for i in range(2)]
        with patch.dict(os.environ,AI_EXCERPT_CHARS='160'),patch.dict(main.RUN,gemini_demoted=True), \
             patch.object(main.requests,'post',return_value=reply({'skip':True})) as post:
            with self.assertRaisesRegex(ValueError,'Editorial skip'): main.editorial([],items,[])
        reports=json.loads(post.call_args.kwargs['json']['messages'][1]['content'])['evidence']
        self.assertEqual([len(e['text']) for e in reports],[160,160])

    def test_pinned_model_does_not_switch(self):
        with patch.dict(os.environ,AI_PROVIDER='openai'),patch.object(main.requests,'post',side_effect=main.requests.ReadTimeout()) as post:
            with self.assertRaisesRegex(RuntimeError,'All AI providers failed'): main.ai('draft',{})
            self.assertEqual(post.call_count,1)
