import { exerciseDocument } from "./creative-document.mjs";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { designPreview } from "./design-preview";

export default defineConfig(({ mode }) => ({
  base: "./",
  define: { __CREATIVE_EXERCISE__: JSON.stringify(exerciseDocument()) },
  envDir: mode === "design" ? false : undefined,
  envPrefix: mode === "design" ? [] : undefined,
  plugins: [react(), tailwindcss(), ...(mode === "design" ? [designPreview()] : [])],
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
    manifest: true,
  },
  server: {
    host: "127.0.0.1",
    port: 5176,
    strictPort: mode === "design",
    proxy: mode === "design" ? {} : {
      "/api": {
        target: "http://127.0.0.1:18776",
        changeOrigin: true,
      },
    },
  },
}));
