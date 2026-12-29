/**
 * Server panels — tool windows backed by /api/server-panels:
 *
 *  - "Kopia frrr.pl": the weekly backup of frrr.pl to the GPU PC (state, live log,
 *    history, manual start). The run itself lives in ~/server-ops on the host.
 *  - "PC z RTX": power (plug, watts, SSH, LM Studio), GPU load and VRAM, what the graphics
 *    card is busy with (each compute process with its command line, e.g. a training run) and power buttons.
 *  - "Serwer": containers, RAM, disk, load and temperature, errors from container logs, backup ages,
 *    the Tailscale key deadline, the running Odysseus version and cron results, plus 7 days of RAM/CPU
 *    history (sysstat, 10-min averages). A container row unfolds into its log, a preview of its web page
 *    and start/stop/restart buttons, plus its Tailscale links: tunnel (own devices) and funnel (public).
 *
 * Both windows poll while open; nothing runs in the background when they are closed.
 */

import uiModule from './ui.js';
import { makeWindowDraggable } from './windowDrag.js';
import { prettyCmd, fmtBytes, containerState, linePath, energySummary } from './serverPanels/logic.js';

const API = `${window.location.origin}/api/server-panels`;
const esc = uiModule.esc;

const svg = (paths) => `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="vertical-align:-2px;margin-right:6px">${paths}</svg>`;
export const FRRR_ICON_PATHS = '<rect width="20" height="5" x="2" y="3" rx="1"/><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8"/><path d="M10 12h4"/>';
export const PC_ICON_PATHS = '<rect width="16" height="16" x="4" y="4" rx="2"/><rect width="6" height="6" x="9" y="9" rx="1"/><path d="M15 2v2"/><path d="M15 20v2"/><path d="M2 15h2"/><path d="M2 9h2"/><path d="M20 15h2"/><path d="M20 9h2"/><path d="M9 2v2"/><path d="M9 20v2"/>';

const RUN_STATES = { OK: ['ok', 'Udana'], BLAD: ['err', 'Błąd'], trwa: ['run', 'W toku'], przerwany: ['err', 'Przerwana'] };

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
  // Swipe-down on mobile hides the modal itself (ui.js); without this the toggle
  // button still sees it open and the first tap only "closes" it.
  window.addEventListener('modal-dismissed', (e) => { if (e.detail?.id === id) panel.close(); });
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

export function gpuWork(data) {
  const items = [];
  if (data.backup_running) items.push({ title: 'Kopia frrr.pl', hint: 'pobieranie archiwum z OVH', full: '' });
  for (const p of data.gpu?.processes || []) {
    const hint = [p.started ? `od ${fmtTime(p.started)} (${duration(p.started)})` : '', p.mem != null ? `${(p.mem / 1024).toFixed(1)} GB VRAM` : '', `PID ${p.pid}`];
    items.push({ title: prettyCmd(p.cmdline, p.name), hint: hint.filter(Boolean).join(' · '), full: p.cmdline || p.name });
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

  const work = gpuWork(data);
  $('.srv-now').innerHTML = work.length
    ? work.map((w) => `<div class="srv-row srv-proc" title="${esc(w.full)}"><span class="srv-dot"></span><span class="srv-proc-cmd">${esc(w.title)}</span><span class="srv-row-note">${esc(w.hint)}</span></div>`).join('')
    : `<div class="srv-empty">${!up ? 'PC jest wyłączony.' : data.gpu?.error ? esc(data.gpu.error) : 'Karta jest wolna — nic na niej nie liczy.'}</div>`;
  renderEnergy(root, data.energy);
  if (up && power.lm_studio_up) loadModels(root);
  else { modelsAt = 0; root.querySelector('.srv-models').innerHTML = '<div class="srv-empty">Ustawienia modeli są dostępne, gdy PC i LM Studio działają.</div>'; }
}

// ---- LM Studio models: context length / slots per model (pc-power loads them with these) ----
const CTX_STEPS = [4096, 8192, 16384, 32768, 49152, 65536, 98304, 131072, 196608, 262144];
const ctxLabel = (n) => (n >= 1024 ? `${Math.round(n / 1024)}k` : String(n));
let modelsAt = 0;

function modelRow(m) {
  const steps = CTX_STEPS.filter((n) => n <= (m.max_context_length || 262144));
  const cur = m.settings || null;
  const ctx = cur ? cur.context_length : 32768;
  const idx = Math.max(0, steps.findIndex((n) => n >= ctx));
  const loaded = m.loaded[0];
  const state = loaded
    ? `załadowany: ${ctxLabel(loaded.context_length)} · ${loaded.parallel} slot${loaded.parallel === 1 ? '' : 'y'}`
    : 'niezaładowany';
  const stale = loaded && cur && (loaded.context_length !== cur.context_length || loaded.parallel !== cur.parallel);
  return `<div class="srv-plan srv-model" data-key="${esc(m.key)}">
    <div class="srv-row"><span class="srv-row-main">${esc(m.name)}</span>${loaded ? badge(['ok', 'w VRAM']) : ''}
      <span class="srv-row-note">${esc(state)}${stale ? ' — inne niż ustawione, przeładuj' : ''}${cur ? '' : ' · bez ustawienia: LM Studio ładuje po swojemu'}</span></div>
    <div class="srv-model-ctl">
      <label>Kontekst <input type="range" min="0" max="${steps.length - 1}" step="1" value="${idx}" data-steps="${steps.join(',')}" class="srv-ctx">
        <b class="srv-ctx-val">${ctxLabel(steps[idx])}</b></label>
      <label>Sloty <select class="srv-par">${[1, 2, 3, 4].map((n) => `<option ${n === (cur ? cur.parallel : 1) ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
      <label><input type="checkbox" class="srv-fa" ${!cur || cur.flash_attention ? 'checked' : ''}> flash attention</label>
      <button class="srv-btn" data-model-act="save">Zapisz</button>
      ${loaded ? '<button class="srv-btn srv-primary" data-model-act="reload">Zapisz i przeładuj</button>' : ''}
      ${cur ? '<button class="srv-btn" data-model-act="clear">Domyślne LM Studio</button>' : ''}
      <span class="srv-model-msg srv-row-dim"></span>
    </div></div>`;
}

async function loadModels(root, force = false) {
  const box = root.querySelector('.srv-models');
  if (!box) return;
  if (!force && (Date.now() - modelsAt < 30000 || box.contains(document.activeElement))) return;  // never reset a slider in use
  modelsAt = Date.now();
  const r = await api('/pc/models');
  if (!r.ok) { box.innerHTML = errorBox(r.body.detail || `Błąd ${r.status}`); return; }
  const models = r.body.models || [];
  box.innerHTML = models.length ? models.map(modelRow).join('') : '<div class="srv-empty">LM Studio nie zgłasza żadnych modeli.</div>';
  if (box.dataset.wired) return;
  box.dataset.wired = '1';
  box.addEventListener('input', (e) => {
    if (!e.target.classList.contains('srv-ctx')) return;
    const steps = e.target.dataset.steps.split(',').map(Number);
    e.target.closest('.srv-model').querySelector('.srv-ctx-val').textContent = ctxLabel(steps[Number(e.target.value)]);
  });
  box.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-model-act]');
    if (!btn) return;
    const row = btn.closest('.srv-model'), act = btn.dataset.modelAct, key = row.dataset.key;
    const msg = (t) => { row.querySelector('.srv-model-msg').textContent = t; };
    const slider = row.querySelector('.srv-ctx');
    const settings = act === 'clear' ? null : {
      context_length: slider.dataset.steps.split(',').map(Number)[Number(slider.value)],
      parallel: Number(row.querySelector('.srv-par').value),
      flash_attention: row.querySelector('.srv-fa').checked,
    };
    row.querySelectorAll('button').forEach((b) => { b.disabled = true; });
    const post = (path, body) => api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    msg('Zapisuję…');
    let res = await post('/pc/models/settings', { key, settings });
    if (res.ok && act === 'reload') {
      msg('Przeładowuję model (do minuty)…');
      res = await post('/pc/models/reload', { key });
    }
    if (!res.ok) { msg(res.body.detail || `Błąd ${res.status}`); row.querySelectorAll('button').forEach((b) => { b.disabled = false; }); return; }
    await loadModels(root, true);
  });
}

const SOURCES = { email: 'Maile (model lokalny)', czat: 'Czat z Odysseusem', raporty: 'Kolejka raportów', frrr: 'Kopia frrr.pl',
  pc: 'Skrypt pc (SSH, trening)', panel: 'Przycisk w tym oknie', inne: 'Inne' };
const kwh = (v) => (v == null ? '–' : `${v.toFixed(2).replace('.', ',')} kWh`);
const whText = (v) => (v == null ? '?' : v >= 1000 ? kwh(v / 1000) : `${Math.round(v)} Wh`);

function renderEnergy(root, e) {
  const box = root.querySelector('.srv-energy');
  if (!e || e.error) { box.innerHTML = errorBox((e && e.error) || 'Brak danych o energii.'); return; }
  const s = energySummary(e);
  const share = e.month_kwh ? Math.round((100 * s.remoteWh) / 1000 / e.month_kwh) : null;
  const quotaPct = (100 * s.calls.used) / s.calls.limit;
  root.querySelector('.srv-energy-age').textContent = e.reading_age_s != null ? `odczyt gniazdka sprzed ${Math.max(1, Math.round(e.reading_age_s / 60))} min` : '';
  const cur = e.session;
  const rows = Object.entries(s.bySource).sort((a, b) => b[1].wh - a[1].wh).map(([by, b]) =>
    `<div class="srv-row"><span class="srv-row-main">${esc(SOURCES[by] || by)}</span><span class="srv-row-note">${esc(`${b.n}× · ${Math.round(b.min)} min · ${whText(b.wh)}`)}</span></div>`);
  const recent = (e.sessions || []).slice(-6).reverse().map((x) =>
    `<div class="srv-row"><span class="srv-row-dim">${esc(fmt(x.start))}</span><span class="srv-row-main">${esc(SOURCES[x.by] || x.by)}</span><span class="srv-row-note">${esc(`${Math.round((x.end - x.start) / 60)} min · ${whText(x.wh)}`)}</span></div>`);
  box.innerHTML = `
    <div class="srv-tiles">
      ${tile('Teraz', e.watts != null ? `${Math.round(e.watts)} W` : '–', esc([e.volts != null ? `${Math.round(e.volts)} V` : '', e.amps != null ? `${e.amps.toFixed(2)} A` : ''].filter(Boolean).join(' · ')))}
      ${tile('Dziś', kwh(e.day_kwh), esc(`miesiąc: ${kwh(e.month_kwh)}`))}
      ${tile('Zdalne uruchomienia', whText(s.remoteWh), esc(`${s.sessions} sesji${share != null ? ` · ${share}% PC` : ''}`))}
      ${tile('eWeLink API', `${s.calls.used.toLocaleString('pl-PL')} / ${s.calls.limit.toLocaleString('pl-PL')}${bar(quotaPct, quotaPct > 80 ? 'srv-hot' : '')}`,
        esc(`zostało ${s.calls.left.toLocaleString('pl-PL')}`))}
    </div>
    ${cur ? `<div class="srv-row"><span class="srv-row-main">Trwa: ${esc(SOURCES[cur.by] || cur.by)}</span>${badge(['run', `od ${fmtTime(cur.start)}`])}<span class="srv-row-note">${esc(whText(cur.wh))}</span></div>` : ''}
    ${rows.join('') || '<div class="srv-empty">W tym miesiącu Odysseus jeszcze nie budził PC (liczone od 14.12).</div>'}
    ${recent.length ? `<div class="srv-sub">Ostatnie sesje</div>${recent.join('')}` : ''}
    <div class="srv-power-note">${esc(`Sesja = od włączenia przez pc-power do wyłączenia; energia z licznika gniazdka (co 10 Wh). Limit eWeLink: 50 000 zapytań/mies.${s.calls.projected != null ? `, prognoza na koniec miesiąca: ${s.calls.projected.toLocaleString('pl-PL')}.` : '.'}${e.token_refreshed ? ` Token odświeżony ${fmt(e.token_refreshed)}.` : ''}`)}</div>`;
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
    <div class="srv-section"><span>Na karcie graficznej</span><span>procesy liczące na GPU</span></div>
    <div class="srv-now"></div>
    <div class="srv-section"><span>Modele LM Studio</span><span>kontekst i sloty, z którymi pc-power ładuje model</span></div>
    <div class="srv-models"><div class="srv-empty">Ładowanie…</div></div>
    <div class="srv-section"><span>Energia</span><span class="srv-energy-age"></span></div>
    <div class="srv-energy"></div>`,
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

// ---- Serwer ----

export const SERVER_ICON_PATHS = '<rect width="20" height="8" x="2" y="2" rx="2"/><rect width="20" height="8" x="2" y="14" rx="2"/><path d="M6 6h.01"/><path d="M6 18h.01"/>';

const sectionError = (v) => (v && v.error ? errorBox(v.error) : '');

// button, badge while it runs, question before it runs (none = harmless)
const ACTIONS = {
  start: ['Włącz', 'Włączanie…'],
  restart: ['Restartuj', 'Restartowanie…', (name) => `Restartuj kontener ${name}?`],
  stop: ['Zatrzymaj', 'Zatrzymywanie…', (name) => `Zatrzymaj kontener ${name}?`],
  tunnel: ['Utwórz tunel', 'Tworzenie tunelu…'],
  'tunnel-off': ['Usuń tunel', 'Usuwanie tunelu…', (name) => `Usunąć tunel do ${name}? Link przestanie działać na Twoich urządzeniach.`],
  funnel: ['Udostępnij publicznie', 'Udostępnianie…', (name) => `Udostępnić ${name} w internecie?\n\nKażdy, kto trafi na ten adres, otworzy aplikację bez Tailscale. Chroni ją tylko jej własne logowanie, jeśli je ma.`],
  'funnel-off': ['Wyłącz publiczny link', 'Wyłączanie linku…', (name) => `Wyłączyć publiczny link do ${name}?`],
};
const DANGER = ['stop', 'funnel'];
const SELF = 'odysseus-odysseus-1';
let pending = null;  // { name, action } while docker works on it

function containerSummary(c) {
  const st = pending?.name === c.name ? ['run', ACTIONS[pending.action][1]] : containerState(c);
  const since = c.state === 'running' ? `od ${daysAgo(c.started)}` : c.finished && !c.finished.startsWith('0001') ? `${daysAgo(c.finished)}` : '';
  const note = [c.cpu_pct ? `CPU ${c.cpu_pct}` : '', c.mem ? `RAM ${c.mem}` : '', c.restarts ? `restartów: ${c.restarts}` : '', since].filter(Boolean).join(' · ');
  const links = (c.links || []).map((l) =>
    `<a class="srv-link" href="${esc(l.url)}" target="_blank" rel="noopener" title="${esc(l.url)}">${l.public ? 'Otwórz (publiczny)' : 'Otwórz'} ↗</a>`).join('');
  return `<span class="srv-row-main">${esc(c.name)}</span>${badge(st)}${links}<span class="srv-row-note">${esc(note)}</span>`;
}

function makeContainerRow(name) {
  const row = document.createElement('details');
  row.className = 'srv-ct';
  row.dataset.name = name;
  row.innerHTML = `<summary class="srv-row"></summary>
    <div class="srv-ct-body">
      <div class="srv-actions">${Object.entries(ACTIONS).map(([a, [label]]) =>
        `<button class="srv-btn${DANGER.includes(a) ? ' srv-danger' : ''}" data-srv-action="${a}:${esc(name)}">${label}</button>`).join('')}</div>
      <div class="srv-shot" hidden></div>
      <pre class="srv-log" tabindex="0" aria-label="Log kontenera ${esc(name)}">Ładowanie…</pre>
    </div>`;
  row.addEventListener('toggle', () => { if (row.open) { loadLog(row); loadShot(row); } });
  return row;
}

async function loadLog(row) {
  const log = row.querySelector('.srv-log');
  const r = await api(`/server/containers/${row.dataset.name}/logs`);
  const text = r.ok ? r.body.log || '(pusto)' : r.body.detail || `Błąd ${r.status}`;
  if (log.textContent === text) return;  // keeps a text selection alive between polls
  const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 5;
  log.textContent = text;
  if (atEnd) log.scrollTop = log.scrollHeight;
}

async function loadShot(row) {
  const box = row.querySelector('.srv-shot');
  box.hidden = row.dataset.web !== '1';
  if (box.hidden) return;
  if (!box.querySelector('img')) box.textContent = 'Robię podgląd strony…';
  const r = await api(`/server/containers/${row.dataset.name}/shot`);
  if (r.ok && !r.body.image) { box.hidden = true; return; }  // a database or a bare API: the log is the preview
  if (!r.ok) { box.textContent = r.body.detail || `Błąd ${r.status}`; return; }
  const img = new Image();
  img.src = r.body.image;
  img.alt = `Strona kontenera ${row.dataset.name}`;
  box.replaceChildren(img);
}

/** Updates rows in place: rebuilding them on every poll would fold the open logs and reset their scroll. */
function renderContainers(box, cs, busy) {
  const rows = new Map([...box.querySelectorAll('.srv-ct')].map((r) => [r.dataset.name, r]));
  const next = cs.map((c) => {
    const row = rows.get(c.name) || makeContainerRow(c.name);
    const running = c.state === 'running' || c.state === 'restarting';
    row.dataset.web = c.web && running ? '1' : '';
    row.querySelector('summary').innerHTML = containerSummary(c);
    const show = { start: !running, restart: running, stop: running && c.name !== SELF };
    row.querySelectorAll('[data-srv-action]').forEach((b) => {
      const action = b.dataset.srvAction.split(':')[0];
      b.hidden = !(show[action] || c.link_actions?.includes(action));
      b.disabled = busy;
    });
    if (row.open) loadLog(row);
    return row;
  });
  const order = cs.map((c) => c.name).join();
  if (box.dataset.order !== order || !box.querySelector('.srv-ct')) box.replaceChildren(...next);
  box.dataset.order = order;
}

function errorRow(e, open) {
  const times = e.count > 1 ? ` · ${e.count}×` : '';
  const text = e.explanation || 'Opis powstanie, gdy lokalny model będzie wolny.';
  return `<details class="srv-ct" data-key="${esc(e.key)}"${open ? ' open' : ''}>
    <summary class="srv-row"><span class="srv-row-main">${esc(e.container)}</span><span class="srv-row-dim">${esc(`${e.time ? fmt(e.time) : ''}${times}`)}</span>
      <span class="srv-row-note srv-explain">${esc(text)}</span></summary>
    <div class="srv-ct-body"><pre class="srv-log" tabindex="0" aria-label="Treść błędu">${esc(e.line)}</pre></div></details>`;
}

let errorsHtml = '';
function renderErrors(box, errs) {
  const open = new Set([...box.querySelectorAll('.srv-ct[open]')].map((r) => r.dataset.key));
  const html = errs.map((e) => errorRow(e, false)).join('')
    || '<div class="srv-empty">Brak błędów w logach działających kontenerów z ostatnich 7 dni.</div>';
  if (html === errorsHtml && box.firstChild) return;  // unchanged: keep scroll and text selection
  errorsHtml = html;
  box.innerHTML = errs.length ? errs.map((e) => errorRow(e, open.has(e.key))).join('') : html;
}

function coresHtml(cpu) {
  if (!cpu.cores) return cpu.error ? errorBox(cpu.error) : '';
  return cpu.cores.map((p, i) => `<div class="srv-core"><span>Rdzeń ${i + 1}</span>${bar(p, p > 85 ? 'srv-hot' : '')}<b>${Math.round(p)}%</b></div>`).join('');
}

function deadline(label, when, hint, bad) {
  return `<div class="srv-row"><span class="srv-row-main">${esc(label)}</span>${badge(bad ? ['err', 'Uwaga'] : ['ok', 'OK'])}<span class="srv-row-note">${esc(when)}${hint ? ` · ${esc(hint)}` : ''}</span></div>`;
}

// ~3.5 GB = qwen3-4b Q4 with its context: the chart answers "is there room to run it on the server".
const MODEL_BYTES = 3.5 * 2 ** 30;
const HISTORY_MS = 5 * 60 * 1000;
const CHARTS = [
  { label: 'RAM zajęty', value: (p, h) => h.total - p.avail, max: (h) => h.total, fmt: fmtBytes,
    ref: (h) => h.total - MODEL_BYTES, refNote: 'linia przerywana: powyżej brak miejsca na model 4B (~3,5 GB)' },
  { label: 'CPU zajęty', value: (p) => p.cpu, max: () => 100, fmt: (v) => `${Math.round(v)}%` },
];
const W = 600, H = 100;
const fmtDay = (v) => toDate(v).toLocaleDateString('pl-PL', { weekday: 'short', day: 'numeric', month: 'short' });
let history = null;
let historyAt = 0;

function chartHtml(c, h, t0, t1) {
  const max = c.max(h);
  const peak = Math.max(...h.points.map((p) => c.value(p, h)));
  const refY = c.ref ? H - (c.ref(h) / max) * H : null;
  return `<div class="srv-chart">
    <div class="srv-chart-head"><span>${esc(c.label)}</span><span>najwięcej: ${esc(c.fmt(peak))} z ${esc(c.fmt(max))}</span></div>
    <div class="srv-chart-plot">
      <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(`${c.label}, 7 dni, najwięcej ${c.fmt(peak)}`)}">
        <line class="srv-grid" x1="0" x2="${W}" y1="${H / 2}" y2="${H / 2}" vector-effect="non-scaling-stroke"/>
        ${refY != null ? `<line class="srv-ref" x1="0" x2="${W}" y1="${refY.toFixed(1)}" y2="${refY.toFixed(1)}" vector-effect="non-scaling-stroke"/>` : ''}
        <path class="srv-line" d="${linePath(h.points, (p) => c.value(p, h), { w: W, h: H, max, t0, t1 })}" vector-effect="non-scaling-stroke"/>
        <line class="srv-cross" y1="0" y2="${H}" vector-effect="non-scaling-stroke" visibility="hidden"/>
      </svg>
      <div class="srv-tip" hidden></div>
    </div>
    <div class="srv-chart-axis"><span>${esc(fmtDay(t0))}</span><span>${esc(fmtDay(t1))}</span></div>
    ${c.refNote ? `<div class="srv-chart-note">${esc(c.refNote)}</div>` : ''}
  </div>`;
}

function drawHistory(root) {
  const box = root.querySelector('.srv-history');
  if (!box || !history) return;
  if (history.error || !history.points?.length) { box.innerHTML = errorBox(history.error || 'Brak danych z sysstat.'); return; }
  const h = history, t0 = h.points[0].t, t1 = h.points[h.points.length - 1].t;
  box.innerHTML = CHARTS.map((c) => chartHtml(c, h, t0, t1)).join('');
  box.querySelectorAll('.srv-chart-plot').forEach((plot, i) => {
    const c = CHARTS[i], cross = plot.querySelector('.srv-cross'), tip = plot.querySelector('.srv-tip');
    plot.addEventListener('pointermove', (e) => {
      const r = plot.getBoundingClientRect(), f = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
      const t = t0 + f * (t1 - t0);
      const p = h.points.reduce((a, b) => (Math.abs(b.t - t) < Math.abs(a.t - t) ? b : a));
      const x = ((p.t - t0) / (t1 - t0 || 1)) * W;
      cross.setAttribute('x1', x); cross.setAttribute('x2', x); cross.setAttribute('visibility', 'visible');
      tip.hidden = false;
      tip.textContent = `${fmt(p.t)} · ${c.fmt(c.value(p, h))}`;
      tip.style.left = `${Math.min(Math.max(f * r.width, 60), r.width - 60)}px`;
    });
    plot.addEventListener('pointerleave', () => { cross.setAttribute('visibility', 'hidden'); tip.hidden = true; });
  });
}

async function loadHistory(root) {
  if (Date.now() - historyAt < HISTORY_MS) {
    if (!root.querySelector('.srv-chart, .srv-history .srv-error')) drawHistory(root);  // window reopened: skeleton is fresh
    return;
  }
  historyAt = Date.now();
  const r = await api('/server/history');
  history = r.ok ? r.body : { error: r.body.detail || `Błąd ${r.status}` };
  drawHistory(root);
}

export function renderServer(root, data, error, busy) {
  const $ = (sel) => root.querySelector(sel);
  loadHistory(root);
  if (error || !data) { $('.srv-tiles').innerHTML = errorBox(error || 'Brak danych'); return; }
  const m = data.memory || {}, d = data.disk || {}, l = data.load || {}, t = data.temps || {}, cpu = data.cpu || {};
  const cs = Array.isArray(data.containers) ? data.containers : [];
  const broken = cs.filter((c) => containerState(c)[0] === 'err');
  const ramPct = m.total ? 100 * (m.total - m.available) / m.total : 0;
  const images = (data.docker_disk || []).find?.((r) => r.type === 'Images');

  $('.srv-alerts').innerHTML = (data.alerts || []).map((a) => `<div class="srv-error">${esc(a)}</div>`).join('');
  $('.srv-tiles').innerHTML = [
    tile('CPU', cpu.pct == null ? '–' : `${Math.round(cpu.pct)}%${bar(cpu.pct, cpu.pct > 85 ? 'srv-hot' : '')}`,
      esc(cpu.error || l.error || `obciążenie ${l['1'].toFixed(2)} na ${l.cpus} rdz.`)),
    tile('Moc CPU', cpu.watts == null ? '–' : `${cpu.watts.toFixed(1).replace('.', ',')} W`,
      cpu.watts == null ? 'brak dostępu do czujnika' : 'sam procesor, bez reszty serwera'),
    tile('Temperatura', t.coretemp != null ? `${Math.round(t.coretemp)}°C` : '–', esc(t.nvme != null ? `CPU · NVMe ${Math.round(t.nvme)}°C` : 'CPU')),
    tile('RAM', m.error ? '–' : `${fmtBytes(m.total - m.available)} / ${fmtBytes(m.total)}${bar(ramPct, ramPct > 85 ? 'srv-hot' : '')}`,
      esc(m.error || (m.swap_used ? `swap: ${fmtBytes(m.swap_used)}` : 'swap nieużywany'))),
    tile('Dysk', d.error ? '–' : `${d.pct}%${bar(d.pct, d.pct > 80 ? 'srv-hot' : '')}`,
      esc(d.error || `wolne ${fmtBytes(d.free)}${images ? ` · obrazy Docker ${images.size}, do odzyskania ${images.reclaimable}` : ''}`)),
    tile('Kontenery', data.containers?.error ? '–' : `${cs.filter((c) => c.state === 'running').length} / ${cs.length}`,
      broken.length ? `<span class="srv-err-text">${esc(`${broken.length} z problemem`)}</span>` : 'działające / wszystkie'),
  ].join('');

  $('.srv-cores').innerHTML = coresHtml(cpu);
  $('.srv-updated').textContent = data.time ? `pomiar ${fmtTime(data.time)}` : '';
  if (cs.length) renderContainers($('.srv-containers'), cs, busy);
  else $('.srv-containers').innerHTML = sectionError(data.containers) || '<div class="srv-empty">Brak kontenerów</div>';

  renderErrors($('.srv-errors'), data.errors || []);

  const f = data.backups?.frrr || {}, o = data.backups?.odysseus || {}, ts = data.tailscale || {}, dep = data.deploy || {};
  const frrrAge = f.last_ok ? Math.round((Date.now() - toDate(f.last_ok)) / 864e5) : null;
  $('.srv-deadlines').innerHTML = [
    f.error ? errorBox(`Kopia frrr.pl: ${f.error}`) : deadline('Kopia frrr.pl', f.last_ok ? `ostatnia udana ${daysAgo(f.last_ok)}` : 'żadna udana kopia z serwera',
      f.running ? 'w toku' : f.last_state ? `ostatnia próba: ${f.last_state}` : '', frrrAge == null || frrrAge >= 8),
    o.error ? errorBox(`Kopia Odysseusa: ${o.error}`) : deadline('Kopia danych Odysseusa', o.last ? daysAgo(o.last) : 'brak', 'robiona przy każdym deployu', !o.last),
    ts.error ? errorBox(`Tailscale: ${ts.error}`) : deadline('Klucz Tailscale serwera', ts.key_expiry ? `wygasa ${fmt(ts.key_expiry)}` : 'nie wygasa',
      ts.days_left != null ? `za ${ts.days_left} dni` : '', ts.days_left != null && ts.days_left <= 14),
    dep.error ? errorBox(`Deploy: ${dep.error}`) : `<div class="srv-row" title="${esc(dep.commit || '')}"><span class="srv-row-main">Odysseus</span>${badge(['idle', dep.image || '?'])}<span class="srv-row-note">${esc(`od ${dep.running_since ? fmt(dep.running_since) : '?'} · ${dep.commit || ''}`)}</span></div>
      <div class="srv-row"><span class="srv-row-main">Rollback</span><span class="srv-row-note">${esc(dep.rollback ? `ops/odysseus/rollback.sh ${dep.rollback} · obrazów do rollbacku: ${dep.rollback_images}` : 'brak')}</span></div>`,
  ].join('');

  const cron = Array.isArray(data.cron) ? data.cron : [];
  $('.srv-cron').innerHTML = sectionError(data.cron) || cron.map((j) => `<div class="srv-row" title="${esc(j.log)}"><span class="srv-row-main">${esc(j.name)}</span>${badge(j.error ? ['err', 'Błąd'] : j.last ? ['ok', daysAgo(j.last)] : ['idle', 'brak logu'])}<span class="srv-row-note">${esc(j.line || '')}</span></div>`).join('');
}

const serverPanel = makePanel({
  id: 'server-modal',
  title: 'Serwer',
  icon: SERVER_ICON_PATHS,
  path: '/server',
  pollMs: 5000,
  skeleton: `
    <div class="srv-alerts"></div>
    <div class="srv-tiles"><div class="srv-empty">Ładowanie…</div></div>
    <div class="srv-cores"></div>
    <div class="srv-section"><span>Historia, 7 dni</span><span>średnie z 10 min (sysstat)</span></div>
    <div class="srv-history"><div class="srv-empty">Ładowanie…</div></div>
    <div class="srv-section"><span>Kontenery</span><span class="srv-updated"></span></div>
    <div class="srv-containers"></div>
    <div class="srv-section"><span>Błędy w logach, 7 dni</span><span>najnowsze na górze</span></div>
    <div class="srv-power-note">Powtórki tego samego błędu są w jednym wpisie. Opisy pisze lokalny model (qwen3-4b) i może się mylić; rozwiń wpis, żeby zobaczyć oryginał.</div>
    <div class="srv-errors"></div>
    <div class="srv-section"><span>Kopie, terminy, wersja</span></div>
    <div class="srv-deadlines"></div>
    <div class="srv-section"><span>Zadania cron</span><span>ostatnia linia logu</span></div>
    <div class="srv-cron"></div>`,
  render: renderServer,
  onAction: (value, act) => {
    const [action, name] = value.split(':');
    const [, doing, question] = ACTIONS[action];
    const warning = name === SELF && action === 'restart' ? '\n\nOkno straci połączenie na kilkanaście sekund, a trwające odpowiedzi czatu się przerwą.' : '';
    if (question && !confirm(question(name) + warning)) return;
    act(async () => {
      pending = { name, action };
      const row = document.querySelector(`#server-modal .srv-ct[data-name="${name}"]`);
      row?.querySelector('.srv-badge')?.replaceWith(document.createRange().createContextualFragment(badge(['run', doing])));
      row?.querySelectorAll('[data-srv-action]').forEach((b) => { b.disabled = true; });
      try {
        return await api(`/server/containers/${name}/${action}`, { method: 'POST' });
      } finally {
        pending = null;
      }
    });
  },
});

// ---- Porządki w vaulcie ----

export const VAULT_ICON_PATHS = '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/><path d="m9 13 2 2 4-4"/>';
const PLAN_STATES = { pending: ['run', 'Czeka'], applying: ['err', 'Przerwany w trakcie'], applied: ['ok', 'Wykonany'], rejected: ['idle', 'Odrzucony'] };

function editsHtml(p) {
  const edits = p.edits || [];
  if (!edits.length) return '';
  const rows = edits.map((e) => {
    const name = e.path.split('/').pop();
    const dir = e.path.slice(0, -name.length);
    const diff = e.diff ? `<pre class="srv-diff">${esc(e.diff)}</pre>` : '';
    return `<details class="srv-edit"><summary><span class="srv-row-dim">${esc(dir)}</span>${esc(name)}${e.note ? ` <span class="srv-row-note">${esc(e.note)}</span>` : ''}</summary>${diff}</details>`;
  }).join('');
  return `<details class="srv-edits"><summary>${edits.length} zmian w notatkach (kliknij, żeby zobaczyć)</summary>${rows}</details>`;
}

function reportHtml(r) {
  if (!r) return '';
  const list = (title, items) => items && items.length
    ? `<div class="srv-report-item"><b>${esc(title)}</b> (${items.length}): ${esc(items.slice(0, 12).join('; '))}${items.length > 12 ? ' …' : ''}</div>` : '';
  const tags = r.tags ? Object.entries(r.tags).map(([t, n]) => `#${t} ×${n}`) : [];
  return `<div class="srv-report">
    ${list('Done wyrównany do checklisty', r.done_sync)}
    ${list('Projekty bez notatki — zostanie utworzona', r.missing_notes)}
    ${list('Taski spoza checklisty (tylko informacja)', r.checklist_missing)}
    ${list('Luźne pliki w Projects/ (zostają)', r.loose)}
    ${list('Tagi — do przejrzenia, nic nie usuwam', tags)}
    ${r.numeric ? `<div class="srv-report-item"><b>Priorytety liczbowe → słowa Tasks</b>: ${r.numeric} (${r.invert_numeric ? '1 = highest' : '5 = highest'})</div>` : ''}
  </div>`;
}

function planHtml(p) {
  const moves = p.moves.map((m, i) => {
    const r = (p.results || [])[i];
    const fail = r && !r.ok ? `<span class="srv-row-note srv-err-text">${esc(r.error || 'błąd')}</span>` : '';
    return `<div class="srv-move"><span class="srv-move-from">${esc(m.from)}</span><span class="srv-move-arrow">→</span><span>${esc(m.to)}</span>${fail}</div>`;
  }).join('');
  const buttons = p.status === 'pending'
    ? `<div class="srv-actions"><button class="srv-btn srv-primary" data-srv-action="approve:${esc(p.id)}">Zatwierdź</button>
       <button class="srv-btn srv-danger" data-srv-action="reject:${esc(p.id)}">Odrzuć</button></div>` : '';
  const when = p.status === 'pending' ? fmt(p.created) : fmt(p.applied || p.rejected || p.created);
  const fixed = p.links_fixed ? ` · poprawione linki w ${p.links_fixed} notatkach` : '';
  const counts = [p.moves.length ? `${p.moves.length} przenosin` : '', (p.edits || []).length ? `${p.edits.length} zmian` : '']
    .filter(Boolean).join(', ');
  const error = p.error && p.status === 'pending' ? `<div class="srv-error">${esc(p.error)}</div>` : '';
  return `<div class="srv-plan">
    <div class="srv-row"><span class="srv-row-main">${esc(p.reason || 'Bez opisu')}</span><span class="srv-row-dim">${esc(when)} · ${esc(counts)}${esc(fixed)}</span>${badge(PLAN_STATES[p.status] || ['idle', p.status])}</div>
    ${error}${p.status === 'pending' ? reportHtml(p.report) : ''}
    <div class="srv-moves">${moves}</div>${editsHtml(p)}${buttons}</div>`;
}

function conflictsHtml(list) {
  if (!list.length) return '<div class="srv-empty">Brak konfliktów w notatkach.</div>';
  const groups = new Map();
  list.forEach((c) => { if (!groups.has(c.original)) groups.set(c.original, []); groups.get(c.original).push(c); });
  const size = (n) => (n == null ? '—' : n < 1024 ? `${n} B` : `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB`);
  const rows = (items) => [...items].map(([orig, copies]) => {
    const name = orig.split('/').pop();
    const dir = orig.slice(0, -name.length);
    const state = copies[0].original_exists ? `oryginał ${size(copies[0].original_size)}` : '<span class="srv-err-text">oryginału brak</span>';
    const list = copies.map((c) => `<div class="srv-move"><span class="srv-row-dim">${esc(c.when)}</span><span>urządzenie ${esc(c.device)}</span><span class="srv-move-from">${size(c.size)}</span></div>`).join('');
    return `<div class="srv-plan"><div class="srv-row"><span class="srv-row-main">${esc(name)}</span><span class="srv-row-dim">${esc(dir)}</span>${badge(['err', `${copies.length} ${copies.length === 1 ? 'kopia' : 'kopie'}`])}<span class="srv-row-note">${state}</span></div><div class="srv-moves">${list}</div></div>`;
  }).join('');
  return rows(groups);
}

export function renderVault(root, data, error) {
  const $ = (sel) => root.querySelector(sel);
  if (error || !data) { $('.srv-pending').innerHTML = errorBox(error || 'Brak danych'); return; }
  const pending = data.plans.filter((p) => p.status === 'pending');
  const done = data.plans.filter((p) => p.status !== 'pending');
  $('.srv-pending').innerHTML = pending.length ? pending.map(planHtml).join('')
    : '<div class="srv-empty">Nic nie czeka. Poproś agenta np. „uporządkuj Inbox” — plan pojawi się tutaj.</div>';
  $('.srv-done').innerHTML = done.length ? done.map(planHtml).join('') : '<div class="srv-empty">Brak wcześniejszych planów.</div>';
  const cs = data.conflicts || [];
  $('.srv-conflicts-count').textContent = cs.length ? `${cs.length} ${cs.length === 1 ? 'kopia' : 'kopii'} w notatkach` : '';
  $('.srv-conflicts').innerHTML = conflictsHtml(cs);
}

const vaultPanel = makePanel({
  id: 'vault-modal',
  title: 'Porządki w vaulcie',
  icon: VAULT_ICON_PATHS,
  path: '/vault',
  pollMs: 10000,
  skeleton: `
    <div class="srv-section"><span>Do zatwierdzenia</span><span>agent tylko proponuje, zatwierdzasz Ty</span></div>
    <div class="srv-pending"><div class="srv-empty">Ładowanie…</div></div>
    <div class="srv-section"><span>Konflikty synchronizacji (Syncthing)</span><span class="srv-conflicts-count"></span></div>
    <div class="srv-conflicts"><div class="srv-empty">Ładowanie…</div></div>
    <div class="srv-section"><span>Historia</span></div>
    <div class="srv-done"></div>`,
  render: renderVault,
  onAction: (action, act) => {
    const [decision, id] = action.split(':');
    if (decision === 'approve' && confirm('Wykonać plan? Zmienione notatki i przeniesione pliki zapiszą się w vaulcie (stare wersje zostają w .stversions).')) {
      act(() => api(`/vault/${id}/approve`, { method: 'POST' }));
    }
    if (decision === 'reject') act(() => api(`/vault/${id}/reject`, { method: 'POST' }));
  },
});

const serverPanels = {
  openVault: vaultPanel.open, closeVault: vaultPanel.close, isVaultOpen: vaultPanel.isOpen,
  openFrrr: frrrPanel.open, closeFrrr: frrrPanel.close, isFrrrOpen: frrrPanel.isOpen,
  openPc: pcPanel.open, closePc: pcPanel.close, isPcOpen: pcPanel.isOpen,
  openServer: serverPanel.open, closeServer: serverPanel.close, isServerOpen: serverPanel.isOpen,
};
export default serverPanels;
