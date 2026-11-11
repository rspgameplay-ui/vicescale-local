"use client";

import { useEffect, useState } from "react";
import { createClient } from "@/lib/supabase/client";
import type { ViralClip } from "@/types/database";

/**
 * Assina a tabela `viral_clips` via Supabase Realtime e mantém a lista
 * sincronizada em tempo real conforme o Media Worker reporta progresso
 * através da Edge Function `worker-webhook`.
 */
export function useRealtimeClips(projectId?: string) {
  const [clips, setClips] = useState<ViralClip[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const supabase = createClient();
    let isMounted = true;

    const fetchInitial = async () => {
      let query = supabase.from("viral_clips").select("*").order("created_at", { ascending: false });
      if (projectId) query = query.eq("project_id", projectId);

      const { data, error } = await query;
      if (error) {
        console.error("[useRealtimeClips] Falha ao buscar viral_clips:", error);
      }
      if (isMounted && data) setClips(data as ViralClip[]);
      setLoading(false);
    };

    fetchInitial();

    // Nome único por instância: canais com o mesmo nome se derrubam entre telas.
    const channel = supabase
      .channel(`viral_clips_${projectId ?? "all"}_${Math.random().toString(36).slice(2)}`)
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "viral_clips" },
        (payload) => {
          setClips((current) => {
            if (payload.eventType === "INSERT") {
              const newClip = payload.new as ViralClip;
              if (projectId && newClip.project_id !== projectId) return current;
              return [newClip, ...current];
            }
            if (payload.eventType === "UPDATE") {
              const updated = payload.new as ViralClip;
              return current.map((c) => (c.id === updated.id ? updated : c));
            }
            if (payload.eventType === "DELETE") {
              const deleted = payload.old as ViralClip;
              return current.filter((c) => c.id !== deleted.id);
            }
            return current;
          });
        }
      )
      .subscribe();

    return () => {
      isMounted = false;
      supabase.removeChannel(channel);
    };
  }, [projectId]);

  return { clips, loading };
}
