-- AI help with writing: job descriptions, emails to candidates, interview
-- briefs and summaries of the team's notes (ats.core.ai_assist).
--
-- Each is its own entry in the AI register, off until an administrator
-- registers and approves it, and only when the server allows AI_ASSIST. Every
-- call is a model run with what the model saw. Output is only ever a draft
-- for a person to read and change: nothing is sent, saved to a record or
-- decided by it. None of them scores or ranks anyone.

alter type ai_purpose add value if not exists 'drafting';
