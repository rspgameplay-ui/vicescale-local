"use client";

import { useEffect, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";

type Telemetry = {
  gpu: { used_mb: number; total_mb: number; util_pct: number } | null;
  disk: { free_gb: number; total_gb: number } | null;
  avg_render_s: number | null;
  renders_sampled: number;
};

type HealthResponse = {
  ollama: boolean;
  media_worker: boolean;
  ffmpeg: boolean;
  supabase: boolean;
  queued_jobs?: number;
  telemetry?: Telemetry | null;
};

type ServiceKey = "ollama" | "media_worker" | "ffmpeg" | "supabase";

function formatDuration(seconds: number): string {
  if (seconds < 90) return `${Math.round(seconds)}s`;
  return `${Math.floor(seconds / 60)}min ${Math.round(seconds % 60)}s`;
}

/** Medidor com barra: vermelho quando o recurso está quase no limite. */
function Meter({ label, value, hint, ratio }: { label: string; value: string; hint?: string; ratio?: number }) {
  const critical = ratio !== undefined && ratio >= 0.9;
  return (
    <div className="rounded-lg border border-zinc-800 bg-zinc-900/40 px-3 py-2.5">
      <p className="text-[11px] uppercase tracking-wide text-zinc-500">{label}</p>
      <p className={cn("mt-0.5 text-sm font-semibold", critical ? "text-red-400" : "text-zinc-100")}>{value}</p>
      {ratio !== undefined && (
        <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-zinc-800">
          <div
            className={cn("h-full rounded-full", critical ? "bg-red-500" : "bg-gradient-to-r from-pink-500 to-rose-600")}
            style={{ width: `${Math.min(100, Math.max(2, ratio * 100))}%` }}
          />
        </div>
      )}
      {hint && <p className="mt-1 text-[11px] text-zinc-500">{hint}</p>}
    </div>
  );
}

const SERVICES: { key: ServiceKey; label: string }[] = [
  { key: "supabase", label: "Supabase" },
  { key: "ollama", label: "Ollama (LLM)" },
  { key: "media_worker", label: "Media Worker" },
  { key: "ffmpeg", label: "FFmpeg" },
];

export function ServiceStatus() {
  const [health, setHealth] = useState<HealthResponse | null>(null);

  useEffect(() => {
    const fetchHealth = async () => {
      try {
        const res = await fetch("/api/health", { cache: "no-store" });
        const data = await res.json();
        setHealth(data);
      } catch {
        setHealth({ ollama: false, media_worker: false, ffmpeg: false, supabase: false });
      }
    };
    fetchHealth();
    const interval = setInterval(fetchHealth, 15000);
    return () => clearInterval(interval);
  }, []);

  return (
    <Card>
      <CardHeader>
        <CardTitle>Status dos Serviços Locais</CardTitle>
      </CardHeader>
      <CardContent className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {SERVICES.map((service) => {
          const isUp = health?.[service.key];
          return (
            <div
              key={service.key}
              className="flex items-center gap-2 rounded-lg border border-zinc-800 bg-zinc-900/40 px-3 py-2.5"
            >
              <span
                className={cn(
                  "h-2 w-2 rounded-full",
                  health === null
                    ? "bg-zinc-600 animate-pulse"
                    : isUp
                    ? "bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.8)]"
                    : "bg-red-500"
                )}
              />
              <span className="text-xs font-medium text-zinc-300">{service.label}</span>
            </div>
          );
        })}
        {health?.media_worker && (
          <div className="col-span-2 grid grid-cols-2 gap-3 sm:col-span-4 sm:grid-cols-4">
            {health.telemetry?.gpu ? (
              <Meter
                label="VRAM"
                value={`${(health.telemetry.gpu.used_mb / 1024).toFixed(1)} / ${(health.telemetry.gpu.total_mb / 1024).toFixed(1)} GB`}
                hint={`GPU a ${health.telemetry.gpu.util_pct}%`}
                ratio={health.telemetry.gpu.used_mb / Math.max(health.telemetry.gpu.total_mb, 1)}
              />
            ) : (
              <Meter label="VRAM" value="—" hint="Aparece quando o worker processa" />
            )}
            {health.telemetry?.disk ? (
              <Meter
                label="Disco dos jobs"
                value={`${health.telemetry.disk.free_gb.toFixed(1)} GB livres`}
                hint={`de ${health.telemetry.disk.total_gb.toFixed(0)} GB`}
                ratio={1 - health.telemetry.disk.free_gb / Math.max(health.telemetry.disk.total_gb, 1)}
              />
            ) : (
              <Meter label="Disco dos jobs" value="—" />
            )}
            <Meter
              label="Tempo por corte"
              value={health.telemetry?.avg_render_s ? formatDuration(health.telemetry.avg_render_s) : "—"}
              hint={
                health.telemetry?.renders_sampled
                  ? `média dos últimos ${health.telemetry.renders_sampled}`
                  : "Sem cortes medidos ainda"
              }
            />
            <Meter label="Fila" value={`${health.queued_jobs ?? 0} job(s)`} hint="esperando o worker" />
          </div>
        )}
      </CardContent>
    </Card>
  );
}
