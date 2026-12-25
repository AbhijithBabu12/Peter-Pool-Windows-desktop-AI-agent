import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vite';

const BACKEND_URL = 'http://127.0.0.1:8000';

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      '/health': BACKEND_URL,
      '/chat': BACKEND_URL,
      '/agent': BACKEND_URL,
      '/conversations': BACKEND_URL,
      '/memories': BACKEND_URL,
      '/tasks': BACKEND_URL,
      '/reminders': BACKEND_URL,
      '/config': BACKEND_URL,
      '/voice': BACKEND_URL,
    },
  },
});
