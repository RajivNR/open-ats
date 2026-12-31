-- 0005_interviews.sql
-- Interviews and structured scorecards.
--
-- Scorecards are stored as rated attributes rather than as a free-text writeup.
-- That is what makes interviewer calibration reportable, and it is also what
-- makes a rejection defensible when a candidate asks why: the answer is a set
-- of recorded ratings against criteria fixed before the interview happened.

create type interview_kind as enum (
  'phone_screen', 'technical', 'take_home', 'onsite', 'panel',
  'culture', 'reference_check', 'final'
);

create type interview_status as enum (
  'unscheduled', 'scheduled', 'rescheduled', 'completed', 'cancelled', 'no_show'
);

create table interview (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  application_id uuid not null references application(id) on delete cascade,
  job_stage_id   uuid references job_stage(id) on delete set null,
  kind           interview_kind not null,
  title          text not null,
  status         interview_status not null default 'unscheduled',
  scheduled_start timestamptz,
  scheduled_end  timestamptz,
  timezone       text,
  location_text  text,
  video_url      text,
  external_event_id text,
  cancelled_reason text,
  created_by     uuid references app_user(id) on delete set null,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now(),
  constraint interview_window check (
    scheduled_end is null or scheduled_start is null or scheduled_end > scheduled_start
  ),
  constraint interview_scheduled_has_time check (
    status not in ('scheduled', 'rescheduled') or scheduled_start is not null
  )
);

create index on interview (application_id, scheduled_start);
create index on interview (org_id, scheduled_start) where status in ('scheduled', 'rescheduled');

create type participant_role as enum ('interviewer', 'shadow', 'organizer');
create type invite_response as enum ('pending', 'accepted', 'declined', 'tentative');

create table interview_participant (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  interview_id uuid not null references interview(id) on delete cascade,
  user_id      uuid not null references app_user(id) on delete cascade,
  role         participant_role not null default 'interviewer',
  response     invite_response not null default 'pending',
  created_at   timestamptz not null default now(),
  unique (interview_id, user_id)
);

create index on interview_participant (user_id, interview_id);

-- ---------------------------------------------------------------------------
-- Scorecards
-- ---------------------------------------------------------------------------

create table scorecard_template (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  name         text not null,
  description  text,
  is_active    boolean not null default true,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  unique (org_id, name)
);

create type attribute_kind as enum ('rating', 'yes_no', 'text');

create table scorecard_attribute (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  template_id  uuid not null references scorecard_template(id) on delete cascade,
  name         text not null,
  description  text,
  kind         attribute_kind not null default 'rating',
  scale_min    integer not null default 1,
  scale_max    integer not null default 4,
  weight       numeric(5,2) not null default 1,
  is_required  boolean not null default true,
  position     integer not null,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  constraint attribute_position_unique
    unique (template_id, position) deferrable initially deferred,
  constraint attribute_scale check (scale_max > scale_min)
);

-- Which template a job stage uses. Fixing the criteria to the stage, before
-- anyone meets the candidate, is the point.
create table job_stage_scorecard (
  org_id       uuid not null references organization(id) on delete cascade,
  job_stage_id uuid not null references job_stage(id) on delete cascade,
  template_id  uuid not null references scorecard_template(id) on delete restrict,
  primary key (job_stage_id, template_id)
);

create type recommendation as enum (
  'strong_no', 'no', 'mixed', 'yes', 'strong_yes'
);

create table scorecard (
  id             uuid primary key default uuid_generate_v7(),
  org_id         uuid not null references organization(id) on delete cascade,
  application_id uuid not null references application(id) on delete cascade,
  interview_id   uuid references interview(id) on delete cascade,
  template_id    uuid not null references scorecard_template(id) on delete restrict,
  submitted_by   uuid not null references app_user(id) on delete restrict,
  overall        recommendation,
  summary        text,
  submitted_at   timestamptz,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now(),
  constraint scorecard_submitted check (
    submitted_at is null or overall is not null
  )
);

-- One scorecard per interviewer per interview: no quiet overwriting of a
-- colleague's assessment.
create unique index scorecard_one_per_interviewer
  on scorecard (interview_id, submitted_by) where interview_id is not null;

create index on scorecard (application_id, submitted_at);
create index on scorecard (submitted_by) where submitted_at is null;

create table scorecard_response (
  id           uuid primary key default uuid_generate_v7(),
  org_id       uuid not null references organization(id) on delete cascade,
  scorecard_id uuid not null references scorecard(id) on delete cascade,
  attribute_id uuid not null references scorecard_attribute(id) on delete restrict,
  rating       integer,
  bool_value   boolean,
  text_value   text,
  note         text,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now(),
  unique (scorecard_id, attribute_id)
);

create index on scorecard_response (attribute_id, rating);

create trigger interview_updated_at before update on interview
  for each row execute function set_updated_at();
create trigger scorecard_template_updated_at before update on scorecard_template
  for each row execute function set_updated_at();
create trigger scorecard_attribute_updated_at before update on scorecard_attribute
  for each row execute function set_updated_at();
create trigger scorecard_updated_at before update on scorecard
  for each row execute function set_updated_at();
create trigger scorecard_response_updated_at before update on scorecard_response
  for each row execute function set_updated_at();
