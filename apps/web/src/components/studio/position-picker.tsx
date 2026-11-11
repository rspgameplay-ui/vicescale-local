"use client";

import type { SubtitlePosition } from "@/lib/templates";
import { cn } from "@/lib/utils";

const OPTIONS: { id: SubtitlePosition; label: string; bar: string }[] = [
  { id: "auto", label: "Automático", bar: "" },
  { id: "top", label: "Em cima", bar: "top-[18%]" },
  { id: "center", label: "No meio", bar: "top-1/2 -translate-y-1/2" },
  { id: "bottom_third", label: "Embaixo", bar: "bottom-[18%]" },
];

export function PositionPicker({
  value,
  onChange,
  compact = false,
}: {
  value: SubtitlePosition;
  onChange: (p: SubtitlePosition) => void;
  compact?: boolean;
}) {
  return (
    <div className="grid grid-cols-4 gap-2">
      {OPTIONS.map((o) => (
        <button
          key={o.id}
          type="button"
          onClick={() => onChange(o.id)}
          title={o.id === "auto" ? "Padrão do template (no Split-Screen fica na divisória)" : o.label}
          className={cn(
            "flex flex-col items-center gap-1.5 rounded-lg border p-2 transition-all",
            value === o.id ? "border-pink-500/60 bg-pink-500/10" : "border-zinc-800 hover:border-zinc-600"
          )}
        >
          {/* Miniatura 9:16 mostrando onde a legenda fica */}
          <div className={cn("relative w-full rounded-sm bg-zinc-800", compact ? "h-10" : "h-16")}>
            {o.id === "auto" ? (
              <span className="absolute inset-0 flex items-center justify-center text-[10px] font-bold text-zinc-500">A</span>
            ) : (
              <span className={cn("absolute left-1/2 h-1.5 w-3/4 -translate-x-1/2 rounded-full bg-pink-400", o.bar)} />
            )}
          </div>
          <span className={cn("text-[10px] font-medium", value === o.id ? "text-pink-300" : "text-zinc-400")}>
            {o.label}
          </span>
        </button>
      ))}
    </div>
  );
}
