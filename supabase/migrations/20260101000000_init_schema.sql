-- ViceScale Local — Schema inicial
-- Extensões necessárias
create extension if not exists "uuid-ossp";
create extension if not exists "pgcrypto";

-- ===========================================================
-- ENUMS
-- ===========================================================
create type project_type as enum ('auto_clipper', 'faceless_generator', 'dubbing_translator');
create type project_status as enum ('draft', 'processing', 'completed', 'failed');
create type layout_mode as enum ('split_screen', 'smart_face_crop', 'faceless_broll');
create type clip_status as enum (
  'queued',
  'downloading',
  'transcribing',
  'analyzing_ai',
  'cloning_voice',
  'tracking_faces',
  'rendering_ffmpeg',
  'generating_thumb',
  'completed',
  'failed'
);
create type tts_engine as enum ('xtts_v2', 'f5_tts', 'kokoro', 'edge_tts');
create type b_roll_category as enum ('GTA 6', 'Subway Surfers', 'Minecraft', 'Satisfying', 'Other');
create type publish_platform as enum ('tiktok', 'youtube_shorts', 'instagram_reels');
create type publish_status as enum ('pending', 'publishing', 'published', 'failed');

-- ===========================================================
-- TABELAS
-- ===========================================================

create table projects (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  project_type project_type not null default 'auto_clipper',
  status project_status not null default 'draft',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table source_media (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references projects(id) on delete cascade,
  source_url text,
  title text,
  duration numeric,
  storage_path text,
  transcript_word_json jsonb,
  created_at timestamptz not null default now()
);

create table b_roll_library (
  id uuid primary key default gen_random_uuid(),
  title text not null,
  category b_roll_category not null default 'Other',
  storage_path text not null,
  duration numeric,
  created_at timestamptz not null default now()
);

create table voice_profiles (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  language text not null default 'pt-BR',
  sample_storage_path text,
  engine tts_engine not null default 'xtts_v2',
  created_at timestamptz not null default now()
);

create table viral_clips (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references projects(id) on delete cascade,
  source_id uuid references source_media(id) on delete set null,
  title text,
  hook_text text,
  viral_score int check (viral_score between 0 and 100),
  viral_reasoning text,
  start_time numeric,
  end_time numeric,
  layout_mode layout_mode not null default 'smart_face_crop',
  b_roll_id uuid references b_roll_library(id) on delete set null,
  voice_profile_id uuid references voice_profiles(id) on delete set null,
  subtitle_style_json jsonb default '{}'::jsonb,
  status clip_status not null default 'queued',
  progress_pct int not null default 0 check (progress_pct between 0 and 100),
  output_storage_path text,
  thumbnail_path text,
  error_log text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table scheduled_posts (
  id uuid primary key default gen_random_uuid(),
  clip_id uuid not null references viral_clips(id) on delete cascade,
  platform publish_platform not null,
  caption text,
  hashtags text[],
  scheduled_for timestamptz,
  status publish_status not null default 'pending',
  published_url text,
  created_at timestamptz not null default now()
);

-- ===========================================================
-- ÍNDICES
-- ===========================================================
create index idx_source_media_project_id on source_media(project_id);
create index idx_viral_clips_project_id on viral_clips(project_id);
create index idx_viral_clips_status on viral_clips(status);
create index idx_scheduled_posts_clip_id on scheduled_posts(clip_id);

-- ===========================================================
-- TRIGGERS: updated_at
-- ===========================================================
create or replace function set_updated_at()
returns trigger as $$
begin
  new.updated_at = now();
  return new;
end;
$$ language plpgsql;

create trigger trg_projects_updated_at
  before update on projects
  for each row execute function set_updated_at();

create trigger trg_viral_clips_updated_at
  before update on viral_clips
  for each row execute function set_updated_at();

-- ===========================================================
-- REALTIME: expõe viral_clips para o painel de progresso live
-- ===========================================================
alter publication supabase_realtime add table viral_clips;
alter publication supabase_realtime add table scheduled_posts;

-- ===========================================================
-- STORAGE BUCKETS
-- ===========================================================
insert into storage.buckets (id, name, public)
values
  ('raw_sources', 'raw_sources', false),
  ('b_rolls', 'b_rolls', false),
  ('voice_samples', 'voice_samples', false),
  ('music_library', 'music_library', false),
  ('rendered_clips', 'rendered_clips', true),
  ('thumbnails', 'thumbnails', true)
on conflict (id) do nothing;

-- Políticas de acesso: leitura pública para buckets de entrega final,
-- acesso autenticado/service-role para buckets de dados brutos/sensíveis.
create policy "Public read rendered_clips"
  on storage.objects for select
  using (bucket_id = 'rendered_clips');

create policy "Public read thumbnails"
  on storage.objects for select
  using (bucket_id = 'thumbnails');

create policy "Service role full access raw_sources"
  on storage.objects for all
  using (bucket_id = 'raw_sources' and auth.role() = 'service_role');

create policy "Service role full access b_rolls"
  on storage.objects for all
  using (bucket_id = 'b_rolls' and auth.role() = 'service_role');

create policy "Service role full access voice_samples"
  on storage.objects for all
  using (bucket_id = 'voice_samples' and auth.role() = 'service_role');

create policy "Service role full access music_library"
  on storage.objects for all
  using (bucket_id = 'music_library' and auth.role() = 'service_role');
