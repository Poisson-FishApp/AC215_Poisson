import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The dev server runs in docker compose on port 8080 (the API allows http://localhost:8080).
// VITE_POLLING=true: watch files by polling, since a Windows/macOS bind mount doesn't pass
// file-change events into the container.
export default defineConfig({
    plugins: [react()],
    server: {
        host: true,
        port: 8080,
        strictPort: true,
        watch: process.env.VITE_POLLING === 'true' ? { usePolling: true, interval: 300 } : undefined,
    },
    preview: { port: 8080 },
    test: {
        environment: 'jsdom',
        globals: true,
        setupFiles: './src/test/setup.js',
        css: false,
        // npm run test:coverage → coverage/ (index.html, cobertura-coverage.xml, coverage-summary.json)
        coverage: {
            provider: 'v8',
            include: ['src/**/*.{js,jsx}'],
            exclude: ['src/**/*.test.{js,jsx}', 'src/test/**', 'src/main.jsx'],
            reporter: ['text', 'html', 'cobertura', 'json-summary'],
        },
    },
});
