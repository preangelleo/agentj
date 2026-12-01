// Card overlays sit above the menu/card history entry. Consume only their own
// pop, before the underlying card and chat Back handlers see it.
let active = null;
let queued = null;
let serial = 0;

function push(entry) {
  try {
    history.pushState({ ajCardOverlay: entry.id }, '');
    active = entry;
  } catch {
    // The keyboard and visible close actions work without a browser entry.
  }
}

// Window is the popstate event target; listener registration order also
// matters for capture listeners. Register before the card page initializes.
if (typeof addEventListener === 'function') addEventListener('popstate', event => {
  if (!active || event.state?.ajCardOverlay === active.id) return;
  const entry = active;
  active = null;
  event.stopImmediatePropagation();
  if (entry.closing) entry.afterClose?.();
  else entry.close();
  if (!active && queued) {
    const next = queued;
    queued = null;
    push(next);
  }
}, true);

export function pushCardOverlay(close) {
  const entry = { id:++serial, close, closing:false };
  if (active) queued = entry; // an immediate reopen while history.back() is still settling
  else push(entry);
  return afterClose => {
    if (queued === entry) queued = null;
    if (active !== entry) { afterClose?.(); return; }
    if (entry.closing) return;
    if (history.state?.ajCardOverlay === entry.id) {
      entry.closing = true;
      entry.afterClose = afterClose;
      history.back();
    } else {
      active = null;
      afterClose?.();
    }
  };
}
