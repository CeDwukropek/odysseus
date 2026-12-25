/**
 * splitLayout.js — split-screen layout for tiled tool windows (fork addition on top of tileManager).
 *
 *  - Side zones: a window dropped on the left/right edge docks there and the chat yields the space
 *    (tileManager.applySideDockYield). Both sides can hold windows at once.
 *  - Stacking: dropping in the upper or lower third of a side edge (or a screen corner) splits that
 *    side into top/bottom. A lone top or bottom window still spans the full height.
 *  - Tabs: dropping on a slot that already holds a window adds it as a tab of that slot.
 *  - Splitters: drag the edge between chat and a side to change its width, and the line between
 *    stacked windows to change the split. Sizes are remembered per side.
 *  - Overlay zones kept from the original tiling: fullscreen (drag over the top edge), maximize
 *    (top strip), top half and bottom half.
 *
 * The geometry functions are pure (no DOM) so node can test them; the DOM part runs only when
 * tileManager calls layoutTiles().
 */

export const EDGE_PX = 24;
export const TOP_MAX_STRIP_PX = 8;
export const TAB_H = 30;
export const MIN_SIDE_W = 320;
export const MIN_CHAT_W = 380;
const FRAC_MIN = 0.2;
const FRAC_MAX = 0.8;
const SIZE_KEY = 'odysseus-split-sizes';

const SIDE_ZONES = {
  'left-half': ['left', 'half'], 'left-top': ['left', 'top'], 'left-bottom': ['left', 'bottom'],
  'right-half': ['right', 'half'], 'right-top': ['right', 'top'], 'right-bottom': ['right', 'bottom'],
};

/** 'right-top' -> 'right'; overlay zones -> null. */
export function sideOf(zone) {
  return SIDE_ZONES[zone] ? SIDE_ZONES[zone][0] : null;
}

/** Zone under the pointer, or null. `safe` is the workspace rect beside the navigation. */
export function zoneAt(x, y, safe) {
  if (y <= 0) return 'fullscreen';
  const H = safe.bottom - safe.top;
  const side = x <= safe.left + EDGE_PX ? 'left' : x >= safe.right - EDGE_PX ? 'right' : null;
  if (side) {
    // corners and the outer thirds of a side edge stack; the middle takes the whole side
    if (y <= safe.top + Math.max(EDGE_PX, H / 3)) return `${side}-top`;
    if (y >= safe.bottom - Math.max(EDGE_PX, H / 3)) return `${side}-bottom`;
    return `${side}-half`;
  }
  if (y <= safe.top + TOP_MAX_STRIP_PX) return 'maximize';
  if (y <= safe.top + EDGE_PX) return 'top-half';
  if (y >= safe.bottom - EDGE_PX) return 'bottom-half';
  return null;
}

/** Side widths that fit: each at least MIN_SIDE_W when possible, the chat keeps MIN_CHAT_W. */
export function sideWidths(safe, sizes, used) {
  const W = safe.right - safe.left;
  const want = {};
  for (const s of ['left', 'right']) {
    if (!used[s]) { want[s] = 0; continue; }
    want[s] = Math.max(MIN_SIDE_W, Math.min(sizes[s] || W / 2, W));
  }
  const room = Math.max(0, W - MIN_CHAT_W);
  const total = want.left + want.right;
  if (total > room && total > 0) {
    const k = room / total;
    want.left = Math.floor(want.left * k);
    want.right = Math.floor(want.right * k);
  }
  return want;
}

function overlayRect(zone, safe, vw, vh) {
  const W = safe.right - safe.left;
  const H = safe.bottom - safe.top;
  switch (zone) {
    case 'fullscreen': return { left: 0, top: 0, width: vw, height: vh };
    case 'maximize': return { left: safe.left, top: safe.top, width: W, height: H };
    case 'top-half': return { left: safe.left, top: safe.top, width: W, height: H / 2 };
    case 'bottom-half': return { left: safe.left, top: safe.top + H / 2, width: W, height: H / 2 };
    default: return null;
  }
}

function slotRect(side, part, safe, widths, frac) {
  const H = safe.bottom - safe.top;
  const w = widths[side];
  const left = side === 'left' ? safe.left : safe.right - w;
  const cut = Math.round(H * frac);
  if (part === 'top') return { left, top: safe.top, width: w, height: cut };
  if (part === 'bottom') return { left, top: safe.top + cut, width: w, height: H - cut };
  return { left, top: safe.top, width: w, height: H };
}

/** Preview rect for a zone before the window is dropped (shows the half the slot will take). */
export function zoneRect(zone, safe, sizes = {}, vw = safe.right, vh = safe.bottom) {
  const over = overlayRect(zone, safe, vw, vh);
  if (over) return over;
  const [side, part] = SIDE_ZONES[zone] || [];
  if (!side) return null;
  const widths = sideWidths(safe, sizes, { left: side === 'left', right: side === 'right' });
  return slotRect(side, part, safe, widths, sizes[`${side}Frac`] || 0.5);
}

/**
 * Lay out every visible tiled window.
 * items: [{ id, zone, z }] in a stable order. Returns rects per id, normalized zones (a full-side
 * window joins the free slot once its side is stacked), tab strips and splitters to draw.
 */
export function computeLayout(items, safe, sizes = {}, vw = safe.right, vh = safe.bottom) {
  const H = safe.bottom - safe.top;
  const zones = {};
  const slots = { left: { top: [], bottom: [], half: [] }, right: { top: [], bottom: [], half: [] } };
  const overlay = {};
  for (const it of items) {
    const [side, part] = SIDE_ZONES[it.zone] || [];
    if (side) slots[side][part].push(it);
    else (overlay[it.zone] ||= []).push(it);
  }
  for (const side of ['left', 'right']) {
    const s = slots[side];
    if (!s.half.length || (!s.top.length && !s.bottom.length)) continue;
    // the side is stacked: full-height windows move into the free slot (bottom if both are taken)
    const target = !s.bottom.length ? 'bottom' : !s.top.length ? 'top' : 'bottom';
    s[target].push(...s.half);
    s.half = [];
  }
  const used = { left: false, right: false };
  for (const side of ['left', 'right']) {
    const s = slots[side];
    used[side] = !!(s.top.length || s.bottom.length || s.half.length);
  }
  const widths = sideWidths(safe, sizes, used);

  const groups = [];
  for (const side of ['left', 'right']) {
    const s = slots[side];
    const frac = Math.min(FRAC_MAX, Math.max(FRAC_MIN, sizes[`${side}Frac`] || 0.5));
    const stacked = s.top.length && s.bottom.length;
    for (const part of ['top', 'bottom', 'half']) {
      if (!s[part].length) continue;
      // a lone top or bottom window spans the whole side
      const rect = stacked ? slotRect(side, part, safe, widths, frac) : slotRect(side, 'half', safe, widths, frac);
      groups.push({ zone: `${side}-${part}`, rect, items: s[part] });
    }
  }
  for (const [zone, its] of Object.entries(overlay)) {
    const rect = overlayRect(zone, safe, vw, vh);
    if (rect) groups.push({ zone, rect, items: its });
  }

  const rects = {};
  const tabs = [];
  for (const g of groups) {
    let r = g.rect;
    if (g.items.length > 1) {
      const active = g.items.reduce((a, b) => (b.z > a.z ? b : a));
      tabs.push({ zone: g.zone, rect: { left: r.left, top: r.top, width: r.width, height: TAB_H },
        ids: g.items.map((i) => i.id), active: active.id });
      r = { left: r.left, top: r.top + TAB_H, width: r.width, height: r.height - TAB_H };
    }
    for (const it of g.items) { rects[it.id] = r; zones[it.id] = g.zone; }
  }

  const splitters = [];
  for (const side of ['left', 'right']) {
    if (!used[side]) continue;
    const x = side === 'left' ? safe.left + widths.left : safe.right - widths.right;
    splitters.push({ kind: 'side', side, x, top: safe.top, height: H });
    const s = slots[side];
    if (s.top.length && s.bottom.length) {
      const frac = Math.min(FRAC_MAX, Math.max(FRAC_MIN, sizes[`${side}Frac`] || 0.5));
      const left = side === 'left' ? safe.left : safe.right - widths.right;
      splitters.push({ kind: 'stack', side, y: safe.top + Math.round(H * frac), left, width: widths[side] });
    }
  }
  return { rects, zones, tabs, splitters, widths };
}

/** New size after dragging a splitter to (x, y). */
export function dragSize(sp, x, y, safe, sizes) {
  const H = safe.bottom - safe.top;
  if (sp.kind === 'side') {
    const w = sp.side === 'left' ? x - safe.left : safe.right - x;
    return { ...sizes, [sp.side]: Math.max(MIN_SIDE_W, Math.round(w)) };
  }
  const frac = Math.min(FRAC_MAX, Math.max(FRAC_MIN, (y - safe.top) / H));
  return { ...sizes, [`${sp.side}Frac`]: Math.round(frac * 1000) / 1000 };
}

// ── DOM ──────────────────────────────────────────────────────────────────────

let _sizes = null;
let _hooks = { safeRect: null, afterLayout: null };
const _handles = new Map();  // key -> element, reused so layout passes don't churn the DOM
const _tabBars = new Map();

export function loadSizes() {
  if (_sizes) return _sizes;
  try { _sizes = JSON.parse(localStorage.getItem(SIZE_KEY) || '{}') || {}; } catch (_) { _sizes = {}; }
  return _sizes;
}

function saveSizes() {
  try { localStorage.setItem(SIZE_KEY, JSON.stringify(_sizes)); } catch (_) {}
}

export function initSplitLayout({ safeRect, afterLayout }) {
  _hooks = { safeRect, afterLayout };
}

// Write only on change: tileManager observes style/class mutations and would loop otherwise.
function setStyle(el, prop, value, important = 'important') {
  if (el.style.getPropertyValue(prop) === value && el.style.getPropertyPriority(prop) === important) return;
  el.style.setProperty(prop, value, important);
}

function tiledContents() {
  return Array.from(document.querySelectorAll('.modal-content[data-_tile-zone], .research-pane[data-_tile-zone]'))
    .filter((c) => {
      if (!c.isConnected || c.classList.contains('hidden') || c.style.display === 'none') return false;
      const modal = c.closest('.modal, .research-overlay');
      if (modal && (modal.classList.contains('hidden') || modal.classList.contains('modal-minimized'))) return false;
      return c.getClientRects().length > 0;
    });
}

function modalOf(c) {
  return c.closest('.modal, .research-overlay') || c;
}

function titleOf(c) {
  const h = modalOf(c).querySelector('.modal-header h4, .modal-header h3, .modal-header h2, .modal-title, .research-title');
  return ((h && h.textContent) || modalOf(c).id || 'Okno').trim().slice(0, 40);
}

let _seq = 0;
function idOf(c) {
  if (!c.dataset._tileId) c.dataset._tileId = String(++_seq);
  return c.dataset._tileId;
}

/** Position every tiled window, draw tabs and splitters, then let tileManager reserve the space. */
export function layoutTiles(animate = false) {
  if (!_hooks.safeRect) return;
  const safe = _hooks.safeRect();
  const contents = tiledContents();
  const byId = new Map(contents.map((c) => [idOf(c), c]));
  const items = contents.map((c) => ({ id: idOf(c), zone: c.dataset._tileZone, z: parseInt(getComputedStyle(modalOf(c)).zIndex, 10) || 0 }));
  const lay = computeLayout(items, safe, loadSizes(), window.innerWidth, window.innerHeight);

  for (const [id, r] of Object.entries(lay.rects)) {
    const c = byId.get(id);
    if (c.dataset._tileZone !== lay.zones[id]) c.dataset._tileZone = lay.zones[id];
    if (animate) {
      c.style.transition = 'left .22s ease, top .22s ease, width .22s ease, height .22s ease';
      setTimeout(() => { c.style.transition = ''; }, 250);
    }
    setStyle(c, 'left', `${Math.round(r.left)}px`);
    setStyle(c, 'top', `${Math.round(r.top)}px`);
    setStyle(c, 'width', `${Math.round(r.width)}px`);
    setStyle(c, 'height', `${Math.round(r.height)}px`);
    setStyle(c, 'max-height', `${Math.round(r.height)}px`);
  }
  drawSplitters(lay.splitters, safe);
  drawTabs(lay.tabs, byId);
  if (_hooks.afterLayout) _hooks.afterLayout();
  return lay;
}

function drawSplitters(splitters, safe) {
  const keep = new Set();
  for (const sp of splitters) {
    const key = `${sp.kind}-${sp.side}`;
    keep.add(key);
    let el = _handles.get(key);
    if (!el) {
      el = document.createElement('div');
      el.className = `split-handle split-handle-${sp.kind}`;
      el.setAttribute('role', 'separator');
      el.setAttribute('aria-orientation', sp.kind === 'side' ? 'vertical' : 'horizontal');
      el.title = sp.kind === 'side' ? 'Przeciągnij, aby zmienić szerokość' : 'Przeciągnij, aby zmienić podział';
      el.addEventListener('pointerdown', (e) => startSplitDrag(e, el));
      el.addEventListener('dblclick', () => resetSize(el._sp));
      document.body.appendChild(el);
      _handles.set(key, el);
    }
    el._sp = sp;
    if (sp.kind === 'side') {
      setStyle(el, 'left', `${Math.round(sp.x) - 4}px`, '');
      setStyle(el, 'top', `${Math.round(sp.top)}px`, '');
      setStyle(el, 'height', `${Math.round(sp.height)}px`, '');
    } else {
      setStyle(el, 'left', `${Math.round(sp.left)}px`, '');
      setStyle(el, 'top', `${Math.round(sp.y) - 4}px`, '');
      setStyle(el, 'width', `${Math.round(sp.width)}px`, '');
    }
  }
  for (const [key, el] of _handles) {
    if (!keep.has(key)) { el.remove(); _handles.delete(key); }
  }
}

function resetSize(sp) {
  if (!sp) return;
  const sizes = loadSizes();
  delete sizes[sp.kind === 'side' ? sp.side : `${sp.side}Frac`];
  saveSizes();
  layoutTiles(true);
}

function startSplitDrag(e, el) {
  const sp = el._sp;
  if (!sp || !_hooks.safeRect) return;
  e.preventDefault();
  el.setPointerCapture(e.pointerId);
  el.classList.add('dragging');
  document.body.classList.add('split-resizing');
  let raf = 0;
  const move = (ev) => {
    _sizes = dragSize(sp, ev.clientX, ev.clientY, _hooks.safeRect(), loadSizes());
    if (!raf) raf = requestAnimationFrame(() => { raf = 0; layoutTiles(); });
  };
  const up = () => {
    el.removeEventListener('pointermove', move);
    el.removeEventListener('pointerup', up);
    el.removeEventListener('pointercancel', up);
    el.classList.remove('dragging');
    document.body.classList.remove('split-resizing');
    // store what actually fit, not the raw pointer position
    const lay = layoutTiles();
    if (lay && sp.kind === 'side' && lay.widths[sp.side]) _sizes[sp.side] = lay.widths[sp.side];
    saveSizes();
    window.dispatchEvent(new Event('resize'));  // windows with their own layout (charts, editors) re-measure
  };
  el.addEventListener('pointermove', move);
  el.addEventListener('pointerup', up);
  el.addEventListener('pointercancel', up);
}

function drawTabs(tabs, byId) {
  const keep = new Set();
  for (const t of tabs) {
    keep.add(t.zone);
    let bar = _tabBars.get(t.zone);
    if (!bar) {
      bar = document.createElement('div');
      bar.className = 'split-tabs';
      bar.setAttribute('role', 'tablist');
      bar.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-tile-id]');
        if (btn) activateTab(btn.dataset.tileId);
      });
      document.body.appendChild(bar);
      _tabBars.set(t.zone, bar);
    }
    setStyle(bar, 'left', `${Math.round(t.rect.left)}px`, '');
    setStyle(bar, 'top', `${Math.round(t.rect.top)}px`, '');
    setStyle(bar, 'width', `${Math.round(t.rect.width)}px`, '');
    const sig = t.ids.map((id) => `${id}:${id === t.active}:${titleOf(byId.get(id))}`).join('|');
    if (bar.dataset.sig !== sig) {
      bar.dataset.sig = sig;
      bar.replaceChildren(...t.ids.map((id) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = `split-tab${id === t.active ? ' active' : ''}`;
        b.setAttribute('role', 'tab');
        b.setAttribute('aria-selected', String(id === t.active));
        b.dataset.tileId = id;
        b.textContent = titleOf(byId.get(id));
        return b;
      }));
    }
    // above every window of the group
    const topZ = Math.max(...t.ids.map((id) => parseInt(getComputedStyle(modalOf(byId.get(id))).zIndex, 10) || 0));
    setStyle(bar, 'z-index', String(topZ + 1), '');
  }
  for (const [zone, bar] of _tabBars) {
    if (!keep.has(zone)) { bar.remove(); _tabBars.delete(zone); }
  }
}

function activateTab(id) {
  const c = document.querySelector(`[data-_tile-id="${CSS.escape(id)}"]`);
  if (!c) return;
  const zone = c.dataset._tileZone;
  const group = tiledContents().filter((x) => x.dataset._tileZone === zone);
  const topZ = Math.max(...group.map((x) => parseInt(getComputedStyle(modalOf(x)).zIndex, 10) || 0));
  modalOf(c).style.setProperty('z-index', String(topZ + 1), 'important');
  layoutTiles();
}

// ── Phone: chat on top, one tool window below, a draggable divider between ──

const MOBILE_KEY = 'odysseus-mobile-split-h';
const MOBILE_MIN = 25;   // % of the screen the window keeps at least
const MOBILE_MAX = 85;
const isPhone = () => window.innerWidth <= 768;

/** Window height (% of screen) for a divider dragged to clientY; null = dragged off the bottom, leave split. */
export function mobileSplitHeight(clientY, vh) {
  if (clientY > vh * 0.9) return null;
  return Math.round(Math.min(MOBILE_MAX, Math.max(MOBILE_MIN, (100 * (vh - clientY)) / vh)));
}

function savedMobileHeight() {
  try { return Number(localStorage.getItem(MOBILE_KEY)) || 50; } catch (_) { return 50; }
}

function setMobileSplit(modal, on) {
  const content = modal.querySelector('.modal-content');
  if (!content) return;
  if (on) document.querySelectorAll('.modal.mobile-split').forEach((m) => { if (m !== modal) setMobileSplit(m, false); });
  modal.classList.toggle('mobile-split', on);
  document.body.classList.toggle('mobile-split-active', on);
  if (on) {
    content.dataset.noSwipeDismiss = '';  // ui.js swipe-to-dismiss would fight the divider
    content.style.removeProperty('transform');
    document.documentElement.style.setProperty('--mobile-split-h', `${savedMobileHeight()}dvh`);
    // own fixed element on the seam: inside the scrolling sheet it would sit under the header
    document.querySelector('body > .split-mobile-handle')?.remove();
    const h = document.createElement('div');
    h.className = 'split-mobile-handle';
    h.setAttribute('role', 'separator');
    h.setAttribute('aria-label', 'Przeciągnij, aby zmienić podział z czatem');
    h.addEventListener('pointerdown', (e) => startMobileDrag(e, modal));
    document.body.appendChild(h);
  } else {
    delete content.dataset.noSwipeDismiss;
    if (!document.querySelector('.modal.mobile-split')) document.querySelector('body > .split-mobile-handle')?.remove();
    if (!document.querySelector('.modal.mobile-split')) document.documentElement.style.removeProperty('--mobile-split-h');
  }
  const btn = modal.querySelector('.split-mobile-btn');
  if (btn) {
    btn.textContent = on ? 'Scal' : 'Podziel';
    btn.setAttribute('aria-pressed', String(on));
  }
  window.dispatchEvent(new Event('resize'));
}

function startMobileDrag(e, modal) {
  e.preventDefault();
  e.stopPropagation();
  const handle = e.currentTarget;
  handle.setPointerCapture(e.pointerId);
  let last = savedMobileHeight();
  const move = (ev) => {
    const h = mobileSplitHeight(ev.clientY, window.innerHeight);
    if (h == null) return;
    last = h;
    document.documentElement.style.setProperty('--mobile-split-h', `${h}dvh`);
  };
  const up = (ev) => {
    handle.removeEventListener('pointermove', move);
    handle.removeEventListener('pointerup', up);
    handle.removeEventListener('pointercancel', up);
    if (ev.type === 'pointerup' && mobileSplitHeight(ev.clientY, window.innerHeight) == null) {
      setMobileSplit(modal, false);  // dragged to the bottom edge: back to a normal sheet
      return;
    }
    try { localStorage.setItem(MOBILE_KEY, String(last)); } catch (_) {}
    window.dispatchEvent(new Event('resize'));
  };
  handle.addEventListener('pointermove', move);
  handle.addEventListener('pointerup', up);
  handle.addEventListener('pointercancel', up);
}

function addMobileButton(modal) {
  if (!isPhone() || !modal || modal.classList.contains('hidden')) return;
  if (modal.id === 'email-lib-modal') return;  // did not work in the mail window
  const header = modal.querySelector(':scope .modal-content .modal-header');
  if (!header || header.querySelector('.split-mobile-btn')) return;
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'split-mobile-btn';
  btn.textContent = 'Podziel';
  btn.title = 'Czat na górze, to okno na dole';
  btn.setAttribute('aria-pressed', 'false');
  btn.addEventListener('click', (e) => {
    e.stopPropagation();
    setMobileSplit(modal, !modal.classList.contains('mobile-split'));
  });
  header.appendChild(btn);
}

/** Watches tool windows opening/closing on phones; call once from tileManager. */
export function initMobileSplit() {
  if (typeof MutationObserver === 'undefined' || !document.body) return;  // non-browser (unit tests)
  const onClass = (records) => {
    for (const r of records) {
      // windows built on open (server panels etc.) arrive as new nodes, reused ones toggle a class
      for (const n of r.addedNodes || []) if (n.classList && n.classList.contains('modal')) addMobileButton(n);
      const m = r.target;
      if (!m.classList || !m.classList.contains('modal')) continue;
      const closed = m.classList.contains('hidden') || m.classList.contains('modal-minimized');
      if (closed && m.classList.contains('mobile-split')) setMobileSplit(m, false);
      else if (!closed) addMobileButton(m);
    }
  };
  new MutationObserver(onClass).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['class'] });
  window.addEventListener('odysseus:modal-opened', (e) => addMobileButton(e.detail && e.detail.modal));
  window.addEventListener('resize', () => {
    if (isPhone()) return;
    document.querySelectorAll('.modal.mobile-split').forEach((m) => setMobileSplit(m, false));  // rotated / desktop: drop split
  });
}
