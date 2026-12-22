"""ORM models. Importing this package imports every model module so Alembic's
`target_metadata` sees them all."""

from app.models.attribution import (
    AttributionClaim,
    AttributionEdge,
    AttributionRetrieval,
    AttributionRun,
)
from app.models.audit import AuditLog
from app.models.chat import ChatMessage, ChatSession
from app.models.job import Job, JobEvent
from app.models.rag import Chunk, Document, Embedding
from app.models.usage import TurnUsage
from app.models.user import User, UserRole
from app.models.workspace import Workspace, WorkspaceMember, WorkspaceRole

__all__ = [
    "AttributionClaim",
    "AttributionEdge",
    "AttributionRetrieval",
    "AttributionRun",
    "AuditLog",
    "ChatMessage",
    "ChatSession",
    "Chunk",
    "Document",
    "Embedding",
    "Job",
    "JobEvent",
    "TurnUsage",
    "User",
    "UserRole",
    "Workspace",
    "WorkspaceMember",
    "WorkspaceRole",
]
