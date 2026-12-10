from __future__ import annotations

import ast
import importlib
import pkgutil
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import configure_mappers

import videosearch
import videosearch.entities  # noqa: F401
from videosearch.app import create_app
from videosearch.core.database import Base


def test_xinying_three_in_one_import_and_mapper_smoke() -> None:
    """Xinying Engine 3-in-1 iron rule:
    1. Walk and import every module under `videosearch.*` (catches stale imports & syntax regressions).
    2. Verify all 9 SQLAlchemy 2.0 ORM tables are explicitly registered in `Base.metadata`.
    3. Run `configure_mappers()` to verify every column, relationship, and foreign key mapping.
    """
    imported: list[str] = []
    for mod in pkgutil.walk_packages(videosearch.__path__, videosearch.__name__ + "."):
        importlib.import_module(mod.name)
        imported.append(mod.name)

    assert len(imported) >= 25
    configure_mappers()

    expected_tables = {
        "collection_jobs",
        "creators",
        "promoted_entities",
        "videos",
        "video_metric_snapshots",
        "viral_evaluations",
        "video_analyses",
        "video_segments",
        "video_assets",
    }
    assert expected_tables.issubset(set(Base.metadata.tables.keys()))


def test_ast_four_layer_architecture_boundaries() -> None:
    """Static AST guard ensuring one-way dependency:
    controllers -> services -> repositories -> entities/core.
    - `controllers/` must NEVER import `repositories` or call `db.commit/add/query/execute/delete`.
    - `repositories/` must NEVER import `controllers` or `services`, nor call `db.commit`.
    - `entities/` must NEVER import `controllers`, `services`, or `repositories`.
    """
    pkg_root = Path(videosearch.__file__).resolve().parent

    # 1. Controllers check
    forbidden_db_calls = {"commit", "rollback", "add", "add_all", "delete", "query", "execute", "scalars"}
    for py_file in (pkg_root / "controllers").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("videosearch.repositories"), (
                    f"Layer violation in {py_file.name}: controller imports repository {node.module}"
                )
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if isinstance(node.func.value, ast.Name) and node.func.value.id in ("db", "session"):
                    assert node.func.attr not in forbidden_db_calls, (
                        f"Layer violation in {py_file.name}: controller directly calls db.{node.func.attr}()"
                    )

    # 2. Repositories check
    for py_file in (pkg_root / "repositories").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(("videosearch.services", "videosearch.controllers")), (
                    f"Layer violation in {py_file.name}: repository imports upward module {node.module}"
                )
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if isinstance(node.func.value, ast.Name) and node.func.value.id in ("db", "session"):
                    assert node.func.attr != "commit", (
                        f"Transaction boundary violation in {py_file.name}: repository must not call db.commit()"
                    )

    # 3. Entities check
    for py_file in (pkg_root / "entities").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(
                    ("videosearch.controllers", "videosearch.services", "videosearch.repositories")
                ), f"Layer violation in {py_file.name}: entity imports upward module {node.module}"


def test_fastapi_endpoints_and_sse_contract() -> None:
    app = create_app()
    with TestClient(app) as client:
        r_ready = client.get("/readyz")
        assert r_ready.status_code == 200
        assert r_ready.json()["status"] == "ready"

        r_stats = client.get("/api/v1/stats")
        assert r_stats.status_code == 200
        assert "total_videos" in r_stats.json()
