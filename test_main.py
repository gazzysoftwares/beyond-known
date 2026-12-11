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
class StudioTests(unittest.TestCase):
    """Design system, beat-synced reel, music ranking and hashtag strategy."""
    P={'topic':'TurnTag malware','category':'Cybersecurity','hook':'Malware that rewrites **factory controllers**',
       'slides':[{'heading':'Malware that rewrites **factory controllers**','body':'A new strain targets the PLCs that run pumps.'},
                 {'heading':'It hit **2,000 controllers** in 6 countries','body':'Researchers traced the campaign to exposed devices.'},
                 {'heading':'It hides by **faking normal readings**','body':'Operators see healthy sensor values.'}]*2,
       'reel_beats':['Malware that rewrites **factory controllers**','**2,000 controllers** hit in 6 countries','It **fakes normal readings**','Water plants are **the target**','Patches exist. **Few applied.**']}
    def test_hashtags_are_built_from_a_strategy(self):
        h=main.hashtags
        tags=h.build(['#james webb','#Science','#follow4follow','#viral','#JamesWebb','exoplanets!','#2026','#'+'x'*40,7],'Space','Webb finds water')
        self.assertEqual(tags[:2],['#JamesWebb','#Exoplanets'])  # story tags first: cleaned, bait/generic/duplicate/digit-only/over-long dropped
        self.assertEqual(tags[-1],'#Space');self.assertEqual(len(tags),5);self.assertTrue(h.valid(tags))
        self.assertTrue(set(tags[2:4])<=set(h.VOCAB['Space'][1]))  # two niche tags from the curated vocabulary
        self.assertNotEqual(h.build([],'Space','Topic one')[:2],h.build([],'Space','Topic two!')[:2])  # rotated, so posts don't share one block
        for cat in list(h.VOCAB)+['Unknown',None]:
            for given in ([],None,'#AI, #Chips','#Space',['#Space','#space','#SPACE'],[None,{}]):
                out=h.build(given,cat,'t');self.assertTrue(3<=len(out)<=5 and h.valid(out),(cat,given,out))
        self.assertNotIn('#DataBreach',h.build([],'Cybersecurity','New phishing kit'));self.assertFalse({'#Neuroscience','#BrainScience','#Psychology'}&set(h.build([],'Health & Mind','New malaria vaccine trial')))
        self.assertEqual([h.clean(t) for t in ('#Tigers','#Antiviral','#MarsExplorer','#GoViral','#FollowMe','#explorepage')],['#Tigers','#Antiviral','#MarsExplorer','','',''])
        self.assertEqual(h.clean('AI'),'#AI');self.assertEqual(h.clean('#like4like'),'')
        self.assertFalse(h.valid(['#Space','#space']));self.assertFalse(h.valid(['#deep space']));self.assertFalse(h.valid(['#A']*6))
        ev=[{'url':'https://a.example/x'},{'url':'https://b.example/y'}]
        p=main.validate({'topic':'Fixture','category':'AI','brand_fit':100,'caption':'Test','brief':['How it works: A.','The key number: B.','Still unknown: C.'],'slides':[{'heading':'Heading','body':'Text'}]*5,'hashtags':['#fyp','#OpenWeights','#Tech'],'evidence_ids':[0,1]},ev)
        self.assertEqual(p['hashtags'][0],'#OpenWeights');self.assertEqual(p['hashtags'][-1],'#ArtificialIntelligence');self.assertTrue(3<=len(p['hashtags'])<=5)
        self.assertLessEqual(len(main.caption(dict(p,sources=[],hashtags=['#'+'X'*30]*5))),main.IG_CAPTION_LIMIT)
    def test_reel_is_cut_to_the_music_beat(self):
        d=main.design
        for per in (None,0.4686,0.375,0.6381,0.72):  # default grid, 128, 160, 94 and 83 BPM
            p=dict(self.P,reel_sync={'period':per}) if per else dict(self.P)
            per=per or d.BEAT;plan=d.plan(p);self.assertEqual(d.period(p),per)
            self.assertEqual(plan[0]['frame'],0);self.assertIsNone(plan[-1]['text']);self.assertEqual(plan[0]['text'],self.P['hook'])
            beat=0
            for s in plan:  # every cut starts on a whole beat of the track, to the nearest frame, with no drift
                self.assertEqual(s['beat'],beat);self.assertEqual(s['frame'],round(beat*per*d.FPS));self.assertGreaterEqual(s['beats'],2);beat+=s['beats']
            self.assertTrue(9<=d.reel_seconds(p)<=16.1,(per,d.reel_seconds(p)))
            self.assertAlmostEqual(d.reel_seconds(p),beat*per,delta=1/d.FPS)
            hits=d.hits(p);self.assertEqual(hits[0],(0,0,0,5))  # the whole hook is on screen on frame 1
            for f,k,a,b in hits[1:]:
                on=f/d.FPS/(per/2);self.assertLess(abs(on-round(on))*per/2,0.5/d.FPS+1e-6)  # each text hit is on a beat or half-beat
                self.assertLessEqual(f-plan[k]['frame'],plan[k]['frames']*0.55)  # ...and early enough to be read
            for k,s in enumerate(plan[1:-1],1):  # the parts of a beat cover every word once, highlighted phrases unsplit
                spans=[(a,b) for _,kk,a,b in hits if kk==k];toks=d.tokens(s['text'])
                self.assertEqual([i for a,b in spans for i in range(a,b)],list(range(len(toks))))
                self.assertFalse(any(toks[a][1] and toks[a-1][1] for a,_ in spans[1:]))
        self.assertEqual(d.period({'reel_sync':{'period':'x'}}),d.BEAT);self.assertEqual(d.period({'reel_sync':{'period':5}}),d.BEAT)
        long=dict(self.P,reel_beats=['a']+['Scientists found that ancient giant eagles hunted baboons']*5,reel_sync={'period':0.72})
        self.assertLessEqual(d.reel_seconds(long),16.6)
    def test_reel_frames_animate_inside_the_safe_strip(self):
        d=main.design;p=dict(self.P,reel_beats=self.P['reel_beats'][:3]);plan=d.plan(p);n=0;first=None
        for im in d.frames(p):
            if n==0: first=im
            if n==plan[1]['frame']: cut=im
            if n==plan[1]['frame']-1: before=im
            n+=1
        self.assertEqual(n,sum(s['frames'] for s in plan));self.assertEqual(first.size,(d.W,d.OV_H))
        text=lambda im: im.crop((0,d.REEL_TEXT_TOP-d.OV_TOP-40,d.W,d.OV_H)).getbbox()
        self.assertIsNotNone(text(first));self.assertIsNotNone(text(cut));self.assertNotEqual(before.tobytes(),cut.tobytes())  # hook on frame 1; new text on the cut's own frame
    def test_stat_lockup_only_shows_what_the_heading_says(self):
        d=main.design
        self.assertEqual(d.stat('It hit **2,000 controllers** in 6 countries'),('It hit','2,000','**controllers** in 6 countries'))
        self.assertEqual(d.stat('Losses reached $4.5 billion last year')[1],'$4.5 billion');self.assertEqual(d.stat('Ice loss rose 40% in a decade')[1],'40%')
        self.assertEqual(d.stat('Only 3 of them survived')[1],'3')
        for h in ('Launched in 2024 from Florida','Siemens S7 devices were exposed','GPT-5 beats the older models','No number here at all','5G','Artemis 3 will land two astronauts','A Windows 11 update breaks printers'):
            self.assertIsNone(d.stat(h),h)
        self.assertEqual(d.hook_text({'hook':'About 40% of reefs died','slides':[{'heading':'x'}]}),'About **40% of** reefs died')
    def test_slides_render_at_the_limits_without_overflow_errors(self):
        d=main.design;word='Pneumonoultramicroscopicsilicovolcanoconiosis'
        p={'topic':'T','category':'Earth & Climate','hook':('Scientists discover **electromagnetically** odd '+word)[:70],
           'slides':[{'heading':'x','body':'b '*77},{'heading':(word+' is **here** now ok')[:65],'body':'word '*31},{'heading':'It cost **$4.5 billion** in damage across the region ok','body':'“'+'q'*153+'”'},
                     {'heading':'W'*60,'body':'M'*155},{'heading':'What a very long site name reports about it all','body':'x'}],
           'image':{'credit':'A Very Long Photographer Name and Another Person on Unsplash via Somewhere Else'}}
        from PIL import Image
        with tempfile.TemporaryDirectory() as t:
            for photo in (None,Image.new('RGB',(900,400),(90,120,160)),Image.new('RGB',(400,900),(160,120,90))):
                paths=d.carousel(p,Path(t),photo);self.assertEqual(len(paths),6)
                for x in paths:
                    with Image.open(x) as im: self.assertEqual(im.size,(d.W,d.H_POST))
        im=Image.new('RGB',(400,300));y,size=d.rich(im,'word '*80,10,10,380,100,'body',40,20)  # hopeless fit: cut with an ellipsis, never an error
        self.assertLessEqual(y,10+100+20);self.assertEqual(size,20)
    def test_music_ranking_prefers_energy_and_a_clear_beat(self):
        m=main.music;lib=m.library()
        self.assertTrue(all(isinstance(t.get('pulse'),(int,float)) and 60<=t['bpm']<=180 for t in lib))  # every track was measured
        for cat in main.CATEGORIES:
            picks=m.pick_from_library([],cat)
            self.assertTrue(picks,cat)
            if cat not in m.CALM_OK: self.assertTrue(all(t['energy']>m.SLEEPY for t in picks),cat)
            self.assertGreaterEqual(picks[0]['pulse'],m.MIN_PULSE,cat)  # every niche opens on a track with a real beat
        tech=m.pick_from_library(['upbeat electronic'],'Technology')
        self.assertGreaterEqual(tech[0]['pulse'],m.MIN_PULSE);self.assertEqual(tech[0]['energy'],3)
        fake=[dict(id=i,license='by',moods=['tech'],energy=e,pulse=pu) for i,e,pu in (('sleepy',1,0.9),('flat',3,0.05),('pulse',3,0.5),('mid',2,0.5))]
        with patch.object(m,'library',return_value=fake):
            self.assertEqual([t['id'] for t in m.pick_from_library(['tech'],'Technology')],['pulse','mid','flat'])  # beat first, then energy; sleepy never
            fake.append(dict(id='moody',license='by',moods=['tech','dark','tense','cyber','suspense','driving'],energy=3,pulse=0.1));fake.append(dict(id='beat',license='by',moods=['dark'],energy=2,pulse=0.4))
            self.assertEqual(m.pick_from_library(['dark tense suspense'],'Cybersecurity')[0]['id'],'beat')  # no mood match outvotes a missing beat
            self.assertEqual(m.pick_from_library(['tech'],'Technology',recent=['pulse'])[0]['id'],'mid')
        with patch.object(m,'search',return_value=[{'url':'https://cdn.freesound.org/previews/1/a-hq.mp3','title':'calm ambient meditation music','license':'cc0','duration':60000},
                                                   {'url':'https://cdn.freesound.org/previews/2/b-hq.mp3','title':'driving electronic beat music','license':'cc0','duration':60000}]):
            self.assertEqual(m.candidates(['music'],12)[0]['title'],'driving electronic beat music')
    @unittest.skipUnless(__import__('shutil').which('ffmpeg'),'needs FFmpeg')
    def test_beat_analysis_and_mix_land_the_reel_on_the_beat(self):
        import subprocess;m=main.music;per=0.46875;off=0.37  # 128 BPM, first beat 0.37 s in, quiet for the first 20 s
        with tempfile.TemporaryDirectory() as t:
            t=Path(t);click=t/'click.wav';ph=f'mod(t-{off}+10*{per},{per})'
            subprocess.run(['ffmpeg','-loglevel','error','-y','-f','lavfi','-i',f"aevalsrc='(0.15+0.7*gte(t,20))*sin(2*PI*60*{ph})*exp(-25*{ph})+0.01*sin(2*PI*220*t)':s=22050:d=45",str(click)],check=True)
            a=m.analyse(click,12)
            self.assertAlmostEqual(a['period'],per,delta=per*0.004);self.assertGreater(a['pulse'],0.6);self.assertGreaterEqual(a['start'],19.5)  # the loud part
            k=(a['start']-off)/per;self.assertLess(abs(k-round(k))*per,0.02)  # the start is on a beat (within 20 ms), not at phase 0
            video=t/'v.mp4';out=t/'o.mp4'
            subprocess.run(['ffmpeg','-loglevel','error','-y','-f','lavfi','-i','color=c=black:s=180x320:r=30:d=6','-c:v','libx264','-pix_fmt','yuv420p','-an',str(video)],check=True)
            m.mix(video,click,6,out,a['start'])
            lo,hi,_=m.onsets(out);o=[x+y for x,y in zip(lo,hi)];_,p2,first=m._comb(o,0,5,a['period'])
            first=(first-m.BEAT_DELAY)%p2;self.assertLess(min(first,p2-first),0.025)  # in the final file a beat sits on the first frame
            bed=m.synth(t/'bed.mp3',6);lo,hi,_=m.onsets(bed);o=[x+y for x,y in zip(lo,hi)];_,p3,f3=m._comb(o,0,6,m.DEFAULT_PERIOD)
            f3=(f3-m.BEAT_DELAY)%p3;self.assertAlmostEqual(p3,m.DEFAULT_PERIOD,delta=0.004);self.assertLess(min(f3,p3-f3),0.025)  # the built-in bed is on the default grid
    def test_music_is_chosen_before_the_reel_is_cut(self):
        p={'category':'AI','slides':[{'heading':'One two three','body':'x'}]*4};found=(Path('t.mp3'),{'credit':'c','id':'x'})
        with patch.dict('os.environ',{'MUSIC':'true'}), patch.object(main.music,'choose',return_value=found), patch.object(main.music,'analyse',return_value={'start':12.345,'period':0.4686,'bpm':128.0,'pulse':0.7}):
            track,meta,sync=main.pick_music(p,Path('.'),True)
            self.assertEqual(p['reel_sync']['period'],0.4686);self.assertEqual(main.design.period(p),0.4686);self.assertEqual(sync['start'],12.345)
            q=dict(p,reel_sync={'period':0.5});_,_,s2=main.pick_music(q,Path('.'),True,cut=True)  # an existing reel keeps its grid; the track is nudged to it
            self.assertEqual(q['reel_sync']['period'],0.5);self.assertAlmostEqual(s2['tempo'],0.4686/0.5,places=4)
            q=dict(p,reel_sync={'period':0.7});_,_,s3=main.pick_music(q,Path('.'),True,cut=True);self.assertEqual(s3['tempo'],1.0)  # too far apart: left alone
        with patch.dict('os.environ',{'MUSIC':'false'}):
            track,meta,sync=main.pick_music(p,Path('.'),False);self.assertIsNone(track);self.assertEqual(p['reel_sync']['period'],main.music.DEFAULT_PERIOD)
    def test_cloud_checkout_includes_every_module_and_font(self):
        root=Path(main.__file__).parent;listed=(root/'.github/workflows/daily.yml').read_text(encoding='utf-8')
        for mod in ('main','store','media','review','images','music','credits','design','hashtags'): self.assertIn(f'\n            {mod}.py\n',listed.replace('\r',''),mod)
        self.assertIn('fonts/',listed);self.assertTrue((root/'fonts/Anton-Regular.ttf').exists() and (root/'fonts/Anton-OFL.txt').exists())
        self.assertEqual(Path(main.design.font(40,'display').path).name,'Anton-Regular.ttf')
if __name__=='__main__': unittest.main()
