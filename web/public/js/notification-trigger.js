import { t } from './t.js';
import { mk } from './ui.js';

export function notificationTrigger(trigger, open, owner) {
  if (!trigger) return null;
  const details = mk('details', 'notification-trigger');
  const summary = mk('summary', 'aj-action aj-action--primary aj-action--sm', t('trigger.why'), 'aj-action', 'dialog');
  details.append(summary);
  const reasons = trigger.kind === 'heartbeat' ? trigger.reasons : trigger.reason ? [trigger.reason] : [];
  const text = reasons.length ? reasons.map(reason => t('trigger.' + reason)).join(' ') : t('trigger.unknown');
  details.append(mk('p', '', text, owner));
  if (reasons.length && (trigger.kind === 'heartbeat' || trigger.ref)) {
    const action = mk('button', 'aj-action aj-action--primary aj-action--sm', t('trigger.openRule'), 'aj-action', 'dialog');
    action.type = 'button';
    action.addEventListener('click', () => open(trigger));
    details.append(action);
  }
  return details;
}

export function focusRule(list, ref) {
  const row = list.querySelector(`[data-id="${CSS.escape(ref)}"]`);
  if (!row) return false;
  row.tabIndex = -1;
  row.focus({ preventScroll: true });
  row.scrollIntoView({ block: 'center' });
  return true;
}
