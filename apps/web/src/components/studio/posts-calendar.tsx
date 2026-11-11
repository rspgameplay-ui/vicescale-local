"use client";

import { useMemo, useState } from "react";
import { Card, CardContent } from "@/components/ui/card";
import { cn } from "@/lib/utils";
import type { PublishStatus } from "@/types/database";
import { ChevronLeft, ChevronRight } from "lucide-react";

export type CalendarPost = {
  id: string;
  status: PublishStatus;
  scheduled_for: string | null;
  platform: string;
  viral_clips: { title: string | null } | null;
};

const DOT: Record<PublishStatus, string> = {
  pending: "bg-amber-400",
  publishing: "bg-sky-400",
  published: "bg-emerald-400",
  failed: "bg-red-500",
};
const WEEK = ["dom", "seg", "ter", "qua", "qui", "sex", "sáb"];
const key = (d: Date) => `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;

/** Visão de calendário das publicações: quantos posts por dia e o status de cada um. */
export function PostsCalendar({ posts }: { posts: CalendarPost[] }) {
  const [month, setMonth] = useState(() => {
    const n = new Date();
    return new Date(n.getFullYear(), n.getMonth(), 1);
  });
  const [selected, setSelected] = useState<string | null>(key(new Date()));

  const byDay = useMemo(() => {
    const m = new Map<string, CalendarPost[]>();
    for (const p of posts) {
      if (!p.scheduled_for) continue;
      const k = key(new Date(p.scheduled_for));
      m.set(k, [...(m.get(k) ?? []), p]);
    }
    for (const list of m.values()) list.sort((a, b) => (a.scheduled_for ?? "").localeCompare(b.scheduled_for ?? ""));
    return m;
  }, [posts]);

  const days = useMemo(() => {
    const first = new Date(month);
    const start = new Date(first);
    start.setDate(1 - first.getDay());
    return Array.from({ length: 42 }, (_, i) => {
      const d = new Date(start);
      d.setDate(start.getDate() + i);
      return d;
    });
  }, [month]);

  const today = key(new Date());
  const dayPosts = selected ? byDay.get(selected) ?? [] : [];

  return (
    <Card>
      <CardContent className="space-y-3 p-4">
        <div className="flex items-center justify-between">
          <button type="button" className="rounded p-1 text-zinc-400 hover:bg-zinc-800" onClick={() => setMonth((m) => new Date(m.getFullYear(), m.getMonth() - 1, 1))}>
            <ChevronLeft className="h-4 w-4" />
          </button>
          <p className="text-sm font-semibold capitalize text-zinc-100">
            {month.toLocaleDateString("pt-BR", { month: "long", year: "numeric" })}
          </p>
          <button type="button" className="rounded p-1 text-zinc-400 hover:bg-zinc-800" onClick={() => setMonth((m) => new Date(m.getFullYear(), m.getMonth() + 1, 1))}>
            <ChevronRight className="h-4 w-4" />
          </button>
        </div>

        <div className="grid grid-cols-7 gap-1 text-center text-[10px] uppercase text-zinc-600">
          {WEEK.map((w) => (
            <span key={w}>{w}</span>
          ))}
        </div>
        <div className="grid grid-cols-7 gap-1">
          {days.map((d) => {
            const k = key(d);
            const list = byDay.get(k) ?? [];
            const inMonth = d.getMonth() === month.getMonth();
            return (
              <button
                key={k}
                type="button"
                onClick={() => setSelected(k)}
                className={cn(
                  "flex h-16 flex-col items-start rounded-md border p-1 text-left transition-colors",
                  inMonth ? "border-zinc-800 bg-zinc-950/60" : "border-transparent opacity-40",
                  selected === k && "border-pink-500/60 bg-pink-500/10",
                  k === today && "ring-1 ring-pink-500/50"
                )}
              >
                <span className="text-[11px] text-zinc-400">{d.getDate()}</span>
                {list.length > 0 && (
                  <div className="mt-auto flex flex-wrap items-center gap-0.5">
                    {list.slice(0, 6).map((p) => (
                      <span key={p.id} className={cn("h-1.5 w-1.5 rounded-full", DOT[p.status])} />
                    ))}
                    <span className="ml-0.5 text-[10px] text-zinc-500">{list.length}</span>
                  </div>
                )}
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap gap-3 text-[10px] text-zinc-500">
          {(Object.keys(DOT) as PublishStatus[]).map((s) => (
            <span key={s} className="flex items-center gap-1">
              <span className={cn("h-1.5 w-1.5 rounded-full", DOT[s])} />
              {{ pending: "agendado", publishing: "publicando", published: "publicado", failed: "falhou" }[s]}
            </span>
          ))}
        </div>

        {selected && (
          <div className="space-y-1 border-t border-zinc-800 pt-3">
            {dayPosts.length === 0 ? (
              <p className="text-xs text-zinc-500">Nenhum post neste dia.</p>
            ) : (
              dayPosts.map((p) => (
                <p key={p.id} className="flex items-center gap-2 text-xs text-zinc-300">
                  <span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", DOT[p.status])} />
                  <span className="font-mono text-zinc-500">
                    {p.scheduled_for ? new Date(p.scheduled_for).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }) : "--:--"}
                  </span>
                  <span className="truncate">{p.viral_clips?.title ?? "Clip"}</span>
                </p>
              ))
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
