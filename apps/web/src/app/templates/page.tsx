"use client";

import Link from "next/link";
import { Button } from "@/components/ui/button";
import { VIRAL_PRESETS, type ViralPreset } from "@/lib/presets";
import { TEMPLATES } from "@/lib/templates";
import { LayoutTemplate, Scissors } from "lucide-react";

function PresetPreview({ preset }: { preset: ViralPreset }) {
  const t = TEMPLATES.find((x) => x.id === preset.template) ?? TEMPLATES[0];
  const words = preset.captionExample.split(" ");
  const captionTop = preset.position === "center" ? "46%" : preset.position === "top" ? "22%" : "68%";
  return (
    <div className="relative aspect-[9/16] w-full overflow-hidden rounded-lg border border-zinc-800" style={{ background: preset.bg }}>
      {preset.layout === "split_screen" && <div className="absolute inset-x-0 top-1/2 h-px bg-white/20" />}
      {t.hookBanner && (
        <div
          className="absolute left-1/2 top-[9%] -translate-x-1/2 whitespace-nowrap px-2 py-1 text-[10px] font-extrabold text-white"
          style={{ background: t.hookBg, fontFamily: t.font }}
        >
          {preset.hookExample}
        </div>
      )}
      <div
        className="absolute inset-x-2 text-center text-[13px] font-extrabold leading-tight text-white [text-shadow:0_2px_0_#000,0_0_6px_#000]"
        style={{ top: captionTop, fontFamily: t.font }}
      >
        {words.map((w, i) => (
          <span key={i} style={{ color: i === 1 ? t.highlight : undefined }}>
            {t.uppercase ? w.toUpperCase() : w}{" "}
          </span>
        ))}
      </div>
      {t.progressBar && <div className="absolute bottom-0 left-0 h-1 w-2/3" style={{ background: t.highlight }} />}
      {preset.clipMode === "long" && (
        <span className="absolute right-2 top-2 rounded bg-black/60 px-1.5 text-[10px] text-white">8–10 min</span>
      )}
    </div>
  );
}

export default function TemplatesPage() {
  return (
    <div className="mx-auto max-w-6xl space-y-6 p-4 sm:p-6 lg:p-8">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight">
          <LayoutTemplate className="h-6 w-6 text-pink-500" />
          Templates Virais
        </h1>
        <p className="text-sm text-zinc-500">
          Formatos completos que já performam no feed de GTA 6: layout, legenda, gancho, ritmo e quantidade de cortes.
          Escolha um, cole o vídeo e pronto.
        </p>
      </div>

      <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
        {VIRAL_PRESETS.map((p) => (
          <div key={p.id} className="flex flex-col gap-3 rounded-xl border border-zinc-800 bg-zinc-950/60 p-3">
            <PresetPreview preset={p} />
            <div className="flex-1 space-y-1">
              <p className="text-sm font-semibold text-zinc-100">{p.name}</p>
              <p className="text-xs text-zinc-400">{p.tagline}</p>
              <p className="text-[11px] text-zinc-600">Melhor para: {p.bestFor}</p>
            </div>
            <Button asChild size="sm">
              <Link href={`/studio/auto-clipper?preset=${p.id}`}>
                <Scissors className="h-3.5 w-3.5" /> Usar template
              </Link>
            </Button>
          </div>
        ))}
      </div>
    </div>
  );
}
