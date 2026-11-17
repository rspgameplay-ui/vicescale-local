"use client";

import { memo } from "react";

import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Progress } from "@/components/ui/progress";
import { createClient } from "@/lib/supabase/client";
import { CLIP_STATUS_LABELS, type ViralClip } from "@/types/database";
import { cn, formatDuration, viralScoreColor } from "@/lib/utils";
import { Flame, Loader2 } from "lucide-react";

/** Memoizado: o hook de Realtime preserva a referência dos clips que não mudaram,
 * então um tique de progresso re-renderiza só o card daquele clip. */
export const ClipCard = memo(function ClipCard({ clip, onClick }: { clip: ViralClip; onClick?: () => void }) {
  const isActive = clip.status !== "completed" && clip.status !== "failed";
  const durationLabel =
    clip.start_time !== null && clip.end_time !== null ? formatDuration(clip.end_time - clip.start_time) : null;
  const thumb =
    clip.thumbnail_path && clip.status === "completed"
      ? `${createClient().storage.from("thumbnails").getPublicUrl(clip.thumbnail_path).data.publicUrl}?v=${encodeURIComponent(clip.updated_at)}`
      : null;
  const title =
    clip.title ?? (clip.status === "failed" ? "Falhou antes da análise" : isActive ? "Analisando o vídeo..." : "Sem título");

  return (
    <Card
      onClick={onClick}
      className={cn(
        "cursor-pointer overflow-hidden transition-all hover:border-pink-500/40 hover:shadow-glow",
        isActive && "border-pink-500/30"
      )}
    >
      <CardContent className="flex gap-3 p-3">
        <div className="relative aspect-[9/16] w-16 flex-shrink-0 overflow-hidden rounded-md bg-zinc-900">
          {thumb ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={thumb} alt="" className="h-full w-full object-cover" />
          ) : (
            <div className="flex h-full items-center justify-center">
              {isActive && <Loader2 className="h-4 w-4 animate-spin text-pink-500/60" />}
            </div>
          )}
        </div>

        <div className="flex min-w-0 flex-1 flex-col gap-2">
          <div className="flex items-start justify-between gap-2">
            <h4 className="line-clamp-2 text-sm font-semibold text-zinc-100">{title}</h4>
            {clip.viral_score !== null && (
              <div className={cn("flex items-center gap-1 text-sm font-bold", viralScoreColor(clip.viral_score))}>
                <Flame className="h-3.5 w-3.5" />
                {clip.viral_score}
              </div>
            )}
          </div>

          {clip.hook_text && <p className="line-clamp-1 text-xs text-zinc-500">&ldquo;{clip.hook_text}&rdquo;</p>}

          <div className="mt-auto flex items-center justify-between">
            <Badge
              variant={clip.status === "failed" ? "destructive" : clip.status === "completed" ? "success" : "default"}
            >
              {CLIP_STATUS_LABELS[clip.status]}
            </Badge>
            {durationLabel && <span className="text-xs text-zinc-500">{durationLabel}</span>}
            <span className="text-xs text-zinc-600" title="Data de geração">
              {new Date(clip.created_at).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}
            </span>
          </div>

          {isActive && <Progress value={clip.progress_pct} />}
        </div>
      </CardContent>
    </Card>
  );
});
