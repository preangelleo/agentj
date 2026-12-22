// What each registered reply button runs (button-registry.json `handler` → the page's own function, shared with Settings).
import { offerLocalSetup } from './pkassist.js';
import { approve, canAssert } from './faceid.js';
import { unb64u } from '../proto/wire.js';
import { repairDirect, resetDirect, reopenDirect } from './rescue.js';
import { reconnectDirect } from './cmdrun.js';
import { holdDirect, resumeDirect } from './controls.js';
import { refreshDirect, speakDirect, themeDirect, updatesDirect, upgradeDirect } from './settings.js';

export const HANDLERS = Object.freeze({
  'rescue.reopenDirect': reopenDirect, 'rescue.repairDirect': repairDirect, 'rescue.resetDirect': resetDirect,
  'cmdrun.reconnectDirect': reconnectDirect, 'controls.resumeDirect': resumeDirect, 'controls.holdDirect': holdDirect,
  'settings.upgradeDirect': upgradeDirect, 'settings.refreshDirect': refreshDirect, 'settings.themeDirect': themeDirect,
  'settings.speakDirect': speakDirect, 'settings.updatesDirect': updatesDirect,
});
/** The host's own challenge → the system sheet, no sheet of ours first. null = this key lives elsewhere (its own notice shows). */
export async function passkey(res) {
  if (offerLocalSetup(res.fa_s)) return null;
  if (typeof res.fa !== 'string' || typeof res.fa_ch !== 'string' || !canAssert()) throw new Error('passkey_failed');
  return approve(unb64u(res.fa_ch), res.fa);
}
