-- 0141_offer_lifecycle.sql
-- An offer is four state machines that have to agree, and until now the rules
-- tying them together were written nowhere.
--
--   offer.status          draft → pending_approval → approved → extended
--                               → accepted | declined | rescinded
--   offer_letter.status   draft → sent → signed | declined, and void from either
--   offer_approval_step   pending → approved | sent_back | skipped        (0095)
--   application.status    must still be active for an offer to be answered
--
-- Nine places move one of the first two, in both SQL and Python: the approval
-- chain (0095), sending a letter (offer_letters.py), the candidate signing or
-- declining (0053), counter-signing (0063), the team recording the outcome
-- itself (offers.py), a withdrawal from the portal (0054), and an application
-- closing (0100). Only the candidate's path had a guard --
-- offer_letter_open_for_answer (0053) -- and it checks all three statuses at
-- once, which is the real rulebook; the team's paths never see it.
--
-- This migration writes the rules down where every path meets them:
--
--   * a transition guard on each of the two statuses, like the one the
--     application's status has had since 0024
--   * a deferred check that the offer and its letter still agree at commit,
--     so the order the nine places write them in stays their own business
--
-- Nothing here changes what the product does. It makes the moves it does not
-- make impossible.

-- ---------------------------------------------------------------------------
-- The offer itself
-- ---------------------------------------------------------------------------

create function validate_offer_transition() returns trigger
language plpgsql set search_path = public, pg_temp as $$
declare v_allowed offer_status[];
begin
  if new.status = old.status then
    return new;
  end if;
  v_allowed := case old.status
    -- Submitted for approval, or extended directly where no chain applies.
    when 'draft'            then array['pending_approval', 'approved', 'extended', 'rescinded']::offer_status[]
    -- Approved by the last step, or sent back to its author (0095).
    when 'pending_approval' then array['approved', 'draft', 'rescinded']::offer_status[]
    -- Put to the candidate, or pulled back before it was.
    when 'approved'         then array['extended', 'draft', 'rescinded']::offer_status[]
    -- Answered by the candidate, recorded by the team, or withdrawn.
    when 'extended'         then array['accepted', 'declined', 'rescinded', 'draft']::offer_status[]
    -- An accepted offer can still be withdrawn; a declined one can be revised
    -- and put again. Neither becomes the other without passing through those.
    when 'accepted'         then array['rescinded']::offer_status[]
    when 'declined'         then array['draft', 'rescinded']::offer_status[]
    when 'rescinded'        then array['draft']::offer_status[]
  end;
  if not (new.status = any(v_allowed)) then
    raise exception 'offer_transition: An offer cannot go from % to %', old.status, new.status
      using errcode = 'restrict_violation';
  end if;
  return new;
end $$;

create trigger offer_transition before update on offer
  for each row execute function validate_offer_transition();

-- ---------------------------------------------------------------------------
-- The letter
-- ---------------------------------------------------------------------------

create function validate_offer_letter_transition() returns trigger
language plpgsql set search_path = public, pg_temp as $$
declare v_allowed offer_letter_status[];
begin
  if new.status = old.status then
    return new;
  end if;
  v_allowed := case old.status
    when 'draft'    then array['sent', 'void']::offer_letter_status[]
    when 'sent'     then array['signed', 'declined', 'void']::offer_letter_status[]
    -- A signed or declined letter is the record of what the candidate did. It
    -- is never edited afterwards, only superseded by a new one.
    when 'signed'   then array[]::offer_letter_status[]
    when 'declined' then array[]::offer_letter_status[]
    when 'void'     then array[]::offer_letter_status[]
  end;
  if not (new.status = any(v_allowed)) then
    raise exception 'offer_letter_transition: An offer letter cannot go from % to %',
      old.status, new.status using errcode = 'restrict_violation';
  end if;
  return new;
end $$;

create trigger offer_letter_transition before update on offer_letter
  for each row execute function validate_offer_letter_transition();

-- ---------------------------------------------------------------------------
-- The two together
-- ---------------------------------------------------------------------------

-- What a letter says about its offer. Checked at commit rather than per
-- statement: signing writes the letter and the offer in one transaction, and
-- which it writes first is not a rule anyone should have to remember.
--
-- A void letter says nothing: it is how every path withdraws a letter whose
-- offer went another way.
create function offer_letter_agrees_with_offer() returns trigger
language plpgsql set search_path = public, pg_temp as $$
declare v_offer offer_status; v_letter offer_letter_status; v_letter_id uuid;
begin
  v_letter_id := coalesce(new.id, old.id);
  select l.status, o.status into v_letter, v_offer
    from offer_letter l join offer o on o.id = l.offer_id
   where l.id = v_letter_id;
  if not found or v_letter = 'void' then
    return null;
  end if;
  if v_letter = 'signed' and v_offer <> 'accepted' then
    raise exception 'offer_letter_agreement: a signed letter needs an accepted offer, not %',
      v_offer using errcode = 'restrict_violation';
  end if;
  if v_letter = 'declined' and v_offer <> 'declined' then
    raise exception 'offer_letter_agreement: a declined letter needs a declined offer, not %',
      v_offer using errcode = 'restrict_violation';
  end if;
  if v_letter = 'sent' and v_offer not in ('extended', 'approved') then
    raise exception 'offer_letter_agreement: a letter can only be out while the offer stands, not %',
      v_offer using errcode = 'restrict_violation';
  end if;
  return null;
end $$;

create constraint trigger offer_letter_agreement
  after insert or update on offer_letter
  deferrable initially deferred
  for each row execute function offer_letter_agrees_with_offer();
