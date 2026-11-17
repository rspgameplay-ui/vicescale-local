"use client";

import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { Bot, Eye, Loader2, Plus, Repeat2, Search, Trash2 } from "lucide-react";

type Item = { url: string; title: string; uploader: string | null; views: number | null; thumbnail: string | null; duration: number | null };
type Rule = {
  id?: string;
  query: string;
  platform: "youtube" | "tiktok" | "instagram";
  min_views: number;
  max_per_day: number;
  language: string;
  from_hour: number;
  to_hour: number;
  enabled: boolean;
  last_run?: string | null;
  last_error?: string | null;
  seen_count?: number;
};

const LANGS = [
  { id: "pt-BR", label: "Português (BR)" },
  { id: "en-US", label: "Inglês" },
  { id: "es-ES", label: "Espanhol" },
];
const compact = (n: number | null) => (n == null ? "—" : Intl.NumberFormat("pt-BR", { notation: "compact" }).format(n));

async function worker<T>(path: string, body?: unknown, method = "POST"): Promise<T> {
  const res = await fetch(`/api/worker/${path}`, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? data.error ?? `Erro ${res.status}`);
  return data as T;
}

function today() {
  const n = new Date();
  return `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, "0")}-${String(n.getDate()).padStart(2, "0")}`;
}

export default function RepostPage() {
  const [tab, setTab] = useState<"manual" | "auto">("manual");
  return (
    <div className="mx-auto max-w-6xl space-y-6 p-4 sm:p-6 lg:p-8">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight">
          <Repeat2 className="h-6 w-6 text-pink-500" />
          ViceRepost
        </h1>
        <p className="text-sm text-zinc-500">
          Reposte vídeos em alta com a legenda traduzida e adaptada pela IA local, crédito automático ao autor e
          agendamento no YouTube Shorts.
        </p>
      </div>

      <Card className="border-amber-500/30 bg-amber-500/5">
        <CardContent className="p-3 text-xs text-amber-200/90">
          Todo repost leva o crédito do autor original na descrição. Mesmo assim, repostar sem permissão pode gerar
          denúncia de direitos autorais e derrubar o canal: prefira criadores que autorizam repost ou peça permissão.
        </CardContent>
      </Card>

      <div className="grid w-full max-w-80 grid-cols-2 gap-1 rounded-lg border border-zinc-800 bg-zinc-950 p-1">
        {(
          [
            { id: "manual", label: "Manual", icon: Repeat2 },
            { id: "auto", label: "Automático", icon: Bot },
          ] as const
        ).map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => setTab(t.id)}
            className={cn(
              "flex items-center justify-center gap-2 rounded-md py-1.5 text-sm",
              tab === t.id ? "bg-pink-500/15 text-pink-300" : "text-zinc-500 hover:text-zinc-200"
            )}
          >
            <t.icon className="h-3.5 w-3.5" /> {t.label}
          </button>
        ))}
      </div>

      {tab === "manual" ? <ManualRepost /> : <AutoRepost />}
    </div>
  );
}

function ManualRepost() {
  const [platform, setPlatform] = useState<"youtube" | "tiktok" | "instagram">("youtube");
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<Item[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [language, setLanguage] = useState("pt-BR");
  const [scheduleOn, setScheduleOn] = useState(true);
  const [perDay, setPerDay] = useState(3);
  const [busy, setBusy] = useState<"search" | "run" | null>(null);

  const search = async () => {
    if (!query.trim()) return toast.error("Digite @perfil, #hashtag, termo ou link");
    setBusy("search");
    try {
      const r = await worker<{ items: Item[] }>("scrap/search", { query, platform, limit: 30 });
      setItems(r.items);
      setSelected(new Set());
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Falha na busca");
    } finally {
      setBusy(null);
    }
  };

  const run = async () => {
    setBusy("run");
    try {
      await worker("repost/run", {
        urls: [...selected],
        language,
        credit: true,
        schedule: scheduleOn ? { per_day: perDay, start_date: today(), from_hour: 12, to_hour: 21 } : null,
      });
      toast.success(
        `${selected.size} reposts em preparo: aparecem no Editor (projeto "ViceRepost")${scheduleOn ? " e já entram na agenda" : ""}.`
      );
      setSelected(new Set());
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Falha ao repostar");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-4">
      <Card>
        <CardContent className="flex flex-col gap-3 p-4 sm:flex-row">
          <select
            value={platform}
            onChange={(e) => setPlatform(e.target.value as typeof platform)}
            className="rounded-md border border-zinc-800 bg-zinc-950 px-3 text-sm text-zinc-200"
          >
            <option value="youtube">YouTube</option>
            <option value="tiktok">TikTok</option>
            <option value="instagram">Instagram</option>
          </select>
          <Input placeholder="@perfil, #hashtag, termo ou link" value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => e.key === "Enter" && search()} />
          <Button onClick={search} disabled={busy !== null}>
            {busy === "search" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />} Buscar
          </Button>
        </CardContent>
      </Card>

      {items.length > 0 && (
        <Card className="sticky top-2 z-10">
          <CardContent className="flex flex-wrap items-center gap-3 p-4 text-sm">
            <span className="text-zinc-300">{selected.size} selecionados</span>
            <select value={language} onChange={(e) => setLanguage(e.target.value)} className="rounded-md border border-zinc-800 bg-zinc-950 px-2 py-1.5 text-sm text-zinc-200">
              {LANGS.map((l) => (
                <option key={l.id} value={l.id}>
                  Legenda em {l.label}
                </option>
              ))}
            </select>
            <label className="flex items-center gap-2 text-zinc-400">
              <input type="checkbox" checked={scheduleOn} onChange={(e) => setScheduleOn(e.target.checked)} className="accent-pink-500" />
              Agendar no Shorts,
              <Input type="number" min={1} max={10} value={perDay} onChange={(e) => setPerDay(Number(e.target.value))} className="w-16" />
              por dia (12h–21h)
            </label>
            <Button className="ml-auto" onClick={run} disabled={!selected.size || busy !== null}>
              {busy === "run" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Repeat2 className="h-4 w-4" />} Repostar {selected.size}
            </Button>
          </CardContent>
        </Card>
      )}

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        {items.map((it) => {
          const on = selected.has(it.url);
          return (
            <button
              key={it.url}
              type="button"
              onClick={() =>
                setSelected((s) => {
                  const n = new Set(s);
                  n.has(it.url) ? n.delete(it.url) : n.add(it.url);
                  return n;
                })
              }
              className={cn("overflow-hidden rounded-lg border text-left", on ? "border-pink-500/60 shadow-glow" : "border-zinc-800 hover:border-zinc-700")}
            >
              <div className="relative aspect-[9/12] bg-zinc-900">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                {it.thumbnail && <img src={it.thumbnail} alt="" className="h-full w-full object-cover" referrerPolicy="no-referrer" />}
                {on && <span className="absolute left-1 top-1 rounded bg-pink-500 px-1.5 text-[10px] font-bold text-white">✓</span>}
              </div>
              <div className="space-y-1 p-2">
                <p className="line-clamp-2 text-xs text-zinc-200">{it.title || "(sem título)"}</p>
                <p className="flex items-center gap-1 text-[11px] text-zinc-500">
                  <Eye className="h-3 w-3" /> {compact(it.views)} · {it.uploader}
                </p>
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}

const EMPTY_RULE: Rule = {
  query: "",
  platform: "youtube",
  min_views: 50000,
  max_per_day: 3,
  language: "pt-BR",
  from_hour: 12,
  to_hour: 21,
  enabled: true,
};

function AutoRepost() {
  const [rules, setRules] = useState<Rule[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    worker<{ rules: Rule[] }>("repost/auto", undefined, "GET")
      .then((r) => setRules(r.rules))
      .catch((e) => toast.error(e.message))
      .finally(() => setLoading(false));
  }, []);

  const update = (i: number, patch: Partial<Rule>) => setRules((rs) => rs.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  const save = async () => {
    if (rules.some((r) => !r.query.trim())) return toast.error("Preencha a fonte de todas as regras");
    setSaving(true);
    try {
      await worker(
        "repost/auto",
        rules.map((rule) => {
          // Campos só de leitura (preenchidos pelo worker) não voltam no salvamento.
          const r: Partial<Rule> = { ...rule };
          delete r.last_run;
          delete r.last_error;
          delete r.seen_count;
          return r;
        })
      );
      const r = await worker<{ rules: Rule[] }>("repost/auto", undefined, "GET");
      setRules(r.rules);
      toast.success("Regras salvas. O worker confere as fontes a cada 2 horas.");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Falha ao salvar");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Bot className="h-4 w-4 text-pink-500" /> Repost automático
        </CardTitle>
        <CardDescription>
          A cada 2 horas o worker busca cada fonte, pega os posts novos acima do mínimo de visualizações, traduz a legenda,
          coloca o crédito e agenda no YouTube Shorts no seu ritmo. Nunca reposta o mesmo link duas vezes.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {loading && <p className="text-sm text-zinc-500">Carregando...</p>}
        {!loading && rules.length === 0 && <p className="text-sm text-zinc-500">Nenhuma regra ainda.</p>}
        {rules.map((r, i) => (
          <div key={r.id ?? i} className="grid gap-2 rounded-lg border border-zinc-800 p-3 sm:grid-cols-12 sm:items-center">
            <label className="flex items-center gap-2 text-xs text-zinc-400 sm:col-span-1">
              <input type="checkbox" checked={r.enabled} onChange={(e) => update(i, { enabled: e.target.checked })} className="accent-pink-500" />
              ativa
            </label>
            <select value={r.platform} onChange={(e) => update(i, { platform: e.target.value as Rule["platform"] })} className="rounded-md border border-zinc-800 bg-zinc-950 px-2 py-2 text-sm sm:col-span-2">
              <option value="youtube">YouTube</option>
              <option value="tiktok">TikTok</option>
              <option value="instagram">Instagram</option>
            </select>
            <Input className="sm:col-span-3" placeholder="@perfil, #hashtag ou termo" value={r.query} onChange={(e) => update(i, { query: e.target.value })} />
            <label className="text-xs text-zinc-500 sm:col-span-2">
              mín. views
              <Input type="number" min={0} value={r.min_views} onChange={(e) => update(i, { min_views: Number(e.target.value) })} />
            </label>
            <label className="text-xs text-zinc-500 sm:col-span-1">
              por dia
              <Input type="number" min={1} max={20} value={r.max_per_day} onChange={(e) => update(i, { max_per_day: Number(e.target.value) })} />
            </label>
            <select value={r.language} onChange={(e) => update(i, { language: e.target.value })} className="rounded-md border border-zinc-800 bg-zinc-950 px-2 py-2 text-sm sm:col-span-2">
              {LANGS.map((l) => (
                <option key={l.id} value={l.id}>
                  {l.label}
                </option>
              ))}
            </select>
            <button type="button" className="justify-self-end text-red-400 hover:text-red-300 sm:col-span-1" onClick={() => setRules((rs) => rs.filter((_, j) => j !== i))}>
              <Trash2 className="h-4 w-4" />
            </button>
            {(r.last_run || r.last_error || r.seen_count) && (
              <p className={cn("text-[11px] sm:col-span-12", r.last_error ? "text-red-400" : "text-zinc-600")}>
                {r.last_error ? `Erro: ${r.last_error}` : `Última verificação: ${r.last_run ?? "—"} · ${r.seen_count ?? 0} links já repostados`}
              </p>
            )}
          </div>
        ))}
        <div className="flex gap-2">
          <Button variant="outline" onClick={() => setRules((rs) => [...rs, { ...EMPTY_RULE }])}>
            <Plus className="h-4 w-4" /> Nova regra
          </Button>
          <Button onClick={save} disabled={saving}>
            {saving && <Loader2 className="h-4 w-4 animate-spin" />} Salvar regras
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
