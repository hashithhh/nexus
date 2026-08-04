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
from app.models.plugin import (
    Plugin,
    PluginInstallation,
    PluginRuntime,
    PluginStatus,
    PluginVersion,
)
from app.models.rag import Chunk, Document, Embedding, Memory
from app.models.recalibration import RetrievalDocumentPrior, RetrievalWeightSet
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
    "Memory",
    "Plugin",
    "PluginInstallation",
    "PluginRuntime",
    "PluginStatus",
    "PluginVersion",
    "RetrievalDocumentPrior",
    "RetrievalWeightSet",
    "User",
    "UserRole",
    "Workspace",
    "WorkspaceMember",
    "WorkspaceRole",
]
