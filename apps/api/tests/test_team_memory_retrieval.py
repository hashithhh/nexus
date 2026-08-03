"""Team-memory retrieval, RBAC scoping, and workspace isolation (Phase 5).

Verifies that memories shared with a workspace are surfaced to the AI's
retrieval pipeline for every member of that workspace — and never leak to
non-members or across workspaces. Covers the end-to-end "Customer X"
scenario where one user's shared memory answers another user's question.
"""

from __future__ import annotations

import uuid

import pytest

from app.api.deps import member_workspace_ids
from app.memory.persistent import PersistentMemoryService
from app.memory.pipeline import MemoryPipeline
from app.memory.ranking import RankedMemory
from app.memory.retrieval_fusion import CrossSourceContextFusion
from app.models.rag import Memory
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember, WorkspaceRole


async def _noop_llm(prompt: str) -> str:
    return ""


async def _make_user(db, email: str) -> User:
    user = User(email=email, hashed_password="x", full_name=email.split("@")[0])
    db.add(user)
    await db.flush()
    return user


async def _make_workspace(db, owner: User, name: str = "Team") -> Workspace:
    ws = Workspace(name=name, owner_id=owner.id)
    db.add(ws)
    await db.flush()
    db.add(WorkspaceMember(workspace_id=ws.id, user_id=owner.id, role=WorkspaceRole.OWNER))
    await db.flush()
    return ws


async def _add_member(db, ws: Workspace, user: User, role=WorkspaceRole.MEMBER) -> None:
    db.add(WorkspaceMember(workspace_id=ws.id, user_id=user.id, role=role))
    await db.flush()


async def _share_memory(db, *, content: str, owner: User, workspace: Workspace) -> Memory:
    service = PersistentMemoryService(db)
    memory = await service.create_memory(content=content, owner_id=owner.id)
    memory.workspace_id = workspace.id
    await db.flush()
    return memory


# ---------------------------------------------------------------- rendering


def test_context_builder_renders_team_memory_section() -> None:
    """Team memories get their own labelled block, ordered after user memory."""
    personal = Memory(
        id=uuid.uuid4(),
        owner_id=uuid.uuid4(),
        workspace_id=None,
        memory_type="preference",
        content="I prefer dark mode",
        memory_metadata={},
    )
    team = Memory(
        id=uuid.uuid4(),
        owner_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        memory_type="semantic",
        content="Customer X prefers quarterly reports",
        memory_metadata={},
    )
    ranked = [
        RankedMemory(memory=personal, similarity=0.9, importance=0.5, recency=1.0, score=0.9),
        RankedMemory(memory=team, similarity=0.8, importance=0.5, recency=1.0, score=0.8),
    ]
    context = CrossSourceContextFusion().build("reports?", ranked, [])

    assert "### User Memory" in context
    assert "### Team Memory" in context
    assert "Customer X prefers quarterly reports" in context
    # Ordering: user memory precedes team memory.
    assert context.index("### User Memory") < context.index("### Team Memory")


def test_context_builder_omits_team_section_when_no_team_memories() -> None:
    """Backward compatible: no team memories → no team section, unchanged output."""
    personal = Memory(
        id=uuid.uuid4(),
        owner_id=uuid.uuid4(),
        workspace_id=None,
        memory_type="fact",
        content="My name is Sam",
        memory_metadata={},
    )
    ranked = [RankedMemory(memory=personal, similarity=0.9, importance=0.5, recency=1.0, score=0.9)]
    context = CrossSourceContextFusion().build("who am I?", ranked, [])
    assert "### User Memory" in context
    assert "### Team Memory" not in context


# ---------------------------------------------------------------- search scope


@pytest.mark.asyncio
async def test_search_includes_team_and_excludes_other_workspaces(db_session) -> None:
    owner = await _make_user(db_session, "scope.owner@example.com")
    member = await _make_user(db_session, "scope.member@example.com")
    ws_a = await _make_workspace(db_session, owner, "A")
    ws_b = await _make_workspace(db_session, owner, "B")
    await _add_member(db_session, ws_a, member)

    await _share_memory(
        db_session, content="Customer X prefers quarterly reports", owner=owner, workspace=ws_a
    )
    await _share_memory(
        db_session, content="Secret from workspace B only", owner=owner, workspace=ws_b
    )

    service = PersistentMemoryService(db_session)

    # Member of A sees A's team memory when A is in scope.
    hits = await service.search_memories(
        query="Customer X reporting",
        owner_id=member.id,
        workspace_ids=[ws_a.id],
        score_threshold=0.0,
    )
    contents = {h.memory.content for h in hits}
    assert "Customer X prefers quarterly reports" in contents
    assert "Secret from workspace B only" not in contents

    # Without workspace scope, the member (who owns nothing) sees no team memory.
    none_scope = await service.search_memories(
        query="Customer X reporting", owner_id=member.id, workspace_ids=[], score_threshold=0.0
    )
    assert all(h.memory.workspace_id is None for h in none_scope)


# ---------------------------------------------------------------- RBAC scope


@pytest.mark.asyncio
async def test_member_workspace_ids_respects_membership(db_session) -> None:
    owner = await _make_user(db_session, "rbac.owner@example.com")
    member = await _make_user(db_session, "rbac.member@example.com")
    outsider = await _make_user(db_session, "rbac.outsider@example.com")
    ws = await _make_workspace(db_session, owner)
    await _add_member(db_session, ws, member, WorkspaceRole.VIEWER)

    assert await member_workspace_ids(db_session, owner.id) == [ws.id]
    assert await member_workspace_ids(db_session, member.id) == [ws.id]  # viewer still reads
    assert await member_workspace_ids(db_session, outsider.id) == []


@pytest.mark.asyncio
async def test_deleted_workspace_drops_out_of_scope(db_session) -> None:
    owner = await _make_user(db_session, "del.owner@example.com")
    ws = await _make_workspace(db_session, owner)
    assert await member_workspace_ids(db_session, owner.id) == [ws.id]

    from sqlalchemy import func

    ws.deleted_at = func.now()
    await db_session.flush()
    assert await member_workspace_ids(db_session, owner.id) == []


# ------------------------------------------------- end-to-end Customer X flow


@pytest.mark.asyncio
async def test_customer_x_scenario_member_gets_answer(db_session) -> None:
    """User A shares a team memory; User B retrieves it without re-stating it."""
    user_a = await _make_user(db_session, "cx.a@example.com")
    user_b = await _make_user(db_session, "cx.b@example.com")
    ws = await _make_workspace(db_session, user_a, "Sales")
    await _add_member(db_session, ws, user_b)
    await _share_memory(
        db_session,
        content="Customer X prefers quarterly reports.",
        owner=user_a,
        workspace=ws,
    )

    pipeline = MemoryPipeline(db_session, llm_caller=_noop_llm)
    scope = await member_workspace_ids(db_session, user_b.id)
    assert scope == [ws.id]

    result = await pipeline.retrieve_and_fuse(
        query="What reporting schedule does Customer X prefer?",
        user_id=user_b.id,
        workspace_ids=scope,
    )
    assert "quarterly reports" in result.context.lower()
    assert "### Team Memory" in result.context

    # Without workspace scope (e.g. a non-member) the same query gets nothing.
    empty = await pipeline.retrieve_and_fuse(
        query="What reporting schedule does Customer X prefer?",
        user_id=user_b.id,
        workspace_ids=[],
    )
    assert "quarterly reports" not in empty.context.lower()


@pytest.mark.asyncio
async def test_non_member_never_retrieves_team_memory(db_session) -> None:
    user_a = await _make_user(db_session, "iso.a@example.com")
    outsider = await _make_user(db_session, "iso.outsider@example.com")
    ws = await _make_workspace(db_session, user_a, "Private")
    await _share_memory(
        db_session, content="Customer X prefers quarterly reports.", owner=user_a, workspace=ws
    )

    pipeline = MemoryPipeline(db_session, llm_caller=_noop_llm)
    scope = await member_workspace_ids(db_session, outsider.id)
    assert scope == []

    result = await pipeline.retrieve_and_fuse(
        query="What reporting schedule does Customer X prefer?",
        user_id=outsider.id,
        workspace_ids=scope,
    )
    assert "quarterly reports" not in result.context.lower()


def _ranked(content: str, workspace_id: uuid.UUID | None) -> RankedMemory:
    return RankedMemory(
        memory=Memory(
            id=uuid.uuid4(),
            owner_id=uuid.uuid4(),
            workspace_id=workspace_id,
            memory_type="semantic",
            content=content,
            memory_metadata={},
        ),
        similarity=0.8,
        importance=0.5,
        recency=1.0,
        score=0.8,
    )


def test_team_memory_respects_token_budget() -> None:
    """A tiny budget still produces a valid, bounded team block."""
    team = [
        _ranked(
            f"Team fact number {i} about the quarterly cadence", None if i % 2 else uuid.uuid4()
        )
        for i in range(50)
    ]
    builder = CrossSourceContextFusion(token_budget=200)
    context = builder.build("cadence?", team, [])
    # Budget enforced: output is far smaller than the 50 memories would produce.
    assert len(context) < 200 * 4
