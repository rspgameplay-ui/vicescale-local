"use client";

import { useState } from "react";
import { toast } from "sonner";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Loader2, PackagePlus } from "lucide-react";

const DEFAULT_QUERIES = [
  "GTA 6 gameplay",
  "GTA 6 trailer 4k",
  "GTA 6 Vice City",
  "GTA 6 cars",
  "GTA 6 beach",
  "GTA 6 night city",
  "GTA 6 police chase",
  "GTA 6 map",
  "GTA 6 Lucia Jason",
  "GTA 6 nature",
].join("\n");

/** Pack de vídeos de GTA 6: monta a Biblioteca de B-Roll em volume a partir de
 * buscas, guardando os vídeos no PC (C:\ViceScale\broll_pack). */
export function PackBuilder({ onQueued }: { onQueued?: () => void }) {
  const [queries, setQueries] = useState(DEFAULT_QUERIES);
  const [perQuery, setPerQuery] = useState(6);
  const [busy, setBusy] = useState(false);
  const list = queries.split("\n").map((q) => q.trim()).filter(Boolean);
  const total = list.length * perQuery;

  const build = async () => {
    setBusy(true);
    try {
      const res = await fetch("/api/worker/library/pack", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ queries: list, per_query: perQuery, category: "GTA 6" }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail ?? data.error ?? `Erro ${res.status}`);
      toast.success(`Montando o pack com até ${total} vídeos. Eles vão aparecendo aqui conforme baixam (pode levar um bom tempo).`);
      onQueued?.();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Falha ao montar o pack");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <PackagePlus className="h-4 w-4 text-pink-500" /> Pack de vídeos de GTA 6
        </CardTitle>
        <CardDescription>
          Baixa os vídeos mais vistos de cada busca, converte em B-Roll (sem áudio, 720p, até 90s) e guarda no seu PC em{" "}
          <code>C:\ViceScale\broll_pack</code> (fora do Supabase, que no plano grátis tem só 1 GB). O crédito do autor fica
          no título de cada vídeo.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <textarea
          value={queries}
          onChange={(e) => setQueries(e.target.value)}
          rows={5}
          className="w-full rounded-md border border-zinc-800 bg-zinc-950 p-2 font-mono text-xs text-zinc-200"
        />
        <div className="flex flex-wrap items-center gap-3 text-sm text-zinc-400">
          <span>Vídeos por busca</span>
          <Input type="number" min={1} max={150} value={perQuery} onChange={(e) => setPerQuery(Number(e.target.value))} className="w-20" />
          <span className="text-xs text-zinc-500">
            = até {total} vídeos · ~{Math.round((total * 18) / 1024)} GB no PC
          </span>
          <Button className="ml-auto" onClick={build} disabled={busy || !list.length}>
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <PackagePlus className="h-4 w-4" />} Montar pack
          </Button>
        </div>
        {total > 300 && (
          <p className="text-xs text-amber-300">
            Packs grandes levam horas e ocupam bastante disco. Confira o espaço livre no C: antes.
          </p>
        )}
      </CardContent>
    </Card>
  );
}
