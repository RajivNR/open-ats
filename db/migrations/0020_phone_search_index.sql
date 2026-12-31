-- 0020_phone_search_index.sql
-- Make phone search work when the country code disagrees.
--
-- Migration 0019 put a btree index on the digits of a phone number, which
-- supports a prefix match. That turns out to be the wrong match: a number
-- stored as "+1 202 555 0147" normalises to "12025550147", and a recruiter
-- searching "2025550147" from a note or an email signature gets nothing,
-- because the stored value starts with the country code and the search does not.
--
-- People type the fragment they have. So the match becomes "contains", and the
-- index has to be a trigram one, because btree cannot serve a leading wildcard.

drop index if exists candidate_phone_digits;

create index candidate_phone_digits_trgm
  on candidate_phone using gin ((regexp_replace(phone, '[^0-9]', '', 'g')) gin_trgm_ops);

comment on index candidate_phone_digits_trgm is
  'Substring search over phone digits, so a fragment matches regardless of country code or punctuation.';
