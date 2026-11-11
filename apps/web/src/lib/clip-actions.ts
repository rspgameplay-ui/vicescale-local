"use client";

import { createClient } from "@/lib/supabase/client";
import { dispatchJob } from "@/lib/dispatch";
import type { ViralClip } from "@/types/database";

export function clipDownloadUrl(clip: ViralClip): string | null {
  if (clip.status !== "completed" || !clip.output_storage_path) return null;
  const name = `${(clip.title ?? "clip").replace(/[^\w\- ]+/g, "").trim() || "clip"}.mp4`;
  return createClient().storage.from("rendered_clips").getPublicUrl(clip.output_storage_path, { download: name }).data
    .publicUrl;
}

/** Dispara downloads em sequência (navegadores bloqueiam vários de uma vez). */
export async function downloadClips(clips: ViralClip[]): Promise<number> {
  const urls = clips.map(clipDownloadUrl).filter((u): u is string => !!u);
  for (const url of urls) {
    const a = document.createElement("a");
    a.href = url;
    a.rel = "noopener";
    document.body.appendChild(a);
    a.click();
    a.remove();
    await new Promise((r) => setTimeout(r, 700));
  }
  return urls.length;
}

export async function deleteClip(clip: ViralClip): Promise<void> {
  const supabase = createClient();
  const { error } = await supabase.from("viral_clips").delete().eq("id", clip.id);
  if (error) throw error;
  // Arquivos são best-effort: o registro já sumiu da UI.
  await Promise.allSettled([
    clip.output_storage_path && supabase.storage.from("rendered_clips").remove([clip.output_storage_path]),
    clip.thumbnail_path && supabase.storage.from("thumbnails").remove([clip.thumbnail_path]),
  ]);
}

/** Refaz um clip que falhou: re-render se a IA já tinha escolhido o trecho,
 * senão reprocessa o vídeo de origem inteiro no mesmo projeto. */
export async function retryClip(clip: ViralClip): Promise<"rerender" | "reprocess"> {
  if (clip.start_time !== null && clip.end_time !== null && clip.source_id) {
    await dispatchJob({ job_type: "rerender_clip", clip_id: clip.id });
    return "rerender";
  }

  const supabase = createClient();
  const { data: source } = clip.source_id
    ? await supabase.from("source_media").select("source_url").eq("id", clip.source_id).single()
    : { data: null };
  if (!source?.source_url) throw new Error("Este clip não tem vídeo de origem para reprocessar");

  const style = (clip.subtitle_style_json ?? {}) as Record<string, unknown>;
  await dispatchJob({
    job_type: "auto_clipper",
    project_id: clip.project_id,
    source_url: source.source_url,
    layout_mode: clip.layout_mode === "faceless_broll" ? "smart_face_crop" : clip.layout_mode,
    subtitle_style: style,
  });
  await deleteClip(clip);
  return "reprocess";
}
