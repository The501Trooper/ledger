"""Cross-platform task runner (this host has no `make`).

Run with the backend venv's interpreter so tools resolve:
    backend/.venv/Scripts/python scripts/dev.py check     (Windows)
    backend/.venv/bin/python scripts/dev.py check         (Linux/macOS)

Commands:
    check    lint + types + tests for backend, scripts and frontend (definition of done)
    test     backend + scripts tests only
    serve    migrate the dev DB and run the API with reload on :8000
    openapi  dump the OpenAPI schema and regenerate frontend/src/api/schema.d.ts
    issues   regenerate docs/issues/INDEX.md
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
PY = sys.executable


def run(cmd: list[str], cwd: Path = ROOT) -> int:
    print("+", " ".join(cmd), f"(in {cwd.name})", flush=True)
    return subprocess.call(cmd, cwd=cwd)


def npm(*args: str) -> int:
    exe = shutil.which("npm")
    if exe is None:
        print("npm not found on PATH", file=sys.stderr)
        return 1
    return run([exe, *args], cwd=FRONTEND)


def has_backend() -> bool:
    return (BACKEND / "pyproject.toml").exists()


def has_frontend() -> bool:
    return (FRONTEND / "package.json").exists()


def test() -> int:
    steps: list[Callable[[], int]] = [lambda: run([PY, "-m", "pytest", "-q", "scripts"])]
    if has_backend():
        steps.append(lambda: run([PY, "-m", "pytest", "-q"], BACKEND))
    return run_steps(steps)


def check() -> int:
    steps: list[Callable[[], int]] = [
        lambda: run([PY, "-m", "ruff", "check", "scripts"]),
        lambda: run([PY, "-m", "pytest", "-q", "scripts"]),
    ]
    if has_backend():
        steps += [
            lambda: run([PY, "-m", "ruff", "check", "."], BACKEND),
            lambda: run([PY, "-m", "ruff", "format", "--check", "."], BACKEND),
            lambda: run([PY, "-m", "mypy", "ledger"], BACKEND),
            lambda: run([PY, "-m", "pytest", "-q"], BACKEND),
        ]
    if has_frontend():
        steps += [
            lambda: npm("run", "lint"),
            lambda: npm("run", "typecheck"),
            lambda: npm("run", "test"),
        ]
    return run_steps(steps)


def run_steps(steps: list[Callable[[], int]]) -> int:
    failed = sum(1 for step in steps if step() != 0)
    print("ALL CHECKS PASSED" if failed == 0 else f"{failed} STEP(S) FAILED", flush=True)
    return 1 if failed else 0


def serve() -> int:
    sys.path.insert(0, str(BACKEND))
    from ledger.config import Settings
    from ledger.migrations import migrate

    # Its own data folder: ./data is the live database the container mounts (BUG-0010).
    # Set LEDGER_DATA_DIR to point it elsewhere (e.g. a copy of a backup).
    os.environ.setdefault("LEDGER_DATA_DIR", str(ROOT / "data-dev"))
    settings = Settings()
    settings.ensure_dirs()
    migrate(settings)
    return run(
        [PY, "-m", "uvicorn", "ledger.main:create_app", "--factory", "--reload", "--port", "8000"],
        BACKEND,
    )


def openapi() -> int:
    sys.path.insert(0, str(BACKEND))
    import tempfile

    from ledger.config import Settings
    from ledger.main import create_app

    # Build the schema on an empty throwaway data folder: create_app() with default
    # settings would open the real data/ (live DB) and run its startup maintenance there.
    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(Settings(data_dir=Path(tmp), static_dir=None, backup_nightly=False))
        schema = app.openapi()
        app.state.engine.dispose()
    (FRONTEND / "openapi.json").write_text(json.dumps(schema, indent=2), encoding="utf-8")
    return npm("run", "gen:api")


def issues() -> int:
    sys.path.insert(0, str(ROOT / "scripts"))
    from issues_index import main

    return main()


COMMANDS: dict[str, Callable[[], int]] = {
    "check": check,
    "test": test,
    "serve": serve,
    "openapi": openapi,
    "issues": issues,
}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(2)
    sys.exit(COMMANDS[sys.argv[1]]())
