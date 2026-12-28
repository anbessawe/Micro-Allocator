"""Step 7 — the pairing stage's facade (§12.7zzz spine).

The pairing algorithm is ALREADY unified (``api.services.derive`` —
:func:`~api.services.derive.plan_pairs` / :func:`~api.services.derive.stamp_pairs`
/ :func:`~api.services.derive.link_pairs` / :func:`~api.services.derive.cross_account_pair_plan`).
This facade gives the spine ONE entry point per stage so the pipeline's
stage map stays complete — every stage of the nine-step flow has a home
in ``api/pipeline/``, and the pairing stage's file answers "which algorithm
does step 7 run?" without the reader grepping two service modules.

The facade re-exports the algorithm's names unchanged; no behavior lives
here.
"""

from __future__ import annotations

from api.services.derive import (
    PairPlan,
    cross_account_pair_plan,
    link_pairs,
    plan_pairs,
    stamp_pairs,
)

__all__ = [
    "PairPlan",
    "cross_account_pair_plan",
    "link_pairs",
    "plan_pairs",
    "stamp_pairs",
]
