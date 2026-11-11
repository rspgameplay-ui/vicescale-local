"use client";

export type TranscriptWord = { word: string; start_ms: number; end_ms: number; probability?: number };

export type DispatchPayload = {
  job_type: "auto_clipper" | "faceless_generator" | "dubbing_translator" | "rerender_clip" | "multiply_clip";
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
  clip_id?: string;
  start_time?: number;
  end_time?: number;
  hook_text?: string;
  words?: TranscriptWord[];
  count?: number;
  templates?: string[];
  layouts?: string[];
  positions?: string[];
};

export async function dispatchJob(payload: DispatchPayload) {
  const url = `${process.env.NEXT_PUBLIC_SUPABASE_URL}/functions/v1/dispatch-job`;
  const res = await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY}`,
    },
    body: JSON.stringify(payload),
  });

  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.error ?? "Falha ao disparar job");
  }
  return data as { ok: true; project_id: string; clip_id: string; source_id: string | null };
}
