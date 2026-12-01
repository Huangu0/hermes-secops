import tailwindcss from '@tailwindcss/vite';
import vue from '@vitejs/plugin-vue';
import fs from 'fs';
import path from 'path';
import { defineConfig } from 'vite';

export default defineConfig(() => {
  return {
    plugins: [
      vue(),
      tailwindcss(),
      // Copies src/assets into dist/ so root-relative URLs like
      // "/src/assets/images/..." still resolve in production builds. Do not remove.
      {
        name: 'copy-unbundled-src-assets',
        apply: 'build',
        closeBundle(error?: Error): void {
          if (error) {
            return;
          }
          const distDir = path.resolve(import.meta.dirname, 'dist');
          const srcAssets = path.resolve(import.meta.dirname, 'src/assets');
          const distAssets = path.resolve(distDir, 'src/assets');
          if (fs.existsSync(distDir) && fs.existsSync(srcAssets)) {
            fs.cpSync(srcAssets, distAssets, { recursive: true, force: true });
          }
        },
      },
      // Prevent /@vite/client from opening a WebSocket to unreachable port 24678
      // when HMR/WS is disabled in middleware preview mode, while preserving
      // updateStyle/removeStyle/createHotContext exports needed by Vue & CSS.
      {
        name: 'disable-vite-client-ws',
        apply: 'serve',
        enforce: 'post',
        transform(code: string, id: string) {
          if (id.includes('vite/dist/client/client.mjs')) {
            return {
              code: code.replace(
                /transport\.connect\(createHMRHandler\(handleMessage\)\);?/,
                '/* Vite HMR WebSocket disabled in preview mode */'
              ),
              map: null,
            };
          }
        },
      },
    ],
    resolve: {
      alias: {
        '@': path.resolve(import.meta.dirname, '.'),
      },
    },
    build: {
      assetsInlineLimit: 16384,
      chunkSizeWarningLimit: 1500,
    },
    server: {
      allowedHosts: true,
      ws: false,
      hmr: false,
      watch: process.env.DISABLE_HMR === 'true' ? null : {},
      proxy: {
        '/api': {
          target: `http://127.0.0.1:${process.env.FASTAPI_PORT || 18080}`,
          changeOrigin: true,
        },
        '/ws': {
          target: `ws://127.0.0.1:${process.env.FASTAPI_PORT || 18080}`,
          ws: true,
        },
      },
    },
    preview: {
      allowedHosts: true,
      proxy: {
        '/api': {
          target: `http://127.0.0.1:${process.env.FASTAPI_PORT || 18080}`,
          changeOrigin: true,
        },
        '/ws': {
          target: `ws://127.0.0.1:${process.env.FASTAPI_PORT || 18080}`,
          ws: true,
        },
      },
    },
  };
});
