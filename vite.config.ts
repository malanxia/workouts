import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import yaml from '@modyfi/vite-plugin-yaml'
import path from 'path'

// Asset URLs are relative in production builds so the same artifact works both
// at a custom domain root (https://workouts.malanxia.com/) and at the GitHub
// project subpath (/workouts/). Set PATH_PREFIX only if an absolute base is
// required (e.g. hosting under a fixed subdirectory).
export default defineConfig(({ command }) => ({
  base: process.env.PATH_PREFIX
    ? `${process.env.PATH_PREFIX}/`
    : command === 'build'
      ? './'
      : '/',
  plugins: [react(), tailwindcss(), yaml()],
  resolve: {
    alias: {
      '@': '/src',
      '@config': path.resolve(__dirname, 'config.yml'),
    },
  },
}))
