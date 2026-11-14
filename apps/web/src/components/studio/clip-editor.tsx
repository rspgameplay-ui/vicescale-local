"use client";

import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { createClient } from "@/lib/supabase/client";
import { dispatchJob, type TranscriptWord } from "@/lib/dispatch";
import {
  TEMPLATES,
  buildSubtitleStyle,
  intensityFromStyle,
  positionFromStyle,
  templateFromStyle,
  type Intensity,
  type SubtitlePosition,
  type TemplateId,
} from "@/lib/templates";
import { PositionPicker } from "@/components/studio/position-picker";
import { IntensityPicker } from "@/components/studio/intensity-picker";
import { CopyrightBadge } from "@/components/studio/copyright-badge";
import type { LayoutMode, ViralClip } from "@/types/database";
import { Download, Loader2, RefreshCw } from "lucide-react";

/** Reaproveita os timestamps originais quando o número de palavras não muda;
 * caso contrário redistribui o novo texto igualmente pela janela do corte. */
function retimeWords(original: TranscriptWord[], text: string): TranscriptWord[] {
  const tokens = text.split(/\s+/).filter(Boolean);
  if (!tokens.length || !original.length) return [];
  if (tokens.length === original.length) {
    return original.map((w, i) => ({ ...w, word: tokens[i] }));
  }
  const start = original[0].start_ms;
  const end = original[original.length - 1].end_ms;
  const step = (end - start) / tokens.length;
  return tokens.map((word, i) => ({
    word,
    start_ms: Math.round(start + i * step),
    end_ms: Math.round(start + (i + 1) * step - 20),
  }));
}

export function ClipEditor({ clip }: { clip: ViralClip }) {
  const [transcript, setTranscript] = useState<TranscriptWord[]>([]);
  const [transcriptState, setTranscriptState] = useState<"loading" | "ready" | "error">("loading");
  const [start, setStart] = useState(clip.start_time ?? 0);
  const [end, setEnd] = useState(clip.end_time ?? 30);
  const [hook, setHook] = useState(clip.hook_text ?? "");
  const [template, setTemplate] = useState<TemplateId>(templateFromStyle(clip.subtitle_style_json));
  const [layout, setLayout] = useState<LayoutMode>(clip.layout_mode);
  const [position, setPosition] = useState<SubtitlePosition>(positionFromStyle(clip.subtitle_style_json));
  const [intensity, setIntensity] = useState<Intensity>(intensityFromStyle(clip.subtitle_style_json));
  const [text, setText] = useState("");
  const [submitting, setSubmitting] = useState(false);

  // Reseta o formulário ao trocar de clip ou quando um re-render termina.
  useEffect(() => {
    setStart(clip.start_time ?? 0);
    setEnd(clip.end_time ?? 30);
    setHook(clip.hook_text ?? "");
    setTemplate(templateFromStyle(clip.subtitle_style_json));
    setPosition(positionFromStyle(clip.subtitle_style_json));
    setIntensity(intensityFromStyle(clip.subtitle_style_json));
    setLayout(clip.layout_mode);
  }, [clip.id, clip.start_time, clip.end_time, clip.hook_text, clip.subtitle_style_json, clip.layout_mode]);

  useEffect(() => {
    if (!clip.source_id) {
      setTranscript([]);
      setTranscriptState("ready");
      return;
    }
    setTranscriptState("loading");
    createClient()
      .from("source_media")
      .select("transcript_word_json")
      .eq("id", clip.source_id)
      .single()
      .then(({ data, error }) => {
        if (error) {
          setTranscriptState("error");
          toast.error(`Não foi possível carregar a transcrição: ${error.message}`);
          return;
        }
        const words = data?.transcript_word_json;
        setTranscript(Array.isArray(words) ? (words as TranscriptWord[]) : []);
        setTranscriptState("ready");
      });
  }, [clip.source_id, clip.status]);

  const windowWords = useMemo(
    () => transcript.filter((w) => w.start_ms >= start * 1000 && w.start_ms < end * 1000),
    [transcript, start, end]
  );
  const originalText = useMemo(() => windowWords.map((w) => w.word).join(" "), [windowWords]);

  useEffect(() => {
    setText(originalText);
  }, [originalText]);

  const busy = clip.status !== "completed" && clip.status !== "failed";
  const canEdit = !!clip.source_id;

  const handleRerender = async () => {
    if (end - start < 3) {
      toast.error("O corte precisa ter pelo menos 3 segundos");
      return;
    }
    setSubmitting(true);
    try {
      const edited = text.trim() !== originalText.trim();
      await dispatchJob({
        job_type: "rerender_clip",
        clip_id: clip.id,
        start_time: start,
        end_time: end,
        hook_text: hook,
        layout_mode: layout,
        subtitle_style: buildSubtitleStyle(template, position, "auto", intensity),
        words: edited ? retimeWords(windowWords, text) : undefined,
      });
      toast.success("Re-render enfileirado — acompanhe o progresso no card.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Falha ao re-renderizar");
    } finally {
      setSubmitting(false);
    }
  };

  const downloadUrl =
    clip.status === "completed" && clip.output_storage_path
      ? createClient().storage.from("rendered_clips").getPublicUrl(clip.output_storage_path, {
          download: `${(clip.title ?? "clip").replace(/[^\w\- ]+/g, "")}.mp4`,
        }).data.publicUrl
      : null;

  return (
    <div className="space-y-3 border-t border-zinc-800 pt-3">
      <CopyrightBadge clip={clip} showAction={canEdit && !busy} />
      {downloadUrl && (
        <Button asChild variant="outline" size="sm" className="w-full">
          <a href={downloadUrl}>
            <Download className="h-3.5 w-3.5" />
            Baixar MP4
          </a>
        </Button>
      )}

      {!canEdit ? (
        <p className="text-xs text-zinc-500">Clips faceless não têm vídeo de origem para re-cortar.</p>
      ) : (
        <>
          <p className="text-xs font-semibold uppercase tracking-wide text-zinc-400">Editar corte</p>
          <div className="grid grid-cols-2 gap-2">
            <label className="space-y-1 text-[11px] text-zinc-500">
              Início (s)
              <Input type="number" step={0.5} min={0} value={start} onChange={(e) => setStart(Number(e.target.value))} />
            </label>
            <label className="space-y-1 text-[11px] text-zinc-500">
              Fim (s)
              <Input type="number" step={0.5} min={0} value={end} onChange={(e) => setEnd(Number(e.target.value))} />
            </label>
          </div>
          <p className="text-[11px] text-zinc-500">Duração: {Math.max(0, end - start).toFixed(1)}s</p>

          <label className="block space-y-1 text-[11px] text-zinc-500">
            Gancho (aparece no topo nos 3 primeiros segundos)
            <Input value={hook} onChange={(e) => setHook(e.target.value)} />
          </label>

          <div className="grid grid-cols-2 gap-2">
            <Select value={template} onValueChange={(v) => setTemplate(v as TemplateId)}>
              <SelectTrigger className="h-9 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {TEMPLATES.map((t) => (
                  <SelectItem key={t.id} value={t.id}>
                    {t.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Select value={layout} onValueChange={(v) => setLayout(v as LayoutMode)}>
              <SelectTrigger className="h-9 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="smart_face_crop">Face Tracking</SelectItem>
                <SelectItem value="split_screen">Split-Screen</SelectItem>
              </SelectContent>
            </Select>
          </div>

          <div className="space-y-1">
            <p className="text-[11px] text-zinc-500">Posição da legenda</p>
            <PositionPicker value={position} onChange={setPosition} compact />
          </div>

          <div className="space-y-1">
            <p className="text-[11px] text-zinc-500">Intensidade da edição</p>
            <IntensityPicker value={intensity} onChange={setIntensity} compact />
          </div>

          <label className="block space-y-1 text-[11px] text-zinc-500">
            {transcriptState === "loading"
              ? "Legenda — carregando transcrição..."
              : transcriptState === "error"
                ? "Legenda — falha ao carregar a transcrição"
                : transcript.length === 0
                  ? "Legenda — vídeo ainda não transcrito"
                  : `Legenda (${windowWords.length} palavras) — corrija erros de transcrição`}
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={6}
              className="w-full rounded-lg border border-zinc-800 bg-zinc-950 p-2 text-xs text-zinc-200 focus:border-pink-500/50 focus:outline-none"
            />
          </label>

          <Button className="w-full" size="sm" onClick={handleRerender} disabled={submitting || busy}>
            {submitting || busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
            {busy ? "Renderizando..." : "Re-renderizar"}
          </Button>
        </>
      )}
    </div>
  );
}
