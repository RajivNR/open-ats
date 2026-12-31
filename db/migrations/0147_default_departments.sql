-- 0147_default_departments.sql
-- The departments a new organization starts with.
--
-- Nothing has ever seeded them, so every new organization began with an empty
-- Department dropdown, and the honest answer to "which department is this job
-- in?" was "not set". That is not a cosmetic gap. A job filed under nothing
-- has no row in the hiring plan's breakdown, no entry in the careers site
-- filter, nothing for a job alert to be scoped to, and nothing for an access
-- role scoped by department to cover -- so the empty state quietly switches
-- four features off, and nobody notices until a report has one unnamed row.
--
-- Nine names, not an ontology. They are the ones almost every organization
-- recognizes, and every one of them is an ordinary row: rename it, retire it,
-- or put it inside another (0146). An organization that hires only clinicians
-- will delete most of these, and typing nine names was never the hard part --
-- knowing that the field mattered was.
--
-- Only an organization with no departments at all is seeded. One that has any
-- has already answered the question, and an organization that deliberately
-- retired "Design" must not have it handed back on the next upgrade: this
-- function runs again on every bootstrap.

create function install_department_defaults(p_org uuid) returns void
language plpgsql as $$
begin
  if exists (select 1 from department where org_id = p_org) then
    return;
  end if;
  insert into department (org_id, name)
  values
    (p_org, 'Engineering'),
    (p_org, 'Product'),
    (p_org, 'Design'),
    (p_org, 'Sales'),
    (p_org, 'Marketing'),
    (p_org, 'Finance'),
    (p_org, 'HR'),
    (p_org, 'IT'),
    (p_org, 'Real Estate & Workplace')
  on conflict (org_id, name) do nothing;
end;
$$;

comment on function install_department_defaults(uuid) is
  'The nine starting departments, unless the organization has any department. Safe to run again.';

alter function install_org_defaults(uuid) rename to install_org_defaults_before_departments;

create function install_org_defaults(p_org uuid) returns void
language plpgsql
as $$
begin
  perform install_org_defaults_before_departments(p_org);
  perform install_department_defaults(p_org);
end;
$$;
comment on function install_org_defaults(uuid) is
  'Everything a new organization starts with: install_org_defaults_core (0010, 0030), '
  'install_email_defaults (0071), install_reference_defaults (0078), '
  'install_offer_letter_defaults (0113) and install_department_defaults (0147).';

select install_department_defaults(id) from organization;
