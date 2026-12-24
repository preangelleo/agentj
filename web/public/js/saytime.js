// vr-cloud-send-fast-1224: how long each message took on this phone, in ms from the moment it was handed to the session
// (for words alone: the tap). `sent` = its frame left, `recv` = the computer said it has the frame, `res` = the answer that
// ends the rocket. Numbers only, never the words. The computer writes them next to its own steps (host.log `say_phone`,
// `say_ack`), so a slow one shows where it waited. A computer that never heard of this answers without `ms`: it is told nothing.
const KEEP = 32;
export class SayTimes {
  constructor(now = () => performance.now()) { this.now = now; this.m = new Map(); }
  start(sid) {
    this.m.delete(sid); this.m.set(sid, { t0: this.now(), sent: null, recv: null });
    if (this.m.size > KEEP) this.m.delete(this.m.keys().next().value);
  }
  mark(sid, step) { const x = this.m.get(sid); if (x && x[step] === null) x[step] = Math.round(this.now() - x.t0); }
  /** One frame from the computer → the `say_time` frame that answers it, or null. */
  heard(m) {
    if (m.t === 'say_state' && m.s === 'recv') this.mark(m.sid, 'recv');
    const x = m.t === 'say_res' ? this.m.get(m.sid) : null;
    if (!x) return null;
    this.m.delete(m.sid);
    if (m.ok !== true || !m.ms || typeof m.ms !== 'object') return null;
    return { t: 'say_time', sid: m.sid, sent: x.sent, recv: x.recv, res: Math.round(this.now() - x.t0) };
  }
}
