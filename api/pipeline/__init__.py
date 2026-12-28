"""The import pipeline's stage spine (§12.7zzz goal: unify + clarify).

ONE package holding the import pipeline's stages in ORDER, so the CSV and
the document paths run the SAME chain instead of hand-synced copies —
the ``api/services/derive.py`` precedent (bucket + pairing unified there)
extended to the concepts that were still drifting:

- :mod:`api.pipeline.extract` — steps 2–4: the route (csv | doc) and the
  extraction into the uniform staged-row shape. PDF-only AI stage
  (extraction-only, verbatim); CSV parses with zero AI.
- :mod:`api.pipeline.identity` — step 5: ONE label→account resolution
  (the match chain → ``spec_from_label`` reuse-or-create → the unbound
  escape hatch). The four implementations (``_match_preview_account`` /
  ``_resolve_commit_account`` / ``_match_account_labels`` /
  ``_auto_create_account``) collapse onto this module.
- :mod:`api.pipeline.classify` — step 6: ONE row classifier (the category
  chain + ``sign_bucket`` + the source derivation + the per-cell FLAG map
  for the staged table).
- :mod:`api.pipeline.pair` — step 7: the pairing stage — a thin facade
  over ``api.services.derive`` (the algorithm is already unified; the
  facade gives the spine one entry point per stage).
- :mod:`api.pipeline.commit` — step 8: the insert stage (the plan →
  rows insert; the seed backfills re-run the identity + classify stages
  over legacy rows).

The staged row (the ``StagedRow`` dataclass) is the pipeline's unit:
raw cells + the resolved derivations + the per-cell flags — the preview
grid's staged table renders it, the process stage consumes it, the commit
inserts it. Every derivation is computed EXACTLY ONCE (steps 5–7) and
every consumer renders what was computed.

Import rule: the stages never import ``api.services.process_csv`` /
``process_doc`` at module level (those two import the spine lazily inside
their functions — the cycle breaks at the boundary, same pattern as
``api.services.derive``'s lazy ``api.seed`` import).
"""

from api.pipeline.classify import StagedRow, classify_row, staged_flags
from api.pipeline.identity import (
    collapse_label,
    match_account,
    resolve_account,
)

__all__ = [
    "StagedRow",
    "classify_row",
    "collapse_label",
    "match_account",
    "resolve_account",
    "staged_flags",
]
