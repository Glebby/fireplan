"""People: the humans the planner models (date of birth drives SPA, pension access, horizon)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Response, status

from fireplan.auth.deps import CurrentUserDep
from fireplan.db import DbSession
from fireplan.models import Person
from fireplan.repositories.household import PeopleRepository
from fireplan.repositories.portfolio import AccountsRepository
from fireplan.schemas import PersonCreate, PersonOut, PersonUpdate

router = APIRouter(prefix="/people", tags=["people"])

_NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"description": "Person not found"}}


async def _get_or_404(repo: PeopleRepository, person_id: uuid.UUID) -> Person:
    person = await repo.get(person_id)
    if person is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Person not found")
    return person


@router.get("")
async def list_people(user: CurrentUserDep, db: DbSession) -> list[PersonOut]:
    people = await PeopleRepository(db, user.household_id).list()
    return [PersonOut.model_validate(p) for p in people]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_person(body: PersonCreate, user: CurrentUserDep, db: DbSession) -> PersonOut:
    repo = PeopleRepository(db, user.household_id)
    # The first person added becomes the primary (the one whose retirement age the planner solves).
    is_primary = body.is_primary or await repo.count() == 0
    if is_primary:
        await repo.clear_primary()
    person = await repo.add(
        Person(
            name=body.name,
            date_of_birth=body.date_of_birth,
            tax_region=body.tax_region,
            is_primary=is_primary,
        )
    )
    await db.commit()
    return PersonOut.model_validate(person)


@router.get("/{person_id}", responses=_NOT_FOUND)
async def get_person(person_id: uuid.UUID, user: CurrentUserDep, db: DbSession) -> PersonOut:
    person = await _get_or_404(PeopleRepository(db, user.household_id), person_id)
    return PersonOut.model_validate(person)


@router.patch("/{person_id}", responses={**_NOT_FOUND, 409: {}})
async def update_person(
    person_id: uuid.UUID, body: PersonUpdate, user: CurrentUserDep, db: DbSession
) -> PersonOut:
    repo = PeopleRepository(db, user.household_id)
    person = await _get_or_404(repo, person_id)
    changes = body.model_dump(exclude_unset=True, exclude_none=True)

    if changes.get("is_primary") is True and not person.is_primary:
        await repo.clear_primary()
    elif changes.get("is_primary") is False and person.is_primary:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Make another person primary instead of unsetting this one"
        )

    for field, value in changes.items():
        setattr(person, field, value)
    await db.commit()
    await db.refresh(person)
    return PersonOut.model_validate(person)


@router.delete(
    "/{person_id}", status_code=status.HTTP_204_NO_CONTENT, responses={**_NOT_FOUND, 409: {}}
)
async def delete_person(person_id: uuid.UUID, user: CurrentUserDep, db: DbSession) -> Response:
    repo = PeopleRepository(db, user.household_id)
    person = await _get_or_404(repo, person_id)
    if await AccountsRepository(db, user.household_id).count_owned_by(person.id):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This person owns accounts. Change those accounts' owner first.",
        )
    was_primary = person.is_primary
    await repo.delete(person)

    if was_primary:
        remaining = await repo.list()
        if remaining:
            remaining[0].is_primary = True

    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
