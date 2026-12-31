-- Whose page is this? The pages a candidate, referee or person contacted opens
-- from a link (the survey, a reference, a stop-these-emails page, the portal) showed a
-- generic ATS badge, because the link resolves its row through a security
-- definer function and nothing else could say which organization it belonged
-- to. This answers just that, so the page can wear the organization's own
-- careers look, which its careers site already publishes.

create function public_page_org(p_kind text, p_token_hash text)
returns uuid
language sql stable security definer
set search_path = public, pg_temp
as $$
  select case p_kind
    when 'survey' then (select i.org_id from experience_survey_invite i where i.token_hash = p_token_hash)
    when 'reference' then (select l.org_id from reference_link_state(p_token_hash) l)
    when 'outreach' then (select t.org_id from outreach_stop_token t where t.token_hash = p_token_hash)
    when 'portal' then (select s.org_id from candidate_portal_session s
                         where s.token_hash = p_token_hash and s.revoked_at is null
                           and s.expires_at > now())
  end;
$$;

revoke all on function public_page_org(text, text) from public;
grant execute on function public_page_org(text, text) to ats_app;
