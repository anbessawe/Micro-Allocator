"""Persistence for named forecast scenarios.

A named scenario stores the exact lever/settings payload a section's forecast
playground would submit, so the UI can restore or overlay saved what-ifs
without mutating the real assumptions. Payloads are JSON objects validated by
``api.schemas`` (no JSON floats, bounded size) and stored as text.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.models import NamedScenario
from api.schemas import NamedScenarioCreate, NamedScenarioUpdate

#: Guardrail so a section cannot accumulate an unbounded scenario list.
MAX_SCENARIOS_PER_SECTION = 25


class ScenarioConflictError(ValueError):
    """Raised when a section already has a scenario with the same name."""


class ScenarioLimitError(ValueError):
    """Raised when a section exceeds ``MAX_SCENARIOS_PER_SECTION``."""


def _normalize_name(name: str) -> str:
    return name.strip()


def _name_taken(
    db: Session, section: str, name: str, exclude_id: Optional[int] = None
) -> bool:
    stmt = select(NamedScenario.id).where(
        NamedScenario.section == section,
        func.lower(NamedScenario.name) == name.lower(),
    )
    if exclude_id is not None:
        stmt = stmt.where(NamedScenario.id != exclude_id)
    return db.scalars(stmt).first() is not None


def list_scenarios(
    db: Session, section: Optional[str] = None
) -> List[NamedScenario]:
    """List stored scenarios, optionally filtered to one section."""
    stmt = select(NamedScenario).order_by(
        NamedScenario.section, func.lower(NamedScenario.name), NamedScenario.id
    )
    if section is not None:
        stmt = select(NamedScenario).where(NamedScenario.section == section).order_by(
            func.lower(NamedScenario.name), NamedScenario.id
        )
    return list(db.scalars(stmt).all())


def get_scenario(db: Session, scenario_id: int) -> Optional[NamedScenario]:
    return db.get(NamedScenario, scenario_id)


def create_scenario(
    db: Session, payload: NamedScenarioCreate
) -> NamedScenario:
    """Persist a new named scenario, rejecting duplicate names per section."""
    name = _normalize_name(payload.name)
    section_count = db.scalar(
        select(func.count())
        .select_from(NamedScenario)
        .where(NamedScenario.section == payload.section)
    )
    if (section_count or 0) >= MAX_SCENARIOS_PER_SECTION:
        raise ScenarioLimitError(
            f"At most {MAX_SCENARIOS_PER_SECTION} scenarios per section"
        )
    if _name_taken(db, payload.section, name):
        raise ScenarioConflictError(
            f"A scenario named '{name}' already exists for {payload.section}"
        )
    scenario = NamedScenario(
        section=payload.section,
        name=name,
        payload=json.dumps(payload.payload, sort_keys=True, separators=(",", ":")),
    )
    db.add(scenario)
    db.commit()
    db.refresh(scenario)
    return scenario


def update_scenario(
    db: Session, scenario_id: int, payload: NamedScenarioUpdate
) -> Optional[NamedScenario]:
    """Rename and/or replace the payload of an existing scenario."""
    scenario = db.get(NamedScenario, scenario_id)
    if scenario is None:
        return None
    if payload.name is None and payload.payload is None:
        raise ValueError("Provide at least one of name or payload")
    if payload.name is not None:
        name = _normalize_name(payload.name)
        if _name_taken(db, scenario.section, name, exclude_id=scenario.id):
            raise ScenarioConflictError(
                f"A scenario named '{name}' already exists for {scenario.section}"
            )
        scenario.name = name
    if payload.payload is not None:
        scenario.payload = json.dumps(
            payload.payload, sort_keys=True, separators=(",", ":")
        )
    scenario.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(scenario)
    return scenario


def delete_scenario(db: Session, scenario_id: int) -> bool:
    scenario = db.get(NamedScenario, scenario_id)
    if scenario is None:
        return False
    db.delete(scenario)
    db.commit()
    return True


def scenario_payload(scenario: NamedScenario) -> Dict[str, Any]:
    """Decode a scenario's stored JSON payload (for service-level callers)."""
    return json.loads(scenario.payload)
