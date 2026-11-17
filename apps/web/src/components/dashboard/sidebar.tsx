"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { CalendarClock, Clapperboard, Film, GraduationCap, LayoutGrid, LayoutTemplate, Menu, Repeat2, Scissors, Search, Sparkles, X } from "lucide-react";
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
  const [queued, setQueued] = useState(0);
  // Em telas pequenas o menu vira uma gaveta, aberta pelo botão da barra superior.
  const [open, setOpen] = useState(false);

  useEffect(() => setOpen(false), [pathname]);

  const activeJobs = clips.filter((c) => c.status !== "completed" && c.status !== "failed").length;

  useEffect(() => {
    const check = () =>
      fetch("/api/health", { cache: "no-store" })
        .then((r) => r.json())
        .then((h) => {
          setWorkerUp(!!h.media_worker && !!h.ollama);
          setQueued(Number(h.queued_jobs) || 0);
        })
        .catch(() => setWorkerUp(false));
    check();
    const id = setInterval(check, 20000);
    return () => clearInterval(id);
  }, []);

  return (
    <>
    <header className="sticky top-0 z-30 flex h-14 flex-shrink-0 items-center justify-between border-b border-zinc-800 bg-zinc-950/90 px-4 backdrop-blur lg:hidden">
      <Link href="/" className="flex items-center gap-2">
        <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-pink-500 to-rose-600 text-sm font-black text-white shadow-glow">
          V
        </div>
        <span className="text-lg font-bold tracking-tight">
          Vice<span className="text-pink-500">Scale</span>
        </span>
      </Link>
      <div className="flex items-center gap-3">
        {activeJobs > 0 && (
          <span className="rounded-full bg-pink-500 px-2 py-0.5 text-[11px] font-bold text-white">{activeJobs} em produção</span>
        )}
        <button
          type="button"
          onClick={() => setOpen(true)}
          aria-label="Abrir menu"
          aria-expanded={open}
          className="rounded-lg border border-zinc-800 p-2 text-zinc-300 hover:bg-zinc-900"
        >
          <Menu className="h-5 w-5" />
        </button>
      </div>
    </header>
    {open && (
      <button
        type="button"
        aria-label="Fechar menu"
        onClick={() => setOpen(false)}
        className="fixed inset-0 z-40 bg-black/70 backdrop-blur-sm lg:hidden"
      />
    )}
    <aside
      className={cn(
        "fixed inset-y-0 left-0 z-50 flex h-dvh w-64 flex-shrink-0 flex-col overflow-y-auto border-r border-zinc-800 bg-zinc-950 p-4 transition-transform duration-200",
        "lg:sticky lg:top-0 lg:z-auto lg:h-screen lg:w-60 lg:translate-x-0 lg:bg-zinc-950/80",
        open ? "translate-x-0" : "-translate-x-full"
      )}
    >
      <button
        type="button"
        onClick={() => setOpen(false)}
        aria-label="Fechar menu"
        className="absolute right-3 top-4 rounded-lg p-1.5 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100 lg:hidden"
      >
        <X className="h-5 w-5" />
      </button>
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
          {queued > 0 && ` · ${queued} na fila`}
        </p>
      </div>
    </aside>
    </>
  );
}
