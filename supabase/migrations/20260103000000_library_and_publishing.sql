-- Biblioteca de B-Roll / amostras de voz pelo navegador + erros de publicação.

alter table scheduled_posts add column if not exists error_log text;

-- O frontend (chave anon) envia gameplays, músicas e amostras de voz direto
-- para o Storage. Ferramenta local de usuário único, sem auth ainda.
create policy "Frontend manage b_rolls voice music"
  on storage.objects for all
  to anon, authenticated
  using (bucket_id in ('b_rolls', 'voice_samples', 'music_library'))
  with check (bucket_id in ('b_rolls', 'voice_samples', 'music_library'));
