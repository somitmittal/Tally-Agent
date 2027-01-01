import type { BridgeApi } from './client';
import { ApiError } from './client';
import type { Connector, Session, UploadFile, Voucher, VoucherStatus } from '../types';

/**
 * Demo mode: invented sample data, in-memory only, clearly labelled in the UI.
 * Restrictions (enforced here, not just copy): no network, no real upload leaves
 * the device, approve/reject only mutate local sample state and NEVER post to
 * Tally, pairing accepts only the sample code, credits are fictional.
 */
const delay = (ms = 450) => new Promise<void>(r => setTimeout(r, ms));
const now = () => new Date().toISOString();

const seed: Voucher[] = [
  { id: 'demo-1', date: '2026-12-28', type: 'Purchase', party: 'Sharma Traders (sample)', narration: 'Sample invoice — office supplies', amount: 12480, status: 'pending', source: 'Photo (sample)', confidence: 0.96, createdAt: now(), entries: [{ ledger: 'Office Expenses', debit: 10576.27, credit: 0 }, { ledger: 'Input CGST', debit: 951.87, credit: 0 }, { ledger: 'Input SGST', debit: 951.86, credit: 0 }, { ledger: 'Sharma Traders', debit: 0, credit: 12480 }] },
  { id: 'demo-2', date: '2026-12-27', type: 'Payment', party: 'City Power Ltd (sample)', narration: 'Sample electricity bill', amount: 6320, status: 'pending', source: 'PDF (sample)', confidence: 0.91, createdAt: now(), entries: [{ ledger: 'Electricity Charges', debit: 6320, credit: 0 }, { ledger: 'HDFC Bank', debit: 0, credit: 6320 }] },
  { id: 'demo-3', date: '2026-12-26', type: 'Receipt', party: 'Acme Retail (sample)', narration: 'Sample receipt against invoice 1042', amount: 45000, status: 'completed', source: 'Excel (sample)', confidence: 0.98, createdAt: now(), tallyRef: 'DEMO-ONLY', entries: [{ ledger: 'HDFC Bank', debit: 45000, credit: 0 }, { ledger: 'Acme Retail', debit: 0, credit: 45000 }] },
];

export class DemoBridgeApi implements BridgeApi {
  private vouchers: Voucher[] = seed.map(v => ({ ...v, entries: [...v.entries] }));
  private connectorList: Connector[] = [
    { id: 'demo-c1', name: 'Office PC (sample)', company: 'Sample Company Pvt Ltd', status: 'online', lastSeenAt: now(), version: 'demo', detail: 'Sample connector — not a real Tally connection' },
  ];
  async login(): Promise<Session> { throw new ApiError('Demo mode has no sign-in.'); }
  async me(): Promise<Session> {
    await delay(150);
    const workspaces = [
      { id: 'demo-ws', name: 'Demo workspace', role: 'viewer' as const, company: 'Sample Company Pvt Ltd' },
      { id: 'demo-ws-2', name: 'Demo workspace 2', role: 'viewer' as const, company: 'Second Sample Co' },
    ];
    return { mode: 'demo', user: { id: 'demo', name: 'Demo user', email: 'demo@sample.invalid' }, workspaces, workspace: workspaces[0] as Session['workspace'] };
  }
  async selectWorkspace(id: string) {
    const s = await this.me();
    const w = s.workspaces.find(x => x.id === id);
    if (!w) throw new ApiError('That sample workspace does not exist.');
    return w;
  }
  async credits() { await delay(200); return { balance: 120, usedThisMonth: 35, plan: 'Demo (fictional)', paymentsLive: false }; }
  async vouchers(status: VoucherStatus) { await delay(250); return this.vouchers.filter(v => v.status === status); }
  async upload(file: UploadFile, _password?: string) {
    await delay(900);
    const v: Voucher = { id: 'demo-' + Date.now(), date: new Date().toISOString().slice(0, 10), type: 'Purchase', party: 'Sample party (from ' + file.name + ')', narration: 'Demo parse — file never left this device', amount: 2500, status: 'pending', source: 'Demo upload', confidence: 0.9, createdAt: now(), entries: [{ ledger: 'Purchase Account', debit: 2500, credit: 0 }, { ledger: 'Sample party', debit: 0, credit: 2500 }] };
    this.vouchers = [v, ...this.vouchers]; return v;
  }
  async approve(id: string) { return this.mutate(id, 'completed'); }
  async reject(id: string) { return this.mutate(id, 'rejected'); }
  private async mutate(id: string, status: VoucherStatus) {
    await delay(300);
    const v = this.vouchers.find(x => x.id === id);
    if (!v) throw new ApiError('Sample voucher not found.');
    v.status = status; if (status === 'completed') v.tallyRef = 'DEMO-ONLY — not posted to Tally';
    return { ...v };
  }
  async connectors() { await delay(200); return [...this.connectorList]; }
  async pairConnector(code: string) {
    await delay(500);
    if (code.trim() !== '000000') throw new ApiError('Demo mode only accepts the sample pairing code 000000. Real pairing needs a signed-in workspace.');
    const c: Connector = { id: 'demo-c2', name: 'Paired sample PC', company: 'Sample Company Pvt Ltd', status: 'online', lastSeenAt: now(), detail: 'Sample only' };
    this.connectorList = [...this.connectorList, c]; return c;
  }
  async health() { return { ok: true, detail: 'Demo mode — no server contacted' }; }
  async logout() { /* nothing stored */ }
}
