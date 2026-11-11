-- Metadados prontos para publicar (descrição com CTA) e blocos do Modo Vídeos Longos.
alter table public.viral_clips
  add column if not exists description text,
  add column if not exists segments_json jsonb,
  add column if not exists retention_map jsonb;
