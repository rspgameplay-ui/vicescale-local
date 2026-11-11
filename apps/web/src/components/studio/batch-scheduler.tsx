"use client";

import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { createClient } from "@/lib/supabase/client";
import { cn } from "@/lib/utils";
import type { PublishPlatform } from "@/types/database";
import { CalendarRange, Loader2 } from "lucide-react";
import { accountField, useAccounts } from "@/hooks/use-accounts";

export const PLATFORM_OPTIONS: { id: PublishPlatform; label: string }[] = [
  // TikTok desativado por enquanto: o login automatizado é bloqueado pelo TikTok.
  { id: "youtube_shorts", label: "YouTube Shorts" },
];

type ClipRow = {
  id: string;
  title: string | null;
  description: string | null;
  hook_text: string | null;
  project_id: string;
  created_at: string;
  projects: { name: string } | null;
};

const PLATFORM_STAGGER_MIN = 4; // redes do mesmo clip saem com 4 min de diferença
const JITTER_MIN = 7; // horários "humanos": +-7 min aleatórios

/** Calcula os horários: N posts por dia, espaçados igualmente dentro da
 * janela [inicio, fim], a partir da data escolhida, pulando horários passados. */
export function buildSlots(count: number, perDay: number, startDate: string, fromHour: number, toHour: number): Date[] {
  const slots: Date[] = [];
  const [y, m, d] = startDate.split("-").map(Number);
  const span = Math.max(toHour - fromHour, 1);
  const now = Date.now() + 2 * 60000;
  for (let day = 0; slots.length < count && day < 366; day++) {
    for (let k = 0; k < perDay && slots.length < count; k++) {
      const hour = fromHour + (span * (k + 0.5)) / perDay;
      const jitter = (Math.random() * 2 - 1) * JITTER_MIN;
      const t = new Date(y, m - 1, d + day, 0, 0, 0, 0);
      t.setMinutes(Math.round(hour * 60 + jitter));
      if (t.getTime() > now) slots.push(t);
    }
  }
  return slots;
}

function today(): string {
  const n = new Date();
  return `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, "0")}-${String(n.getDate()).padStart(2, "0")}`;
}

/** Agendamento em lote: escolhe clips prontos + redes + ritmo, e a plataforma
 * distribui os posts sozinha (ex: 3 por dia entre 12h e 21h). */
export function BatchScheduler() {
  const [clips, setClips] = useState<ClipRow[]>([]);
  const [scheduledIds, setScheduledIds] = useState<Set<string>>(new Set());
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [platforms, setPlatforms] = useState<PublishPlatform[]>(["youtube_shorts"]);
  const [perDay, setPerDay] = useState(3);
  const [fromHour, setFromHour] = useState(12);
  const [toHour, setToHour] = useState(21);
  const [startDate, setStartDate] = useState(today());
  const [onlyNew, setOnlyNew] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const accounts = useAccounts();
  const [account, setAccount] = useState("principal");

  useEffect(() => {
    const supabase = createClient();
    (async () => {
      const [{ data: c }, { data: p }] = await Promise.all([
        supabase
          .from("viral_clips")
          .select("id, title, description, hook_text, project_id, created_at, projects(name)")
          .eq("status", "completed")
          .order("created_at", { ascending: false })
          .limit(300),
        supabase.from("scheduled_posts").select("clip_id"),
      ]);
      setClips((c as unknown as ClipRow[]) ?? []);
      setScheduledIds(new Set((p ?? []).map((r: { clip_id: string }) => r.clip_id)));
    })();
  }, []);

  const visible = useMemo(() => clips.filter((c) => !onlyNew || !scheduledIds.has(c.id)), [clips, scheduledIds, onlyNew]);
  const preview = useMemo(
    () => buildSlots(selected.size, perDay, startDate, fromHour, toHour),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [selected.size, perDay, startDate, fromHour, toHour]
  );

  const toggleClip = (id: string) =>
    setSelected((s) => {
      const n = new Set(s);
      n.has(id) ? n.delete(id) : n.add(id);
      return n;
    });

  const submit = async () => {
    if (!selected.size || !platforms.length) {
      toast.error("Escolha pelo menos um clip e uma rede");
      return;
    }
    if (toHour <= fromHour) {
      toast.error("O horário final precisa ser depois do inicial");
      return;
    }
    setSubmitting(true);
    try {
      const chosen = visible.filter((c) => selected.has(c.id));
      const slots = buildSlots(chosen.length, perDay, startDate, fromHour, toHour);
      const rows = chosen.flatMap((clip, i) =>
        platforms.map((platform, j) => ({
          clip_id: clip.id,
          platform,
          // A descrição gerada pela IA já traz resumo + CTA + hashtags.
          caption: clip.description || clip.hook_text || clip.title || "",
          hashtags: [] as string[],
          scheduled_for: new Date(slots[i].getTime() + j * PLATFORM_STAGGER_MIN * 60000).toISOString(),
          status: "pending",
          ...accountField(account),
        }))
      );
      const { error } = await createClient().from("scheduled_posts").insert(rows);
      if (error) throw error;
      const last = slots[chosen.length - 1];
      toast.success(`${rows.length} posts agendados até ${last.toLocaleDateString("pt-BR")}`);
      setScheduledIds((s) => new Set([...s, ...chosen.map((c) => c.id)]));
      setSelected(new Set());
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erro ao agendar");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <CalendarRange className="h-4 w-4 text-pink-500" />
          Agendamento automático em lote
        </CardTitle>
        <CardDescription>
          Escolha os clips e o ritmo: a plataforma espaça os posts sozinha, com horários levemente variados para parecer
          natural.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="space-y-2">
            <p className="text-xs font-medium text-zinc-400">Redes</p>
            <div className="flex flex-wrap gap-2">
              {PLATFORM_OPTIONS.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() =>
                    setPlatforms((cur) => (cur.includes(p.id) ? cur.filter((x) => x !== p.id) : [...cur, p.id]))
                  }
                  className={cn(
                    "rounded-md border px-2.5 py-1 text-xs",
                    platforms.includes(p.id) ? "border-pink-500/50 bg-pink-500/15 text-pink-200" : "border-zinc-800 text-zinc-400"
                  )}
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>
          {accounts.length > 1 && (
            <div className="space-y-2">
              <p className="text-xs font-medium text-zinc-400">Conta</p>
              <select value={account} onChange={(e) => setAccount(e.target.value)} className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-2 py-2 text-sm text-zinc-200">
                {accounts.map((a) => (
                  <option key={a} value={a}>
                    {a}
                  </option>
                ))}
              </select>
            </div>
          )}
          <div className="space-y-2">
            <p className="text-xs font-medium text-zinc-400">Posts por dia: {perDay}</p>
            <input type="range" min={1} max={10} value={perDay} onChange={(e) => setPerDay(Number(e.target.value))} className="w-full accent-pink-500" />
          </div>
          <div className="space-y-2">
            <p className="text-xs font-medium text-zinc-400">Começar em</p>
            <Input type="date" value={startDate} min={today()} onChange={(e) => setStartDate(e.target.value)} />
          </div>
          <div className="space-y-2">
            <p className="text-xs font-medium text-zinc-400">Janela de horário</p>
            <div className="flex items-center gap-2 text-sm text-zinc-400">
              <Input type="number" min={0} max={23} value={fromHour} onChange={(e) => setFromHour(Number(e.target.value))} className="w-20" />
              h até
              <Input type="number" min={1} max={24} value={toHour} onChange={(e) => setToHour(Number(e.target.value))} className="w-20" />
              h
            </div>
          </div>
        </div>

        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <p className="text-xs font-medium text-zinc-400">
              Clips prontos ({selected.size} de {visible.length} selecionados)
            </p>
            <div className="flex items-center gap-3 text-xs">
              <label className="flex items-center gap-1 text-zinc-500">
                <input type="checkbox" checked={onlyNew} onChange={(e) => setOnlyNew(e.target.checked)} className="accent-pink-500" />
                só não agendados
              </label>
              <button type="button" className="text-pink-400 hover:underline" onClick={() => setSelected(new Set(visible.map((c) => c.id)))}>
                selecionar todos
              </button>
              <button type="button" className="text-zinc-500 hover:underline" onClick={() => setSelected(new Set())}>
                limpar
              </button>
            </div>
          </div>
          <div className="max-h-64 space-y-1 overflow-y-auto rounded-lg border border-zinc-800 p-2 scrollbar-thin">
            {visible.length === 0 && <p className="p-3 text-center text-xs text-zinc-500">Nenhum clip pronto para agendar.</p>}
            {visible.map((c) => (
              <label key={c.id} className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-zinc-900">
                <input type="checkbox" checked={selected.has(c.id)} onChange={() => toggleClip(c.id)} className="accent-pink-500" />
                <span className="truncate text-zinc-200">{c.title ?? "Sem título"}</span>
                <span className="ml-auto shrink-0 truncate text-xs text-zinc-600">{c.projects?.name}</span>
              </label>
            ))}
          </div>
        </div>

        {preview.length > 0 && (
          <p className="text-xs text-zinc-500">
            Primeiro post: <span className="text-zinc-300">{preview[0].toLocaleString("pt-BR")}</span> · último:{" "}
            <span className="text-zinc-300">{preview[preview.length - 1].toLocaleString("pt-BR")}</span>
          </p>
        )}

        <Button className="w-full" onClick={submit} disabled={submitting || !selected.size}>
          {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <CalendarRange className="h-4 w-4" />}
          Agendar {selected.size * platforms.length} posts
        </Button>
      </CardContent>
    </Card>
  );
}
