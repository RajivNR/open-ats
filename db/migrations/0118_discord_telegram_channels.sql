-- Discord and Telegram channels, beside Slack and Teams (0106).
--
-- Discord takes a channel webhook address. Telegram takes a bot's sendMessage
-- address with the chat it posts to: https://api.telegram.org/bot<token>/
-- sendMessage?chat_id=<chat>. Both hold a secret, so both are sealed like the
-- others, and only a hint is kept in the clear.

alter table chat_channel drop constraint chat_channel_kind_check;
alter table chat_channel add constraint chat_channel_kind_check
  check (kind in ('slack', 'teams', 'discord', 'telegram'));
