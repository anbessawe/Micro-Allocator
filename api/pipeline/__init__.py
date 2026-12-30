"""The import pipeline's stage spine (§12.7zzz goal: unify + clarify).

ONE package holding the import pipeline's stages in ORDER, so the CSV and
the document paths run the SAME chain instead of hand-synced copies —
the ``api/services/derive.py`` precedent (bucket + pairing unified there)
extended to the concepts that were still drifting:

- the EXTRACTION stage (steps 2–4) — the route (csv | doc) and the
  extraction into the uniform row shape. Its REAL homes (slice 23: the
  spine names them, no phantom ``api.pipeline.extract`` module):
  ``api.services.process_csv``'s parse for CSV (zero AI) and
  ``api.services.documents`` (``parsing`` + ``core._extract_fields``)
  for the PDF/OCR/LLM chain.
- :mod:`api.pipeline.identity` — step 5: ONE label→account resolution
  (the match chain → ``spec_from_label`` reuse-or-create → the unbound
  escape hatch). The four implementations (``_match_preview_account`` /
  ``_resolve_commit_account`` / ``_match_account_labels`` /
  ``_auto_create_account``) collapse onto this module.
- :mod:`api.pipeline.classify` — step 6: the shared derivations
  (``bucket_for`` + ``world_for``) + the per-cell FLAG map builder
  (``staged_flags`` — the review grids' fix prompts).
- :mod:`api.pipeline.pair` — step 7: the pairing stage — a thin facade
  over ``api.services.derive`` (the algorithm is already unified; the
  facade gives the spine one entry point per stage).
- :mod:`api.pipeline.commit` — step 8: the insert stage (the plan →
  rows insert; the seed backfills re-run the identity + classify stages
  over legacy rows).

The pipeline's unit of work is ONE row shape (slice 23 — the
consolidation): :class:`api.services.process_csv._PlannedRow`, the plan
row the preview, the process dry-run and the commit all read. Every
derivation is computed EXACTLY ONCE (steps 5–7) and every consumer
renders what was computed. The flag gate (``staged_flags``) reads the row
through the structural ``FlaggedRow`` protocol view — the preview draft
satisfies it directly; no dedicated row dataclass exists.

Import rule: the stages never import ``api.services.process_csv`` /
``process_doc`` at module level (those two import the spine lazily inside
their functions — the cycle breaks at the boundary, same pattern as
``api.services.derive``'s lazy ``api.seed`` import).
"""

from api.pipeline.classify import staged_flags
from api.pipeline.identity import (
    collapse_label,
    match_account,
    resolve_account,
)

__all__ = [
    "collapse_label",
    "match_account",
    "resolve_account",
    "staged_flags",
]
