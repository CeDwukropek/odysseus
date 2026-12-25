// Layout layer of the Email window: header, priority sections, bottom navigation.
// It only moves existing controls (their ids and handlers stay) and renders section headers.
const svg = (d) => `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;

export const SECTIONS = [
  { key: 'urgent', title: 'Pilne', tags: ['urgent'], icon: svg('<path d="M13 2 3 14h9l-1 8 10-12h-9z"/>') },
  { key: 'reply', title: 'Do odpowiedzi', tags: ['reply-soon'], icon: svg('<polyline points="9 17 4 12 9 7"/><path d="M20 18v-2a4 4 0 0 0-4-4H4"/>') },
  { key: 'task', title: 'Do zrobienia', tags: ['action-needed', 'bills'], icon: svg('<polyline points="9 11 12 14 22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>') },
];

/** lists: {tag: emails[]}. Each message lands once, in the first section that claims it. */
export function groupPriorities(lists) {
  const seen = new Set();
  const out = [];
  for (const s of SECTIONS) {
    for (const em of s.tags.flatMap((t) => lists[t] || [])) {
      if (em.is_answered || seen.has(String(em.uid))) continue;
      seen.add(String(em.uid));
      out.push({ ...em, _section: s.key });
    }
  }
  return out;
}

export function shortDate(value, now = new Date()) {
  const d = new Date(value || '');
  if (Number.isNaN(d.getTime())) return '';
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(now) - day(d)) / 86400000);
  if (diff === 0) return d.toLocaleTimeString('pl-PL', { hour: '2-digit', minute: '2-digit' });
  if (diff === 1) return 'Wczoraj';
  const opts = { day: 'numeric', month: 'short' };
  if (d.getFullYear() !== now.getFullYear()) opts.year = 'numeric';
  return d.toLocaleDateString('pl-PL', opts);
}

const collapsedKey = (account) => `odysseus.email.collapsed.${account || 'default'}`;
function collapsedSet(account) {
  try { return new Set(JSON.parse(localStorage.getItem(collapsedKey(account)) || '[]')); } catch { return new Set(); }
}
const SECTION_LIMIT = 5;
const expandedAll = new Set();

export function renderPriorities(grid, emails, { account, createCard, rerender, openInbox }) {
  const collapsed = collapsedSet(account);
  for (const s of SECTIONS) {
    const items = emails.filter((e) => e._section === s.key);
    if (!items.length) continue;
    const open = !collapsed.has(s.key);
    const head = document.createElement('button');
    head.type = 'button';
    head.className = `em-section em-section-${s.key}`;
    head.setAttribute('aria-expanded', String(open));
    head.innerHTML = `${s.icon}<span class="em-section-title">${s.title}</span><span class="em-section-count">${items.length}</span><span class="em-chevron">${svg('<polyline points="6 9 12 15 18 9"/>')}</span>`;
    head.addEventListener('click', () => {
      if (open) collapsed.add(s.key); else collapsed.delete(s.key);
      localStorage.setItem(collapsedKey(account), JSON.stringify([...collapsed]));
      rerender();
    });
    grid.appendChild(head);
    if (!open) continue;
    const all = expandedAll.has(s.key);
    for (const em of all ? items : items.slice(0, SECTION_LIMIT)) grid.appendChild(createCard(em));
    if (!all && items.length > SECTION_LIMIT) {
      const more = document.createElement('button');
      more.type = 'button';
      more.className = 'em-more-btn';
      more.textContent = `Pokaż wszystkie (${items.length})`;
      more.addEventListener('click', () => { expandedAll.add(s.key); rerender(); });
      grid.appendChild(more);
    }
  }
  if (!emails.length) {
    const empty = document.createElement('div');
    empty.className = 'em-empty';
    empty.innerHTML = '<strong>Nic nie czeka</strong><span>Brak pilnych, do odpowiedzi i do zrobienia.</span><button type="button" class="em-more-btn">Otwórz skrzynkę</button>';
    empty.querySelector('button').addEventListener('click', openInbox);
    grid.appendChild(empty);
  }
}

const VIEWS = [
  { key: 'priority', label: 'Priorytety', icon: svg('<path d="M12 3l1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2z"/>') },
  { key: 'inbox', label: 'Skrzynka', icon: svg('<polyline points="22 12 16 12 14 15 10 15 8 12 2 12"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>') },
  { key: 'done', label: 'Gotowe', icon: svg('<circle cx="12" cy="12" r="10"/><polyline points="8 12 11 15 16 9"/>') },
];

export function mountRedesign(modal, { setView, closeReader }) {
  const q = (s) => modal.querySelector(s);
  modal.classList.add('em');
  const header = q('.modal-header');
  const body = q('.modal-body');

  const title = document.createElement('span');
  title.className = 'em-title';
  const folder = q('#email-lib-folder');
  header.prepend(title, folder);
  const actions = q('.email-lib-header-actions');
  actions.prepend(q('#email-lib-accounts'));

  const moreBtn = document.createElement('button');
  moreBtn.type = 'button';
  moreBtn.className = 'em-icon-btn em-overflow-btn';
  moreBtn.setAttribute('aria-label', 'Więcej');
  moreBtn.setAttribute('aria-expanded', 'false');
  moreBtn.innerHTML = svg('<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>');
  actions.insertBefore(moreBtn, q('#email-lib-close'));

  const menu = document.createElement('div');
  menu.className = 'em-overflow';
  menu.hidden = true;
  for (const [sel, label] of [
    ['#email-lib-refresh-btn', 'Odśwież'], ['#email-lib-select-btn', 'Zaznacz'],
    ['#email-attach-btn', 'Tylko z załącznikami'], ['#email-tags-toggle-btn', 'Pokaż tagi'],
    ['#email-reminder-btn', 'Przypomnienia'], ['#email-reminders-clear-btn', 'Usuń przypomnienia'],
    ['#email-lib-settings-btn', 'Ustawienia i konta'],
  ]) {
    const el = q(sel);
    if (!el) continue;
    el.dataset.emLabel = label;
    menu.appendChild(el);
  }
  const ai = body.querySelector(':scope > details');
  if (ai) menu.appendChild(ai);
  body.prepend(menu);
  const toggleMenu = (open) => { menu.hidden = !open; moreBtn.setAttribute('aria-expanded', String(open)); };
  moreBtn.addEventListener('click', (e) => { e.stopPropagation(); toggleMenu(menu.hidden); });
  menu.addEventListener('click', (e) => { if (e.target.closest('button')) toggleMenu(false); });
  modal.addEventListener('click', (e) => { if (!menu.contains(e.target) && !moreBtn.contains(e.target)) toggleMenu(false); });

  const back = document.createElement('button');
  back.type = 'button';
  back.className = 'em-back';
  back.innerHTML = `${svg('<path d="M19 12H5"/><path d="M12 19l-7-7 7-7"/>')}<span>Wstecz</span>`;
  back.addEventListener('click', (e) => { e.stopPropagation(); closeReader(); });
  body.prepend(back);

  // filters live next to the search box
  q('.email-search-row')?.appendChild(q('#email-filter-picker'));

  const nav = document.createElement('nav');
  nav.className = 'em-nav';
  nav.setAttribute('aria-label', 'Widoki poczty');
  for (const v of VIEWS) {
    const b = document.createElement('button');
    b.type = 'button';
    b.dataset.view = v.key;
    b.innerHTML = `${v.icon}<span>${v.label}</span>`;
    b.addEventListener('click', () => setView(v.key));
    nav.appendChild(b);
  }
  const compose = q('#email-lib-compose-btn');
  compose.setAttribute('aria-label', 'Nowa wiadomość');
  compose.title = 'Nowa wiadomość';
  compose.innerHTML = svg('<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>');
  nav.appendChild(compose);
  body.appendChild(nav);

  new ResizeObserver(([entry]) => modal.classList.toggle('em-wide', entry.contentRect.width >= 700)).observe(body);
}

export function syncRedesign(modal, view) {
  if (!modal) return;
  modal.dataset.view = view;
  const v = VIEWS.find((x) => x.key === view) || VIEWS[1];
  const title = modal.querySelector('.em-title');
  if (title) title.textContent = v.label;
  modal.querySelectorAll('.em-nav button[data-view]').forEach((b) => {
    if (b.dataset.view === view) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  });
}
