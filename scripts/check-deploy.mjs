import { loadEnv } from 'vite';
import { unstable_readConfig } from 'wrangler';
import { configuredApiOrigin } from '../worker.js';

const { vars } = unstable_readConfig({ config: 'wrangler.jsonc' });
const { VITE_API_BASE_URL } = loadEnv('production', process.cwd());

if (configuredApiOrigin(vars.API_ORIGIN) === "'none'") {
  console.error('Set API_ORIGIN in wrangler.jsonc to the hosted Python API’s HTTPS origin before deploying.');
  process.exitCode = 1;
}
if (VITE_API_BASE_URL?.trim() !== '/api') {
  console.error('Set VITE_API_BASE_URL=/api for the production build.');
  process.exitCode = 1;
}
