"""Shared router error helpers (the ValueError→400 collapse).

Every router collapses its services' ``ValueError`` into a 400 with the
message as the detail — the same four-line block repeated ~50 times across
the router modules. These helpers keep that contract in one place. The
special cases (a message-mapped 404, a 409-on-duplicate, an inline
``parse_decimal`` rejection) stay inline in their routers.
"""

from __future__ import annotations

from fastapi import HTTPException, status


def bad_request(exc: ValueError) -> HTTPException:
    """A 400 carrying the service's ``ValueError`` message."""
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
    )
