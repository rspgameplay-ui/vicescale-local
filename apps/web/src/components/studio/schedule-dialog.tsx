"use client";

import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Dialog, DialogContent, DialogTitle, DialogDescription, DialogTrigger } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { createClient } from "@/lib/supabase/client";
import type { PublishPlatform, ViralClip } from "@/types/database";
import { cn } from "@/lib/utils";
import { CalendarClock, Loader2 } from "lucide-react";
import { accountField, useAccounts } from "@/hooks/use-accounts";

const PLATFORMS: { id: PublishPlatform; label: string }[] = [
  // TikTok desativado por enquanto: o login automatizado é bloqueado pelo TikTok.
  { id: "youtube_shorts", label: "YouTube Shorts" },
];

function toLocalInput(date: Date): string {
  const offset = date.getTimezoneOffset() * 60000;
  return new Date(date.getTime() - offset).toISOString().slice(0, 16);
}

export function ScheduleDialog({ clip }: { clip: ViralClip }) {
  const [open, setOpen] = useState(false);
  const [platforms, setPlatforms] = useState<PublishPlatform[]>(["youtube_shorts"]);
  const [caption, setCaption] = useState("");
  const [hashtags, setHashtags] = useState("gta6, gtavi, fyp, viral");
  const [scheduledFor, setScheduledFor] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const accounts = useAccounts();
  const [account, setAccount] = useState("principal");

  useEffect(() => {
    if (open) {
      // A descrição da IA já vem com resumo + CTA + hashtags.
      setCaption(clip.description || clip.hook_text || clip.title || "");
      if (clip.description?.includes("#")) setHashtags("");
      setScheduledFor(toLocalInput(new Date(Date.now() + 5 * 60000)));
    }
  }, [open, clip.hook_text, clip.title, clip.description]);

  const toggle = (id: PublishPlatform) =>
    setPlatforms((prev) => (prev.includes(id) ? prev.filter((p) => p !== id) : [...prev, id]));

  const handleSchedule = async () => {
    if (!platforms.length) {
      toast.error("Escolha pelo menos uma rede");
      return;
    }
    setSubmitting(true);
    try {
      const when = scheduledFor ? new Date(scheduledFor) : new Date();
      const tags = hashtags
        .split(/[,\s]+/)
        .map((h) => h.trim().replace(/^#/, ""))
        .filter(Boolean);
      const { error } = await createClient()
        .from("scheduled_posts")
        .insert(
          platforms.map((platform) => ({
            clip_id: clip.id,
            platform,
            caption,
            hashtags: tags,
            scheduled_for: when.toISOString(),
            status: "pending",
            ...accountField(account),
          }))
        );
      if (error) throw error;

      toast.success(
        `Agendado em ${platforms.length} ${platforms.length === 1 ? "rede" : "redes"} para ${when.toLocaleString("pt-BR")}`
      );
      setOpen(false);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erro ao agendar publicação");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm" className="w-full" disabled={clip.status !== "completed"}>
          <CalendarClock className="h-3.5 w-3.5" />
          {clip.status === "completed" ? "Agendar publicação" : "Agendar (após renderizar)"}
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogTitle>Agendar publicação</DialogTitle>
        <DialogDescription>O worker publica sozinho no horário escolhido. Acompanhe em Publicações.</DialogDescription>

        <div className="mt-4 space-y-4">
          <div className="grid grid-cols-3 gap-2">
            {PLATFORMS.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => toggle(p.id)}
                className={cn(
                  "rounded-lg border px-2 py-2 text-xs font-medium transition-all",
                  platforms.includes(p.id)
                    ? "border-pink-500/60 bg-pink-500/10 text-pink-300"
                    : "border-zinc-800 text-zinc-400 hover:border-zinc-600"
                )}
              >
                {p.label}
              </button>
            ))}
          </div>

          <label className="block space-y-1 text-xs text-zinc-500">
            Legenda
            <textarea
              value={caption}
              onChange={(e) => setCaption(e.target.value)}
              rows={3}
              maxLength={2200}
              className="w-full rounded-lg border border-zinc-800 bg-zinc-950 p-2 text-sm text-zinc-100 focus:border-pink-500/50 focus:outline-none"
            />
          </label>
          <label className="block space-y-1 text-xs text-zinc-500">
            Hashtags (separadas por vírgula ou espaço)
            <Input value={hashtags} onChange={(e) => setHashtags(e.target.value)} />
          </label>
          <label className="block space-y-1 text-xs text-zinc-500">
            Quando
            <Input type="datetime-local" value={scheduledFor} onChange={(e) => setScheduledFor(e.target.value)} />
          </label>
          {accounts.length > 1 && (
            <label className="block space-y-1 text-xs text-zinc-500">
              Conta
              <select
                value={account}
                onChange={(e) => setAccount(e.target.value)}
                className="w-full rounded-md border border-zinc-800 bg-zinc-950 px-2 py-2 text-sm text-zinc-200"
              >
                {accounts.map((a) => (
                  <option key={a} value={a}>
                    {a}
                  </option>
                ))}
              </select>
            </label>
          )}

          <Button className="w-full" onClick={handleSchedule} disabled={submitting}>
            {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
            Confirmar agendamento
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
