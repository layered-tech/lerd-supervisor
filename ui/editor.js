'use strict';

// Keep a pristine draft and send only changed fields. The server preserves INI formatting.
const editorFields = new Map();
const bool = [['true', 'On'], ['false', 'Off']];
const autoRestart = [['unexpected', 'On unexpected exit'], ['true', 'Always'], ['false', 'Never']];
let baseDraft, panel, baseline;

function field(section, key, title, options = {}) {
  const group = element('div', '', 'field' + (options.wide ? ' wide' : ''));
  const caption = element('label', title);
  const input = document.createElement(options.choices ? 'select' : options.area ? 'textarea' : 'input');
  input.id = 'field-' + key;
  caption.htmlFor = input.id;
  const value = options.value ?? baseDraft.values[key] ?? '';
  if (options.choices) {
    if (!options.required) input.add(new Option(options.placeholder || 'Default', ''));
    for (const choice of options.choices) {
      const [v, text] = Array.isArray(choice) ? choice : [choice, choice];
      input.add(new Option(text, v));
    }
    if (value && !Array.from(input.options).some(o => o.value === value)) input.add(new Option(value, value));
  } else if (!options.area) {
    input.type = options.secret ? 'password' : options.number && (!value || /^-?\d+$/.test(value)) ? 'number' : 'text';
    if (input.type === 'number' && key !== 'priority') input.min = '0';
    if (options.secret) input.autocomplete = 'new-password';
  }
  input.placeholder = options.placeholder || '';
  input.value = value;
  input.required = !!options.required;
  input.readOnly = !!options.fixed || value.includes('\n');
  if (options.mono) input.className = 'lerd-mono';
  const wrap = element('div', '', 'lerd-toolbar');
  wrap.append(input);
  if (options.secret) {
    const reveal = element('button', 'Show');
    reveal.type = 'button';
    reveal.onclick = () => {
      input.type = input.type === 'password' ? 'text' : 'password';
      reveal.textContent = input.type === 'password' ? 'Show' : 'Hide';
    };
    wrap.append(reveal);
  }
  group.append(caption, wrap);
  const help = value.includes('\n') ? 'Edit this multi-line value in Raw INI.' : options.help;
  if (help) {
    const note = element('span', help, 'lerd-muted');
    note.id = input.id + '-help';
    input.setAttribute('aria-describedby', note.id);
    group.append(note);
  }
  section.append(group);
  editorFields.set(key, {input, group, initial: input.value, show: options.show});
  return input;
}

function heading(section, title) {
  section.append(element('span', title, 'wide lerd-label'));
}

function fillForm(data) {
  baseDraft = data;
  $('source').value = data.content;
  $('configFields').replaceChildren();
  editorFields.clear();
  const [tunnel, process, logging, advanced] = ['tunnel', 'process', 'logging', 'advanced'].map(id => {
    const section = document.createElement('section');
    section.id = id;
    section.hidden = true;
    $('configFields').append(section);
    return section;
  });
  const ng = data.ngrok || {};
  const name = field(tunnel, 'name', 'Program name', {value: data.name, required: true,
    placeholder: 'api-tunnel', fixed: !editing.isNew, help: editing.isNew ? 'The filename follows the program name.' : editing.file});
  name.maxLength = 181;
  const mode = field(tunnel, 'ng-type', 'Tunnel type', {value: ng.type || 'custom', required: true, choices: [
    ['http', 'ngrok · HTTP / HTTPS'], ['tcp', 'ngrok · TCP'], ['tls', 'ngrok · TLS'], ['custom', 'Custom command']
  ]});
  const custom = () => mode.value === 'custom';
  const http = () => mode.value === 'http';
  const ngrok = (key, title, opts = {}) => field(opts.section || tunnel, 'ng-' + key, title,
    {value: ng[key] || '', show: () => !custom(), ...opts});
  field(tunnel, 'command', 'Command', {wide: true, area: true, mono: true, required: true,
    show: custom, placeholder: '/bin/bash /path/to/tunnel.sh',
    help: 'Use a foreground command with its arguments. Supervisor does not run a shell automatically.'});
  ngrok('target', 'Local address or port', {required: true, placeholder: 'https://app.test or 8080'});
  ngrok('url', 'Public URL', {placeholder: 'Optional ngrok or custom domain'});
  ngrok('host-header', 'Host header', {show: http, placeholder: 'rewrite or app.test'});
  ngrok('inspect', 'HTTP inspection', {show: http, choices: bool, placeholder: 'Default · On'});
  ngrok('traffic-policy-file', 'Traffic policy file', {placeholder: '/path/to/policy.yml'});
  ngrok('authtoken', 'Auth token', {secret: true, placeholder: 'Use ngrok credentials',
    help: 'If supplied, the token is stored in the INI file.'});
  field(tunnel, 'directory', 'Working directory', {placeholder: 'Inherit from Supervisor'});
  ngrok('binary', 'ngrok executable', {value: ng.binary || current.prefix + '/bin/ngrok', required: true});
  ngrok('log', 'ngrok log destination', {section: logging, wide: true, placeholder: 'Default · disabled',
    help: 'Use stdout to see ngrok events in Output. Also accepts stderr, false or a path.'});
  ngrok('log-level', 'ngrok log level', {section: logging, choices: ['debug', 'info', 'warn', 'error', 'crit'], placeholder: 'Default · info'});
  ngrok('log-format', 'ngrok log format', {section: logging, choices: ['term', 'logfmt', 'json'], placeholder: 'Default · term'});
  ngrok('config', 'ngrok config file', {section: advanced, wide: true, placeholder: 'Use ngrok defaults'});
  ngrok('region', 'ngrok region', {section: advanced, placeholder: 'Automatic'});
  ngrok('metadata', 'ngrok metadata', {section: advanced, placeholder: 'Optional'});

  heading(process, 'Startup');
  field(process, 'autostart', 'Autostart', {choices: bool, placeholder: 'Default · On',
    help: 'Run when Supervisor loads this program.'});
  field(process, 'autorestart', 'Auto-restart', {choices: autoRestart, placeholder: 'Default · On unexpected exit'});
  field(process, 'startsecs', 'Startup time (seconds)', {number: true, placeholder: '1',
    help: 'Time the program must stay up to count as running.'});
  field(process, 'startretries', 'Startup retries', {number: true, placeholder: '3'});
  field(process, 'priority', 'Priority', {number: true, placeholder: '999', help: 'Lower numbers start first and stop last.'});
  field(process, 'exitcodes', 'Expected exit codes', {placeholder: '0', help: 'Separate multiple codes with commas.'});
  heading(process, 'Shutdown');
  field(process, 'stopsignal', 'Stop signal', {placeholder: 'TERM', help: 'Signal name or number.'});
  field(process, 'stopwaitsecs', 'Stop timeout (seconds)', {number: true, placeholder: '10'});
  field(process, 'stopasgroup', 'Stop entire process group', {choices: bool, placeholder: 'Default · Off'});
  field(process, 'killasgroup', 'Kill entire process group', {choices: bool, placeholder: 'Default · Match stop group'});

  field(logging, 'redirect_stderr', 'Redirect errors to output', {choices: bool, placeholder: 'Default · Off', wide: true,
    help: 'When enabled, Supervisor sends stderr to stdout and ignores the separate error log.'});
  for (const stream of ['stdout', 'stderr']) {
    heading(logging, stream === 'stdout' ? 'Standard output' : 'Standard error');
    const log = (key, title, opts) => field(logging, stream + '_' + key, title, opts);
    log('logfile', 'Log file', {wide: true, placeholder: 'AUTO', mono: true,
      help: 'Use an absolute file path, AUTO for a temporary log or NONE to disable file logging.'});
    log('logfile_maxbytes', 'Rotate at', {placeholder: '50MB', help: 'For example 10MB. Zero disables rotation.'});
    log('logfile_backups', 'Backups to retain', {number: true, placeholder: '10'});
    log('capture_maxbytes', 'Capture buffer size', {placeholder: '0'});
    log('events_enabled', 'Emit process log events', {choices: bool, placeholder: 'Default · Off'});
    log('syslog', 'Send to syslog', {choices: bool, placeholder: 'Default · Off'});
  }
  heading(advanced, 'Execution environment');
  field(advanced, 'user', 'Run as user', {placeholder: 'Supervisor user'});
  field(advanced, 'umask', 'File creation mask', {placeholder: 'Inherit, e.g. 022'});
  field(advanced, 'environment', 'Environment variables', {wide: true, secret: true, mono: true,
    placeholder: 'MODE="local",PORT="8080"', help: 'Comma-separated KEY="value" pairs. Double literal percent signs in INI values.'});
  field(advanced, 'serverurl', 'Supervisor server URL', {wide: true, placeholder: 'AUTO'});
  heading(advanced, 'Process identity');
  field(advanced, 'process_name', 'Process name', {fixed: true, placeholder: '%(program_name)s',
    help: 'Each tunnel uses the same program and process name.'});
  field(advanced, 'numprocs', 'Process count', {fixed: true, placeholder: '1', help: 'One process per tunnel.'});
  field(advanced, 'numprocs_start', 'First process number', {number: true, placeholder: '0'});
  updateVisibility();
}

function updateVisibility() {
  for (const {group, show} of editorFields.values()) if (show) group.hidden = !show();
  if (editing.isNew) {
    const name = editorFields.get('name').input;
    $(name.id + '-help').textContent = name.value.trim() ? name.value.trim() + '.ini' : 'The filename follows the program name.';
  }
}

function formChanged() {
  return [...editorFields.values()].some(f => !f.group.hidden && f.input.value !== f.initial);
}

function dirty() {
  const changed = panel === 'raw' ? $('source').value !== original :
    baseDraft.content !== baseline || formChanged();
  $('save').disabled = $('compare').disabled = !changed || busy;
  return changed;
}

function editError(message) {
  $('editError').hidden = !message;
  $('editError').textContent = message;
}

function selectPanel(next) {
  panel = next;
  $('editorTabs').querySelectorAll('button').forEach(b => b.setAttribute('aria-selected', b.dataset.panel === panel));
  $('configFields').hidden = panel === 'raw';
  $('raw').hidden = panel !== 'raw';
  for (const child of $('configFields').children) child.hidden = child.id !== panel;
  $('editBody').scrollTop = 0;
  dirty();
}

function draftBody() {
  if (panel === 'raw') {
    const text = $('source').value;
    return {content: baseDraft.content.includes('\r\n') ? text.replaceAll('\n', '\r\n') : text};
  }
  const changes = {}, ngrok = {};
  const fresh = !baseDraft.content;
  let changedNgrok = fresh;
  for (const [key, {input, initial, group}] of editorFields) {
    if (group.hidden || key === 'name' || input.readOnly) continue;
    if ((input.required && !input.value.trim()) || input.validity.badInput || input.validity.rangeUnderflow || input.validity.stepMismatch) {
      selectPanel(group.parentElement.id);
      input.focus();
      throw new Error('Check the value for ' + group.querySelector('label').textContent + '.');
    }
    const changed = input.value !== initial;
    if (key.startsWith('ng-')) {
      ngrok[key.slice(3)] = input.value;
      changedNgrok ||= changed;
    } else if (changed || (fresh && input.value) || (key === 'command' && baseDraft.ngrok)) {
      changes[key] = input.value;
    }
  }
  const body = {content: baseDraft.content, changes, name: editorFields.get('name').input.value.trim()};
  if (ngrok.type !== 'custom' && changedNgrok) body.ngrok = ngrok;
  return body;
}

async function prepare() {
  if (busy) return;
  try {
    const body = draftBody();
    lock(true);
    editError('');
    const data = await request('draft', editing, body);
    if (!editing.isNew && data.name !== editing.name) throw new Error('Keep the original program name.');
    return data;
  } catch (err) {
    editError(err.message);
  } finally {
    lock(false);
  }
}

async function switchPanel(next) {
  if (busy || next === panel) return;
  if (next === 'raw' || panel === 'raw') {
    const data = await prepare();
    if (!data) return;
    fillForm(data);
  }
  selectPanel(next);
}

async function edit(row) {
  if (busy || !current) return;
  lock(true);
  try {
    const data = row ? await request('read', row) : {
      name: '', content: '', ngrok: {type: 'http', log: 'stdout'},
      values: {autostart: 'false', autorestart: 'unexpected', startsecs: '3', startretries: '3',
               stopasgroup: 'true', killasgroup: 'true'}
    };
    editing = row || {isNew: true};
    baseline = data.content;
    original = baseline.replaceAll('\r\n', '\n');
    $('filename').textContent = row ? row.file : 'New tunnel';
    $('editorNote').textContent = row ? 'Saving backs up the file. Apply changes separately to update Supervisor.' :
      'Create a program file, then apply it when ready. Autostart is off by default.';
    $('save').textContent = row ? 'Save config' : 'Create tunnel';
    $('previous').hidden = !data.backup;
    fillForm(data);
    editError('');
    selectPanel('tunnel');
    $('editor').showModal();
  } catch (err) {
    notice(err.message, 'Error');
  } finally {
    lock(false);
    if (editing && !row) $('field-name').focus();
  }
}

function closeEditor() {
  $('editor').close();
  $('source').value = '';
  $('configFields').replaceChildren();
  editorFields.clear();
  editing = baseDraft = original = baseline = null;
}

async function cancelEdit() {
  if (busy) return;
  if (!dirty() || await ask('Discard your changes?', 'No changes will be written to disk.', 'Discard')) closeEditor();
}

async function save() {
  if (busy || !editing || !dirty()) return;
  const data = await prepare();
  if (!data) return;
  const creating = editing.isNew;
  const confirm = creating
    ? ['Create ' + data.name + '.ini?', 'Creation only saves the config. ' +
        (/^(false|off|0|no)$/i.test(data.values.autostart) ? 'Apply it, then start the tunnel when ready.' :
          'Autostart is on. Applying the file or restarting Supervisor can expose the tunnel.'), 'Create tunnel']
    : ['Save ' + editing.file + '?', 'This replaces the file and keeps one backup. The new config takes effect when applied or when Supervisor restarts.', 'Save config'];
  if (!await ask(...confirm)) return;
  lock(true);
  try {
    const result = await request(creating ? 'create' : 'save', editing, {content: data.content});
    closeEditor();
    if (creating) { $('search').value = ''; selected = 'All'; }
    notice(result.message);
  } catch (err) {
    editError(err.message);
  } finally {
    lock(false);
    if (!editing) await refresh();
  }
}

$('previous').onclick = async () => {
  if (dirty() && !await ask('Replace this draft?', 'Load the last backup into the editor. The file on disk will stay as it is.', 'Load backup')) return;
  lock(true);
  try {
    fillForm(await request('previous', editing));
    selectPanel(panel);
    editError('');
  } catch (err) {
    editError(err.message);
  } finally {
    lock(false);
  }
};
$('compare').onclick = async () => {
  const data = await prepare();
  if (!data) return;
  lerd.diff({path: editing.file || data.name + '.ini', original, modified: data.content,
    before: editing.isNew ? 'New file' : 'On disk', after: 'Draft'});
};
$('editorTabs').querySelectorAll('button').forEach(b => b.onclick = () => switchPanel(b.dataset.panel));
$('newTunnel').onclick = () => edit(null);
$('cancel').onclick = cancelEdit;
$('editor').oncancel = e => { e.preventDefault(); cancelEdit(); };
$('save').onclick = save;
$('configFields').onsubmit = e => e.preventDefault();
$('configFields').oninput = () => { updateVisibility(); dirty(); editError(''); };
$('source').oninput = () => { dirty(); editError(''); };
$('editor').onkeydown = e => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
    e.preventDefault();
    save();
  }
};
