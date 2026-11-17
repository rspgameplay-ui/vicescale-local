"use client";

import { Suspense, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { toast } from "sonner";
import { useRealtimeClips } from "@/hooks/use-realtime-clips";
import { ClipCard } from "@/components/dashboard/clip-card";
import { VerticalPlayer } from "@/components/studio/vertical-player";
import { ScheduleDialog } from "@/components/studio/schedule-dialog";
import { MultiplyDialog } from "@/components/studio/multiply-dialog";
import { ClipEditor } from "@/components/studio/clip-editor";
import { ClipMetadataPanel, MetadataExportButtons } from "@/components/studio/clip-metadata";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { createClient } from "@/lib/supabase/client";
import { deleteClip, downloadClips, retryClip } from "@/lib/clip-actions";
import { cn } from "@/lib/utils";
import { CLIP_STATUS_LABELS, type ViralClip } from "@/types/database";
import { ArrowLeft, Clapperboard, Download, Flame, RotateCcw, Scissors, Trash2 } from "lucide-react";

type Filter = "all" | "completed" | "active" | "failed";
type Sort = "recent" | "score";
type DateFilter = "any" | "today" | "yesterday" | "7d" | "day";

const dayKey = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

/** Filtro pela data de geração (created_at), no fuso local do navegador. */
function matchesDate(clip: ViralClip, f: DateFilter, day: string): boolean {
  if (f === "any") return true;
  const created = new Date(clip.created_at);
  const today = new Date();
  if (f === "today") return dayKey(created) === dayKey(today);
  if (f === "yesterday") {
    const y = new Date(today);
    y.setDate(today.getDate() - 1);
    return dayKey(created) === dayKey(y);
  }
  if (f === "7d") return today.getTime() - created.getTime() <= 7 * 86400000;
  return !day || dayKey(created) === day;
}

const isActive = (c: ViralClip) => c.status !== "completed" && c.status !== "failed";

export default function EditorPage() {
  return (
    <Suspense fallback={<div className="p-8 text-sm text-zinc-500">Carregando editor...</div>}>
      <EditorPageContent />
    </Suspense>
  );
}

function EditorPageContent() {
  const searchParams = useSearchParams();
  const projectId = searchParams.get("project") ?? undefined;
  const { clips, loading } = useRealtimeClips(projectId);
  const [projectName, setProjectName] = useState<string | null>(null);
  const [selectedClipId, setSelectedClipId] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [sort, setSort] = useState<Sort>("recent");
  const [dateFilter, setDateFilter] = useState<DateFilter>("any");
  const [day, setDay] = useState<string>(dayKey(new Date()));
  const [busyAction, setBusyAction] = useState<string | null>(null);

  useEffect(() => {
    if (!projectId) {
      setProjectName(null);
      return;
    }
    createClient()
      .from("projects")
      .select("name")
      .eq("id", projectId)
      .single()
      .then(({ data }) => setProjectName(data?.name ?? null));
  }, [projectId, clips.length]);

  const datedClips = useMemo(() => clips.filter((c) => matchesDate(c, dateFilter, day)), [clips, dateFilter, day]);

  const counts = useMemo(
    () => ({
      all: datedClips.length,
      completed: datedClips.filter((c) => c.status === "completed").length,
      active: datedClips.filter(isActive).length,
      failed: datedClips.filter((c) => c.status === "failed").length,
    }),
    [datedClips]
  );

  const visible = useMemo(() => {
    const filtered = datedClips.filter((c) =>
      filter === "all" ? true : filter === "active" ? isActive(c) : c.status === filter
    );
    return sort === "score"
      ? [...filtered].sort((a, b) => (b.viral_score ?? -1) - (a.viral_score ?? -1))
      : filtered;
  }, [datedClips, filter, sort]);

  useEffect(() => {
    if (!visible.length) return;
    if (!selectedClipId || !visible.some((c) => c.id === selectedClipId)) {
      setSelectedClipId(visible[0].id);
    }
  }, [visible, selectedClipId]);

  // ↑/↓ navega entre os clips (fora de campos de texto).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || (e.key !== "ArrowDown" && e.key !== "ArrowUp")) return;
      const idx = visible.findIndex((c) => c.id === selectedClipId);
      const next = visible[Math.min(Math.max(idx + (e.key === "ArrowDown" ? 1 : -1), 0), visible.length - 1)];
      if (next) {
        e.preventDefault();
        setSelectedClipId(next.id);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [visible, selectedClipId]);

  const selectedClip = useMemo(() => clips.find((c) => c.id === selectedClipId) ?? null, [clips, selectedClipId]);

  const run = async (key: string, fn: () => Promise<void>) => {
    setBusyAction(key);
    try {
      await fn();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyAction(null);
    }
  };

  const handleDownloadAll = () =>
    run("download", async () => {
      const n = await downloadClips(visible.filter((c) => c.status === "completed"));
      toast.success(n ? `Baixando ${n} clip(s)...` : "Nenhum clip pronto para baixar");
    });

  // Travados: em produção sem nenhuma atualização há muito tempo (fila reiniciada,
  // worker reiniciado no meio). "Na fila" pode esperar a vez, então o limite é maior.
  const staleClips = useMemo(() => {
    const now = Date.now();
    return clips.filter((c) => {
      if (!isActive(c)) return false;
      const idleMin = (now - new Date(c.updated_at).getTime()) / 60000;
      return c.status === "queued" ? idleMin > 240 : idleMin > 45;
    });
  }, [clips]);

  const handleClearStale = () =>
    run("clear-stale", async () => {
      if (!window.confirm(`Excluir ${staleClips.length} cartão(ões) travado(s)? Eles não estão mais sendo processados.`)) return;
      for (const c of staleClips) await deleteClip(c);
      setSelectedClipId(null);
      toast.success(`${staleClips.length} cartão(ões) travado(s) removido(s)`);
    });

  const handleDelete = (clip: ViralClip) =>
    run(`delete-${clip.id}`, async () => {
      if (!window.confirm(`Excluir "${clip.title ?? "este clip"}"? Isso apaga o vídeo renderizado.`)) return;
      await deleteClip(clip);
      setSelectedClipId(null);
      toast.success("Clip excluído");
    });

  const handleRetry = (clip: ViralClip) =>
    run(`retry-${clip.id}`, async () => {
      const kind = await retryClip(clip);
      toast.success(kind === "rerender" ? "Re-render enfileirado" : "Vídeo enviado para reprocessar");
    });

  const filters: { id: Filter; label: string }[] = [
    { id: "all", label: "Todos" },
    { id: "completed", label: "Prontos" },
    { id: "active", label: "Em produção" },
    { id: "failed", label: "Com falha" },
  ];

  return (
    <div className="flex flex-col xl:h-screen xl:flex-row">
      <div className="min-w-0 flex-1 p-4 scrollbar-thin sm:p-6 xl:overflow-y-auto xl:p-8">
        <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            {projectId && (
              <Link href="/editor" className="mb-1 inline-flex items-center gap-1 text-xs text-zinc-500 hover:text-pink-400">
                <ArrowLeft className="h-3 w-3" /> Todos os clips
              </Link>
            )}
            <h1 className="flex items-center gap-2 truncate text-2xl font-bold tracking-tight">
              <Clapperboard className="h-6 w-6 flex-shrink-0 text-pink-500" />
              <span className="truncate">{projectId ? projectName ?? "Projeto" : "Editor de Cortes"}</span>
            </h1>
            <p className="text-sm text-zinc-500">
              Progresso em tempo real. Use ↑/↓ para navegar entre os clips.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {staleClips.length > 0 && (
              <Button variant="outline" size="sm" className="border-amber-500/40 text-amber-300" onClick={handleClearStale} disabled={!!busyAction}>
                <Trash2 className="h-3.5 w-3.5" /> Limpar travados ({staleClips.length})
              </Button>
            )}
            <MetadataExportButtons clips={visible} />
            <Button variant="outline" size="sm" onClick={handleDownloadAll} disabled={!counts.completed || !!busyAction}>
              <Download className="h-3.5 w-3.5" />
              Baixar prontos ({counts.completed})
            </Button>
            <Button asChild size="sm">
              <Link href="/studio/auto-clipper">
                <Scissors className="h-3.5 w-3.5" />
                Novo vídeo
              </Link>
            </Button>
          </div>
        </div>

        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex max-w-full gap-1 overflow-x-auto rounded-lg border border-zinc-800 bg-zinc-950 p-1">
            {filters.map((f) => (
              <button
                key={f.id}
                onClick={() => setFilter(f.id)}
                className={cn(
                  "whitespace-nowrap rounded-md px-3 py-1.5 text-xs font-medium transition-colors",
                  filter === f.id ? "bg-pink-500/15 text-pink-300" : "text-zinc-500 hover:text-zinc-200"
                )}
              >
                {f.label} <span className="text-zinc-600">{counts[f.id]}</span>
              </button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
          <select
            value={dateFilter}
            onChange={(e) => setDateFilter(e.target.value as DateFilter)}
            className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-zinc-300 focus:outline-none"
            aria-label="Filtrar por data de geração"
          >
            <option value="any">Qualquer data</option>
            <option value="today">Gerados hoje</option>
            <option value="yesterday">Gerados ontem</option>
            <option value="7d">Últimos 7 dias</option>
            <option value="day">Escolher dia...</option>
          </select>
          {dateFilter === "day" && (
            <input
              type="date"
              value={day}
              onChange={(e) => setDay(e.target.value)}
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1 text-xs text-zinc-300 [color-scheme:dark] focus:outline-none"
            />
          )}
          <select
            value={sort}
            onChange={(e) => setSort(e.target.value as Sort)}
            className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-zinc-300 focus:outline-none"
          >
            <option value="recent">Mais recentes</option>
            <option value="score">Maior potencial viral</option>
          </select>
          </div>
        </div>

        {loading ? (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            {Array.from({ length: 4 }).map((_, i) => (
              <div key={i} className="h-32 animate-pulse rounded-xl border border-zinc-800 bg-zinc-900/50" />
            ))}
          </div>
        ) : visible.length === 0 ? (
          <Card>
            <CardContent className="flex flex-col items-center gap-3 py-12 text-center text-sm text-zinc-500">
              {clips.length === 0 ? "Nenhum clip ainda." : "Nenhum clip neste filtro."}
              {clips.length === 0 && (
                <Button asChild size="sm">
                  <Link href="/studio/auto-clipper">Gerar meus primeiros cortes</Link>
                </Button>
              )}
            </CardContent>
          </Card>
        ) : (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            {visible.map((clip) => (
              <div
                key={clip.id}
                onClick={() => setSelectedClipId(clip.id)}
                className={cn("rounded-xl", clip.id === selectedClipId && "ring-2 ring-pink-500/60")}
              >
                <ClipCard clip={clip} />
              </div>
            ))}
          </div>
        )}
      </div>

      <aside className="w-full flex-shrink-0 border-t border-zinc-800 bg-zinc-950/60 p-4 scrollbar-thin sm:p-6 xl:w-[380px] xl:overflow-y-auto xl:border-l xl:border-t-0">
        <div className="flex flex-col items-center gap-4">
          <VerticalPlayer clip={selectedClip} />

          {selectedClip && (
            <Card className="w-full">
              <CardContent className="space-y-3 p-4">
                <div className="flex items-start justify-between gap-2">
                  <p className="text-sm font-semibold text-zinc-100">{selectedClip.title ?? "Sem título"}</p>
                  {selectedClip.viral_score !== null && (
                    <span className="flex items-center gap-1 text-sm font-bold text-pink-400">
                      <Flame className="h-3.5 w-3.5" />
                      {selectedClip.viral_score}
                    </span>
                  )}
                </div>

                <Badge
                  variant={
                    selectedClip.status === "completed" ? "success" : selectedClip.status === "failed" ? "destructive" : "default"
                  }
                >
                  {CLIP_STATUS_LABELS[selectedClip.status]}
                </Badge>

                <ClipMetadataPanel clip={selectedClip} />

                {selectedClip.viral_reasoning && !selectedClip.segments_json?.length && (
                  <p className="text-xs text-zinc-500">{selectedClip.viral_reasoning}</p>
                )}

                {selectedClip.error_log && (
                  <details className="rounded-md border border-red-500/30 bg-red-500/10 p-2 text-xs text-red-400">
                    <summary className="cursor-pointer">{selectedClip.error_log.split("\n")[0].slice(0, 140)}</summary>
                    <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap text-[10px] text-red-300/80">
                      {selectedClip.error_log}
                    </pre>
                  </details>
                )}

                <div className="grid grid-cols-2 gap-2">
                  {selectedClip.status === "failed" ? (
                    <Button
                      size="sm"
                      onClick={() => handleRetry(selectedClip)}
                      disabled={busyAction === `retry-${selectedClip.id}`}
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      Tentar de novo
                    </Button>
                  ) : (
                    <ScheduleDialog clip={selectedClip} />
                  )}
                  <Button
                    variant="ghost"
                    size="sm"
                    className="text-red-400 hover:text-red-300"
                    onClick={() => handleDelete(selectedClip)}
                    disabled={isActive(selectedClip) || busyAction === `delete-${selectedClip.id}`}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    Excluir
                  </Button>
                </div>

                {selectedClip.status === "completed" && selectedClip.source_id && <MultiplyDialog clip={selectedClip} />}

                <ClipEditor clip={selectedClip} />
              </CardContent>
            </Card>
          )}
        </div>
      </aside>
    </div>
  );
}
