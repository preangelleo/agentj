// One playback engine for replies and learning cards. Browser playback uses only local voices.
// The paired Host handles opted-in external synthesis, cached audio, and optional reply shortening.
import { RelayMD } from './md.js';
import { speechAudio, speechScript } from './api.js';
import { speakComponent } from './components.js';
import { actionFor } from './actbtn.js';
let prefs = {};
let sharedPrefs = null;
export function configureSharedSpeech(value) {
  const models = Array.isArray(value?.models) ? value.models : [];
  const model = models.find(item => item?.id === value.model) || models[0];
  const next = value && ['phone', 'elevenlabs', 'volcengine'].includes(value.provider) ? {
    command: value.command === true, hints: JSON.stringify(value.voice_hints || {}),
    provider: value.provider, voice: value.voice?.id || '', legacyReply: value.legacy_reply === true,
    compress: value.compress !== false, model: value.model_unavailable ? '' : model?.id || ''
  } : null;
  // A model refresh changes the next reply. It cannot invalidate an active passage.
  const changed = next?.provider !== sharedPrefs?.provider || next?.voice !== sharedPrefs?.voice
    || next?.legacyReply !== sharedPrefs?.legacyReply
    || next?.command !== sharedPrefs?.command || next?.hints !== sharedPrefs?.hints;
  sharedPrefs = next;
  return changed;
}
function voiceId() {
  return sharedPrefs?.provider === 'phone' ? sharedPrefs.voice : prefs.tts?.phone_voice;
}
export function configureSpeech(value) {
  const tts = p => JSON.stringify(Object.entries(p?.tts || {}).sort(([a], [b]) => a.localeCompare(b)));
  const changed = tts(prefs) !== tts(value);
  prefs = value || {};
  return changed;
}
export const speechPreferences=()=>prefs;
export const speechFailureWhy = (error) => {
  if(error?.name==='NotAllowedError' || error?.error==='not-allowed') return 'tap_play';
  const why=error?.why || error?.message;
  if (why==='offline' || why==='missing') return 'not_ready';
  if (why==='timeout') return 'network';
  return ['custom_tts','unsafe_text','novoice','empty','unsupported','engine','missing_key','provider_rejected','provider_busy','provider_unavailable','network','busy','not_ready','too_long'].includes(why)?why:'engine';
};

/** Failures this device's own voice may cover. The rest needs the owner (a key, credit, private or too long text, a tap). */
const HOST_DOWN = new Set(['custom_tts', 'engine', 'network', 'not_ready', 'busy', 'provider_busy', 'provider_unavailable']);

/** P208: does this reading go through the spoken rewrite? auto = only for a local model / cloud voice (never the free phone path). */
export function spokenOn(p = prefs) {
  const s = p.tts?.spoken;
  if (s === 'on' || s === 'off') return s === 'on';
  return p.tts?.mode === 'cloud' || (p.tts?.mode === 'host' && p.tts?.provider === 'command');
}

export const supported = () => typeof window.speechSynthesis === 'object' && typeof window.SpeechSynthesisUtterance === 'function';

/** Markdown → the sentences to read (no code blocks, no link targets, no table rules). */
export function speakText(md) {
  const out = [];
  const walk = (nodes) => {
    for (const n of nodes || []) {
      if (!n || typeof n !== 'object') continue;
      if (typeof n.text === 'string') { out.push(n.text); continue; }
      if (n.tag === 'pre') { if (n.lang === 'agentj') out.push('\n' + speakComponent(n.code) + '\n'); continue; }
      const face = n.tag === 'rset' && actionFor(n.loc)?.face;   // a settings button is read by its own name
      if (face) { out.push(face.label[globalThis.AJLang?.get?.() === 'en' ? 'en' : 'zh']); continue; }
      if (n.tag === 'br') { out.push('\n'); continue; }
      walk(n.children);
      if (/^(p|h\d|li|blockquote|tr|hr)$/.test(n.tag)) out.push('\n');
      if (n.tag === 'td' || n.tag === 'th') out.push('\uff0c');
    }
  };
  try { walk(RelayMD.parse(String(md || ''))); } catch { out.push(String(md || '')); }
  return out.join('').replace(/[ \t]+/g, ' ').replace(/\n{2,}/g, '\n').trim();
}
export const langOf = (s) => ((s.match(/[\u3400-\u9fff]/g) || []).length > s.length * 0.15 ? 'zh' : 'en');

/** Split into utterances ≤ 180 characters on sentence ends (long utterances stall some engines). */
export function chunks(text) {
  const parts = text.split(/(?<=[\u3002\uff01\uff1f!?\uff1b;\n]|\.\s)/);
  const out = [];
  let cur = '';
  for (const p of parts) {
    if ((cur + p).length > 180 && cur) { out.push(cur); cur = ''; }
    cur += p;
    while (cur.length > 180) { out.push(cur.slice(0, 180)); cur = cur.slice(180); }
  }
  if (cur.trim()) out.push(cur);
  return out.map((x) => x.trim()).filter(Boolean);
}

export function localVoice(lang) {
  const vs = (window.speechSynthesis.getVoices() || []).filter((v) => v.localService === true);
  const want = lang === 'zh' ? /^(zh|cmn)/i : /^en/i;
  const id = voiceId();
  if (id) { const selected = vs.find(v => v.name === id || v.voiceURI === id); if (selected) return selected; }
  return vs.find((v) => want.test(v.lang) && v.default) || vs.find((v) => want.test(v.lang)) || null;
}

// iOS can report no voices until voiceschanged. Bound the wait and remove the listener.
export function waitForVoices(timeout=1500) {
  const ss=window.speechSynthesis;
  if((ss.getVoices()||[]).length) return Promise.resolve();
  return new Promise(resolve=>{
    const done=()=>{clearTimeout(timer);ss.removeEventListener?.('voiceschanged',changed);resolve();};
    const changed=()=>{if((ss.getVoices()||[]).length)done();};
    const timer=setTimeout(done,timeout);
    ss.addEventListener?.('voiceschanged',changed);changed();
  });
}

/** One player, keyed by reply or learning passage. Each state change is scoped to that key. */
export class Speaker {
  constructor(onState, onNotice = () => {}) {
    this.onState = onState;
    this.onNotice = onNotice;
    this.fallbackNotices = new Set();
    this.passage = null;    // what a host reading would fall back to: {words, loop, script}
    this.native = false;    // this passage is a host reading that this device's own voice took over
    try { window.speechSynthesis?.getVoices?.(); } catch { /* asks a phone to load its voices before the first tap */ }
    this.id = null;
    this.st = 'idle';
    this.gen = 0;
  }
  state(id) { return id === this.id ? this.st : 'idle'; }
  set(id, st, why) {
    if (id === this.id) this.st = st;
    this.onState(id, st, why);
  }
  /** Drop every sound and pending request. The passage keeps its id and state: a fallback goes on under both. */
  release() {
    this.gen++;
    this.passage = null;
    this.native = false;
    this.audioRequest?.abort();
    this.audioRequest = null;
    clearTimeout(this.startTimer);
    this.utterance = this.restartUtterance = null;
    if (this.audio) {
      this.audio.onended = this.audio.onerror = null;
      this.audio.pause();
      this.audio.loop = false;
      this.audio.removeAttribute('src');
      this.audio.load?.();
    }
    if (this.url) { URL.revokeObjectURL(this.url); this.url = null; }
    if (this.unlockUrl) { URL.revokeObjectURL(this.unlockUrl); this.unlockUrl = null; }
    try { window.speechSynthesis.cancel(); } catch { /* nothing playing */ }
  }
  stop() {
    const id = this.id;
    this.release();
    this.id = null;
    this.st = 'idle';
    if (id !== null) this.onState(id, 'idle');
  }
  /** The connection to the host ended. A reading this device does itself goes on, and one still waiting for the host
   *  hears about it from its own request and falls back; anything else stops, as before. */
  offline() {
    if (this.id !== null && !this.native && !(this.audioRequest && this.passage?.words)) this.stop();
  }
  unlock() {
    if (typeof Audio !== 'function') return;
    this.audio ||= new Audio();
    if (this.unlocked || this.url || this.unlockUrl) return;
    this.audio.muted = true;
    const silence = 'UklGRsQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YaAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA';
    const url = this.unlockUrl = URL.createObjectURL(new Blob([Uint8Array.from(atob(silence), c => c.charCodeAt(0))], { type: 'audio/wav' }));
    this.audio.src = url;
    // A touch's pointerdown is no gesture yet, so play() is refused there: let the click that follows try again.
    const refused = () => { if (this.unlockUrl === url) { URL.revokeObjectURL(url); this.unlockUrl = null; } };
    try { this.audio.play()?.then(() => { this.unlocked = true; }, refused); } catch { /* try actual audio below */ }
  }
  /** On a tap anywhere, for replies that are read without a tap of their own: both the player and this device's voices. */
  unlockAuto() {
    this.unlock();
    if (this.id !== null || !supported()) return;
    const ss = window.speechSynthesis, zh = globalThis.AJLang?.get?.() !== 'en';
    for (const lang of zh ? ['zh', 'en'] : ['en', 'zh']) this.warmNativeSpeech(ss, lang);
  }
  warmNativeSpeech(ss, lang) {
    if (this.nativeWarmed || ss.speaking || ss.pending || window.navigator?.userActivation?.isActive === false) return;
    const voice = localVoice(lang);
    if (!voice) return;
    try {
      // iOS keeps speech enabled after the first speak on a gesture. Prime before awaiting a rewrite.
      const probe = new window.SpeechSynthesisUtterance('.');
      probe.voice = voice;
      if (probe.voice?.localService !== true) return;
      probe.lang = voice.lang;
      probe.volume = 0;
      ss.speak(probe);
      ss.cancel();
      this.nativeWarmed = true;
    } catch { /* If a voice appeared too late, the prepared-script retry below needs only a tap. */ }
  }
  fail(id, why) {
    if (why !== 'tap_play') this.stop();
    this.set(id, 'failed', why);
  }
  /** The host or its speech service is out of reach, or sent audio that does not play: this device's own voice reads the
   *  same passage. The host gets no second request, so nothing is synthesised (or billed) again. */
  async hostFailed(id, error) {
    const why = speechFailureWhy(error), passage = this.passage;
    if (!passage?.words || !HOST_DOWN.has(why) || !supported()) return this.fail(id, why);
    this.release();
    this.native = true;
    const generation = this.gen;
    if (this.st !== 'gen') this.set(id, 'gen');
    const ss = window.speechSynthesis;
    if (!(ss.getVoices() || []).length) await waitForVoices();
    if (generation !== this.gen) return;
    const text = passage.script || passage.words(), voice = text?.trim() && localVoice(langOf(text));
    if (!voice) return this.fail(id, why);
    if (!this.hostNoticed) { this.hostNoticed = true; this.onNotice('host_fallback'); }
    this.speakNative(id, text, voice, passage.loop);
  }
  async playAudio(id) {
    const gen = this.gen;
    try {
      this.audio.muted = false;
      await this.audio.play();
      if (gen === this.gen && !this.audio.paused) this.set(id, 'playing');
    } catch (error) {
      // A quick pause also rejects play(): that is the owner's own tap.
      if (gen === this.gen && !(error?.name === 'AbortError' && this.st === 'paused')) await this.hostFailed(id, error);
    }
  }
  /** `words()` gives the passage's own text; without it (nothing to read here) a failure is only reported. */
  async hostTap(id, { loop = false, shared = false, text, cardKind, trigger, command, words } = {}) {
    if (this.id === id && this.audio && this.url) {
      if (this.audio.paused) return this.playAudio(id);
      if (!loop && shared) return this.stop();
      this.audio.pause();
      this.set(id, 'paused');
      return;
    }
    this.stop();
    this.id = id;
    if (typeof Audio !== 'function') return this.fail(id, 'unsupported');
    this.unlock();
    // A fallback speaks after a network wait, when this tap no longer counts: prime this device's voices now.
    if (words && supported()) this.warmNativeSpeech(window.speechSynthesis, langOf(words()));
    this.set(id, 'gen');
    const generation = this.gen;
    const passage = this.passage = { words, loop };
    try {
      this.audioRequest = window.AbortController && new window.AbortController();
      const blob = await speechAudio(id, { shared, text, cardKind, trigger, command, signal: this.audioRequest?.signal,
        onScript: script => { passage.script = script; } });
      if (generation !== this.gen) return;
      this.audioRequest = null;
      this.url = URL.createObjectURL(blob);
      this.audio.src = this.url;
      this.audio.loop = loop;
      if (this.unlockUrl) { URL.revokeObjectURL(this.unlockUrl); this.unlockUrl = null; }
      this.audio.onended = () => { if (generation === this.gen) this.stop(); };
      // While paused nothing may start by itself: the resuming play() reports the same fault.
      this.audio.onerror = () => { if (generation === this.gen && this.st !== 'paused') this.hostFailed(id, { why: 'engine' }); };
      await this.playAudio(id);
    } catch (error) {
      if (generation === this.gen) await this.hostFailed(id, error);
    }
  }
  /** Learning cards pass literal text and loop. Reply cards pass Markdown and a history turn ID. */
  async tap(id, words, { raw = false, loop = false, cardKind = raw ? 'learning' : 'reply', trigger = 'manual' } = {}) {
    const notification = typeof id === 'string' && id.startsWith('notification-');
    const shared = !notification && !!sharedPrefs && (raw || !sharedPrefs.legacyReply);
    const command = shared && sharedPrefs.command;
    const host = shared ? command || sharedPrefs.provider !== 'phone' : !raw && !notification && prefs.tts?.mode && prefs.tts.mode !== 'phone';
    if (this.id === id && this.st === 'gen') return this.stop();
    if (host && !(this.native && this.id === id)) {
      return this.hostTap(id, { loop, shared, cardKind, trigger, command, text: raw ? words : undefined,
        words: () => (raw ? words : speakText(words)) });
    }
    if (!supported()) { this.onState(id, 'failed', 'unsupported'); return; }
    const ss = window.speechSynthesis;
    if (this.id === id) {
      if (this.st === 'failed' && this.restartUtterance) { this.restartUtterance(); return; }
      if (this.st === 'playing') {
        if (shared && !loop) return this.stop();
        this.set(id, 'paused');
        ss.pause();
        return;
      }
      if (this.st === 'paused') {
        this.set(id, 'playing');
        if (this.utterance) ss.resume();
        else { ss.resume(); this.restartUtterance?.(); }
        return;
      }
    }
    this.stop();
    let text = raw ? words : speakText(words);
    if (!text?.trim()) { this.onState(id, 'failed', 'empty'); return; }
    this.id = id;
    this.set(id, 'gen');
    const generation = this.gen;
    if (!raw && !notification && id != null && (shared ? sharedPrefs.compress && sharedPrefs.model : spokenOn())) {
      this.warmNativeSpeech(ss, langOf(text));
      const script = await speechScript(id, { shared });
      if (generation !== this.gen) return;
      if (script) text = script;
    }
    const lang = langOf(text);
    if (!(ss.getVoices() || []).length) await waitForVoices();
    if (generation !== this.gen) return;
    const voice = localVoice(lang);
    if (!voice) return this.fail(id, 'novoice');
    const selected = voiceId();
    const fallback = selected ? voice.name !== selected && voice.voiceURI !== selected : !shared && !!prefs.tts?.voice;
    const notice = selected || prefs.tts?.voice;
    if (fallback && !this.fallbackNotices.has(notice)) {
      this.fallbackNotices.add(notice);
      this.onNotice('voice_fallback');
    }
    this.speakNative(id, text, voice, loop);
  }
  /** Read `text` with a voice of this device, under the current passage. */
  speakNative(id, text, voice, loop) {
    const ss = window.speechSynthesis, generation = this.gen;
    const parts = chunks(text);
    let at = 0;
    const next = () => {
      if (generation !== this.gen || this.st === 'paused') return;
      if (at === parts.length) {
        if (!loop) return this.stop();
        at = 0;
      }
      if (this.st === 'failed') this.set(id, 'gen');
      const utterance = new window.SpeechSynthesisUtterance(parts[at]);
      this.utterance = utterance;
      const active = () => generation === this.gen && this.utterance === utterance;
      // A browser can otherwise fall back to a network voice when a native voice object is stale.
      try { utterance.voice = voice; } catch { return this.fail(id, 'novoice'); }
      if (utterance.voice?.localService !== true) return this.fail(id, 'novoice');
      utterance.lang = voice.lang;
      utterance.rate = prefs.tts?.rate || 1;
      utterance.onstart = () => {
        if (!active()) return;
        clearTimeout(this.startTimer);
        if (this.st !== 'paused') this.set(id, 'playing');
      };
      utterance.onend = () => {
        if (!active()) return;
        clearTimeout(this.startTimer);
        this.utterance = null;
        at++;
        next();
      };
      utterance.onerror = error => {
        if (!active()) return;
        clearTimeout(this.startTimer);
        this.utterance = null;
        this.fail(id, speechFailureWhy(error));
      };
      // WebKit can drop speak() silently if the first local voice arrived after the gesture.
      // Keep the prepared passage so the next trusted tap can start it directly.
      this.startTimer = setTimeout(() => {
        if (!active()) return;
        if (ss.speaking) { utterance.onstart(); return; }
        this.utterance = null;
        ss.cancel();
        this.fail(id, 'tap_play');
      }, 2500);
      try { ss.speak(utterance); } catch (error) { utterance.onerror(error); }
    };
    this.restartUtterance = next;
    next();
  }
}
