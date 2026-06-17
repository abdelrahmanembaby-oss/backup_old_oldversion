from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services.assets import cleanup


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FakeDb:
    def __init__(self, root, related_ids):
        self.root = root
        self.related_ids = related_ids
        self.related_query_params = None

    async def get(self, model, asset_id):
        return self.root if asset_id == self.root.id else None

    async def execute(self, stmt):
        compiled = stmt.compile()
        self.related_query_params = compiled.params
        return _FakeResult([(asset_id,) for asset_id in self.related_ids])


class _FakeSessionMaker:
    def __init__(self, db):
        self.db = db

    async def __aenter__(self):
        return self.db

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeDatabaseService:
    def __init__(self, db):
        self.db = db

    def get_session_maker(self):
        return _FakeSessionMaker(self.db)


@pytest.mark.asyncio
async def test_cleanup_asset_scope_includes_container_children(monkeypatch):
    root_id = uuid4()
    child_by_parent = uuid4()
    child_by_root = uuid4()
    child_by_container = uuid4()
    root = SimpleNamespace(id=root_id, session_id=uuid4())
    fake_db = _FakeDb(root, [child_by_parent, child_by_root, child_by_container])
    monkeypatch.setattr(cleanup, "database_service", _FakeDatabaseService(fake_db))

    scope = await cleanup.AssetCleanupService()._resolve_asset_scope(
        root_id,
        include_related_assets=True,
    )

    assert set(scope) == {root_id, child_by_parent, child_by_root, child_by_container}


@pytest.mark.asyncio
async def test_cleanup_asset_scope_can_target_child_only(monkeypatch):
    root_id = uuid4()
    child_id = uuid4()
    root = SimpleNamespace(id=root_id, session_id=uuid4())
    fake_db = _FakeDb(root, [child_id])
    monkeypatch.setattr(cleanup, "database_service", _FakeDatabaseService(fake_db))

    scope = await cleanup.AssetCleanupService()._resolve_asset_scope(
        root_id,
        include_related_assets=False,
    )

    assert scope == [root_id]


@pytest.mark.asyncio
async def test_cleanup_asset_scope_for_child_does_not_target_container_parent(monkeypatch):
    container_parent_id = uuid4()
    child_id = uuid4()
    derived_from_child_id = uuid4()
    child = SimpleNamespace(
        id=child_id,
        session_id=uuid4(),
        container_asset_id=container_parent_id,
        parent_asset_id=container_parent_id,
        root_asset_id=container_parent_id,
    )
    fake_db = _FakeDb(child, [derived_from_child_id])
    monkeypatch.setattr(cleanup, "database_service", _FakeDatabaseService(fake_db))

    scope = await cleanup.AssetCleanupService()._resolve_asset_scope(
        child_id,
        include_related_assets=True,
    )

    params = fake_db.related_query_params or {}
    assert set(scope) == {child_id, derived_from_child_id}
    assert container_parent_id not in scope
    assert params["parent_asset_id_1"] == child_id
    assert params["root_asset_id_1"] == child_id
    assert params["container_asset_id_1"] == child_id
