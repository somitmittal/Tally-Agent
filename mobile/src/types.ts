export type Mode = 'live' | 'demo';
export interface User { id: string; name: string; email: string; }
export interface Workspace { id: string; name: string; role: 'owner' | 'admin' | 'member' | 'viewer'; company?: string; }
export interface Credits { balance: number; usedThisMonth: number; plan: string; paymentsLive?: boolean; }
export type VoucherStatus = 'pending' | 'completed' | 'rejected' | 'processing' | 'failed';
export interface LedgerEntry { ledger: string; debit: number; credit: number; }
export interface Voucher {
  id: string; date: string; type: string; party: string; narration: string;
  amount: number; status: VoucherStatus; source: string; confidence?: number;
  entries: LedgerEntry[]; createdAt: string; tallyRef?: string | null; error?: string | null;
}
export type ConnectorStatus = 'online' | 'offline' | 'pairing' | 'error';
export interface Connector {
  id: string; name: string; company: string; status: ConnectorStatus;
  lastSeenAt?: string | null; version?: string | null; detail?: string | null;
}
export interface Session { mode: Mode; user: User; workspaces: Workspace[]; workspace: Workspace; }
export interface UploadFile { uri: string; name: string; mimeType: string; size?: number; }
export type Tab = 'home' | 'upload' | 'review' | 'queue' | 'connectors' | 'settings';
