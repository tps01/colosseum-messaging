"""verify_listen latest follows database order across listener restarts."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

import colosseum.context as context_module
import pytest
from colosseum.context import get_context, set_context
from colosseum.database import MeasurementRow
from colosseum_messaging._listen import make_handler, verify_recorded

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _restore_context():
    try:
        previous = get_context()
    except RuntimeError:
        previous = None
    yield
    if previous is not None:
        set_context(previous)


def _open(tmp_path: Path) -> None:
    ctx = context_module.init_context(test_case_name="listen_latest")
    ctx.output_dir = tmp_path
    ctx.db.initialize(tmp_path / "execution.sqlite")


def test_latest_uses_database_order_when_row_index_restarts(tmp_path: Path) -> None:
    _open(tmp_path)
    ctx = get_context()
    key = "status"
    command = "mqtt.listen"
    # Simulate two listen sessions under the same key: indexes 0, 1 then 0 again.
    stamps = [
        ("first", 0),
        ("second", 1),
        ("third", 0),
    ]
    for payload, row_index in stamps:
        ctx.db.enqueue_measurement(
            MeasurementRow(
                domain="messaging",
                command=command,
                key=key,
                row_index=row_index,
                value={"topic": "t", "payload": payload},
                status="PASS",
                timestamp=datetime.now(timezone.utc).isoformat(),
            ),
        )
    ctx.db.drain()

    result = verify_recorded(
        command=command,
        key=key,
        max_matched=0,
        max_silence_s=None,
        min_received=1,
        optional=False,
    )
    assert result.status == "PASS"
    assert result.actual["received"] == 3
    assert result.actual["latest"] == "third"


def test_handler_restart_under_same_key_keeps_latest_newest(tmp_path: Path) -> None:
    _open(tmp_path)
    first = make_handler(command="zmq.listen", key="status", fail_pattern="", on_message=None)
    first({"topic": "t", "payload": "a"})
    first({"topic": "t", "payload": "b"})
    second = make_handler(command="zmq.listen", key="status", fail_pattern="", on_message=None)
    second({"topic": "t", "payload": "c"})

    result = verify_recorded(
        command="zmq.listen",
        key="status",
        max_matched=0,
        max_silence_s=None,
        min_received=1,
        optional=False,
    )
    assert result.actual["received"] == 3
    assert result.actual["latest"] == "c"
    rows = get_context().db.list_measurements("messaging", "zmq.listen", "status")
    assert [row.row_index for row in rows] == [0, 1, 0]
