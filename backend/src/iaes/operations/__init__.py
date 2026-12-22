"""Phase 4: agentic operations. Scheduled surveillance, follow-ups, document collection, conditional alerts,
the approval inbox and outcome tracking.

Hard rule: nothing here can send or transact. Every outbound item is an OutboundAction waiting for a named
approver, and this build has no delivery channel, so even an approved item is held, not sent.
"""
