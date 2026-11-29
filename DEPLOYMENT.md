# Deploying Beyond Known for free (GitHub Actions + Supabase)

No VPS, no credit card, no paid plan, and no polling process. Once a day a GitHub Actions job starts,
does its work in under 20 minutes, writes all state to Supabase, deletes its temporary media, and exits.

```
GitHub Actions (cron 13:23 UTC + manual dispatch, 20-min timeout, one run at a time)
  └─ python main.py run
       ├─ preflight: config, fonts, FFmpeg            (before claiming the day, so no attempt is wasted)
       ├─ Supabase Postgres (Data API, secret key)    jobs · runs · quota_usage · media_objects · analytics · run_events
       │    ├─ bk_claim_job()    atomic per-day lease lock (no double runs)
       │    └─ bk_consume_quota() atomic free-tier counters
       ├─ Telegram public previews + RSS → Gemini draft → Gemini fact-check
       ├─ Pillow slides / FFmpeg reel
       ├─ Supabase Storage (public bucket, temporary)  →  Instagram containers → media_publish
       └─ delete temporary media · fetch post insights · persist the run log
```

Local execution stays available: without Supabase settings the same code uses `state.sqlite3`.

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
| `GEMINI_API_KEY` | optional – only if you prefer Gemini over GitHub Models |
| `AI_API_KEY` | optional – for an OpenAI-compatible provider (`AI_BASE_URL`) |
| `IG_ACCESS_TOKEN` | only when `AUTO_PUBLISH=true` |
| `CLOUDINARY_API_SECRET` / `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` | only for those media backends |

| Variables (plain text) | Example |
|---|---|
| `SUPABASE_URL` | `https://zojfhctgxhfeogpnzihk.supabase.co` (already set) |
| `AI_PROVIDER` | `auto` (default) → GitHub Models inside Actions when no Gemini key is set |
| `AI_MODEL` | GitHub Models id, default `openai/gpt-4.1-mini` |
| `GEMINI_MODEL` | only with `GEMINI_API_KEY` |
| `AUTO_PUBLISH` | `false` until you have reviewed several drafts |
| `IG_USER_ID`, `IG_API_VERSION` | from your Meta app |
| `CONTENT_FORMAT`, `TIMEZONE`, `PRIMARY_CHANNEL`, `TELEGRAM_CHANNELS`, `RSS_FEEDS`, `MIN_BRAND_FIT` | optional overrides |
| `MEDIA_BACKEND` (`supabase`/`cloudinary`/`s3`), `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `S3_*` | optional |
| `GEMINI_DAILY_REQUEST_LIMIT`, `IG_DAILY_PUBLISH_LIMIT`, `ACTIONS_MONTHLY_MINUTES_BUDGET`, `STORAGE_MAX_BYTES`, `DB_MAX_BYTES` | optional guard overrides |

With the GitHub CLI (it prompts for the value, so it never appears in shell history):
`gh secret set SUPABASE_SECRET_KEY -R gazzysoftwares/beyond-known`.

## 3. Workflows

- `.github/workflows/daily.yml`: runs on `cron: '23 13 * * *'` (18:53 IST) and on **Run workflow**
  (manual dispatch) with `mode`:
  - `check`: validates the configuration, schema, database size and quotas. Generates nothing.
  - `check-media`: also uploads, verifies and deletes a tiny probe file in the media bucket.
  - `run`: the full daily job. Drafts (`output/`) are kept as a 3-day artifact for review.
- `.github/workflows/ci.yml`: offline unit tests plus a demo carousel/reel render on every push. Needs no secrets.

Speed: sparse checkout, a pip cache, no Playwright/browser download, and FFmpeg/DejaVu are
installed only if the runner image lacks them (FFmpeg is currently missing from `ubuntu-24.04` and takes ~20 s). The CI job takes ~1 minute; a full run's duration has not been measured yet. A shared 16-minute
deadline bounds the Gemini calls and Instagram container waits, and the job has a hard
`timeout-minutes: 20`. `concurrency` serialises runs.

First deployment:

1. `SUPABASE_SECRET_KEY` is already set: Actions → **Daily post** → Run workflow → `check-media`.
2. Run `mode: check-ai` to confirm the AI provider answers, then `mode: run` (AUTO_PUBLISH stays
   false) and download the draft artifact. With no Gemini key the job uses **GitHub Models** through
   the built-in `GITHUB_TOKEN` (`permissions: models: read`), so no extra account, key or billing is needed.
3. When drafts look right, add the Instagram settings and set `AUTO_PUBLISH=true`.

## 4. Idempotency, locking and recovery

- `bk_claim_job` inserts or takes over the day's row atomically with a 30-minute lease, longer
  than the job timeout. Every later write is filtered by the owning `run_id`, so a stale run cannot
  overwrite a newer one.
- `draft`, `publishing` and `published` days are never re-claimed. A `failed` day, or a `running`
  day whose lease expired (job killed by the timeout), gets one more attempt (`MAX_ATTEMPTS_PER_DAY=2`).
- The Instagram container ID is saved (`status=publishing`) **before** `media_publish`. If the job
  dies there, the next run **reconciles** instead of re-posting. It asks Instagram for the container
  status: `PUBLISHED` → recorded as published; `FINISHED` → published once; `ERROR`/`EXPIRED` →
  marked failed (nothing was posted).
- Manual reset (only after checking Instagram): in the SQL editor,
  `update bk_jobs set status='failed', attempts=0 where day='YYYY-MM-DD';`

## 5. Free-tier guards (hard stops — the code never enables billing)

| Guard | Default | Enforced by |
|---|---|---|
| AI requests per day (Pacific day for Gemini, UTC otherwise) | 6 (a run uses 2) | `bk_consume_quota` before every call |
| Instagram `media_publish` per day | 1 | `bk_consume_quota` + Instagram `content_publishing_limit` |
| Actions minutes per month | 1,200 (runtime rounded up + 2 min setup) | checked before work starts |
| Active temporary media | 500 MB | checked before upload |
| Database size | 400 MB | `bk_db_size()` before work starts |
| Run log retention | 90 days | pruned every run |

When a guard trips, the run stops with `QuotaExceeded` and resumes automatically in the next period.

## 6. Free-tier facts (checked 2026-11-29; re-check before relying on them)

| Service | Free allowance (official pages) | Notes |
|---|---|---|
| GitHub Actions | GitHub Free: **$12/month of included compute** (≈2,000 Linux 2-core minutes at $0.006/min). 500 MB artifacts, 10 GB cache. | Without a payment method, usage is **blocked, not billed**, once the allowance is spent. Public repos are free. The 60-day inactivity auto-disable of scheduled workflows is documented for **public** repositories; for private ones it is unconfirmed. Schedules can be delayed or dropped at busy times. [docs](https://docs.github.com/en/billing/concepts/product-billing/github-actions), [schedule](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) |
| Supabase | 500 MB database per project, 1 GB file storage, 5 GB egress, 50 MB max upload, 2 active free projects | Free projects **pause after 1 week of inactivity**; the daily run keeps it active. Over quota → restrictions, not charges. Quotas other than DB size are per organization. The gazzysoftwares organization now has 2 active free projects (its default project + beyond-known), which is the Free-plan cap. Commercial use: not confirmed from the terms. [pricing](https://supabase.com/pricing), [billing](https://supabase.com/docs/guides/platform/billing-on-supabase) |
| GitHub Models | Free, rate-limited access for every GitHub account; limits vary by model and are not published as fixed numbers (the free tier also caps input at roughly 8k tokens, so the app sends a compact input) | Used by default in Actions via `GITHUB_TOKEN`. Exceeding the free limits fails the request; it does not bill unless paid usage is explicitly opted into. [docs](https://docs.github.com/en/github-models/use-github-models/prototyping-with-ai-models), [billing](https://docs.github.com/en/billing/concepts/product-billing/github-models) |
| Gemini API | Per-model limits are shown only in AI Studio (https://aistudio.google.com/rate-limit) and reset at midnight Pacific | Free-tier content **is used to improve Google products**: don't send confidential data. The terms target business/professional use. **Only paid services may be used when serving users in the EEA, Switzerland or the UK.** [terms](https://aistudio.google.com/docs/terms), [pricing](https://aistudio.google.com/docs/pricing) |
| Cloudinary (alternative) | 25 credits/month, images ≤10 MB, videos ≤100 MB, no card | Commercial use: not confirmed. [pricing](https://cloudinary.com/pricing) |
| Instagram API | 100 API-published posts per rolling 24 h (the carousel section of the same page says 50) | `content_publishing_limit` is checked before every publish. [docs](https://developers.facebook.com/docs/instagram-platform/content-publishing/) |
| Vercel Hobby / Netlify Free | Optional dashboard hosting only | Vercel Hobby has historically been limited to personal, non-commercial use; the current Hobby page did not state this, so treat it as unconfirmed and check before commercial use. Netlify Free: 300 credits; commercial use and overage behaviour not confirmed. |

## 7. Optional pieces

- **Admin dashboard (Vercel/Netlify):** not included. If you build one, read data through a
  server-side function that holds the secret key, or add narrowly scoped RLS policies for an
  authenticated admin user. Never ship `SUPABASE_SECRET_KEY` to the browser.
- **Telegram admin bot:** this codebase has none (Telegram is only read from public channel previews).
  If you add one, run it webhook-style, for example as a Supabase Edge Function that calls GitHub's
  `workflow_dispatch` API, instead of a long-polling process.
- **Playwright / TTS:** not used. Slides are rendered with Pillow and reels are silent, which keeps
  installs fast.

## 8. Local fallback

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py check
.\.venv\Scripts\python.exe main.py run        # SQLite unless SUPABASE_* is set in .env
```

Prefer Windows Task Scheduler or cron running `main.py run` once a day. The `daemon` command remains
as a local-only option and refuses to start on GitHub Actions.
