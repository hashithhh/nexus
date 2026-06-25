"""ORM models. Importing this package imports every model module so Alembic's
`target_metadata` sees them all."""

from app.models.user import User, UserRole

__all__ = ["User", "UserRole"]
