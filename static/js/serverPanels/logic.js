// Pure helpers for the server panels, kept DOM-free so node can test them.

/** '"C:\...\python.exe" train.py --epochs 50' -> 'python train.py --epochs 50' (the window is narrow; the title keeps it all). */
export function prettyCmd(cmdline, fallback = '') {
  const m = /^\s*(?:"([^"]+)"|(\S+))\s*([\s\S]*)$/.exec(cmdline || '');
  if (!m) return fallback;
  const exe = (m[1] || m[2]).split(/[\\/]/).pop().replace(/\.exe$/i, '');
  const args = m[3].replace(/"([^"\s]*[\\/][^"\s]*)"|(\S*[\\/]\S+)/g, (path) => path.replace(/"/g, '').split(/[\\/]/).pop());
  return `${exe} ${args}`.trim();
}
