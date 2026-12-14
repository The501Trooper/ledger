"""Structured logs (spec §8, plan M8 ruling 8): one JSON object per line."""

import json
import logging

from ledger.logs import JsonFormatter


def test_json_line_with_extras_and_exception() -> None:
    rec = logging.LogRecord(
        "ledger.backup", logging.INFO, __file__, 1, "backup %s", ("written",), None
    )
    rec.file = "ledger-x.db"
    line = JsonFormatter().format(rec)
    d = json.loads(line)
    assert (d["level"], d["logger"], d["msg"], d["file"]) == (
        "INFO",
        "ledger.backup",
        "backup written",
        "ledger-x.db",
    )
    assert "ts" in d and "\n" not in line
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        rec = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed", (), sys.exc_info())
    d = json.loads(JsonFormatter().format(rec))
    assert "ValueError: boom" in d["exc"]


def test_info_log_lines_build_at_info_level(client, session, caplog) -> None:  # type: ignore[no-untyped-def]
    # Restore drill: the container logs at INFO, and a log field named like a LogRecord
    # attribute ("created") crashed startup. Tests run at WARNING, so it hid.
    from ledger.ops.backup import backup
    from ledger.recurring import service as recurring

    caplog.set_level(logging.INFO)
    recurring.detect_all(session)
    backup(client.app.state.settings, client.app.state.engine, "manual")
    assert any(r.getMessage() == "recurring detected" for r in caplog.records)
    assert any(r.getMessage() == "backup written" for r in caplog.records)
