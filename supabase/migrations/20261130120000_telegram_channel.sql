-- Beyond Known v3: approved drafts can also be posted to a Telegram channel.
-- telegram_post holds the channel message id once posted, so a retry never posts twice.
alter table public.bk_jobs add column if not exists telegram_post text not null default '';
update public.bk_schema_info set version = greatest(version, 3);
