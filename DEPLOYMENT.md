# Deploying Beyond Known for free (GitHub Actions + Supabase)

No VPS, no credit card, no paid plan, and no polling process. Three short GitHub Actions runs a day
make a draft, send it to you on Telegram for approval, post what you approved, write all state to
Supabase, delete temporary media, and exit.

```
GitHub Actions (backup cron 04:40 / 13:38 / 16:30 UTC + manual dispatch; Cloudflare primary dispatches at 04:25 / 13:23 / 15:47 UTC; 20-min timeout, one run at a time)
  └─ python main.py run
       ├─ preflight: config, fonts, FFmpeg            (before claiming the day, so no attempt is wasted)
       ├─ publish drafts you APPROVED (exact uploaded files) · expire unanswered drafts (REVIEW_HOURS=36)
       ├─ Supabase Postgres (Data API, secret key)    jobs · runs · quota_usage · media_objects · analytics · run_events
       │    ├─ bk_claim_job()    atomic per-day lease lock (no double runs)
       │    └─ bk_consume_quota() atomic free-tier counters
       ├─ Telegram public previews of 16 channels (leads) + 23 science / tech / cybersecurity RSS feeds
       │    (evidence, ranked so stories covered by several sites come first)
       ├─ Instagram results per niche → repeated outperformance informs topic selection
       ├─ AI draft (Gemini free tier only in live config) → needs ≥2 different source sites → one repair try → AI fact-check
       ├─ cover photo from Openverse (no key; public domain / CC0 / CC BY only, credited) → Pillow slides / FFmpeg reel
       ├─ Supabase Storage (public bucket, temporary) → Telegram bot: slides + caption + ✅/❌ buttons
       │    tap → Supabase Edge Function `telegram-review` (webhook) → bk_review() records the decision
       ├─ next run: approved → Telegram channel (if set) → Instagram REEL → its Story → first comment (if AUTO_PUBLISH)
       ├─ a later run, ≥2 h after: the CAROUSEL of the same story → its Story → first comment
       ├─ once a week: media kit for sponsors → your Telegram + bk_settings
       └─ delete temporary media · fetch post insights · persist the run log
```

Local execution stays available: without Supabase settings the same code uses `state.sqlite3`.

Performance feedback is directional, not a claim of causation. Once a format has at least three measured
posts, the draft prompt receives that format's save/share rate and the best-performing factual hooks;
Reels also include average watch time and first-three-second skip rate when Instagram returns them, while
carousels include post-attributed profile visits and follows when supported. Daily follower snapshots and
account profile visits/link taps feed the weekly media kit. The follower snapshots contain only daily
account counts and are retained for 90 days. Reel and carousel results stay separate, and this adds no
model call. Instagram insights can be delayed up to 48 hours; a missing metric means unavailable data,
not zero. Niche steering compares interactions per reach and averages a story's available Reel and
carousel results so raw reach or one format cannot dominate. Recent post insights and the private comment
digest are collected at most once per account-local day before drafting, including on no-draft days;
comment digests stay out of configured quiet hours.

**How Instagram results guide drafting.** Once analytics rows contain snapshot fields, each draft
uses one observation window across posts, either 24–48 hours or 168–192 hours after publication.
The selection prefers windows with three complete stories, then usable creative examples, then
more complete stories and more observations. Ties favor the earlier window. Older databases with
no snapshot fields use the latest counts until collection starts. During the transition, a draft
may receive no guidance. Missing observations are never filled from another window.

For each format, a metric needs at least three measured posts with hooks and some variation
before the writer sees examples. Reel shares and carousel saves per 1,000 accounts reached can
guide structure even when repost counts are missing. Topic rankings still require complete
interaction counts on at least three stories. The writer receives examples in its existing request.

The weekly admin digest also looks back 30 story days for live Reels. It shows median shares per
1,000 reached and skip percentage at 24–48 hours by background and by planned video duration.
Each displayed metric needs three readings in its group. Older Reels without recorded duration
stay out of the length groups. A Reel can contribute to both a length group and a background group.
Treat differences as ideas for a controlled comparison. Editing settings stay unchanged.

## 1. Supabase

The project **`beyond-known`** (ref `zojfhctgxhfeogpnzihk`, organization "gazzysoftwares's Org",
region ap-south-1, Free plan) has already been created and migrated, and its secret key is stored as
the `SUPABASE_SECRET_KEY` GitHub secret. Dashboard: https://supabase.com/dashboard/project/zojfhctgxhfeogpnzihk.
To recreate it elsewhere:

1. Create a free project at https://supabase.com/dashboard (this project was created on the Free plan without adding billing).
2. SQL Editor → paste and run every file in `supabase/migrations/` in order (or `supabase db push`
   with the Supabase CLI — the file names match the versions recorded in the live project). This creates the `bk_*` tables, the `bk_claim_job`, `bk_consume_quota`
   and `bk_db_size` functions, and the public `beyond-known-media` bucket (50 MB/file, JPEG/MP4 only).
3. Project Settings → **API Keys** → copy a **secret key** (`sb_secret_…`); the legacy
   `service_role` key also works. Copy the project URL `https://<ref>.supabase.co`.

Security model:

- Row Level Security is enabled on every `bk_*` table with **no policies**, and all table and
  function privileges are revoked from `anon` and `authenticated`. The publishable/anon key can read
  or write nothing. The Supabase security advisor reports only the expected INFO notice
  "RLS enabled, no policy".
- The secret key lives only in GitHub Secrets (or your local `.env`). It must never be placed in a
  frontend; `SupabaseStore` refuses a publishable key.
- The media bucket is public-read because Instagram must fetch the URL. Uploads and deletes need the
  secret key, and objects are deleted right after publishing (or after `MEDIA_RETENTION_HOURS`).

Migrations: `supabase/migrations/*.sql` is the cloud schema. The app checks `bk_schema_info.version`
and refuses to run against an older schema (`python main.py migrate` reports it). The SQLite schema
migrates itself in place through `PRAGMA user_version`, including upgrading the original 5-column
`jobs` table.

## 2. GitHub repository secrets and variables

Repository → Settings → Secrets and variables → Actions.

| Secrets (encrypted) | Purpose |
|---|---|
| `SUPABASE_SECRET_KEY` | **required** – database + storage |
| `GEMINI_API_KEY` | **required for `run`** – free tier, no billing: https://aistudio.google.com/apikey (already set) |
| `AI_API_KEY` | optional secret for an OpenAI-compatible fallback; unused in the live Gemini-only config |
| `IG_ACCESS_TOKEN` | only when `AUTO_PUBLISH=true` |
| `TELEGRAM_BOT_TOKEN` | your review bot's token from @BotFather (turns on approval before posting) |
| `TELEGRAM_WEBHOOK_SECRET` | shared with the Edge Function so only Telegram can call it (already set) |
| `CLOUDINARY_API_SECRET` / `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` | only for those media backends |
| `PIXABAY_API_KEY` | optional – free key (https://pixabay.com/api/docs/): stock photos for covers and stock **video** behind reels |
| `PEXELS_API_KEY` | optional – free key (https://www.pexels.com/api/): a second source of reel footage. Not needed |
| `TELEGRAM_ADMIN_CHAT_ID` | your Telegram user ID (found by the `telegram-setup` mode); only this account can approve. Kept as a secret so the public logs mask it |

| Variables (plain text) | Example |
|---|---|
| `SUPABASE_URL` | `https://zojfhctgxhfeogpnzihk.supabase.co` (already set) |
| `AI_PROVIDER` | `auto` enables failover. Pin `gemini` or `openai` to restrict calls to one provider. |
| `GEMINI_MODEL` | Leave unset to discover available Flash models, or give a comma-separated list in preference order |
| `GEMINI_TIMEOUT_SECONDS` | Defaults to 40 seconds for one Flash attempt when a second provider is configured in auto mode, otherwise 60 seconds per Flash request. |
| `AI_DAILY_REQUEST_LIMIT` | 20 generation attempts per provider, including timeouts, retries and model changes |
| `QUALITY_REPORT` | Defaults to `on`. Sends a private seven-day digest to the configured Telegram admin. Use `off` to disable. |
| `HOOK_EXPERIMENT_START` | Optional local start date in YYYY-MM-DD form. Leave blank to disable. For up to 14 published trial Reels, the writer alternates requests for number and consequence hooks when supported by the sources. The private digest compares shares and skip rates by the actual hook style at each observation window. |
| `AI_BASE_URL`, `AI_MODEL`, `AI_API_KEY` | In auto mode on api.groq.com, `openai/gpt-oss-120b` falls back to `qwen/qwen3.8-27b`. Both use the same daily request budget. Verify billing and rate limits in the Groq account. |
| `AUTO_PUBLISH` | `false` until you have reviewed several drafts |
| `IG_USER_ID`, `IG_API_VERSION` | from your Meta app |
| `IG_INSIGHT_METRICS`, `IG_REEL_INSIGHT_METRICS` | optional API metrics stored with each post; the Reel metrics include average watch time and first-3-second skip rate |
| `IG_CAROUSEL_INSIGHT_METRICS`, `IG_ACCOUNT_INSIGHT_METRICS` | optional per-post follows/profile actions and account profile visits/link taps for conversion tracking |
| `TELEGRAM_POST_CHAT_ID` | optional – `@yourchannel` or `-100…` id: approved drafts are also posted to this Telegram channel (the bot must be a channel admin with "Post messages"; `telegram-setup` checks it) |
| `CONTENT_MODE` | optional – `ai` (default: AI writes; skips/retries rather than falling back to a basic card), `auto` (offers a reviewed basic card only on the final allowed attempt if all providers are down or capped), `basic` (never use AI: a "story of the day" card with the headline, a short quote from each of two sites and both links; needs no AI key) |
| `REQUIRE_APPROVAL`, `REVIEW_HOURS`, `IMAGES` | optional – `true`, `36`, `true` |
| `QUIET_HOURS` | optional – `23-8` (IST hours when nothing posts; an approval made then waits for the next daytime run), `off` to disable |
| `TELEGRAM_CHANNELS` | optional – empty = built-in 16 channels (@scihubAI and the 15 channels of the "Tech" folder). `TELEGRAM_FOLDERS` accepts `t.me/addlist/…` links, but Telegram's public folder page doesn't list its channels, so list @usernames instead |
| `VIRAL_LIFT`, `PERFORMANCE_DAYS` | optional – `1.5`, `45`: directional category outperformance threshold and lookback; needs at least two measured stories per category and is not proof of virality |
| `CONTENT_FORMAT` | optional – `both` (default: one approved story is posted as a reel and, at a later run, as a carousel), `reel`, `carousel` (that format only) or `alternate` (one format a day). **If this variable is set to `alternate` from before, delete it or set `both`** |
| `VOICEOVER` | **set to `gemini`**: Gemini TTS narrates (free tier), Kokoro is the automatic fallback, captions are aligned word by word. `auto` (the code's default) = Kokoro only, nothing hosted is called; `off` = music only. Read "Narrated reels" |
| `VOICE_GEMINI_NAME`, `GEMINI_TTS_MODEL`, `TTS_DAILY_REQUEST_LIMIT` | optional – `Puck` (the Gemini narrator: one of the 30 prebuilt voices; keep one), empty (= `gemini-3.8-flash-tts`, then `-lite`), `3` |
| `VOICE_NAME`, `VOICE_SPEED`, `VOICE_PROSODY` | optional – `af_heart`, `1.15`, `on`: the Kokoro narrator (the fallback), its average reading speed, and the sentence-by-sentence read with pauses (`off` = one flat run) |
| `REEL_SFX`, `REEL_END_LINE` | optional – `on` (generated whoosh/impact/riser under a narrated reel), `Follow Beyond Known` (the animated end-card button; the reel is also a YouTube Short, so name no platform) |
| `REEL_VIDEO` | optional – `auto` (default: stock footage behind the reel when drafts are reviewed and a footage key is set), `true`, `false` (always the still photo) |
| `REEL_MAX_SECONDS` | optional – `30`: the longest a narrated reel may be (the script is written for 15-25 s; never over 59, so it is always a valid Short). Raise it only together with a longer script |
| `IG_AI_LABEL` | optional – `true`: narrated reels are published with Instagram's "AI info" label; `false` = you add it by hand |
| `POST_GAP_MINUTES` | optional – `120`: minimum time between the reel and the carousel of one story |
| `IG_STORIES`, `IG_SEED_COMMENT` | optional – `true`, `true`: after each feed post, share it as a Story and post the draft's question as the first comment. Both are best effort and never fail a post; `false` switches one off |
| `IG_COMMENT_DIGEST` | optional – `true`: send new Instagram comments to your private Telegram admin chat with local reply suggestions; suggestions are never posted automatically |
| `IG_COMMENT_DAYS` | optional – `7`: number of days of recent Instagram posts to check for comments |
| `IG_TRIAL_REELS` | optional – `off` (default), `manual` or `auto`: publish reels as trial reels (non-followers first) |
| `FUNNEL` | optional – on by default when `TELEGRAM_POST_CHAT_ID` is set: captions and the end slide point to the Telegram channel ("link in bio"), the reel end card names it without those words (the reel also plays outside Instagram); `off` removes it |
| `NEWSLETTER_URL` | optional – an https sign-up link, added to the Telegram channel post and shown in the review |
| `SPONSOR_NAME`, `SPONSOR_URL`, `SPONSOR_LINE`, `SPONSOR_PAID_LABEL` | optional – the sponsor slot (off while `SPONSOR_NAME` is empty), see "Reach and money" |
| `MEDIA_KIT_DAYS` | optional – `7`: how often the media kit is rebuilt and sent to you (`0` = off) |
| `INSTAGRAM_HANDLE` | optional – `@the.beyond.known`: shown on slides, in captions and in the media kit |
| `TIMEZONE`, `PRIMARY_CHANNEL`, `TELEGRAM_CHANNELS`, `RSS_FEEDS`, `MIN_BRAND_FIT` | optional overrides |
| `MEDIA_BACKEND` (`supabase`/`cloudinary`/`s3`), `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `S3_*` | optional |
| `GEMINI_DAILY_REQUEST_LIMIT`, `IG_DAILY_PUBLISH_LIMIT`, `IG_DAILY_STORY_LIMIT`, `ACTIONS_MONTHLY_MINUTES_BUDGET`, `STORAGE_MAX_BYTES`, `DB_MAX_BYTES` | optional guard overrides. `IG_DAILY_PUBLISH_LIMIT` now defaults to `2` (reel + carousel); **if it is set to `1` from before, delete it or set `2`**, otherwise only the reel is made |

With the GitHub CLI (it prompts for the value, so it never appears in shell history):
`gh secret set SUPABASE_SECRET_KEY -R gazzysoftwares/beyond-known`.

## 3. Workflows

- Cloudflare (`scheduler/`) dispatches the primary GitHub runs at 04:25 UTC (09:55 IST: today's draft
  reaches Telegram around 10:00 IST), 13:23 UTC (18:53 IST: posts an approved Reel) and 15:47 UTC
  (21:17 IST: posts the carousel of the same story, at least 2 h later). GitHub's own schedules are
  delayed backups at 04:40, 13:38 and 16:30 UTC, reducing same-minute duplicate starts while retaining
  recovery if a Cloudflare dispatch is missed. The later final backup also leaves time for the required
  two-hour gap after a Reel before it attempts the carousel. Every run first reconciles an interrupted Instagram
  publish and posts approved work that is due; it makes today's draft if none exists. A run with
  nothing to do exits quickly. The two schedulers intentionally use different minutes.
  The two evening runs are 2 h 24 min apart and the gap is 2 h: if the 18:53 run starts more than about
  20 minutes late, the carousel moves to the next morning's run (lower `POST_GAP_MINUTES` to avoid that). Also on **Run workflow** (manual dispatch) with `mode`:
  - `sources`: lists the channels (including folder channels) and how many recent posts each has. No AI, no database.
  - `check`: validates the configuration, schema, database size and quotas. Generates nothing.
  - `check-media`: also uploads, verifies and deletes a tiny probe file in the media bucket.
  - `run`: the full daily job. Drafts (`output/`) are kept as a 3-day artifact for review. The optional
    `day` input (e.g. `2000-01-01`) runs against a test day instead of today; scheduled runs ignore it.
  - `telegram-setup`: connects the review bot (see "Telegram review" below).
  - `media-kit`: builds the sponsor media kit now, sends it to your Telegram and saves it (it also runs
    by itself every `MEDIA_KIT_DAYS`). The public run log shows only which sections were available.
- Each new channel post is pinned (silently) and the previous one unpinned (`TELEGRAM_PIN=false` turns it off). The bot needs the "Edit messages of others" admin right in the channel; `telegram-setup` reports `can_pin`. `mode: pin-latest` pins the latest post by hand.
- `.github/workflows/ci.yml`: offline unit tests plus a demo carousel/reel render on every push. Needs no secrets.

Speed: sparse checkout, a pip cache, no Playwright/browser download, and FFmpeg/DejaVu are
installed only if the runner image lacks them (FFmpeg is currently missing from `ubuntu-24.04` and takes ~20 s). The CI job takes ~1 minute; a full run's duration has not been measured yet. A shared 16-minute
deadline bounds the Gemini calls and Instagram container waits, and the job has a hard
`timeout-minutes: 20`. `concurrency` serialises runs.

First deployment:

1. `SUPABASE_SECRET_KEY` is already set: Actions → **Daily post** → Run workflow → `check-media`.
2. Run `mode: check-ai` to confirm the AI provider answers, then `mode: run` (AUTO_PUBLISH stays
   false) and download the draft artifact. A Gemini free-tier key is enough; no billing account is needed.
3. When drafts look right, add the Instagram settings and set `AUTO_PUBLISH=true`.

Nothing runs on your computer. The schedule, code, secrets (GitHub), database and media (Supabase)
and AI (Gemini, Groq) are all hosted, so the daily job runs with your laptop switched off. A
`keepalive` job re-enables the workflow through the GitHub API on every scheduled run so GitHub's
60-day inactivity rule can't switch the schedule off, and the daily database writes keep the free
Supabase project from pausing.

### Post style

- **Telegram channel** (scihubAI-style): ONE image (the clean photo, or the reel) with an emoji + bold
  headline, a 1-2 sentence summary with key phrases in bold, linked sources, credits and the channel tag.
- **Instagram**. The Reel and carousel share a caption. A sponsor disclosure goes directly under
  the headline. The caption removes an exact opening echo of the headline and skips repeated
  explainer points. The app adds one invitation, preferring the Telegram link when configured,
  then the story question if it is not the first comment, then a save or send suggestion.
  Credits, disclosures and sources take priority over optional facts within the 2,200-character
  limit. Older packages without `caption_prompt` keep their original caption format.
- **Hashtags** (`hashtags.py`): built by code, not left to the AI. Each post gets 1-2 story tags from the
  writer (the named subject, cleaned to CamelCase), 2 niche tags from a curated per-category vocabulary
  (rotated by story so posts don't repeat one block) and the category's broad tag: 3-5 in total, which is
  Instagram's own guidance. Engagement bait (#follow4follow, #viral, #fyp...), generic filler, duplicates,
  digit-only and over-long tags are dropped. A bad tag never blocks a post.
- **Hooks**. The initial writing request can return two alternate wordings of the same opening.
  Local scoring prefers concise wording, a recognizable subject and overlap with multiple cited
  sources. Alternatives that change detected figures or qualifiers are excluded. The original
  wins ties and remains the fallback when no option qualifies. The selected hook goes through
  validation and fact-checking before rendering. Keyword matching cannot establish truth.
  Telegram flags repeated slide bodies and Reel beats for the reviewer without requiring a rewrite.
- **Slide design** (`design.py`, 1080×1350). An eclipse mark and wordmark identify the story.
  The cover uses condensed type with lime emphasis. Interior pages alternate between framed
  details, an ivory page, a full-bleed crop and a large statistic taken from the heading.
  The last slide uses the story question and one follow prompt. The Telegram pointer and
  sponsor disclosure remain visible when configured.
- **Original artwork**. If a photo is unavailable, a stable topic seed picks one of three
  abstract 3D curves. The Reel animates its depth, tilt and lighting when it also has no
  usable clips. Telegram identifies this as motion art. These decorative shapes are not
  scientific diagrams. `python main.py demo --format both` renders the offline trefoil
  example with a generated soundtrack, without contacting any publishing service.
- **Reel** (`design.py`, 1080x1920, 30 fps, 10-16 s): the soundtrack is chosen and analysed FIRST
  (`music.analyse`: tempo, beat positions and the strongest stretch, with FFmpeg and plain Python, no
  extra dependency). The reel is then cut to that beat grid: every cut starts on a beat and lasts a whole
  number of beats. Text lands on beats or half-beats. The upper part of the frame stays
  bright for the subject, and a fixed gradient grounds the caption area. The track starts on the
  chosen beat, sample-accurately. The hook is complete on frame 1. The grid is saved in the package
  (`reel_sync`). `mode: refresh-audio` cannot re-cut an existing reel, so it nudges the new track's tempo
  (at most 8%) to the reel's grid; if the tempi are further apart the cuts will not sit on that track's beat.
- **Narrated reels** (`voice.py`, `design.py`, `music.py`; 15-25 s, at most `REEL_MAX_SECONDS`): the writer
  adds a `voiceover` to the draft, 40-70 words written for the ear, opening with the hook's claim. It is held
  to the same evidence rules as every other field, is in the fact-checker's list (a draft the checker still rejects after its rewrite is checked once more
  without the voiceover, and then posts with a music-only reel rather than not at all), is checked for length and
  clichés, and is sent to the voice engine exactly as it was checked. Order of work: voice, then music
  (analysed for the reel's real length), then footage, then the render, then the mix.
  - *Engines*: `VOICEOVER=gemini` (the repository's setting) means **Gemini TTS first, Kokoro behind it, captions
    aligned word by word**. `VOICEOVER=auto` (the code's default, so a fork never calls a hosted API) is Kokoro
    only; `off` is music only.
    - **Gemini TTS** (`voice.gemini`): `gemini-3.8-flash-tts`, then `gemini-3.8-flash-lite-tts` (its own quota),
      the two newest TTS models, both listed "Free of charge" on the free tier
      (https://aistudio.google.com/docs/pricing, checked 2026-12-12). The request is the documented one
      (https://aistudio.google.com/docs/speech-generation): `POST …/v1beta/interactions`, the key in the
      `x-goog-api-key` header, `response_format: {type: audio}`, one prebuilt voice in
      `generation_config.speech_config`, and the delivery in two places the docs give for it: a one-line
      `speech_metadata.style` (an energetic, curious science storyteller: pitch rising on the surprising
      words, a fast first sentence, natural pauses, a beat before the last sentence, a warm close; the docs
      advise against long "director's notes" with these models, so it stays one line) and marks inside the
      transcript: the key word of each highlighted phrase in CAPITALS (emphasis) and `<short pause>` before
      the last sentence. Nothing else is added to the fact-checked script. The voice is **Puck** ("Upbeat" in
      the docs' list of 30), `VOICE_GEMINI_NAME` changes it; keep one, it is the account's narrator. Each
      model is asked once, never retried: HTTP 429 (quota), any other refusal, a timeout (10 s to connect,
      60 s to answer) or a reply without audio (a blocked script) all move on, and after the second model
      Kokoro narrates. At most `TTS_DAILY_REQUEST_LIMIT`=3 narrations a day are attempted with Gemini (each is one
      request, two when the first model refuses). **Cost:** free while the key's
      Google project has no billing account; a project with billing is charged for TTS, and the free daily
      limit is not published (see it per project at https://aistudio.google.com/rate-limit). The request
      has **not been run against the live API** from the development machine: the first cloud run is the test
      (look for "Narration: Gemini Puck … word times from the aligner" in the log; "Voice engine gemini
      unavailable (…)" names the reason when Kokoro took over, with the API's own error status and message).
    - **Word times for Gemini's audio** (`voice.align`): Gemini returns audio only, so a small local model
      lines it up with the script: faster-whisper `tiny.en` (MIT, int8, CPU, about 78 MB, pinned by
      revision and SHA-256, `requirements-align.txt`, installed and cached by its own workflow steps only
      when `VOICEOVER=gemini`). It is forced alignment: the model is told the words and asked when each is
      said, then sentence starts are moved onto the pauses FFmpeg finds. Measured against Kokoro's exact
      word times on six scripts (369 words): **median 38 ms off, 90% within 126 ms, 72% within two video
      frames**, about 1.5 s of work. The same pass says whether the audio is the script at all (confidence
      about 0.9 for the right script, 0.1 for another; under 0.5 the audio is refused and Kokoro narrates).
      If the aligner is not installed the times are estimated from syllables and pauses and each caption
      page lands whole.
    - **Kokoro-82M** (`voice.kokoro`, the fallback and the default without the variable): `kokoro-onnx` on
      the runner's CPU (model and code Apache 2.0, no key, no quota, nothing that can be billed;
      `requirements-voice.txt`; the two model files, about 350 MB, pinned by SHA-256 and kept in the Actions
      cache). It reports the length of every phoneme, so its word times are exact, and the same text always
      gives the same audio. It no longer reads the script in one flat run (`voice.prosody`,
      `VOICE_PROSODY=off` restores that): every sentence is its own read with its own pace (hook 8% faster,
      short sentences slower, long ones faster, a sentence with a highlighted phrase 5% slower, the last one
      slowest) and its own pitch (up to 5% up or down, the hook highest), with real pauses between them.
      Measured on six scripts, flat read against the new one: pauses between sentences 0.07 s → 0.36 s
      (0.54 s before the last sentence); pitch spread 2.83 → 2.93 semitones (standard deviation), 9.1 → 9.7
      semitones (5th-95th percentile). The pauses are the audible change; the pitch gain is small, because
      this voice already moved inside a sentence. It is still a synthetic read: Gemini is the expressive one.
    When every engine fails, or the audio's length is implausible for its word count, the reel is made as
    before with music only. If the soundtrack mix fails, the app first retries with the original
    narration, the built-in music bed and no effects. A second failure allows a music-only mix.
  - *Final export check*. Before uploading a daily Reel or replacing its soundtrack, FFprobe checks
    for 1080×1920 video and audio. Each stream must be within 0.25 seconds of the planned edit.
    FFmpeg decodes the export, rejecting decode errors, peaks below −45 dBFS and continuous black
    frames lasting at least 0.8 seconds. These are internal quality thresholds. Review still needs
    a listening check for speech clarity and sync. Telegram shows the export duration, audio peak
    and any fallback. If validation fails in both-format mode, the carousel proceeds alone.
    In Reel-only mode the run fails before uploading, allowing a later draft attempt.
  - *Picture*: speech starts on frame 1 (leading silence is cut; audio that starts later than 0.3 s is
    refused) while the hook stands whole on screen. After the opening sentence, the reel shows the
    separate `reel_beats` copy as complete, concise editorial statements, one beat per sentence turn.
    It does not transcribe the voiceover line by line; the visual text adds the hook, reveal and payoff
    while the voice carries the explanation. These beats are fact-checked with the rest of the draft,
    and older drafts without them fall back to the timed transcript. Word timings remain in the package
    (`reel_voice.words`: word, start, end, highlighted) for audio alignment. The edit (all in `design.py`):
    - *Text beats*. The hook appears on frame one. Later editorial phrases appear whole.
      When a highlighted phrase matches aligned speech in that beat, it turns lime just
      before the narrator says it. With estimated timestamps the emphasis is visible throughout.
    - *First second*. A short zoom settles under the hook, with a low impact under the first word.
    - *Cuts*: on the music's beat, at the beat nearest each sentence or phrase start, 1.1-2.6 s apart, so
      something changes every 1.5-3 s; the camera also punches in 4.5% when a marked text beat lands
      (never within 0.45 s of a cut).
    - *Footage follows the voice*: the writer gives one stock-video search per sentence (`video_queries`);
      the clip found for a sentence plays while that sentence is spoken (`design.shots`).
    - *Loop*: the end card sits on the reel's opening shot and the sound ends on a 0.35 s fade, so a replay
      starts on a match cut; the script's last sentence is written to hand back to the first.
  - *Sound*: the music is held 8 dB down and ducked further under every word by a compressor keyed by the
    voice (FFmpeg `sidechaincompress`); it swells back in the pauses and on the end card. Sound effects
    (`sfx.py`, `REEL_SFX=off` removes them) are generated from noise and sine waves in plain Python, so
    there is nothing to license or credit: an impact on the first frame, a whoosh on the cuts that open a
    sentence (at least 2 s apart, never on every cut), a riser through the
    pause into the last sentence, a whoosh onto the end card, and a soft hit when the follow button lands.
    They are mixed under the voice, never
    ducked. The sum is brought to -14 LUFS in two passes.
  - *One master for Reels and YouTube Shorts*: text stays inside x 76-888, y 290-1200 of the 1080x1920
    frame. That clears Instagram's bars and Google's own safe-zone overlay for vertical video on YouTube
    (288 px top, 672 bottom, 48 left, 192 right;
    https://services.google.com/fh/files/misc/universalsafezones-youtube.pdf; it is published for ads, the
    strictest figures Google gives). Only the thin progress bar sits above it, and the text beat's pop is
    held inside the same column. Nothing in the frames names
    a platform: the end card closes on "Stay curious" and lands an animated "Follow Beyond Known"
    button (`REEL_END_LINE` changes its wording); with the funnel it also points to "Daily brief + every source on Telegram"
    without "link in bio". The ending holds for about 2.5 seconds. A reel is never longer than 59 s,
    whatever `REEL_MAX_SECONDS` says. Uploading to YouTube is not built: it needs your Google OAuth client.
  - *Disclosure*: narrated reels send `is_ai_generated=true` to the Instagram media endpoint, and the
    caption credits say "Reel narration: AI-generated voice". If Meta explicitly reports that this
    parameter is unsupported, the run retries without it and asks you to add Instagram's label by hand
    after publishing. Permission errors (including code 10) are not retried without the label: check the
    Meta app and token's Instagram content-publishing access. A published reel's Story share also asks
    for the AI label.
  - `mode: refresh-audio` on a narrated draft makes the Kokoro voice again (same text, same audio; only when Kokoro
    narrated it) and mixes
    it with the new track; a voice that cannot be reproduced exactly (Gemini, or Kokoro not installed)
    makes it stop without changing anything, because the captions are part of the picture.
- **Stock footage behind the reel** (`footage.py`, `REEL_VIDEO`): 2-4 clips (under a narration up to 6, one per
  spoken sentence where its search finds one; a sentence without its own clip takes the next in turn) from the Pixabay Videos API
  (`https://pixabay.com/api/videos/`, the same `PIXABAY_API_KEY`; Pixabay Content License: free use and
  edits, no credit required, credited anyway as "Reel footage: … on Pixabay") and, only when
  `PEXELS_API_KEY` is set, Pexels. Searched with the draft's `video_queries` and `image_queries`; kept when
  portrait or croppable to 9:16, 3 s or longer (15 s or shorter is preferred), no people, faces, logos,
  brands, watermarks or on-screen text by their tags; the AI judge then looks at one thumbnail frame per
  clip (one extra AI request; under a narration up to 12 thumbnails, the two best clips of each sentence's search) and fewer than two fitting clips means none. Clips are downloaded (never
  hotlinked) to a temporary folder outside `output/` (45 MB per clip, 110 MB per reel, https, hosts
  `pixabay.com`/`pexels.com` and their subdomains only, redirects checked, timeouts), pre-scaled once into
  one graded, darkened background video cut on the reel's own cuts, and deleted. They are used only inside
  the edited reel. With no key, no fitting clip or any failure the reel uses the still photo as before; the
  carousel's cover logic is unchanged. Video is capped at 6 Mbit/s so the file stays well under Telegram's
  50 MB review limit.
- **Images**: NASA's public-domain library first for space/physics/Earth stories (NASA-only credits),
  then Openverse (CC0/CC BY). Minimum 1000x900 px so covers stay sharp; the AI judge (Gemini sees
  thumbnails) rejects people, logos, text-heavy or off-topic images. The cover shows the photo vivid with
  the text on a gradient; inner slides use their own crops of the same photo (colour panel or duotone). Gemini image generation is not
  available on the free tier (HTTP 429). AI illustrations come from FLUX on **Cloudflare Workers AI**
  (free plan: 10,000 Neurons/day, ~100 per image; over the limit requests fail, never billed). Policy
  (`IMAGE_SOURCE=auto`): a real NASA photo for space/physics/Earth stories when one fits, otherwise a
  studio-grade Unsplash/Pixabay photo the AI judge accepts (when those keys are set), otherwise an
  original AI illustration (labelled "AI illustration" on the cover and in the caption), otherwise the best
  stock photo. Needs the `CF_API_TOKEN` secret (Workers AI permission) and the `CF_ACCOUNT_ID` variable.

### Reach and money

**One story, two posts.** With `CONTENT_FORMAT=both` (default) the approved draft is rendered as a reel
and as a carousel in the same run: one story, one fact-check, one review, no extra AI call. One tap on
Approve covers both; the review shows the reel, then the slides. The reel is posted at the first run
after the approval (reels are shown to people who don't follow the account). The carousel is posted by
a later run, at least `POST_GAP_MINUTES` (120) after the reel's stored publish time, so a backup or
manual run minutes later cannot stack them. Both posts live in the day's one job: each format's media
id and time are written to `package.posts` the moment it is live, the job stays `approved` until the
last one is out, and a format recorded there is never posted again. If the carousel can't be posted
before the posting window closes, the day is finished as `published` with what is live (never
`failed` or `expired`, which would let the day be drafted again or lose its insights). Without FFmpeg,
or if the reel fails to render, the day is a carousel only. **No database migration is needed**: the
new state lives in existing jsonb columns (`package`, `media_urls`), and the media kit in `bk_settings`.

**Story share** (`IG_STORIES`, on). Right after a feed post is recorded, the same uploaded file is
published as a Story (`media_type=STORIES`: the reel's video, or the carousel's cover), so followers see
it in the Stories tray. It needs no extra permission. A failure is logged as a warning and changes
nothing about the feed post. Stories count toward Instagram's `content_publishing_limit`, so a Story is
only made while that limit still has room for the story's remaining feed post, and Stories have their
own daily counter (`IG_DAILY_STORY_LIMIT`, 2): they never use a feed slot. Stories can't carry link
stickers through the API.

**First comment** (`IG_SEED_COMMENT`, on). New drafts show the planned first comment in Telegram.
Switching this off after review still suppresses posting. Switching it on cannot add an unseen
comment to a new draft prepared with the setting off. The story question is posted as the account's own first
comment (`POST /{media-id}/comments`) to start replies. It needs `instagram_business_manage_comments`
(Instagram login) or `instagram_manage_comments` (Facebook login); without it the step is skipped with
one info line. Story and comment run once, in the run that published the post, never from a retry or a
reconcile, so neither can repeat.

**Comment digest** (`IG_COMMENT_DIGEST`, on). Each scheduled run reads new comments on posts from the
last `IG_COMMENT_DAYS` (7) with Instagram's comments API, then sends up to 5 at a time to the private
Telegram admin chat with reply drafts made from local templates and the post's cited sources. It stores
only seen comment IDs; comment text is sent privately to Telegram and is not saved in the database.
Replies are never sent to Instagram automatically. This uses the same comments permission as the
first-comment feature and makes no AI calls or paid-service calls. Instagram returns up to 50 comments
per API request; the reader pages through recent comments over subsequent runs.

**Trial reels** (`IG_TRIAL_REELS`, off). Meta's publishing API accepts `trial_params` on a reel
container: the reel is shown to non-followers only until it "graduates" (`manual`: you do it in the
app; `auto`: Instagram does it if the reel performs well, `SS_PERFORMANCE`). Off by default: with it
on, followers don't see the reel (and its Story is skipped), so turn it on only as an experiment. If
Meta explicitly rejects a Trial Reel because the account is ineligible (error subcode `2207081` or
the matching user message), the approved video is retried once as a regular Reel. Other permission
errors are not retried with changed settings. Error logs retain Meta's subcode and user-facing detail
so a real token or app-access problem can be distinguished from feature eligibility. When a Trial
Reel falls back to a normal Reel, its Story can be shared as usual. If a regular Reel was already
published but its Story was skipped before this fallback was recognized, use workflow mode
`story-backfill`, provide its date, and confirm `regular_reel=true`. The backfill stores a sending
marker before publishing and refuses to blindly retry an ambiguous attempt.

**Telegram funnel.** The channel in `TELEGRAM_POST_CHAT_ID` is the audience the account owns (it does
not depend on Instagram's algorithm). When it is set, every caption gets one short rotating line that
points to the daily brief and its source links on Telegram, and the carousel's end slide and the reel's
end card say the same in one small line (the reel's without "link in bio": it is also posted outside
Instagram). Instagram captions can't link, so the caption and the end slide say "link in
bio": **put the channel's link (`https://t.me/<channel>`) in the Instagram bio**. `NEWSLETTER_URL` adds
a sign-up link to the Telegram post and to the review message.

**Sponsor slot.** Off until `SPONSOR_NAME` is set. Then, on every story except Health & Mind:
- Instagram caption: `Sponsored by <name>: <SPONSOR_LINE>` directly under the headline (above the
  "more" fold, not buried among hashtags);
- Telegram post: `🤝 Sponsored by <name>: <line>`, with the name linked to `SPONSOR_URL`;
- carousel end slide: a small `PRESENTED BY <NAME>` in the footer;
- Instagram's own "Paid partnership" label is requested on the post (`is_paid_partnership`;
  `SPONSOR_PAID_LABEL=false` to add it by hand). Instagram's Help Center says branded content must carry
  that label; read its current branded-content policy yourself before the first sponsored post, because
  it could not be re-read when this was written. If Instagram doesn't accept the label (refused, or the
  container fails while it is processed), the post still goes out with the caption disclosure and the bot
  tells you to add the label in the app. The parameter has not been tried on a live account: watch the
  first sponsored post.
The sponsor is added by code after the story is written and fact-checked and is never sent to the AI:
it cannot influence the topic or the fact-check, and `editorial.md` is unchanged. It is never shown on
Health & Mind stories, so nothing reads as a medical endorsement; this fails closed (a sponsor appears
only when the story's category is one of the other known categories). The sponsor is saved in the draft
when it is made, so what you approve is what posts. Disclosure law differs by country (in India, ASCI's
influencer guidelines; in the US, the FTC's Endorsement Guides): keep the wording honest and visible.

**Media kit.** Every `MEDIA_KIT_DAYS` (7) a daytime run gathers what sponsors ask for and sends it to
your Telegram review chat: followers, 30-day reach and views (account insights), average reach and
views per reel and per carousel, Reel average watch time and first-three-second skip rate, the
saves+shares+reposts rate (from stored post insights), top posts with links, and followers by country, age
and gender. Meta may return Reel retention metrics empty or delayed; they are optional and do not
block the rest of the report. The same data is saved as JSON in
`bk_settings` under `media_kit`. Each section is fetched on its own: without the insights permission,
or under 100 followers (Meta returns no audience data), that section is listed as "not available" with
the reason (the permission to add, or Meta's own message) and the rest is still sent. The account's
own seeded first-question comment is retained for audit but excluded from performance scores.

**What this does and doesn't do for income.** These pieces make the account ready to earn (an owned
audience, an honest sponsor slot, numbers to show a sponsor). They don't create income by themselves:
sponsors pay for reach and for saves and shares, so real money depends on the audience growing. A small
account should expect small or no sponsorships until the media kit shows steady reach.

### Running without AI

Everything that decides what happens (schedule, order of steps, locks, quotas, validation, posting)
is plain code. AI (Gemini/Groq) is only called to write the post, pick a photo and fact-check. With
`CONTENT_MODE=basic` no AI is used at all: the run builds a card from the best story reported by two
sites. Basic cards are not fact-checked, so they are always flagged in Telegram and are refused unless
Telegram review is on. In `CONTENT_MODE=auto`, basic cards are made only on the final allowed attempt when every provider is unavailable. The default `ai` mode skips/retries rather than publishing un-fact-checked fallback cards.

### Telegram review (free)

1. In Telegram open **@BotFather** → `/newbot` → pick a name → copy the token.
2. Store it: `gh secret set TELEGRAM_BOT_TOKEN -R gazzysoftwares/beyond-known` (paste when asked).
3. Open your new bot and press **Start**.
4. Run the workflow with `mode: telegram-setup`. The log lists your chat ID; store it:
   `gh secret set TELEGRAM_ADMIN_CHAT_ID -R gazzysoftwares/beyond-known --body <id>` (a secret, so the
   public run logs mask it; a variable of the same name still works) and
   `npx supabase secrets set TELEGRAM_ADMIN_CHAT_ID=<id> --project-ref zojfhctgxhfeogpnzihk`.
5. Run `telegram-setup` again: it points the bot at the Edge Function and sends you a test message.

The Edge Function (`supabase/functions/telegram-review`, deployed with `--no-verify-jwt`) accepts a
request only with the `X-Telegram-Bot-Api-Secret-Token` header, ignores everyone but
`TELEGRAM_ADMIN_CHAT_ID`, and records decisions through `bk_review()`: a compare-and-set on a one-time
token per draft, so double taps, Telegram retries and old buttons change nothing. It needs no bot
token (it answers the tap in the webhook response). Fail closed: if a draft can't be sent, it is
marked failed and can never be approved; unanswered drafts expire after `REVIEW_HOURS`.

### Instagram (free, Standard Access)

1. The Instagram account must be **professional** (Business or Creator). No Facebook Page is needed.
2. https://developers.facebook.com/apps → **Create app** → use case **Other** → type **Business**.
3. Add the **Instagram** product → **API setup with Instagram business login** → **Generate token** next
   to your account (log in to Instagram). Dashboard tokens are long-lived (60 days). Posting only to
   your own account needs Standard Access, not App Review.
   Permissions to tick when generating the token (regenerate it after adding one, then update the
   `IG_ACCESS_TOKEN` secret):

   | Permission (Instagram login / Facebook login) | Used for | Without it |
   |---|---|---|
   | `instagram_business_basic` / `instagram_basic` | account, followers | required |
   | `instagram_business_content_publish` / `instagram_content_publish` | reels, carousels, Stories, trial reels | required |
   | `instagram_business_manage_comments` / `instagram_manage_comments` | the first comment and private comment digest | skipped quietly; owner is notified once about the missing permission |
   | `instagram_business_manage_insights` / `instagram_manage_insights` | post insights, niche performance, media kit totals and audience | skipped; the media kit lists the sections as not available |

4. Put the token in your local `.env` as `IG_ACCESS_TOKEN=` (or `gh secret set IG_ACCESS_TOKEN`).
5. `IG_API_VERSION` is set to `v27.0`. Run the workflow with `mode: check`: the report shows your
   Instagram `user_id`, username and publishing limit; store it with
   `gh variable set IG_USER_ID --body <user_id>`.
6. Set `AUTO_PUBLISH=true`. Only drafts you approve in Telegram are posted.

If publishing fails with Meta error code 10 ("Application does not have permission for this action"),
check the app's Instagram product/login setup and the permissions granted to the current token. Confirm
`instagram_business_content_publish` (Instagram Login) or `instagram_content_publish` (Facebook Login)
is granted, then generate a token again and replace the `IG_ACCESS_TOKEN` secret. The workflow does not
retry a permission failure by removing the AI disclosure.

The token is renewed automatically every 7 days (`IG_TOKEN_REFRESH_DAYS`) and the renewed copy is kept in
`bk_settings` (service role only). Replacing the `IG_ACCESS_TOKEN` secret always takes precedence. If
renewal keeps failing, the bot warns you on Telegram 10 days before expiry.

## 4. Idempotency, locking and recovery

- `bk_claim_job` inserts or takes over the day's row atomically with a 30-minute lease, longer
  than the job timeout. Every later write is filtered by the owning `run_id`, so a stale run cannot
  overwrite a newer one.
- `draft`, `approved`, `rejected`, `expired`, `publishing` and `published` days are never re-claimed.
  `bk_begin_publish` gives one run ownership of an approved draft before it is posted; if posting
  fails before `media_publish`, the draft stays approved and a later run retries. A `failed` day, or a `running`
  day whose lease expired (job killed by the timeout), gets up to two retries (`MAX_ATTEMPTS_PER_DAY=3`). Backup runs can also consume attempts.
- New drafts store a hash of each media URL in order, the expected size and type, and a SHA-256
  hash of the first 4 KiB. The app requests that byte range after upload and again before posting
  pending files. It compares the file header, prefix and reported size when available. A mismatch
  after approval leaves the job approved for another attempt within its posting window. The alert
  identifies the affected format and file number. Older drafts without fingerprints retain their
  original behavior. Same-size damage beyond the sampled bytes can go undetected.
- The Instagram container ID is saved (`status=publishing`) **before** `media_publish`. If the job
  dies there, the next run **reconciles** instead of re-posting. It asks Instagram for the container
  status. A `PUBLISHED` response records the post even during quiet hours or after the deadline.
  If the original response was lost, its media ID may be missing, so analytics for that post
  will be unavailable. A pending Telegram confirmation still goes through the channel check.
- A `FINISHED` container can be sent only during the posting window, outside quiet hours,
  with `AUTO_PUBLISH` enabled and Instagram quota available. It reuses the original slot.
  Unreviewed automatic jobs have a 24-hour recovery window. For older jobs without a deadline,
  the window starts at the last recorded update. Without either timestamp the app skips publication.
  Temporary files remain available while recovery is pending within this window.
- A dead container (`ERROR` or `EXPIRED`) can reopen the day for a retry only while the posting
  window is open and neither destination has a recorded delivery or an uncertain send. A confirmed
  Telegram post counts as live. An unresolved Telegram send with a dead Instagram container
  requires checking the channel manually. The admin receives a warning.
- Two posts per day: formats post strictly in order (reel, then carousel), so the saved container
  always belongs to the first format not yet recorded in `package.posts`. After a reconciled reel the
  job goes back to `approved` (lease cleared) and a later run posts the carousel. If the carousel's
  container is `ERROR`/`EXPIRED` while the reel is live, the day is finished as `published` and you are
  told; it is never marked `failed`, because a failed day can be drafted again. Each post charges one
  slot of `IG_DAILY_PUBLISH_LIMIT` (2) on the draft's own day, once. The Story and the first comment
  are never retried or reconciled.
- Manual reset (only after checking Instagram): in the SQL editor,
  `update bk_jobs set status='failed', attempts=0 where day='YYYY-MM-DD';`

- Telegram channel posts are marked `sending` before the request. If Telegram times out after a send,
  the next run looks in the channel (bots never receive their own posts as updates, so it silently
  forwards the newest channel messages to the admin chat, compares their text and deletes the copies):
  found -> marked as posted (no duplicate); still missing after `CHANNEL_CONFIRM_MINUTES` (15) -> sent
  again (nothing lost). `mode: check` proves the look-up on the latest real post. A draft counts as
  published only when every destination is done; Instagram is never posted twice (its media id is stored).
- Gemini health is remembered in `bk_settings`: after it fails in 2 runs in a row (`GEMINI_DEMOTE_AFTER`),
  With `AI_PROVIDER=auto`, Groq goes first for 24 hours after two failed Gemini runs. The draft test follows the same ordering without updating provider health. Groq receives a shorter discovery prompt and up to ten evidence excerpts. The fact check still uses the selected source excerpts. Use `CONTENT_MODE=auto` with Telegram review to defer outage alerts and offer a basic card on the final attempt. Editorial skips and rejected fact checks never trigger that fallback.

## 5. Free-tier guards (hard stops — the code never enables billing)

| Guard | Default | Enforced by |
|---|---|---|
| AI requests per day, per provider (Pacific day for Gemini, UTC otherwise) | 20 (a run uses 2–3) | `bk_consume_quota` before every call |
| Instagram feed posts per day | 2 (reel + carousel of one story) | `bk_consume_quota` + Instagram `content_publishing_limit` |
| Instagram Stories per day | 2 (one per feed post), counted separately | `bk_consume_quota`; made only while Instagram's limit still has room for the pending feed post |
| Actions minutes per month | 1,200 (runtime rounded up + 2 min setup). Expected use ≈ 330/month: three runs a day plus a once-a-day keepalive job (≈30 min/month, not counted by the guard) | checked before work starts |
| Active temporary media | 500 MB | checked before upload |
| Database size | 400 MB | `bk_db_size()` before work starts |
| Run log retention | 90 days | pruned every run |

When a guard trips, the run stops with `QuotaExceeded` and resumes automatically in the next period.

## 6. Free-tier facts (checked 2026-11-29; re-check before relying on them)

| Service | Free allowance (official pages) | Notes |
|---|---|---|
| GitHub Actions | GitHub Free: **$12/month of included compute** (≈2,000 Linux 2-core minutes at $0.006/min). 500 MB artifacts, 10 GB cache. | Without a payment method, usage is **blocked, not billed**, once the allowance is spent. Public repos are free. The 60-day inactivity auto-disable of scheduled workflows is documented for **public** repositories; for private ones it is unconfirmed. Schedules can be delayed or dropped at busy times. [docs](https://docs.github.com/en/billing/concepts/product-billing/github-actions), [schedule](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) |
| Supabase | 500 MB database per project, 1 GB file storage, 5 GB egress, 50 MB max upload, 2 active free projects | Free projects **pause after 1 week of inactivity**; the daily run keeps it active. Over quota → restrictions, not charges. Quotas other than DB size are per organization. The gazzysoftwares organization now has 2 active free projects (its default project + beyond-known), which is the Free-plan cap. Commercial use: not confirmed from the terms. [pricing](https://supabase.com/pricing), [billing](https://supabase.com/docs/guides/platform/billing-on-supabase) |
| Gemini API | Free tier needs only an AI Studio key, no billing account. Per-model limits are shown only in AI Studio (https://aistudio.google.com/rate-limit) and reset at midnight Pacific | Free-tier content **is used to improve Google products**: don't send confidential data. The terms target business/professional use. **Only paid services may be used when serving users in the EEA, Switzerland or the UK.** [terms](https://aistudio.google.com/docs/terms), [pricing](https://aistudio.google.com/docs/pricing) |
| Cloudinary (alternative) | 25 credits/month, images ≤10 MB, videos ≤100 MB, no card | Commercial use: not confirmed. [pricing](https://cloudinary.com/pricing) |
| Supabase Edge Functions | 500,000 invocations/month, 150 s wall clock, 2 s CPU per request, 100 functions on Free | One invocation per button tap. [pricing](https://supabase.com/pricing), [limits](https://supabase.com/docs/guides/functions/limits) |
| Telegram Bot API | Free | Webhook replies can carry one API call (used to answer the tap). [docs](https://core.telegram.org/bots/api#making-requests-when-getting-updates) |
| Openverse API | No key needed; measured anonymous limits 100 requests/minute, 1,000/day (response headers, 2026-11-30) | Up to 3 searches per draft (2–3 AI-suggested queries); candidates are ranked by title/tag match to the story, then the AI picks one (Gemini sees thumbnails) or rejects all, in which case the built-in artwork is used. Only `cc0`, `pdm` and `by` licences are requested; the credit goes on the cover slide and in the caption. |
| Reel music | 1) a curated library of 42 Kevin MacLeod tracks on Wikimedia Commons (`music_library.json`, CC BY 3.0, credited), each with its measured tempo (`bpm`) and beat clarity (`pulse`, 0-1). Tracks are matched to the story's mood and niche, then ranked for energy and above all a clear beat; sleepy tracks (energy 1) are never used outside Health & Mind, and recent tracks aren't repeated. The reel is cut to the chosen track's beat and starts on a strong beat of its most energetic stretch. 2) otherwise Openverse audio search (Freesound/Wikimedia, CC0/CC BY). 3) otherwise an original generated pulse bed (kick, hats, bass, arpeggio at exactly 120 BPM, which is also the reel's default grid). Open-search results are ranked up for drive words (beat, driving, upbeat...) and down for ambient/calm ones. Every reel has audio, loudness-normalised in two passes to -14 LUFS (one fixed gain, so the track keeps its punch), with a 30 ms fade in and a short fade out. Instagram's own trending-music library can't be used through the API, and uploading copyrighted songs gets reels muted. |
| Instagram API | 100 API-published posts per rolling 24 h (the carousel section of the same page and the limit's reference page say 50); the limit counts published containers, so Stories count too. A normal day uses 4 (reel, carousel, two Stories) | `content_publishing_limit` is checked before every publish. [docs](https://developers.facebook.com/docs/instagram-platform/content-publishing/) |
| Vercel Hobby / Netlify Free | Optional dashboard hosting only | Vercel Hobby has historically been limited to personal, non-commercial use; the current Hobby page did not state this, so treat it as unconfirmed and check before commercial use. Netlify Free: 300 credits; commercial use and overage behaviour not confirmed. |

## 7. Optional pieces

- **Admin dashboard (Vercel/Netlify):** not included. If you build one, read data through a
  server-side function that holds the secret key, or add narrowly scoped RLS policies for an
  authenticated admin user. Never ship `SUPABASE_SECRET_KEY` to the browser.
- **Browser automation:** not used; the workflow does not install Playwright or a browser. Slides and
  reels are rendered with Pillow and FFmpeg.
- **Narration:** `VOICEOVER=gemini` uses Gemini TTS first and Kokoro on the CPU as its fallback
  (`requirements-voice.txt`). Gemini audio is word-aligned locally with faster-whisper when the optional
  `requirements-align.txt` dependencies and model are available. `VOICEOVER=auto` uses Kokoro only;
  `VOICEOVER=off` makes a music-only reel.

## 8. Local fallback

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py check
.\.venv\Scripts\python.exe main.py run        # SQLite unless SUPABASE_* is set in .env
```

Prefer Windows Task Scheduler or cron running `main.py run` once a day. The `daemon` command remains
as a local-only option and refuses to start on GitHub Actions.

> GitHub Models was evaluated as a key-free option on 2026-11-29, but `models.github.ai` returned only
> a placeholder `OK` for every request (including from GitHub-hosted runners), so it is not used.

## Security (public repository)

The repository is public, so GitHub Actions minutes are free, and run logs and artifacts are readable by anyone.

- Keys and tokens live only in Actions **secrets**; never commit them. GitHub masks secret values in logs.
- Secrets are passed only to the workflow's `Run` step, so checkout, setup and `pip install` (third-party
  package code) never see them. Actions are pinned to commit SHAs.
- The Instagram token renewed by the run (stored in `bk_settings`) is masked in logs as soon as it is loaded.
- Draft artifacts (kept 3 days) hold only the draft's text and media; media URLs use random keys.
- The database denies the public `anon`/`authenticated` roles everything (RLS on, no policies, privileges
  revoked); only the secret key can read or write. The review webhook checks Telegram's secret header and
  the admin's user ID; the scheduler Worker answers only its cron trigger.
- Secret scanning with push protection is on: GitHub blocks a push that contains a recognised key.
