-- Várias contas por rede: em qual conta conectada o post sai (vazio = principal).
alter table public.scheduled_posts add column if not exists account text;
