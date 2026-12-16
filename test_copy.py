"""Offline editorial checks for fresh drafts and previously reviewed captions."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ['BK_NO_DOTENV']='1'
import main


EVIDENCE = [
    {'url':'https://one.example/x', 'text':'Roman maps the sky — Roman maps 12 star clusters in infrared.'},
    {'url':'https://two.example/y', 'text':'Roman telescope maps 12 star clusters — Infrared images show the region.'}
]


def story():
    return dict(topic='Roman telescope', category='Space', brand_fit=92, evidence_ids=[0,1],
                headline='Roman maps the sky', caption='Roman maps the sky. Images show star clusters.',
                hook='The Roman telescope maps 12 star clusters in infrared',
                hook_options=[{'text':'Roman maps **12 star clusters**', 'style':'number'}],
                reel_beats=['An opening','Infrared images show the stars','The telescope covers the region'],
                slides=[{'heading':f'Roman image {i}', 'body':f'Detail of the image {i}.'} for i in range(5)],
                brief=['Instrument: Roman uses infrared.', 'Subject: Images show **star clusters**.'],
                question='Which cluster would you explore?', hashtags=['#RomanTelescope'])


class CopyTests(unittest.TestCase):
    def test_only_chosen_hook_is_checked_in_two_calls(self):
        with patch.object(main,'ai',side_effect=[story(),{'approved':True}]) as ai, patch.object(main,'channels',return_value=['science']):
            draft=main.editorial([],EVIDENCE,[])
        self.assertEqual(ai.call_count,2)
        checked=ai.call_args.args[1]['draft']
        self.assertEqual(checked['hook'],'Roman maps **12 star clusters**')
        self.assertEqual(draft['hook_style'],'number')
        self.assertEqual(main.design.beats(draft)[0],draft['hook'])
        self.assertNotIn('hook_options',checked)

    def test_alternates_cannot_drop_qualifiers_or_invent_figures(self):
        for alt in ('Roman maps **12 star clusters**','Roman maps nearly **120 star clusters**',
                    'Roman maps nearly **12 billion star clusters**','Roman maps nearly **12 star clusters**?',
                    'Roman maps nearly **12 star clusters** #space',None,42):
            draft=story()
            original=draft['hook']='Roman maps nearly 12 star clusters in infrared'
            draft['hook_options']=[None,{'text':alt,'style':'number'}]
            self.assertEqual(main.choose_hook(draft,EVIDENCE,'number')['hook'],original)
        draft=story()
        self.assertEqual(main.choose_hook(draft,[dict(e,text=e['text'].replace('12','120')) for e in EVIDENCE])['hook'],
                         'The Roman telescope maps 12 star clusters in infrared')

    def test_one_invitation_preserves_disclosures_and_exact_facts(self):
        p=dict(story(),sponsor={'name':'Example'},sources=EVIDENCE,voice={'ai':True},funnel={'telegram':'private'})
        old=main.caption(p)
        self.assertIn('Follow ',old)
        with patch.dict(os.environ,IG_SEED_COMMENT='true'):
            main.prepare_caption(p)
        text=main.caption(p)
        self.assertEqual(text.count('Roman maps the sky'),1)
        self.assertEqual(text.count('Images show star clusters.'),1)
        self.assertIn('Sponsored by Example',text)
        self.assertIn('Reel narration: AI-generated voice',text)
        self.assertIn('Sources: one.example, two.example',text)
        self.assertIn('link in bio',text.lower())
        self.assertNotIn('Follow ',text)
        self.assertNotIn(p['question'],text)
        self.assertEqual(p['first_comment'],p['question'])
        with patch.dict(os.environ,IG_SEED_COMMENT='false',INSTAGRAM_HANDLE='changed'):
            self.assertEqual(main.caption(p),text)

    def test_question_is_used_once_when_first_comment_off(self):
        with patch.dict(os.environ,IG_SEED_COMMENT='false'):
            p=main.prepare_caption(story())
        self.assertEqual(main.caption(p).count(p['question']),1)
        self.assertEqual(p['first_comment'],'')
        self.assertEqual(main.validate(dict(story(),question='What do you think?'),EVIDENCE)['question'],'')

    def test_multi_sentence_hook_and_explainer_echoes(self):
        p=main.prepare_caption(dict(story(),headline='One loop. Three crossings.',
            caption='One loop. Three crossings. Trace the curve. Follow it back. Look again.',
            brief=['Shape: Trace the curve. **Follow it back.**','Limit: There are no loose ends.']))
        text=main.caption(p)
        self.assertEqual(text.count('One loop.'),1)
        self.assertEqual(text.count('Follow it back.'),1)
        self.assertIn('Look again.',text)
        self.assertIn('Limit: There are no loose ends.',text)
        p.update(headline='One loop',caption='One loop can cross itself.')
        self.assertIn('One loop can cross itself.',main.caption(p))

    def test_review_flags_repetition_and_previews_comment(self):
        p=story()
        p['slides'][3]['body']=p['slides'][1]['body'].upper()
        p['reel_beats'][2]='Infrared images show the **stars**.'
        p['copy_notes']=main.copy_notes(p)
        p['first_comment']=p['question']
        with tempfile.TemporaryDirectory() as tmp,patch.object(main.review,'call',return_value={'message_id':2}):
            path=Path(tmp)/'demo.mp4'
            path.touch()
            ref=main.review.send_review('2026-12-16','key',[path],'Caption',p,'reel')
        for line in ('Slides 2 and 4','Reel beats 2 and 3','First comment: '+p['question']):
            self.assertIn(line,ref['text'])

    def test_limits_keep_whole_facts_and_required_credits(self):
        p=main.prepare_caption(dict(story(),caption='B'*580,brief=['Point: '+str(i)+'x'*149 for i in range(4)],
                                    clips=[{'credit':str(i)+'y'*115} for i in range(9)],sponsor={'name':'Example'}))
        text=main.caption(p)
        self.assertLessEqual(len(text),2200)
        self.assertIn('Sponsored by Example',text)
        self.assertIn('8'+'y'*115,text)
        self.assertGreater(text.count('▪️'),0)
        self.assertLess(text.count('▪️'),4)
        for line in text.splitlines():
            if line.startswith('▪️'): self.assertTrue(line.endswith('x'*149))
