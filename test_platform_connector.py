"""Tests for connector pairing, signed job queue and the agent."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from connector_agent import AgentConfig, ConnectorAgent
from connector_agent.agent import AgentError, JobExecutionError
from platform.errors import PlatformError
from platform.http_api import dispatch
from platform.service import PlatformService


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 30, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)


class ConnectorTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.svc = PlatformService(
            os.path.join(self.tmp.name, "platform.db"),
            signing_secret="test-signing-secret", now_fn=self.clock)
        user = self.svc.create_user("owner@example.com", "Owner")
        self.user = user
        ws = self.svc.create_workspace("Acme", user["id"])
        self.ws = ws
        self.svc.register_company(ws["id"], "Acme Traders")
        self.svc.register_company(ws["id"], "Beta Stores")

    def tearDown(self):
        self.svc.close()
        self.tmp.cleanup()

    def pair(self, companies=("Acme Traders",)):
        code = self.svc.create_pairing_code(self.ws["id"], list(companies))
        paired = self.svc.pair_agent(code["pairing_code"], "Office PC")
        # Pairing auto-queues a free masters sync (critic R3). Drain it
        # here so queue tests start from a known-empty queue; the
        # auto-sync itself is asserted in test_critic_r3_platform.
        for sync in paired.get("masters_sync") or []:
            if sync.get("status") == "queued":
                claimed = self.svc.claim_job(paired["agent_token"])
                assert claimed["envelope"]["job_type"] == "tally.masters"
                self.svc.complete_job(
                    paired["agent_token"], sync["job_id"],
                    {"company_id": sync["company_id"],
                     "masters": ["Cash"], "count": 1})
        return code, paired


class TestPairing(ConnectorTestCase):
    def test_pairing_code_one_time_hashed_and_scoped(self):
        code, paired = self.pair()
        self.assertEqual(paired["allowed_companies"], ["Acme Traders"])
        self.assertTrue(paired["agent_token"])
        with self.assertRaises(PlatformError) as ctx:
            self.svc.pair_agent(code["pairing_code"])
        self.assertEqual(ctx.exception.code, "pairing_code_used")
        # Only hashes at rest: neither code nor token appears in the DB.
        with self.svc.db.read() as conn:
            dump = " ".join(str(tuple(r)) for table in ("pairing_codes", "agents")
                            for r in conn.execute(f"SELECT * FROM {table}"))
        self.assertNotIn(code["pairing_code"].replace("-", ""), dump)
        self.assertNotIn(paired["agent_token"], dump)

    def test_pairing_code_expires(self):
        code = self.svc.create_pairing_code(self.ws["id"], ["Acme Traders"],
                                            ttl_minutes=15)
        self.clock.advance(minutes=16)
        with self.assertRaises(PlatformError) as ctx:
            self.svc.pair_agent(code["pairing_code"])
        self.assertEqual(ctx.exception.code, "pairing_code_expired")

    def test_pairing_requires_registered_company_and_active_workspace(self):
        with self.assertRaises(PlatformError):
            self.svc.create_pairing_code(self.ws["id"], ["Unknown Co"])
        self.svc.suspend_workspace(self.ws["id"])
        with self.assertRaises(PlatformError):
            self.svc.create_pairing_code(self.ws["id"], ["Acme Traders"])

    def test_heartbeat_and_revoked_agent(self):
        _, paired = self.pair()
        beat = self.svc.heartbeat(paired["agent_token"], {"version": "1"})
        self.assertEqual(beat["agent_id"], paired["agent_id"])
        self.svc.set_agent_status(paired["agent_id"], "revoked")
        with self.assertRaises(PlatformError) as ctx:
            self.svc.heartbeat(paired["agent_token"])
        self.assertEqual(ctx.exception.code, "agent_inactive")
        with self.assertRaises(PlatformError):
            self.svc.heartbeat("agt_wrong-token")


class TestJobQueue(ConnectorTestCase):
    def enqueue(self, key="job-1", company="Acme Traders", **kw):
        return self.svc.enqueue_job(
            self.ws["id"], company, "post_vouchers",
            {"vouchers": [{"amount": 100}]}, key, user_id=self.user["id"], **kw)

    def test_enqueue_idempotent_and_conflict_on_different_payload(self):
        first = self.enqueue()
        replay = self.enqueue()
        self.assertEqual(first["id"], replay["id"])
        self.assertTrue(replay["replayed"])
        with self.assertRaises(PlatformError) as ctx:
            self.svc.enqueue_job(self.ws["id"], "Acme Traders", "post_vouchers",
                                 {"vouchers": [{"amount": 999}]}, "job-1",
                                 user_id=self.user["id"])
        self.assertEqual(ctx.exception.code, "idempotency_conflict")

    def test_claim_respects_company_acl_and_signs_envelope(self):
        _, paired = self.pair(companies=("Acme Traders",))
        self.enqueue(key="beta-job", company="Beta Stores")
        self.assertIsNone(self.svc.claim_job(paired["agent_token"]))
        job = self.enqueue(key="acme-job")
        claimed = self.svc.claim_job(paired["agent_token"])
        self.assertEqual(claimed["envelope"]["job_id"], job["id"])
        self.assertEqual(claimed["envelope"]["attempt"], 1)
        self.assertTrue(claimed["signature"])
        # Already claimed with a live lease: nothing else to claim.
        self.assertIsNone(self.svc.claim_job(paired["agent_token"]))

    def test_complete_replay_and_wrong_agent_rejected(self):
        _, paired = self.pair()
        _, other = self.pair()
        job = self.enqueue()
        self.svc.claim_job(paired["agent_token"])
        with self.assertRaises(PlatformError):
            self.svc.complete_job(other["agent_token"], job["id"], {"ok": True})
        done = self.svc.complete_job(paired["agent_token"], job["id"], {"ok": True})
        self.assertEqual(done["status"], "completed")
        replay = self.svc.complete_job(paired["agent_token"], job["id"], {"ok": True})
        self.assertTrue(replay["replayed"])
        with self.assertRaises(PlatformError) as ctx:
            self.svc.complete_job(paired["agent_token"], job["id"], {"ok": False})
        self.assertEqual(ctx.exception.code, "job_already_completed")

    def test_lease_expiry_reclaim_and_dead_letter(self):
        _, paired = self.pair()
        job = self.enqueue(max_attempts=2)
        self.svc.claim_job(paired["agent_token"], lease_seconds=60)
        self.clock.advance(seconds=61)
        reclaimed = self.svc.claim_job(paired["agent_token"], lease_seconds=60)
        self.assertEqual(reclaimed["envelope"]["attempt"], 2)
        self.clock.advance(seconds=61)
        self.assertIsNone(self.svc.claim_job(paired["agent_token"]))
        self.assertEqual(self.svc.get_job(self.ws["id"], job["id"])["status"],
                         "failed")

    def test_fail_retryable_requeues_with_backoff(self):
        _, paired = self.pair()
        job = self.enqueue(max_attempts=3)
        self.svc.claim_job(paired["agent_token"])
        failed = self.svc.fail_job(paired["agent_token"], job["id"],
                                   "Tally not open", retryable=True,
                                   backoff_seconds=30)
        self.assertEqual(failed["status"], "queued")
        self.assertIsNone(self.svc.claim_job(paired["agent_token"]))
        self.clock.advance(seconds=31)
        self.assertIsNotNone(self.svc.claim_job(paired["agent_token"]))


class TestAgentEndToEnd(ConnectorTestCase):
    def make_agent(self, executor=None):
        def transport(method, path, headers, body):
            return dispatch(self.svc, None, "admin-token", method, path,
                            headers, body)
        return ConnectorAgent(
            AgentConfig(server_url="https://bridge.example.com",
                        state_path=os.path.join(self.tmp.name, "agent.json")),
            executor=executor, transport=transport, now_fn=self.clock)

    def test_pair_run_once_ping_and_state_permissions(self):
        code = self.svc.create_pairing_code(self.ws["id"], ["Acme Traders"])
        # Executor answers ping + the auto masters sync queued on pair.
        def executor(envelope):
            if envelope["job_type"] == "tally.masters":
                return {"company_id": envelope["company_id"],
                        "masters": ["Cash"], "count": 1}
            return {"ok": True, "company_id": envelope["company_id"]}
        agent = self.make_agent(executor=executor)
        status = agent.pair(code["pairing_code"], "Office PC")
        self.assertTrue(status["paired"])
        self.assertNotIn("token", str(status).lower().replace("paired", ""))
        mode = oct(os.stat(agent.config.state_path).st_mode)[-3:]
        self.assertEqual(mode, "600")
        self.svc.enqueue_job(self.ws["id"], "Acme Traders", "ping", {},
                             "ping-1", user_id=self.user["id"])
        outcome = agent.run_once()
        self.assertEqual(outcome["status"], "completed")
        # Next claim is the auto masters sync queued on pairing (R3);
        # it completes and populates the masters cache, then idle.
        self.assertEqual(agent.run_once()["status"], "completed")
        cache = self.svc.get_masters_cache(self.ws["id"], "Acme Traders")
        self.assertEqual(cache["masters"], ["Cash"])
        jobs = self.svc.list_jobs(self.ws["id"], status="completed")
        self.assertEqual(len(jobs), 2)
        self.assertEqual(agent.run_once()["status"], "idle")

    def test_agent_refuses_tampered_job(self):
        code = self.svc.create_pairing_code(self.ws["id"], ["Acme Traders"])
        agent = self.make_agent()
        agent.pair(code["pairing_code"])
        self.svc.enqueue_job(self.ws["id"], "Acme Traders", "ping", {},
                             "ping-1", user_id=self.user["id"])
        real_transport = agent._transport

        def tampering(method, path, headers, body):
            status, payload = real_transport(method, path, headers, body)
            if path.endswith("/claim") and payload.get("job"):
                payload["job"]["envelope"]["company_id"] = "Beta Stores"
            return status, payload

        agent._transport = tampering
        with self.assertRaises(AgentError):
            agent.run_once()

    def test_agent_does_not_execute_twice_after_crash_before_ack(self):
        calls = []

        def executor(envelope):
            calls.append(envelope["job_id"])
            return {"posted": 1}

        code = self.svc.create_pairing_code(self.ws["id"], ["Acme Traders"])
        agent = self.make_agent(executor=executor)
        agent.pair(code["pairing_code"])
        self.svc.enqueue_job(self.ws["id"], "Acme Traders", "post_vouchers",
                             {"vouchers": [1]}, "post-1", user_id=self.user["id"])
        real_transport = agent._transport
        state = {"dropped": False}

        def drop_first_complete(method, path, headers, body):
            if path.endswith("/complete") and not state["dropped"]:
                state["dropped"] = True
                raise AgentError("connection dropped")
            return real_transport(method, path, headers, body)

        agent._transport = drop_first_complete
        with self.assertRaises(AgentError):
            agent.run_once()
        self.assertEqual(len(calls), 1)
        # Lease expires, job is reclaimed, cached result is replayed.
        self.clock.advance(seconds=121)
        outcome = agent.run_once()
        self.assertEqual(outcome["status"], "completed")
        self.assertTrue(outcome["replayed"])
        self.assertEqual(len(calls), 1)  # executor never ran twice

    def test_agent_reports_retryable_failure(self):
        def executor(envelope):
            raise JobExecutionError("Tally not open", retryable=True)

        code = self.svc.create_pairing_code(self.ws["id"], ["Acme Traders"])
        agent = self.make_agent(executor=executor)
        agent.pair(code["pairing_code"])
        self.svc.enqueue_job(self.ws["id"], "Acme Traders", "post_vouchers",
                             {}, "post-1", user_id=self.user["id"])
        outcome = agent.run_once()
        self.assertEqual(outcome["status"], "failed")
        self.assertEqual(self.svc.list_jobs(self.ws["id"])[0]["status"], "queued")

    def test_agent_refuses_plain_http_remote_server(self):
        with self.assertRaises(AgentError):
            AgentConfig(server_url="http://bridge.example.com",
                        state_path="/tmp/x.json")
        AgentConfig(server_url="http://localhost:8000", state_path="/tmp/x.json")


if __name__ == "__main__":
    unittest.main()
