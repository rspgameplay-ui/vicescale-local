"use client";

import { createClient } from "@/lib/supabase/client";
import type { ViralClip } from "@/types/database";
import { AlertTriangle, PlayCircle } from "lucide-react";

export function VerticalPlayer({ clip }: { clip: ViralClip | null }) {
  if (!clip) {
    return (
      <div className="flex aspect-[9/16] w-full max-w-[320px] items-center justify-center rounded-xl border border-zinc-800 bg-zinc-950">
        <p className="text-sm text-zinc-600">Selecione um clip</p>
      </div>
    );
  }

  const supabase = createClient();

  if (clip.status !== "completed" || !clip.output_storage_path) {
    const failed = clip.status === "failed";
    return (
      <div
        className={`flex aspect-[9/16] w-full max-w-[320px] flex-col items-center justify-center gap-3 rounded-xl border bg-zinc-950 p-6 text-center ${
          failed ? "border-red-500/30" : "border-pink-500/30"
        }`}
      >
        {failed ? (
          <AlertTriangle className="h-10 w-10 text-red-500/70" />
        ) : (
          <PlayCircle className="h-10 w-10 text-pink-500/50 animate-pulse-glow" />
        )}
        <p className="text-sm font-medium text-zinc-300">{clip.title ?? "Processando..."}</p>
        <p className={`text-xs ${failed ? "text-red-400" : "text-zinc-500"}`}>
          {failed ? "Falhou — veja o erro abaixo" : `${clip.progress_pct}% concluído`}
        </p>
      </div>
    );
  }

  // O re-render sobrescreve o mesmo arquivo: versiona a URL pelo updated_at para furar o cache.
  const version = encodeURIComponent(clip.updated_at);
  const src = `${supabase.storage.from("rendered_clips").getPublicUrl(clip.output_storage_path).data.publicUrl}?v=${version}`;
  const poster = clip.thumbnail_path
    ? `${supabase.storage.from("thumbnails").getPublicUrl(clip.thumbnail_path).data.publicUrl}?v=${version}`
    : undefined;

  return (
    <video
      key={`${clip.id}-${clip.updated_at}`}
      src={src}
      controls
      playsInline
      className="aspect-[9/16] w-full max-w-[320px] rounded-xl border border-zinc-800 bg-black object-cover shadow-glow"
      poster={poster}
    />
  );
}
