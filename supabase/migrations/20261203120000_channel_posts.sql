-- Beyond Known v6: the Telegram webhook records every post that appears in our channel, so a run can
-- tell whether an unconfirmed send actually went out (confirm it) or not (send it again).
create table if not exists public.bk_channel_posts (
  id bigint generated always as identity primary key,
  chat text not null,
  message_id bigint not null,
  media_group_id text not null default '',
  text_head text not null default '',
  posted_at timestamptz not null default now(),
  unique (chat, message_id)
);
create index if not exists bk_channel_posts_recent on public.bk_channel_posts (posted_at);
alter table public.bk_channel_posts enable row level security;
revoke all on table public.bk_channel_posts from public, anon, authenticated;
grant select, insert, update, delete on table public.bk_channel_posts to service_role;
update public.bk_schema_info set version = greatest(version, 6);
