alter table message add column delivery_started_at timestamptz;
create policy message_update_scope on message as restrictive for update using (
 exists(select 1 from conversation c where c.id=conversation_id
   and can_access_candidate(c.candidate_id,true))
) with check (
 exists(select 1 from conversation c where c.id=conversation_id
   and can_access_candidate(c.candidate_id,true))
);
-- Only identifiers are exposed to the worker. Actual content is loaded under
-- the sender's current permissions before submission to the mail server.
create function pending_email_jobs() returns table(org_id uuid,user_id uuid,message_id uuid)
language sql stable security definer set search_path=public,pg_temp as $$
 select m.org_id,m.sent_by,m.id from message m join membership mem
 on mem.org_id=m.org_id and mem.user_id=m.sent_by and mem.is_active
 where m.direction='outbound' and m.status='queued' and m.delivery_started_at is null
 order by m.created_at limit 100;
$$;
revoke all on function pending_email_jobs() from public;
grant execute on function pending_email_jobs() to ats_app;
