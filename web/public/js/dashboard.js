// P67: quota display comes from reported windows; missing measurements stay absent.
export function quotaWindows(usage = {}) {
  const windows = Array.isArray(usage.quota_windows) ? usage.quota_windows :
    [{window:'weekly',pct:usage.week_pct,at:usage.week_at,stale:usage.week_stale,expired:usage.week_expired,account:usage.week_account,session:usage.week_session,tasks:usage.week_tasks,passed:usage.week_passed},{window:'5h',pct:usage.five_hour_pct,at:usage.h5_at,stale:usage.h5_stale,expired:usage.h5_expired}];
  return windows.filter(x => x && ['weekly','daily','monthly','5h'].includes(x.window) && Number.isFinite(x.pct))
    .slice(0,2).map(x => ({window:x.window,pct:Math.max(0,Math.min(100,x.pct)),
      // P433: when the reading was measured (unix s) and whether a confirmed limit made it stale
      ...(Number.isFinite(x.at) && x.at > 0 ? {at:x.at} : {}), ...(x.stale === true ? {stale:true} : {}), ...(x.expired === true ? {expired:true} : {}),   // P565 追加 B
      ...((x.stale === true || x.tasks) && x.account ? {account:x.account, ...(typeof x.session === 'string' ? {session:x.session} : {})} : {}),
      ...(x.tasks && x.account ? {tasks:x.tasks} : {}), ...(x.passed === true ? {passed:true} : {}),   // vr-1224
      // P340 D: a provider window may carry its own reset (unix s) — Kimi / Ark / Bailian Coding Plan usage
      ...(Number.isFinite(x.reset) && x.reset > 0 ? {reset:x.reset} : {})}));
}
