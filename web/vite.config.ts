import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  // Absolute base: Render Static Site and FastAPI both serve the SPA from `/`, and the index.html
  // rewrite for client routes needs `/assets/*` (a relative `./assets` breaks on nested paths).
  base: '/',
  plugins: [react()],
  server: {
    port: 5173,
    host: true,
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    rollupOptions: {
      output: {
        // Long-lived vendor chunks: better caching and no >500 kB single bundle.
        manualChunks(id: string) {
          if (!id.includes('node_modules')) return undefined;
          if (/[\\/]node_modules[\\/](react|react-dom|scheduler)[\\/]/.test(id)) return 'vendor-react';
          if (id.includes('lightweight-charts') || id.includes('fancy-canvas')) return 'vendor-charts';
          return 'vendor';
        },
      },
    },
  },
});
