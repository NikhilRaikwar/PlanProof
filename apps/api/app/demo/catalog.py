"""Recorded claim list for the bundled payments fixture.

The repository tools still run live against demo-repos. This file only replaces
the model call that decomposes the known demo plan, and only when that plan
text is present. It is not an evaluation score.
"""

from __future__ import annotations

import json

DEMO_FIXTURE_ID = "partial-refunds-v1"
DEMO_CHANGE_REQUEST = "Support partial refunds on the payments platform."
DEMO_CANDIDATE_PLAN = """\
1. Update services/payment.py so refunds pass a caller-supplied partial refund amount.
2. The provider accepts a refund amount today.
3. Multiple refunds fit the current schema without a migration.
4. The billing ledger debits only the partial refund.
5. Partial refunds require product owner approval before launch.
"""

# Both must appear in the model user prompt. Other plans are not replayed.
REPLAY_MARKERS = ("services/payment.py", "partial refund")

DEMO_OBLIGATIONS: dict = {
    "obligations": [
        {
            "statement": "Update services/payment.py so refunds pass a caller-supplied partial refund amount.",
            "semantic_role": "PROPOSED_ACTION",
            "category": "BEHAVIOR",
            "criticality": "HIGH",
            "verification_hints": ["services/payment.py"],
        },
        {
            "statement": "Provider accepts a refund amount.",
            "semantic_role": "CURRENT_STATE_ASSUMPTION",
            "category": "BEHAVIOR",
            "criticality": "HIGH",
            "verification_hints": ["refund amount must be positive"],
        },
        {
            "statement": "Multiple refunds fit the current schema without a migration.",
            "semantic_role": "CURRENT_STATE_ASSUMPTION",
            "category": "SCHEMA",
            "criticality": "HIGH",
            "verification_hints": [],
        },
        {
            "statement": "Billing ledger debits only the partial refund.",
            "semantic_role": "CURRENT_STATE_ASSUMPTION",
            "category": "BEHAVIOR",
            "criticality": "HIGH",
            "verification_hints": [],
        },
        {
            "statement": "Partial refunds require product owner approval before launch.",
            "semantic_role": "HUMAN_DECISION",
            "category": "BUSINESS_RULE",
            "criticality": "HIGH",
            "verification_hints": [],
        },
    ]
}


def replay_matches(user_prompt: str) -> bool:
    folded = user_prompt.casefold()
    return all(marker.casefold() in folded for marker in REPLAY_MARKERS)


def replay_content() -> str:
    return json.dumps(DEMO_OBLIGATIONS)
