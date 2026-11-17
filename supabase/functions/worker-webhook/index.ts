// Edge Function: worker-webhook
// Responsabilidade ÚNICA: receber callbacks de progresso do Media Worker local
// (status, progress_pct, output_storage_path, error_log) e persistir no PostgreSQL.
// O Supabase Realtime propaga a mudança instantaneamente para a UI via
// a publicação `supabase_realtime` na tabela `viral_clips`.

import { createClient } from "jsr:@supabase/supabase-js@2";

const SUPABASE_URL = Deno.env.get("SUPABASE_URL") ?? "";
const SUPABASE_SERVICE_ROLE_KEY = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "";
const WORKER_WEBHOOK_SECRET = Deno.env.get("WORKER_WEBHOOK_SECRET") ?? "";

const VALID_STATUSES = [
  "queued",
  "downloading",
  "transcribing",
  "analyzing_ai",
  "cloning_voice",
  "tracking_faces",
  "rendering_ffmpeg",
  "generating_thumb",
  "completed",
  "failed",
];

type WebhookPayload = {
  clip_id: string;
  status?: string;
  progress_pct?: number;
  title?: string;
  description?: string;
  segments_json?: unknown;
  retention_map?: unknown;
  copyright_risk_pct?: number;
  copyright_reason?: string;
  music_removed?: boolean;
  copyright_risky?: boolean;
  hook_text?: string;
  viral_score?: number;
  viral_reasoning?: string;
  start_time?: number;
  end_time?: number;
  output_storage_path?: string;
  thumbnail_path?: string;
  error_log?: string | null;
  transcript_word_json?: unknown;
  source_id?: string;
  source_title?: string;
  source_duration?: number;
};

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type, x-worker-secret",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...CORS_HEADERS },
  });
}

/** Comparação em tempo constante (compara os hashes, sem vazar onde os textos diferem). */
async function secretsMatch(provided: string, expected: string): Promise<boolean> {
  const enc = new TextEncoder();
  const [a, b] = await Promise.all([
    crypto.subtle.digest("SHA-256", enc.encode(provided)),
    crypto.subtle.digest("SHA-256", enc.encode(expected)),
  ]);
  const x = new Uint8Array(a);
  const y = new Uint8Array(b);
  let diff = 0;
  for (let i = 0; i < x.length; i++) diff |= x[i] ^ y[i];
  return diff === 0;
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") {
    return new Response(null, { status: 204, headers: CORS_HEADERS });
  }

  if (req.method !== "POST") {
    return jsonResponse({ error: "Method not allowed" }, 405);
  }

  // Esta função roda sem JWT (--no-verify-jwt) e grava com a service_role: o segredo
  // é a única barreira. Sem segredo configurado, recusa tudo em vez de aceitar tudo.
  if (!WORKER_WEBHOOK_SECRET || !SUPABASE_URL || !SUPABASE_SERVICE_ROLE_KEY) {
    return jsonResponse({ error: "Função não configurada (WORKER_WEBHOOK_SECRET/SUPABASE_* ausentes)" }, 500);
  }
  if (!(await secretsMatch(req.headers.get("X-Worker-Secret") ?? "", WORKER_WEBHOOK_SECRET))) {
    return jsonResponse({ error: "Unauthorized" }, 401);
  }

  let payload: WebhookPayload;
  try {
    payload = await req.json();
  } catch {
    return jsonResponse({ error: "Invalid JSON body" }, 400);
  }

  if (!payload.clip_id) {
    return jsonResponse({ error: "clip_id é obrigatório" }, 400);
  }

  if (payload.status && !VALID_STATUSES.includes(payload.status)) {
    return jsonResponse({ error: `status inválido. Use um de: ${VALID_STATUSES.join(", ")}` }, 400);
  }

  if (
    payload.progress_pct !== undefined &&
    !(typeof payload.progress_pct === "number" && payload.progress_pct >= 0 && payload.progress_pct <= 100)
  ) {
    return jsonResponse({ error: "progress_pct deve estar entre 0 e 100" }, 400);
  }

  const supabase = createClient(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY);

  const updatePayload: Record<string, unknown> = {};
  if (payload.status !== undefined) updatePayload.status = payload.status;
  if (payload.progress_pct !== undefined) updatePayload.progress_pct = Math.round(payload.progress_pct);
  if (payload.title !== undefined) updatePayload.title = payload.title;
  if (payload.description !== undefined) updatePayload.description = payload.description;
  if (payload.segments_json !== undefined) updatePayload.segments_json = payload.segments_json;
  if (payload.retention_map !== undefined) updatePayload.retention_map = payload.retention_map;
  if (typeof payload.copyright_risk_pct === "number") updatePayload.copyright_risk_pct = payload.copyright_risk_pct;
  if (typeof payload.copyright_reason === "string") updatePayload.copyright_reason = payload.copyright_reason;
  if (typeof payload.music_removed === "boolean") updatePayload.music_removed = payload.music_removed;
  if (typeof payload.copyright_risky === "boolean") updatePayload.copyright_risky = payload.copyright_risky;
  if (payload.hook_text !== undefined) updatePayload.hook_text = payload.hook_text;
  if (payload.viral_score !== undefined) updatePayload.viral_score = payload.viral_score;
  if (payload.viral_reasoning !== undefined) updatePayload.viral_reasoning = payload.viral_reasoning;
  if (payload.start_time !== undefined) updatePayload.start_time = payload.start_time;
  if (payload.end_time !== undefined) updatePayload.end_time = payload.end_time;
  if (payload.output_storage_path !== undefined) updatePayload.output_storage_path = payload.output_storage_path;
  if (payload.thumbnail_path !== undefined) updatePayload.thumbnail_path = payload.thumbnail_path;
  if (payload.error_log !== undefined) updatePayload.error_log = payload.error_log;

  try {
    // Callback só com metadados do vídeo de origem (título/duração) não traz
    // campos do clip: um UPDATE vazio falha no PostgREST, então só lemos o clip.
    const query = Object.keys(updatePayload).length
      ? supabase.from("viral_clips").update(updatePayload).eq("id", payload.clip_id)
      : supabase.from("viral_clips").select("id, project_id").eq("id", payload.clip_id);
    const { data: clip, error: updateError } = await query.select("id, project_id").single();

    if (updateError) throw new Error(updateError.message ?? JSON.stringify(updateError));

    // Metadados do vídeo de origem (transcrição, título, duração)
    if (payload.source_id) {
      const sourceUpdate: Record<string, unknown> = {};
      if (payload.transcript_word_json !== undefined) sourceUpdate.transcript_word_json = payload.transcript_word_json;
      if (payload.source_title) sourceUpdate.title = payload.source_title;
      if (payload.source_duration !== undefined) sourceUpdate.duration = payload.source_duration;
      if (Object.keys(sourceUpdate).length) {
        const { error: sourceUpdateError } = await supabase
          .from("source_media")
          .update(sourceUpdate)
          .eq("id", payload.source_id);
        if (sourceUpdateError) throw sourceUpdateError;
      }
      if (payload.source_title) {
        await supabase.from("projects").update({ name: payload.source_title }).eq("id", clip.project_id);
      }
    }

    // Projeto só termina quando TODOS os clips dele (Multiplicador) terminaram.
    if (payload.status === "completed" || payload.status === "failed") {
      const { data: siblings } = await supabase
        .from("viral_clips")
        .select("status")
        .eq("project_id", clip.project_id);
      const statuses = (siblings ?? []).map((s) => s.status);
      const allDone = statuses.every((s) => s === "completed" || s === "failed");
      if (allDone) {
        await supabase
          .from("projects")
          .update({ status: statuses.some((s) => s === "completed") ? "completed" : "failed" })
          .eq("id", clip.project_id);
      }
    }

    return jsonResponse({ ok: true, clip_id: clip.id });
  } catch (err) {
    return jsonResponse({ error: "Erro ao atualizar clip", detail: String(err) }, 500);
  }
});
