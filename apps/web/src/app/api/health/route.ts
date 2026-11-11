import { NextResponse } from "next/server";

async function pingOllama(): Promise<boolean> {
  try {
    const res = await fetch(`${process.env.OLLAMA_BASE_URL ?? "http://localhost:11434"}/api/tags`, {
      cache: "no-store",
      signal: AbortSignal.timeout(3000),
    });
    return res.ok;
  } catch {
    return false;
  }
}

async function pingMediaWorker(): Promise<boolean> {
  try {
    const res = await fetch(`${process.env.MEDIA_WORKER_URL ?? "http://localhost:8000"}/health`, {
      cache: "no-store",
      signal: AbortSignal.timeout(3000),
    });
    return res.ok;
  } catch {
    return false;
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
    media_worker: mediaWorker,
    ffmpeg: mediaWorker, // FFmpeg vive dentro do Media Worker container
    supabase,
  });
}
