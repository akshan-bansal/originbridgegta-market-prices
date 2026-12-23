"""Shared request dependencies."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from iaes.data.db import session_factory


def get_session() -> Iterator[Session]:
    session = session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_actor(x_actor: Annotated[str | None, Header()] = None) -> str:
    """Who is making the change. M1 has no authentication yet; the caller identifies itself in X-Actor."""
    if not x_actor or not x_actor.strip():
        raise HTTPException(401, "X-Actor header is required for changes (authentication arrives in a later milestone)")
    return x_actor.strip()[:120]


SessionDep = Annotated[Session, Depends(get_session)]
ActorDep = Annotated[str, Depends(get_actor)]


def get_or_404(session: Session, model, id_: str):  # noqa: ANN001
    obj = session.get(model, id_)
    if obj is None:
        raise HTTPException(404, f"{model.__name__} {id_} not found")
    return obj
