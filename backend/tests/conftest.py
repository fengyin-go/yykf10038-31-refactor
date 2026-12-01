"""Pytest conftest：提供测试客户端和 fixture。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# 将 backend 目录加入路径以便 import
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.main import app


@pytest.fixture(autouse=True)
def _reset_cross_state():
    """每个用例前重置内存仓库与联动核查状态，避免用例之间相互污染。"""
    from app.seed import SEED_ROWS
    from app.services import check_service, relation_service
    from app.store import store as _store

    for module, rows in SEED_ROWS.items():
        table = _store.rows(module)
        table.clear()
        table.extend(dict(row) for row in rows)
    relation_service.reset_relations()
    check_service.reset_checks()
    yield


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def store():
    from app.store import store as _store
    return _store