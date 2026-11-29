-- Beyond Known: persistent state for serverless (GitHub Actions) execution.
-- Tables use the bk_ prefix in the public schema (exposed by the Data API).
-- RLS is enabled with NO policies and all privileges are revoked from anon/authenticated,
-- so the publishable key gets nothing; only the server-side secret key (service_role) can use them.

create table if not exists public.bk_schema_info (
  id boolean primary key default true check (id),
  version integer not null
);

create table if not exists public.bk_jobs (
  day date primary key,
  status text not null check (status in ('running','draft','failed','publishing','published')),
  topic text not null default '',
  format text not null default '',
  container text not null default '',
  media text not null default '',
  run_id text not null default '',
  lease_expires timestamptz,
  attempts integer not null default 0,
  package jsonb,
  error text not null default '',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.bk_runs (
  run_id text primary key,
  day date not null,
  trigger text not null default '',
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  duration_seconds integer,
  outcome text not null default 'running'
);

create table if not exists public.bk_quota_usage (
  period text not null,
  resource text not null,
  used bigint not null default 0,
  updated_at timestamptz not null default now(),
  primary key (period, resource)
);

create table if not exists public.bk_media_objects (
  id bigint generated always as identity primary key,
  day date not null,
  backend text not null,
  object_key text not null,
  public_url text not null,
  bytes bigint not null default 0,
  status text not null default 'active' check (status in ('active','deleted')),
  created_at timestamptz not null default now(),
  deleted_at timestamptz,
  unique (backend, object_key)
);
create index if not exists bk_media_objects_active on public.bk_media_objects (status, created_at);

create table if not exists public.bk_analytics (
  media_id text primary key,
  day date not null,
  metrics jsonb not null default '{}'::jsonb,
  fetched_at timestamptz not null default now()
);

create table if not exists public.bk_run_events (
  id bigint generated always as identity primary key,
  run_id text not null default '',
  day date,
  level text not null default 'info',
  message text not null,
  created_at timestamptz not null default now()
);
create index if not exists bk_run_events_created on public.bk_run_events (created_at);

-- Row Level Security: deny-by-default for every client role. service_role bypasses RLS.
alter table public.bk_schema_info   enable row level security;
alter table public.bk_jobs          enable row level security;
alter table public.bk_runs          enable row level security;
alter table public.bk_quota_usage   enable row level security;
alter table public.bk_media_objects enable row level security;
alter table public.bk_analytics     enable row level security;
alter table public.bk_run_events    enable row level security;

create or replace function public.bk_touch_updated_at() returns trigger
language plpgsql set search_path = '' as $$
begin new.updated_at := now(); return new; end $$;
drop trigger if exists bk_jobs_touch on public.bk_jobs;
create trigger bk_jobs_touch before update on public.bk_jobs
  for each row execute function public.bk_touch_updated_at();

-- Atomic daily claim. Exactly one run may own a day at a time (lease-based lock).
-- 'draft', 'publishing' and 'published' are never re-claimed automatically.
-- 'failed' or an expired 'running' lease may be re-claimed while attempts < p_max_attempts.
create or replace function public.bk_claim_job(
  p_day date, p_run_id text, p_lease_seconds integer, p_max_attempts integer
) returns jsonb
language plpgsql set search_path = '' as $$
declare j public.bk_jobs%rowtype;
begin
  insert into public.bk_jobs (day, status, run_id, lease_expires, attempts)
  values (p_day, 'running', p_run_id, now() + make_interval(secs => p_lease_seconds), 1)
  on conflict (day) do nothing;
  if found then return jsonb_build_object('claimed', true, 'status', 'running', 'attempts', 1); end if;

  select * into j from public.bk_jobs where day = p_day for update;
  if (j.status = 'failed' or (j.status = 'running' and j.lease_expires < now()))
     and j.attempts < p_max_attempts then
    update public.bk_jobs
       set status = 'running', run_id = p_run_id, error = '',
           lease_expires = now() + make_interval(secs => p_lease_seconds),
           attempts = j.attempts + 1
     where day = p_day;
    return jsonb_build_object('claimed', true, 'status', 'running', 'attempts', j.attempts + 1);
  end if;
  return jsonb_build_object('claimed', false, 'status', j.status, 'attempts', j.attempts);
end $$;

-- Atomic quota consumption: succeeds only if used + amount <= limit.
create or replace function public.bk_consume_quota(
  p_period text, p_resource text, p_amount bigint, p_limit bigint
) returns boolean
language plpgsql set search_path = '' as $$
begin
  if p_amount > p_limit then return false; end if;
  insert into public.bk_quota_usage as q (period, resource, used)
  values (p_period, p_resource, p_amount)
  on conflict (period, resource) do update
     set used = q.used + excluded.used, updated_at = now()
   where q.used + excluded.used <= p_limit;
  return found;
end $$;

-- Database size for free-tier enforcement (500 MB on the Free plan).
create or replace function public.bk_db_size() returns bigint
language sql stable security definer set search_path = '' as $$
  select pg_catalog.pg_database_size(pg_catalog.current_database())
$$;

-- Lock down: functions are executable by PUBLIC by default.
revoke all on function public.bk_touch_updated_at() from public, anon, authenticated;
revoke all on function public.bk_claim_job(date, text, integer, integer) from public, anon, authenticated;
revoke all on function public.bk_consume_quota(text, text, bigint, bigint) from public, anon, authenticated;
revoke all on function public.bk_db_size() from public, anon, authenticated;
grant execute on function public.bk_claim_job(date, text, integer, integer) to service_role;
grant execute on function public.bk_consume_quota(text, text, bigint, bigint) to service_role;
grant execute on function public.bk_db_size() to service_role;

do $$
declare t text;
begin
  foreach t in array array['bk_schema_info','bk_jobs','bk_runs','bk_quota_usage','bk_media_objects','bk_analytics','bk_run_events'] loop
    execute format('revoke all on table public.%I from public, anon, authenticated', t);
    execute format('grant select, insert, update, delete on table public.%I to service_role', t);
  end loop;
end $$;
revoke all on sequence public.bk_media_objects_id_seq, public.bk_run_events_id_seq from public, anon, authenticated;
grant usage, select on sequence public.bk_media_objects_id_seq, public.bk_run_events_id_seq to service_role;

insert into public.bk_schema_info (id, version) values (true, 1)
  on conflict (id) do update set version = greatest(public.bk_schema_info.version, excluded.version);

-- Media bucket: public read (Meta must fetch the URL), writes only via the secret key.
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('beyond-known-media', 'beyond-known-media', true, 52428800, array['image/jpeg','video/mp4'])
on conflict (id) do update set public = true, file_size_limit = excluded.file_size_limit,
  allowed_mime_types = excluded.allowed_mime_types;
