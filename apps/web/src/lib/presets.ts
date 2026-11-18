// Templates virais: formatos COMPLETOS (layout + legenda + posição + duração +
// quantidade) que já funcionam no feed de GTA 6. Aplicados no Auto-Clipper
// com um clique (/studio/auto-clipper?preset=<id>).
import type { LayoutMode } from "@/types/database";
import type { Intensity, SubtitlePosition, TemplateId } from "@/lib/templates";

export type ViralPreset = {
  id: string;
  name: string;
  tagline: string;
  bestFor: string;
  hookExample: string;
  captionExample: string;
  template: TemplateId;
  position: SubtitlePosition;
  intensity: Intensity; // edição dinâmica: clean | dynamic | insane | fasttrack
  layout: LayoutMode;
  clipMode: "short" | "long";
  maxClips: number;
  bg: string; // gradiente da prévia
};

export const VIRAL_PRESETS: ViralPreset[] = [
  {
    id: "gta-retencao",
    name: "Engenharia de Retenção",
    tagline: "As 5 camadas: pico do final como cold open, pausas ≤ 0,15s, split 40/60 com punch-in e loop perfeito.",
    bestFor: "Streamer com webcam jogando GTA 6 (gameplay + facecam)",
    hookExample: "ELE ACHOU QUE ERA FÁCIL FUGIR NO GTA 6...",
    captionExample: "AQUI É DE VERDADE",
    template: "gta_retencao",
    position: "auto",
    intensity: "retencao",
    layout: "smart_face_crop",
    clipMode: "short",
    maxClips: 6,
    bg: "linear-gradient(160deg,#3a2a00,#0a1a2e 60%,#000)",
  },
  {
    id: "gta-hype-lancamento",
    name: "Hype de Lançamento",
    tagline: "Corte fast-track para o pico do lançamento: gancho em 1,5s, punch-in a cada 2s e loop.",
    bestFor: "Reações e novidades no dia do lançamento de GTA 6",
    hookExample: "O GTA SAIU E...",
    captionExample: "ninguém viu isso",
    template: "gta_hype",
    position: "auto",
    intensity: "fasttrack",
    layout: "smart_face_crop",
    clipMode: "short",
    maxClips: 6,
    bg: "linear-gradient(160deg,#0a3a1c,#1a0a2e 60%,#000)",
  },
  {
    id: "gta-noticia",
    name: "Notícia Bombástica",
    tagline: "Gancho gigante no topo + legenda amarela, estilo canal de notícias de GTA.",
    bestFor: "Vídeos de notícias, vazamentos e anúncios da Rockstar",
    hookExample: "A ROCKSTAR CONFIRMOU ISSO",
    captionExample: "ninguém esperava essa",
    template: "mrbeast_yellow",
    position: "bottom_third",
    intensity: "insane",
    layout: "smart_face_crop",
    clipMode: "short",
    maxClips: 6,
    bg: "linear-gradient(160deg,#3b0a0a,#120404 60%,#000)",
  },
  {
    id: "gta-vice-city",
    name: "Vice City Neon",
    tagline: "Legenda ciano e rosa neon, a cara do trailer de GTA 6.",
    bestFor: "Gameplay, análises de trailer e curiosidades do mapa",
    hookExample: "VOCÊ NÃO REPAROU NISSO",
    captionExample: "olha esse detalhe no fundo",
    template: "gta_vice_city",
    position: "bottom_third",
    intensity: "insane",
    layout: "smart_face_crop",
    clipMode: "short",
    maxClips: 5,
    bg: "linear-gradient(160deg,#ff2e88,#2a0a3d 55%,#00303a)",
  },
  {
    id: "split-hipnotico",
    name: "Split-Screen Hipnótico",
    tagline: "Você em cima, gameplay de GTA embaixo: segura a atenção do início ao fim.",
    bestFor: "Podcasts, reacts e explicações longas (precisa de B-Roll)",
    hookExample: "ISSO MUDA TUDO",
    captionExample: "presta atenção nessa parte",
    template: "hormozi_pink",
    position: "center",
    intensity: "dynamic",
    layout: "split_screen",
    clipMode: "short",
    maxClips: 5,
    bg: "linear-gradient(180deg,#2a0f1e 0 50%,#0d2a1a 50% 100%)",
  },
  {
    id: "hormozi-podcast",
    name: "Corte de Podcast",
    tagline: "3 palavras por vez, destaque rosa e barra de progresso: o clássico que retém.",
    bestFor: "Lives, podcasts e conversas com muita fala",
    hookExample: "ELE FALOU A VERDADE",
    captionExample: "isso aqui é absurdo",
    template: "hormozi_pink",
    position: "bottom_third",
    intensity: "dynamic",
    layout: "smart_face_crop",
    clipMode: "short",
    maxClips: 8,
    bg: "linear-gradient(160deg,#3a0a26,#0b0b0f 70%)",
  },
  {
    id: "dinheiro-verde",
    name: "Dinheiro Verde",
    tagline: "Verde de dinheiro de GTA Online, ideal para golpes, glitches e grana fácil.",
    bestFor: "Dicas de dinheiro, glitches e métodos",
    hookExample: "R$ 10 MILHÕES EM 5 MINUTOS",
    captionExample: "faz exatamente isso aqui",
    template: "gta_green_money",
    position: "bottom_third",
    intensity: "dynamic",
    layout: "smart_face_crop",
    clipMode: "short",
    maxClips: 5,
    bg: "linear-gradient(160deg,#0a3a1c,#04120a 65%,#000)",
  },
  {
    id: "tutorial-webcam",
    name: "Tutorial com Webcam",
    tagline: "Legenda limpa que não tampa a tela: alterna tela, zoom no detalhe e reação.",
    bestFor: "Tutoriais, gameplay comentada e lives com webcam no canto",
    hookExample: "FAZ ISSO ANTES DE JOGAR",
    captionExample: "repara no canto da tela",
    template: "minimal_clean",
    position: "bottom_third",
    intensity: "clean",
    layout: "smart_face_crop",
    clipMode: "short",
    maxClips: 4,
    bg: "linear-gradient(160deg,#1c1c22,#09090b 70%)",
  },
  {
    id: "youtube-longo",
    name: "Vídeo Longo (YouTube)",
    tagline: "Um vídeo de 8 a 10 minutos em blocos, sem enrolação e com transições suaves.",
    bestFor: "Transformar lives e gravações longas em vídeo para o YouTube",
    hookExample: "TUDO SOBRE O MAPA DE GTA 6",
    captionExample: "agora a parte mais importante",
    template: "minimal_clean",
    position: "bottom_third",
    intensity: "clean",
    layout: "smart_face_crop",
    clipMode: "long",
    maxClips: 1,
    bg: "linear-gradient(160deg,#101826,#09090b 70%)",
  },
];

export function getPreset(id: string | null | undefined): ViralPreset | undefined {
  return VIRAL_PRESETS.find((p) => p.id === id);
}
