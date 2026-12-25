"""SQLAlchemy 2.x declarative base for ORM models."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class for all JobPilot AI database models."""
