"use client";

import { Flame, Rocket, Sparkles, Target, Zap } from "lucide-react";

import { INTENSITIES, type Intensity } from "@/lib/templates";
import { cn } from "@/lib/utils";

const ICONS: Record<Intensity, typeof Zap> = { clean: Sparkles, dynamic: Zap, insane: Flame, fasttrack: Rocket, retencao: Target };

/** Nível de edição dinâmica: jump cuts, ênfase (zoom/flash/SFX/emoji), speed ramp, cold open e loop. */
export function IntensityPicker({
  value,
  onChange,
  compact = false,
}: {
  value: Intensity;
  onChange: (i: Intensity) => void;
  compact?: boolean;
}) {
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
      {INTENSITIES.map((it) => {
        const Icon = ICONS[it.id];
        const active = value === it.id;
        return (
          <button
            key={it.id}
            type="button"
            onClick={() => onChange(it.id)}
            title={it.description}
            className={cn(
              "flex flex-col gap-1.5 rounded-lg border p-2.5 text-left transition-all",
              active
                ? "border-pink-500/60 bg-gradient-to-br from-pink-500/15 to-rose-600/10 shadow-[0_0_18px_-6px_#ec4899]"
                : "border-zinc-800 hover:border-zinc-600"
            )}
          >
            <span className={cn("flex items-center gap-1.5 text-xs font-semibold", active ? "text-pink-300" : "text-zinc-300")}>
              <Icon className="h-3.5 w-3.5" />
              {it.label}
            </span>
            {!compact && (
              <>
                <span className="text-[10px] leading-snug text-zinc-500">{it.description}</span>
                <ul className="space-y-0.5">
                  {it.features.map((f) => (
                    <li key={f} className="text-[10px] text-zinc-400">
                      · {f}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </button>
        );
      })}
    </div>
  );
}
