"""Named scenario CRUD endpoints for forecast playgrounds."""

from __future__ import annotations

from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from api.auth import require_user
from api.database import get_db
from api.schemas import (
    NamedScenarioCreate,
    NamedScenarioResponse,
    NamedScenarioUpdate,
)
from api.services import scenarios as scenarios_service

router = APIRouter(prefix="/api/scenarios", tags=["scenarios"])


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found"
    )


@router.get("", response_model=List[NamedScenarioResponse])
def list_named_scenarios(
    section: Optional[
        Literal["investments", "incomes", "payments", "overall"]
    ] = Query(default=None),
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> List[NamedScenarioResponse]:
    """List saved what-if scenarios, optionally scoped to one section."""
    rows = scenarios_service.list_scenarios(db, section)
    return [NamedScenarioResponse.model_validate(row) for row in rows]


@router.post(
    "",
    response_model=NamedScenarioResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_named_scenario(
    payload: NamedScenarioCreate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> NamedScenarioResponse:
    """Save the current playground payload under a name for later replay."""
    try:
        scenario = scenarios_service.create_scenario(db, payload)
    except scenarios_service.ScenarioConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except scenarios_service.ScenarioLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return NamedScenarioResponse.model_validate(scenario)


@router.put("/{scenario_id}", response_model=NamedScenarioResponse)
def update_named_scenario(
    scenario_id: int,
    payload: NamedScenarioUpdate,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> NamedScenarioResponse:
    """Rename a saved scenario or overwrite its stored payload."""
    try:
        scenario = scenarios_service.update_scenario(db, scenario_id, payload)
    except scenarios_service.ScenarioConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    if scenario is None:
        raise _not_found()
    return NamedScenarioResponse.model_validate(scenario)


@router.delete("/{scenario_id}")
def delete_named_scenario(
    scenario_id: int,
    db: Session = Depends(get_db),
    _user: str = Depends(require_user),
) -> dict:
    """Delete a saved scenario by id."""
    if not scenarios_service.delete_scenario(db, scenario_id):
        raise _not_found()
    return {"deleted": True}
