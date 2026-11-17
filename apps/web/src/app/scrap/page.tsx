"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { dispatchJob } from "@/lib/dispatch";
import { B_ROLL_CATEGORIES } from "@/lib/templates";
import { cn } from "@/lib/utils";
import { Download, Eye, HardDriveDownload, Heart, Loader2, Scissors, Search } from "lucide-react";

type Item = {
  url: string;
  title: string;
  platform: string;
  uploader: string | null;
  views: number | null;
  likes: number | null;
  duration: number | null;
  thumbnail: string | null;
  upload_date: string | null;
};

const PLATFORMS = [
  { id: "youtube", label: "YouTube", hint: "Texto (ex: gta 6 trailer), @canal ou link" },
  { id: "tiktok", label: "TikTok", hint: "@perfil, #hashtag ou link" },
  { id: "instagram", label: "Instagram", hint: "@perfil ou link (precisa da conta conectada em Publicações)" },
] as const;

const compact = (n: number | null) =>
  n === null || n === undefined ? "—" : Intl.NumberFormat("pt-BR", { notation: "compact" }).format(n);
const mmss = (s: number | null) => (s ? `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}` : "");

async function worker<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(`/api/worker/${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? data.error ?? `Erro ${res.status}`);
  return data as T;
}

export default function ScrapPage() {
  const router = useRouter();
  const [platform, setPlatform] = useState<(typeof PLATFORMS)[number]["id"]>("youtube");
  const [query, setQuery] = useState("");
  const [limit, setLimit] = useState(30);
  const [items, setItems] = useState<Item[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [category, setCategory] = useState<string>("GTA 6");
  const [busy, setBusy] = useState<"search" | "broll" | "clip" | "pc" | null>(null);

  const search = async () => {
    if (!query.trim()) return toast.error("Digite uma busca, @perfil ou link");
    setBusy("search");
    setSelected(new Set());
    try {
      const { items } = await worker<{ items: Item[] }>("scrap/search", { query, platform, limit });
      setItems(items);
      if (!items.length) toast.info("Nada encontrado para essa busca");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Falha na busca");
    } finally {
      setBusy(null);
    }
  };

  const chosen = items.filter((i) => selected.has(i.url));

  const toBroll = async () => {
    setBusy("broll");
    try {
      await worker("scrap/import", { urls: chosen.map((i) => i.url), category });
      toast.success(`${chosen.length} vídeos indo para a Biblioteca de B-Roll (${category}). Aparecem lá em alguns minutos.`);
      setSelected(new Set());
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Falha ao importar");
    } finally {
      setBusy(null);
    }
  };

  const toPc = async () => {
    setBusy("pc");
    try {
      await worker("scrap/download", { urls: chosen.map((i) => i.url) });
      toast.success(`Baixando ${chosen.length} vídeos para C:\\ViceScale\\downloads (pasta com a data de hoje).`);
      setSelected(new Set());
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Falha ao baixar");
    } finally {
      setBusy(null);
    }
  };

  const toClipper = async () => {
    setBusy("clip");
    try {
      let last = "";
      for (const it of chosen) {
        const r = await dispatchJob({ job_type: "auto_clipper", source_url: it.url, project_name: it.title, max_clips: 3, clip_mode: "short" });
        last = r.project_id;
      }
      toast.success(`${chosen.length} vídeos enviados ao Auto-Clipper (3 cortes cada).`);
      if (chosen.length === 1 && last) router.push(`/editor?project=${last}`);
      setSelected(new Set());
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Falha ao enviar");
    } finally {
      setBusy(null);
    }
  };

  const hint = PLATFORMS.find((p) => p.id === platform)?.hint;

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-4 sm:p-6 lg:p-8">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight">
          <Search className="h-6 w-6 text-pink-500" />
          ViceScrap
        </h1>
        <p className="text-sm text-zinc-500">
          Encontre os vídeos em alta de uma busca, perfil ou hashtag (ordenados por visualizações) e mande para a
          Biblioteca de B-Roll ou para o Auto-Clipper em volume.
        </p>
      </div>

      <Card className="border-amber-500/30 bg-amber-500/5">
        <CardContent className="p-3 text-xs text-amber-200/90">
          Use para pesquisa de tendências, gameplay de fundo (B-Roll) e conteúdo próprio ou licenciado. Repostar vídeos de
          outros criadores sem permissão viola direitos autorais e as regras das redes, e costuma derrubar a conta.
        </CardContent>
      </Card>

      <Card>
        <CardContent className="flex flex-col gap-3 p-4 sm:flex-row sm:items-end">
          <div className="grid grid-cols-3 gap-1 rounded-lg border border-zinc-800 bg-zinc-950 p-1 sm:w-80">
            {PLATFORMS.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => setPlatform(p.id)}
                className={cn(
                  "rounded-md py-1.5 text-sm",
                  platform === p.id ? "bg-pink-500/15 text-pink-300" : "text-zinc-500 hover:text-zinc-200"
                )}
              >
                {p.label}
              </button>
            ))}
          </div>
          <div className="flex-1 space-y-1">
            <Input
              placeholder={hint}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && search()}
            />
          </div>
          <Input type="number" min={5} max={60} value={limit} onChange={(e) => setLimit(Number(e.target.value))} className="w-20" title="Quantidade" />
          <Button onClick={search} disabled={busy !== null}>
            {busy === "search" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
            Buscar
          </Button>
        </CardContent>
      </Card>

      {items.length > 0 && (
        <Card className="sticky top-2 z-10">
          <CardHeader className="pb-3">
            <CardTitle className="text-base">
              {selected.size} de {items.length} selecionados
            </CardTitle>
            <CardDescription>
              <button type="button" className="text-pink-400 hover:underline" onClick={() => setSelected(new Set(items.map((i) => i.url)))}>
                selecionar todos
              </button>
              {" · "}
              <button type="button" className="hover:underline" onClick={() => setSelected(new Set())}>
                limpar
              </button>
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center gap-2">
            <Select value={category} onValueChange={setCategory}>
              <SelectTrigger className="w-44">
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
            <Button variant="outline" onClick={toBroll} disabled={!selected.size || busy !== null}>
              {busy === "broll" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
              Baixar para B-Roll
            </Button>
            <Button variant="outline" onClick={toPc} disabled={!selected.size || busy !== null}>
              {busy === "pc" ? <Loader2 className="h-4 w-4 animate-spin" /> : <HardDriveDownload className="h-4 w-4" />}
              Baixar para o PC
            </Button>
            <Button onClick={toClipper} disabled={!selected.size || busy !== null}>
              {busy === "clip" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Scissors className="h-4 w-4" />}
              Gerar cortes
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
              className={cn(
                "overflow-hidden rounded-lg border text-left transition-all",
                on ? "border-pink-500/60 shadow-glow" : "border-zinc-800 hover:border-zinc-700"
              )}
            >
              <div className="relative aspect-[9/12] bg-zinc-900">
                {it.thumbnail && (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img src={it.thumbnail} alt="" className="h-full w-full object-cover" referrerPolicy="no-referrer" />
                )}
                {it.duration ? (
                  <span className="absolute bottom-1 right-1 rounded bg-black/70 px-1 text-[10px] text-white">{mmss(it.duration)}</span>
                ) : null}
                {on && <span className="absolute left-1 top-1 rounded bg-pink-500 px-1.5 text-[10px] font-bold text-white">✓</span>}
              </div>
              <div className="space-y-1 p-2">
                <p className="line-clamp-2 text-xs text-zinc-200">{it.title || "(sem título)"}</p>
                <p className="flex items-center gap-2 text-[11px] text-zinc-500">
                  <Eye className="h-3 w-3" /> {compact(it.views)}
                  {it.likes !== null && (
                    <>
                      <Heart className="h-3 w-3" /> {compact(it.likes)}
                    </>
                  )}
                </p>
                {it.uploader && <p className="truncate text-[11px] text-zinc-600">{it.uploader}</p>}
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}
