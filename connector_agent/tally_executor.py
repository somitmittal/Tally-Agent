"""Real Tally executor for the outbound-only connector agent.

Injected into ``ConnectorAgent`` (CLI: ``--executor tally``). It talks to
the TallyPrime XML gateway on the customer's own machine via
``tally_client.TallyClient`` — the only place Tally is ever contacted for
hosted workspaces. The server never connects inbound to the customer.

Job types (allowlist; anything else dead-letters via UnsupportedJobError):

* ``ping`` / ``tally.ping``      — Tally reachable? companies open?
* ``tally.companies``            — list open companies.
* ``tally.masters``              — ledger master names for the company.
* ``tally.create_ledger``        — {name, parent_group?}
* ``tally.post_voucher``         — {voucher: {...}, is_optional?}
  Voucher entries may be web-shaped (``{ledger, amount}``, debit
  negative / credit positive) or mobile-shaped (``{ledger, debit,
  credit}``). Posting is OPTIONAL by default (review in Tally before it
  hits the books) unless the payload explicitly says ``is_optional:
  false``. The envelope ``company_id`` is authoritative: a payload naming
  a different company is refused, and the Tally client is always scoped
  to the envelope company. The job ``idempotency_key`` becomes the
  voucher reference when the voucher has none, so a re-post is traceable
  in Tally; the agent's own processed-job cache is the primary
  duplicate guard (see agent.py).

Errors: Tally unreachable / connection dropped -> retryable; Tally
rejected the voucher/ledger, unbalanced voucher, wrong company ->
permanent (dead-letter, no retry loop against the books).
"""
from __future__ import annotations

import os
import sys
from urllib.parse import urlparse

from posting_checks import money, valid_date

from .agent import JobExecutionError, UnsupportedJobError

JOB_TYPES = ("ping", "tally.ping", "tally.companies", "tally.masters",
             "tally.create_ledger", "tally.post_voucher")


def _default_client_factory(tally_url: str):
    """Build a factory(company) -> TallyClient from a gateway URL."""
    # tally_client lives at the repo root, sibling to this package; the
    # agent is deployed with the repo, so make that import work both as
    # `python -m connector_agent` from the root and from elsewhere.
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)
    from tally_client import TallyClient

    parsed = urlparse(tally_url or "http://localhost:9000")
    host = f"{parsed.scheme or 'http'}://{parsed.hostname or 'localhost'}"
    port = parsed.port or 9000

    def factory(company=None):
        return TallyClient(host=host, port=port, company=company)

    return factory


def _normalise_entries(voucher: dict) -> list[dict]:
    entries = []
    for entry in voucher.get("entries") or []:
        if not isinstance(entry, dict):
            raise JobExecutionError("Voucher entry is not an object.",
                                    retryable=False)
        ledger = str(entry.get("ledger") or "").strip()
        if not ledger:
            raise JobExecutionError("Voucher entry has no ledger name.",
                                    retryable=False)
        try:
            if entry.get("amount") is not None:
                amount = money(entry["amount"])
            else:
                credit = money(entry.get("credit", 0))
                debit = money(entry.get("debit", 0))
                if min(credit, debit) < 0 or (credit and debit):
                    raise ValueError("Use either debit or credit on each line.")
                amount = credit - debit
        except ValueError as exc:
            raise JobExecutionError(str(exc), retryable=False) from None
        if amount == 0:
            continue
        entries.append({"ledger": ledger, "amount": round(amount, 2),
                        "parent_group": str(entry.get("parent_group") or "")})
    if len(entries) < 2:
        raise JobExecutionError("Voucher needs at least two entry lines.",
                                retryable=False)
    if sum(e["amount"] for e in entries) != 0:
        raise JobExecutionError(
            "Voucher debits and credits do not balance; nothing was posted.",
            retryable=False)
    return entries


def make_tally_executor(tally_url: str = "http://localhost:9000",
                        client_factory=None):
    """Return executor(envelope) -> dict using TallyClient (injectable
    ``client_factory(company)`` for mock tests — no real Tally needed)."""
    factory = client_factory or _default_client_factory(tally_url)

    def executor(envelope: dict) -> dict:
        job_type = str(envelope.get("job_type") or "")
        if job_type not in JOB_TYPES:
            raise UnsupportedJobError(job_type)
        company_id = str(envelope.get("company_id") or "").strip()
        payload = envelope.get("payload") or {}
        payload_company = str(payload.get("company") or
                              payload.get("company_id") or "").strip()
        if payload_company and company_id and payload_company != company_id:
            raise JobExecutionError(
                "Job payload company does not match the authorised company; "
                "refusing.", retryable=False)
        client = factory(company_id or None)
        try:
            if job_type in ("ping", "tally.ping"):
                connected = bool(client.is_connected(timeout=2))
                companies = []
                if connected:
                    try:
                        companies = [c.get("name") for c in
                                     client.list_open_companies()]
                    except Exception:
                        companies = []
                return {"ok": connected, "company_id": company_id,
                        "companies_open": companies}
            if job_type == "tally.companies":
                if not client.is_connected(timeout=2):
                    raise JobExecutionError(
                        "TallyPrime was not reachable on the connector "
                        "PC. Open TallyPrime with your company open, "
                        "then retry.",
                        retryable=True)
                return {"companies": client.list_open_companies()}
            if not company_id:
                raise JobExecutionError("Select a company first.", retryable=False)
            companies = client.list_open_companies()
            if not any(c.get("name") == company_id for c in companies):
                raise JobExecutionError("Open the selected company in TallyPrime, then retry.",
                                        retryable=not companies)
            if job_type == "tally.masters":
                masters = client.fetch_master_ledgers() or []
                if not masters and not client.is_connected(timeout=2):
                    raise JobExecutionError(
                        "TallyPrime was not reachable on the connector "
                        "PC, so ledger masters could not sync. Open "
                        "TallyPrime with your company open; sync retries "
                        "automatically.",
                        retryable=True)
                return {"company_id": company_id, "masters": sorted(masters),
                        "count": len(masters)}
            if job_type == "tally.create_ledger":
                name = str(payload.get("name") or "").strip()
                if not name:
                    raise JobExecutionError("Ledger name is required.",
                                            retryable=False)
                result = client.create_ledger(
                    name, parent_group=str(payload.get("parent_group")
                                           or "Sundry Creditors")) or {}
                if result.get("status") != "SUCCESS":
                    raise JobExecutionError(
                        str(result.get("message") or "Ledger creation failed."),
                        retryable=False)
                return {"ok": True, "ledger": name, "result": result}
            # tally.post_voucher
            voucher = payload.get("voucher")
            if not isinstance(voucher, dict):
                raise JobExecutionError("Job payload has no voucher object.",
                                        retryable=False)
            date = str(voucher.get("date") or "").replace("-", "")
            if not valid_date(date):
                raise JobExecutionError("Invalid voucher date.", retryable=False)
            entries = _normalise_entries(voucher)
            # Auto-create missing masters ONLY when explicitly asked
            # (default OFF): creating a ledger whose name merely
            # resembles an existing one pollutes real books with
            # near-duplicates. Even when on, a name matching an
            # existing master ignoring case/spacing is rewritten to
            # the existing exact name instead of creating a twin, and
            # a failed creation stops the post.
            try:
                exact_by_norm = {}
                for master in (client.fetch_master_ledgers() or []):
                    exact_by_norm.setdefault(
                        " ".join(str(master).lower().split()),
                        str(master).strip())
            except Exception:
                exact_by_norm = {}
            for entry in entries:
                norm = " ".join(entry["ledger"].lower().split())
                if norm in exact_by_norm:
                    entry["ledger"] = exact_by_norm[norm]
            if payload.get("auto_create_masters") is True:
                if not exact_by_norm:
                    raise JobExecutionError(
                        "TallyPrime was not reachable on the connector "
                        "PC, so missing ledgers could not be checked or "
                        "created; nothing was posted.", retryable=True)
                for entry in entries:
                    norm = " ".join(entry["ledger"].lower().split())
                    if norm not in exact_by_norm:
                        created = client.create_ledger(
                            entry["ledger"],
                            parent_group=entry["parent_group"]
                            or "Sundry Creditors") or {}
                        if created.get("status") != "SUCCESS":
                            raise JobExecutionError(
                                f"Ledger '{entry['ledger']}' could not be "
                                "created in Tally, so the voucher was "
                                "not posted.", retryable=False)
                        exact_by_norm[norm] = entry["ledger"]
            reference = str(voucher.get("reference") or
                            envelope.get("idempotency_key") or "")[:100]
            party = str(voucher.get("party_ledger") or voucher.get("party")
                        or "").strip()
            if party not in [e["ledger"] for e in entries]:
                party = entries[0]["ledger"]
            is_optional = payload.get("is_optional", True) is not False
            result = client.post_voucher({
                "date": date,
                "voucher_type": str(voucher.get("voucher_type")
                                    or voucher.get("type") or "Journal"),
                "party_ledger": party,
                "narration": str(voucher.get("narration")
                                 or "Imported via Bridge AI"),
                "voucher_number": str(voucher.get("voucher_number") or ""),
                "reference": reference,
                "entries": [{"ledger": e["ledger"], "amount": float(e["amount"])}
                            for e in entries],
            }, is_optional=is_optional) or {}
            if result.get("status") != "SUCCESS":
                message = str(result.get("message")
                              or "Tally rejected this voucher.")
                retryable = "cannot connect" in message.lower() or \
                    "not reachable" in message.lower()
                if retryable:
                    # Never leak the gateway URL/port/XML jargon to
                    # the user or the credit-ledger refund memo.
                    message = ("TallyPrime was not reachable on the "
                               "connector PC. Open TallyPrime with your "
                               "company open, check the connector is "
                               "running, then re-post. Nothing was "
                               "posted.")
                raise JobExecutionError(message, retryable=retryable)
            return {"ok": True, "company_id": company_id,
                    "reference": reference, "is_optional": is_optional,
                    "message": result.get("message", "")}
        except JobExecutionError:
            raise
        except ConnectionError:
            raise JobExecutionError(
                "TallyPrime was not reachable on the connector PC. "
                "Open TallyPrime with your company open, check the "
                "connector is running, then re-post. Nothing was "
                "posted.", retryable=True) from None
        except Exception as exc:  # transport/client bug: retry, sanitised
            raise JobExecutionError(
                f"Tally executor error ({type(exc).__name__}).",
                retryable=True) from None

    return executor
