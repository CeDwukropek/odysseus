/**
 * Server panels — two tool windows backed by /api/server-panels:
 *
 *  - "Kopia frrr.pl": the weekly backup of frrr.pl to the GPU PC (state, live log,
 *    history, manual start). The run itself lives in ~/server-ops on the host.
 *  - "PC z RTX": power (plug, watts, SSH, LM Studio), GPU load and VRAM, what the PC
 *    is doing right now (report-queue job, backup, GPU processes) and power buttons.
 *
 * Both windows poll while open; nothing runs in the background when they are closed.
 */

import uiModule from './ui.js';
import { makeWindowDraggable } from './windowDrag.js';

const API = `${window.location.origin}/api/server-panels`;
const esc = uiModule.esc;

const svg = (paths) => `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:-2px;margin-right:6px">${paths}</svg>`;
export const FRRR_ICON_PATHS = '<rect width="20" height="5" x="2" y="3" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8"/><path d="M10 12h4"/>';
export const PC_ICON_PATHS = '<rect width="16" height="16" x="4" y="4" rx="2"/><rect width="6" height="6" x="9" y="9" rx="1"/><path d="M15 2v2"/><path d="M15 20v2"/><path d="M2 15h2"/><path d="M2 9h2"/><path d="M20 15h2"/><path d="M20 9h2"/><path d="M9 2v2"/><path d="M9 20v2"/>';

const RUN_STATES = { OK: ['ok', 'Udana'], BLAD: ['err', 'Błąd'], trwa: ['run', 'W toku'], przerwany: ['err', 'Przerwana'] };
const JOB_STATES = { running: ['run', 'W toku'], queued: ['idle', 'W kolejce'], done: ['ok', 'Gotowe'], error: ['err', 'Błąd'] };

// ---- Formatting ----

const toDate = (v) => (typeof v === 'number' ? new Date(v * 1000) : new Date(v));
const fmt = (v) => toDate(v).toLocaleString('pl-PL', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
const fmtTime = (v) => toDate(v).toLocaleTimeString('pl-PL', { hour: '2-digit', minute: '2-digit' });

export function duration(from, to = new Date()) {
  const min = Math.max(0, Math.round((toDate(to) - toDate(from)) / 60000));
  return min < 60 ? `${min} min` : `${Math.floor(min / 60)} h ${min % 60} min`;
}

export function daysAgo(v, now = new Date()) {
  const startOf = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const d = Math.round((startOf(now) - startOf(toDate(v))) / 864e5);
  return d <= 0 ? 'dzisiaj' : d === 1 ? 'wczoraj' : `${d} dni temu`;
}

const badge = ([cls, label]) => `<span class="srv-badge srv-${cls}">${esc(label)}</span>`;
const tile = (label, value, hint = '') =>
  `<div class="srv-tile"><div class="srv-label">${esc(label)}</div><div class="srv-value">${value}</div><div class="srv-hint">${hint}</div></div>`;
const errorBox = (msg) => `<div class="srv-error">${esc(msg)}</div>`;

function bar(pct, cls = '') {
  const p = Math.max(0, Math.min(100, pct || 0));
  return `<div class="srv-bar ${cls}"><div style="width:${p}%"></div></div>`;
}

function powerValue(power) {
  if (!power || power.error) return badge(['err', 'Brak danych']);
  if (power.job && power.job.state === 'running') return badge(['run', power.job.op === 'off' ? 'Wyłączanie…' : 'Włączanie…']);
  return power.pc_up ? badge(['ok', 'Włączony']) : badge(['idle', 'Wyłączony']);
}

function powerHint(power) {
  if (!power || power.error) return esc(power?.error || '');
  const parts = [];
  if (power.watts != null) parts.push(`${Math.round(power.watts)} W z gniazdka`);
  if (power.pc_up) parts.push(power.lm_studio_up ? 'LM Studio działa' : 'LM Studio wyłączone');
  return esc(parts.join(' · '));
}

// ---- Shared window scaffolding ----

function makeWindow({ id, title, icon, bodyHtml, onClick, onClose }) {
  const modal = document.createElement('div');
  modal.className = 'modal';
  modal.id = id;
  modal.innerHTML = `
    <div class="modal-content srv-modal-content">
      <div class="modal-header">
        <h4 style="position:relative;top:-2px;">${svg(icon)}${esc(title)}</h4>
        <span style="flex:1"></span>
        <button class="close-btn" data-srv-close>✖</button>
      </div>
      <div class="modal-body srv-body">${bodyHtml}</div>
    </div>`;
  document.body.appendChild(modal);
  const content = modal.querySelector('.modal-content');
  makeWindowDraggable(modal, { content, header: modal.querySelector('.modal-header') });
  content.addEventListener('click', (e) => (e.target.closest('[data-srv-close]') ? onClose() : onClick(e)));
  modal.addEventListener('click', (e) => {
    if (uiModule.isTouchInsideModal()) return;
    if (e.target === modal) onClose();
  });
  const onKey = (e) => { if (e.key === 'Escape') onClose(); };
  document.addEventListener('keydown', onKey);
  return () => {
    document.removeEventListener('keydown', onKey);
    content.classList.add('modal-closing');
    content.addEventListener('animationend', () => modal.remove(), { once: true });
    setTimeout(() => { if (modal.parentElement) modal.remove(); }, 250);
  };
}

async function api(path, options = {}) {
  try {
    const res = await fetch(`${API}${path}`, { credentials: 'same-origin', ...options });
    const body = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, body };
  } catch (_) {
    return { ok: false, status: 0, body: { detail: 'Brak połączenia z Odysseusem.' } };
  }
}

function makePanel({ id, title, icon, path, pollMs, skeleton, render, onAction }) {
  let close = null;
  let timer = null;
  let busy = false;

  async function refresh() {
    clearTimeout(timer);
    const r = await api(path);
    if (!close) return;
    const root = document.getElementById(id);
    if (root) render(root, r.ok ? r.body : null, r.ok ? '' : (r.body.detail || `Błąd ${r.status}`), busy);
    timer = setTimeout(refresh, pollMs);
  }

  async function act(fn) {
    if (busy) return;
    busy = true;
    try {
      const r = await fn();
      if (r && !r.ok) uiModule.showToast(r.body.detail || `Błąd ${r.status}`);
    } finally {
      busy = false;
      refresh();
    }
  }

  const panel = {
    open() {
      if (close) return;
      close = makeWindow({
        id, title, icon, bodyHtml: skeleton,
        onClose: panel.close,
        onClick: (e) => {
          const btn = e.target.closest('[data-srv-action]');
          if (btn && !btn.disabled) onAction(btn.dataset.srvAction, act);
        },
      });
      refresh();
    },
    close() {
      if (!close) return;
      clearTimeout(timer);
      const done = close;
      close = null;
      done();
    },
    isOpen: () => !!close,
  };
  return panel;
}

// ---- Kopia frrr.pl ----

export function renderFrrr(root, data, error, busy) {
  const $ = (sel) => root.querySelector(sel);
  if (error || !data) { $('.srv-tiles').innerHTML = errorBox(error || 'Brak danych'); return; }
  const b = data.backup || {};
  if (b.error) { $('.srv-tiles').innerHTML = errorBox(b.error); return; }
  const runs = b.runs || [];
  const last = runs[0];
  const good = runs.find((r) => r.state === 'OK');
  $('.srv-tiles').innerHTML = [
    tile('Stan', b.running ? badge(['run', 'Kopia w toku']) : badge(['idle', 'Bezczynna']),
      esc(b.running && last ? `od ${fmtTime(last.start)} (${duration(last.start)})` : last ? `ostatnio: ${RUN_STATES[last.state][1].toLowerCase()}` : 'brak przebiegów')),
    tile('Ostatnia udana', esc(good ? fmt(good.start) : 'brak'),
      esc(good ? `${daysAgo(good.start)} · ${good.result.replace(/^OK\s*/, '')}` : 'żadna kopia z serwera jeszcze się nie udała')),
    tile('Następna automatyczna', esc(b.next_run ? fmt(b.next_run) : '–'), 'co niedzielę o 3:00'),
    tile('Komputer', powerValue(data.power), powerHint(data.power)),
  ].join('');
  const runBtn = $('[data-srv-action="run"]');
  runBtn.disabled = busy || !!b.running;
  runBtn.textContent = b.running ? 'Kopia w toku…' : 'Uruchom kopię teraz';
  $('.srv-log-name').textContent = b.current_log || '';
  const log = $('.srv-log');
  const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 5;
  log.textContent = (b.log || []).filter((l) => !l.startsWith('** ')).join('\n') || '(pusto)';
  if (atEnd) log.scrollTop = log.scrollHeight;
  $('.srv-history').innerHTML = runs.length
    ? runs.map((r) => `<div class="srv-row">
        <span class="srv-row-main">${esc(fmt(r.start))}</span>
        <span class="srv-row-dim">${r.end ? esc(duration(r.start, r.end)) : '–'}</span>
        ${badge(RUN_STATES[r.state] || ['idle', r.state])}
        <span class="srv-row-note" title="${esc(r.result || '')}">${esc(r.result.replace(/^(OK|BLAD)\s*/, '') || '')}</span>
      </div>`).join('')
    : '<div class="srv-empty">Brak przebiegów</div>';
}

const frrrPanel = makePanel({
  id: 'frrr-modal',
  title: 'Kopia frrr.pl',
  icon: FRRR_ICON_PATHS,
  path: '/backup',
  pollMs: 4000,
  skeleton: `
    <div class="srv-tiles"><div class="srv-empty">Ładowanie…</div></div>
    <div class="srv-actions"><button class="srv-btn srv-primary" data-srv-action="run" disabled>Uruchom kopię teraz</button></div>
    <div class="srv-section"><span>Log przebiegu</span><span class="srv-log-name"></span></div>
    <pre class="srv-log"></pre>
    <div class="srv-section"><span>Historia</span></div>
    <div class="srv-history"></div>`,
  render: renderFrrr,
  onAction: (action, act) => {
    if (action === 'run' && confirm('Uruchomić kopię frrr.pl teraz? PC zostanie obudzony.')) {
      act(() => api('/backup/run', { method: 'POST' }));
    }
  },
});

// ---- PC z RTX ----

function jobRow(j) {
  const when = j.state === 'running' ? `od ${fmtTime(j.started)} (${duration(j.started)})`
    : j.state === 'queued' ? `w kolejce od ${fmtTime(j.queued)}`
    : fmt(j.started || j.created);
  return `<div class="srv-row">
    <span class="srv-row-main">${esc(j.title || j.id)}</span>
    <span class="srv-row-dim">${esc(when)}</span>
    ${badge(JOB_STATES[j.state] || ['idle', j.state])}
    ${j.error ? `<span class="srv-row-note" title="${esc(j.error)}">${esc(j.error)}</span>` : ''}
  </div>`;
}

export function nowDoing(data) {
  const items = [];
  for (const j of data.queue?.running || []) {
    items.push({ title: `Sprawozdanie: ${j.title || j.id}`, hint: `od ${fmtTime(j.started)} (${duration(j.started)})` });
  }
  if (data.backup_running) items.push({ title: 'Kopia frrr.pl', hint: 'pobieranie archiwum z OVH' });
  for (const p of data.gpu?.processes || []) {
    items.push({ title: p.name, hint: `GPU${p.mem != null ? ` · ${Math.round(p.mem)} MB VRAM` : ''} · PID ${p.pid}` });
  }
  return items;
}

export function renderPc(root, data, error, busy) {
  const $ = (sel) => root.querySelector(sel);
  if (error || !data) { $('.srv-tiles').innerHTML = errorBox(error || 'Brak danych'); return; }
  const power = data.power || {};
  const gpu = (data.gpu && data.gpu.gpus && data.gpu.gpus[0]) || null;
  const up = !!power.pc_up;
  const gpuHint = data.gpu?.error ? esc(data.gpu.error) : gpu ? esc(gpu.name) : up ? '' : 'PC wyłączony';
  $('.srv-tiles').innerHTML = [
    tile('Zasilanie', powerValue(power), powerHint(power)),
    tile('GPU', gpu ? `${Math.round(gpu.util)}%${bar(gpu.util, gpu.util > 85 ? 'srv-hot' : '')}` : '–', gpuHint),
    tile('VRAM', gpu ? `${(gpu.mem_used / 1024).toFixed(1)} / ${(gpu.mem_total / 1024).toFixed(0)} GB${bar(100 * gpu.mem_used / gpu.mem_total)}` : '–', ''),
    tile('Temperatura', gpu ? `${Math.round(gpu.temp)}°C` : '–', gpu && gpu.power != null ? `${Math.round(gpu.power)} W na karcie` : ''),
  ].join('');

  const holdUntil = power.hold_until && power.hold_until * 1000 > Date.now() ? power.hold_until : null;
  $('.srv-power-note').textContent = power.error ? '' : holdUntil
    ? `Trzymany włączony do ${fmtTime(holdUntil)}.`
    : 'Wyłącza się sam po 15 min bezczynności, jeśli to Odysseus go włączył.';
  const switching = power.job?.state === 'running';
  $('[data-srv-action="on"]').disabled = busy || switching || up || !!power.error;
  $('[data-srv-action="off"]').disabled = busy || switching || !up;
  $('[data-srv-action="hold"]').disabled = busy || !up;

  const doing = nowDoing(data);
  $('.srv-now').innerHTML = doing.length
    ? doing.map((d) => `<div class="srv-row"><span class="srv-dot"></span><span class="srv-row-main">${esc(d.title)}</span><span class="srv-row-dim">${esc(d.hint)}</span></div>`).join('')
    : `<div class="srv-empty">${up ? 'Nic nie liczy — PC jest bezczynny.' : 'PC jest wyłączony.'}</div>`;

  const q = data.queue || {};
  $('.srv-queue').innerHTML = q.error ? errorBox(q.error)
    : (q.queued || []).length ? q.queued.map(jobRow).join('') : '<div class="srv-empty">Kolejka sprawozdań jest pusta.</div>';
  $('.srv-recent').innerHTML = q.error ? ''
    : (q.recent || []).length ? q.recent.map(jobRow).join('') : '<div class="srv-empty">Brak zakończonych zadań.</div>';
}

const pcPanel = makePanel({
  id: 'pc-modal',
  title: 'PC z RTX',
  icon: PC_ICON_PATHS,
  path: '/pc',
  pollMs: 5000,
  skeleton: `
    <div class="srv-tiles"><div class="srv-empty">Ładowanie…</div></div>
    <div class="srv-actions">
      <button class="srv-btn srv-primary" data-srv-action="on" disabled>Włącz</button>
      <button class="srv-btn" data-srv-action="hold" disabled>Trzymaj 1 h</button>
      <button class="srv-btn srv-danger" data-srv-action="off" disabled>Wyłącz</button>
      <span class="srv-power-note"></span>
    </div>
    <div class="srv-section"><span>Teraz na PC</span></div>
    <div class="srv-now"></div>
    <div class="srv-section"><span>Kolejka sprawozdań</span></div>
    <div class="srv-queue"></div>
    <div class="srv-section"><span>Ostatnie zadania</span></div>
    <div class="srv-recent"></div>`,
  render: renderPc,
  onAction: async (action, act) => {
    if (action === 'on') act(() => api('/pc/on', { method: 'POST' }));
    if (action === 'hold') {
      act(() => api('/pc/hold', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ minutes: 60 }) }));
    }
    if (action === 'off' && confirm('Wyłączyć PC? Zamknie Windows i odetnie zasilanie.')) {
      act(async () => {
        const r = await api('/pc/off', { method: 'POST' });
        if (r.status !== 409 || !confirm(`${r.body.detail}\n\nWyłączyć mimo to?`)) return r.status === 409 ? { ok: true } : r;
        return api('/pc/off?force=true', { method: 'POST' });
      });
    }
  },
});

const serverPanels = {
  openFrrr: frrrPanel.open, closeFrrr: frrrPanel.close, isFrrrOpen: frrrPanel.isOpen,
  openPc: pcPanel.open, closePc: pcPanel.close, isPcOpen: pcPanel.isOpen,
};
export default serverPanels;
