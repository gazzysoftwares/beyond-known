-- Beyond Known v5: an approval keeps the draft postable for at least 24 hours after the tap, so a
-- draft approved late in its review window is still posted by the next scheduled runs.
create or replace function public.bk_review(p_day date, p_token text, p_decision text)
returns text
language plpgsql set search_path = '' as $$
declare s text;
begin
  if p_decision not in ('approved','rejected') or coalesce(p_token,'') = '' then return 'invalid'; end if;
  update public.bk_jobs
     set status = p_decision, reviewed_at = now(),
         review_deadline = case when p_decision = 'approved'
                                then greatest(coalesce(review_deadline, now()), now() + interval '24 hours')
                                else review_deadline end
   where day = p_day and status = 'draft' and review_token = p_token
     and (review_deadline is null or review_deadline > now());
  if found then return 'ok'; end if;
  select status into s from public.bk_jobs where day = p_day;
  return coalesce(s, 'not_found');
end $$;

revoke all on function public.bk_review(date, text, text) from public, anon, authenticated;
grant execute on function public.bk_review(date, text, text) to service_role;
update public.bk_schema_info set version = greatest(version, 5);
