"""Outbound third-party API integrations.

Everything that leaves this process for someone else's server should go through
:mod:`app.integrations.connector`, which supplies the three things ad-hoc
``httpx`` calls consistently forget: a bounded timeout, retries that are safe
for the method being retried, and a breaker so one dead provider cannot occupy
every worker.
"""

from app.integrations.connector import Connector, ConnectorError, RetryPolicy

__all__ = ["Connector", "ConnectorError", "RetryPolicy"]
