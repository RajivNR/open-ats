-- 0006_communications.sql
-- Candidate correspondence and internal notes.
--
-- Messages are stored as a threaded log rather than as activity-feed strings.
-- A candidate who asks what they were told, or a regulator who asks what
-- disclosure was sent and when, gets an exact answer.

create type message_channel as enum ('email', 'sms', 'in_app');
create type message_direction as enum ('inbound', 'outbound');

create table conversation (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  candidate_id   uuid not null references candidate(id) on delete cascade,
  application_id uuid references application(id) on delete set null,
  channel        message_channel not null default 'email',
  subject        text,
  last_message_at timestamptz,
  is_archived    boolean not null default false,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now()
);

create index on conversation (candidate_id, last_message_at desc);
create index on conversation (org_id, last_message_at desc) where not is_archived;

create type email_template_kind as enum (
  'acknowledgement', 'rejection', 'interview_invite', 'offer',
  'nudge', 'ai_disclosure', 'other'
);

create table email_template (
  id         uuid primary key default uuid_generate_v7(),
  org_id     uuid not null references organization(id) on delete cascade,
  name       text not null,
  kind       email_template_kind not null default 'other',
  locale     text not null default 'en',
  subject    text not null,
  body_md    text not null,
  is_active  boolean not null default true,
  created_by uuid references app_user(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (org_id, name, locale)
);

create type delivery_status as enum (
  'queued', 'sent', 'delivered', 'bounced', 'failed', 'received'
);

create table message (
  id              uuid primary key default uuid_generate_v7(),
  org_id          uuid not null references organization(id) on delete cascade,
  conversation_id uuid not null references conversation(id) on delete cascade,
  direction       message_direction not null,
  status          delivery_status not null default 'queued',
  from_address    text not null,
  to_addresses    text[] not null,
  cc_addresses    text[],
  subject         text,
  body_text       text,
  body_html       text,
  template_id     uuid references email_template(id) on delete set null,
  sent_by         uuid references app_user(id) on delete set null,
  provider        text,
  provider_message_id text,
  -- Kept so a reply threads onto the right conversation.
  in_reply_to     text,
  sent_at         timestamptz,
  delivered_at    timestamptz,
  opened_at       timestamptz,
  failed_reason   text,
  created_at      timestamptz not null default now(),
  constraint message_recipients check (cardinality(to_addresses) > 0),
  constraint message_outbound_actor check (
    direction = 'inbound' or sent_by is not null or template_id is not null
  )
);

create index on message (conversation_id, created_at);
create index on message (org_id, provider_message_id) where provider_message_id is not null;
create index on message (org_id, status) where status in ('queued', 'bounced', 'failed');

-- Correspondence is evidence. It is corrected by sending another message.
create trigger message_no_delete before delete on message
  for each row execute function forbid_delete();

create table message_attachment (
  org_id      uuid not null references organization(id) on delete cascade,
  message_id  uuid not null references message(id) on delete cascade,
  document_id uuid not null references document(id) on delete restrict,
  primary key (message_id, document_id)
);

-- ---------------------------------------------------------------------------
-- Internal notes
-- ---------------------------------------------------------------------------

create type note_visibility as enum ('team', 'private', 'restricted');

create table note (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  -- Exactly one target. Nullable columns with a check constraint rather than a
  -- polymorphic entity_type/entity_id pair, so foreign keys still apply.
  candidate_id   uuid references candidate(id) on delete cascade,
  application_id uuid references application(id) on delete cascade,
  job_id         uuid references job(id) on delete cascade,
  body_md        text not null,
  visibility     note_visibility not null default 'team',
  author_id      uuid not null references app_user(id) on delete restrict,
  edited_at      timestamptz,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now(),
  constraint note_single_target check (
    (candidate_id is not null)::int
    + (application_id is not null)::int
    + (job_id is not null)::int = 1
  )
);

create index on note (candidate_id, created_at desc) where candidate_id is not null;
create index on note (application_id, created_at desc) where application_id is not null;
create index on note (job_id, created_at desc) where job_id is not null;

create table note_mention (
  note_id uuid not null references note(id) on delete cascade,
  user_id uuid not null references app_user(id) on delete cascade,
  primary key (note_id, user_id)
);

create trigger conversation_updated_at before update on conversation
  for each row execute function set_updated_at();
create trigger email_template_updated_at before update on email_template
  for each row execute function set_updated_at();
create trigger note_updated_at before update on note
  for each row execute function set_updated_at();
