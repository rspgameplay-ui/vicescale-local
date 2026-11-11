"use client";

import { TEMPLATES, type TemplateId } from "@/lib/templates";
import { cn } from "@/lib/utils";

export function TemplatePicker({
  value,
  onChange,
}: {
  value: TemplateId;
  onChange: (id: TemplateId) => void;
}) {
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
      {TEMPLATES.map((t) => (
        <button
          key={t.id}
          type="button"
          onClick={() => onChange(t.id)}
          className={cn(
            "group flex flex-col overflow-hidden rounded-lg border text-left transition-all",
            value === t.id ? "border-pink-500/60 shadow-glow" : "border-zinc-800 hover:border-zinc-600"
          )}
        >
          {/* Mini-preview 9:16 do template */}
          <div className="relative flex aspect-[9/12] items-center justify-center bg-gradient-to-b from-zinc-800 to-zinc-950 px-2">
            {t.hookBanner && (
              <span
                className="absolute top-3 rounded-sm px-1.5 py-0.5 text-[9px] font-bold text-white"
                style={{ background: t.hookBg }}
              >
                {t.uppercase ? "VOCÊ NÃO SABIA" : "Você não sabia"}
              </span>
            )}
            <p
              className="text-center text-sm font-black leading-tight text-white"
              style={{ fontFamily: t.font, textShadow: "0 0 3px #000, 0 0 3px #000" }}
            >
              {t.uppercase ? "ISSO NO " : "isso no "}
              <span style={{ color: t.highlight }}>{t.uppercase ? "GTA 6" : "GTA 6"}</span>
            </p>
            {t.progressBar && (
              <span className="absolute bottom-0 left-0 h-1 w-2/5" style={{ background: t.highlight }} />
            )}
          </div>
          <div className="p-2">
            <p className="text-xs font-semibold text-zinc-100">{t.label}</p>
            <p className="line-clamp-2 text-[10px] text-zinc-500">{t.description}</p>
          </div>
        </button>
      ))}
    </div>
  );
}
