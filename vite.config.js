import { defineConfig } from 'vite';

const apiProxy = {
  '^/demo-api(?:/|$)': {
    target: 'http://127.0.0.1:8002',
    changeOrigin: true,
    rewrite: path => path.replace(/^\/demo-api(?=\/|$)/, ''),
  },
  '^/api(?:/|$)': {
    target: 'http://127.0.0.1:8000',
    changeOrigin: true,
    rewrite: path => path.replace(/^\/api(?=\/|$)/, ''),
  },
};

export default defineConfig({
  server: { port: 5173, strictPort: true, proxy: apiProxy },
  preview: { proxy: apiProxy },
});
