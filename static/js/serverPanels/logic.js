// Pure helpers for the server panels, kept DOM-free so node can test them.

/** '"C:\...\python.exe" train.py --epochs 50' -> 'python train.py --epochs 50' (the window is narrow; the title keeps it all). */
export function prettyCmd(cmdline, fallback = '') {
  const m = /^\s*(?:"([^"]+)"|(\S+))\s*([\s\S]*)$/.exec(cmdline || '');
  if (!m) return fallback;
  const exe = (m[1] || m[2]).split(/[\\/]/).pop().replace(/\.exe$/i, '');
  // Only real paths (drive letter or ./ prefix): a backslash inside `python -c "...\n..."` is not a folder.
  const args = m[3].replace(/"(?:[A-Za-z]:|\.{1,2})[\\/][^"]*"|(?:[A-Za-z]:|\.{1,2})[\\/]\S*/g, (path) => path.replace(/"/g, '').split(/[\\/]/).pop());
  return `${exe} ${args}`.trim();
}

/** 10106650624 -> '9.4 GB' */
export function fmtBytes(n) {
  if (n == null) return '–';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
  return `${n.toFixed(i >= 3 ? 1 : 0)} ${units[i]}`;
}

/** Container -> [badge class, label]. Exit 0/143 is a clean stop; anything else or OOM is a crash. */
export function containerState(c) {
  if (c.state === 'running') {
    if (c.health === 'unhealthy') return ['err', 'Unhealthy'];
    if (c.health === 'starting') return ['run', 'Startuje'];
    return ['ok', 'Działa'];
  }
  if (c.state === 'restarting') return ['run', 'Restartuje się'];
  if (c.stopped) return ['idle', 'Zatrzymany'];  // stopped from the window: 137 here is not a crash
  if (c.oom) return ['err', 'Zabity (OOM)'];
  if (c.state === 'exited' && ![0, 143].includes(c.exit_code)) return ['err', `Padł (kod ${c.exit_code})`];
  return ['idle', c.state === 'created' ? 'Utworzony' : 'Zatrzymany'];
}

/** Samples -> SVG path in a w×h box (y = 0..max). A gap longer than maxGap seconds (reboot, lost day) breaks the line. */
export function linePath(points, value, { w, h, max, t0, t1, maxGap = 1800 }) {
  let d = '';
  let prev = null;
  for (const p of points) {
    const x = ((p.t - t0) / (t1 - t0 || 1)) * w;
    const y = h - (Math.max(0, Math.min(value(p), max)) / max) * h;
    d += `${prev == null || p.t - prev > maxGap ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`;
    prev = p.t;
  }
  return d;
}

/** pc-power /energy -> this month's remote sessions per source, and the eWeLink quota with a month-end projection. */
export function energySummary(e, now = new Date()) {
  const month = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
  const monthStart = new Date(now.getFullYear(), now.getMonth(), 1).getTime() / 1000;
  const bySource = {};
  let wh = 0;
  for (const s of (e.sessions || []).filter((x) => x.start >= monthStart)) {
    const b = (bySource[s.by] ||= { n: 0, wh: 0, min: 0 });
    b.n += 1; b.wh += s.wh || 0; b.min += (s.end - s.start) / 60; wh += s.wh || 0;
  }
  const used = e.calls?.[month] || 0, limit = e.call_limit || 50000;
  const daysInMonth = new Date(now.getFullYear(), now.getMonth() + 1, 0).getDate();
  const elapsedDays = now.getDate() - 1 + (now.getHours() * 60 + now.getMinutes()) / 1440;
  const projected = elapsedDays > 0.5 ? Math.round((used / elapsedDays) * daysInMonth) : null;
  return { bySource, remoteWh: wh, sessions: Object.values(bySource).reduce((a, b) => a + b.n, 0), calls: { used, limit, left: Math.max(0, limit - used), projected } };
}
