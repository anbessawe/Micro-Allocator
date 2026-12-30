"""Shared prod-login credentials for the scripts family.

ONE home for the dashboard login the prod scripts replay (the smoke, the
walkthrough, the reset, the folder-import driver, the mortgage re-import),
so rotating the password touches ONE default here — not five copies. The
scripts override with the ``MA_USER`` / ``MA_PASSWORD`` env vars (or
``--user`` / ``--password`` where they carry an argparse); the defaults are
the temporary user-created password from 2026-12-21 (AGENTS.md) until the
user swaps to a personal one via the UI change-password card.

Every script runs INSIDE WSL against localhost:8000 via the stdin pipe
(``cat scripts/x.py | ssh … 'wsl … cat > /tmp/x.py && python3 /tmp/x.py'``),
so ``from _credentials import …`` resolves: stdin-piped scripts execute
with the script's own directory (``/tmp``) on ``sys.path``.

Not a package (the scripts dir has no ``__init__.py``) — a plain module
the sibling scripts import by name.
"""

from __future__ import annotations

import os

#: The prod dashboard username (case-insensitive on the API side).
USERNAME = os.environ.get("MA_USER", "Michaelhaile83@gmail.com")

#: The temporary password until the user rotates via the UI; override with
#: MA_PASSWORD (or the scripts' --password flag where one exists).
PASSWORD = os.environ.get("MA_PASSWORD", "h6aX6EPcGMZyDnk")
