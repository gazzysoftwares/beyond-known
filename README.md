# Beyond Known · daily Instagram studio

**Cloud deployment (free, serverless):** GitHub Actions + Supabase + Gemini free tier. See [DEPLOYMENT.md](DEPLOYMENT.md). Everything below also works locally with SQLite.

A low-cost Python starter for original English science, technology and curiosity content. Public Telegram text posts are story leads, never proof. Fresh RSS excerpts supply evidence. A separate model review rejects unsupported drafts. The application may skip a day when evidence is insufficient.

## Quick start (Windows PowerShell)
Install Python 3.11+ and FFmpeg (available on PATH). Extract the ZIP, open PowerShell in this directory, then:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py demo --format carousel
.\.venv\Scripts\python.exe main.py sources
```

Linux/macOS: `python3 -m venv .venv`, `.venv/bin/python -m pip install -r requirements.txt`, `.venv/bin/python main.py sources`.

Edit `.env` with any text editor. Add comma-separated public channel usernames to `TELEGRAM_CHANNELS`; `PRIMARY_CHANNEL` is always collected first and is the editorial reference. The public HTML reader fetches only the latest preview page, not all history or media-only posts. If Telegram blocks your host, the program logs the issue and uses RSS; authenticated Telegram access is not implemented. Use `main.py sources` to inspect live retrieval. Change `editorial.md` to match your actual channel's niche and style.

## Generation
AI: get a free Gemini API key at https://aistudio.google.com/apikey (no billing needed) and set `GEMINI_API_KEY`. Leave `GEMINI_MODEL` empty to auto-select the newest stable Flash model. You can add an OpenAI-compatible fallback (`AI_BASE_URL`, `AI_API_KEY`, `AI_MODEL`), for example a Groq or OpenRouter free tier. Free-tier availability and quotas depend on the account and model. No paid image generation is required. Fonts are bundled in `fonts/` (Anton for display headlines, Inter for text, JetBrains Mono for labels; all SIL Open Font License, licence files alongside), so renders look the same everywhere; DejaVu/Arial are only a fallback.

```powershell
.\.venv\Scripts\python.exe main.py run
```

Output: `output/YYYY-MM-DD/` with JPG slides or an MP4 reel cut to the beat of its soundtrack, caption, source links, fact-check notes, accessibility text and JSON package. Slides and reels are designed around the story's cover photo (see DEPLOYMENT.md, Post style); without one the renderer uses original abstract orbital artwork. Daily format alternates based on the calendar date; set `CONTENT_FORMAT=carousel` or `reel` to override. `demo` generates mock design assets without API keys and never publishes. The evidence gate uses two different source domains plus a second AI review. Different domains are not proof of independent reporting; the model checks for syndication, but cannot guarantee factual correctness. Only RSS excerpts are checked, not entire papers or web pages; this can cause frequent safe skips. Freshness is a proxy for timeliness, not measured social-media trends. Post insights (reach, likes, comments, saves, shares, views) are fetched for 7 days after publishing and stored in `bk_analytics`; they are not yet fed back into topic selection. No Google Trends/Instagram trends integration. No voiceover. Reel music, beat sync and hashtags are described in DEPLOYMENT.md.

## Live publication (optional after testing)
1. Create your Instagram Creator or Business account. This project does not create accounts.
2. Set up a Meta app using Instagram Login; grant the relevant account permissions `instagram_business_basic` and `instagram_business_content_publish`. Obtain the Instagram user ID, access token and your supported API version. Follow https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/content-publishing/ and https://www.postman.com/meta/instagram/ . Tokens expire; renew them according to Meta's instructions. Do not paste them in chat or commit `.env`.
3. Configure temporary public media hosting (Instagram fetches media by URL). The default is the Supabase Storage bucket `beyond-known-media` (free plan, set `SUPABASE_URL` and `SUPABASE_SECRET_KEY`). Alternatives: Cloudinary free plan (`CLOUDINARY_*`) or any S3-compatible bucket such as R2 (`S3_*`, plus `pip install -r requirements-optional.txt`). Uploaded objects are tracked in the database and deleted right after a successful publish, or after `MEDIA_RETENTION_HOURS`.
4. Test generation with `AUTO_PUBLISH=false`. Once reviewed, set `AUTO_PUBLISH=true` before the next daily run. The program creates media containers, waits for processing, then publishes. It has not been live-tested with Meta credentials in this environment; check permission/version compatibility and verify on a test account before unattended operation.
5. Schedule it. **Recommended:** the included GitHub Actions workflow (`.github/workflows/daily.yml`), which runs once a day with no machine of your own (see DEPLOYMENT.md). **Local fallback:** Windows Task Scheduler or cron running `main.py run` once per day, or keep `main.py daemon` running (it polls the clock; local only). Default local time is 19:30 Asia/Kolkata, an initial test time, not an empirically optimal posting time.

## Safety and retries
State lives in Supabase (`bk_jobs` and related tables) in the cloud, or `state.sqlite3` locally; the SQLite schema migrates itself in place. Each local date is claimed atomically with a lease lock, so only one run can work on a day. `draft`, `publishing` and `published` days are final. A `failed` day, or one whose run was killed (expired lease), gets one retry (`MAX_ATTEMPTS_PER_DAY`). The Instagram container ID is stored before `media_publish`. If a run dies there, the next run asks Instagram for the container status and records or completes the post instead of re-posting. Free-tier guards (Gemini calls, publishes, Actions minutes, storage and database size) stop a run rather than incur charges. `main.py check` prints the configuration, schema and quota usage without generating anything. Inspect local state using `python -c "import sqlite3; print(sqlite3.connect('state.sqlite3').execute('SELECT day,status,topic,attempts FROM jobs').fetchall())"`. Only after confirming on Instagram that nothing was posted, set that day's status to `failed` and `attempts` to 0 to retry. Preserve existing topic history. Exact duplicate topics are blocked and recent topic history is given to the AI; semantic duplicate prevention is not guaranteed. Sources and prompts are untrusted and model output is validated, but no AI-only moderation is infallible. Review sensitive stories and use original or licensed assets only.

## Tests
`python -m unittest -v` runs offline tests of channel parsing, Telegram/RSS parsing, evidence validation, image rendering, SQLite migrations, lease locking, quota caps, Supabase request building, publish idempotency and reconciliation, and media cleanup. CI runs them on every push (`.github/workflows/ci.yml`). Live retrieval, AI, storage and publication require your network and credentials.
