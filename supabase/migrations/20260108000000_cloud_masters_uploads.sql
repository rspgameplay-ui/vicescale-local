-- Arquitetura híbrida (Oracle + AWS GPU): o worker GPU e o publicador do PC não
-- compartilham disco, então os arquivos grandes passam pelo Storage.
--
-- masters      : master em qualidade cheia de cada corte (<clip_id>.mp4). O worker GPU
--                grava; o publicador do PC baixa e apaga depois de publicar.
-- raw_sources  : já existia; agora também guarda os vídeos enviados do PC em
--                `uploads/<id>__<nome>` (a API na Oracle grava, a GPU lê). 7 dias.
--
-- ATENÇÃO: o limite por arquivo também é global. No Supabase self-hosted defina
-- FILE_SIZE_LIMIT (container `storage`) >= 8589934592 (8 GiB); no CLI local,
-- `[storage] file_size_limit` em supabase/config.toml. Sem isso o limite global
-- vence o do bucket.

insert into storage.buckets (id, name, public, file_size_limit)
values ('masters', 'masters', false, 2147483648)  -- 2 GiB
on conflict (id) do update set file_size_limit = excluded.file_size_limit;

update storage.buckets set file_size_limit = 8589934592 where id = 'raw_sources';  -- 8 GiB (teto do /uploads)

create policy "Service role full access masters"
  on storage.objects for all
  using (bucket_id = 'masters' and auth.role() = 'service_role');
