import unittest, tempfile
from pathlib import Path
from unittest.mock import patch
import os; os.environ['BK_NO_DOTENV']='1'
import main, json
def json_copy(x): return json.loads(json.dumps(x))
class Tests(unittest.TestCase):
    def test_channels(self):
        with patch.dict('os.environ',{'PRIMARY_CHANNEL':'@scihubAI','TELEGRAM_CHANNELS':'@sciencedigest,@SciHubAI'}):
            self.assertEqual(main.channels(),['scihubAI','sciencedigest'])
    def test_folder(self):
        html='<meta property="og:title" content="Science"><a href="https://t.me/scihubAI">x</a><a href="//t.me/s">y</a><a href="tg://resolve?domain=NewsChan">z</a><p>@OtherChannel</p>'
        self.assertEqual(main.folder_html(html)[0],['scihubAI','NewsChan','OtherChannel'])
        self.assertEqual(main.folder_slug('https://t.me/addlist/_8va_5Kar1I5NDgx'),'_8va_5Kar1I5NDgx')
        main._FOLDERS.clear()
        with patch.dict('os.environ',{'PRIMARY_CHANNEL':'@scihubAI','TELEGRAM_CHANNELS':'@sciencedigest','TELEGRAM_FOLDERS':'https://t.me/addlist/abcd1'}), patch.object(main,'get',return_value=html):
            self.assertEqual(main.channels(),['scihubAI','sciencedigest','NewsChan','OtherChannel'])
        main._FOLDERS.clear()
    def test_telegram(self):
        stamp=main.now().isoformat()
        html=f'<div class="tgme_widget_message" data-post="scihubAI/10"><div class="tgme_widget_message_text">This is a fixture with enough text to count as a source.</div><time datetime="{stamp}"></time></div>'
        self.assertEqual(main.telegram_html(html,'scihubAI')[0]['url'],'https://t.me/scihubAI/10')
    def test_rss(self):
        stamp=main.now().isoformat()
        xml=f'<rss><channel><item><title>Fixture</title><link>https://example.org/a</link><pubDate>{stamp}</pubDate><description>A sufficiently long test excerpt that is not factual evidence.</description></item></channel></rss>'
        self.assertEqual(len(main.rss_html(xml)),1)
    def test_reject(self):
        with self.assertRaises(ValueError): main.validate({'skip':True},[])
        p={'topic':'Fixture','category':'Science','brand_fit':100,'caption':'Test','brief':['How it works: A.','The key number: B.','Still unknown: C.'],'slides':[{'heading':'Heading','body':'Text'}]*5,'hashtags':['#Science'],'evidence_ids':[0,1]}
        with self.assertRaises(ValueError): main.validate(p,[{'url':'https://example.org/a'},{'url':'https://www.example.org/b'}])
        self.assertEqual(main.validate(p,[{'url':'https://example.org/a'},{'url':'https://example.net/b'}]),p)
    def test_render(self):
        p={'category':'SCIENCE','slides':[{'heading':'A test headline','body':'This is a test of the graphic renderer.'}]}
        with tempfile.TemporaryDirectory() as d:
            paths=main.render(p,Path(d),'carousel')
            with main.Image.open(paths[0]) as im: self.assertEqual(im.size,(1080,1350))
    def test_highlight_marks(self):
        self.assertEqual(main.design.tokens('An **AI** broke **in now**'),[('An',False),('AI',True),('broke',False),('in',True),('now',True)])
        self.assertEqual(main.unmark('An **AI** broke'),'An AI broke')
        p={'hook':'An AI broke into DoorDash','slides':[{'heading':'An **AI** attack','body':'x'}]}
        self.assertEqual(main.design.hook_text(p),'An **AI** broke into DoorDash')  # borrows slide 1's highlight
    def test_reel_timeline_is_short_and_hook_first(self):
        p={'hook':'An **AI** broke into DoorDash','reel_beats':['An **AI** broke into DoorDash','It took names and **addresses**','Passwords stayed **safe**','Scammers now know **where you live**'],'slides':[]}
        tl=main.design.timeline(p)
        self.assertEqual(tl[0][0],p['reel_beats'][0]);self.assertIsNone(tl[-1][0])  # hook first, end card last
        self.assertTrue(8<=main.design.reel_seconds(p)<=16)
    def test_validate_keeps_new_fields_and_falls_back(self):
        ev=[{'url':'https://example.org/a'},{'url':'https://example.net/b'}]
        base={'topic':'Fixture','category':'Science','brand_fit':100,'caption':'Test','brief':['How it works: A.','The key number: B.','Still unknown: C.'],'slides':[{'heading':'A **big** heading','body':'Some **text**'}]*5,'hashtags':['#Science'],'evidence_ids':[0,1]}
        p=main.validate(dict(base,hook='A big hook',reel_beats=['One **two**','Three four','Five six'],share_score=90),ev)
        self.assertEqual(p['reel_beats'][0],'One **two**');self.assertEqual(p['share_score'],90);self.assertEqual(p['slides'][0]['body'],'Some text')
        q=main.validate(json_copy(base),ev)  # an older draft without the new fields
        self.assertEqual(q['hook'],'A big heading');self.assertEqual(q['reel_beats'],[]);self.assertIsNone(q['share_score'])
    def test_caption_invites_a_send_or_save(self):
        cap=main.caption({'topic':'T','headline':'H','caption':'C','sources':[],'hashtags':['#Science']})
        self.assertTrue(any(line in cap for line in main.SHARE_LINES))
    def test_insights_survive_one_unsupported_metric(self):
        def fake(method,path,params):
            if ',' in params['metric'] or params['metric']=='views': raise RuntimeError('Instagram HTTP 400 (code 100: metric not supported)')
            return {'data':[{'name':params['metric'],'values':[{'value':7}]}]}
        with patch.dict('os.environ',{'IG_INSIGHT_METRICS':'reach,views,shares'}), patch.object(main,'ig',side_effect=fake):
            self.assertEqual(main.insights('123'),{'reach':7,'shares':7})
    def test_repeat_topics_are_caught_but_similar_niches_are_not(self):
        with self.assertRaises(ValueError): main.check_repeat({'topic':'DoorDash data breach via AI tools','headline':''},['DoorDash AI Data Breach'])
        main.check_repeat({'topic':'Ticketmaster data breach','headline':''},['DoorDash AI Data Breach'])  # different company: fine
        old=['A','B','C','D','Webb spots water on distant exoplanet']
        main.check_repeat({'topic':'Webb spots water vapour on another exoplanet','headline':''},old)  # same subject, but 5 posts ago: fine
        with self.assertRaises(ValueError): main.check_repeat({'topic':'Webb spots water vapour on another exoplanet','headline':''},old[-1:])
    def test_label_headings_are_rejected_and_full_highlights_dropped(self):
        ev=[{'url':'https://example.org/a'},{'url':'https://example.net/b'}]
        base={'topic':'Fixture','category':'Science','brand_fit':100,'caption':'Test','brief':['How it works: A.','The key number: B.','Still unknown: C.'],'hashtags':['#Science'],'evidence_ids':[0,1]}
        with self.assertRaises(ValueError): main.validate(dict(base,slides=[{'heading':'**What happened**','body':'x'}]*5),ev)
        p=main.validate(dict(base,slides=[{'heading':'**Your address leaked**','body':'x'}]*5),ev)
        self.assertEqual(p['slides'][0]['heading'],'Your address leaked')
        self.assertIn('**',main.design.hook_text({'hook':'Hackers stole DoorDash data','slides':p['slides']}))  # cover still gets a marker
    def test_fact_check_rejection_gets_one_rewrite(self):
        ev=[{'url':'https://example.org/a','text':'Eagles hunted baboons'},{'url':'https://example.net/b','text':'Eagles hunted baboons too'}]
        draft={'topic':'Eagles hunted baboons','category':'Biology','brand_fit':95,'caption':'C','brief':['How it works: A.','The key number: B.','Still unknown: C.'],'hashtags':['#Science'],'evidence_ids':[0,1],
               'slides':[{'heading':'Giant **eagles** hunted baboons','body':'b'}]+[{'heading':f'Heading {i}','body':'b'} for i in range(4)]}
        fixed=dict(draft,slides=[{'heading':'**Eagles** hunted baboons','body':'b'}]+draft['slides'][1:])
        replies=[draft,{'approved':False,'reason':'"giant" is not in the excerpts'},fixed,{'approved':True,'reason':'ok'}]
        with patch.object(main,'ai',side_effect=lambda *a,**k: json_copy(replies.pop(0))), patch.object(main,'channels',return_value=['x']):
            p=main.editorial([],ev,[])
        self.assertEqual(p['slides'][0]['heading'],'**Eagles** hunted baboons');self.assertEqual(replies,[])
    def test_reel_text_stays_in_phone_safe_zone(self):
        d=main.design
        long_beat='Scientists found that **ancient giant eagles** hunted young baboons across the African plains'
        for k,text in [(0,'An **AI** broke into DoorDash'),(1,long_beat),(2,None)]:
            im=d._reel_layer({'category':'Space & Astronomy'},k,4,text)
            box=im.crop((0,d.REEL_TOP+80,d.W,d.H_REEL)).getbbox()  # below the progress bar, chip and handle
            self.assertLessEqual(box[3]+d.REEL_TOP+80,d.REEL_SAFE_BOTTOM+24,text)  # above Instagram's caption
            self.assertLessEqual(box[2],d.M+d.REEL_TEXT_W+24,text)  # clear of the like/share column (+ soft shadow blur)
    def test_long_photo_credit_fits_beside_the_chip(self):
        d=main.design; im=main.Image.new('RGB',(d.W,d.H_POST)); dr=main.ImageDraw.Draw(im)
        f,t=d.fit_line(dr,'Image: '+'Very Long Photographer Name / Agency '*4,500,'mono',22,16)
        self.assertLessEqual(dr.textlength(t,font=f),500);self.assertTrue(t.endswith('…'))
        f,t=d.fit_line(dr,'AI illustration',500,'mono',22,16);self.assertEqual((t,f.size),('AI illustration',22))
    def test_mask_only_on_github_actions(self):
        import io, contextlib
        for gh,expect in (('true','::add-mask::tok123'+chr(10)),('','')):
            out=io.StringIO()
            with patch.dict('os.environ',{'GITHUB_ACTIONS':gh}), contextlib.redirect_stdout(out): main.mask('tok123')
            self.assertEqual(out.getvalue(),expect)
    def test_overlong_text_is_trimmed_by_whole_sentences(self):
        self.assertEqual(main.trim_sentences('One fact here. '+'x'*50+'.',20),'One fact here.')
        one='y'*200;self.assertEqual(main.trim_sentences(one,100),one)  # one long sentence: left for a rewrite
        self.assertEqual(main.trim_sentences('A **big** claim. Then **more** words here.',20),'A **big** claim.')
    def explainer(self,**k):
        p={'topic':'Roman telescope','category':'Space','brand_fit':90,'caption':'Roman imaged the bulge in infrared.','hashtags':['#Space'],'evidence_ids':[0,1],
           'headline':"Roman maps the Milky Way's core",'summary':'A **10-gigapixel mosaic** of the galactic centre.','slides':[{'heading':'H','body':'B'}]*5,
           'brief':["How it works: Roman's **wide field** sees far more sky per shot.",'The key number: about **10 gigapixels**.','Still unknown: how many **planets** it finds.'],
           'sources':[{'url':'https://nasa.gov/a'},{'url':'https://science.org/b'}],'question':'Would you zoom in?'}
        p.update(k);return p
    def test_missing_explainer_points_ask_for_a_rewrite(self):
        ev=[{'url':'https://a.example/1'},{'url':'https://b.example/2'}]
        with self.assertRaisesRegex(ValueError,'brief needs 3 points'): main.validate(self.explainer(brief=None),ev)
        with self.assertRaisesRegex(ValueError,'brief point 1 '): main.validate(self.explainer(brief=['How: '+'word '*60,'B: x.','C: y.']),ev)
    def test_cliches_are_rejected_with_the_phrases_named(self):
        ev=[{'url':'https://a.example/1'},{'url':'https://b.example/2'}]
        with self.assertRaisesRegex(ValueError,'"groundbreaking".*"paves the way"'):
            main.validate(self.explainer(summary='A groundbreaking image that paves the way.'),ev)
        main.validate(self.explainer(summary='Divers swam to the reef; the delved-out tunnel is old.'),ev)  # whole phrases only, not parts of words
    def test_style_problems_never_block_the_last_rewrite(self):
        ev=[{'url':'https://a.example/1'},{'url':'https://b.example/2'}]
        out=main.validate(self.explainer(brief=None,summary='A groundbreaking image.'),ev,strict=False)
        self.assertEqual(out['brief'],[])  # posted without points; the cliché is left for the reviewer
        self.assertEqual(main.validate(self.explainer(headline='H'*119),ev,strict=False)['headline'],'Roman telescope')
        with self.assertRaisesRegex(ValueError,'headline 119/100'): main.validate(self.explainer(headline='H'*119),ev)
        label=[{'heading':'Why it matters to you','body':'B'}]+[{'heading':'H','body':'B'}]*4
        with self.assertRaisesRegex(ValueError,'section label'): main.validate(self.explainer(slides=label),ev)
        self.assertEqual(main.validate(self.explainer(slides=label),ev,strict=False)['slides'][0]['heading'],'Why it matters to you')
        out=main.validate(self.explainer(brief=['A: ok.','B: '+'word '*60,'C: fine.']),ev,strict=False)
        self.assertEqual(out['brief'],['A: ok.','C: fine.'])
        with self.assertRaisesRegex(ValueError,'Too long.*\\| brief needs 3 points.*\\| cliché'):  # strict: all problems in one request
            main.validate(self.explainer(brief=None,summary='A groundbreaking image.',slides=[{'heading':'H'*70,'body':'B'}]*5),ev)
    def test_fact_check_drops_only_the_points_when_they_are_the_problem(self):
        ev=[{'url':'https://a.example/1','text':'a'},{'url':'https://b.example/2','text':'b'}]
        good=self.explainer()
        def fake_ai(prompt,data,small=None):
            if prompt is main.FACT_CHECK: return {'approved':not data['draft'].get('brief'),'reason':'brief point 1 is not in the excerpts'}
            return dict(good)
        with patch.object(main,'ai',side_effect=fake_ai): p=main.editorial([],ev,[])
        self.assertEqual(p['brief'],[]); self.assertTrue(p['review']['approved'])
    def test_stories_about_a_recent_post_are_never_offered_to_the_writer(self):
        ev=[{'url':'https://a.example/1','text':'Nancy Grace Roman telescope shows off debut photos — body'},
            {'url':'https://b.example/2','text':'Fornax galaxy cluster mapped — body'},{'url':'https://c.example/3','text':'Bee brains count to five — body'}]
        seen={}
        def fake_ai(prompt,data,small=None): seen['ev']=[e['text'] for e in data['evidence']];return {'skip':True,'reason':'test'}
        with patch.object(main,'ai',side_effect=fake_ai), self.assertRaises(ValueError):
            main.editorial([],ev,['NASA releases 10-gigapixel image from the Roman Space Telescope'])
        self.assertEqual(len(seen['ev']),2); self.assertFalse(any('Roman' in t for t in seen['ev']))
    def test_caption_limit_counts_visible_text_only(self):
        link='<a href="https://example.com/'+'x'*400+'">example.com</a>'
        self.assertTrue(main.review.fits_media_caption('y'*1000+link))
        self.assertFalse(main.review.fits_media_caption('y'*1020+link))
    def test_status_line_survives_a_long_draft_message(self):
        calls=[]
        with patch.dict(os.environ,{'TELEGRAM_BOT_TOKEN':'1:'+'a'*35,'TELEGRAM_ADMIN_CHAT_ID':'42'}), \
             patch.object(main.review,'call',side_effect=lambda m,d=None,f=None,timeout=60: calls.append(d)):
            main.review.review_status({'chat':'42','id':9,'text':'D'*5000},'📣 POSTED at 18:54 IST')
        self.assertTrue(calls[0]['text'].endswith('📣 POSTED at 18:54 IST')); self.assertLessEqual(len(calls[0]['text']),4096)
    def test_channel_post_has_the_explainer_and_fits_on_the_image(self):
        with patch.object(main.review,'channel',return_value='@thebeyondknown'):
            c=main.channel_caption(self.explainer())
            self.assertIn("▪️ <b>How it works:</b> Roman's <b>wide field</b>",c); self.assertEqual(c.count('▪️'),3)
            self.assertTrue(main.review.fits_media_caption(c))
            crowded=main.channel_caption(self.explainer(summary='word '*170,brief=['Point one: '+'a'*150,'Point two: '+'b'*150,'Point three: '+'c'*150]))
            self.assertTrue(main.review.fits_media_caption(crowded)); self.assertLess(crowded.count('▪️'),3)  # points dropped, post never split
    def test_instagram_caption_has_the_explainer_points(self):
        cap=main.caption(self.explainer())
        self.assertIn("▪️ How it works: Roman's wide field sees far more sky per shot.",cap); self.assertNotIn('**',cap)
        self.assertLess(cap.index('▪️'),cap.index('💬'))
        huge=main.caption(self.explainer(caption='C'*600,hashtags=['#Space'],sources=[{'url':'https://a.example/'+'y'*200}]*3,brief=['A: '+'x'*160]*3,question='q'*90))
        self.assertLessEqual(len(huge),main.IG_CAPTION_LIMIT)
    def test_all_length_problems_are_reported_together(self):
        ev=[{'url':'https://example.org/a'},{'url':'https://example.net/b'}]
        slides=[{'heading':'H'*65,'body':'b'}]+[{'heading':'Heading','body':'z'*140}]+[{'heading':'Heading','body':'b'}]*3
        p={'topic':'T','category':'Space','brand_fit':90,'caption':'C','brief':['How it works: A.','The key number: B.','Still unknown: C.'],'summary':'s'*300,'hashtags':['#Space'],'evidence_ids':[0,1],'slides':slides}
        with self.assertRaises(ValueError) as e: main.validate(p,ev)
        msg=str(e.exception)
        for part in ('summary 300/280','slide 1 heading 65/55','slide 2 heading 7/55, body 140/120'): self.assertIn(part,msg)
    def test_two_rewrites_for_a_stubborn_draft(self):
        ev=[{'url':'https://example.org/a','text':'Roman telescope images'},{'url':'https://example.net/b','text':'Roman telescope images too'}]
        ok=[{'heading':f'Heading {i}','body':'b'} for i in range(5)]
        base={'topic':'Roman telescope first images','category':'Space','brand_fit':92,'caption':'C','brief':['How it works: A.','The key number: B.','Still unknown: C.'],'hashtags':['#Space'],'evidence_ids':[0,1]}
        replies=[dict(base,summary='s'*300,slides=ok),dict(base,summary='s',slides=[{'heading':'H'*70,'body':'b'}]+ok[1:]),dict(base,summary='s',slides=ok),{'approved':True,'reason':'ok'}]
        with patch.object(main,'ai',side_effect=lambda *a,**k: json_copy(replies.pop(0))), patch.object(main,'channels',return_value=['x']):
            p=main.editorial([],ev,[])
        self.assertEqual(p['slides'][0]['heading'],'Heading 0');self.assertEqual(replies,[])
    def test_quiet_hours(self):
        at=lambda h: main.dt.datetime(2026,12,5,h,30)
        with patch.dict('os.environ',{'QUIET_HOURS':'23-8'}):
            self.assertEqual([h for h in range(24) if main.quiet_hours(at(h))],[0,1,2,3,4,5,6,7,23])
        with patch.dict('os.environ',{'QUIET_HOURS':'1-6'}):
            self.assertEqual([h for h in range(24) if main.quiet_hours(at(h))],[1,2,3,4,5])
        with patch.dict('os.environ',{'QUIET_HOURS':'off'}): self.assertFalse(main.quiet_hours(at(3)))
        with patch.dict('os.environ',{'QUIET_HOURS':'nonsense'}), self.assertRaises(ValueError): main.quiet_hours(at(3))
    def test_quiet_hours_hold_approved(self):
        class St:
            def jobs_with_status(self,s): return [{'day':'2026-12-05','status':'approved'}] if s=='approved' else []
            def begin_publish(self,*a): raise AssertionError('must not publish during quiet hours')
        with patch.object(main,'quiet_hours',return_value=True), patch.object(main.review,'channel',return_value='@x'), patch.object(main.review,'configured',return_value=True):
            self.assertFalse(main.publish_approved(St(),None,'run','2026-12-05'))
if __name__=='__main__': unittest.main()
