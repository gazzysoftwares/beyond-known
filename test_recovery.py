"""Offline regression tests for the scheduled draft provider chain."""
import json
import os
import unittest
from unittest.mock import Mock, patch

os.environ['BK_NO_DOTENV']='1'
import main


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
        self.assertEqual(json.loads(last[1]['content'])['evidence'],evidence)

    def test_short_request_keeps_late_second_source_and_ids(self):
        data=dict(primary='news',evidence=[dict(id=i,source='b' if i==16 else 'a',text='x'*1200)
                                          for i in range(20)],telegram=[dict(text='y'*1000)]*10)
        with patch.dict(main.RUN,gemini_demoted=True),patch.object(main.requests,'post',return_value=reply({'skip':True})) as post:
            self.assertTrue(main.ai('large prompt',data)['skip'])
        messages=post.call_args.kwargs['json']['messages']
        self.assertLess(len(json.dumps(messages)),12000)
        self.assertEqual([e['id'] for e in json.loads(messages[1]['content'])['evidence']],list(range(9))+[16])
        self.assertEqual(post.call_count,1)

    def test_pinned_model_does_not_switch(self):
        with patch.dict(os.environ,AI_PROVIDER='openai'),patch.object(main.requests,'post',side_effect=main.requests.ReadTimeout()) as post:
            with self.assertRaisesRegex(RuntimeError,'All AI providers failed'): main.ai('draft',{})
            self.assertEqual(post.call_count,1)
