import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: "#1c1915",
        muted: "#6d6458",
        line: "#d9d0c0",
        sheet: "#f6f1e7",
        room: "#e7e1d4",
        pine: "#1d5c4d",
        clay: "#a33b24",
      },
      fontFamily: {
        sans: ["var(--font-sans)", "ui-sans-serif", "system-ui", "sans-serif"],
        display: ["var(--font-display)", "Iowan Old Style", "Palatino", "Georgia", "serif"],
      },
      boxShadow: {
        sheet: "0 1px 0 rgba(28,25,21,0.04), 0 24px 50px rgba(74,54,28,0.08)",
      },
    },
  },
  plugins: [],
};

export default config;
