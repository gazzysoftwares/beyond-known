# Viral quality: writing, reels, visuals, music, measurement

> **Implementation update (13 Dec 2026):** This is the original design record, not the current runtime
> contract. The shipped narrated Reel is typically 15–25 seconds; its spoken narration stays in audio,
> while concise, fact-checked editorial beats appear at sentence turns. Neither the narration nor its
> editorial beats asks for a follow; the rendered end card closes on “The story goes further” and lands a
> configured, animated follow button.
> See `README.md` for current behavior and `DEPLOYMENT.md` for live
> settings. Performance guidance is format-specific and directional; it must not treat one Reel and one
> carousel as independent evidence for a story-level niche trend. Niche scores use per-reach engagement
> and average the available formats within each story; creative guidance remains split by format.

**Goal:** turn each daily post from an accurate newswire summary into one people stop for, finish,
save and send to a friend, while staying the account that gets the facts right. The user handed
every call to Claude ("think like a pro creator / strategist and decide").

**What Instagram rewards (2025–26):** watch time and completion on reels (the first 1–2 seconds
decide the scroll), and sends (DM shares) per reach, the strongest signal for reaching
non-followers. Saves matter for carousels. Captions are searchable, so keywords in them help.

## Decisions

1. **Writing: truthful hooks.**
   - The charter's "no sensational hooks / engagement bait" line becomes: hooks must be true,
     specific and paid off by the post. Misleading, exaggerated or unfulfilled hooks are still
     banned. The two-source rule and the fact-check gate are unchanged.
   - Topic choice adds `share_score`: would a curious person send this to a friend? Surprising,
     concrete, visual or personally relevant stories win among those with good evidence.
   - New fields:
     - `hook`: 3–9 words, the scroll-stopper on the cover and the reel's first frame.
     - `reel_beats`: 4–5 lines of at most 48 chars, the on-screen script.
     - `**highlight**` marks in headings, coloured lime.
   - The carousel arc runs hook, what happened, the surprising detail, why it matters to you,
     what's still unknown, then a share/save slide.
   - The caption's first line is the hook, followed by a save/send prompt; credits stay.
   - The fact-check covers every text field, not just slides and caption.
2. **Reels: short and moving.**
   - 10–16 seconds in total.
   - The hook is on screen from frame 1, with no title card and no fade from black.
   - Text appears beat by beat over a continuously moving image.
   - On narrated reels, show the concise, fact-checked `reel_beats` as complete editorial statements
     at the narration's sentence turns. Keep the voiceover as audio; do not display it as karaoke captions.
   - The last beat is a short follow line, so the reel loops cleanly.
   - Each beat's length comes from its word count, so the video and music lengths stay the same.
3. **Visuals: a stronger system in the same palette.**
   - Bundled OFL fonts: Inter (Black/ExtraBold/SemiBold/Medium) and JetBrains Mono.
   - Bigger type, lime highlights and the full canvas.
   - A small handle watermark replaces the repeated top logo, so screenshots and shares carry
     the name.
   - A swipe cue on the cover, slide-progress dots, and a final share/save slide.
4. **Music: energy, not meditation.**
   - Moods ask for driving or cinematic instrumental music suited to a fast reel.
   - The library pick prefers higher-energy tracks.
   - Louder mix (−14 LUFS, Instagram's norm) and a short fade-in.
5. **Measurement.**
   - Insights failures log Meta's error body.
   - Metrics are retried one by one, so one unsupported metric doesn't lose the rest.
   - The performance loop then has real data to choose niches from.

## Non-goals

- Paid voice-over, music or stock.
- Fake trends.
- Weaker sourcing.
- Instagram's licensed in-app audio (the API can't attach it).

## Constraints

- Free tiers only.
- The workflow uses sparse checkout, so `fonts/` must be listed in it.
- Stored drafts lack the new fields, so every new field has a fallback.
- The Groq fallback has a small token budget.
- AI calls stay inside the daily request guard. A fact-check rejection adds one rewrite and one re-check, so up to 2 extra calls.

## Builder's calls

- Exact layouts and sizes.
- Beat timing constants.
- Track scoring.
