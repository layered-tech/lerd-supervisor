'use strict';

const $ = id => document.getElementById(id);
const icons = {
  start: 'M4 2.5 13 8l-9 5.5Z',
  stop: 'M3 3h10v10H3Z',
  restart: 'M14 7a6 6 0 1 0-1 4M10 7h4V3',
  logs: 'M2 3h12M2 8h12M2 13h8',
  edit: 'm10 4 2 2M2 14l3-.5 9-9L11.5 2l-9 9Z',
  apply: 'm2 8 4 4 8-8'
};
const active = ['RUNNING', 'STARTING', 'BACKOFF'];
const idle = ['STOPPED', 'EXITED', 'FATAL'];
const states = {
  RUNNING: 'ok', STARTING: 'warn', STOPPING: 'warn', BACKOFF: 'bad',
  FATAL: 'bad', EXITED: 'warn', OFFLINE: 'bad', UNLOADED: 'warn', GROUPED: 'warn'
};
const filters = {
  All: () => true,
  Running: r => r.state === 'RUNNING',
  Stopped: r => r.state === 'STOPPED',
  Other: r => !['RUNNING', 'STOPPED'].includes(r.state),
  'Pending changes': r => r.pending || r.state === 'UNLOADED'
};
let current, editing, original, busy = false, selected = 'All', refreshId = 0;
const label = s => s[0].toUpperCase() + s.slice(1);

function element(tag, text, classes = '') {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = classes;
  return el;
}

function notice(message, type = 'Done') {
  $('alert').hidden = !message;
  $('message').textContent = message || '';
  $('level').textContent = type;
  $('level').className = 'lerd-pill ' + ({Error: 'bad', Done: 'ok', Working: 'warn'}[type]);
}

async function request(action, row, extra = {}) {
  const body = action && {
    action, token: current.token, serviceRevision: current.serviceRevision,
    file: row?.file, revision: row?.revision, pid: row?.pid, state: row?.state, ...extra
  };
  const response = await lerd.api(action ? 'manage' : 'status', action ? {method: 'POST', body} : {});
  const data = JSON.parse(response);
  if (data.error) throw new Error(data.error);
  return data;
}

function ask(title, detail, submit) {
  $('questionTitle').textContent = title;
  $('detail').textContent = detail;
  $('yes').textContent = submit;
  $('question').returnValue = '';
  return new Promise(resolve => {
    $('question').onclose = () => resolve($('question').returnValue === 'yes');
    $('question').showModal();
  });
}

function button(action, row) {
  const title = label(action);
  const b = element('button', title, action === 'stop' ? 'danger' : '');
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  const path = document.createElementNS(svg.namespaceURI, 'path');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('aria-hidden', 'true');
  path.setAttribute('d', icons[action]);
  svg.append(path);
  b.prepend(svg);
  b.title = title + ' ' + (action === 'edit' ? row.file : row.name);
  b.dataset.action = action;
  b.disabled = busy;
  b.onclick = () => action === 'edit' ? edit(row) : action === 'logs' ? openLogs(row) : control(action, row);
  return b;
}

function renderRows() {
  if (!current) return;
  const focused = document.activeElement;
  const file = focused?.closest('tr')?.dataset.file;
  const action = focused?.dataset.action;
  const term = $('search').value.toLowerCase().trim();
  const matches = current.rows.filter(r => (r.name + ' ' + r.file).toLowerCase().includes(term));
  $('filters').replaceChildren();
  for (const [name, matchesState] of Object.entries(filters)) {
    const count = matches.filter(matchesState).length;
    if (!count && name === 'Other' && selected !== name) continue;
    const tab = element('button', name);
    tab.append(element('span', count, 'lerd-pill'));
    tab.setAttribute('aria-selected', selected === name);
    tab.onclick = () => { selected = name; renderRows(); $('filters').querySelector('[aria-selected=true]').focus(); };
    $('filters').append(tab);
  }
  const visible = matches.filter(filters[selected]);
  $('rows').replaceChildren();
  $('programs').hidden = !visible.length;
  $('empty').hidden = !!visible.length;
  $('empty').textContent = current.rows.length ? 'No tunnels match this filter.' : 'No supported program files found.';
  for (const r of visible) {
    const tr = document.createElement('tr');
    tr.dataset.file = r.file;
    const program = tr.insertCell();
    program.append(element('strong', r.name), element('span', r.file, 'lerd-muted lerd-mono sub'));
    const state = tr.insertCell();
    state.append(element('span', r.state, 'lerd-pill ' + (states[r.state] || '')));
    if (r.pending) state.append(' ', element('span', 'Pending', 'lerd-pill warn'));
    if (r.description) state.append(element('span', r.description, 'lerd-muted sub'));
    const autostart = tr.insertCell();
    autostart.dataset.label = 'Autostart';
    autostart.textContent = r.autostart ? 'On' : 'Off';
    const restart = tr.insertCell();
    restart.dataset.label = 'Auto-restart';
    const mode = r.autorestart.toLowerCase();
    restart.textContent = mode === 'unexpected' ? 'On error' : /^(true|yes|on|1)$/.test(mode) ? 'Always' : 'Off';
    const actions = element('div', '', 'lerd-toolbar actions');
    if (current.service?.state === 'RUNNING' && r.state !== 'GROUPED') {
      if (r.pending || r.state === 'UNLOADED') actions.append(button('apply', r));
      if (idle.includes(r.state)) actions.append(button('start', r));
      if (r.state === 'RUNNING') actions.append(button('restart', r));
      if (active.includes(r.state)) actions.append(button('stop', r));
    }
    const logs = button('logs', r);
    logs.disabled ||= ['UNLOADED', 'OFFLINE', 'GROUPED'].includes(r.state);
    if (logs.disabled) logs.title = 'Load this program in Supervisor to view logs.';
    actions.append(logs, button('edit', r));
    tr.insertCell().append(actions);
    $('rows').append(tr);
    if (r.file === file && action) actions.querySelector('[data-action="' + action + '"]')?.focus({preventScroll:true});
  }
}

function render() {
  const {service, directory, skipped, serviceActions} = current;
  $('service').textContent = service?.state || 'Offline';
  $('service').className = 'lerd-pill ' + (service?.state === 'RUNNING' ? 'ok' : 'bad');
  $('version').textContent = service ? 'v' + service.version + ' · PID ' + service.pid : '';
  $('directory').textContent = directory;
  $('unavailable').hidden = !!service;
  $('controls').hidden = !serviceActions.length;
  $('newTunnel').disabled = busy || service?.state !== 'RUNNING';
  $('reread').disabled = busy || service?.state !== 'RUNNING';
  $('updated').textContent = 'Updated ' + new Date().toLocaleTimeString();
  $('skipped').hidden = !skipped.length;
  $('skipped').querySelector('summary').textContent = 'Unsupported or unreadable files (' + skipped.length + ')';
  $('skipped').querySelector('p').textContent = skipped.join(', ');
  renderRows();
}

async function refresh(manual = false) {
  if (busy || document.querySelector('dialog[open]')) return;
  const id = ++refreshId;
  $('refresh').disabled = true;
  try {
    const data = await request();
    if (refreshId !== id || document.querySelector('dialog[open]')) return;
    current = data;
    render();
    if (manual || $('alert').dataset.stale) notice('');
    delete $('alert').dataset.stale;
  } catch (err) {
    if (refreshId !== id || document.querySelector('dialog[open]')) return;
    $('alert').dataset.stale = 'true';
    $('service').textContent = 'Unavailable';
    $('service').className = 'lerd-pill bad';
    $('updated').textContent = 'Updates paused';
    $('controls').hidden = true;
    $('newTunnel').disabled = true;
    $('reread').disabled = true;
    $('programs').hidden = true;
    $('empty').hidden = false;
    $('empty').textContent = 'Unable to load Supervisor. Try Refresh.';
    current = null;
    notice(err.message, 'Error');
  } finally {
    if (refreshId === id) $('refresh').disabled = false;
  }
}

function lock(value) {
  busy = value;
  if (busy) refreshId++;
  document.querySelectorAll('main button:not(#dismiss), #editor button').forEach(b => {
    if (value && !b.disabled) { b.dataset.locked = '1'; b.disabled = true; }
    if (!value && b.dataset.locked) { b.disabled = false; delete b.dataset.locked; }
  });
  $('configFields').inert = value;
  $('source').readOnly = value;
  if (!value) {
    $('reread').disabled = current?.service?.state !== 'RUNNING';
    $('refresh').disabled = false;
    if (editing) dirty();
  }
}

async function run(action, row) {
  if (busy) return;
  lock(true);
  notice('Waiting for Supervisor…', 'Working');
  try {
    const result = await request(action, row);
    notice(result.message);
  } catch (err) {
    notice(err.message, 'Error');
  } finally {
    lock(false);
    await refresh();
    if (action === 'apply' || action.startsWith('service-')) setTimeout(refresh, 1800);
  }
}

async function control(action, row) {
  const pending = row.pending ? ' This uses the loaded config. Apply your saved changes separately.' : '';
  const details = {
    start: 'Starting this program can make its tunnel accessible to others.' + pending,
    stop: 'Active connections will close. This leaves the saved autostart setting unchanged.',
    restart: 'Active connections will close and the tunnel will reconnect.' + pending,
    apply: 'Supervisor will update only this program if its config changed. ' +
      (row.autostart ? 'Autostart is on. This can start the tunnel even if it is stopped.' :
        'Autostart is off. Updating a running tunnel will leave it stopped.')
  };
  if (await ask(label(action) + ' ' + row.name + '?', details[action], label(action))) await run(action, row);
}

$('controls').onclick = () => {
  $('serviceInfo').textContent = 'These controls affect every program managed by this Homebrew service. Changes to its launch job last for this login session.';
  document.querySelectorAll('[data-service]').forEach(b => b.hidden = !current.serviceActions.includes(b.dataset.service));
  $('serviceDialog').showModal();
};
document.querySelectorAll('[data-service]').forEach(b => {
  b.onclick = async () => {
    const action = b.dataset.service;
    $('serviceDialog').close();
    const auto = current.rows.filter(r => r.autostart).map(r => r.name);
    const details = [];
    if (action !== 'service-start') details.push('This disconnects every running tunnel and stops all supervised programs.');
    if (action !== 'service-stop') {
      details.push('Supervisor will read all saved files and start all programs with autostart enabled, including stopped tunnels.');
      if (auto.length) details.push('Autostart enabled for ' + auto.join(', ') + '.');
    }
    if (current.skipped.length) details.push('This also affects programs outside the list shown here.');
    if (await ask(b.textContent + '?', details.join('\n\n'), b.textContent)) await run(action);
  };
});
$('no').onclick = () => $('question').close('no');
$('yes').onclick = () => $('question').close('yes');
$('closeService').onclick = () => $('serviceDialog').close();
$('dismiss').onclick = () => notice('');
$('search').oninput = renderRows;
$('reread').onclick = () => run('reread');
$('refresh').onclick = () => refresh(true);
$('auto').onchange = () => { if ($('auto').checked) refresh(); };
function poll() {
  if (!document.hidden && $('auto').checked) refresh();
}
document.addEventListener('visibilitychange', poll);
setInterval(poll, 10000);
refresh();
