// vite.config.ts
import { configDefaults, defineConfig } from 'vitest/config'
import react, { reactCompilerPreset } from '@vitejs/plugin-react'
import babel from '@rolldown/plugin-babel'
import tailwindcss from '@tailwindcss/vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    react(),
    // React Compiler. plugin-react 6 runs no Babel of its own, so it needs this plugin.
    babel({ presets: [reactCompilerPreset()] }),
    tailwindcss(),
  ],
  envDir: '../../environments',
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    // e2e/ is run by Playwright (pnpm test:e2e).
    exclude: [...configDefaults.exclude, 'e2e/**'],
  },
})
