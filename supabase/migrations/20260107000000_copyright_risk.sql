-- Risco de copyright (Content ID) por música no áudio do corte.
-- Calculado pelo worker a partir dos stems Demucs (drums/bass/other x vocals);
-- o limite (COPYRIGHT_MUSIC_THRESHOLD) fica no worker, que manda copyright_risky.
alter table public.viral_clips
  add column if not exists copyright_risk_pct numeric(5, 1),
  add column if not exists copyright_reason text,
  add column if not exists copyright_risky boolean not null default false,
  add column if not exists music_removed boolean not null default false;

-- Arriscado e não corrigido = bloqueado para publicar/agendar.
alter table public.viral_clips
  add column if not exists copyright_blocked boolean
  generated always as (copyright_risky and not music_removed) stored;

create index if not exists viral_clips_copyright_blocked_idx on public.viral_clips (copyright_blocked) where copyright_blocked;
