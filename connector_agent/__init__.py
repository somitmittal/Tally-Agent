"""Outbound-only local Tally connector agent.

The agent runs on the customer's machine next to TallyPrime. It only
ever makes outbound HTTPS calls to the Bridge AI control plane (pair,
heartbeat, claim, complete/fail) — it opens no listening socket, so no
port forwarding or firewall hole is needed. Jobs are HMAC-verified and
checked against the agent's company ACL before anything executes.
"""
from .agent import (AgentConfig, ConnectorAgent, JobExecutionError,
                    UnsupportedJobError, verify_claimed_job)
from .tally_executor import make_tally_executor

__all__ = ["AgentConfig", "ConnectorAgent", "JobExecutionError",
           "UnsupportedJobError", "verify_claimed_job", "make_tally_executor"]
__version__ = "0.1.0"
