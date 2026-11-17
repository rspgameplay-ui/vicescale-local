"use client";

import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { createClient } from "@/lib/supabase/client";
import { B_ROLL_CATEGORIES } from "@/lib/templates";
import { formatDuration } from "@/lib/utils";
import type { BRollCategory, BRollLibraryItem } from "@/types/database";
import { Film, Loader2, Trash2, Upload } from "lucide-react";
import { PackBuilder } from "@/components/studio/pack-builder";

// Limite por arquivo do Storage no plano gratuito do Supabase.
const MAX_UPLOAD_MB = 50;

function readVideoDuration(file: File): Promise<number> {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file);
    const video = document.createElement("video");
    video.preload = "metadata";
    video.onloadedmetadata = () => {
      URL.revokeObjectURL(url);
      resolve(Number.isFinite(video.duration) ? video.duration : 0);
    };
    video.onerror = () => {
      URL.revokeObjectURL(url);
      resolve(0);
    };
    video.src = url;
  });
}

function slugify(text: string): string {
  return text
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");
}

export default function LibraryPage() {
  const [items, setItems] = useState<BRollLibraryItem[]>([]);
  const [previews, setPreviews] = useState<Record<string, string>>({});
  const [filter, setFilter] = useState<string>("all");
  const [files, setFiles] = useState<File[]>([]);
  const [category, setCategory] = useState<BRollCategory>("GTA 6");
  const [uploading, setUploading] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);

  const load = useCallback(async () => {
    const supabase = createClient();
    const { data, error } = await supabase.from("b_roll_library").select("*").order("created_at", { ascending: false });
    if (error) {
      toast.error(`Erro ao carregar biblioteca: ${error.message}`);
      return;
    }
    const rows = (data ?? []) as BRollLibraryItem[];
    setItems(rows);
    if (rows.length) {
      const { data: signed } = await supabase.storage
        .from("b_rolls")
        .createSignedUrls(
          rows.filter((r) => !r.storage_path.startsWith("local:")).map((r) => r.storage_path),
          60 * 60
        );
      const map: Record<string, string> = {};
      signed?.forEach((s) => {
        if (s.path && s.signedUrl) map[s.path] = s.signedUrl;
      });
      setPreviews(map);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const handleUpload = async () => {
    if (!files.length) {
      toast.error("Selecione pelo menos um vídeo MP4");
      return;
    }
    const tooBig = files.filter((f) => f.size > MAX_UPLOAD_MB * 1024 * 1024);
    if (tooBig.length) {
      toast.error(
        `${tooBig.map((f) => f.name).join(", ")} passa de ${MAX_UPLOAD_MB}MB (limite do Supabase grátis). ` +
          "Corte o vídeo em partes menores ou reduza a qualidade."
      );
      return;
    }

    const supabase = createClient();
    let ok = 0;
    for (const file of files) {
      setUploading(file.name);
      try {
        const duration = await readVideoDuration(file);
        const storagePath = `${slugify(category)}/${crypto.randomUUID()}.mp4`;
        const { error: upErr } = await supabase.storage
          .from("b_rolls")
          .upload(storagePath, file, { contentType: file.type || "video/mp4" });
        if (upErr) throw upErr;

        const { error: insErr } = await supabase.from("b_roll_library").insert({
          title: file.name.replace(/\.[^.]+$/, ""),
          category,
          storage_path: storagePath,
          duration: Math.round(duration),
        });
        if (insErr) {
          await supabase.storage.from("b_rolls").remove([storagePath]);
          throw insErr;
        }
        ok += 1;
      } catch (err) {
        toast.error(`Falha em ${file.name}: ${err instanceof Error ? err.message : String(err)}`);
      }
    }
    setUploading(null);
    setFiles([]);
    if (ok) toast.success(`${ok} vídeo(s) adicionados em ${category}`);
    load();
  };

  const handleDelete = async (item: BRollLibraryItem) => {
    const supabase = createClient();
    const { error } = await supabase.from("b_roll_library").delete().eq("id", item.id);
    if (error) {
      toast.error(error.message);
      return;
    }
    // Vídeos do Pack ficam no PC (C:\ViceScaleroll_pack): só o registro sai daqui.
    if (!item.storage_path.startsWith("local:")) await supabase.storage.from("b_rolls").remove([item.storage_path]);
    setItems((prev) => prev.filter((i) => i.id !== item.id));
    toast.success("Removido da biblioteca");
  };

  const visible = filter === "all" ? items : items.filter((i) => i.category === filter);
  const counts = B_ROLL_CATEGORIES.map((c) => ({ c, n: items.filter((i) => i.category === c).length }));

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-4 sm:p-6 lg:p-8">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight">
          <Film className="h-6 w-6 text-pink-500" />
          Biblioteca de B-Roll
        </h1>
        <p className="text-sm text-zinc-500">
          Gameplays usados no Split-Screen e no modo Faceless. Cada clip sorteia um vídeo diferente da categoria.
        </p>
      </div>

      <PackBuilder onQueued={() => setTimeout(load, 60000)} />

      <Card>
        <CardHeader>
          <CardTitle>Adicionar vídeos</CardTitle>
          <CardDescription>
            MP4 de até {MAX_UPLOAD_MB}MB cada. Prefira gameplay sem HUD, sem narração e com 1 a 5 minutos.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <label
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              setFiles(Array.from(e.dataTransfer.files).filter((f) => f.type.startsWith("video/")));
            }}
            className={`flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed px-4 py-8 text-center transition-colors ${
              dragging ? "border-pink-500 bg-pink-500/10" : "border-zinc-800 hover:border-zinc-600"
            }`}
          >
            <Upload className="h-6 w-6 text-pink-400" />
            <span className="text-sm text-zinc-300">
              {files.length
                ? `${files.length} vídeo(s) selecionado(s): ${files.map((f) => f.name).join(", ").slice(0, 80)}`
                : "Arraste os vídeos aqui ou clique para escolher"}
            </span>
            <span className="text-xs text-zinc-600">MP4, MOV ou WEBM</span>
            <input
              type="file"
              accept="video/mp4,video/quicktime,video/webm"
              multiple
              className="hidden"
              onChange={(e) => setFiles(Array.from(e.target.files ?? []))}
            />
          </label>
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <div className="sm:w-48">
            <Select value={category} onValueChange={(v) => setCategory(v as BRollCategory)}>
              <SelectTrigger>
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
          </div>
          <Button onClick={handleUpload} disabled={!!uploading}>
            {uploading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
            {uploading ? `Enviando ${uploading.slice(0, 18)}...` : `Enviar${files.length > 1 ? ` (${files.length})` : ""}`}
          </Button>
          </div>
        </CardContent>
      </Card>

      <div className="flex flex-wrap gap-2">
        <button onClick={() => setFilter("all")}>
          <Badge variant={filter === "all" ? "default" : "outline"}>Todos ({items.length})</Badge>
        </button>
        {counts.map(({ c, n }) => (
          <button key={c} onClick={() => setFilter(c)}>
            <Badge variant={filter === c ? "default" : "outline"}>
              {c} ({n})
            </Badge>
          </button>
        ))}
      </div>

      {visible.length === 0 ? (
        <Card>
          <CardContent className="py-10 text-center text-sm text-zinc-500">
            Nenhum vídeo nesta categoria ainda. Sem B-Roll, o Split-Screen e o Faceless falham.
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
          {visible.map((item) => (
            <Card key={item.id} className="overflow-hidden">
              {previews[item.storage_path] ? (
                <video
                  src={previews[item.storage_path]}
                  muted
                  loop
                  playsInline
                  preload="metadata"
                  onMouseEnter={(e) => e.currentTarget.play()}
                  onMouseLeave={(e) => e.currentTarget.pause()}
                  className="aspect-video w-full bg-black object-cover"
                />
              ) : item.storage_path.startsWith("local:") ? (
                <div className="flex aspect-video w-full items-center justify-center bg-zinc-900 text-[11px] text-zinc-500">
                  Pack local · no seu PC
                </div>
              ) : (
                <div className="aspect-video w-full bg-zinc-900" />
              )}
              <CardContent className="space-y-2 p-3">
                <p className="truncate text-xs font-semibold text-zinc-100" title={item.title}>
                  {item.title}
                </p>
                <div className="flex items-center justify-between">
                  <Badge variant="outline">{item.category}</Badge>
                  <span className="text-xs text-zinc-500">{formatDuration(item.duration)}</span>
                </div>
                <Button variant="ghost" size="sm" className="w-full text-red-400" onClick={() => handleDelete(item)}>
                  <Trash2 className="h-3.5 w-3.5" />
                  Remover
                </Button>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
