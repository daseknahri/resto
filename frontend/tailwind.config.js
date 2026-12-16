import defaultTheme from "tailwindcss/defaultTheme";

/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{vue,js,ts,jsx,tsx}",
  ],
  safelist: [
    { pattern: /^grid-cols-(3|4|5|6)$/ },
  ],
  theme: {
    extend: {
      fontFamily: {
        // Arabic fallback inserted before system-ui so RTL text renders correctly
        // without separate utility classes.
        display: ["\"Space Grotesk\"", "\"Noto Sans Arabic\"", ...defaultTheme.fontFamily.sans],
        body: ["\"Space Grotesk\"", "\"Noto Sans Arabic\"", ...defaultTheme.fontFamily.sans],
      },
      // Opacity values the templates actually use (bg-red-500/8, from-slate-950/96,
      // bg-slate-950/82 ...). Tailwind's default scale stops at 5/10/.../95, so
      // every non-scale modifier silently generated NO class: the MenuSelect hero
      // gradient was invalid (white title on white in light theme, live smoke
      // 16 Dec) and hundreds of tinted surfaces were transparent in dark theme.
      opacity: {
        6: "0.06", 7: "0.07", 8: "0.08", 12: "0.12", 14: "0.14", 18: "0.18",
        28: "0.28", 82: "0.82", 84: "0.84", 86: "0.86", 88: "0.88", 92: "0.92",
        96: "0.96", 97: "0.97", 98: "0.98",
      },
      colors: {
        brand: {
          // Hardcoded hex (NOT CSS vars): Tailwind's /opacity syntax (bg-brand-secondary/10,
          // used widely in onboarding) requires a literal color, not a var() reference.
          primary: "#0F766E",
          secondary: "#F59E0B",
          surface: "#0B1C1A",
        },
      },
    },
  },
  plugins: [],
};
