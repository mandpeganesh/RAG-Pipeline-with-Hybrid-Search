"""SQLAlchemy declarative base shared by all ORM models."""

from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Project-wide SQLAlchemy declarative base.

    All ORM models inherit from this class.  Alembic's ``env.py`` imports
    ``Base.metadata`` for autogenerate support (task 1.8 wiring).
    """
