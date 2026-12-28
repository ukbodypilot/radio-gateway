// Script for processes.html (moved out of the page, 2026-12).
function fmtUptime(s) {
  if (!s) return '–';
  if (s < 60) return s.toFixed(0) + 's';
  if (s < 3600) return (s / 60).toFixed(1) + 'm';
  if (s < 86400) return (s / 3600).toFixed(1) + 'h';
  return (s / 86400).toFixed(1) + 'd';
}
function esc(t) {
  return String(t == null ? '' : t).replace(/[&<>"']/g,
    c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
}
function stateClass(st) {
  st = String(st || '');
  if (st.startsWith('active') || st === 'running' || st.startsWith('registered')) return 'state-running';
  if (st.startsWith('failed') || st === 'zombie') return 'state-failed';
  return 'state-stopped';
}
function fillGroup(id, rows, empty) {
  const tb = document.getElementById(id);
  if (!rows || !rows.length) {
    tb.innerHTML = `<tr><td colspan="6" class="empty">${esc(empty)}</td></tr>`;
    return;
  }
  tb.innerHTML = rows.map(r => `<tr>
      <td><code>${esc(r.name)}</code></td>
      <td class="${stateClass(r.state)}">${esc(r.state)}</td>
      <td>${esc(r.pid || '–')}</td>
      <td>${fmtUptime(r.uptime)}</td>
      <td>${esc(r.managed_by)}</td>
      <td class="detail" title="${esc(r.detail)}">${esc(r.detail)}</td>
    </tr>`).join('');
}
async function refresh() {
  let data;
  try {
    const r = await fetch('/api/processes', { cache: 'no-store' });
    data = await r.json();
  } catch (e) {
    return;
  }
  fillGroup('rows-children', data.children, 'No other child processes.');
  fillGroup('rows-services', data.services, 'None of the related services are installed here.');
  fillGroup('rows-workers', data.workers, 'No offload workers registered.');
  const tbody = document.getElementById('rows');
  const empty = document.getElementById('empty');
  const procs = data.processes || {};
  const names = Object.keys(procs).sort();
  if (!data.supervisor || names.length === 0) {
    tbody.innerHTML = '';
    empty.style.display = 'block';
    empty.textContent = data.supervisor
      ? 'No processes registered.'
      : 'No ProcessSupervisor attached — nothing to show.';
    return;
  }
  empty.style.display = 'none';
  const rows = names.map(name => {
    const p = procs[name];
    const stateClass = 'state-' + (p.state || 'pending');
    const adopted = p.adopted ? '<span class="adopted-tag">adopted</span>' : '';
    return `<tr>
      <td><code>${esc(name)}</code>${adopted}</td>
      <td class="${stateClass}">${esc(p.state || '')}</td>
      <td>${p.pid || '–'}</td>
      <td>${fmtUptime(p.uptime)}</td>
      <td>${p.restart_count || 0}</td>
      <td>${p.last_exit === null ? '–' : p.last_exit}</td>
    </tr>`;
  });
  tbody.innerHTML = rows.join('');
}
refresh();
setInterval(refresh, 5000);
