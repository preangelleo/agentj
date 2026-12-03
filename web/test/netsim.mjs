// P0391: a deterministic weak-network simulator — a TCP proxy (node:net) between the page and the fake relay
// (fakehost.mjs). The page connects to the proxy (startFakeHost({advertise: sim.url})); every byte of the WebSocket goes
// through it in both directions, so the page's real WebSocket, timers and reconnect ladder run against a network that
// can be slow, stall, hang without a close, or reset.
//
//   const sim = await startNetSim();                 // listens on 127.0.0.1:<random>
//   const fake = await startFakeHost({ advertise: sim.url });
//   sim.setTarget(fake.relay);                       // ws://127.0.0.1:<port> of the fake relay
//
// Controls (each one applies from the moment it is called):
//   latency(ms)                    every chunk is delayed ms, both directions, order kept
//   lossy({p, stallMs})            TCP never loses bytes, so "loss" is a retransmission stall: each chunk, with probability
//                                  p, holds its direction for stallMs (every later chunk of that direction waits behind it)
//   blackhole({existing, fresh, forever})
//                                  existing: open sockets stay open but nothing is forwarded either way (a zombie: no FIN,
//                                  no RST, no close frame); fresh: connections accepted from now on hang the same way (the
//                                  TCP connect succeeds, the HTTP upgrade never gets an answer). forever: those sockets never
//                                  come back (a network switch / NAT rebinding — the old path is gone); without it the bytes
//                                  are held and delivered on restore() (a short dip on the same path).
//   refuse()                       existing sockets are reset (RST) and new ones are reset on accept
//   restore()                      new connections flow normally; held (non-forever) sockets flush and flow again; forever
//                                  sockets stay dead
//   counters()                     {accepted, destroyed, refused, live, dead, held}
// Not modelled: a lost SYN (the kernel completes the TCP handshake before the proxy sees the socket, so a "hanging connect"
// is a hanging upgrade); TCP keepalive / retransmission timeouts (a dead socket here stays open until a side closes it);
// iOS network-change notifications.
import { createServer, connect } from 'node:net';

export async function startNetSim({ seed = 1 } = {}) {
  // a small deterministic PRNG (mulberry32): the same seed stalls the same chunks
  let rs = seed >>> 0;
  const rand = () => { rs = (rs + 0x6D2B79F5) >>> 0; let t = rs; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  let target = null;
  const cfg = { latency: 0, p: 0, stallMs: 0 };
  let mode = 'flow';                 // for NEW connections: flow | hold | dead | refuse
  const conns = new Set();
  const n = { accepted: 0, destroyed: 0, refused: 0 };

  function pipe(conn, dst, name) {
    // one direction: chunks queued with the time they may leave; in order
    const q = []; let timer = null, last = 0, ended = false;
    const d = {
      name, q,
      push(chunk) {
        if (conn.mode === 'dead') return;                  // forever: the bytes go nowhere
        let due = Math.max(Date.now() + cfg.latency, last);
        if (cfg.p > 0 && rand() < cfg.p) due += cfg.stallMs;
        last = due;
        q.push({ chunk, due });
        d.kick();
      },
      end() { ended = true; d.kick(); },
      kick() {
        if (timer || conn.mode !== 'flow') return;
        if (!q.length) { if (ended && !d.done) { d.done = true; try { dst().end(); } catch { /* gone */ } } return; }
        timer = setTimeout(() => {
          timer = null;
          if (conn.mode !== 'flow') return;
          const t = Date.now();
          while (q.length && q[0].due <= t) { const { chunk } = q.shift(); const s = dst(); if (s && !s.destroyed) s.write(chunk); }
          d.kick();
        }, Math.max(0, q[0].due - Date.now()));
      },
      release() {                                          // held → flow: what waited goes now (order kept)
        const t = Date.now(); for (const x of q) x.due = t; last = t; d.kick();
      },
      stop() { if (timer) clearTimeout(timer); timer = null; q.length = 0; },
    };
    return d;
  }

  function kill(conn, rst) {
    if (conn.gone) return;
    conn.gone = true; conns.delete(conn); n.destroyed++;
    conn.up.stop(); conn.down.stop();
    for (const s of [conn.c, conn.u]) if (s && !s.destroyed) { try { rst && s.resetAndDestroy ? s.resetAndDestroy() : s.destroy(); } catch { /* gone */ } }
  }

  function openUpstream(conn) {
    if (conn.u || !target) return;
    const u = conn.u = connect(target.port, target.host);
    u.setNoDelay(true);
    u.on('data', (b) => conn.down.push(b));
    u.on('end', () => { if (conn.mode !== 'dead') conn.down.end(); });
    u.on('error', () => {});
    u.on('close', () => { if (conn.mode === 'dead') return; if (conn.mode === 'flow') { conn.down.end(); setTimeout(() => kill(conn, false), cfg.latency + cfg.stallMs + 100); } else conn.upClosed = true; });
  }

  const server = createServer({ allowHalfOpen: true, noDelay: true }, (c) => {
    n.accepted++;
    if (mode === 'refuse') { n.refused++; n.destroyed++; try { c.resetAndDestroy(); } catch { c.destroy(); } return; }
    const conn = { c, u: null, mode: mode === 'dead' ? 'dead' : mode === 'hold' ? 'hold' : 'flow', gone: false, born: Date.now() };
    conn.up = pipe(conn, () => conn.u, 'up');
    conn.down = pipe(conn, () => conn.c, 'down');
    conns.add(conn);
    c.on('data', (b) => conn.up.push(b));
    c.on('end', () => { if (conn.mode === 'dead') { kill(conn, false); return; } conn.up.end(); });
    c.on('error', () => {});
    c.on('close', () => { if (conn.mode === 'flow') setTimeout(() => kill(conn, false), cfg.latency + cfg.stallMs + 100); else kill(conn, false); });
    if (conn.mode !== 'dead') openUpstream(conn);
  });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const port = server.address().port;

  function setMode(conn, m) {
    conn.mode = m;
    if (m === 'dead') { conn.up.stop(); conn.down.stop(); }
    if (m === 'flow') { openUpstream(conn); conn.up.release(); conn.down.release(); if (conn.upClosed) { conn.down.end(); } }
  }

  return {
    url: `ws://127.0.0.1:${port}`, port,
    setTarget(url) { const u = new URL(url.replace(/^ws/, 'http')); target = { host: u.hostname, port: Number(u.port) }; },
    latency(ms) { cfg.latency = Math.max(0, ms | 0); },
    lossy({ p = 0, stallMs = 0 } = {}) { cfg.p = p; cfg.stallMs = stallMs; },
    blackhole({ existing = true, fresh = true, forever = false } = {}) {
      if (existing) for (const conn of conns) if (conn.mode !== 'dead') setMode(conn, forever ? 'dead' : 'hold');
      if (fresh) mode = forever ? 'dead' : 'hold';
    },
    refuse() {
      mode = 'refuse';
      for (const conn of [...conns]) { n.refused++; kill(conn, true); }
    },
    restore() {
      mode = 'flow';
      cfg.latency = 0; cfg.p = 0; cfg.stallMs = 0;
      for (const conn of conns) if (conn.mode === 'hold') setMode(conn, 'flow');
    },
    counters() {
      const live = [...conns];
      return { ...n, live: live.filter((c) => c.mode === 'flow').length, dead: live.filter((c) => c.mode === 'dead').length, held: live.filter((c) => c.mode === 'hold').length };
    },
    stop: () => new Promise((r) => { for (const conn of [...conns]) kill(conn, false); server.close(() => r()); }),
  };
}
