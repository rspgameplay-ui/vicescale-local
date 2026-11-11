"use client";

import { useState } from "react";
import { toast } from "sonner";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { createClient } from "@/lib/supabase/client";
import { CheckCheck, FolderDown, Loader2 } from "lucide-react";

function ymd(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** Pacote da semana: vídeos agendados no período + roteiro (título, descrição,
 * data e hora) numa pasta do PC, para programar tudo de uma vez no YouTube Studio. */
export function PostPack() {
  const today = new Date();
  const [start, setStart] = useState(ymd(today));
  const [end, setEnd] = useState(ymd(new Date(today.getTime() + 7 * 86400000)));
  const [busy, setBusy] = useState<"pack" | "mark" | null>(null);
  const [last, setLast] = useState<{ count: number; folder: string; post_ids: string[] } | null>(null);

  const generate = async () => {
    setBusy("pack");
    try {
      const res = await fetch("/api/worker/posts/pack", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          start: new Date(`${start}T00:00:00`).toISOString(),
          end: new Date(`${end}T23:59:59`).toISOString(),
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail ?? data.error ?? `Erro ${res.status}`);
      setLast(data);
      if (data.count) toast.success(`${data.count} vídeos prontos em ${data.folder}`);
      else toast.info("Nenhum post agendado nesse período.");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Falha ao gerar o pacote");
    } finally {
      setBusy(null);
    }
  };

  const markDone = async () => {
    if (!last?.post_ids.length) return;
    setBusy("mark");
    const { error } = await createClient()
      .from("scheduled_posts")
      .update({ status: "published", error_log: null })
      .in("id", last.post_ids);
    setBusy(null);
    if (error) toast.error(error.message);
    else {
      toast.success(`${last.post_ids.length} posts marcados como programados no YouTube Studio.`);
      setLast(null);
    }
  };

  return (
    <Card className="border-pink-500/30">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <FolderDown className="h-4 w-4 text-pink-500" /> Pacote da semana (YouTube Studio)
        </CardTitle>
        <CardDescription>
          Baixa para o PC os vídeos agendados no período, numerados por data e hora, com o roteiro de títulos e
          descrições. Você programa no YouTube Studio e o próprio YouTube publica, com o PC desligado.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-center gap-2 text-sm text-zinc-400">
          De <Input type="date" value={start} onChange={(e) => setStart(e.target.value)} className="w-40" />
          até <Input type="date" value={end} onChange={(e) => setEnd(e.target.value)} className="w-40" />
          <Button onClick={generate} disabled={busy !== null}>
            {busy === "pack" ? <Loader2 className="h-4 w-4 animate-spin" /> : <FolderDown className="h-4 w-4" />} Gerar pacote
          </Button>
        </div>

        {last && last.count > 0 && (
          <div className="space-y-3 rounded-lg border border-zinc-800 bg-zinc-950/60 p-3 text-sm">
            <p className="text-zinc-200">
              ✓ {last.count} vídeos em <code className="text-pink-300">{last.folder}</code>
            </p>
            <ol className="list-decimal space-y-1 pl-5 text-xs text-zinc-400">
              <li>No YouTube Studio: <b>Criar → Enviar vídeos</b> e selecione os MP4 da pasta (até 15 por vez).</li>
              <li>Em cada vídeo, cole o título e a descrição do <b>.txt de mesmo número</b>.</li>
              <li>Em <b>Visibilidade → Programar</b>, use a data e a hora do nome do arquivo (ou do roteiro.md).</li>
              <li>Quando terminar, clique abaixo para a agenda daqui ficar em dia.</li>
            </ol>
            <Button variant="outline" size="sm" onClick={markDone} disabled={busy !== null}>
              {busy === "mark" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CheckCheck className="h-3.5 w-3.5" />}
              Marquei no Studio ({last.post_ids.length})
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
