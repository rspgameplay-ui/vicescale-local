"use client";

import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import type { RetentionMap, ViralClip } from "@/types/database";
import { Copy, FileJson, FileText } from "lucide-react";

const TITLE_LIMIT = 50;

export type ClipMetadata = {
  id: string;
  title: string;
  description: string;
  start_time: number | null;
  end_time: number | null;
  duration_s: number | null;
  blocks: { start_time: number; end_time: number; summary?: string }[] | null;
  retention_map: RetentionMap | null;
};

export function toMetadata(clip: ViralClip): ClipMetadata {
  const duration =
    clip.start_time !== null && clip.end_time !== null
      ? clip.segments_json?.length
        ? clip.segments_json.reduce((sum, b) => sum + (b.end_time - b.start_time), 0)
        : clip.end_time - clip.start_time
      : null;
  return {
    id: clip.id,
    title: clip.title ?? "",
    description: clip.description ?? "",
    start_time: clip.start_time,
    end_time: clip.end_time,
    duration_s: duration !== null ? Math.round(duration) : null,
    blocks: clip.segments_json ?? null,
    retention_map: clip.retention_map ?? null,
  };
}

const fmt = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

export function toMarkdown(clips: ViralClip[]): string {
  return clips
    .map((c, i) => {
      const m = toMetadata(c);
      const range = m.start_time !== null && m.end_time !== null ? ` (${fmt(m.start_time)}–${fmt(m.end_time)})` : "";
      const r = m.retention_map;
      const v = r?.validation;
      const check = v
        ? `\n**Validação anti-corte aleatório**\n- Duração total: ${v.duration_s}s (mínimo ${v.min_required_s}s) ${
            v.duration_ok ? "✓" : "✗"
          }\n- Frase inicial (hook): "${v.hook_sentence}"\n- Frase final (payoff): "${v.payoff_sentence}"\n`
        : "";
      const map = r
        ? `${check}\n**Mapa de retenção** (score ${r.retention_score}/100)\n- Hook (0–3s): "${r.hook}"\n- Câmera: ${r.timeline
            .map((x) => `${fmt(x.t)} [${x.view}]`)
            .join(" → ")}\n${
            r.audio_ducking?.length
              ? `- [Audio Ducking]: ${r.audio_ducking.map((d) => `${fmt(d.start)}–${fmt(d.end)}`).join(", ")}\n`
              : ""
          }- ${r.pattern_interrupts} quebras de padrão · ${r.silence_removed_s}s de silêncio cortado\n${
            r.edit_log?.length ? `\n**Roteiro de alternância**\n${r.edit_log.map((l) => `- ${l}`).join("\n")}\n` : ""
          }`
        : "";
      return `## Corte ${i + 1}${range}\n\n**Título:** ${m.title}\n\n**Descrição:**\n${m.description}\n${map}`;
    })
    .join("\n---\n\n");
}

function download(filename: string, content: string, type: string) {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const a = Object.assign(document.createElement("a"), { href: url, download: filename });
  a.click();
  URL.revokeObjectURL(url);
}

export function exportClipsMetadata(clips: ViralClip[], format: "json" | "md") {
  const done = clips.filter((c) => c.title);
  if (!done.length) {
    toast.error("Nenhum corte com metadados ainda");
    return;
  }
  if (format === "json") {
    download("cortes-metadados.json", JSON.stringify(done.map(toMetadata), null, 2), "application/json");
  } else {
    download("cortes-metadados.md", toMarkdown(done), "text/markdown");
  }
}

async function copy(text: string, label: string) {
  try {
    await navigator.clipboard.writeText(text);
    toast.success(`${label} copiado`);
  } catch {
    toast.error("Não foi possível copiar");
  }
}

/** Título (até 50 caracteres) e descrição pronta para Shorts/Reels/TikTok. */
export function ClipMetadataPanel({ clip }: { clip: ViralClip }) {
  if (!clip.title && !clip.description) return null;
  const title = clip.title ?? "";
  return (
    <div className="space-y-3 rounded-lg border border-zinc-800 bg-zinc-900/50 p-3">
      <div className="space-y-1">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">
            Título · {title.length}/{TITLE_LIMIT}
          </span>
          <button type="button" onClick={() => copy(title, "Título")} className="text-zinc-500 hover:text-pink-400" aria-label="Copiar título">
            <Copy className="h-3.5 w-3.5" />
          </button>
        </div>
        <p className="text-sm font-semibold text-zinc-100">{title}</p>
      </div>

      {clip.description && (
        <div className="space-y-1">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">Descrição / legenda</span>
            <button
              type="button"
              onClick={() => copy(clip.description ?? "", "Descrição")}
              className="text-zinc-500 hover:text-pink-400"
              aria-label="Copiar descrição"
            >
              <Copy className="h-3.5 w-3.5" />
            </button>
          </div>
          <p className="whitespace-pre-wrap text-xs leading-relaxed text-zinc-300">{clip.description}</p>
        </div>
      )}

      {clip.retention_map && <RetentionMapView map={clip.retention_map} />}

      {clip.segments_json && clip.segments_json.length > 1 && (
        <div className="space-y-1">
          <span className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">
            Blocos do vídeo longo ({clip.segments_json.length})
          </span>
          <ol className="space-y-1 text-xs text-zinc-400">
            {clip.segments_json.map((b, i) => (
              <li key={i}>
                <span className="font-mono text-pink-400/80">
                  {fmt(b.start_time)}–{fmt(b.end_time)}
                </span>{" "}
                {b.summary}
              </li>
            ))}
          </ol>
        </div>
      )}

      <Button
        size="sm"
        variant="outline"
        className="w-full"
        onClick={() => copy(`${title}\n\n${clip.description ?? ""}`, "Título e descrição")}
      >
        <Copy className="h-3.5 w-3.5" /> Copiar título + descrição
      </Button>
    </div>
  );
}

const VIEW_STYLE: Record<string, string> = {
  Tela: "bg-sky-500/15 text-sky-300",
  "Tela Cheia": "bg-sky-500/15 text-sky-300",
  "100% Gameplay": "bg-emerald-500/15 text-emerald-300",
  "Reação no Rosto": "bg-pink-500/15 text-pink-300",
  Rosto: "bg-pink-500/15 text-pink-300",
  Híbrido: "bg-violet-500/15 text-violet-300",
  "Tela + Webcam": "bg-violet-500/15 text-violet-300",
};

function RetentionMapView({ map }: { map: RetentionMap }) {
  const tone =
    map.retention_score >= 75 ? "text-emerald-400" : map.retention_score >= 55 ? "text-amber-400" : "text-red-400";
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <span className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">Mapa de retenção</span>
        <span className={`text-sm font-bold ${tone}`}>{map.retention_score}/100</span>
      </div>
      {map.hook && (
        <p className="text-xs text-zinc-300">
          <span className="font-semibold text-pink-400">Hook 0–3s:</span> “{map.hook}”
        </p>
      )}
      <div className="flex flex-wrap gap-1">
        {map.timeline.map((item, i) => (
          <span
            key={i}
            className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
              VIEW_STYLE[item.view] ?? "bg-pink-500/15 text-pink-300"
            }`}
          >
            {fmt(item.t)} [{item.view}]
          </span>
        ))}
      </div>
      {map.validation && (
        <div
          className={`space-y-1 rounded-md border p-2 text-[11px] ${
            map.validation.duration_ok ? "border-emerald-500/30 bg-emerald-500/5" : "border-red-500/30 bg-red-500/10"
          }`}
        >
          <p className={map.validation.duration_ok ? "text-emerald-300" : "text-red-300"}>
            {map.validation.duration_ok ? "✓" : "✗"} Duração total: {map.validation.duration_s}s (mínimo{" "}
            {map.validation.min_required_s}s)
          </p>
          {map.validation.hook_sentence && (
            <p className="text-zinc-400">
              <span className="text-zinc-300">Frase inicial:</span> “{map.validation.hook_sentence}”
            </p>
          )}
          {map.validation.payoff_sentence && (
            <p className="text-zinc-400">
              <span className="text-zinc-300">Frase final:</span> “{map.validation.payoff_sentence}”
            </p>
          )}
        </div>
      )}
      {map.edit_log && map.edit_log.length > 0 && (
        <details className="rounded-md border border-zinc-800 bg-zinc-950/60 p-2">
          <summary className="cursor-pointer text-[11px] font-medium text-zinc-400">
            Roteiro de alternância ({map.edit_log.length} cortes)
          </summary>
          <ol className="mt-2 max-h-48 space-y-0.5 overflow-y-auto font-mono text-[10px] text-zinc-400 scrollbar-thin">
            {map.edit_log.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ol>
        </details>
      )}
      {map.audio_ducking && map.audio_ducking.length > 0 && (
        <p className="text-[11px] text-zinc-400">
          <span className="font-semibold text-amber-300">[Audio Ducking]</span>{" "}
          {map.audio_ducking
            .slice(0, 8)
            .map((d) => `${fmt(d.start)}–${fmt(d.end)}`)
            .join(", ")}
          {map.audio_ducking.length > 8 ? ` +${map.audio_ducking.length - 8}` : ""}
        </p>
      )}
      <p className="text-[11px] text-zinc-500">
        {map.pattern_interrupts} quebras de padrão · {map.silence_removed_s}s de silêncio cortado
        {map.voice_separated === false ? " · sem separação voz/jogo" : ""}
      </p>
    </div>
  );
}

export function MetadataExportButtons({ clips }: { clips: ViralClip[] }) {
  return (
    <div className="flex gap-2">
      <Button size="sm" variant="outline" onClick={() => exportClipsMetadata(clips, "json")}>
        <FileJson className="h-3.5 w-3.5" /> JSON
      </Button>
      <Button size="sm" variant="outline" onClick={() => exportClipsMetadata(clips, "md")}>
        <FileText className="h-3.5 w-3.5" /> Markdown
      </Button>
    </div>
  );
}
