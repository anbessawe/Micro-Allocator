"""Step 8 — the commit stage's facade (§12.7zzz spine).

The insert stage owns ONE behavior: the validated plan inserts. Both
commit paths run through it:

- the CSV path — :func:`api.services.process_csv.commit_import` (the
  payload's rows → the plan → the insert + the batch + the pair links);
- the document path — :func:`api.services.process_doc._commit_bank`
  (each account group bridges through ``commit_import`` with
  ``commit=False``, the caller owns the transaction).

The re-bind backfill in :func:`api.seed.seed_defaults` is ALSO stage 8's
concern — it re-runs the identity + classify stages over legacy rows
(the §12.7zzy re-bind: an unpaired transfer row whose stamped institution
names ONE account re-binds to it and re-tags its bucket through the
shared ``sign_bucket``). The seed's block lives in ``api/seed.py`` (it
owns the DB session lifecycle); this facade records the contract so the
stage map stays complete.

The facade re-exports the insert entry points unchanged; no behavior
lives here.
"""

from __future__ import annotations

__all__ = ["bank_group_commit", "csv_commit"]


def csv_commit(db, payload):
    """The CSV commit's insert stage (delegates to ``commit_import``)."""
    from api.services import process_csv as process_csv_service

    return process_csv_service.commit_import(db, payload)


def bank_group_commit(db, account, account_id, commit_rows, filename, target):
    """One statement account group's insert (delegates to ``_commit_bank_group``)."""
    from api.services import process_doc as process_doc_service

    return process_doc_service._commit_bank_group(
        db, account, account_id, commit_rows, filename, target
    )
