"use client";

import { useState } from "react";
import { Loader2, Music2, ShieldAlert, ShieldCheck } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { dispatchJob } from "@/lib/dispatch";
import type { RetentionMap } from "@/types/database";

type ClipLike = {
  id: string;
  retention_map?: RetentionMap | null;
  subtitle_style_json?: Record<string, unknown> | null;
};

export function copyrightState(map?: RetentionMap | null): "blocked" | "fixed" | "ok" | "unknown" {
  const cr = map?.copyright;
  if (!cr) return "unknown";
  if (cr.risky && !cr.music_removed) return "blocked";
  if (cr.music_removed) return "fixed";
  return "ok";
}

/** Selo de risco de copyright (música detectada nos stems do Demucs) +
 *  botão "re-renderizar sem música" quando o corte está bloqueado. */
export function CopyrightBadge({ clip, showAction = true }: { clip: ClipLike; showAction?: boolean }) {
  const [busy, setBusy] = useState(false);
  const cr = clip.retention_map?.copyright;
  const state = copyrightState(clip.retention_map);
  if (state === "unknown" || !cr) return null;

  const rerender = async () => {
    setBusy(true);
    try {
      await dispatchJob({
        job_type: "rerender_clip",
        clip_id: clip.id,
        subtitle_style: { ...(clip.subtitle_style_json ?? {}), strip_music: true },
      });
      toast.success("Re-render sem música enfileirado");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Falha ao re-renderizar");
    } finally {
      setBusy(false);
    }
  };

  const styles = {
    blocked: "border-red-500/40 bg-red-500/10 text-red-300",
    fixed: "border-amber-500/40 bg-amber-500/10 text-amber-200",
    ok: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300",
  }[state];
  const Icon = state === "blocked" ? ShieldAlert : state === "fixed" ? Music2 : ShieldCheck;
  const label =
    state === "blocked"
      ? `Risco de copyright ${cr.risk_pct.toFixed(0)}% — bloqueado`
      : state === "fixed"
        ? `Música original removida (${cr.risk_pct.toFixed(0)}%)`
        : `Sem música detectada (${cr.risk_pct.toFixed(0)}%)`;

  return (
    <div className={`space-y-2 rounded-lg border p-2 text-[11px] ${styles}`} title={cr.reason}>
      <div className="flex items-center gap-1.5 font-medium">
        <Icon className="h-3.5 w-3.5 shrink-0" />
        {label}
      </div>
      {state === "blocked" && showAction && (
        <Button size="sm" variant="outline" className="h-7 w-full text-[11px]" onClick={rerender} disabled={busy}>
          {busy ? <Loader2 className="h-3 w-3 animate-spin" /> : <Music2 className="h-3 w-3" />}
          Re-renderizar sem música
        </Button>
      )}
    </div>
  );
}
