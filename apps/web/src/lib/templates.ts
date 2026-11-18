// Espelho visual dos templates do worker (services/media-worker/modules/subtitle_engine.py).
// O id é o que vai em `subtitle_style.template`.
export type TemplateId = "hormozi_pink" | "gta_vice_city" | "mrbeast_yellow" | "gta_green_money" | "minimal_clean" | "gta_hype" | "gta_retencao";

export type TemplatePreview = {
  id: TemplateId;
  label: string;
  description: string;
  highlight: string;
  hookBg: string;
  uppercase: boolean;
  hookBanner: boolean;
  progressBar: boolean;
  font: string;
};

export const TEMPLATES: TemplatePreview[] = [
  {
    id: "hormozi_pink",
    label: "Hormozi Rosa Neon",
    description: "3 palavras, caixa alta, gancho no topo e barra de progresso.",
    highlight: "#FF14A6",
    hookBg: "#FF14A6",
    uppercase: true,
    hookBanner: true,
    progressBar: true,
    font: "var(--font-montserrat), sans-serif",
  },
  {
    id: "gta_vice_city",
    label: "GTA Vice City",
    description: "Ciano neon, 2 palavras grandes no centro, vibe Vice City.",
    highlight: "#00F0FF",
    hookBg: "#FF2E88",
    uppercase: true,
    hookBanner: true,
    progressBar: true,
    font: "var(--font-anton), Impact, sans-serif",
  },
  {
    id: "mrbeast_yellow",
    label: "MrBeast Amarelo",
    description: "Amarelo forte no centro, gancho em faixa vermelha.",
    highlight: "#FFE600",
    hookBg: "#E10600",
    uppercase: true,
    hookBanner: true,
    progressBar: false,
    font: "var(--font-anton), Impact, sans-serif",
  },
  {
    id: "gta_green_money",
    label: "Dinheiro Verde",
    description: "Verde dinheiro, ideal para finanças e curiosidades de GTA.",
    highlight: "#00FF66",
    hookBg: "#0A7A32",
    uppercase: false,
    hookBanner: true,
    progressBar: true,
    font: "var(--font-montserrat), sans-serif",
  },
  {
    id: "gta_hype",
    label: "GTA Hype (fast-track)",
    description: "2 palavras, amarelo na palavra ativa, contorno de 4px a 68% da altura; gancho em tarja verde.",
    highlight: "#FFD60A",
    hookBg: "#00E65B",
    uppercase: true,
    hookBanner: true,
    progressBar: true,
    font: "var(--font-anton), Impact, sans-serif",
  },
  {
    id: "gta_retencao",
    label: "GTA Retenção (5 camadas)",
    description: "Split 40% facecam / 60% gameplay, 3 palavras em Anton na divisória, amarelo na palavra ativa e contorno forte.",
    highlight: "#FFD60A",
    hookBg: "#00E65B",
    uppercase: true,
    hookBanner: true,
    progressBar: false,
    font: "var(--font-anton), Impact, sans-serif",
  },
  {
    id: "minimal_clean",
    label: "Minimalista",
    description: "Legenda discreta em branco, sem gancho nem barra.",
    highlight: "#FFFFFF",
    hookBg: "#000000",
    uppercase: false,
    hookBanner: false,
    progressBar: false,
    font: "var(--font-montserrat), sans-serif",
  },
];

export const DEFAULT_TEMPLATE: TemplateId = "hormozi_pink";

export function templateFromStyle(style: Record<string, unknown> | null | undefined): TemplateId {
  const id = style?.template;
  return TEMPLATES.some((t) => t.id === id) ? (id as TemplateId) : DEFAULT_TEMPLATE;
}

// "auto" = posição padrão do template (no Split-Screen, a divisória entre os vídeos).
export type SubtitlePosition = "auto" | "top" | "center" | "bottom_third";

export function positionFromStyle(style: Record<string, unknown> | null | undefined): SubtitlePosition {
  const p = style?.position;
  return p === "top" || p === "center" || p === "bottom_third" ? p : "auto";
}

/** Monta o subtitle_style enviado ao worker (sem `position` quando é automático). */
/** "auto": não legenda se o vídeo já tiver legenda embutida; "on": sempre; "off": nunca. */
export type CaptionsMode = "auto" | "on" | "off";

export function buildSubtitleStyle(
  template: TemplateId,
  position: SubtitlePosition,
  captions: CaptionsMode = "auto",
  intensity?: Intensity
): Record<string, unknown> {
  const style: Record<string, unknown> = position === "auto" ? { template } : { template, position };
  if (captions !== "auto") style.captions = captions;
  if (intensity) style.intensity = intensity;
  return style;
}

// Intensidade da edição dinâmica (espelho de services/media-worker/modules/dynamic_editor.py).
export type Intensity = "clean" | "dynamic" | "insane" | "fasttrack" | "retencao";

export const INTENSITIES: { id: Intensity; label: string; description: string; features: string[] }[] = [
  {
    id: "clean",
    label: "Clean",
    description: "Corte limpo e elegante: tira as pausas, zoom lento e cor suave.",
    features: ["Pausas > 0,3s cortadas", "Ken Burns sutil", "3 palavras gigantes", "Color grade suave"],
  },
  {
    id: "dynamic",
    label: "Dynamic",
    description: "O padrão viral: micro-cortes a cada 2-4s, ênfase com zoom, SFX e cold open.",
    features: ["Punch-in/out a cada 2-4s", "Zoom-punch + flash nas palavras-chave", "Emojis + whoosh/ding/boom", "Cold open + loop"],
  },
  {
    id: "insane",
    label: "Insane",
    description: "Estilo edit agressivo: shake, flashes, speed ramp e corte no beat.",
    features: ["Micro-cortes a cada 2-3s no beat", "Shake + flash em toda ênfase", "Speed ramp nas ações", "Vinheta + grade forte"],
  },
  {
    id: "fasttrack",
    label: "Fast-track",
    description: "Hype de lançamento: troca visual a cada 2-2,5s, punch-in de 115% e loop no final.",
    features: ["100% ↔ 115% a cada 2-2,5s", "Pausas < 0,35s mantidas", "Folga -0,08s / +0,12s na fala", "Loop fim → gancho"],
  },
  {
    id: "retencao",
    label: "Retenção",
    description: "As 5 camadas: cold open do pico do final, pausas ≤ 0,15s, split 40/60 com punch-in por região, legenda karaokê e loop.",
    features: ["Cold open 1,5-2,5s do final + loop", "Pausas ≤ 0,15s, estímulo a cada 2-3s", "Punch-in 112-122% (rosto e jogo)", "Riser / sub-bass / pop"],
  },
];

// Intensidade padrão de cada template (igual ao worker).
export const TEMPLATE_INTENSITY: Record<TemplateId, Intensity> = {
  hormozi_pink: "dynamic",
  gta_vice_city: "insane",
  mrbeast_yellow: "insane",
  gta_green_money: "dynamic",
  minimal_clean: "clean",
  gta_hype: "fasttrack",
  gta_retencao: "retencao",
};

export function intensityFromStyle(style: Record<string, unknown> | null | undefined): Intensity {
  const i = style?.intensity;
  if (i === "clean" || i === "dynamic" || i === "insane" || i === "fasttrack" || i === "retencao") return i;
  return TEMPLATE_INTENSITY[templateFromStyle(style)];
}

export const B_ROLL_CATEGORIES = ["GTA 6", "Subway Surfers", "Minecraft", "Satisfying", "Other"] as const;
