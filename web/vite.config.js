import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// The built UI in dist/ is committed, so a clone runs with Python alone: run `npm run build` after changing src/.
export default defineConfig({
  plugins: [react()],
  build: {
    // fixed names: a rebuild changes these files instead of adding new ones (the server sends no cache headers)
    rolldownOptions: {
      output: { entryFileNames: 'assets/[name].js', chunkFileNames: 'assets/[name].js', assetFileNames: 'assets/[name][extname]' },
    },
  },
  // npm run dev: the UI with hot reload at http://127.0.0.1:5173, over the API of `python3 -m mendel serve`
  // (MENDEL_API=http://127.0.0.1:<port> for one started with --port)
  server: { host: '127.0.0.1', proxy: { '/api': process.env.MENDEL_API || 'http://127.0.0.1:8765' } },
});
