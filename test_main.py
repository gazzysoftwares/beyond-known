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
            ink=im.getchannel('A').point(lambda a:255 if a>200 else 0).getbbox()  # the letters and markers themselves, without the soft shadow's fading edge
            self.assertLessEqual(ink[2],d.M+d.REEL_TEXT_W+4,text);self.assertGreaterEqual(ink[0],d.M-4,text)  # clear of the like/share column
        # one master for Instagram Reels and YouTube Shorts: Google's vertical overlay keeps 288 px (top), 672 (bottom), 48 (left) and 192 (right) clear
        self.assertGreaterEqual(d.REEL_TOP,288);self.assertLessEqual(d.M+d.REEL_TEXT_W,d.W-192);self.assertLessEqual(d.REEL_SAFE_BOTTOM,d.H_REEL-672);self.assertGreaterEqual(d.M,48)
        hud=d._reel_hud({'category':'Space & Astronomy'},0,1).getchannel('A').point(lambda a:255 if a>60 else 0).getbbox()
        self.assertLessEqual(hud[2],d.M+d.REEL_TEXT_W+2)  # the handle and the progress bar end with the text column
        self.assertNotIn('BIO',d.REEL_FUNNEL_TEXT.upper());self.assertNotIn('INSTAGRAM',(d.END_TEXT+d.end_line()+d.REEL_FUNNEL_TEXT).upper());self.assertNotIn('@',d.end_line())  # nothing in the frames names one platform
        with patch.dict('os.environ',{'REEL_END_LINE':'Subscribe for tomorrow'}): self.assertEqual(d.end_line(),'SUBSCRIBE FOR TOMORROW')
        with patch.dict('os.environ',{'REEL_MAX_SECONDS':'300'}): self.assertLess(d.max_seconds(),60)  # always a valid Short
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
    def test_fact_check_drops_the_voiceover_rather_than_the_day(self):
        ev=[{'url':'https://a.example/1','text':'a'},{'url':'https://b.example/2','text':'b'}]
        good=dict(self.explainer(),voiceover=StudioTests.VO);seen=[]
        def fake_ai(prompt,data,small=None):
            if prompt is main.FACT_CHECK:
                seen.append((bool(data['draft'].get('brief')),bool(data['draft'].get('voiceover'))))
                return {'approved':not data['draft'].get('voiceover'),'reason':'the voiceover says "every plant", the excerpts say "most"'}
            return dict(good)
        with patch.object(main,'ai',side_effect=fake_ai): p=main.editorial([],ev,[])
        self.assertEqual(p['voiceover'],'');self.assertTrue(p['review']['approved'])  # the reel is made with music only; nothing unchecked is published
        self.assertEqual(seen[0],(True,True));self.assertEqual(seen[-1],(False,False));self.assertTrue(all(v for _,v in seen[:-1]))  # the narration was in front of the checker every time until it was dropped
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
    def test_display_type_keeps_highlighted_phrases_together(self):
        d=main.design
        lines=[d.tokens('THE ENDS **JOIN**'),d.tokens('**UP**')]
        draw=main.ImageDraw.Draw(main.Image.new('RGB',(1,1)))
        d._balance(lines,draw,d.font(120,'display'),812)
        self.assertEqual(lines,[d.tokens('THE ENDS'),d.tokens('**JOIN UP**')])

    def test_artwork_is_repeatable_and_moves_in_depth(self):
        d=main.design
        for i in range(3):
            still=d.art(320,400,i).tobytes()
            self.assertEqual(still,d.art(320,400,i).tobytes())
            self.assertNotEqual(still,d.art(320,400,i,phase=1.3).tobytes())

    def test_spoken_emphasis_uses_matching_word_timing_only(self):
        d=main.design
        words=[[w,i*0.5,i*0.5+0.4,False] for i,w in enumerate('Look closely. The loop crosses three times here.'.split())]
        voice={'seconds':4.0,'words':words}
        page={'text':'The loop crosses **three times**','start':0.95,'ends':[3.9]}
        self.assertEqual(d.emphasis_frame({'reel_voice':voice},page),round((2.5-d.CAPTION_LEAD)*d.FPS))
        self.assertIsNone(d.emphasis_frame({'reel_voice':dict(voice,timing='estimated')},page))
        self.assertIsNone(d.emphasis_frame({'reel_voice':voice},dict(page,text='**Three loops**')))

    def test_failed_stock_render_drops_unused_clip_credits(self):
        d=main.design
        p=dict(self.P)
        with tempfile.TemporaryDirectory() as tmp, patch.object(d,'footage',return_value=Path(tmp)/'stock.mp4'), \
             patch.object(d,'_render',side_effect=RuntimeError('bad clip')),patch.object(d,'_motion_art',return_value=Path(tmp)/'reel.mp4'), \
             patch.object(d.shutil,'which',return_value='ffmpeg'):
            main.render(p,Path(tmp),'reel',None,[{'credit':'A'},{'credit':'B'}])
        self.assertNotIn('clips',p)
        self.assertTrue(p['motion_art'])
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
        # Adjacent boxed words on one line share one highlight marker with a single space, not extra padding between them.
        from PIL import ImageDraw
        f=d.font(90,'display');dr=ImageDraw.Draw(Image.new('RGB',(1000,300)))
        one_box=d._lines(dr,d.tokens('**BURSTING WITH**'),f,900,box=True)
        self.assertEqual(len(one_box),1)
        pads=d._line_pads(one_box[0],True);self.assertEqual(pads,[(True,False),(False,True)])
        expected_w=dr.textlength('BURSTING',font=f)+dr.textlength(' ',font=f)+dr.textlength('WITH',font=f)+2*d._pad(f)
        self.assertAlmostEqual(sum(dr.textlength(w,font=f)+d._pad(f)*(lp+rp) for (w,_),(lp,rp) in zip(one_box[0],pads))+dr.textlength(' ',font=f),expected_w,places=2)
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
    # ---- narration, word captions, stock footage (voice.py, footage.py)
    VO=('A new strain of malware is rewriting **factory controllers**. It is called TurnTag, and it hit **2,000 controllers** in 6 countries. '
        'It hides by **faking normal readings**, so operators see healthy values while it changes the settings. Most infected machines run **water plants** and food lines. '
        'Siemens shipped a fix in March. Scans show most devices **still run** the old firmware.')
    def tone(self,path,lead,seconds,gaps=()):
        """A stand-in for a voice: `lead` seconds of silence, then a tone with silent `gaps` [(start, end)]."""
        import math,struct,wave
        with wave.open(str(path),'wb') as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(24000)
            w.writeframes(b''.join(struct.pack('<h',0 if t<lead or any(a<=t-lead<b for a,b in gaps) else int(9000*math.sin(2*math.pi*220*t))) for t in (i/24000 for i in range(int((lead+seconds)*24000)))))
    def voiced(self,seconds=20.0):
        toks=main.voice.tokens(self.VO);step=seconds/len(toks)
        return dict(self.P,voiceover=self.VO,reel_voice={'seconds':seconds,'words':[[w,round(i*step,3),round(i*step+step*0.8,3),hl] for i,(w,hl) in enumerate(toks)]})
    def test_four_sentences_keep_hook_and_payoff_from_five_beats(self):
        p=self.voiced()
        p['reel_beats']=['Hook','First fact','Second fact','Third fact','Payoff']
        words=p['reel_voice']['words']
        for word in words:
            word[0]=word[0].rstrip('.!?')
        for i in range(1,5): words[i*len(words)//4-1][0]+='.'
        shown=main.design.display_pages(p)
        self.assertEqual([g['text'] for g in shown],[main.design.hook_text(p),'First fact','Third fact','Payoff'])
        self.assertEqual(shown[-1]['ends'],[words[-1][2]])

    def test_voiceover_is_validated_and_covered_by_the_fact_check(self):
        import inspect
        ev=[{'url':'https://example.org/a'},{'url':'https://example.net/b'}]
        base={'topic':'Fixture','category':'Science','brand_fit':100,'caption':'Test','brief':['How it works: A.','The key number: B.','Still unknown: C.'],'slides':[{'heading':'Heading','body':'Text'}]*5,'hashtags':['#Science'],'evidence_ids':[0,1]}
        self.assertTrue(main.voice.MIN_WORDS<=main.voice.word_count(self.VO)<=main.voice.MAX_WORDS)
        self.assertEqual(main.validate(dict(base,voiceover=self.VO),ev)['voiceover'],self.VO)
        self.assertEqual(main.validate(dict(base),ev)['voiceover'],'')  # older drafts and the no-AI card: no narration, the reel is music only
        for bad in ('Too short to narrate.',' '.join(['word']*90)):
            with self.assertRaises(ValueError) as e: main.validate(dict(base,voiceover=bad),ev)
            self.assertIn('voiceover',str(e.exception))  # sent back for a rewrite with the other length problems
            self.assertEqual(main.validate(dict(base,voiceover=bad),ev,strict=False)['voiceover'],'')  # last rewrite: dropped, never published off-length
        self.assertEqual(main.validate(dict(base,voiceover=self.VO+' **open'),ev)['voiceover'].count('**'),0)
        self.assertIn('reel_beats, voiceover',main.FACT_CHECK)
        src=inspect.getsource(main.editorial)
        self.assertIn('voiceover (ONE string of 40–70 words',src);self.assertIn('reel_beats, voiceover, slides, brief and caption must be true to the evidence',src);self.assertIn('reel_beats, voiceover, brief',src)
        self.assertEqual(main.cliches(dict(base,voiceover='This is a groundbreaking result.')),['groundbreaking'])
        self.assertEqual(main.validate(dict(base,video_queries=['rocket launch',7]),ev)['video_queries'],['rocket launch'])
    def test_voice_engines_fall_back_in_order_and_can_be_switched_off(self):
        import sys
        v=main.voice
        for auto in ('','auto','kokoro','something'):  # the default never calls a hosted API, key or no key: nothing can be billed
            with patch.dict('os.environ',{'VOICEOVER':auto,'GEMINI_API_KEY':'k'}): self.assertEqual(v.engines(),['kokoro'])
        with patch.dict('os.environ',{'VOICEOVER':'gemini','GEMINI_API_KEY':'k'}): self.assertEqual(v.engines(),['gemini','kokoro'])  # opt-in, the local engine stays behind it
        for off in ('off','false','0','no'):
            with patch.dict('os.environ',{'VOICEOVER':off,'GEMINI_API_KEY':'k'}): self.assertEqual(v.engines(),[])
        calls=[]
        def broken(text,out): calls.append('gemini');raise RuntimeError('HTTP 429')
        def hosted(text,out): calls.append('kokoro');self.tone(out,0.6,21.0,[(2.0,2.4),(6.0,6.4),(11.0,11.4),(15.0,15.4),(17.0,17.4)]);return out,None,'Stand-in'
        with tempfile.TemporaryDirectory() as d, patch.dict('os.environ',{'VOICEOVER':'gemini','GEMINI_API_KEY':'k'}), patch.object(v,'align',side_effect=ImportError('no aligner here')):
            with patch.dict(v.ENGINES,{'gemini':broken,'kokoro':hosted}):
                got=v.synth(self.VO,Path(d));self.assertEqual(calls,['gemini','kokoro'])  # the first engine fails, the next one narrates
                self.assertEqual((got['engine'],got['timing'],len(got['words'])),('kokoro','estimated',v.word_count(self.VO)))
                self.assertLess(got['onset'],v.ONSET_MAX);self.assertAlmostEqual(got['seconds'],21.1,delta=0.2)  # the 0.6 s of silence before the first word is cut
                self.assertLess(v.onset(got['path']),0.05);self.assertEqual(v.check(got['words'],got['seconds'],28),[])  # speech starts on frame 1
                starts=[w[1] for w in got['words']];self.assertEqual(starts,sorted(starts));self.assertEqual(got['words'][0][1],0.0)
                # each sentence starts where its pause ends (2.4 s into the trimmed audio), not where a syllable count would guess
                second=next(i for i,w in enumerate(got['words']) if w[0].endswith('.'))+1;self.assertAlmostEqual(got['words'][second][1],2.4,delta=0.03)
                p=dict(self.P,voiceover=self.VO);said=main.pick_voice(p,Path(d))
                self.assertTrue(Path(said).exists());self.assertEqual(p['voice']['credit'],v.CREDIT);self.assertTrue(main.design.narration(p))
                with patch.dict('os.environ',{'VOICEOVER':'off'}):
                    calls.clear();q=dict(p);self.assertIsNone(main.pick_voice(q,Path(d)));self.assertEqual(calls,[]);self.assertNotIn('reel_voice',q);self.assertNotIn('voice',q)
                self.assertIsNone(main.pick_voice(dict(self.P),Path(d)))  # no script: nothing to say
            def slow(text,out): self.tone(out,0.0,60.0);return out,None,'Slow'
            def late(text,out): raise RuntimeError('HTTP 429')
            with patch.dict(v.ENGINES,{'gemini':late,'kokoro':slow}):  # an implausible read is refused, then the next engine fails too: music only, never an error
                self.assertIsNone(v.synth(self.VO,Path(d),limit=27));q=dict(self.P,voiceover=self.VO);self.assertIsNone(main.pick_voice(q,Path(d)))
                self.assertNotIn('reel_voice',q);self.assertEqual(main.design.plan(q),main.design.plan(self.P))  # the reel is cut exactly as before
            with patch.dict(sys.modules,{'kokoro_onnx':None}), patch.dict('os.environ',{'VOICEOVER':'kokoro'}): self.assertIsNone(v.synth(self.VO,Path(d)))  # engine not installed
            def quota(name): raise main.QuotaExceeded('tts')
            with patch.dict(v.ENGINES,{'gemini':hosted,'kokoro':late}): self.assertIsNone(v.synth(self.VO,Path(d),guard=quota))  # the daily guard is spent: the hosted engine is not called
    def test_engine_word_times_map_to_caption_words_with_numbers(self):
        v=main.voice
        toks=['TurnTag','hit','2,000','controllers.','Most','run','S7.'];counts=[2,1,2,1,1,1,2]
        g=[(round(i*0.3,2),round(i*0.3+0.25,2),x) for i,x in enumerate(['t','t','h','t','th','c.','m','r','e','s.'])]
        self.assertEqual(v.map_groups(toks,counts,g),[(0.0,0.55),(0.6,0.85),(0.9,1.45),(1.5,1.75),(1.8,2.05),(2.1,2.35),(2.4,2.95)])
        out=v.map_groups(toks,[1,1,2,1,1,1,2],g)  # the first sentence disagrees: it alone is spread by syllables, the second stays exact
        self.assertEqual(len(out),7);self.assertEqual(out[4:],[(1.8,2.05),(2.1,2.35),(2.4,2.95)]);self.assertEqual(out[0][0],0.0);self.assertAlmostEqual(out[3][1],1.75,places=2)
        self.assertIsNone(v.map_groups(toks,counts,[]))
        self.assertEqual(v.tokens('**2,000 controllers** hit.'),[('2,000',True),('controllers',True),('hit.',False)])
        self.assertGreater(v.syllables('2,000'),v.syllables('two'));self.assertEqual(v.syllables('firmware.'),2)
        self.assertEqual(v.check([['a',0,1,False]]*5,2.0),['too short'])
        self.assertTrue(v.check([[str(i),i*0.1,i*0.1,False] for i in range(60)],6.0))  # 600 words a minute is not speech
    def test_captions_follow_the_voice_and_cuts_follow_the_beat(self):
        d=main.design;p=dict(self.voiced(),reel_sync={'period':0.4686});v=p['reel_voice'];words=v['words']
        self.assertIs(d.narration(p),v);pages=d.pages(p)
        self.assertEqual((pages[0]['text'],pages[0]['start'],pages[0]['hits']),(d.hook_text(p),0.0,[(0.0,0,len(d.tokens(d.hook_text(p))))]))  # the hook is whole on frame 1
        first=next(i for i,w in enumerate(words) if w[0].endswith('.'))+1;spoken=words[first:];n=0
        for g in pages[1:]:
            toks=d.tokens(g['text']);self.assertLessEqual(len(toks),d.PAGE_WORDS+2);covered=0
            for t,a,b in g['hits']:
                self.assertEqual(a,covered);covered=b
                self.assertAlmostEqual(t,max(0,spoken[n+a][1]-d.CAPTION_LEAD),places=3)  # a word lands when it is spoken
                self.assertLessEqual(abs(round(t*d.FPS)/d.FPS-t),0.5/d.FPS+1e-6)  # ...to within half a frame
                if b-a>1: self.assertTrue(all(hl for _,hl in toks[a:b]))  # only a highlighted phrase lands as one hit
            self.assertEqual(covered,len(toks))
            self.assertEqual([w.lower() for w,_ in toks],[x[0].rstrip('.,;:').lower() for x in spoken[n:n+len(toks)]]);n+=len(toks)
            self.assertFalse(any(w.endswith(('.',',')) for w,_ in toks))
        self.assertEqual(n,len(spoken))  # every spoken word is shown once, in order
        self.assertEqual(len(d.captions(p)),sum(len(g['hits']) for g in pages));self.assertEqual(d.captions(p)[0][0],0.0)
        loose=d.pages(dict(p,reel_voice=dict(v,timing='estimated')))  # estimated word times: each page lands whole, at its phrase start
        self.assertEqual([g['text'] for g in loose],[g['text'] for g in pages]);self.assertTrue(all(len(g['hits'])==1 and g['hits'][0][1:]==(0,len(d.tokens(g['text']))) for g in loose))
        plan=d.plan(p);per=d.period(p);beat=0
        for s in plan:
            self.assertEqual(s['beat'],beat);self.assertEqual(s['frame'],round(beat*per*d.FPS));beat+=s['beats']  # every cut is on a beat of the track
        self.assertTrue(all(d.CUT_MIN-per<=s['beats']*per<=d.CUT_MAX+per for s in plan[:-1]));self.assertTrue(plan[-1]['end'])
        self.assertGreaterEqual(plan[-1]['frame']/d.FPS,v['seconds']);self.assertLess(plan[-1]['frame']/d.FPS,v['seconds']+0.1+per+0.02)  # the end card starts on the first beat after the last word
        self.assertAlmostEqual(d.reel_seconds(p),sum(s['frames'] for s in plan)/d.FPS,places=3);self.assertTrue(15<=d.reel_seconds(p)<=25)
        starts={round((g['start']+d.CAPTION_LEAD)/per) for g in pages[1:] if g['sentence']};self.assertGreaterEqual(len(starts&{s['beat'] for s in plan}),3)  # cuts sit at the beats nearest sentence starts
        # a damaged or over-long timing is ignored: the reel is planned as before
        for bad in ({'seconds':20,'words':words[:3]},{'seconds':20,'words':[['x',5,4,False]]*10},{'seconds':200,'words':words},'x',{'seconds':20,'words':[w[:2] for w in words]}):
            self.assertIsNone(d.narration(dict(p,reel_voice=bad)));self.assertEqual(d.plan(dict(self.P,reel_voice=bad)),d.plan(self.P))
        with patch.dict('os.environ',{'REEL_MAX_SECONDS':'45'}):
            long=self.voiced(40.0);self.assertTrue(d.narration(long));self.assertLessEqual(d.reel_seconds(long),45)
        self.assertIsNone(d.narration(self.voiced(40.0)));self.assertEqual(d.max_seconds(),30.0)  # default limit: 30 s
    def test_narrated_reel_renders_over_stock_clips_with_the_voice_on_top(self):
        d=main.design
        with tempfile.TemporaryDirectory() as tmp:
            t=Path(tmp);toks=main.voice.tokens(self.VO)[:12]
            p=dict(self.P,reel_voice={'seconds':4.0,'words':[[w,round(i/3,3),round(i/3+0.25,3),hl] for i,(w,hl) in enumerate(toks)]},voice={'ai':True,'credit':main.voice.CREDIT})
            self.tone(t/'voice.wav',0.0,4.0);clips=[]
            for i,(src,size) in enumerate((('testsrc2','640x360'),('mandelbrot','360x640'))):
                c=t/f'clip-{i+1}.mp4';main.subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','lavfi','-i',f'{src}=s={size}:r=30','-t','1.5','-pix_fmt','yuv420p',str(c)],check=True)
                clips.append({'path':c,'seconds':main.footage.probe(c)[0],'credit':f'Creator {i+1} on Pixabay'})
            frames=list(d.frames(p));self.assertEqual(len(frames),sum(s['frames'] for s in d.plan(p)));self.assertEqual(frames[0].size,(d.W,d.OV_H))
            self.assertTrue(frames[0].crop((0,d.REEL_TEXT_TOP-d.OV_TOP,d.W,d.OV_H-60)).getbbox())  # frame 1 already shows the hook
            video=main.render(p,t/'out','reel',None,clips,t)[0]
            self.assertEqual([c['credit'] for c in p['clips']],['Creator 1 on Pixabay','Creator 2 on Pixabay']);self.assertFalse(list(t.glob('reel-footage*')))
            main.add_music(p,video,t/'out',False,None,t/'voice.wav')
            self.assertTrue(main.has_audio(video));self.assertTrue(p['voice']);self.assertAlmostEqual(main.voice.duration(video),d.reel_seconds(p),delta=0.15)
            self.assertEqual(main.footage.probe(video)[1:],(1080,1920))
            self.assertIsNone(d.footage(p,[{'path':t/'missing.mp4','seconds':5}],t))  # no usable clip: the caller keeps the still photo
            with patch.object(main.music,'mix_voice',side_effect=RuntimeError('ffmpeg')):  # the voice cannot be mixed: music only, and no AI-voice claim
                q=dict(p);v2=main.render(q,t/'out2','reel',None);main.add_music(q,v2[0],t/'out2',False,None,t/'voice.wav')
                self.assertTrue(main.has_audio(v2[0]));self.assertNotIn('voice',q);self.assertNotIn('clips',q)
    def test_gemini_tts_follows_the_documented_request_and_falls_back(self):
        import base64,io,wave
        v=main.voice;buf=io.BytesIO()
        with wave.open(buf,'wb') as w: w.setnchannels(1);w.setsampwidth(2);w.setframerate(24000);w.writeframes(b'\x01\x00'*2400)
        audio=base64.b64encode(buf.getvalue()).decode()
        class R:
            def __init__(s,code,body=None): s.status_code=code;s.ok=code<400;s.body=body
            def json(s):
                if s.body is None: raise ValueError('no json')
                return s.body
        good=R(200,{'steps':[{'type':'model_output','content':[{'type':'audio','mime_type':'audio/wav','data':audio}]}]})
        blocked=R(200,{'steps':[{'type':'model_output','content':[]}]})  # a refused script: a reply without audio
        env={'VOICEOVER':'gemini','GEMINI_API_KEY':'k-secret-123','VOICE_GEMINI_NAME':'','GEMINI_VOICE':'','GEMINI_TTS_MODEL':'','VOICE_GEMINI_STYLE':''}
        with tempfile.TemporaryDirectory() as d, patch.dict('os.environ',env):
            out=Path(d)/'g.wav'
            with patch.object(v.requests,'post',return_value=good) as post:
                self.assertEqual(v.gemini(self.VO,out),(out,None,'Gemini Puck'));self.assertEqual(out.read_bytes()[:4],b'RIFF')
                self.assertEqual(post.call_count,1);url=post.call_args.args[0];kw=post.call_args.kwargs;body=kw['json']
                self.assertEqual(url,'https://generativelanguage.googleapis.com/v1beta/interactions');self.assertEqual(kw['headers'],{'x-goog-api-key':'k-secret-123'})
                self.assertNotIn('k-secret-123',url+main.json.dumps(body));self.assertEqual(kw['timeout'],(10,60))  # the key travels in the header only
                self.assertEqual(body['model'],'gemini-3.8-flash-tts');self.assertEqual(body['response_format'],{'type':'audio'});self.assertEqual(body['generation_config'],{'speech_config':[{'voice':'Puck'}]})
                part=body['input'][0]['content'][0];self.assertEqual((body['input'][0]['type'],part['type']),('user_input','text'))
                self.assertEqual(part['annotations'],[{'type':'speech_metadata','style':v.GEMINI_STYLE}]);self.assertLess(len(v.GEMINI_STYLE),400);self.assertNotIn('no pauses',v.GEMINI_STYLE)
                said=part['text'];self.assertNotIn('**',said);self.assertEqual(said.count('<short pause>'),1);self.assertIn('<short pause> Scans show',said)  # a beat before the last sentence
                self.assertIn('factory CONTROLLERS.',said);self.assertIn('2,000 CONTROLLERS',said);self.assertIn('STILL run',said)  # the key word of each highlighted phrase is stressed
                self.assertEqual(said.replace('<short pause> ','').lower(),v.plain(self.VO).lower())  # nothing but the checked script is spoken
                with patch.dict('os.environ',{'VOICE_GEMINI_NAME':'Charon'}): self.assertEqual(v.gemini(self.VO,out)[2],'Gemini Charon')
                with patch.dict('os.environ',{'VOICE_GEMINI_NAME':'Puck"; drop'}), self.assertRaises(ValueError): v.gemini(self.VO,out)
            self.assertEqual(v.gemini_script('It is **in it**. The **US** won. **GPT-5** lost again.'),'It is in it. The US won. <short pause> GPT-5 lost again.')  # short words, names and acronyms are never spelled out
            with patch.object(v.requests,'post',return_value=R(429,{'error':{'status':'RESOURCE_EXHAUSTED'}})) as post:  # quota: each model once, no retry, then the next engine
                with self.assertRaises(RuntimeError) as e: v.gemini(self.VO,out)
                self.assertIn('429',str(e.exception));self.assertIn('RESOURCE_EXHAUSTED',str(e.exception));self.assertEqual([c.kwargs['json']['model'] for c in post.call_args_list],v.GEMINI_TTS)
            with patch.object(v.requests,'post',side_effect=[R(429),good]) as post: self.assertEqual(v.gemini(self.VO,out)[2],'Gemini Puck');self.assertEqual(post.call_count,2)  # the lite model has its own quota
            with patch.object(v.requests,'post',return_value=R(400,{'error':{'status':'INVALID_ARGUMENT','message':'Unknown name "speech_config" for key k-secret-123 '+'x'*300}})), self.assertRaises(RuntimeError) as e: v.gemini(self.VO,out)
            self.assertIn('HTTP 400: INVALID_ARGUMENT Unknown name',str(e.exception));self.assertNotIn('k-secret-123',str(e.exception));self.assertLess(len(str(e.exception)),200)  # a wrong request says why in the log, without the key
            with patch.object(v.requests,'post',return_value=blocked), self.assertRaises(RuntimeError) as e: v.gemini(self.VO,out)
            self.assertIn('no audio',str(e.exception))
            with patch.object(v.requests,'post',side_effect=v.requests.Timeout('slow')), self.assertRaises(RuntimeError) as e: v.gemini(self.VO,out)
            self.assertIn('Timeout',str(e.exception))
            def local(text,path): self.tone(path,0.0,21.0,[(2.0,2.4),(6.0,6.4),(11.0,11.4),(15.0,15.4),(17.0,17.4)]);return path,None,'Kokoro stand-in'
            for reply in (R(429),blocked,v.requests.Timeout('slow')):  # quota, refusal, timeout: Kokoro narrates, and the key is in no log line
                side={'side_effect':reply} if isinstance(reply,Exception) else {'return_value':reply}
                with patch.object(v.requests,'post',**side), patch.dict(v.ENGINES,{'kokoro':local}), patch.object(v,'align',side_effect=ImportError('x')), self.assertLogs('beyond-known','INFO') as logs:
                    got=v.synth(self.VO,Path(d));self.assertEqual(got['engine'],'kokoro');self.assertNotIn('k-secret-123',' '.join(logs.output))
            with patch.dict('os.environ',{'VOICEOVER':'auto'}), patch.object(v.requests,'post') as post, patch.dict(v.ENGINES,{'kokoro':local}), patch.object(v,'align',side_effect=ImportError('x')):
                v.synth(self.VO,Path(d));post.assert_not_called()  # without VOICEOVER=gemini nothing hosted is ever called
    def test_alignment_maps_what_was_heard_to_the_script(self):
        v=main.voice
        toks=['TurnTag','hit','2,000','controllers','in','6','countries.','It’s','still','there.']
        heard=[(0.0,0.3,' Turn'),(0.3,0.6,' tag'),(0.6,0.8,' hit'),(0.8,1.1,' two'),(1.1,1.5,' thousand'),(1.5,2.0,' controllers'),(2.0,2.1,' in'),(2.4,2.9,' countries.'),(3.4,3.6," It's"),(3.6,3.9,' still'),(3.9,4.3,' there.')]
        times,share=v.match(toks,heard)
        self.assertEqual(times[0],(0.0,0.6));self.assertEqual(times[1],(0.6,0.8));self.assertEqual(times[2],(0.8,1.5));self.assertEqual(times[3],(1.5,2.0))  # a name heard in two parts, a number heard as words
        self.assertTrue(2.1<=times[5][0]<times[5][1]<=2.4);self.assertEqual(times[6],(2.4,2.9));self.assertEqual(times[7],(3.4,3.6))  # the word that was not heard takes the gap; "It’s" matches "It's"
        self.assertEqual(len(times),len(toks));self.assertEqual([a for a,_ in times],sorted(a for a,_ in times));self.assertGreaterEqual(share,0.9)
        self.assertLess(v.match(toks,[(i*0.3,i*0.3+0.2,w) for i,w in enumerate('the weather will be fine tomorrow says the forecast'.split())])[1],v.ALIGN_MIN)  # other words: not this script
        self.assertEqual(v.match(toks,[]),(None,0.0));self.assertEqual(v.say(2000),['two','thousand']);self.assertEqual(v.say(46),['forty','six'])
        # pauses found in the audio pin the sentence starts: the aligner put "It’s" 0.3 s late, the pause says where it really starts
        pinned=v.pin([(0.0,0.5),(0.5,1.0),(1.9,2.2),(2.2,2.6)],['Scans','ran.','It’s','there.'],[(1.02,1.6)],3.0)
        self.assertEqual(pinned[2][0],1.6);self.assertEqual(pinned[1],(0.5,1.02));self.assertEqual(pinned[3][0],2.2)
        self.assertEqual(v.pin([(0.5,0.4),(0.3,9.0)],['a','b'],[],2.0),[(0.5,0.52),(0.5,2.0)])  # in order, inside the audio, never empty
        with tempfile.TemporaryDirectory() as d:
            self.tone(Path(d)/'a.wav',0.0,3.0)
            with patch.object(v,'force',return_value=([(i*0.3,i*0.3+0.2) for i in range(len(toks))],0.11)), self.assertRaises(v.Mismatch): v.align(Path(d)/'a.wav',toks)  # the audio says something else: refused
            with patch.object(v,'force',return_value=([(i*0.3,i*0.3+0.2) for i in range(len(toks))],0.9)): self.assertEqual(len(v.align(Path(d)/'a.wav',toks)[0]),len(toks))
            n=v.word_count(self.VO)
            def hosted(text,out): self.tone(out,0.0,21.0);return out,None,'Hosted'
            with patch.dict(v.ENGINES,{'gemini':hosted}), patch.object(v,'align',return_value=([(round(i*0.3,3),round(i*0.3+0.25,3)) for i in range(n)],0.93)):
                got=v.synth(self.VO,Path(d),order=['gemini']);self.assertEqual((got['timing'],len(got['words'])),('aligned',n))
                p=dict(self.P,voiceover=self.VO,reel_voice={'seconds':got['seconds'],'words':got['words'],'timing':got['timing']})
                self.assertTrue(any(len(g['hits'])>1 for g in main.design.pages(p)[1:]));self.assertTrue(main.design.lit(p))  # aligned audio is captioned word by word, like the engine's own times
            with patch.dict(v.ENGINES,{'gemini':hosted}), patch.object(v,'align',side_effect=v.Mismatch('the audio does not match the script')): self.assertIsNone(v.synth(self.VO,Path(d),order=['gemini']))  # a voice that said something else is never used
            with patch.dict(v.ENGINES,{'gemini':hosted}), patch.object(v,'align',side_effect=ValueError('model.bin: checksum mismatch')): self.assertEqual(v.synth(self.VO,Path(d),order=['gemini'])['timing'],'estimated')  # a broken aligner costs precision, not the voice
    def test_kokoro_reads_like_a_narrator_not_in_one_flat_run(self):
        v=main.voice;plan=v.prosody(self.VO,1.15);toks=v.tokens(self.VO)
        self.assertEqual(len(plan),6);self.assertEqual([x['words'] for x in plan],v.sentence_spans(toks));self.assertEqual(' '.join(x['text'] for x in plan),v.plain(self.VO))
        speeds=[x['speed'] for x in plan];self.assertEqual(max(speeds),speeds[0]);self.assertEqual(min(speeds),speeds[-1])  # the hook is the fastest sentence, the reveal the slowest
        self.assertAlmostEqual(sum(x['speed']*(x['words'][1]-x['words'][0]) for x in plan)/len(toks),1.15,delta=0.01)  # the pace asked for, on average
        self.assertTrue(all(abs(a['speed']-b['speed'])>0.01 or abs(a['pitch']-b['pitch'])>0.01 for a,b in zip(plan,plan[1:])))  # no two neighbours read alike
        self.assertGreaterEqual(len({x['pitch'] for x in plan}),4);self.assertTrue(all(0.95<=x['pitch']<=1.05 for x in plan));self.assertEqual(plan[0]['pitch'],max(x['pitch'] for x in plan))
        pauses=[x['pause'] for x in plan];self.assertEqual(pauses[-1],0.0);self.assertTrue(all(q>=0.15 for q in pauses[:-1]));self.assertEqual(max(pauses),pauses[-2]);self.assertGreater(pauses[-2],2*pauses[1])  # real pauses, the longest before the last sentence
        plain=v.prosody('The probe went quiet. Engineers sent one more command to a backup radio that had slept for decades. It **answered them**. Nobody expected that.')
        self.assertLess(plain[2]['speed'],plain[1]['speed'])  # a short sentence with a highlighted phrase is slower than a long plain one
        self.assertGreater(v.prosody('It is gone. Why did it go? Nobody knows that. We wait.')[1]['pause'],v.PAUSE)  # a question is left hanging a little longer
        self.assertEqual(len(v.prosody('One sentence only')),1);self.assertEqual(v.prosody('One sentence only')[0]['pause'],0.0)
    def test_narrated_reel_edit_stat_cards_active_word_sfx_and_shots(self):
        d=main.design;p=dict(self.voiced(),reel_sync={'period':0.4686});v=p['reel_voice'];pages=d.pages(p);plan=d.plan(p);per=d.period(p)
        # the active word: lit from the frame it is spoken until the next word lands, one stretch of a page at a time
        lit=d.lit(p);self.assertEqual(len(lit),sum(len(g['hits']) for g in pages[1:]))
        for n,g in enumerate(pages[1:],1):
            mine=[x for x in lit if x[2]==n];self.assertEqual([(a,b) for *_,a,b in mine],[(a,b) for _,a,b in g['hits']])
            for (on,off,*_),(t,a,b) in zip(mine,g['hits']): self.assertEqual(on,round(t*d.FPS));self.assertGreater(off,on)
            for x,y in zip(mine,mine[1:]): self.assertEqual(x[1],y[0])  # the highlight moves on exactly when the next word lands
            self.assertLessEqual(mine[-1][1],max(mine[-1][0]+len(d.SLAM),round((g['ends'][-1]+d.ACTIVE_HOLD)*d.FPS)))
            if n+1<len(pages): self.assertLessEqual(mine[-1][1],max(mine[-1][0]+len(d.SLAM),round(pages[n+1]['start']*d.FPS)))
        self.assertEqual(d.lit(dict(p,reel_voice=dict(v,timing='estimated'))),[]);self.assertEqual(d.lit(self.P),[])
        frames=list(d.frames(p));shown=d.display_pages(p)
        self.assertEqual([g['text'] for g in shown],d.beats(p))  # use the separate editorial copy, not transcript fragments
        for g in shown[1:]:
            frame=round(g['start']*d.FPS)
            self.assertNotEqual(frames[frame-1].tobytes(),frames[frame].tobytes())  # each full phrase arrives on its narration turn
        # Transcript alignment can still identify a spoken statistic for timing and diagnostics.
        stats=[g for g in pages if g['stat']];self.assertEqual(len(stats),1);self.assertEqual([w for w,_ in d.tokens(stats[0]['text'])],['2,000','controllers']);self.assertEqual(stats[0]['hits'][0][1:],(0,1))
        self.assertEqual(d._count_up('2,000')[-1],'2,000');self.assertEqual(len(d._count_up('2,000')),7);self.assertEqual(d._count_up('6'),['6']);self.assertEqual(d._count_up('$4.5'),['$4.5'])  # it counts up, and always ends on the figure that was said
        ups=[int(x.replace(',','')) for x in d._count_up('2,000')];self.assertEqual(ups,sorted(ups))
        card=main.Image.new('RGBA',(d.W,d.H_REEL),(0,0,0,0));d._stat_text(card,stats[0]);ink=card.getchannel('A').point(lambda x:255 if x>200 else 0).getbbox()
        self.assertTrue(d.M-4<=ink[0] and ink[2]<=d.M+d.REEL_TEXT_W+4 and d.REEL_TEXT_TOP-4<=ink[1] and ink[3]<=d.REEL_SAFE_BOTTOM)  # inside the same safe zone
        words=[[w,i*0.4,i*0.4+0.3,False] for i,w in enumerate('Launch slipped again. It moved to 2027 for Artemis 3 crews. About 40 percent of parts failed tests. Only 5 passed.'.split())]
        years=d.pages(dict(self.P,reel_voice={'seconds':9.0,'words':words}));self.assertEqual([d.tokens(g['text'])[0][0] for g in years if g['stat']],['40'])  # a year or a name's number is no statistic; a figure with nothing after it is no card
        self.assertEqual(next(g for g in years if g['stat'])['stat'],2)  # "40 percent" is one figure
        # sound effects at decision points only; transcript stat timings are not visual beat cards
        cues=d.sfx_cues(p);kinds=[k for _,k in cues];cuts=[s['frame']/d.FPS for s in plan];starts=d.sentence_starts(p)
        self.assertEqual(cues[0],(0.0,'impact'));self.assertEqual(kinds.count('impact'),1);self.assertEqual(kinds.count('riser'),1);self.assertEqual(kinds.count('hit'),1)
        self.assertIn((round(plan[-1]['frame']/d.FPS,3),'whoosh'),cues)
        self.assertIn((round(plan[-1]['frame']/d.FPS+d.end_follow_delay_beats(plan[-1])*per,3),'hit'),cues)
        self.assertIn((starts[-1],'riser'),cues);self.assertNotIn((round(stats[0]['start'],3),'hit'),cues)
        whoosh=[t for t,k in cues if k=='whoosh'];self.assertTrue(all(any(abs(t-c)<1e-3 for c in cuts[1:]) for t in whoosh))  # a whoosh is always on a cut
        self.assertTrue(all(any(abs(t-x)<=per/2+0.13 for x in starts[1:]) for t in whoosh[:-1]));self.assertTrue(all(b-a>=2.0 for a,b in zip(whoosh,whoosh[1:])))  # ...one that opens a sentence, never a flurry
        self.assertLess(len(whoosh),len(cuts)-1);self.assertEqual(d.sfx_cues(self.P),[])  # not every cut gets one; a reel without a voice has none
        fx=main.sfx;spots=fx.place(cues,d.reel_seconds(p));self.assertEqual(len(spots),len(cues))
        self.assertEqual(dict((k,st) for st,k in spots)['riser'],round((starts[-1]-fx.LEAD['riser'])*fx.RATE))  # the riser ends on the reveal; a whoosh peaks on its cut
        self.assertEqual(fx.place([(0.05,'whoosh'),(99.0,'impact'),(1.0,'laser')],10.0),[])
        with tempfile.TemporaryDirectory() as t:
            import wave,array
            out=fx.build([(0.0,'impact'),(1.0,'whoosh'),(2.5,'riser'),(1.6,'hit')],3.0,Path(t)/'fx.wav')
            with wave.open(str(out)) as w: self.assertEqual((w.getframerate(),w.getnchannels(),w.getnframes()),(fx.RATE,1,3*fx.RATE));a=array.array('h',w.readframes(w.getnframes()))
            peak=lambda t0,t1:max(abs(x) for x in a[int(t0*fx.RATE):int(t1*fx.RATE)])/32767
            self.assertAlmostEqual(peak(0,0.5),fx.LEVEL['impact'],delta=0.03);self.assertAlmostEqual(peak(0.9,1.1),fx.LEVEL['whoosh'],delta=0.03);self.assertEqual(peak(0.6,0.8),0.0)  # silent between the cues
            self.assertLess(max(fx.LEVEL.values()),0.5);self.assertEqual(out.read_bytes(),fx.build([(0.0,'impact'),(1.0,'whoosh'),(2.5,'riser'),(1.6,'hit')],3.0,Path(t)/'fx2.wav').read_bytes())  # under the voice, and the same every time
            self.assertIsNone(fx.build([],3.0,Path(t)/'none.wav'))
            with patch.dict('os.environ',{'REEL_SFX':'off'}): self.assertFalse(fx.enabled())
        # camera: punch-ins on key words, away from the cuts; the end card returns to the opening shot
        punch=d.punches(p);self.assertTrue(punch);self.assertTrue(all(abs(t-c)>=0.45 for t in punch for c in cuts));self.assertTrue(all(b-a>=1.2 for a,b in zip(punch,punch[1:])))
        zoom,pan,_=d._camera(p);self.assertTrue(zoom.startswith(f'min({d.ZOOM_MAX},'));self.assertEqual(zoom.count('gte(t,'),len(punch));self.assertEqual(d.punches(self.P),[])
        self.assertTrue(all(d.CUT_MIN-per<=s['beats']*per<=d.CUT_MAX+per for s in plan[:-1]));self.assertLessEqual(d.CUT_MAX,3.0)  # something changes every 1.5-3 s
        # footage follows the narration: a sentence's own clip plays while it is spoken
        clips=[{'shot':[0]},{'shot':[1]},{'shot':[2]},{'shot':[4,5]}];order=d.shots(p,clips);self.assertEqual(len(order),len(plan));self.assertEqual(order[0],0);self.assertEqual(order[-1],order[0])
        for k,s in enumerate(plan[:-1]):
            sent=max(i for i,x in enumerate(starts) if x<=s['frame']/d.FPS+0.25)
            if sent!=3: self.assertIn(sent,clips[order[k]]['shot'],k)
        self.assertEqual(d.shots(p,[{},{},{}]),[k%3 for k in range(len(plan))]);self.assertEqual(d.shots(self.P,clips),[k%4 for k in range(len(d.plan(self.P)))])  # untagged clips and voiceless reels: in turn, as before
        f=main.footage;found=[{'url':f'u{i}','_query':q} for i,q in enumerate(['robots','robots','circuit board','ocean','server lights'])]
        picked=f.by_shot(found,['robots','circuit board','robots','nothing here','server lights'])
        self.assertEqual([(r['url'],r.get('_shot')) for r in picked],[('u0',[0,2]),('u2',[1]),('u4',[4]),('u1',None),('u3',None)])
        # end to end: six searches, one of them with far more (and better-matching) clips than the others; every sentence still gets its own clip
        asked=['factory robots','circuit board','control room','water plant','server lights','night city'];stock={q:2 for q in asked};stock['factory robots']=15
        def search(q,page_size=20): return [{'url':f"https://cdn.pixabay.com/video/{q.replace(' ','-')}-{i}.mp4",'width':1080,'height':1920,'size':5_000_000,'seconds':8,'thumbnail':'','title':q+(' factory malware' if q=='factory robots' else ''),'creator':f'C {q}',
                                             'foreign_landing_url':'https://pixabay.com/videos/id-1/','source':'pixabay','license':'pixabay','tags':[]} for i in range(stock.get(q,0))]
        seen=[]
        def judge(cands): seen.append([c['_query'] for c in cands]);return list(range(len(cands)))
        def dl(url,path,budget=0): Path(path).write_bytes(b'x');return 1000
        with tempfile.TemporaryDirectory() as t, patch.object(f,'pixabay_videos',side_effect=search), patch.object(f,'pexels_videos',return_value=[]), patch.object(f,'download',side_effect=dl), patch.object(f,'probe',return_value=(8.0,1080,1920)):
            got=f.choose(asked+['photo fallback'],'Factory malware',t,judge=judge,count=f.MAX_SHOTS,shots=asked)
            self.assertEqual({q:seen[0].count(q) for q in asked},{q:2 for q in asked})  # the judge sees two clips of every sentence's search, not twelve factory robots
            self.assertEqual(len(got),6);self.assertEqual([c['shot'] for c in got],[[0],[1],[2],[3],[4],[5]]);self.assertEqual([c['query'] for c in got],asked)
            self.assertEqual(d.shots(dict(p),got)[0],0)
            plain=f.choose(asked,'Factory malware',t,judge=judge,count=3);self.assertEqual(len(plain),3);self.assertTrue(all('shot' not in c for c in plain))  # without a narration: as before
    def test_stock_clips_are_filtered_ranked_and_fall_back_to_the_photo(self):
        f=main.footage
        def hit(i,tags,w=1080,h=1920,secs=8,user='Ann',size=9_000_000):
            return {'id':i,'pageURL':f'https://pixabay.com/videos/id-{i}/','tags':tags,'duration':secs,'user':user,
                    'videos':{'large':{'url':f'https://cdn.pixabay.com/video/{i}_large.mp4','width':w*2,'height':h*2,'size':size*4,'thumbnail':f'https://cdn.pixabay.com/video/{i}_large.jpg'},
                              'medium':{'url':f'https://cdn.pixabay.com/video/{i}_medium.mp4','width':w,'height':h,'size':size,'thumbnail':f'https://cdn.pixabay.com/video/{i}_medium.jpg'},
                              'tiny':{'url':f'https://cdn.pixabay.com/video/{i}_tiny.mp4','width':w//4,'height':h//4,'size':size//9,'thumbnail':''}}}
        hits=[hit(1,'factory, robot, machine'),hit(2,'factory, worker, man'),hit(3,'factory, logo, intro'),hit(4,'machine, watermark'),hit(5,'factory, machine',secs=2),
              hit(6,'factory, machine, industry',w=1920,h=1080,user='Bo'),hit(7,'factory, machine',w=640,h=360),hit(8,'ocean, waves',secs=40,user='Cy'),hit(9,'factory, robot',secs=90)]
        hits[5]['videos']['large']['url']='https://evil.example/6_large.mp4'
        class R:
            ok=True
            def __init__(s,j): s.j=j
            def raise_for_status(s): pass
            def json(s): return s.j
        with patch.dict('os.environ',{'PIXABAY_API_KEY':'k','PEXELS_API_KEY':'','REEL_VIDEO':''}), patch.object(f.requests,'get',return_value=R({'hits':hits})) as get:
            self.assertTrue(f.enabled(True));self.assertFalse(f.enabled(False))
            c=f.candidates(['factory machine'],'Factory malware')
            self.assertEqual(get.call_args.args[0],'https://pixabay.com/api/videos/');self.assertEqual(get.call_args.kwargs['params']['safesearch'],'true')
            got=[x['url'].rsplit('/',1)[-1] for x in c]
            self.assertEqual(got[0],'1_medium.mp4')  # portrait, sharp, on topic; the 1080x1920 file, not the 4K one
            self.assertEqual(set(got),{'1_medium.mp4','6_medium.mp4','8_medium.mp4'})  # people, logos, watermarks, too short, too long, too small: all dropped; the off-site 4K file is never taken
            self.assertEqual(f.credit(c[0]),'Ann on Pixabay')
            def dl(url,path,budget=0): Path(path).write_bytes(b'x');return 1000
            with tempfile.TemporaryDirectory() as d, patch.object(f,'download',side_effect=dl), patch.object(f,'probe',return_value=(8.0,1080,1920)):
                out=f.choose(['factory machine'],'Factory malware',d,judge=lambda cands:[1,0,1])
                self.assertEqual(len(out),2);self.assertEqual(out[0]['chosen_by'],'ai');self.assertEqual(out[0]['landing'],'https://pixabay.com/videos/id-6/');self.assertTrue(Path(out[0]['path']).exists())
                self.assertEqual(f.choose(['factory machine'],'Factory malware',d,judge=lambda cands:[]),[])  # the AI finds nothing fitting: still photo
                self.assertEqual(f.choose(['factory machine'],'Factory malware',d,judge=lambda cands:[0]),[])  # one clip is not a sequence
                def boom(cands): raise RuntimeError('ai down')
                self.assertEqual(len(f.choose(['factory machine'],'Factory malware',d,judge=boom)),2)  # no verdict: clear keyword matches only
                for old in Path(d).glob('clip-*'): old.unlink()
                with patch.object(f,'probe',side_effect=ValueError('unusable video')):
                    self.assertEqual(f.choose(['factory machine'],'Factory malware',d,judge=lambda cands:[0,1]),[]);self.assertFalse(list(Path(d).glob('clip-*')))  # broken downloads are removed
            with patch.dict('os.environ',{'REEL_VIDEO':'off'}): self.assertFalse(f.enabled(True))
        with patch.dict('os.environ',{'PIXABAY_API_KEY':'','PEXELS_API_KEY':''}):
            self.assertFalse(f.enabled(True));self.assertEqual(f.pixabay_videos('x'),[]);self.assertEqual(f.pexels_videos('x'),[]);self.assertEqual(f.choose(['x'],'x','.'),[])
        for ok in ('https://cdn.pixabay.com/video/a.mp4','https://videos.pexels.com/video-files/1/a.mp4'): self.assertTrue(f.allowed(ok))
        for bad in ('http://cdn.pixabay.com/a.mp4','https://pixabay.com.evil.example/a.mp4','https://evil.example/pixabay.com/a.mp4','https://user@cdn.pixabay.com/a.mp4','https://cdn.pixabay.com:8443/a.mp4','','file:///etc/passwd'): self.assertFalse(f.allowed(bad),bad)
        class V:
            url='https://cdn.pixabay.com/video/a.mp4';history=[];headers={'content-type':'video/mp4','content-length':'100'}
            def __init__(s,chunks,**k): s.chunks=chunks;s.__dict__.update(k)
            def __enter__(s): return s
            def __exit__(s,*a): pass
            def raise_for_status(s): pass
            def iter_content(s,n): return iter(s.chunks)
        mp4=b'\x00\x00\x00\x18ftypmp42'+b'0'*100
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/'c.mp4'
            with patch.object(f.requests,'get',return_value=V([mp4])) as get:
                self.assertEqual(f.download(V.url,out),len(mp4));self.assertEqual(get.call_args.kwargs['timeout'],(10,30))
                with self.assertRaises(ValueError): f.download('https://evil.example/a.mp4',out)
            for resp in (V([mp4]*3),V([b'<html>not a video</html>']),V([mp4],url='https://evil.example/a.mp4'),V([mp4],headers={'content-type':'text/html'}),V([mp4],headers={'content-type':'video/mp4','content-length':str(10**9)})):
                with patch.object(f.requests,'get',return_value=resp), self.assertRaises(ValueError): f.download(V.url,out,budget=200)
    def test_clips_and_ai_voice_are_credited_and_the_reel_gets_the_ai_label(self):
        p=dict(self.P,caption='Text',headline='Head',clips=[{'credit':'Ann on Pixabay'},{'credit':'Bo on Pexels'},{'credit':'Ann on Pixabay'}],voice={'ai':True,'credit':main.voice.CREDIT})
        lines=main.credit_lines(p)
        self.assertIn('Reel footage: Ann on Pixabay, Bo on Pexels, cropped, recoloured, text added',lines);self.assertIn('Reel narration: AI-generated voice',lines)
        cap=main.caption(p);self.assertIn('Reel narration: AI-generated voice',cap);self.assertLessEqual(len(cap),main.IG_CAPTION_LIMIT)
        self.assertEqual(main.credit_lines(dict(self.P)),[l for l in lines if not l.startswith('Reel ')])  # no voice, no clips: no such credit
        self.assertEqual(main.ai_label(p,'reel'),{'is_ai_generated':'true'});self.assertEqual(main.ai_label(p,'carousel'),{});self.assertEqual(main.ai_label(self.P,'reel'),{})
        with patch.dict('os.environ',{'IG_AI_LABEL':'false'}): self.assertEqual(main.ai_label(p,'reel'),{})
        sent=[];refuse=[False]
        def ig(method,path,params):
            sent.append(params)
            if params.get('is_ai_generated') and refuse[0]: raise main.IGError('(#100) Invalid parameter is_ai_generated',100,400)
            return {'id':'c1','status_code':'FINISHED'}
        with patch.dict('os.environ',{'IG_USER_ID':'123','IG_ACCESS_TOKEN':'t','IG_API_VERSION':'v27.0'}), patch.object(main,'ig',ig), patch.object(main,'wait_container'), patch.object(main.review,'notify') as note:
            main.create_container(['https://media.example/r.mp4'],'reel','Cap',None,main.ai_label(p,'reel'))
            self.assertEqual(sent[-1]['is_ai_generated'],'true');self.assertEqual(sent[-1]['media_type'],'REELS');note.assert_not_called()
            refuse[0]=True;sent.clear();cid=main.create_container(['https://media.example/r.mp4'],'reel','Cap',{'is_paid_partnership':'true'},main.ai_label(p,'reel'))
            self.assertEqual(cid,'c1');self.assertEqual(len(sent),2);self.assertNotIn('is_ai_generated',sent[-1]);self.assertEqual(sent[-1]['is_paid_partnership'],'true')  # refused: posted without it, the owner is told
            self.assertIn('AI info',note.call_args.args[0])
            sent.clear();main.create_container(['https://media.example/r.mp4'],'reel','Cap');self.assertNotIn('is_ai_generated',sent[-1])
    def test_voiced_mix_ducks_the_music_under_the_voice(self):
        import array
        m=main.music
        with tempfile.TemporaryDirectory() as tmp:
            t=Path(tmp);self.tone(t/'voice.wav',0.0,2.0);m.synth(t/'bed.mp3',4.0)
            main.subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','lavfi','-i','color=c=black:s=180x320:r=30','-t','4','-pix_fmt','yuv420p',str(t/'v.mp4')],check=True)
            m.mix(t/'v.mp4',t/'bed.mp3',4.0,t/'o.mp4',voice=t/'voice.wav')
            self.assertTrue(main.has_audio(t/'o.mp4'));self.assertAlmostEqual(main.voice.duration(t/'o.mp4'),4.0,delta=0.1)
            level=lambda af:array.array('f',main.subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-i',str(t/'o.mp4'),'-af',af+',aeval=abs(val(0)):c=same,lowpass=f=15,aresample=100','-ac','1','-f','f32le','-'],capture_output=True,check=True).stdout)
            all_=level('anull');mean=lambda e,a,b:sum(e[a:b])/(b-a)
            self.assertGreater(mean(all_,30,180),1.8*mean(all_,250,340))  # the stretch with the voice is clearly louder than the music playing on alone after it
            self.assertLess(main.voice.onset(t/'o.mp4'),main.voice.ONSET_MAX)  # sound from the first frame
    def test_cloud_checkout_includes_every_module_and_font(self):
        root=Path(main.__file__).parent;listed=(root/'.github/workflows/daily.yml').read_text(encoding='utf-8')
        for mod in ('main','store','media','review','images','music','credits','design','hashtags','voice','footage','sfx'): self.assertIn(f'\n            {mod}.py\n',listed.replace('\r',''),mod)
        self.assertIn('fonts/',listed);self.assertTrue((root/'fonts/Anton-Regular.ttf').exists() and (root/'fonts/Anton-OFL.txt').exists())
        self.assertEqual(Path(main.design.font(40,'display').path).name,'Anton-Regular.ttf')
    def test_workflow_passes_the_voice_and_footage_settings(self):
        root=Path(main.__file__).parent;listed=(root/'.github/workflows/daily.yml').read_text(encoding='utf-8').replace('\r','');example=(root/'.env.example').read_text(encoding='utf-8').replace('\r','')
        for var in ('VOICEOVER','VOICE_NAME','VOICE_SPEED','VOICE_GEMINI_NAME','GEMINI_TTS_MODEL','REEL_SFX','REEL_END_LINE','REEL_VIDEO','REEL_MAX_SECONDS','IG_AI_LABEL'):
            self.assertIn(f'{var}: ${{{{ vars.{var} }}}}',listed,var);self.assertIn(f'\n{var}=',example,var)
        self.assertIn('PEXELS_API_KEY: ${{ secrets.PEXELS_API_KEY }}',listed);self.assertIn('\nPEXELS_API_KEY=',example)
        self.assertIn('requirements-voice.txt',listed);self.assertIn('VOICE_MODEL_DIR',listed);self.assertRegex(listed,r'uses: actions/cache@[0-9a-f]{40}')
        self.assertIn('requirements-align.txt',listed);self.assertIn('VOICE_ALIGN_DIR',listed);self.assertIn("vars.VOICEOVER == 'gemini'",listed)  # the aligner is installed only for the engine that needs it
        self.assertIn('faster-whisper',(root/'requirements-align.txt').read_text(encoding='utf-8'));self.assertIn(main.voice.WHISPER_BASE.rstrip('/').rsplit('/',1)[-1][:8],listed)  # the cache key names the pinned revision
        self.assertTrue((root/'requirements-voice.txt').exists());self.assertNotIn('kokoro',(root/'requirements.txt').read_text(encoding='utf-8'))  # the voice engine is an extra: a failed install never stops the day
if __name__=='__main__': unittest.main()
