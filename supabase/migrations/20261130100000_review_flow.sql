-- Beyond Known v2: human review through Telegram before anything is posted.
--   draft (pending review) --bk_review--> approved | rejected
--   approved --bk_begin_publish--> (owned by a run) --> publishing --> published
--   draft/approved past review_deadline --> expired (by the next run)
-- Additive and backward compatible with v1 code.

alter table public.bk_jobs drop constraint if exists bk_jobs_status_check;
alter table public.bk_jobs add constraint bk_jobs_status_check
  check (status in ('running','draft','approved','rejected','expired','failed','publishing','published'));

alter table public.bk_jobs add column if not exists review_token text not null default '';
alter table public.bk_jobs add column if not exists review_deadline timestamptz;
alter table public.bk_jobs add column if not exists reviewed_at timestamptz;
alter table public.bk_jobs add column if not exists media_urls jsonb;

-- Records the reviewer's decision. Compare-and-set: only a 'draft' whose one-time token matches and
-- whose review window is open can change, so repeated taps, Telegram retries and buttons from an
-- older draft of the same day are harmless. Returns 'ok' or the job's current status.
create or replace function public.bk_review(p_day date, p_token text, p_decision text)
returns text
language plpgsql set search_path = '' as $$
declare s text;
begin
  if p_decision not in ('approved','rejected') or coalesce(p_token,'') = '' then return 'invalid'; end if;
  update public.bk_jobs
     set status = p_decision, reviewed_at = now()
   where day = p_day and status = 'draft' and review_token = p_token
     and (review_deadline is null or review_deadline > now());
  if found then return 'ok'; end if;
  select status into s from public.bk_jobs where day = p_day;
  return coalesce(s, 'not_found');
end $$;

-- A run takes ownership of an approved job before publishing it (new run_id + lease), so two runs
-- can never publish the same approved post.
create or replace function public.bk_begin_publish(p_day date, p_run_id text, p_lease_seconds integer)
returns boolean
language plpgsql set search_path = '' as $$
begin
  update public.bk_jobs
     set run_id = p_run_id, lease_expires = now() + make_interval(secs => p_lease_seconds), error = ''
   where day = p_day and status = 'approved'
     and (lease_expires is null or lease_expires < now())
     and (review_deadline is null or review_deadline > now());
  return found;
end $$;

revoke all on function public.bk_review(date, text, text) from public, anon, authenticated;
revoke all on function public.bk_begin_publish(date, text, integer) from public, anon, authenticated;
grant execute on function public.bk_review(date, text, text) to service_role;
grant execute on function public.bk_begin_publish(date, text, integer) to service_role;

update public.bk_schema_info set version = greatest(version, 2);
