"""Paid-plan allowlist shared by quota checks and credit metering.

A status string such as ``canceled``, ``past_due``, or ``trial`` is not a plan.
Only names in this set may skip the free Flash cap and call ``gemini-4-hydrogen``
on the credit path. Typos fail closed.
"""

PAID_PLANS = frozenset({"byok_pro", "managed", "pro", "paid"})
