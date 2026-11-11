// Espelho visual dos templates do worker (services/media-worker/modules/subtitle_engine.py).
// O id é o que vai em `subtitle_style.template`.
export type TemplateId = "hormozi_pink" | "gta_vice_city" | "mrbeast_yellow" | "gta_green_money" | "minimal_clean";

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
  captions: CaptionsMode = "auto"
): Record<string, unknown> {
  const style: Record<string, unknown> = position === "auto" ? { template } : { template, position };
  if (captions !== "auto") style.captions = captions;
  return style;
}

export const B_ROLL_CATEGORIES = ["GTA 6", "Subway Surfers", "Minecraft", "Satisfying", "Other"] as const;
