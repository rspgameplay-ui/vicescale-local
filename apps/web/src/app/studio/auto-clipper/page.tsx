"use client";

import { Suspense, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { toast } from "sonner";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select";
import { TemplatePicker } from "@/components/studio/template-picker";
import { dispatchJob } from "@/lib/dispatch";
import { PositionPicker } from "@/components/studio/position-picker";
import { IntensityPicker } from "@/components/studio/intensity-picker";
import {
  B_ROLL_CATEGORIES,
  DEFAULT_TEMPLATE,
  buildSubtitleStyle,
  type CaptionsMode,
  type SubtitlePosition,
  type TemplateId,
  TEMPLATE_INTENSITY,
  type Intensity,
} from "@/lib/templates";
import type { LayoutMode } from "@/types/database";
import { uploadVideo } from "@/lib/upload";
import { getPreset } from "@/lib/presets";
import { Copy, Languages, Link as LinkIcon, Loader2, Scissors, Upload } from "lucide-react";

const LAYOUT_OPTIONS: { value: LayoutMode; label: string; description: string }[] = [
  {
    value: "smart_face_crop",
    label: "Enquadramento Inteligente (9:16)",
    description: "Segue o rosto de quem fala. Em tutoriais com webcam, mostra a tela ativa em cima e a webcam embaixo.",
  },
  {
    value: "split_screen",
    label: "Split-Screen GTA 6",
    description: "Vídeo principal em cima + gameplay hipnótico embaixo.",
  },
];

type Mode = "clips" | "dubbing";

export default function AutoClipperStudioPage() {
  return (
    <Suspense fallback={<div className="p-8 text-sm text-zinc-500">Carregando...</div>}>
      <AutoClipperStudio />
    </Suspense>
  );
}

function AutoClipperStudio() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [mode, setMode] = useState<Mode>(searchParams.get("mode") === "dubbing" ? "dubbing" : "clips");
  const [sourceUrl, setSourceUrl] = useState("");
  const preset = getPreset(searchParams.get("preset"));
  const [layoutMode, setLayoutMode] = useState<LayoutMode>(preset?.layout ?? "smart_face_crop");
  const [bRollCategory, setBRollCategory] = useState<string>("GTA 6");
  const [template, setTemplate] = useState<TemplateId>(preset?.template ?? DEFAULT_TEMPLATE);
  const [maxClips, setMaxClips] = useState(preset?.maxClips ?? 5);
  const [clipMode, setClipMode] = useState<"short" | "long">(preset?.clipMode ?? "short");
  const [sourceKind, setSourceKind] = useState<"link" | "file">("link");
  const [file, setFile] = useState<File | null>(null);
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [position, setPosition] = useState<SubtitlePosition>(preset?.position ?? "auto");
  const [captions, setCaptions] = useState<CaptionsMode>("auto");
  const [intensity, setIntensity] = useState<Intensity>(
    preset?.intensity ?? TEMPLATE_INTENSITY[preset?.template ?? DEFAULT_TEMPLATE]
  );
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async () => {
    let url = sourceUrl.trim();
    if (sourceKind === "link" && !/^https?:\/\/\S+\.\S+/i.test(url)) {
      toast.error("Cole uma URL válida (YouTube, TikTok, Twitch, Kick ou Instagram)");
      return;
    }
    if (sourceKind === "file" && !file) {
      toast.error("Escolha um arquivo de vídeo do seu PC");
      return;
    }

    setSubmitting(true);
    try {
      if (sourceKind === "file" && file) {
        setUploadPct(0);
        const uploaded = await uploadVideo(file, setUploadPct);
        url = uploaded.source_url;
        setUploadPct(null);
      }
      const result =
        mode === "dubbing"
          ? await dispatchJob({
              job_type: "dubbing_translator",
              source_url: url,
              project_name: sourceKind === "file" ? file?.name : undefined,
              subtitle_style: buildSubtitleStyle(template, position, captions, intensity),
            })
          : await dispatchJob({
              job_type: "auto_clipper",
              source_url: url,
              project_name: sourceKind === "file" ? file?.name : undefined,
              layout_mode: layoutMode,
              b_roll_category: layoutMode === "split_screen" ? bRollCategory : undefined,
              subtitle_style: buildSubtitleStyle(template, position, captions, intensity),
              max_clips: clipMode === "long" ? 1 : maxClips,
              clip_mode: clipMode,
            });
      toast.success(
        mode === "dubbing"
          ? "Dublagem enfileirada! Acompanhe no Editor."
          : clipMode === "long"
            ? "Job enfileirado! O vídeo de 8 a 10 min vai aparecer no Editor."
            : `Job enfileirado! Até ${maxClips} cortes vão aparecer no Editor.`
      );
      router.push(`/editor?project=${result.project_id}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erro ao disparar job");
    } finally {
      setSubmitting(false);
      setUploadPct(null);
    }
  };

  return (
    <div className="mx-auto max-w-3xl space-y-6 p-4 sm:p-6 lg:p-8">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight">
          {mode === "dubbing" ? <Languages className="h-6 w-6 text-pink-500" /> : <Scissors className="h-6 w-6 text-pink-500" />}
          {mode === "dubbing" ? "Dublagem PT-BR" : "Auto-Clipper"}
        </h1>
        <p className="text-sm text-zinc-500">
          {mode === "dubbing"
            ? "Transcreve, traduz com a IA local e dubla em português clonando a voz original, com legenda."
            : "Cole um vídeo longo: a IA local encontra os melhores momentos e o Multiplicador transforma cada um em um short pronto."}
        </p>
      </div>

      {preset && (
        <div className="rounded-lg border border-pink-500/40 bg-pink-500/10 px-3 py-2 text-sm text-pink-200">
          Template aplicado: <span className="font-semibold">{preset.name}</span> — layout, legenda, duração e quantidade já
          configurados. Ajuste abaixo se quiser.
        </div>
      )}

      <div className="grid grid-cols-2 gap-1 rounded-lg border border-zinc-800 bg-zinc-950 p-1">
        {(
          [
            { id: "clips", label: "Cortes virais", icon: Scissors },
            { id: "dubbing", label: "Dublagem PT-BR", icon: Languages },
          ] as const
        ).map((tab) => (
          <button
            key={tab.id}
            type="button"
            onClick={() => setMode(tab.id)}
            className={`flex items-center justify-center gap-2 rounded-md py-2 text-sm font-medium transition-colors ${
              mode === tab.id ? "bg-pink-500/15 text-pink-300" : "text-zinc-500 hover:text-zinc-200"
            }`}
          >
            <tab.icon className="h-4 w-4" />
            {tab.label}
          </button>
        ))}
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Vídeo de origem</CardTitle>
          <CardDescription>
            {mode === "dubbing"
              ? "Vídeo em qualquer idioma. Vídeos curtos (até ~5 min) processam bem mais rápido."
              : "YouTube, TikTok, Twitch, Kick ou Instagram Reels. Use vídeos de 2 min ou mais."}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="grid grid-cols-2 gap-1 rounded-lg border border-zinc-800 bg-zinc-950 p-1">
            {(
              [
                { id: "link", label: "Link", icon: LinkIcon },
                { id: "file", label: "Arquivo do PC", icon: Upload },
              ] as const
            ).map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setSourceKind(t.id)}
                className={`flex items-center justify-center gap-2 rounded-md py-1.5 text-sm transition-colors ${
                  sourceKind === t.id ? "bg-pink-500/15 text-pink-300" : "text-zinc-500 hover:text-zinc-200"
                }`}
              >
                <t.icon className="h-3.5 w-3.5" />
                {t.label}
              </button>
            ))}
          </div>

          {sourceKind === "link" ? (
            <Input
              placeholder="https://www.youtube.com/watch?v=..."
              value={sourceUrl}
              onChange={(e) => setSourceUrl(e.target.value)}
            />
          ) : (
            <label
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                const f = e.dataTransfer.files?.[0];
                if (f) setFile(f);
              }}
              className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-zinc-700 bg-zinc-950/60 p-6 text-center transition-colors hover:border-pink-500/50"
            >
              <Upload className="h-6 w-6 text-pink-500" />
              {file ? (
                <span className="text-sm text-zinc-200">
                  {file.name} <span className="text-zinc-500">({(file.size / 1024 ** 2).toFixed(0)} MB)</span>
                </span>
              ) : (
                <span className="text-sm text-zinc-400">Arraste o vídeo aqui ou clique para escolher (MP4, MOV, MKV, até 8 GB)</span>
              )}
              <input
                type="file"
                accept="video/*,.mkv"
                className="hidden"
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              />
            </label>
          )}

          {uploadPct !== null && (
            <div className="space-y-1">
              <div className="h-2 overflow-hidden rounded-full bg-zinc-800">
                <div className="h-full bg-gradient-to-r from-pink-500 to-rose-600 transition-all" style={{ width: `${uploadPct}%` }} />
              </div>
              <p className="text-xs text-zinc-500">Enviando para o worker local... {uploadPct}%</p>
            </div>
          )}
        </CardContent>
      </Card>

      {mode === "clips" && (
      <>
      <Card>
        <CardHeader>
          <CardTitle>Duração</CardTitle>
          <CardDescription>Escolha o formato de saída.</CardDescription>
        </CardHeader>
        <CardContent className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {(
            [
              {
                id: "short",
                label: "Clipes curtos (30–60s)",
                description: "Os momentos de ouro de reuniões, aulas ou podcasts, um short por momento.",
              },
              {
                id: "long",
                label: "Vídeo longo (8–10 min)",
                description: "Um vídeo editado em blocos lógicos, sem enrolação e com transições suaves.",
              },
            ] as const
          ).map((option) => (
            <button
              key={option.id}
              type="button"
              onClick={() => setClipMode(option.id)}
              className={`rounded-lg border p-4 text-left transition-all ${
                clipMode === option.id ? "border-pink-500/50 bg-pink-500/10 shadow-glow" : "border-zinc-800 hover:border-zinc-700"
              }`}
            >
              <p className="text-sm font-semibold text-zinc-100">{option.label}</p>
              <p className="mt-1 text-xs text-zinc-500">{option.description}</p>
            </button>
          ))}
        </CardContent>
      </Card>

      {clipMode === "short" && (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Copy className="h-4 w-4 text-pink-500" />
            Multiplicador
          </CardTitle>
          <CardDescription>Quantos shorts gerar a partir deste vídeo (cortes de 30 a 60s, sem repetir trecho).</CardDescription>
        </CardHeader>
        <CardContent className="flex items-center gap-4">
          <input
            type="range"
            min={1}
            max={8}
            value={maxClips}
            onChange={(e) => setMaxClips(Number(e.target.value))}
            className="flex-1 accent-pink-500"
          />
          <span className="w-16 text-right text-lg font-bold text-pink-400">{maxClips} {maxClips === 1 ? "clip" : "clips"}</span>
        </CardContent>
      </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Layout</CardTitle>
          <CardDescription>Como o vídeo vira 9:16.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {LAYOUT_OPTIONS.map((option) => (
              <button
                key={option.value}
                type="button"
                onClick={() => setLayoutMode(option.value)}
                className={`rounded-lg border p-4 text-left transition-all ${
                  layoutMode === option.value
                    ? "border-pink-500/50 bg-pink-500/10 shadow-glow"
                    : "border-zinc-800 hover:border-zinc-700"
                }`}
              >
                <p className="text-sm font-semibold text-zinc-100">{option.label}</p>
                <p className="mt-1 text-xs text-zinc-500">{option.description}</p>
              </button>
            ))}
          </div>

          {layoutMode === "split_screen" && (
            <div className="space-y-2">
              <p className="text-xs font-medium text-zinc-400">
                Gameplay de baixo (sorteado da sua Biblioteca, um diferente por clip)
              </p>
              <Select value={bRollCategory} onValueChange={setBRollCategory}>
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {B_ROLL_CATEGORIES.map((c) => (
                    <SelectItem key={c} value={c}>
                      {c}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          )}
        </CardContent>
      </Card>

      </>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Template</CardTitle>
          <CardDescription>Estilo da legenda, gancho no topo e barra de progresso.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <TemplatePicker value={template} onChange={setTemplate} />
          <div className="space-y-2">
            <p className="text-xs font-medium text-zinc-400">
              Intensidade da edição — jump cuts, zoom/flash/SFX nas palavras-chave, speed ramp, cold open e loop
            </p>
            <IntensityPicker value={intensity} onChange={setIntensity} />
          </div>
          <div className="space-y-2">
            <p className="text-xs font-medium text-zinc-400">
              Posição da legenda — escolha onde ela não tampa rostos ou partes importantes do vídeo
            </p>
            <PositionPicker value={position} onChange={setPosition} />
          </div>
          <div className="space-y-2">
            <p className="text-xs font-medium text-zinc-400">Legenda</p>
            <div className="grid grid-cols-3 gap-1 rounded-lg border border-zinc-800 bg-zinc-950 p-1">
              {(
                [
                  { id: "auto", label: "Detectar", hint: "Não legenda se o vídeo já tiver legenda" },
                  { id: "on", label: "Sempre legendar", hint: "Legenda mesmo se o vídeo já tiver" },
                  { id: "off", label: "Não legendar", hint: "Só o gancho no topo" },
                ] as const
              ).map((c) => (
                <button
                  key={c.id}
                  type="button"
                  title={c.hint}
                  onClick={() => setCaptions(c.id)}
                  className={`rounded-md py-1.5 text-xs ${captions === c.id ? "bg-pink-500/15 text-pink-300" : "text-zinc-500 hover:text-zinc-200"}`}
                >
                  {c.label}
                </button>
              ))}
            </div>
            <p className="text-[11px] text-zinc-600">
              Vídeos de outros criadores ganham crédito automático (na tela e na descrição).
            </p>
          </div>
        </CardContent>
      </Card>

      <Button size="lg" className="w-full" onClick={handleSubmit} disabled={submitting}>
        {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Scissors className="h-4 w-4" />}
        {submitting
          ? "Enfileirando..."
          : mode === "dubbing"
            ? "Dublar em Português"
            : clipMode === "long"
              ? "Gerar Vídeo Longo"
              : `Gerar ${maxClips} ${maxClips === 1 ? "Corte" : "Cortes"} Virais`}
      </Button>
    </div>
  );
}
