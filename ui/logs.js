'use strict';

let logRow, channel, logData, logTimer, logRequest = 0;

function renderLog() {
  if (!logData) return;
  const term = $('logFilter').value.toLowerCase();
  const lines = logData.text.replace(/\r?\n$/, '').split(/\r?\n/).slice(-Number($('logLimit').value));
  const matching = lines.filter(line => line.toLowerCase().includes(term));
  const view = $('logText');
  const position = view.scrollTop;
  view.textContent = logData.message || (!logData.text ? 'No output yet.' :
    matching.length ? matching.join('\n') : 'No lines match this filter.');
  const count = matching.length === 1 ? '1 line' : matching.length + ' lines';
  $('logInfo').textContent = (logData.text ? count + ' · ' : '') +
    (logData.truncated ? 'Latest 64 KiB · ' : '') + logData.time;
  $('logPath').textContent = logData.path || '';
  $('logState').textContent = logData.state || '';
  $('logState').hidden = !logData.state;
  $('logState').className = 'lerd-pill ' + (states[logData.state] || '');
  view.scrollTop = $('follow').checked ? view.scrollHeight : position;
}

function scheduleLog() {
  clearTimeout(logTimer);
  if (logRow && $('follow').checked && !document.hidden) logTimer = setTimeout(updateLog, 3000);
}

async function updateLog() {
  if (!logRow) return;
  clearTimeout(logTimer);
  const id = ++logRequest;
  $('logRefresh').disabled = true;
  try {
    const data = await request('logs', logRow, {channel});
    if (id !== logRequest) return;
    logData = {...data, time: new Date().toLocaleTimeString()};
    renderLog();
  } catch (err) {
    if (id !== logRequest) return;
    $('follow').checked = false;
    logData = {text:'', message:err.message, time:'Paused'};
    renderLog();
  } finally {
    if (id === logRequest) {
      $('logRefresh').disabled = false;
      scheduleLog();
    }
  }
}

function selectLog(next) {
  channel = next;
  $('logs').querySelectorAll('[data-channel]').forEach(button => button.setAttribute('aria-selected', button.dataset.channel === channel));
  logData = null;
  $('logText').textContent = 'Loading…';
  $('logPath').textContent = $('logInfo').textContent = '';
  $('logState').hidden = true;
  updateLog();
}

function openLogs(row) {
  logRow = row;
  $('logTitle').textContent = row.name + ' logs';
  $('logFilter').value = '';
  $('follow').checked = true;
  $('logs').showModal();
  selectLog('stdout');
}

$('logs').querySelectorAll('[data-channel]').forEach(b => b.onclick = () => selectLog(b.dataset.channel));
$('logClose').onclick = () => $('logs').close();
$('logs').onclose = () => {
  clearTimeout(logTimer);
  logRequest++;
  logData = logRow = null;
  $('logText').textContent = $('logPath').textContent = $('logFilter').value = '';
};
$('follow').onchange = () => $('follow').checked ? updateLog() : clearTimeout(logTimer);
$('logRefresh').onclick = updateLog;
$('logFilter').oninput = $('logLimit').onchange = renderLog;
document.addEventListener('visibilitychange', scheduleLog);
