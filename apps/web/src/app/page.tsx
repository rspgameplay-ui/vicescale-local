"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowRight, CheckCircle2, Circle, Film, Languages, Scissors, Sparkles } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { ServiceStatus } from "@/components/dashboard/service-status";
import { ClipCard } from "@/components/dashboard/clip-card";
import { useRealtimeClips } from "@/hooks/use-realtime-clips";
import { createClient } from "@/lib/supabase/client";

const SHORTCUTS = [
  {
    href: "/studio/auto-clipper",
    icon: Scissors,
    title: "Auto-Clipper",
    description: "1 vídeo longo vira até 8 shorts virais com IA.",
  },
  {
    href: "/studio/faceless",
    icon: Sparkles,
    title: "Faceless & Voz",
    description: "Roteiro + narração + gameplay, do zero.",
  },
  {
    href: "/studio/auto-clipper?mode=dubbing",
    icon: Languages,
    title: "Dublagem PT-BR",
    description: "Traduz e dubla qualquer vídeo mantendo a voz.",
  },
];

type Health = { ollama: boolean; media_worker: boolean; supabase: boolean };

function Step({ done, title, children }: { done: boolean; title: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-3">
      {done ? (
        <CheckCircle2 className="mt-0.5 h-5 w-5 flex-shrink-0 text-emerald-400" />
      ) : (
        <Circle className="mt-0.5 h-5 w-5 flex-shrink-0 text-zinc-600" />
      )}
      <div>
        <p className={`text-sm font-medium ${done ? "text-zinc-500 line-through" : "text-zinc-100"}`}>{title}</p>
        {!done && <div className="text-xs text-zinc-500">{children}</div>}
      </div>
    </div>
  );
}

export default function HomePage() {
  const { clips, loading } = useRealtimeClips();
  const [brollCount, setBrollCount] = useState<number | null>(null);
  const [health, setHealth] = useState<Health | null>(null);

  useEffect(() => {
    createClient()
      .from("b_roll_library")
      .select("id", { count: "exact", head: true })
      .then(({ count }) => setBrollCount(count ?? 0));
    fetch("/api/health", { cache: "no-store" })
      .then((r) => r.json())
      .then(setHealth)
      .catch(() => setHealth({ ollama: false, media_worker: false, supabase: false }));
  }, []);

  const completed = clips.filter((c) => c.status === "completed").length;
  const failed = clips.filter((c) => c.status === "failed").length;
  const active = clips.length - completed - failed;
  const servicesOk = !!health && health.ollama && health.media_worker && health.supabase;
  const onboardingDone = servicesOk && (brollCount ?? 0) > 0 && completed > 0;

  const stats = [
    { label: "Clips prontos", value: completed, color: "text-emerald-400" },
    { label: "Em produção", value: active, color: "text-pink-400" },
    { label: "Com falha", value: failed, color: "text-red-400" },
    { label: "Vídeos de B-Roll", value: brollCount ?? "—", color: "text-zinc-100" },
  ];

  return (
    <div className="mx-auto max-w-7xl space-y-6 p-4 sm:p-6 lg:p-8">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Dashboard</h1>
        <p className="text-sm text-zinc-500">Sua fábrica local de vídeos virais de GTA 6.</p>
      </div>

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        {stats.map((s) => (
          <Card key={s.label}>
            <CardContent className="p-5">
              <p className={`text-3xl font-bold ${s.color}`}>{loading ? "—" : s.value}</p>
              <p className="text-xs text-zinc-500">{s.label}</p>
            </CardContent>
          </Card>
        ))}
      </div>

      {!onboardingDone && health && brollCount !== null && (
        <Card className="border-pink-500/30">
          <CardHeader>
            <CardTitle>Primeiros passos</CardTitle>
            <CardDescription>Complete para gerar seu primeiro short.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <Step done={servicesOk} title="Serviços locais no ar">
              Rode <code className="text-pink-300">docker compose up -d</code> e confira o painel de status abaixo. O
              ngrok precisa estar ativo apontando para a porta 8000.
            </Step>
            <Step done={(brollCount ?? 0) > 0} title="Adicionar gameplays na Biblioteca">
              Necessário para Split-Screen e Faceless.{" "}
              <Link href="/library" className="text-pink-400 hover:underline">
                Abrir Biblioteca →
              </Link>
            </Step>
            <Step done={completed > 0} title="Gerar o primeiro clip">
              Cole um vídeo de 2+ minutos no{" "}
              <Link href="/studio/auto-clipper" className="text-pink-400 hover:underline">
                Auto-Clipper →
              </Link>
            </Step>
          </CardContent>
        </Card>
      )}

      <ServiceStatus />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {SHORTCUTS.map((shortcut) => {
          const Icon = shortcut.icon;
          return (
            <Link key={shortcut.href} href={shortcut.href}>
              <Card className="group h-full transition-all hover:border-pink-500/50 hover:shadow-glow">
                <CardHeader>
                  <div className="mb-2 flex h-10 w-10 items-center justify-center rounded-lg bg-gradient-to-br from-pink-500 to-rose-600">
                    <Icon className="h-5 w-5 text-white" />
                  </div>
                  <CardTitle className="flex items-center justify-between">
                    {shortcut.title}
                    <ArrowRight className="h-4 w-4 text-zinc-600 transition-transform group-hover:translate-x-1 group-hover:text-pink-400" />
                  </CardTitle>
                  <CardDescription>{shortcut.description}</CardDescription>
                </CardHeader>
              </Card>
            </Link>
          );
        })}
        <Link href="/library">
          <Card className="group h-full transition-all hover:border-pink-500/50 hover:shadow-glow">
            <CardHeader>
              <div className="mb-2 flex h-10 w-10 items-center justify-center rounded-lg bg-zinc-800">
                <Film className="h-5 w-5 text-pink-400" />
              </div>
              <CardTitle className="flex items-center justify-between">
                Biblioteca
                <ArrowRight className="h-4 w-4 text-zinc-600 transition-transform group-hover:translate-x-1 group-hover:text-pink-400" />
              </CardTitle>
              <CardDescription>Gameplays de GTA 6, Minecraft e satisfying.</CardDescription>
            </CardHeader>
          </Card>
        </Link>
      </div>

      <div>
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-lg font-semibold">Clips recentes</h2>
          <Link href="/editor" className="text-sm text-pink-400 hover:underline">
            Abrir Editor
          </Link>
        </div>

        {loading ? (
          <p className="text-sm text-zinc-500">Carregando clips...</p>
        ) : clips.length === 0 ? (
          <Card>
            <CardContent className="py-10 text-center text-sm text-zinc-500">
              Nenhum clip ainda. Comece pelo Auto-Clipper.
            </CardContent>
          </Card>
        ) : (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {clips.slice(0, 6).map((clip) => (
              <Link key={clip.id} href={`/editor?project=${clip.project_id}`}>
                <ClipCard clip={clip} />
              </Link>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
