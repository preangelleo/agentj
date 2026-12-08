// #514b: transport readiness does not imply an attached coding session.
import { t, onLang } from './t.js';
import { registerLayer } from './layers.js';
import { openAuth } from './settings.js';
import { sessionHelpForLink } from './snap.js';

let H = { repair() {}, supported: () => false };
let last = null, previousReason, dismissed = false;
const box = () => document.getElementById('session-help');
const helpKeys = new Map([
  ['new_device', 'sessionHelp.newDevice'],
  ['session_changed', 'sessionHelp.sessionChanged'],
  ['credentials_invalid', 'sessionHelp.credentialsInvalid'],
]);
const agentNames = {claude: 'Claude', codex: 'Codex', opencode: 'OpenCode'};
const offered = (s, reason) => s?.connected && Object.hasOwn(agentNames, s.agent) && (
  helpKeys.has(reason) || (reason !== false && ['down', 'none'].includes(s.status))
);
const actionFor = (reason) => reason === 'credentials_invalid' ? openAuth : H.supported() ? H.repair : null;
function later() { dismissed = true; render(last); }
export function configure(h) {
  H = h;
  document.getElementById('session-repair').addEventListener('click', () => {
    const reason = sessionHelpForLink();
    const action = actionFor(reason);
    if (offered(last, reason) && action) { later(); action(); }
  });
  document.getElementById('session-later').addEventListener('click', later);
  box().addEventListener('click', (e) => { if (e.target === e.currentTarget) later(); });
  registerLayer({ element: box, open: () => !box().hidden, close: later, fallback: () => document.getElementById('setBtn'), trap: false, rank: -8, preserveOutsideFocus: true });
  onLang(() => render(last));
}
export function render(s) {
  last = s;
  const b = box();
  if (!b) return;
  const reason = sessionHelpForLink();
  const wanted = offered(s, reason);
  if (!wanted || reason !== previousReason) dismissed = false;
  previousReason = reason;
  b.hidden = !wanted || dismissed;
  if (b.hidden) return;
  document.getElementById('session-help-text').textContent = t(helpKeys.get(reason) || 'sessionHelp.text', {agent: agentNames[s.agent]});
  document.getElementById('session-repair').hidden = !actionFor(reason);
}
