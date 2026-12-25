// "What is the AI doing with my mail" strip in the Email window, fed by the task run history.
const MAIL_ACTIONS = { check_email_urgency: 'Tagi', extract_email_events: 'Kalendarz' };
const STATUS = { running: '⏳', queued: '… czeka', success: '✓', error: '✗ błąd', skipped: '– nic nowego' };

export function describeRuns(runs) {
  // API timestamps are naive UTC
  const time = (s) => (s ? new Date(/Z|[+-]\d\d:\d\d$/.test(s) ? s : `${s}Z`)
    .toLocaleString('pl-PL', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '');
  const mail = runs.filter((r) => MAIL_ACTIONS[r.action]).slice(0, 10);
  const rows = mail.map((r) => ({
    head: `${time(r.started_at)} ${MAIL_ACTIONS[r.action]} ${STATUS[r.status] || r.status}`,
    text: (r.error || r.result || '').trim(),
  }));
  const active = mail.find((r) => r.status === 'running') || mail.find((r) => r.status === 'queued');
  let title = 'AI: brak przebiegów';
  if (active) title = `AI mieli: ${MAIL_ACTIONS[active.action]} — ${(active.result || 'start…').split('\n')[0]}`;
  else if (rows.length) title = `AI: ostatnio ${rows[0].head}`;
  return { title, rows };
}

export function mountAiActivity(modal) {
  const box = document.createElement('details');
  box.style.cssText = 'font-size:12px;opacity:.85;flex:0 0 auto;';
  const summary = document.createElement('summary');
  summary.style.cursor = 'pointer';
  summary.textContent = 'AI: …';
  const list = document.createElement('div');
  list.style.cssText = 'max-height:35vh;overflow:auto;white-space:pre-wrap;';
  box.append(summary, list);
  modal.querySelector('.modal-body').prepend(box);

  const refresh = async () => {
    if (modal.classList.contains('hidden') || document.hidden) return;
    try {
      const res = await fetch('/api/tasks/runs/recent?limit=60&max_result_chars=1500', { credentials: 'same-origin' });
      if (!res.ok) throw new Error(res.status);
      const { title, rows } = describeRuns((await res.json()).runs || []);
      summary.textContent = title;
      // textContent only: results quote mail subjects
      list.replaceChildren(...rows.map((row) => {
        const el = document.createElement('div');
        el.style.marginTop = '6px';
        const head = document.createElement('strong');
        head.textContent = row.head;
        el.append(head, document.createTextNode(`\n${row.text}`));
        return el;
      }));
    } catch {
      summary.textContent = 'AI: nie udało się pobrać statusu';
    }
  };
  const timer = setInterval(() => (modal.isConnected ? refresh() : clearInterval(timer)), 5000);
  new MutationObserver(refresh).observe(modal, { attributes: true, attributeFilter: ['class'] });
  refresh();
}
