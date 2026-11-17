// Edge Function: dispatch-job
// Responsabilidade ÚNICA: validar o payload, criar/atualizar os registros no
// PostgreSQL e enfileirar a task pesada no Media Worker local via HTTP.
// NUNCA roda FFmpeg/Whisper/IA aqui — isso vive em /services/media-worker.

import { createClient } from "jsr:@supabase/supabase-js@2";

const SUPABASE_URL = Deno.env.get("SUPABASE_URL") ?? "";
const SUPABASE_SERVICE_ROLE_KEY = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ?? "";
const MEDIA_WORKER_URL = Deno.env.get("MEDIA_WORKER_URL") ?? "http://host.docker.internal:8000";
const WORKER_WEBHOOK_SECRET = Deno.env.get("WORKER_WEBHOOK_SECRET") ?? "";

type JobType = "auto_clipper" | "faceless_generator" | "dubbing_translator" | "rerender_clip" | "multiply_clip";

type DispatchPayload = {
  job_type: JobType;
  project_id?: string;
  project_name?: string;
  source_url?: string;
  layout_mode?: "split_screen" | "smart_face_crop" | "faceless_broll";
  b_roll_category?: string;
  voice_profile_id?: string;
  subtitle_style?: Record<string, unknown>;
  script_topic?: string;
  max_clips?: number;
  clip_mode?: "short" | "long";
  // rerender_clip
  clip_id?: string;
  start_time?: number;
  end_time?: number;
  hook_text?: string;
  words?: { word: string; start_ms: number; end_ms: number }[];
  // multiply_clip
  count?: number;
  templates?: string[];
  layouts?: string[];
  positions?: string[];
};

const VALID_JOB_TYPES: JobType[] = ["auto_clipper", "faceless_generator", "dubbing_translator", "rerender_clip", "multiply_clip"];
const VALID_LAYOUTS = ["split_screen", "smart_face_crop", "faceless_broll"];

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...CORS_HEADERS },
  });
}

const WORKER_TIMEOUT_MS = 20_000;

// Nunca lança: worker offline, túnel caído ou timeout viram uma resposta 503, para o
// chamador marcar o clip como `failed` (antes ele ficava `queued` para sempre).
async function callWorker(jobType: JobType, body: Record<string, unknown>): Promise<Response> {
  try {
    return await fetch(`${MEDIA_WORKER_URL}/jobs/${jobType}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Worker-Secret": WORKER_WEBHOOK_SECRET,
        // ngrok free mostra uma página de aviso HTML sem esse header.
        "ngrok-skip-browser-warning": "true",
      },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(WORKER_TIMEOUT_MS),
    });
  } catch (err) {
    return new Response(
      `Media Worker inacessível (PC desligado, túnel fora do ar ou timeout): ${String(err)}`,
      { status: 503 },
    );
  }
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const MAX_URL_LENGTH = 2048;
const MAX_TOPIC_LENGTH = 4000;
const MAX_WORDS = 20_000;

/** Devolve a mensagem de erro do payload, ou null se estiver válido. */
function validatePayload(payload: DispatchPayload): string | null {
  if (!payload || typeof payload !== "object") return "Payload inválido";
  if (!payload.job_type || !VALID_JOB_TYPES.includes(payload.job_type)) {
    return `job_type inválido. Use um de: ${VALID_JOB_TYPES.join(", ")}`;
  }
  if (payload.job_type === "auto_clipper" || payload.job_type === "dubbing_translator") {
    if (typeof payload.source_url !== "string" || !payload.source_url.trim()) return "source_url é obrigatório";
  }
  if (payload.source_url !== undefined) {
    if (typeof payload.source_url !== "string" || payload.source_url.length > MAX_URL_LENGTH) {
      return "source_url inválido";
    }
    // Só links web ou um upload feito pelo painel: nada de file://, caminhos locais etc.
    if (!/^(https?:\/\/|upload:\/\/)\S+$/i.test(payload.source_url.trim())) {
      return "source_url deve ser um link http(s) ou um vídeo enviado pelo painel";
    }
  }
  if (payload.job_type === "faceless_generator") {
    if (typeof payload.script_topic !== "string" || !payload.script_topic.trim()) {
      return "script_topic é obrigatório para faceless_generator";
    }
    if (payload.script_topic.length > MAX_TOPIC_LENGTH) return `script_topic passa de ${MAX_TOPIC_LENGTH} caracteres`;
  }
  if (payload.job_type === "multiply_clip" || payload.job_type === "rerender_clip") {
    if (!payload.clip_id) return `clip_id é obrigatório para ${payload.job_type}`;
  }
  for (const key of ["clip_id", "project_id", "voice_profile_id"] as const) {
    const value = payload[key];
    if (value !== undefined && value !== null && (typeof value !== "string" || !UUID_RE.test(value))) {
      return `${key} não é um UUID válido`;
    }
  }
  if (payload.count !== undefined && !(Number.isInteger(payload.count) && payload.count >= 1 && payload.count <= 20)) {
    return "count deve ser um inteiro entre 1 e 20";
  }
  if (payload.layout_mode && !VALID_LAYOUTS.includes(payload.layout_mode)) {
    return `layout_mode inválido. Use um de: ${VALID_LAYOUTS.join(", ")}`;
  }
  if (
    payload.max_clips !== undefined &&
    !(Number.isInteger(payload.max_clips) && payload.max_clips >= 1 && payload.max_clips <= 8)
  ) {
    return "max_clips deve ser um inteiro entre 1 e 8";
  }
  if (payload.clip_mode !== undefined && !["short", "long"].includes(payload.clip_mode)) {
    return "clip_mode deve ser 'short' ou 'long'";
  }
  for (const key of ["start_time", "end_time"] as const) {
    const value = payload[key];
    if (value !== undefined && value !== null && !(typeof value === "number" && Number.isFinite(value) && value >= 0)) {
      return `${key} deve ser um número >= 0`;
    }
  }
  if (
    typeof payload.start_time === "number" && typeof payload.end_time === "number" &&
    payload.end_time <= payload.start_time
  ) {
    return "end_time deve ser maior que start_time";
  }
  if (payload.words !== undefined && payload.words !== null) {
    if (!Array.isArray(payload.words) || payload.words.length > MAX_WORDS) return "words inválido";
  }
  if (
    payload.subtitle_style !== undefined && payload.subtitle_style !== null &&
    (typeof payload.subtitle_style !== "object" || Array.isArray(payload.subtitle_style))
  ) {
    return "subtitle_style deve ser um objeto";
  }
  return null;
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") {
    return new Response(null, { status: 204, headers: CORS_HEADERS });
  }
  if (req.method !== "POST") {
    return jsonResponse({ error: "Method not allowed" }, 405);
  }

  let payload: DispatchPayload;
  try {
    payload = await req.json();
  } catch {
    return jsonResponse({ error: "Invalid JSON body" }, 400);
  }

  const invalid = validatePayload(payload);
  if (invalid) return jsonResponse({ error: invalid }, 400);
  if (!SUPABASE_URL || !SUPABASE_SERVICE_ROLE_KEY) {
    return jsonResponse({ error: "Supabase não configurado (SUPABASE_URL/SERVICE_ROLE_KEY ausentes)" }, 500);
  }

  const supabase = createClient(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY);

  try {
    if (payload.job_type === "multiply_clip") {
      const { data: clip, error } = await supabase
        .from("viral_clips")
        .select("id, project_id, status")
        .eq("id", payload.clip_id!)
        .single();
      if (error) throw error;
      const workerResponse = await callWorker("multiply_clip", {
        clip_id: payload.clip_id,
        count: payload.count ?? 5,
        templates: payload.templates,
        layouts: payload.layouts,
        positions: payload.positions,
        b_roll_category: payload.b_roll_category,
      });
      if (!workerResponse.ok) {
        return jsonResponse({ error: "Falha ao enfileirar variações no Media Worker", detail: await workerResponse.text() }, 502);
      }
      await supabase.from("projects").update({ status: "processing" }).eq("id", clip.project_id);
      return jsonResponse({ ok: true, project_id: clip.project_id, clip_id: clip.id, source_id: null });
    }

    if (payload.job_type === "rerender_clip") {
      const update: Record<string, unknown> = { status: "queued", progress_pct: 0, error_log: null };
      if (payload.subtitle_style) update.subtitle_style_json = payload.subtitle_style;
      if (payload.layout_mode) update.layout_mode = payload.layout_mode;

      const { data: clip, error } = await supabase
        .from("viral_clips")
        .update(update)
        .eq("id", payload.clip_id!)
        .select("id, project_id")
        .single();
      if (error) throw error;

      const workerResponse = await callWorker("rerender_clip", {
        clip_id: payload.clip_id,
        start_time: payload.start_time,
        end_time: payload.end_time,
        words: payload.words,
        hook_text: payload.hook_text,
        subtitle_style: payload.subtitle_style,
        layout_mode: payload.layout_mode,
        b_roll_category: payload.b_roll_category,
      });
      if (!workerResponse.ok) {
        const errText = await workerResponse.text();
        await supabase.from("viral_clips")
          .update({ status: "failed", error_log: `Worker dispatch failed: ${errText}` })
          .eq("id", payload.clip_id!);
        return jsonResponse({ error: "Falha ao enfileirar re-render no Media Worker", detail: errText }, 502);
      }
      return jsonResponse({ ok: true, project_id: clip.project_id, clip_id: clip.id, source_id: null });
    }

    // 1. Projeto
    let projectId = payload.project_id;
    if (!projectId) {
      const { data: project, error: projectError } = await supabase
        .from("projects")
        .insert({
          name: payload.project_name ?? payload.script_topic ?? payload.source_url ?? `Projeto ${new Date().toISOString()}`,
          project_type: payload.job_type,
          status: "processing",
        })
        .select("id")
        .single();
      if (projectError) throw projectError;
      projectId = project.id;
    } else {
      const { error: updateError } = await supabase.from("projects").update({ status: "processing" }).eq("id", projectId);
      if (updateError) throw updateError;
    }

    // 2. Vídeo de origem
    let sourceId: string | null = null;
    if (payload.source_url) {
      const { data: source, error: sourceError } = await supabase
        .from("source_media")
        .insert({ project_id: projectId, source_url: payload.source_url })
        .select("id")
        .single();
      if (sourceError) throw sourceError;
      sourceId = source.id;
    }

    // 3. Primeiro clip (o Multiplicador do worker cria os demais).
    const layoutMode = payload.layout_mode ?? (payload.job_type === "faceless_generator" ? "faceless_broll" : "smart_face_crop");
    const { data: clip, error: clipError } = await supabase
      .from("viral_clips")
      .insert({
        project_id: projectId,
        source_id: sourceId,
        layout_mode: layoutMode,
        voice_profile_id: payload.voice_profile_id ?? null,
        subtitle_style_json: payload.subtitle_style ?? {},
        status: "queued",
        progress_pct: 0,
      })
      .select("id")
      .single();
    if (clipError) throw clipError;

    // 4. Worker local (FastAPI -> Celery)
    const workerResponse = await callWorker(payload.job_type, {
      clip_id: clip.id,
      project_id: projectId,
      source_id: sourceId,
      source_url: payload.source_url,
      layout_mode: layoutMode,
      b_roll_category: payload.b_roll_category,
      voice_profile_id: payload.voice_profile_id,
      script_topic: payload.script_topic,
      subtitle_style: payload.subtitle_style,
      max_clips: payload.max_clips,
      clip_mode: payload.clip_mode,
    });

    if (!workerResponse.ok) {
      const errText = await workerResponse.text();
      await supabase.from("viral_clips")
        .update({ status: "failed", error_log: `Worker dispatch failed: ${errText}` })
        .eq("id", clip.id);
      // Projeto recém-criado sem nenhum outro clip: não fica "processando" para sempre.
      if (!payload.project_id) {
        await supabase.from("projects").update({ status: "failed" }).eq("id", projectId);
      }
      return jsonResponse({ error: "Falha ao enfileirar job no Media Worker", detail: errText }, 502);
    }

    return jsonResponse({ ok: true, project_id: projectId, clip_id: clip.id, source_id: sourceId });
  } catch (err) {
    return jsonResponse({ error: "Erro interno ao processar job", detail: String(err) }, 500);
  }
});
