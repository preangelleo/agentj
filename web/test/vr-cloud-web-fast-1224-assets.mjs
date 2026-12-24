// Shared by the vr-cloud-web-fast-1224 tests: the real worker.ts in front of an asset server that behaves like Cloudflare's
// (etag, If-None-Match, HEAD, single ranges, 404), plus a loopback HTTP server around it for browsers.
import { createServer } from 'node:http';
import { createHash } from 'node:crypto';
import { existsSync, readFileSync, statSync } from 'node:fs';
import { extname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { packFiles, publicFiles } from '../pack.mjs';

export const PUBLIC = fileURLToPath(new URL('../public/', import.meta.url));
export const sha = (b) => createHash('sha256').update(b).digest('hex');
const TYPES = { '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json', '.webmanifest': 'application/manifest+json', '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon',
  '.webp': 'image/webp', '.woff2': 'font/woff2', '.mp3': 'audio/mpeg', '.txt': 'text/plain; charset=utf-8', '.md': 'text/markdown; charset=utf-8' };

/** read(path) → Buffer | null. calls = every path the Worker asked for. */
export function assetServer(read) {
  const calls = [];
  return { calls, async fetch(req) {
    const path = decodeURIComponent(new URL(req.url).pathname.slice(1)) || 'index.html';
    calls.push(`${req.method} ${path}`);
    const bytes = read(path);
    if (!bytes) return new Response('missing', { status: 404 });
    const etag = `"${sha(bytes).slice(0, 32)}"`, head = req.method === 'HEAD';
    const headers = { 'content-type': TYPES[extname(path)] || 'application/octet-stream', etag, 'cache-control': 'public, max-age=0, must-revalidate' };
    if (req.headers.get('if-none-match') === etag) return new Response(null, { status: 304, headers });
    const range = /^bytes=(\d+)-(\d*)$/.exec(req.headers.get('range') || '');
    if (range && (!req.headers.has('if-range') || req.headers.get('if-range') === etag)) {
      const from = Number(range[1]), to = Math.min(range[2] ? Number(range[2]) : bytes.length - 1, bytes.length - 1), part = bytes.subarray(from, to + 1);
      return new Response(head ? null : part, { status: 206, headers: { ...headers, 'content-range': `bytes ${from}-${to}/${bytes.length}`, 'content-length': String(part.length) } });
    }
    return new Response(head ? null : bytes, { headers: { ...headers, 'content-length': String(bytes.length) } });
  } };
}
export const fromDir = (dir) => (path) => { const f = join(dir, path); return existsSync(f) && statSync(f).isFile() ? readFileSync(f) : null; };
/** public/ with its twins, as pack.mjs makes them before a deploy (a lighter brotli level: seconds, not the deploy's dozen). */
export async function packedRead(files = publicFiles()) {
  const twins = await packFiles(files, { quality: 5 });
  return (path) => twins.get(path) || files.get(path) || null;
}
export const envFor = (assets, more = {}) => ({ WEB_HOST: 'm.agentj.app', LEGACY_WEB_HOST: 'alpha-web.agentjarvis.net', RELAY_URL: 'wss://relay.agentj.app', LEGACY_RELAY_URL: 'wss://alpha-relay.agentjarvis.net', ASSETS: assets, ...more });

/** The Worker on 127.0.0.1. relay = the fake host's ws:// origin: worker.ts allows wss only, so the page's CSP gets that one source
 *  here. log = [{url, status, encoding, bytes}]. */
export async function workerServer({ handle, read, relay = '' }) {
  const state = { read, log: [] };
  const env = envFor(assetServer((p) => state.read(p)), { WEB_HOST: '127.0.0.1' });
  const server = createServer(async (req, res) => {
    try {
      const chunks = []; for await (const c of req) chunks.push(c);
      const response = await handle(new Request(`http://127.0.0.1:${server.address().port}${req.url}`, { method: req.method, headers: req.headers, body: req.method === 'POST' ? Buffer.concat(chunks) : undefined }), env);
      const headers = Object.fromEntries(response.headers);
      if (relay && headers['content-security-policy']) headers['content-security-policy'] = headers['content-security-policy'].replace('connect-src ', `connect-src ${relay} `);
      const body = Buffer.from(await response.arrayBuffer());
      state.log.push({ url: req.url, status: response.status, encoding: response.headers.get('content-encoding'), bytes: body.length });
      res.writeHead(response.status, headers); res.end(body);
    } catch (e) { if (!res.headersSent) res.writeHead(500); res.end(String(e)); }
  });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  return Object.assign(state, { env, url: `http://127.0.0.1:${server.address().port}/`,
    /** Publish another build: new files and, as on Cloudflare, a new assets binding. */
    publish(next) { state.read = next; env.ASSETS = assetServer((p) => state.read(p)); },
    stop: () => new Promise((r) => { server.closeAllConnections(); server.close(() => r()); }) });
}
