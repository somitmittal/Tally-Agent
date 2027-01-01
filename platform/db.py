"""SQLite storage for the platform control plane (stdlib only).

One database file holds the registry, credits ledger, usage, audit log,
connector agents and the job queue. The schema is created idempotently so
the coordinator can point ``PlatformService`` at a fresh path on first run
and at the same path on every restart.

Append-only guarantees for the ledger and audit log are enforced in the
database itself with triggers, not just by convention in Python code.
"""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','suspended')),
    suspend_reason TEXT NOT NULL DEFAULT '',
    email_verified_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    owner_user_id TEXT NOT NULL REFERENCES users(id),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','suspended')),
    suspend_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workspace_members (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    user_id TEXT NOT NULL REFERENCES users(id),
    role TEXT NOT NULL DEFAULT 'member'
        CHECK (role IN ('owner','admin','member','viewer')),
    created_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, user_id)
);
CREATE TABLE IF NOT EXISTS workspace_companies (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    company_id TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, company_id)
);
CREATE TABLE IF NOT EXISTS ledger_transactions (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    kind TEXT NOT NULL CHECK (kind IN ('grant','purchase','usage','refund','adjustment')),
    idempotency_key TEXT NOT NULL,
    memo TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL,
    UNIQUE (workspace_id, idempotency_key)
);
CREATE TABLE IF NOT EXISTS ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id TEXT NOT NULL REFERENCES ledger_transactions(id),
    workspace_id TEXT NOT NULL,
    account TEXT NOT NULL,
    debit INTEGER NOT NULL DEFAULT 0 CHECK (debit >= 0),
    credit INTEGER NOT NULL DEFAULT 0 CHECK (credit >= 0),
    CHECK ((debit = 0) <> (credit = 0))
);
CREATE INDEX IF NOT EXISTS idx_ledger_entries_account
    ON ledger_entries (workspace_id, account);
CREATE TABLE IF NOT EXISTS usage_events (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    user_id TEXT,
    metric TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    credits_charged INTEGER NOT NULL DEFAULT 0 CHECK (credits_charged >= 0),
    idempotency_key TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    ledger_transaction_id TEXT REFERENCES ledger_transactions(id),
    created_at TEXT NOT NULL,
    UNIQUE (workspace_id, idempotency_key)
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_type TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    workspace_id TEXT,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL DEFAULT '',
    target_id TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_workspace ON audit_log (workspace_id, id);
CREATE TABLE IF NOT EXISTS consent_grants (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    provider TEXT NOT NULL,
    destination TEXT NOT NULL,
    purposes_json TEXT NOT NULL DEFAULT '[]',
    granted_by TEXT NOT NULL,
    granted_at TEXT NOT NULL,
    expires_at TEXT,
    revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS pairing_codes (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    code_hash TEXT NOT NULL UNIQUE,
    allowed_companies_json TEXT NOT NULL DEFAULT '[]',
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    used_by_agent_id TEXT
);
CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    name TEXT NOT NULL DEFAULT '',
    token_hash TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','suspended','revoked')),
    created_at TEXT NOT NULL,
    paired_at TEXT NOT NULL,
    last_heartbeat_at TEXT,
    heartbeat_meta_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS agent_companies (
    agent_id TEXT NOT NULL REFERENCES agents(id),
    company_id TEXT NOT NULL,
    PRIMARY KEY (agent_id, company_id)
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    target_agent_id TEXT REFERENCES agents(id),
    company_id TEXT NOT NULL,
    job_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','claimed','completed','failed',
                           'cancelled','expired')),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    available_at TEXT NOT NULL,
    lease_expires_at TEXT,
    claimed_by TEXT,
    claimed_at TEXT,
    claim_nonce TEXT,
    completed_at TEXT,
    result_json TEXT,
    result_hash TEXT,
    error TEXT NOT NULL DEFAULT '',
    charge_key TEXT,
    credits_charged INTEGER NOT NULL DEFAULT 0,
    queue_expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (workspace_id, idempotency_key)
);
-- Cached Tally ledger masters, synced by the connector (tally.masters
-- job) so review can match against real books without a live Tally
-- probe from the server. One row per workspace+company.
CREATE TABLE IF NOT EXISTS masters_cache (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    company_id TEXT NOT NULL,
    masters_json TEXT NOT NULL DEFAULT '[]',
    masters_count INTEGER NOT NULL DEFAULT 0,
    source_job_id TEXT,
    synced_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, company_id)
);
-- Anti-farming record for starter credits: one grant per canonical
-- mailbox (plus-alias/dot variants collapse), plus hashed IP/device
-- counters. Raw IPs/device ids are never stored.
CREATE TABLE IF NOT EXISTS starter_grants (
    canonical_email TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    ip_hash TEXT NOT NULL DEFAULT '',
    device_hash TEXT NOT NULL DEFAULT '',
    credits INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_starter_grants_ip
    ON starter_grants (ip_hash, created_at);
CREATE INDEX IF NOT EXISTS idx_starter_grants_device
    ON starter_grants (device_hash, created_at);
CREATE INDEX IF NOT EXISTS idx_jobs_claim
    ON jobs (status, available_at, created_at);
-- Email/password auth: PBKDF2 password hashes only, revocable bearer
-- tokens (SHA-256 hashes only), and single-use expiring verification /
-- password-reset tokens (SHA-256 hashes only, plaintext only ever in
-- the mail message / dev sink copy).
CREATE TABLE IF NOT EXISTS user_credentials (
    user_id TEXT PRIMARY KEY REFERENCES users(id),
    password_hash TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mobile_tokens (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    workspace_id TEXT REFERENCES workspaces(id),
    kind TEXT NOT NULL DEFAULT 'access' CHECK (kind IN ('access','refresh')),
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_mobile_tokens_user ON mobile_tokens (user_id);
CREATE TABLE IF NOT EXISTS auth_tokens (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL CHECK (kind IN ('verify_email','password_reset')),
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_auth_tokens_user ON auth_tokens (user_id, kind);
-- Workspace provider connections (Odoo/Zoho/QuickBooks/Xero):
-- credentials encrypted at rest, masked fields only for display.
CREATE TABLE IF NOT EXISTS provider_connections (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    provider TEXT NOT NULL,
    encrypted_json TEXT NOT NULL,
    masked_json TEXT NOT NULL DEFAULT '{}',
    last_test_status TEXT,
    last_test_message TEXT NOT NULL DEFAULT '',
    last_test_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, provider)
);
-- Clients (client companies a firm serves) scoped per workspace:
-- a client created in one workspace is invisible in every other.
CREATE TABLE IF NOT EXISTS workspace_clients (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    name TEXT NOT NULL,
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (workspace_id, name)
);
CREATE INDEX IF NOT EXISTS idx_workspace_clients_ws
    ON workspace_clients (workspace_id, name);
-- Append-only enforcement: history can be added, never rewritten.
CREATE TRIGGER IF NOT EXISTS trg_ledger_txn_no_update
BEFORE UPDATE ON ledger_transactions
BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_ledger_txn_no_delete
BEFORE DELETE ON ledger_transactions
BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_ledger_entry_no_update
BEFORE UPDATE ON ledger_entries
BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_ledger_entry_no_delete
BEFORE DELETE ON ledger_entries
BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_audit_no_update
BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete
BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
"""


class PlatformDB:
    """Thread-safe wrapper around one SQLite connection.

    A single connection guarded by a re-entrant lock keeps the
    claim/complete/charge state machines atomic in-process; ``BEGIN
    IMMEDIATE`` additionally serialises against any second process that
    opens the same file.
    """

    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            directory = os.path.dirname(os.path.abspath(path))
            os.makedirs(directory, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False,
                                     isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA busy_timeout = 5000")
            if path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.executescript(SCHEMA)
            self._migrate_legacy_schema()
            self._migrate_job_billing_columns()
            self._migrate_job_queue_columns()

    def _migrate_job_billing_columns(self) -> None:
        # Server-side billing hold for a job (never trusted from the
        # signed payload, which a member could craft): the credit
        # charge key + amount, refunded automatically if the job
        # dead-letters. Added idempotently for pre-existing databases.
        cols = {r[1] for r in self._conn.execute(
            "PRAGMA table_info(jobs)").fetchall()}
        if "charge_key" not in cols:
            self._conn.execute(
                "ALTER TABLE jobs ADD COLUMN charge_key TEXT")
        if "credits_charged" not in cols:
            self._conn.execute(
                "ALTER TABLE jobs ADD COLUMN credits_charged"
                " INTEGER NOT NULL DEFAULT 0")

    def _migrate_job_queue_columns(self) -> None:
        """Add queue expiry + cancelled/expired statuses to old DBs.

        SQLite cannot alter a CHECK constraint, so a pre-existing jobs
        table without the new statuses is rebuilt preserving every row
        and column it has. Caller holds the lock.
        """
        row = self._conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table'"
            " AND name='jobs'").fetchone()
        sql = (row[0] or "") if row else ""
        cols = [r[1] for r in self._conn.execute(
            "PRAGMA table_info(jobs)").fetchall()]
        if "'cancelled'" in sql and "'expired'" in sql:
            if "queue_expires_at" not in cols:
                self._conn.execute(
                    "ALTER TABLE jobs ADD COLUMN queue_expires_at TEXT")
            return
        new_cols = [
            "id", "workspace_id", "target_agent_id", "company_id",
            "job_type", "payload_json", "payload_hash",
            "idempotency_key", "status", "attempts", "max_attempts",
            "available_at", "lease_expires_at", "claimed_by",
            "claimed_at", "claim_nonce", "completed_at", "result_json",
            "result_hash", "error", "charge_key", "credits_charged",
            "queue_expires_at", "created_at", "updated_at"]
        shared = [c for c in new_cols if c in cols]
        conn = self._conn
        conn.execute("PRAGMA foreign_keys = OFF")
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""
                CREATE TABLE jobs_new (
                    id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
                    target_agent_id TEXT REFERENCES agents(id),
                    company_id TEXT NOT NULL,
                    job_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued'
                        CHECK (status IN ('queued','claimed','completed',
                                          'failed','cancelled','expired')),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    available_at TEXT NOT NULL,
                    lease_expires_at TEXT,
                    claimed_by TEXT,
                    claimed_at TEXT,
                    claim_nonce TEXT,
                    completed_at TEXT,
                    result_json TEXT,
                    result_hash TEXT,
                    error TEXT NOT NULL DEFAULT '',
                    charge_key TEXT,
                    credits_charged INTEGER NOT NULL DEFAULT 0,
                    queue_expires_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE (workspace_id, idempotency_key)
                )""")
            conn.execute(
                f"INSERT INTO jobs_new ({','.join(shared)})"
                f" SELECT {','.join(shared)} FROM jobs")
            conn.execute("DROP TABLE jobs")
            conn.execute("ALTER TABLE jobs_new RENAME TO jobs")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_claim"
                " ON jobs (status, available_at, created_at)")
            violations = conn.execute(
                "PRAGMA foreign_key_check").fetchall()
            if violations:
                raise RuntimeError("jobs migration broke references")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON")

    def _migrate_legacy_schema(self) -> None:
        """Drop the retired approval/trial model from older databases.

        Legacy rows map pending/approved -> active (nobody waits for an
        admin any more) and the trial columns are removed. Runs once:
        the rebuilt tables no longer contain the legacy markers.
        Caller holds the lock; foreign keys are paused for the rebuild
        and verified before they are re-enabled.
        """
        def table_sql(name):
            row = self._conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                (name,)).fetchone()
            return (row[0] or "") if row else ""

        users_sql, ws_sql = table_sql("users"), table_sql("workspaces")
        legacy_users = "approved_at" in users_sql or "'pending'" in users_sql
        legacy_ws = "trial_" in ws_sql or "'pending'" in ws_sql
        if not (legacy_users or legacy_ws):
            return
        conn = self._conn
        conn.execute("PRAGMA foreign_keys = OFF")
        try:
            conn.execute("BEGIN IMMEDIATE")
            if legacy_users:
                conn.execute("""
                    CREATE TABLE users_new (
                        id TEXT PRIMARY KEY,
                        email TEXT NOT NULL UNIQUE,
                        display_name TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active','suspended')),
                        suspend_reason TEXT NOT NULL DEFAULT '',
                        email_verified_at TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )""")
                conn.execute("""
                    INSERT INTO users_new (id,email,display_name,status,
                        suspend_reason,email_verified_at,created_at,updated_at)
                    SELECT id,email,display_name,
                        CASE WHEN status='suspended' THEN 'suspended'
                             ELSE 'active' END,
                        suspend_reason,NULL,created_at,updated_at
                    FROM users""")
                conn.execute("DROP TABLE users")
                conn.execute("ALTER TABLE users_new RENAME TO users")
            if legacy_ws:
                conn.execute("""
                    CREATE TABLE workspaces_new (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        owner_user_id TEXT NOT NULL REFERENCES users(id),
                        status TEXT NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active','suspended')),
                        suspend_reason TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )""")
                conn.execute("""
                    INSERT INTO workspaces_new (id,name,owner_user_id,status,
                        suspend_reason,created_at,updated_at)
                    SELECT id,name,owner_user_id,
                        CASE WHEN status='suspended' THEN 'suspended'
                             ELSE 'active' END,
                        suspend_reason,created_at,updated_at
                    FROM workspaces""")
                conn.execute("DROP TABLE workspaces")
                conn.execute("ALTER TABLE workspaces_new RENAME TO workspaces")
            violations = conn.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise RuntimeError("legacy schema migration broke references")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON")

    @contextmanager
    def transaction(self):
        """Run a block in one immediate transaction; roll back on error."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    @contextmanager
    def read(self):
        with self._lock:
            yield self._conn

    def close(self) -> None:
        with self._lock:
            self._conn.close()
