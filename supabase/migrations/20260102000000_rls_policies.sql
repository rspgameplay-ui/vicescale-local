-- ViceScale Local — Row Level Security
-- Ferramenta local de uso único (sem autenticação de usuário final ainda),
-- então liberamos acesso completo para os roles `anon`/`authenticated` nas
-- tabelas da aplicação. Isso também satisfaz os advisors de segurança do
-- Supabase, que passaram a exigir RLS explícito em tabelas novas.

alter table projects enable row level security;
alter table source_media enable row level security;
alter table b_roll_library enable row level security;
alter table voice_profiles enable row level security;
alter table viral_clips enable row level security;
alter table scheduled_posts enable row level security;

create policy "Allow all on projects" on projects
  for all using (true) with check (true);

create policy "Allow all on source_media" on source_media
  for all using (true) with check (true);

create policy "Allow all on b_roll_library" on b_roll_library
  for all using (true) with check (true);

create policy "Allow all on voice_profiles" on voice_profiles
  for all using (true) with check (true);

create policy "Allow all on viral_clips" on viral_clips
  for all using (true) with check (true);

create policy "Allow all on scheduled_posts" on scheduled_posts
  for all using (true) with check (true);
