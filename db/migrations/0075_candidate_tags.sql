-- 0075_candidate_tags.sql
-- Tags the team puts on candidates.
--
-- The tables have been here since 0004, and since 0024 a tag on a candidate is
-- read and written with the same access as the rest of their profile. Nothing
-- used them. This adds what using them needs:
--   - a colour from a fixed set, so a tag looks the same to everyone;
--   - a name short enough to sit on a board card;
--   - the list of tags is the organization's vocabulary: anyone who can tag a
--     candidate can add a word to it, and only owners and administrators can
--     rename, recolour or delete one, because that changes it for everyone;
--   - adding or removing a tag is recorded against the candidate in the audit
--     log, by identifier, as other profile changes are, and changes to the
--     list are recorded against the tag.

update tag set colour = 'grey'
 where colour is null
    or colour not in ('grey', 'blue', 'green', 'amber', 'red', 'purple', 'teal', 'pink');
alter table tag alter column colour set default 'grey';
alter table tag alter column colour set not null;
alter table tag add constraint tag_colour
  check (colour in ('grey', 'blue', 'green', 'amber', 'red', 'purple', 'teal', 'pink'));
alter table tag add constraint tag_name_shape
  check (name = btrim(name) and length(name) between 1 and 40);

create policy tag_admin_update on tag as restrictive for update
  using (is_org_admin()) with check (is_org_admin());
create policy tag_admin_delete on tag as restrictive for delete
  using (is_org_admin());

-- Filtering a search or a board by tag starts from the tag.
create index on candidate_tag (tag_id);

create trigger product_audit after insert or update or delete on tag
  for each row execute function audit_product_change();

create function audit_candidate_tag() returns trigger
language plpgsql security definer
set search_path = public, pg_temp
as $$
declare
  v candidate_tag := coalesce(new, old);
begin
  -- Erasure and other work without a person behind it records itself.
  if current_user_id() is null then
    return null;
  end if;
  insert into audit_log (org_id, actor_kind, actor_user_id, action, entity_type, entity_id, after)
  values (v.org_id, 'user', current_user_id(),
          case when tg_op = 'INSERT' then 'tag_added' else 'tag_removed' end,
          'candidate', v.candidate_id,
          jsonb_build_object('fields', jsonb_build_array('tags'), 'tag_id', v.tag_id));
  return null;
end;
$$;
revoke all on function audit_candidate_tag() from public;

create trigger candidate_tag_audit after insert or delete on candidate_tag
  for each row execute function audit_candidate_tag();

-- A tag is something the organization holds about a person, so an access
-- request returns the tags on them, as it returns notes.
alter function candidate_export(uuid) rename to candidate_export_before_tags;
revoke all on function candidate_export_before_tags(uuid) from public, ats_app;

create function candidate_export(p_candidate uuid) returns jsonb
language plpgsql stable security definer
set search_path = public, pg_temp
as $$
declare
  v_base jsonb := candidate_export_before_tags(p_candidate);
begin
  return v_base || jsonb_build_object('tags', coalesce((
    select jsonb_agg(jsonb_build_object('tag', x.name, 'tagged_at', x.tagged_at) order by x.name)
      from (select t.name::text as name, min(ct.created_at) as tagged_at
              from candidate_tag ct
              join tag t on t.id = ct.tag_id
             where ct.candidate_id = any(candidate_family(p_candidate))
             group by t.name) x), '[]'::jsonb));
end;
$$;
revoke all on function candidate_export(uuid) from public;
grant execute on function candidate_export(uuid) to ats_app;
