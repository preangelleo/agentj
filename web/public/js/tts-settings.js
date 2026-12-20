import { keysSet } from './api.js';
import { ask1, gen, isReady } from './session.js';
import { open as editText } from './text-editor.js';
import { el, confirmSheet, toast } from './ui.js';
import { t, onLang } from './t.js';

export const TTS_KEYS = ['provider', 'compress', 'model'].map(name => 'voice.tts.shared_' + name);
TTS_KEYS.push('voice.tts.voice_hints');
const KINDS = ['reply', 'poem', 'english'];
const PROVIDERS = ['phone', 'elevenlabs', 'volcengine'];
const SETUP_KEYS = {
  ELEVENLABS_API_KEY: 'elevenlabs',
  VOLCENGINE_TTS_API_KEY: 'volcengine',
  VOLCENGINE_TTS_APP_ID: 'volcengine',
  VOLCENGINE_TTS_ACCESS_KEY: 'volcengine'
};
let hooks, view, savePending = false;
let revision = 0;
let visit = 0;

export function fromHost(value) {
  revision++;
  view = value && Array.isArray(value.providers) && value.providers.includes('phone') ? value : null;
  render();
}

function options(id, items, value) {
  const node = el(id);
  // Keep an open native picker and its focus when an identical view is broadcast.
  if (node.options.length !== items.length || items.some(([key, name], i) => node.options[i].value !== key || node.options[i].text !== name)) {
    node.replaceChildren(...items.map(([key, name]) => new Option(name, key)));
  }
  node.value = value;
}

export function render() {
  el('set-tts-nav').hidden = !view || !hooks?.paired();
  if (!view) return;
  const busy = savePending || !isReady();
  const provider = el('tts-provider');
  const providers = PROVIDERS.filter(name => view.providers.includes(name));
  const command = view.command === true;
  options(provider.id, command ? [['command', t('tts.command')]] : providers.map(name => [name, t('tts.provider.' + name)]),
    command ? 'command' : view.provider);
  provider.disabled = command || busy || providers.length < 2;
  el('tts-provider-note').hidden = command || view.provider === 'phone' || view.legacy_reply === true;
  el('tts-legacy-note').hidden = view.legacy_reply !== true;
  const voice = [view.voice?.name, view.voice?.id].filter(Boolean);
  el('tts-voice').textContent = voice.length ? [...new Set(voice)].join(' · ') : t(view.provider === 'phone' ? 'tts.voiceDefault' : 'tts.voiceUnset');
  if (command) el('tts-voice').textContent = hintLines().join(' · ');
  el('tts-assist').textContent = t(command ? 'tts.editHints' : 'tts.assist');
  el('tts-assist').disabled = busy;
  const imported = !command && (Array.isArray(view.imported) ? view.imported : []).find(row => row?.provider === view.provider);
  el('tts-imported').hidden = !imported;
  el('tts-imported-note').textContent = imported ? t('tts.imported', { source: String(imported.source || '') }) : '';
  el('tts-import-remove').disabled = busy;
  const compress = view.compress !== false;
  const toggle = el('tts-compress');
  toggle.setAttribute('aria-checked', String(compress));
  toggle.disabled = busy;
  const models = Array.isArray(view.models) ? view.models : [];
  el('tts-model-row').hidden = !compress || !models.length;
  el('tts-model-note').hidden = !compress || !!models.length;
  const unavailable = view.model_unavailable === true;
  const choices = [['', t('tts.autoModel')], ...models.map(m => [m.id, m.name])];
  if (unavailable) choices.unshift(['unavailable', t('tts.selectedModelUnavailable')]);
  options('tts-model', choices, unavailable ? 'unavailable' : view.model || '');
  el('tts-model').options[0].disabled = unavailable;
  el('tts-model').disabled = busy;
  const keyButtons = el('tts-keys').querySelectorAll('[data-tts-key]');
  for (const button of keyButtons) {
    const key = button.dataset.ttsKey;
    button.disabled = busy;
    if (key === 'ELEVENLABS_API_KEY') button.textContent = t(providers.includes('elevenlabs') ? 'tts.replaceElevenlabs' : 'tts.setupElevenlabs');
    if (key === 'VOLCENGINE_TTS_API_KEY') button.textContent = t(providers.includes('volcengine') ? 'tts.replaceVolcApi' : 'tts.setupVolcApi');
  }
  el('tts-clear').disabled = busy;
}

export function leave() { visit++; }
export function open() {
  visit++;
  el('tts-status').textContent = '';
  el('set-tts').scrollTop = 0;
  render();
  refresh();
}

async function refresh() {
  if (!view || !isReady()) return;
  const before = revision;
  const connection = gen();
  const m = await ask1({ t: 'tts_status' }, 'tts_status_res', 8000);
  if (m.ok && revision === before && gen() === connection) {
    fromHost(m.view);
    hooks.updatePlayer?.(m.view);
  }
}

export function keySaved(name) {
  if (Object.hasOwn(SETUP_KEYS, name)) refresh();
}

async function save(index, value) {
  savePending = true;
  render();
  try {
    const ok = await hooks.set(TTS_KEYS[index], value);
    if (ok) await refresh();
    else hooks.failed();
    return ok;
  } finally {
    savePending = false;
    render();
  }
}

function hintLines() {
  return KINDS.map(kind => t('tts.hint.' + kind) + ' = ' + (view.voice_hints?.[kind] || ''));
}

function editHints() {
  if (!view?.command) return hooks.assist();
  const connection = gen(), at = visit;
  const labels = KINDS.map(kind => t('tts.hint.' + kind));
  editText({
    title: t('tts.editHints'), trigger: el('tts-assist'), maxLength: 300,
    value: hintLines().join('\n'),
    save: text => {
      if (connection !== gen() || at !== visit || !view?.command || !hooks.active()) {
        toast(t('set.offline'));
        return false;
      }
      const hints = { ...view.voice_hints };
      const lines = text.trim().split('\n');
      for (const [i, kind] of KINDS.entries()) {
        const pair = lines[i]?.split('=').map(s => s.trim());
        if (lines.length !== KINDS.length || pair?.length !== 2 || pair[0] !== labels[i]
          || (pair[1] && !/^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$/.test(pair[1]))) {
          toast(t('tts.badHint'));
          return false;
        }
        hints[kind] = pair[1];
      }
      return save(3, hints);
    }
  });
}

export function configure(callbacks) {
  hooks = callbacks;
  el('tts-provider').addEventListener('change', e => save(0, e.target.value));
  el('tts-compress').addEventListener('click', () => save(1, view?.compress === false));
  el('tts-model').addEventListener('change', e => save(2, e.target.value));
  el('tts-assist').addEventListener('click', editHints);
  for (const button of el('tts-keys').querySelectorAll('[data-tts-key]')) {
    button.addEventListener('click', async () => {
      const at = visit;
      const isCurrent = () => visit === at && hooks.active();
      const result = await keysSet(button.dataset.ttsKey, { isCurrent, scope: 'tts' });
      if (!result.ok && isCurrent()) el('tts-status').textContent = t('tts.keyFailed');
    });
  }
  const hostAction = (id, title, confirm, button, request, done, failed) => el(id).addEventListener('click', async () => {
    const at = visit;
    const message = request();
    if (!message || !await confirmSheet(t(title), t(confirm), t(button))) return;
    if (visit !== at || !hooks.active()) return;
    if (!isReady()) { el('tts-status').textContent = t('set.offline'); return; }
    el('tts-status').textContent = '';
    savePending = true;
    render();
    try {
      const result = await ask1(message, message.t + '_res', 8000);
      if (result.ok && result.view) fromHost(result.view);
      if (visit === at) el('tts-status').textContent = t(result.ok ? done : failed);
    } finally {
      savePending = false;
      render();
    }
  });
  hostAction('tts-clear', 'tts.clearTitle', 'tts.clearConfirm', 'tts.clear', () => ({ t: 'tts_clear' }), 'tts.cleared', 'tts.clearFailed');
  hostAction('tts-import-remove', 'tts.importRemoveTitle', 'tts.importRemoveConfirm', 'tts.importRemove',
    () => view && { t: 'tts_import_remove', provider: view.provider }, 'tts.importRemoved', 'tts.importRemoveFailed');
  onLang(render);
  render();
}
