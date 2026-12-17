// Settings of the Obsidian projects integration, shown inside Calendar settings:
// what goes to the "Projekty" calendar and how it looks, push reminders, morning digest, research model.
// The vault stays the source; this only decides what the read-only calendar and notifications show.

const API = `${window.location.origin}/api/projects`;
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const input = 'font-size:12px;padding:3px 6px;border-radius:4px;border:1px solid var(--border);background:var(--panel);color:var(--fg);';
const btn = 'font-size:12px;padding:3px 10px;border-radius:4px;border:1px solid var(--border);background:var(--panel);color:var(--fg);cursor:pointer;';
const row = 'display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:4px 0;';
const sub = 'font-size:11px;opacity:0.6;margin:10px 0 2px;';
const hint = 'font-size:10px;opacity:0.45;margin-top:2px;';

const PRIOS = [['lowest', 'wszystkie'], ['low', 'low i wyżej'], ['normal', 'normal i wyżej'], ['medium', 'medium i wyżej'], ['high', 'high i wyżej'], ['highest', 'tylko highest']];
const PALETTE = ['#e57373', '#64b5f6', '#81c784', '#ffb74d', '#ba68c8', '#4db6ac', '#f06292', '#a1887f', '#90a4ae', '#dce775', '#7986cb', '#ff8a65'];
// Same hash as the server (md5 is not in the browser), so this only seeds the picker; the server decides.
const seed = (key) => PALETTE[[...key].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7) % PALETTE.length];

function check(id, label, on) {
  return `<label style="display:inline-flex;gap:4px;align-items:center;cursor:pointer;"><input type="checkbox" data-k="${id}" ${on ? 'checked' : ''}>${esc(label)}</label>`;
}

function select(id, value, options) {
  return `<select data-k="${id}" style="${input}">${options.map(([v, l]) => `<option value="${esc(v)}" ${String(v) === String(value) ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select>`;
}

function chips(kind, items, selected) {
  if (!items.length) return '<span style="opacity:.5">brak</span>';
  const sel = new Set(selected.map((x) => x.toLowerCase()));
  return items.map((name) => `<label style="display:inline-flex;gap:3px;align-items:center;padding:1px 6px;border:1px solid var(--border);border-radius:10px;cursor:pointer;">
    <input type="checkbox" data-chip="${kind}" value="${esc(name)}" ${sel.has(name.toLowerCase()) ? 'checked' : ''}>${esc(name)}</label>`).join(' ');
}

function colors(kind, names, map) {
  return names.map((n) => `<label style="display:inline-flex;gap:4px;align-items:center;margin-right:8px;">
    <input type="color" data-color="${kind}" data-name="${esc(n)}" value="${esc(map[n] || seed((kind === 'tag' ? 'tag:' : 'project:') + n))}" style="width:22px;height:18px;padding:0;border:none;background:none;">${esc(n)}</label>`).join('');
}

function minutesText(list) {
  return (list || []).map((m) => (m % 1440 === 0 ? `${m / 1440}d` : m % 60 === 0 ? `${m / 60}h` : `${m}m`)).join(', ');
}

function parseMinutes(text) {
  return String(text || '').split(/[,\s]+/).filter(Boolean).map((t) => {
    const m = /^(\d+)\s*([dhm]?)$/i.exec(t);
    if (!m) return null;
    const n = Number(m[1]);
    return { d: n * 1440, h: n * 60, m: n, '': n }[m[2].toLowerCase()];
  }).filter((x) => x != null);
}

function view(data) {
  const s = data.settings, c = s.calendar, r = s.reminders, d = s.digest, rs = s.research;
  const statuses = Object.entries(data.statuses);
  const projectNames = data.projects.map((p) => p.name);
  const last = data.status?.last_sync ? `ostatnia synchronizacja ${new Date(data.status.last_sync).toLocaleString()}` : 'jeszcze nie synchronizowano';
  return `
    <div style="${row}">${check('calendar.enabled', 'Pokazuj projekty w kalendarzu', c.enabled)}</div>
    <div style="${sub}">Statusy projektów</div>
    <div style="${row}">${statuses.map(([k, l]) => `<label style="display:inline-flex;gap:4px;align-items:center;"><input type="checkbox" data-status="${k}" ${c.statuses.includes(k) ? 'checked' : ''}>${esc(l)}</label>`).join(' ')}</div>
    <div style="${sub}">Tagi</div>
    <div style="${row}">${select('calendar.tags_mode', c.tags_mode, [['all', 'wszystkie tagi'], ['include', 'tylko zaznaczone'], ['exclude', 'wszystkie oprócz zaznaczonych']])}</div>
    <div style="${row}">${chips('tags', data.tags, c.tags)}</div>
    <div style="${sub}">Ukryte projekty</div>
    <div style="${row}">${chips('hidden', projectNames, c.hidden_projects)}</div>
    <div style="${sub}">Co jest wydarzeniem</div>
    <div style="${row}">${check('calendar.tasks', 'Taski z terminem', c.tasks)} ${check('calendar.show_subtasks', 'podzadania', c.show_subtasks)} ${check('calendar.show_done', 'zrobione (z ✓)', c.show_done)}</div>
    <div style="${row}">Min. priorytet tasku ${select('calendar.min_priority', c.min_priority, PRIOS)}
      · Projekt jako pasek ${select('calendar.project_spans', c.project_spans, [['with_end', 'gdy ma datę końca'], ['always', 'zawsze (do dziś, jeśli trwa)'], ['never', 'nigdy']])}</div>
    <div style="${row}">${check('calendar.project_milestones', 'Start i koniec projektu jako osobne wydarzenia', c.project_milestones)}</div>
    <div style="${row}">Task z godziną trwa ${`<input type="number" min="5" max="480" step="5" data-k="calendar.task_duration_min" value="${c.task_duration_min}" style="${input}width:64px;">`} min</div>
    <div style="${sub}">Kalendarze i kolory</div>
    <div style="${row}">Podział ${select('calendar.split', c.split, [['single', 'jeden kalendarz „Projekty”'], ['per_project', 'osobny na projekt'], ['per_tag', 'osobny na tag'], ['per_status', 'osobny na status']])}
      · Kolor wg ${select('calendar.color_by', c.color_by, [['project', 'projektu'], ['tag', 'tagu'], ['priority', 'priorytetu'], ['status', 'statusu']])}</div>
    <div style="${row}" data-colors="tag" ${c.color_by === 'tag' ? '' : 'hidden'}>${colors('tag', data.tags, c.tag_colors)}</div>
    <div style="${row}" data-colors="project" ${c.color_by === 'project' ? '' : 'hidden'}>${colors('project', projectNames, c.project_colors)}</div>
    <div style="${sub}">Tytuły</div>
    <div style="${row}">Task <input data-k="calendar.task_title" value="${esc(c.task_title)}" style="${input}width:180px;">
      Projekt <input data-k="calendar.project_title" value="${esc(c.project_title)}" style="${input}width:140px;"></div>
    <div style="${hint}">Pola: {project} {task} {priority} {section} {status}</div>

    <div style="${sub}">Przypomnienia push</div>
    <div style="${row}">${check('reminders.enabled', 'Włączone', r.enabled)} · od priorytetu ${select('reminders.min_priority', r.min_priority, PRIOS)}</div>
    <div style="${row}">Przed terminem tasku <input data-k="reminders.task_offsets_min" data-minutes value="${esc(minutesText(r.task_offsets_min))}" style="${input}width:110px;">
      Przed końcem projektu <input data-k="reminders.project_end_offsets_min" data-minutes value="${esc(minutesText(r.project_end_offsets_min))}" style="${input}width:90px;"></div>
    <div style="${row}">Termin bez godziny liczy się od <input type="number" min="0" max="23" data-k="reminders.all_day_hour" value="${r.all_day_hour}" style="${input}width:52px;">:00</div>
    <div style="${hint}">Np. „1d, 1h, 15m”. Godzinę można dopisać w tasku: due: 2026-12-20T14:00.</div>

    <div style="${sub}">Poranny skrót</div>
    <div style="${row}">${check('digest.enabled', 'Włączony', d.enabled)} o <input type="time" data-k="digest.time" value="${esc(d.time)}" style="${input}">
      na <input type="number" min="0" max="14" data-k="digest.days_ahead" value="${d.days_ahead}" style="${input}width:52px;"> dni do przodu</div>
    <div style="${row}">${check('digest.include_overdue', 'zaległe', d.include_overdue)} ${check('digest.include_undated_high', 'highest bez terminu', d.include_undated_high)}
      <button type="button" data-act="digest" style="${btn}">Wyślij teraz</button></div>

    <div style="${sub}">Research (lokalny model na PC)</div>
    <div style="${row}">Model <input data-k="research.model" value="${esc(rs.model)}" style="${input}width:200px;">
      szybki <input type="number" min="2" max="30" data-k="research.quick_minutes" value="${rs.quick_minutes}" style="${input}width:52px;"> min,
      dogłębny <input type="number" min="5" max="120" data-k="research.deep_minutes" value="${rs.deep_minutes}" style="${input}width:52px;"> min</div>
    <div style="${row}">${check('research.propose_tasks', 'Proponuj taski z wyników (do zatwierdzenia)', rs.propose_tasks)}</div>

    <div style="${row}margin-top:10px;"><button type="button" data-act="save" style="${btn}">Zapisz</button>
      <button type="button" data-act="sync" style="${btn}">Synchronizuj teraz</button>
      <span data-msg style="font-size:11px;opacity:.7;">${esc(last)}</span></div>
    <div style="${hint}">Kalendarz projektów jest tylko do odczytu: zmiany w Obsidianie albo przez agenta pojawiają się tu w ciągu minuty.</div>`;
}

function collect(box, data) {
  const s = structuredClone(data.settings);
  box.querySelectorAll('[data-k]').forEach((el) => {
    const [group, key] = el.dataset.k.split('.');
    let v = el.type === 'checkbox' ? el.checked : el.value;
    if (el.hasAttribute('data-minutes')) v = parseMinutes(v);
    else if (el.type === 'number') v = Number(v);
    s[group][key] = v;
  });
  s.calendar.statuses = [...box.querySelectorAll('[data-status]:checked')].map((el) => el.dataset.status);
  s.calendar.tags = [...box.querySelectorAll('[data-chip="tags"]:checked')].map((el) => el.value);
  s.calendar.hidden_projects = [...box.querySelectorAll('[data-chip="hidden"]:checked')].map((el) => el.value);
  const pick = (kind) => Object.fromEntries([...box.querySelectorAll(`[data-color="${kind}"]`)]
    .filter((el) => el.dataset.touched || (s.calendar[`${kind}_colors`] || {})[el.dataset.name])
    .map((el) => [el.dataset.name, el.value]));
  s.calendar.tag_colors = pick('tag');
  s.calendar.project_colors = pick('project');
  return s;
}

export async function renderProjectsSettings(box, onCalendarChanged) {
  if (!box) return;
  const msg = (text) => { const el = box.querySelector('[data-msg]'); if (el) el.textContent = text; };
  let data;
  try {
    const res = await fetch(`${API}/settings`, { credentials: 'same-origin' });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `HTTP ${res.status}`);
    data = await res.json();
  } catch (err) {
    box.textContent = `Nie udało się odczytać ustawień projektów: ${err.message}`;
    return;
  }
  box.innerHTML = view(data);
  box.querySelector('[data-k="calendar.color_by"]').addEventListener('change', (e) => {
    box.querySelectorAll('[data-colors]').forEach((el) => { el.hidden = el.dataset.colors !== e.target.value; });
  });
  box.querySelectorAll('[data-color]').forEach((el) => el.addEventListener('input', () => { el.dataset.touched = '1'; }));
  const call = async (path, method, body) => {
    const res = await fetch(`${API}${path}`, { method, credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
    const out = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(out.detail || `HTTP ${res.status}`);
    return out;
  };
  const counts = (c) => (c ? `nowe ${c.created}, zmienione ${c.updated}, usunięte ${c.deleted}` : 'bez zmian');
  box.addEventListener('click', async (e) => {
    const act = e.target.closest('[data-act]')?.dataset.act;
    if (!act) return;
    e.target.disabled = true;
    try {
      if (act === 'save') {
        msg('Zapisywanie…');
        const out = await call('/settings', 'PUT', { settings: collect(box, data) });
        data.settings = out.settings;
        msg(`Zapisano · ${counts(out.sync)}`);
        onCalendarChanged?.();
      } else if (act === 'sync') {
        msg('Synchronizacja…');
        const out = await call('/sync', 'POST');
        msg(`Zsynchronizowano · ${counts(out.sync)}`);
        onCalendarChanged?.();
      } else if (act === 'digest') {
        const out = await call('/digest/test', 'POST');
        msg(out.sent ? `Wysłano na ${out.sent} urządz.: ${out.title}` : (out.message || 'Brak urządzeń z włączonymi powiadomieniami.'));
      }
    } catch (err) {
      msg(err.message);
    } finally {
      e.target.disabled = false;
    }
  });
}
