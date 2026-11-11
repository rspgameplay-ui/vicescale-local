import { type ClassValue, clsx } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatDuration(seconds: number | null | undefined): string {
  if (!seconds || Number.isNaN(seconds)) return "0:00";
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

export function viralScoreColor(score: number | null | undefined): string {
  if (!score) return "text-zinc-500";
  if (score >= 80) return "text-pink-500";
  if (score >= 60) return "text-yellow-400";
  return "text-zinc-400";
}
