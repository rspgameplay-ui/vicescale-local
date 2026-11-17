import { NextResponse } from "next/server";

export const dynamic = "force-dynamic";

async function pingOllama(): Promise<boolean> {
  try {
    const res = await fetch(`${process.env.OLLAMA_BASE_URL ?? "http://127.0.0.1:11434"}/api/tags`, {
      cache: "no-store",
      signal: AbortSignal.timeout(3000),
    });
    return res.ok;
  } catch {
    return false;
  }
}

type WorkerHealth = { up: boolean; redis: boolean; queued: number };

async function pingMediaWorker(): Promise<WorkerHealth> {
  try {
    const res = await fetch(`${process.env.MEDIA_WORKER_URL ?? "http://127.0.0.1:8000"}/health`, {
      cache: "no-store",
      signal: AbortSignal.timeout(3000),
    });
    if (!res.ok) return { up: false, redis: false, queued: 0 };
    // Workers antigos só devolvem {status}: sem `redis`, assume que a fila está de pé.
    const body = (await res.json().catch(() => ({}))) as { redis?: boolean; queues?: Record<string, number> };
    const queued = Object.values(body.queues ?? {}).reduce((sum, n) => sum + (Number(n) || 0), 0);
    return { up: true, redis: body.redis ?? true, queued };
  } catch {
    return { up: false, redis: false, queued: 0 };
  }
}

async function pingSupabase(): Promise<boolean> {
  try {
    const res = await fetch(`${process.env.NEXT_PUBLIC_SUPABASE_URL}/rest/v1/`, {
      headers: { apikey: process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY ?? "" },
      cache: "no-store",
      signal: AbortSignal.timeout(3000),
    });
    return res.status < 500;
  } catch {
    return false;
  }
}

export async function GET() {
  const [ollama, mediaWorker, supabase] = await Promise.all([
    pingOllama(),
    pingMediaWorker(),
    pingSupabase(),
  ]);

  return NextResponse.json({
    ollama,
    media_worker: mediaWorker.up && mediaWorker.redis,
    ffmpeg: mediaWorker.up, // FFmpeg vive dentro do Media Worker container
    supabase,
    queued_jobs: mediaWorker.queued,
  });
}
