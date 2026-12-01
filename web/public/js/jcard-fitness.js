import { copyButton } from './copycode.js';
import { close as closeEditor, openText } from './fsedit.js';
import { bindReading, openReading } from './fullscreen-reader.js';
import { glyph } from './icons.js';
import { ask1 } from './session.js';
import { lang, t } from './t.js';
import { confirmSheet, toast } from './ui.js';

const message = (key, values) => t('fitness.' + key, values);
const notice = { session: 'sessionDue', weekly: 'weeklyDue' };
const failure = { conflict: 'conflict', bad_template: 'invalidTemplate', bad_request: 'invalidInput',
  looks_like_a_secret: 'secret', capacity: 'capacity', stopped: 'stopped' };

function node(tag, text, cls) {
  const el = document.createElement(tag);
  el.setAttribute('data-aj-owner', 'aj-wallet');
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}

function action(op, key, fn, cls = '') {
  const button = node('button', message(key), 'fp-action jc-fitness-action' + (cls ? ' ' + cls : ''));
  button.type = 'button';
  button.dataset.fitnessOp = op;
  button.onclick = (e) => fn(e.currentTarget);
  return button;
}

function field(parent, name, type, value, attributes = {}) {
  const label = node('label', message(name));
  const control = node(type === 'select' ? 'select' : 'input', undefined,
    type === 'checkbox' ? 'jc-fitness-checkbox' : 'jc-fitness-control');
  if (type !== 'select') control.type = type;
  control.name = name;
  if (type === 'checkbox') control.checked = value;
  else if (type !== 'select') control.value = value ?? '';
  Object.assign(control, attributes);
  label.append(control);
  parent.append(label);
  return control;
}

function option(control, value, label, selected) {
  const item = node('option', label);
  item.value = value;
  item.selected = String(selected) === String(value);
  control.append(item);
}

function dayLabel(day) {
  return new Intl.DateTimeFormat(lang() === 'zh' ? 'zh-CN' : 'en', { weekday: 'short', timeZone: 'UTC' })
    .format(new Date(Date.UTC(2026, 0, 4 + day)));
}

function dateLabel(date) {
  return new Intl.DateTimeFormat(lang() === 'zh' ? 'zh-CN' : 'en', { month: 'short', day: 'numeric', timeZone: 'UTC' })
    .format(new Date(date + 'T12:00:00Z'));
}

function clockLabel(at, today) {
  return at.startsWith(today) ? at.slice(11, 16) : dateLabel(at.slice(0, 10)) + ' · ' + at.slice(11, 16);
}

function recordMeta(record) {
  return dateLabel(record.date) + ' · ' + message('minutesLabel', { n: record.minutes });
}

export function fitnessNotice(frame) {
  if (typeof frame.id !== 'string' || !Object.hasOwn(notice, frame.kind)) return;
  const active = document.querySelector('body[data-five-page="card"] .jc-body[data-template="fitness"]');
  const advisory = active?.dataset.card === frame.id && active.querySelector('.jc-fitness-advisory');
  if (advisory) advisory.dispatchEvent(new CustomEvent('fitness-due', { detail: frame.kind }));
  if (!advisory || !document.getElementById('fsEd').hidden || !document.getElementById('rd').hidden) {
    toast(message(notice[frame.kind]), 5000);
  }
}

export function drawFitness(box, initial, id, live, icon) {
  let current = initial;
  let selected = initial.current?.scene;
  let pending = false;
  const wrap = node('div', undefined, 'jc-fitness');
  const status = node('p', undefined, 'jc-fitness-status');
  status.setAttribute('role', 'status');
  wrap.dataset.anchor = 'content';
  box.append(wrap, status);

  async function change(op, values, revision, error = status) {
    if (!live() || pending) return false;
    pending = true;
    error.textContent = '';
    const result = await ask1({ t: 'jcard_fitness', id, lang: lang(), op, revision, ...values }, 'jcard_fitness', 15000);
    if (!live()) return false;
    if (result.ok && result.id === id && result.fitness) {
      current = result.fitness;
      pending = false;
      paint();
      return true;
    }
    if (result.why === 'conflict') {
      const fresh = await ask1({ t: 'jcard_get', id, lang: lang() }, 'jcard_get', 15000);
      if (!live()) return false;
      if (fresh.ok && fresh.id === id && fresh.fitness) {
        current = fresh.fitness;
        paint();
      }
    }
    pending = false;
    const why = op === 'import' && result.why === 'bad_request' ? 'bad_template' : result.why;
    error.textContent = message(Object.hasOwn(failure, why) ? failure[why] : 'saveFailed');
    return false;
  }

  function editor(trigger, kind, { inputs, text = null, label, placeholder, maxLength, copy, reset }) {
    const accessory = node('div', undefined, 'jc-fitness-dialog');
    accessory.dataset.fitnessSheet = kind;
    if (text !== null) accessory.dataset.useText = '1';
    const title = message(kind);
    const error = node('p', undefined, 'jc-fitness-status');
    error.setAttribute('role', 'status');
    const body = node('div', undefined, 'jc-fitness-fields');
    accessory.append(node('h2', title), body, error);
    let revision = current.revision;
    const payload = inputs(body, error);
    if (reset) {
      const remove = action('reset', 'reset', async button => {
        if (!await confirmSheet(message('reset'), message('resetConfirm'), message('reset'), true) || !live()) return;
        if (await change('reset', {}, revision, error)) {
          closeEditor();
          wrap.querySelector('[data-fitness-op="plan"]')?.focus({ preventScroll: true });
        } else button.focus({ preventScroll: true });
      }, 'aj-action--danger');
      accessory.append(remove);
    }
    const opened = openText({
      title, label, trigger, accessory, value: text || '', placeholder, maxLength, history: true,
      corners: {
        bottomLeft: copy ? {
          label: message('copy'), icon: glyph('copy'),
          action: () => copyButton(copy, document.getElementById('fsSlash')),
        } : null,
        bottomRight: {
          label: message(kind === 'template' ? 'import' : 'save'), icon: glyph('ok'),
          action: ({ save }) => save(),
        },
      },
      async save(value) {
        const data = payload(value);
        if (!data) return false;
        const saved = await change(kind === 'template' ? 'import' : kind, data, revision, error);
        revision = current.revision;
        return saved;
      },
      onClose({ saved }) {
        if (saved && live()) wrap.querySelector(`[data-fitness-op="${kind}"]`)?.focus({ preventScroll: true });
      },
    });
    if (opened && text === null) body.querySelector('input,select')?.focus({ preventScroll: true });
  }

  function plan(trigger) {
    editor(trigger, 'plan', {
      reset: current.plan.confirmed || current.records.length > 0,
      inputs(body, error) {
        const p = current.plan;
        const goal = field(body, 'goal', 'select', p.goal);
        for (const n of [2, 3]) option(goal, n, message('goalOption', { n }), p.goal);
        const weekdays = node('fieldset', undefined, 'jc-fitness-days');
        weekdays.append(node('legend', message('days')));
        const options = node('div');
        for (let day = 1; day <= 7; day++) {
          const label = node('label', dayLabel(day));
          const input = node('input', undefined, 'jc-fitness-checkbox');
          input.type = 'checkbox'; input.name = 'days'; input.value = String(day);
          input.checked = p.days.includes(day);
          label.prepend(input);
          options.append(label);
        }
        weekdays.append(options);
        body.append(weekdays);
        const time = field(body, 'time', 'time', p.time, { required: true });
        const reminders = field(body, 'reminders', 'checkbox', p.reminders);
        reminders.parentElement.classList.add('jc-fitness-check');
        body.append(node('p', message('reminderHelp'), 'jc-fitness-meta'));
        return () => {
          const days = [...weekdays.querySelectorAll(':checked')].map(input => Number(input.value));
          if (days.length !== Number(goal.value)) { error.textContent = message('matchDays'); return null; }
          return time.reportValidity() ? { goal: Number(goal.value), days, time: time.value, reminders: reminders.checked } : null;
        };
      },
    });
  }

  function sceneOptions(parent, active, onChange) {
    const control = field(parent, 'scene', 'select', active.id);
    for (const scene of current.scenes) option(control, scene.id, message(scene.id), active.id);
    control.onchange = () => onChange(current.scenes.find(scene => scene.id === control.value));
    return control;
  }

  function record(trigger, active) {
    editor(trigger, 'record', {
      text: '', label: message('note'), placeholder: message('note'), maxLength: 300,
      inputs(body) {
        const project = field(body, 'project', 'text', active.project, { required: true, maxLength: 80 });
        const minutes = field(body, 'minutes', 'number', '', { required: true, min: '1', max: '1440', step: '1', inputMode: 'numeric' });
        let suggested = active.project;
        const scene = sceneOptions(body, active, choice => {
          if (project.value === suggested) project.value = choice.project;
          suggested = choice.project;
        });
        body.append(node('p', message('note'), 'jc-fitness-meta'));
        return note => {
          if (!project.value.trim()) project.value = '';
          if (!project.reportValidity() || !minutes.reportValidity()) return null;
          return { project: project.value.trim(), minutes: Number(minutes.value), scene: scene.value, note: note.trim() };
        };
      },
    });
  }

  function reschedule(trigger) {
    editor(trigger, 'reschedule', {
      inputs(body) {
        const at = field(body, 'at', 'datetime-local', current.current?.at, { required: true });
        return () => at.reportValidity() ? { at: at.value } : null;
      },
    });
  }

  function template(trigger) {
    const copy = JSON.stringify(current.publicTemplate, null, 2);
    editor(trigger, 'template', {
      text: '', label: message('templateInput'), placeholder: message('templateInput'), maxLength: 4096, copy,
      inputs(body, error) {
        body.append(node('p', message('templateHelp'), 'jc-fitness-meta'));
        return value => {
          try { return { template: JSON.parse(value) }; }
          catch { error.textContent = message('invalidTemplate'); return null; }
        };
      },
    });
  }

  function recordRow(item) {
    const row = node('article', undefined, 'jc-fitness-history-row');
    row.dataset.item = item.id;
    const reading = {
      title: item.project, canCopy: false,
      render(root) {
        const detail = node('article', undefined, 'jc-fitness-reading');
        detail.append(node('h2', item.project), node('p', recordMeta(item)));
        if (item.note) detail.append(node('p', item.note));
        root.replaceChildren(detail);
      },
    };
    const viewButton = node('button', undefined, 'jc-fitness-record-link');
    viewButton.type = 'button';
    viewButton.dataset.fitnessOp = 'read';
    viewButton.setAttribute('aria-haspopup', 'dialog');
    viewButton.setAttribute('aria-controls', 'rd');
    const date = node('time', dateLabel(item.date));
    date.dateTime = item.date;
    const details = node('span', undefined, 'jc-fitness-meta');
    details.append(date, ' · ', message('minutesLabel', { n: item.minutes }));
    viewButton.append(node('strong', item.project), details);
    viewButton.onclick = () => openReading({ ...reading, trigger: viewButton });
    const remove = action('delete', 'delete', async () => {
      const revision = current.revision;
      if (await confirmSheet(message('delete'), message('deleteConfirm'), message('delete'), true) && live()) {
        await change('delete', { entry: item.id }, revision);
      }
    }, 'jc-fitness-delete');
    remove.setAttribute('aria-label', message('delete'));
    remove.title = message('delete');
    remove.replaceChildren(icon('delete'));
    row.append(viewButton, remove);
    bindReading(viewButton, { ...reading, trigger: viewButton });
    return row;
  }

  function paint() {
    const { plan: p, scenes, today, current: slot, week, records, due, upcoming } = current;
    const day = new Date(today + 'T12:00:00Z').getUTCDay();
    const defaultScene = day === 0 || day === 6 ? 'weekend' : 'weekday';
    const active = scenes.find(scene => scene.id === (slot?.status === 'started' ? slot.scene : selected || slot?.scene || defaultScene)) || scenes[0];

    const headline = node('section', undefined, 'jc-fitness-section');
    headline.dataset.fitnessSection = 'today';
    const details = node('div', undefined, 'jc-fitness-today');
    const summary = node('div');
    summary.append(node('h2', message('today')), node('strong', active.project), node('p',
      [message('minutesLabel', { n: active.minutes }), slot && clockLabel(slot.at, today)].filter(Boolean).join(' · '),
      'jc-fitness-meta'));
    if (!slot && upcoming && typeof upcoming.at === 'string') {
      summary.append(node('p', message('next', { at: clockLabel(upcoming.at, today) }), 'jc-fitness-meta'));
    }
    details.append(summary);
    if (slot?.status !== 'started') sceneOptions(details, active, choice => {
      selected = choice.id;
      paint();
      wrap.querySelector('.jc-fitness-today select')?.focus({ preventScroll: true });
    });
    headline.append(details);
    const advisory = node('p', undefined, 'jc-fitness-advisory');
    advisory.setAttribute('role', 'status');
    const remind = kind => { advisory.textContent = Object.hasOwn(notice, kind) ? message(notice[kind]) : ''; };
    advisory.addEventListener('fitness-due', event => { current.due = event.detail; remind(current.due); });
    remind(due);
    headline.append(advisory);
    const actions = node('div', undefined, 'jc-fitness-actions');
    const started = slot?.status === 'started';
    const primary = started
      ? action('record', 'record', trigger => record(trigger, active), 'jc-fitness-primary')
      : action('start', 'start', () => change('start', { scene: active.id }, current.revision), 'jc-fitness-primary');
    primary.dataset.fitnessPrimary = '';
    actions.append(primary);
    if (slot?.status === 'planned') actions.append(action('reschedule', 'reschedule', reschedule, 'jc-fitness-secondary'));
    if (slot) actions.append(action('skip', 'skip', () => change('skip', {}, current.revision), 'jc-fitness-secondary'));
    if (started) actions.append(node('p', message('started'), 'jc-fitness-meta'));
    headline.append(actions);

    const progress = node('section', undefined, 'jc-fitness-section');
    progress.dataset.fitnessSection = 'progress';
    const heading = node('div', undefined, 'jc-fitness-summary');
    const label = node('div');
    label.append(node('h2', message('week')), node('p', message('progress', { n: week.recorded, goal: week.planned }), 'jc-fitness-progress'));
    heading.append(label, action('plan', p.confirmed ? 'plan' : 'confirmPlan', plan));
    const stats = node('p', message('weeklyStats', { minutes: week.minutes, rescheduled: week.rescheduled,
      rate: week.rate === null ? '—' : week.rate + '%' }), 'jc-fitness-meta');
    const sharing = node('div', undefined, 'jc-fitness-template-row');
    sharing.append(action('template', 'template', template));
    progress.append(heading, stats, sharing);

    const history = node('section', undefined, 'jc-fitness-section jc-fitness-history');
    history.dataset.fitnessSection = 'history';
    history.append(node('h2', message('history')));
    if (records.length) history.append(...records.map(recordRow));
    else history.append(node('p', message('empty'), 'jc-fitness-meta'));

    wrap.replaceChildren(headline, progress, history);
  }

  paint();
}
