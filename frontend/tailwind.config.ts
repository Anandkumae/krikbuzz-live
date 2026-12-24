import type { Config } from "tailwindcss";

const config: Config = {
  darkMode: "class",
  content: [
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    "./hooks/**/*.{js,ts,jsx,tsx,mdx}",
    "./lib/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        canvas: "rgb(var(--bg-canvas) / <alpha-value>)",
        surface: "rgb(var(--bg-surface) / <alpha-value>)",
        subtle: "rgb(var(--bg-subtle) / <alpha-value>)",
        elevated: "rgb(var(--bg-elevated) / <alpha-value>)",
        line: "rgb(var(--border-default) / <alpha-value>)",
        "line-strong": "rgb(var(--border-strong) / <alpha-value>)",
        fg: "rgb(var(--text-primary) / <alpha-value>)",
        "fg-secondary": "rgb(var(--text-secondary) / <alpha-value>)",
        "fg-muted": "rgb(var(--text-muted) / <alpha-value>)",
        accent: "rgb(var(--accent) / <alpha-value>)",
        "accent-hover": "rgb(var(--accent-hover) / <alpha-value>)",
        "accent-subtle": "rgb(var(--accent-subtle) / <alpha-value>)",
        "accent-fg": "rgb(var(--accent-fg) / <alpha-value>)",
        live: "rgb(var(--live) / <alpha-value>)",
        "live-subtle": "rgb(var(--live-subtle) / <alpha-value>)",
        warn: "rgb(var(--warn) / <alpha-value>)",
        "warn-subtle": "rgb(var(--warn-subtle) / <alpha-value>)",
        danger: "rgb(var(--danger) / <alpha-value>)",
        "danger-subtle": "rgb(var(--danger-subtle) / <alpha-value>)",
        six: "rgb(var(--six) / <alpha-value>)",
        "six-subtle": "rgb(var(--six-subtle) / <alpha-value>)",
      },
      fontFamily: {
        sans: [
          "var(--font-inter)",
          "Inter",
          "system-ui",
          "-apple-system",
          "BlinkMacSystemFont",
          "Segoe UI",
          "Roboto",
          "sans-serif",
        ],
      },
      keyframes: {
        "live-dot": {
          "0%, 100%": { opacity: "1" },
          "50%": { opacity: "0.35" },
        },
        "score-tick": {
          "0%": { backgroundColor: "rgb(var(--accent) / 0.14)" },
          "100%": { backgroundColor: "transparent" },
        },
      },
      animation: {
        "live-dot": "live-dot 1.4s ease-in-out infinite",
        "score-tick": "score-tick 0.9s ease-out",
      },
    },
  },
  plugins: [],
};

export default config;
