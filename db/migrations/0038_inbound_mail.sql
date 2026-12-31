create table mailbox_cursor (
  org_id uuid not null references organization(id) on delete cascade,
  mailbox_key text not null,
  uid_validity text not null,
  last_uid bigint not null default 0 check(last_uid >= 0),
  updated_at timestamptz not null default now(),
  primary key(org_id,mailbox_key)
);
alter table mailbox_cursor enable row level security;
alter table mailbox_cursor force row level security;
create policy tenant_isolation on mailbox_cursor
 using(org_id=current_org_id()) with check(org_id=current_org_id());
create policy mailbox_member on mailbox_cursor as restrictive using (
 exists(select 1 from membership where org_id=current_org_id()
   and user_id=current_user_id() and is_active and role in ('owner','admin','recruiter'))
);
grant select,insert,update on mailbox_cursor to ats_app;
create unique index message_inbound_dedup
 on message(org_id,conversation_id,provider,provider_message_id) where direction='inbound';
