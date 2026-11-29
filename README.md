# Beyond Known · daily Instagram studio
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
Get a Gemini API key at https://aistudio.google.com/apikey and choose an available text model that supports JSON output at https://ai.google.dev/gemini-api/docs/models. Set both `GEMINI_API_KEY` and `GEMINI_MODEL`. Free-tier availability and quotas depend on the account/model. No paid image generation is required. Install your own Space Grotesk, Inter and IBM Plex Mono fonts if desired and specify absolute font paths in `.env`; otherwise local DejaVu/Arial fonts are used. No fonts are bundled.

```powershell
.\.venv\Scripts\python.exe main.py run
```

Output: `output/YYYY-MM-DD/` with JPG slides or a silent animated MP4, caption, source links, fact-check notes, accessibility text and JSON package. The renderer uses original abstract orbital artwork, not retrieved photography. Daily format alternates based on the calendar date; set `CONTENT_FORMAT=carousel` or `reel` to override. `demo` generates mock design assets without API keys and never publishes. The evidence gate uses two different source domains plus a second AI review. Different domains are not proof of independent reporting; the model checks for syndication, but cannot guarantee factual correctness. Only RSS excerpts are checked, not entire papers or web pages; this can cause frequent safe skips. Freshness is a proxy for timeliness, not measured social-media trends. No Google Trends/Instagram trends or analytics feedback loop is implemented yet. No voiceover or music in this starter.

## Live publication (optional after testing)
1. Create your Instagram Creator or Business account. This project does not create accounts.
2. Set up a Meta app using Instagram Login; grant the relevant account permissions `instagram_business_basic` and `instagram_business_content_publish`. Obtain the Instagram user ID, access token and your supported API version. Follow https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/content-publishing/ and https://www.postman.com/meta/instagram/ . Tokens expire; renew them according to Meta's instructions. Do not paste them in chat or commit `.env`.
3. Create a dedicated S3-compatible media bucket (e.g., R2) with HTTPS public reads and private write credentials. Set S3 variables in `.env`. For R2 see https://developers.cloudflare.com/r2/buckets/public-buckets/ . Only put publication-ready assets in this bucket; enable a retention/lifecycle rule after enough time for Meta ingestion. Public media URLs are necessary for this URL-based publishing flow. Fees may apply depending on usage/provider.
4. Test generation with `AUTO_PUBLISH=false`. Once reviewed, set `AUTO_PUBLISH=true` before the next daily run. The program creates media containers, waits for processing, then publishes. It has not been live-tested with Meta credentials in this environment; check permission/version compatibility and verify on a test account before unattended operation.
5. Keep the process running on your PC or VPS:

```powershell
.\.venv\Scripts\python.exe main.py daemon
```

Default time: 19:30 Asia/Kolkata (an initial test time, not an empirically optimal posting time). The daemon needs to be running at the scheduled minute. Alternatively, use Windows Task Scheduler or cron to run `main.py run` once per day with the project's Python executable. A local PC must be awake; a VPS may cost money. No hosting or deployment is included.

## Safety and retries
`state.sqlite3` reserves one job per local date. A draft, failed run or in-progress run blocks another run on that date. A network failure after `media_publish` may leave status `publishing`; check Instagram before making any retry. Do not delete state blindly. Inspect using `python -c "import sqlite3; print(sqlite3.connect('state.sqlite3').execute('SELECT * FROM jobs').fetchall())"`. If and only if you have confirmed that no post was published for a date, remove that specific date's job via a local SQLite tool to retry. Preserve existing topic history. Exact duplicate topics are blocked and recent topic history is given to the AI; semantic duplicate prevention is not guaranteed. Sources and prompts are untrusted and model output is validated, but no AI-only moderation is infallible. Review sensitive stories and use original or licensed assets only.

## Tests
`python -m unittest -v` runs offline tests of channel parsing, Telegram/RSS parsing, evidence validation and image rendering. Live retrieval, AI, object storage and publication require your network and credentials.
