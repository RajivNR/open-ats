-- 0100 cancels an application's interviews still to come when it closes, from
-- then on. Applications that had already closed kept theirs: a candidate
-- turned down or withdrawn before 0100 could still be on the panel's calendar.
-- Close those the same way; the worker's cancellations step (0100) then tells
-- the people who still hold an invitation.

update interview i
   set status = 'cancelled',
       cancelled_reason = case a.status
         when 'withdrawn' then 'The candidate withdrew their application.'
         else 'The application was closed.' end,
       updated_at = now()
  from application a
 where a.id = i.application_id
   and a.status in ('rejected', 'withdrawn')
   and i.status in ('unscheduled', 'scheduled', 'rescheduled')
   and (i.scheduled_start is null or i.scheduled_start > now());

update scheduling_request r set status = 'cancelled', updated_at = now()
  from interview i
  join application a on a.id = i.application_id
 where i.id = r.interview_id and a.status in ('rejected', 'withdrawn')
   and i.status = 'cancelled' and r.status = 'open';
