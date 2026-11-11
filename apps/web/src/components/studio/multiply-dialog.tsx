"use client";

import { useState } from "react";
import { toast } from "sonner";
import { Dialog, DialogContent, DialogTitle, DialogDescription, DialogTrigger } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { dispatchJob } from "@/lib/dispatch";
import { TEMPLATES, type TemplateId } from "@/lib/templates";
import { cn } from "@/lib/utils";
import type { ViralClip } from "@/types/database";
import { Copy, Loader2 } from "lucide-react";

const LAYOUTS = [
  { id: "smart_face_crop", label: "Enquadramento Inteligente" },
  { id: "split_screen", label: "Split-Screen (precisa de B-Roll)" },
] as const;

const POSITIONS = [
  { id: "bottom_third", label: "Embaixo" },
  { id: "center", label: "Centro" },
  { id: "top", label: "Topo" },
] as const;

function Chip({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "rounded-md border px-2.5 py-1 text-xs transition-colors",
        active ? "border-pink-500/50 bg-pink-500/15 text-pink-200" : "border-zinc-800 text-zinc-400 hover:border-zinc-700"
      )}
    >
      {children}
    </button>
  );
}

/** Multiplicador (Scale): um corte pronto vira N variações com headline,
 * gancho, descrição, template, posição de legenda e layout diferentes. */
export function MultiplyDialog({ clip }: { clip: ViralClip }) {
  const [open, setOpen] = useState(false);
  const [count, setCount] = useState(6);
  const [templates, setTemplates] = useState<TemplateId[]>(TEMPLATES.map((t) => t.id));
  const [layouts, setLayouts] = useState<string[]>(["smart_face_crop"]);
  const [positions, setPositions] = useState<string[]>(["bottom_third"]);
  const [submitting, setSubmitting] = useState(false);

  const toggle = <T,>(list: T[], set: (v: T[]) => void, v: T) =>
    set(list.includes(v) ? (list.length > 1 ? list.filter((x) => x !== v) : list) : [...list, v]);

  const submit = async () => {
    setSubmitting(true);
    try {
      await dispatchJob({ job_type: "multiply_clip", clip_id: clip.id, count, templates, layouts, positions });
      toast.success(`${count} variações enfileiradas! Elas aparecem na lista conforme ficam prontas.`);
      setOpen(false);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erro ao multiplicar");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button size="sm" variant="outline" className="w-full" disabled={clip.status !== "completed"}>
          <Copy className="h-3.5 w-3.5" /> Multiplicar
        </Button>
      </DialogTrigger>
      <DialogContent className="max-w-lg space-y-5">
        <div>
          <DialogTitle>Multiplicar este corte</DialogTitle>
          <DialogDescription>
            Gera variações do mesmo trecho para teste A/B: cada uma com headline, gancho e descrição novos (ângulos
            diferentes: curiosidade, polêmica, pergunta...), combinando os templates e layouts escolhidos.
          </DialogDescription>
        </div>

        <div className="space-y-2">
          <p className="text-xs font-medium text-zinc-400">Quantidade</p>
          <div className="flex items-center gap-4">
            <input
              type="range"
              min={2}
              max={20}
              value={count}
              onChange={(e) => setCount(Number(e.target.value))}
              className="flex-1 accent-pink-500"
            />
            <span className="w-24 text-right text-lg font-bold text-pink-400">{count} versões</span>
          </div>
        </div>

        <div className="space-y-2">
          <p className="text-xs font-medium text-zinc-400">Templates (alternados entre as versões)</p>
          <div className="flex flex-wrap gap-2">
            {TEMPLATES.map((t) => (
              <Chip key={t.id} active={templates.includes(t.id)} onClick={() => toggle(templates, setTemplates, t.id)}>
                {t.label}
              </Chip>
            ))}
          </div>
        </div>

        <div className="space-y-2">
          <p className="text-xs font-medium text-zinc-400">Layouts</p>
          <div className="flex flex-wrap gap-2">
            {LAYOUTS.map((l) => (
              <Chip key={l.id} active={layouts.includes(l.id)} onClick={() => toggle(layouts, setLayouts, l.id)}>
                {l.label}
              </Chip>
            ))}
          </div>
        </div>

        <div className="space-y-2">
          <p className="text-xs font-medium text-zinc-400">Posição da legenda</p>
          <div className="flex flex-wrap gap-2">
            {POSITIONS.map((p) => (
              <Chip key={p.id} active={positions.includes(p.id)} onClick={() => toggle(positions, setPositions, p.id)}>
                {p.label}
              </Chip>
            ))}
          </div>
        </div>

        <p className="text-xs text-zinc-500">
          A análise de cena e o áudio são feitos uma vez só e reaproveitados: cada versão extra leva só o tempo do render.
        </p>

        <Button className="w-full" onClick={submit} disabled={submitting}>
          {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Copy className="h-4 w-4" />}
          Gerar {count} variações
        </Button>
      </DialogContent>
    </Dialog>
  );
}
