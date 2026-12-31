-- conversation, message and message_attachment (0006) are in the same state
-- note was before 0028: only the blanket tenant-wide RLS, so any active org
-- member could read or send correspondence for any candidate, including one
-- they cannot otherwise see. Scope them to the same candidate access the rest
-- of the profile uses, before exposing them over the API.
--
-- email_template is left on tenant-wide RLS deliberately: a template is an
-- org-wide resource, not tied to one candidate.
create policy conversation_scope on conversation as restrictive using (
  can_access_candidate(candidate_id)
);
create policy conversation_write on conversation as restrictive for insert with check (
  can_access_candidate(candidate_id, true)
);

create policy message_scope on message as restrictive using (
  exists (
    select 1 from conversation c
     where c.id = message.conversation_id and can_access_candidate(c.candidate_id)
  )
);
create policy message_write on message as restrictive for insert with check (
  exists (
    select 1 from conversation c
     where c.id = message.conversation_id and can_access_candidate(c.candidate_id, true)
  )
);

create policy attachment_scope on message_attachment as restrictive using (
  exists (
    select 1 from message m join conversation c on c.id = m.conversation_id
     where m.id = message_attachment.message_id and can_access_candidate(c.candidate_id)
  )
);
create policy attachment_write on message_attachment as restrictive for insert with check (
  exists (
    select 1 from message m join conversation c on c.id = m.conversation_id
     where m.id = message_attachment.message_id and can_access_candidate(c.candidate_id, true)
  )
);

-- last_message_at is derived, cached state -- kept current by a trigger
-- rather than a client-writable field, the same reasoning as the application
-- and stage projections. security definer because ats_app has no UPDATE
-- policy on conversation at all: nothing else may touch it.
create function touch_conversation() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update conversation set last_message_at = new.created_at, updated_at = now()
   where id = new.conversation_id;
  return new;
end $$;
create trigger message_touch_conversation after insert on message
  for each row execute function touch_conversation();
revoke all on function touch_conversation() from public;
