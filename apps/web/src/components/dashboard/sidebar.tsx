"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { CalendarClock, Clapperboard, Film, GraduationCap, LayoutGrid, LayoutTemplate, Repeat2, Scissors, Search, Sparkles } from "lucide-react";
import { useRealtimeClips } from "@/hooks/use-realtime-clips";
import { cn } from "@/lib/utils";

const NAV_ITEMS = [
  { href: "/", label: "Dashboard", icon: LayoutGrid },
  { href: "/templates", label: "Templates Virais", icon: LayoutTemplate },
  { href: "/studio/auto-clipper", label: "Auto-Clipper", icon: Scissors },
  { href: "/studio/faceless", label: "Faceless & Voz", icon: Sparkles },
  { href: "/editor", label: "Editor de Cortes", icon: Clapperboard },
  { href: "/scrap", label: "ViceScrap", icon: Search },
  { href: "/repost", label: "ViceRepost", icon: Repeat2 },
  { href: "/library", label: "Biblioteca B-Roll", icon: Film },
  { href: "/publicacoes", label: "Publicações", icon: CalendarClock },
  { href: "/academy", label: "Academy", icon: GraduationCap },
];

export function Sidebar() {
  const pathname = usePathname();
  const { clips } = useRealtimeClips();
  const [workerUp, setWorkerUp] = useState<boolean | null>(null);

  const activeJobs = clips.filter((c) => c.status !== "completed" && c.status !== "failed").length;

  useEffect(() => {
    const check = () =>
      fetch("/api/health", { cache: "no-store" })
        .then((r) => r.json())
        .then((h) => setWorkerUp(!!h.media_worker && !!h.ollama))
        .catch(() => setWorkerUp(false));
    check();
    const id = setInterval(check, 20000);
    return () => clearInterval(id);
  }, []);

  return (
    <aside className="sticky top-0 flex h-screen w-60 flex-shrink-0 flex-col border-r border-zinc-800 bg-zinc-950/80 p-4">
      <Link href="/" className="mb-8 flex items-center gap-2 px-2">
        <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-pink-500 to-rose-600 text-sm font-black text-white shadow-glow">
          V
        </div>
        <span className="text-lg font-bold tracking-tight">
          Vice<span className="text-pink-500">Scale</span>
        </span>
      </Link>

      <nav className="flex flex-1 flex-col gap-1">
        {NAV_ITEMS.map((item) => {
          const active = item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
          const Icon = item.icon;
          return (
            <Link
              key={item.href}
              href={item.href}
              className={cn(
                "flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-colors",
                active ? "bg-pink-500/10 text-pink-400 glow-border" : "text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100"
              )}
            >
              <Icon className="h-4 w-4" />
              <span className="flex-1">{item.label}</span>
              {item.href === "/editor" && activeJobs > 0 && (
                <span className="rounded-full bg-pink-500 px-1.5 text-[10px] font-bold text-white">{activeJobs}</span>
              )}
            </Link>
          );
        })}
      </nav>

      <div className="rounded-lg border border-zinc-800 bg-zinc-900/40 p-3 text-xs">
        <div className="flex items-center gap-2">
          <span
            className={cn(
              "h-2 w-2 rounded-full",
              workerUp === null ? "animate-pulse bg-zinc-600" : workerUp ? "bg-emerald-400" : "bg-red-500"
            )}
          />
          <span className="text-zinc-300">
            {workerUp === null ? "Verificando worker..." : workerUp ? "Worker local online" : "Worker offline"}
          </span>
        </div>
        <p className="mt-1 text-zinc-500">
          {activeJobs > 0 ? `${activeJobs} clip(s) em produção` : "Nenhum job rodando"}
        </p>
      </div>
    </aside>
  );
}
