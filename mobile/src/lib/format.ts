export const inr = (n: number): string =>
  '₹' + n.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const when = (iso?: string | null): string => {
  if (!iso) return '—';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
};
export const isBalanced = (entries: { debit: number; credit: number }[]): boolean => {
  const dr = entries.reduce((s, e) => s + e.debit, 0);
  const cr = entries.reduce((s, e) => s + e.credit, 0);
  return Math.abs(dr - cr) < 0.005 && dr > 0;
};
/** https required, except localhost / LAN dev servers (warned in UI). */
export const validateServerUrl = (raw: string): { url: string; insecure: boolean } => {
  const url = raw.trim().replace(/\/+$/, '');
  const m = /^(https?):\/\/([^\s/:]+)(?::\d+)?(\/[^\s]*)?$/.exec(url);
  if (!m) throw new Error('Enter a full URL, e.g. https://api.yourserver.com');
  const host = m[2] ?? '';
  const local = host === 'localhost' || host === '127.0.0.1' || /^192\.168\./.test(host) || /^10\./.test(host) || host.endsWith('.local');
  if (m[1] === 'http' && !local) throw new Error('Use https for a public server — http would expose your sign-in token.');
  return { url, insecure: m[1] === 'http' };
};
