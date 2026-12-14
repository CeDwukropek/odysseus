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
