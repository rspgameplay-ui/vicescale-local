"use client";

import { useEffect, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";

type HealthResponse = {
  ollama: boolean;
  media_worker: boolean;
  ffmpeg: boolean;
  supabase: boolean;
};

const SERVICES: { key: keyof HealthResponse; label: string }[] = [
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
      </CardContent>
    </Card>
  );
}
