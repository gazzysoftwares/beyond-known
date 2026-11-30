-- Beyond Known v4: server-side settings the runs maintain themselves (the auto-refreshed Instagram
-- token). Same lockdown as every bk_* table: RLS on, no policies, only service_role.
create table if not exists public.bk_settings (
  key text primary key,
  value text not null,
  updated_at timestamptz not null default now()
);
alter table public.bk_settings enable row level security;
revoke all on table public.bk_settings from public, anon, authenticated;
grant select, insert, update, delete on table public.bk_settings to service_role;
update public.bk_schema_info set version = greatest(version, 4);
