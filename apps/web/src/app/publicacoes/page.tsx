"use client";

import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { createClient } from "@/lib/supabase/client";
import type { PublishPlatform, PublishStatus, RetentionMap, ScheduledPost } from "@/types/database";
import { CopyrightBadge } from "@/components/studio/copyright-badge";
import { BatchScheduler } from "@/components/studio/batch-scheduler";
import { PostsCalendar } from "@/components/studio/posts-calendar";
import { PostPack } from "@/components/studio/post-pack";
import { CalendarClock, ExternalLink, RotateCcw, Trash2 } from "lucide-react";

type PostRow = ScheduledPost & {
  viral_clips: {
    title: string | null;
    thumbnail_path: string | null;
    retention_map: RetentionMap | null;
    subtitle_style_json: Record<string, unknown> | null;
  } | null;
};

const PLATFORM_LABELS: Record<PublishPlatform, string> = {
  tiktok: "TikTok",
  youtube_shorts: "YouTube Shorts",
  instagram_reels: "Instagram Reels",
  facebook_reels: "Facebook Reels",
};

const STATUS: Record<PublishStatus, { label: string; variant: "default" | "success" | "warning" | "destructive" }> = {
  pending: { label: "Agendado", variant: "warning" },
  publishing: { label: "Publicando", variant: "default" },
  published: { label: "Publicado", variant: "success" },
  failed: { label: "Falhou", variant: "destructive" },
};

export default function PublicacoesPage() {
  const [posts, setPosts] = useState<PostRow[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const supabase = createClient();
    const load = async () => {
      const { data, error } = await supabase
        .from("scheduled_posts")
        .select("*, viral_clips(title, thumbnail_path, retention_map, subtitle_style_json)")
        .order("scheduled_for", { ascending: true });
      if (error) toast.error(error.message);
      setPosts((data as PostRow[]) ?? []);
      setLoading(false);
    };
    load();

    // Status muda sozinho conforme o agendador do worker publica.
    const channel = supabase
      .channel("scheduled_posts_changes")
      .on("postgres_changes", { event: "*", schema: "public", table: "scheduled_posts" }, load)
      .subscribe();
    return () => {
      supabase.removeChannel(channel);
    };
  }, []);

  const update = async (id: string, patch: Partial<ScheduledPost>) => {
    const { error } = await createClient().from("scheduled_posts").update(patch).eq("id", id);
    if (error) toast.error(error.message);
  };

  const remove = async (id: string) => {
    const { error } = await createClient().from("scheduled_posts").delete().eq("id", id);
    if (error) toast.error(error.message);
    else setPosts((p) => p.filter((x) => x.id !== id));
  };

  return (
    <div className="mx-auto max-w-4xl space-y-6 p-4 sm:p-6 lg:p-8">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight">
          <CalendarClock className="h-6 w-6 text-pink-500" />
          Publicações
        </h1>
        <p className="text-sm text-zinc-500">
          Monte a agenda de posts (5 por dia, por exemplo) e gere o Pacote da semana: você programa tudo de uma vez
          no YouTube Studio e o próprio YouTube publica nos horários, mesmo com o PC desligado.
        </p>
      </div>

      <Card>
        <CardContent className="space-y-2 p-4 text-xs text-zinc-400">
          <p className="font-semibold text-zinc-200">Como funciona</p>
          <ol className="list-decimal space-y-1 pl-4">
            <li>
              <span className="text-zinc-200">Monte a agenda:</span> vários clips de uma vez no agendamento em lote abaixo
              (ex.: 5 por dia), ou um por vez pelo botão &quot;Agendar&quot; no Editor.
            </li>
            <li>
              <span className="text-zinc-200">Gere o Pacote da semana:</span> os vídeos vão para uma pasta do PC, numerados
              por data e hora, com título e descrição prontos.
            </li>
            <li>
              <span className="text-zinc-200">Programe no YouTube Studio</span> (uns 10 min por semana) e clique em
              &quot;Marquei no Studio&quot;. O YouTube publica sozinho nos horários, com o PC desligado.
            </li>
          </ol>
        </CardContent>
      </Card>

      <BatchScheduler />

      <PostPack />

      {!loading && posts.length > 0 && <PostsCalendar posts={posts} />}

      {loading ? (
        <p className="text-sm text-zinc-500">Carregando...</p>
      ) : posts.length === 0 ? (
        <Card>
          <CardContent className="py-10 text-center text-sm text-zinc-500">Nenhuma publicação agendada.</CardContent>
        </Card>
      ) : (
        <div className="space-y-3">
          {posts.map((post) => (
            <Card key={post.id}>
              <CardContent className="flex flex-col gap-2 p-4">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-zinc-100">
                      {post.viral_clips?.title ?? "Clip"}
                    </p>
                    <p className="text-xs text-zinc-500">
                      {PLATFORM_LABELS[post.platform]} ·{" "}
                      {post.scheduled_for ? new Date(post.scheduled_for).toLocaleString("pt-BR") : "agora"}
                    </p>
                    {post.viral_clips && (
                      <div className="mt-1.5">
                        <CopyrightBadge
                          clip={{
                            id: post.clip_id,
                            retention_map: post.viral_clips.retention_map,
                            subtitle_style_json: post.viral_clips.subtitle_style_json,
                          }}
                        />
                      </div>
                    )}
                  </div>
                  <Badge variant={STATUS[post.status].variant}>{STATUS[post.status].label}</Badge>
                </div>

                {post.caption && <p className="line-clamp-2 text-xs text-zinc-400">{post.caption}</p>}
                {post.error_log && (
                  <p className="rounded-md border border-red-500/30 bg-red-500/10 p-2 text-xs text-red-400">
                    {post.error_log}
                  </p>
                )}

                <div className="flex gap-2">
                  {post.published_url && (
                    <Button asChild variant="outline" size="sm">
                      <a href={post.published_url} target="_blank" rel="noreferrer">
                        <ExternalLink className="h-3.5 w-3.5" /> Abrir
                      </a>
                    </Button>
                  )}
                  {post.status === "failed" && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => update(post.id, { status: "pending", error_log: null, scheduled_for: new Date().toISOString() })}
                    >
                      <RotateCcw className="h-3.5 w-3.5" /> Tentar de novo
                    </Button>
                  )}
                  {post.status !== "publishing" && (
                    <Button variant="ghost" size="sm" className="text-red-400" onClick={() => remove(post.id)}>
                      <Trash2 className="h-3.5 w-3.5" /> Remover
                    </Button>
                  )}
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
