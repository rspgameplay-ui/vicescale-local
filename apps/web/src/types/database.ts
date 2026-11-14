export type ProjectType = "auto_clipper" | "faceless_generator" | "dubbing_translator";
export type ProjectStatus = "draft" | "processing" | "completed" | "failed";
export type LayoutMode = "split_screen" | "smart_face_crop" | "faceless_broll";
export type ClipStatus =
  | "queued"
  | "downloading"
  | "transcribing"
  | "analyzing_ai"
  | "cloning_voice"
  | "tracking_faces"
  | "rendering_ffmpeg"
  | "generating_thumb"
  | "completed"
  | "failed";
export type TtsEngine = "xtts_v2" | "f5_tts" | "kokoro" | "edge_tts";
export type BRollCategory = "GTA 6" | "Subway Surfers" | "Minecraft" | "Satisfying" | "Other";
export type PublishPlatform = "tiktok" | "youtube_shorts" | "instagram_reels" | "facebook_reels";
export type PublishStatus = "pending" | "publishing" | "published" | "failed";

export interface Project {
  id: string;
  name: string;
  project_type: ProjectType;
  status: ProjectStatus;
  created_at: string;
  updated_at: string;
}

export interface SourceMedia {
  id: string;
  project_id: string;
  source_url: string | null;
  title: string | null;
  duration: number | null;
  storage_path: string | null;
  transcript_word_json: unknown;
  created_at: string;
}

export interface BRollLibraryItem {
  id: string;
  title: string;
  category: BRollCategory;
  storage_path: string;
  duration: number | null;
  created_at: string;
}

export interface VoiceProfile {
  id: string;
  name: string;
  language: string;
  sample_storage_path: string | null;
  engine: TtsEngine;
  created_at: string;
}

export interface ViralClip {
  id: string;
  project_id: string;
  source_id: string | null;
  title: string | null;
  description: string | null;
  segments_json: { start_time: number; end_time: number; summary?: string }[] | null;
  retention_map: RetentionMap | null;
  hook_text: string | null;
  viral_score: number | null;
  viral_reasoning: string | null;
  start_time: number | null;
  end_time: number | null;
  layout_mode: LayoutMode;
  b_roll_id: string | null;
  voice_profile_id: string | null;
  subtitle_style_json: Record<string, unknown>;
  status: ClipStatus;
  progress_pct: number;
  output_storage_path: string | null;
  thumbnail_path: string | null;
  error_log: string | null;
  created_at: string;
  updated_at: string;
}

export interface ScheduledPost {
  id: string;
  clip_id: string;
  platform: PublishPlatform;
  caption: string | null;
  hashtags: string[] | null;
  scheduled_for: string | null;
  status: PublishStatus;
  published_url: string | null;
  error_log: string | null;
  created_at: string;
}

export const CLIP_STATUS_LABELS: Record<ClipStatus, string> = {
  queued: "Na fila",
  downloading: "Baixando vídeo",
  transcribing: "Transcrevendo",
  analyzing_ai: "Analisando com IA",
  cloning_voice: "Clonando voz",
  tracking_faces: "Rastreando rosto",
  rendering_ffmpeg: "Renderizando",
  generating_thumb: "Gerando thumbnail",
  completed: "Concluído",
  failed: "Falhou",
};

export interface RetentionMap {
  hook: string;
  timeline: { t: number; view: string }[];
  silence_removed_s: number;
  pattern_interrupts: number;
  retention_score: number;
  duration_s?: number;
  audio_ducking?: { start: number; end: number }[];
  voice_separated?: boolean;
  copyright?: { risk_pct: number; reason: string; risky: boolean; music_removed: boolean };
  edit_log?: string[];
  validation?: { duration_s: number; min_required_s: number; duration_ok: boolean; hook_sentence: string; payoff_sentence: string };
}
