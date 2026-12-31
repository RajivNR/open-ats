-- 0113_default_offer_letter.sql
-- Every organization starts with an offer letter it can send.
--
-- A new organization had no offer letter template, so the first offer stopped
-- at "An administrator needs to add an offer letter template in Settings
-- first", for a recruiter who cannot. Now each starts with "Standard offer",
-- the starter wording the template form already offers (STANDARD_TEMPLATE in
-- ats/core/offer_letters.py; a test keeps the two the same). Lines whose
-- placeholder has nothing to fill, such as a bonus never offered, drop out of
-- the letter, so the one template suits most offers. Administrators change
-- the wording, or switch it off, under Settings → Offer letters.
--
-- Organizations that already exist get it only if they have no template at
-- all: one with its own letters keeps exactly those.

create function install_offer_letter_defaults(p_org uuid) returns void
language plpgsql
as $$
begin
  if exists (select 1 from offer_letter_template where org_id = p_org) then
    return;
  end if;
  insert into offer_letter_template (org_id, name, body)
  values (p_org, 'Standard offer',
    'Dear {{candidate_first_name}},' || E'\n\n' ||
    'We are delighted to offer you the position of {{job_title}} at {{organization_name}}.' || E'\n\n' ||
    'Your base salary will be {{base_salary}} per {{pay_interval}}.' || E'\n' ||
    'Bonus: {{bonus}}' || E'\n' ||
    'Equity: {{equity}}' || E'\n' ||
    'Start date: {{start_date}}' || E'\n\n' ||
    'This offer is open until {{offer_expires}}. To accept it, sign this letter electronically '
      'using the link we sent you.' || E'\n\n' ||
    'We are looking forward to working with you.' || E'\n\n' ||
    '{{sender_name}}' || E'\n' ||
    '{{organization_name}}')
  on conflict (org_id, name) do nothing;
end;
$$;

comment on function install_offer_letter_defaults(uuid) is
  'The "Standard offer" letter template, unless the organization has any template. Safe to run again.';

alter function install_org_defaults(uuid) rename to install_org_defaults_before_offer_letters;

create function install_org_defaults(p_org uuid) returns void
language plpgsql
as $$
begin
  perform install_org_defaults_before_offer_letters(p_org);
  perform install_offer_letter_defaults(p_org);
end;
$$;
comment on function install_org_defaults(uuid) is
  'Everything a new organization starts with: install_org_defaults_core (0010, 0030), '
  'install_email_defaults (0071), install_reference_defaults (0078) and '
  'install_offer_letter_defaults (0113).';

select install_offer_letter_defaults(id) from organization;
