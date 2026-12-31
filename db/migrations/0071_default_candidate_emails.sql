-- 0071_default_candidate_emails.sql
-- Every organization starts with the two emails candidates most expect.
--
-- Nothing told a candidate their application had arrived, or that it had
-- ended, unless someone had written a template and an automation rule for it,
-- and new organizations started with neither. Now each starts with two
-- templates, "Application received" and "Not progressing", and a rule for each.
--
-- The rules start switched off. Automation acts only on events after a rule is
-- switched on, so an administrator reads the wording, changes what they want,
-- and turns them on; nobody is emailed by a default they never saw. The
-- rejection email waits a day, so a rejection recorded by mistake can be undone
-- before it is sent; automation checks again before acting. It never gives the
-- reason, which stays the team's.

create function install_email_defaults(p_org uuid) returns void
language plpgsql
as $$
declare
  v_received uuid;
  v_ended    uuid;
begin
  insert into email_template (org_id, name, kind, subject, body_md)
  values (p_org, 'Application received', 'acknowledgement',
    'We received your application for {{job_title}}',
    'Hello {{candidate_first_name}},' || E'\n\n' ||
    'Thank you for applying for the {{job_title}} role at {{organization_name}}. We have your '
      'application, and a person on our team will review it.' || E'\n\n' ||
    'We will be in touch about the next steps. Your candidate portal on our careers site shows '
      'where things stand in the meantime.' || E'\n\n' ||
    '{{organization_name}}')
  on conflict (org_id, name, locale) do nothing;
  select id into v_received from email_template
   where org_id = p_org and name = 'Application received' and locale = 'en';

  insert into email_template (org_id, name, kind, subject, body_md)
  values (p_org, 'Not progressing', 'rejection',
    'Your application for {{job_title}}',
    'Hello {{candidate_first_name}},' || E'\n\n' ||
    'Thank you for your interest in the {{job_title}} role at {{organization_name}}, and for the '
      'time you gave to your application.' || E'\n\n' ||
    'We have decided not to take your application further for this role. We know this is not '
      'the news you hoped for, and we would be glad to hear from you about future roles.' || E'\n\n' ||
    'With best wishes,' || E'\n' ||
    '{{organization_name}}')
  on conflict (org_id, name, locale) do nothing;
  select id into v_ended from email_template
   where org_id = p_org and name = 'Not progressing' and locale = 'en';

  insert into automation_rule (org_id, name, trigger, action, template_id, delay_minutes, is_active)
  values
    (p_org, 'Thank applicants', 'application_received', 'email_candidate', v_received, 0, false),
    (p_org, 'Tell candidates who are not progressing', 'application_rejected', 'email_candidate',
     v_ended, 1440, false)
  on conflict (org_id, name) do nothing;
end;
$$;

comment on function install_email_defaults(uuid) is
  'Default candidate emails and their automation rules, switched off. Safe to run again.';

-- One entry point for everything a new organization starts with. The existing
-- body keeps its name under _core rather than being restated here.
alter function install_org_defaults(uuid) rename to install_org_defaults_core;

create function install_org_defaults(p_org uuid) returns void
language plpgsql
as $$
begin
  perform install_org_defaults_core(p_org);
  perform install_email_defaults(p_org);
end;
$$;

comment on function install_org_defaults(uuid) is
  'Everything a new organization starts with: install_org_defaults_core (0010, 0030) '
  'and install_email_defaults (0071).';

select install_email_defaults(id) from organization;
