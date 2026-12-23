import csv
import io
import json
import time
from contextlib import redirect_stderr, redirect_stdout

from vigil.cli import main
from vigil.storage.db import Database
from vigil.storage.schema import event as event_table
from vigil.storage.schema import unknown_cluster as cluster_table


def seed_events(data_dir):
    db = Database(data_dir / "vigil.db").create()
    try:
        with db.engine.begin() as conn:
            now = time.time()
            conn.execute(
                cluster_table.insert().values(
                    id=3,
                    first_seen=now - 10,
                    last_seen=now - 9,
                    n_visits=1,
                    centroid=b"\x00\x00\x80\x3f",
                    model_id="test",
                )
            )
            conn.execute(
                event_table.insert().values(
                    ts_start=now - 10,
                    ts_end=now - 9,
                    camera_id="front",
                    type="stranger",
                    zone=None,
                    person_id=None,
                    tracklet_id=None,
                    unknown_cluster_id=3,
                    score=0.72,
                    snapshot_id=None,
                    dedupe_key="stranger:front:3:1.0",
                )
            )
            conn.execute(
                event_table.insert().values(
                    ts_start=now - 5000,
                    ts_end=now - 4990,
                    camera_id="yard",
                    type="known_face",
                    zone="walkway",
                    person_id=None,
                    tracklet_id=None,
                    unknown_cluster_id=None,
                    score=0.21,
                    snapshot_id=None,
                    dedupe_key="known:yard:1:2.0",
                )
            )
    finally:
        db.close()


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def test_events_list_json_and_filters(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    data = tmp_path / "data"
    seed_events(data)

    code, out, err = run_cli(
        [
            "events",
            "list",
            "--json",
            "--config",
            str(config),
            "--data-dir",
            str(data),
        ]
    )
    assert code == 0, err
    rows = json.loads(out)
    assert len(rows) == 2
    assert rows[0]["camera_id"] == "front"

    code, out, err = run_cli(
        [
            "events",
            "list",
            "--json",
            "--camera",
            "yard",
            "--since-hours",
            "1",
            "--config",
            str(config),
            "--data-dir",
            str(data),
        ]
    )
    assert code == 0, err
    assert json.loads(out) == []


def test_events_export_csv(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    data = tmp_path / "data"
    seed_events(data)
    target = tmp_path / "events.csv"

    code, out, err = run_cli(
        [
            "events",
            "export",
            "--output",
            str(target),
            "--format",
            "csv",
            "--config",
            str(config),
            "--data-dir",
            str(data),
        ]
    )
    assert code == 0, err
    with target.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 2
    assert rows[0]["camera"] == "front"
    assert rows[0]["type"] == "Stranger"


def test_events_limit_must_be_between_1_and_1000(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    for value in ("0", "1001", "-1"):
        code, out, err = run_cli(
            [
                "events",
                "list",
                "--limit",
                value,
                "--config",
                str(config),
                "--data-dir",
                str(tmp_path / "data"),
            ]
        )
        assert code == 2, value
        assert "limit" in err.lower()


def test_events_export_neutralizes_csv_formula_cells(tmp_path):
    from sqlalchemy import update

    from vigil.storage.db import Database
    from vigil.storage.schema import event as event_table

    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    data = tmp_path / "data"
    seed_events(data)
    db = Database(data / "vigil.db").create()
    try:
        with db.engine.begin() as conn:
            conn.execute(
                update(event_table).values(zone="=HYPERLINK(\"http://evil\")")
            )
    finally:
        db.close()
    target = tmp_path / "events.csv"

    code, out, err = run_cli(
        [
            "events",
            "export",
            "--output",
            str(target),
            "--format",
            "csv",
            "--config",
            str(config),
            "--data-dir",
            str(data),
        ]
    )

    assert code == 0, err
    with target.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["zone"].startswith("'=")
    assert rows[1]["zone"].startswith("'=")
