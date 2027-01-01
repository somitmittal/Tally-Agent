import type { Connector, Credits, Session, UploadFile, Voucher, VoucherStatus, Workspace } from '../types';
import { tokenStore } from '../storage/secure';

/**
 * Platform API client. The assumed contract is documented in ../API_CONTRACT.md —
 * the current local web server has no credits/connector/mobile-auth endpoints yet,
 * so every path below is the contract the platform backend must implement.
 */
export class ApiError extends Error {
  constructor(
    message: string,
    public status = 0,
    public offline = false,
    public errorCode?: string,
  ) { super(message); }
}

export interface BridgeApi {
  login(email: string, password: string): Promise<Session>;
  me(): Promise<Session>;
  selectWorkspace(id: string): Promise<Workspace>;
  credits(): Promise<Credits>;
  vouchers(status: VoucherStatus): Promise<Voucher[]>;
  upload(file: UploadFile, password?: string): Promise<Voucher>;
  approve(id: string): Promise<Voucher>;
  reject(id: string, reason?: string): Promise<Voucher>;
  connectors(): Promise<Connector[]>;
  pairConnector(code: string): Promise<Connector>;
  health(): Promise<{ ok: boolean; detail: string }>;
  logout(): Promise<void>;
}

const TIMEOUT_MS = 20000;

export class HttpBridgeApi implements BridgeApi {
  constructor(private baseUrl: string, private workspaceId: string | null,
              private onUnauthorized: () => void) {}
  setWorkspace(id: string | null) { this.workspaceId = id; }

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const token = await tokenStore.get();
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
    let res: Response;
    try {
      res = await fetch(this.baseUrl + path, {
        ...init, signal: ctrl.signal,
        headers: {
          Accept: 'application/json',
          ...(init.body && !(init.body instanceof FormData) ? { 'Content-Type': 'application/json' } : {}),
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...(this.workspaceId ? { 'X-Workspace-Id': this.workspaceId } : {}),
          ...(init.headers ?? {}),
        },
      });
    } catch (e) {
      const aborted = e instanceof Error && e.name === 'AbortError';
      throw new ApiError(aborted
        ? 'The server took too long to respond. Check the server URL in Settings and try again.'
        : 'You appear to be offline, or the server is unreachable. Nothing was sent — try again when connected.',
        0, true);
    } finally { clearTimeout(timer); }

    const text = await res.text().catch(() => '');
    let data: unknown = null;
    try { data = text ? JSON.parse(text) : null; } catch { /* non-JSON error page */ }
    if (res.status === 401) { this.onUnauthorized(); throw new ApiError('Your session has expired. Please sign in again.', 401); }
    if (!res.ok) {
      const payload = data as { error?: string; message?: string; error_code?: string } | null;
      const msg = payload?.error
        ?? payload?.message
        ?? `Server error (${res.status}). Please try again.`;
      throw new ApiError(msg, res.status, false, payload?.error_code);
    }
    return data as T;
  }
  private post<T>(path: string, body?: unknown): Promise<T> {
    return this.request<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) });
  }

  async login(email: string, password: string): Promise<Session> {
    const r = await this.post<{ accessToken: string; refreshToken?: string; user: Session['user']; workspaces: Workspace[] }>(
      '/api/mobile/v1/auth/login', { email: email.trim().toLowerCase(), password });
    if (!r.accessToken || !r.workspaces?.length) throw new ApiError('Server returned an incomplete sign-in response.');
    await tokenStore.set(r.accessToken, r.refreshToken);
    const workspace = r.workspaces[0] as Workspace;
    this.workspaceId = workspace.id;
    return { mode: 'live', user: r.user, workspaces: r.workspaces, workspace };
  }
  async me(): Promise<Session> {
    const r = await this.request<{ user: Session['user']; workspaces: Workspace[]; workspaceId: string }>('/api/mobile/v1/me');
    const workspace = r.workspaces.find(w => w.id === r.workspaceId) ?? (r.workspaces[0] as Workspace);
    this.workspaceId = workspace.id;
    return { mode: 'live', user: r.user, workspaces: r.workspaces, workspace };
  }
  async selectWorkspace(id: string): Promise<Workspace> {
    const w = await this.post<Workspace>(`/api/mobile/v1/workspaces/${encodeURIComponent(id)}/select`);
    this.workspaceId = id; return w;
  }
  credits() { return this.request<Credits>('/api/mobile/v1/billing/credits'); }
  async vouchers(status: VoucherStatus) {
    const r = await this.request<{ vouchers: Voucher[] }>(`/api/mobile/v1/vouchers?status=${status}`);
    return r.vouchers ?? [];
  }
  upload(file: UploadFile, password?: string) {
    const form = new FormData();
    // React Native FormData file part; cast keeps TS happy across RN/web typings.
    form.append('file', { uri: file.uri, name: file.name, type: file.mimeType } as unknown as Blob);
    if (password) form.append('password', password);
    return this.request<Voucher>('/api/mobile/v1/uploads', { method: 'POST', body: form });
  }
  approve(id: string) { return this.post<Voucher>(`/api/mobile/v1/vouchers/${encodeURIComponent(id)}/approve`); }
  reject(id: string, reason?: string) { return this.post<Voucher>(`/api/mobile/v1/vouchers/${encodeURIComponent(id)}/reject`, { reason }); }
  async connectors() {
    const r = await this.request<{ connectors: Connector[] }>('/api/mobile/v1/connectors');
    return r.connectors ?? [];
  }
  pairConnector(code: string) { return this.post<Connector>('/api/mobile/v1/connectors/pair', { code: code.trim() }); }
  async health() {
    const r = await this.request<{ ok?: boolean; service?: string }>('/api/mobile/v1/health');
    return { ok: r.ok !== false, detail: r.service ?? 'Server reachable' };
  }
  async logout() { await this.post('/api/mobile/v1/auth/logout').catch(() => undefined); await tokenStore.clear(); }
}
