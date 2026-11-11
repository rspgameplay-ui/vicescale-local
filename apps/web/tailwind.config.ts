import type { Config } from "tailwindcss";

const config: Config = {
  darkMode: "class",
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        background: "#09090b",
        foreground: "#fafafa",
        border: "#27272a",
        card: "#0f0f12",
        muted: "#71717a",
        primary: {
          DEFAULT: "#ec4899",
          foreground: "#fafafa",
        },
        accent: {
          DEFAULT: "#be185d",
          foreground: "#fafafa",
        },
      },
      backgroundImage: {
        "pink-glow": "radial-gradient(circle at 50% 0%, rgba(236,72,153,0.25), transparent 60%)",
        "pink-gradient": "linear-gradient(135deg, #ec4899 0%, #e11d48 100%)",
      },
      boxShadow: {
        glow: "0 0 40px rgba(236,72,153,0.35)",
      },
      borderRadius: {
        xl: "1rem",
      },
      keyframes: {
        "pulse-glow": {
          "0%, 100%": { opacity: "1" },
          "50%": { opacity: "0.5" },
        },
      },
      animation: {
        "pulse-glow": "pulse-glow 2s ease-in-out infinite",
      },
    },
  },
  plugins: [require("tailwindcss-animate")],
};

export default config;
