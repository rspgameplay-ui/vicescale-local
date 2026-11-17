"use client";

import { useEffect, useRef, useState } from "react";
import { createClient } from "@/lib/supabase/client";
import type { ViralClip } from "@/types/database";

type ClipEvent =
  | { type: "INSERT" | "UPDATE"; clip: ViralClip }
  | { type: "DELETE"; id: string };

/** Janela em que os eventos do Realtime são acumulados antes de virar UM re-render. */
const FLUSH_MS = 250;

/**
 * Aplica um lote de eventos à lista. Clips que não mudaram mantêm a MESMA referência
 * (cards com React.memo não re-renderizam) e, se nada mudou, a própria lista é devolvida
 * intacta (o React nem agenda render).
 */
export function applyClipEvents(current: ViralClip[], events: ClipEvent[], projectId?: string): ViralClip[] {
  let next = current;
  const mutable = () => (next === current ? (next = current.slice()) : next);

  for (const event of events) {
    if (event.type === "DELETE") {
      const index = next.findIndex((c) => c.id === event.id);
      if (index >= 0) mutable().splice(index, 1);
      continue;
    }
    const clip = event.clip;
    if (projectId && clip.project_id !== projectId) continue;
    const index = next.findIndex((c) => c.id === clip.id);
    if (index < 0) {
      // UPDATE de um clip que ainda não está na lista (INSERT perdido na reconexão) também entra.
      mutable().unshift(clip);
    } else if (next[index].updated_at !== clip.updated_at || next[index].status !== clip.status) {
      mutable()[index] = clip;
    }
  }
  return next;
}

/**
 * Assina a tabela `viral_clips` via Supabase Realtime e mantém a lista
 * sincronizada em tempo real conforme o Media Worker reporta progresso
 * através da Edge Function `worker-webhook`.
 *
 * Um lote de N cortes dispara dezenas de UPDATEs de progresso por segundo; os eventos
 * são acumulados e aplicados de uma vez a cada 250 ms, em vez de um render por evento.
 */
export function useRealtimeClips(projectId?: string) {
  const [clips, setClips] = useState<ViralClip[]>([]);
  const [loading, setLoading] = useState(true);
  const pending = useRef<ClipEvent[]>([]);

  useEffect(() => {
    const supabase = createClient();
    let isMounted = true;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const flush = () => {
      timer = null;
      const events = pending.current;
      pending.current = [];
      if (isMounted && events.length) setClips((current) => applyClipEvents(current, events, projectId));
    };
    const enqueue = (event: ClipEvent) => {
      pending.current.push(event);
      if (!timer) timer = setTimeout(flush, FLUSH_MS);
    };

    const fetchInitial = async () => {
      let query = supabase.from("viral_clips").select("*").order("created_at", { ascending: false });
      if (projectId) query = query.eq("project_id", projectId);

      const { data, error } = await query;
      if (error) {
        console.error("[useRealtimeClips] Falha ao buscar viral_clips:", error);
      }
      if (!isMounted) return;
      if (data) setClips(data as ViralClip[]);
      setLoading(false);
    };

    fetchInitial();

    // Nome único por instância: canais com o mesmo nome se derrubam entre telas.
    const channel = supabase
      .channel(`viral_clips_${projectId ?? "all"}_${Math.random().toString(36).slice(2)}`)
      .on(
        "postgres_changes",
        // Sem filtro no servidor de propósito: o Realtime não entrega DELETE em canais filtrados.
        { event: "*", schema: "public", table: "viral_clips" },
        (payload) => {
          if (payload.eventType === "DELETE") enqueue({ type: "DELETE", id: (payload.old as ViralClip).id });
          else enqueue({ type: payload.eventType, clip: payload.new as ViralClip });
        }
      )
      .subscribe();

    return () => {
      isMounted = false;
      if (timer) clearTimeout(timer);
      pending.current = [];
      supabase.removeChannel(channel);
    };
  }, [projectId]);

  return { clips, loading };
}

const ACTIVE_STATUSES = "(completed,failed)";

/**
 * Só a QUANTIDADE de clips em produção (menu lateral). Não baixa as linhas inteiras
 * (transcrição, mapa de retenção...) nem re-renderiza a cada tique de progresso: reconta
 * no banco, com `head: true`, no máximo uma vez por segundo quando algo muda.
 */
export function useActiveJobCount() {
  const [count, setCount] = useState(0);

  useEffect(() => {
    const supabase = createClient();
    let isMounted = true;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const recount = async () => {
      timer = null;
      const { count: total } = await supabase
        .from("viral_clips")
        .select("id", { count: "exact", head: true })
        .not("status", "in", ACTIVE_STATUSES);
      if (isMounted) setCount((prev) => (prev === (total ?? 0) ? prev : total ?? 0));
    };
    recount();

    const channel = supabase
      .channel(`viral_clips_count_${Math.random().toString(36).slice(2)}`)
      .on("postgres_changes", { event: "*", schema: "public", table: "viral_clips" }, (payload) => {
        // Tique de progresso sem troca de status não muda a contagem.
        const before = (payload.old as Partial<ViralClip> | null)?.status;
        const after = (payload.new as Partial<ViralClip> | null)?.status;
        if (payload.eventType === "UPDATE" && before && before === after) return;
        if (!timer) timer = setTimeout(recount, 1000);
      })
      .subscribe();

    return () => {
      isMounted = false;
      if (timer) clearTimeout(timer);
      supabase.removeChannel(channel);
    };
  }, []);

  return count;
}
