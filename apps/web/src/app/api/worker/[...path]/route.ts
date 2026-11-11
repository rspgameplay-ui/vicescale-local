// Proxy server-side para o Media Worker local (upload de vídeo, ViceScrap).
// O segredo do worker fica só no servidor do Next: o navegador nunca o vê,
// e o worker exposto pelo ngrok continua exigindo o header.
import type { NextRequest } from "next/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const WORKER = process.env.MEDIA_WORKER_URL ?? "http://127.0.0.1:8000";
const SECRET = process.env.WORKER_WEBHOOK_SECRET ?? "";
const ALLOWED = new Set(["uploads", "scrap/search", "scrap/import", "scrap/download", "library/pack", "repost/run", "repost/auto", "accounts", "posts/pack"]);

async function forward(req: NextRequest, path: string[]) {
  const route = path.join("/");
  if (!ALLOWED.has(route)) {
    return Response.json({ error: "Rota não permitida" }, { status: 404 });
  }
  const url = `${WORKER}/${route}${req.nextUrl.search}`;
  try {
    const res = await fetch(url, {
      method: req.method,
      headers: {
        "Content-Type": req.headers.get("content-type") ?? "application/octet-stream",
        "X-Worker-Secret": SECRET,
      },
      body: req.method === "GET" ? undefined : req.body,
      // Necessário para enviar o corpo em streaming (vídeos de vários GB sem carregar na RAM).
      duplex: "half",
    } as RequestInit & { duplex: "half" });
    const text = await res.text();
    return new Response(text, { status: res.status, headers: { "Content-Type": "application/json" } });
  } catch (err) {
    return Response.json(
      { error: "Media Worker offline. Abra o ViceScale pelo atalho para subir os serviços.", detail: String(err) },
      { status: 502 }
    );
  }
}

export async function POST(req: NextRequest, { params }: { params: { path: string[] } }) {
  return forward(req, params.path);
}

export async function GET(req: NextRequest, { params }: { params: { path: string[] } }) {
  return forward(req, params.path);
}
