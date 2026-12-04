from datetime import date
from pathlib import Path
from unittest.mock import MagicMock
import zipfile

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from voracity2 import settings
from voracity2.commands import send_csv as send_csv_mod
from voracity2.commands import send_csv_all as send_csv_all_mod
from voracity2.lib import job
from voracity2.models import database as db_mod
from voracity2.models.crawl_logs import CrawlLog
from voracity2.models.database import Base


@pytest.fixture()
def memory_db(monkeypatch):
    """Provide an isolated SQLite in-memory database with crawl_logs and v_status2."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)

    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE v_status2 (
                    site_id INTEGER,
                    site_name TEXT,
                    page_pending INTEGER,
                    page_running INTEGER,
                    page_end_ok INTEGER,
                    page_end_ng INTEGER,
                    page_total INTEGER,
                    page_progress REAL,
                    product_total INTEGER
                )
                """
            )
        )

    monkeypatch.setattr(job, "engine", engine)
    monkeypatch.setattr(db_mod, "engine", engine)
    yield engine
    engine.dispose()


def _site_row(
    site_id: int,
    site_name: str,
    page_progress: float = 100.0,
    page_pending: int = 0,
    page_running: int = 0,
    page_total: int = 100,
    product_total: int = 1000,
) -> dict:
    return {
        "site_id": site_id,
        "site_name": site_name,
        "page_pending": page_pending,
        "page_running": page_running,
        "page_end_ok": page_total - page_pending - page_running,
        "page_end_ng": 0,
        "page_total": page_total,
        "page_progress": page_progress,
        "product_total": product_total,
    }


def _mock_slack(monkeypatch):
    slack_instance = MagicMock()
    slack_cls = MagicMock(return_value=slack_instance)
    monkeypatch.setattr(send_csv_mod, "Slack", slack_cls)
    return slack_instance


def _mock_export(monkeypatch, rows: int = 1000):
    def fake_export(site_id: int, output_fpath: str, database_url: str) -> int:
        with open(output_fpath, "w", encoding="utf-8") as f:
            f.write("id,site_id,URL\n")
            for idx in range(rows):
                f.write(f"{idx + 1},{site_id},https://example.com/{idx}\n")
        return rows

    monkeypatch.setattr(send_csv_mod, "export_item", fake_export)
    monkeypatch.setattr(send_csv_mod, "export_item_backup", fake_export)


# ---------------------------------------------------------------------------
# 1-3: crawl_logs safety in lib/job.py
# ---------------------------------------------------------------------------


def test_get_last_product_count_ignores_zero_logs(memory_db):
    with job.get_db_session() as sess:
        sess.add_all(
            [
                CrawlLog(
                    site_id=36,
                    site_name="macys",
                    page_pending=0,
                    page_running=0,
                    page_end_ok=100,
                    page_end_ng=0,
                    page_total=100,
                    product_total=50000,
                ),
                CrawlLog(
                    site_id=36,
                    site_name="macys",
                    page_pending=0,
                    page_running=0,
                    page_end_ok=1,
                    page_end_ng=0,
                    page_total=1,
                    product_total=0,
                ),
                CrawlLog(
                    site_id=36,
                    site_name="macys",
                    page_pending=0,
                    page_running=0,
                    page_end_ok=0,
                    page_end_ng=0,
                    page_total=0,
                    product_total=0,
                ),
            ]
        )
        sess.commit()

    assert job.get_last_product_count(36) == 50000


def test_get_last_product_count_returns_zero_when_only_zero_logs(memory_db):
    with job.get_db_session() as sess:
        sess.add(
            CrawlLog(
                site_id=36,
                site_name="macys",
                page_pending=0,
                page_running=0,
                page_end_ok=1,
                page_end_ng=0,
                page_total=1,
                product_total=0,
            )
        )
        sess.commit()

    assert job.get_last_product_count(36) == 0


def test_create_log_skips_zero_product_or_zero_page(memory_db):
    with memory_db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO v_status2 (site_id, site_name, page_pending, page_running, page_end_ok, page_end_ng, page_total, page_progress, product_total)
                VALUES
                    (36, 'macys', 0, 0, 10, 0, 10, 100.0, 0),
                    (37, 'bc', 0, 0, 0, 0, 0, 0.0, 500),
                    (38, 'dsw', 0, 0, 10, 0, 10, 100.0, NULL),
                    (33, 'kohls', 0, 0, 50, 0, 50, 100.0, 1200)
                """
            )
        )

    assert job.create_log(36) is False
    assert job.create_log(37) is False
    assert job.create_log(38) is False
    assert job.create_log(33) is True

    with memory_db.connect() as conn:
        rows = conn.execute(text("SELECT site_id, product_total FROM crawl_logs")).fetchall()
    assert rows == [(33, 1200)]


# ---------------------------------------------------------------------------
# 4-11: send_csv_all.py (100% check, Monday-only sites, zero-log protection)
# ---------------------------------------------------------------------------


def test_send_csv_all_blocks_below_100_percent(monkeypatch):
    monkeypatch.setattr(
        send_csv_all_mod.job,
        "get_job_progress",
        lambda: [
            _site_row(36, "macys", page_progress=98.0),
            _site_row(33, "kohls", page_progress=99.9),
        ],
    )
    monkeypatch.setattr(send_csv_all_mod.job, "has_pending_pages", lambda _sid: False)
    monkeypatch.setattr(send_csv_all_mod.job, "get_last_product_count", lambda _sid: 1000)

    called = []
    monkeypatch.setattr(send_csv_all_mod, "send_csv", lambda **kw: called.append(kw))

    send_csv_all_mod.send_csv_all(today=date(2026, 12, 2))
    assert called == []


def test_send_csv_all_blocks_rounded_100_with_pending_pages(monkeypatch):
    monkeypatch.setattr(
        send_csv_all_mod.job,
        "get_job_progress",
        lambda: [
            _site_row(36, "macys", page_progress=100.0, page_pending=1, page_running=0),
            _site_row(33, "kohls", page_progress=100.0, page_pending=0, page_running=0),
        ],
    )
    monkeypatch.setattr(
        send_csv_all_mod.job,
        "has_pending_pages",
        lambda sid: sid == 33,  # kohls still has pending rows in pages_new
    )
    monkeypatch.setattr(send_csv_all_mod.job, "get_last_product_count", lambda _sid: 1000)

    called = []
    monkeypatch.setattr(send_csv_all_mod, "send_csv", lambda **kw: called.append(kw))

    send_csv_all_mod.send_csv_all(today=date(2026, 12, 2))
    assert called == []


def test_send_csv_all_exports_normal_site_any_day_at_100(monkeypatch):
    monkeypatch.setattr(
        send_csv_all_mod.job,
        "get_job_progress",
        lambda: [
            _site_row(33, "kohls", page_progress=100.0, product_total=900),
            _site_row(36, "macys", page_progress=100.0, product_total=800),
            _site_row(43, "nordstrom", page_progress=100.0, product_total=1500),
        ],
    )
    monkeypatch.setattr(send_csv_all_mod.job, "has_pending_pages", lambda _sid: False)
    monkeypatch.setattr(send_csv_all_mod.job, "get_last_product_count", lambda _sid: 1000)

    called = []
    monkeypatch.setattr(send_csv_all_mod, "send_csv", lambda **kw: called.append(kw))

    # Wednesday
    send_csv_all_mod.send_csv_all(today=date(2026, 12, 2))
    assert called == [
        {"site_name": "kohls", "force_flg": False, "reset_flg": True},
        {"site_name": "macys", "force_flg": False, "reset_flg": True},
        {"site_name": "nordstrom", "force_flg": False, "reset_flg": True},
    ]


@pytest.mark.parametrize(
    "non_monday",
    [
        date(2026, 12, 1),  # Tuesday
        date(2026, 12, 2),  # Wednesday
        date(2026, 12, 6),  # Sunday
    ],
)
def test_send_csv_all_monday_only_sites_skipped_on_non_monday(monkeypatch, non_monday):
    monkeypatch.setattr(
        send_csv_all_mod.job,
        "get_job_progress",
        lambda: [
            _site_row(31, "yoox_men", page_progress=100.0, product_total=1000),
            _site_row(32, "yoox_women", page_progress=100.0, product_total=1000),
            _site_row(38, "dsw", page_progress=100.0, product_total=1000),
        ],
    )
    monkeypatch.setattr(send_csv_all_mod.job, "has_pending_pages", lambda _sid: False)
    monkeypatch.setattr(send_csv_all_mod.job, "get_last_product_count", lambda _sid: 1000)

    called = []
    monkeypatch.setattr(send_csv_all_mod, "send_csv", lambda **kw: called.append(kw))

    send_csv_all_mod.send_csv_all(today=non_monday)
    assert called == []


def test_send_csv_all_monday_only_sites_exported_on_monday(monkeypatch):
    monkeypatch.setattr(
        send_csv_all_mod.job,
        "get_job_progress",
        lambda: [
            _site_row(31, "yoox_men", page_progress=100.0, product_total=1000),
            _site_row(32, "yoox_women", page_progress=100.0, product_total=1000),
            _site_row(38, "dsw", page_progress=100.0, product_total=1000),
        ],
    )
    monkeypatch.setattr(send_csv_all_mod.job, "has_pending_pages", lambda _sid: False)
    monkeypatch.setattr(send_csv_all_mod.job, "get_last_product_count", lambda _sid: 1000)

    called = []
    monkeypatch.setattr(send_csv_all_mod, "send_csv", lambda **kw: called.append(kw))

    # Monday
    send_csv_all_mod.send_csv_all(today=date(2026, 12, 7))
    assert called == [
        {"site_name": "yoox_men", "force_flg": False, "reset_flg": True},
        {"site_name": "yoox_women", "force_flg": False, "reset_flg": True},
        {"site_name": "dsw", "force_flg": False, "reset_flg": True},
    ]


def test_send_csv_all_blocks_when_last_product_count_is_zero(monkeypatch):
    monkeypatch.setattr(
        send_csv_all_mod.job,
        "get_job_progress",
        lambda: [_site_row(36, "macys", page_progress=100.0, product_total=50)],
    )
    monkeypatch.setattr(send_csv_all_mod.job, "has_pending_pages", lambda _sid: False)
    monkeypatch.setattr(send_csv_all_mod.job, "get_last_product_count", lambda _sid: 0)

    called = []
    monkeypatch.setattr(send_csv_all_mod, "send_csv", lambda **kw: called.append(kw))

    send_csv_all_mod.send_csv_all(today=date(2026, 12, 2))
    assert called == []


def test_send_csv_all_blocks_below_80_percent(monkeypatch):
    monkeypatch.setattr(
        send_csv_all_mod.job,
        "get_job_progress",
        lambda: [
            _site_row(36, "macys", page_progress=100.0, product_total=799),
            _site_row(33, "kohls", page_progress=100.0, product_total=800),
        ],
    )
    monkeypatch.setattr(send_csv_all_mod.job, "has_pending_pages", lambda _sid: False)
    monkeypatch.setattr(send_csv_all_mod.job, "get_last_product_count", lambda _sid: 1000)

    called = []
    monkeypatch.setattr(send_csv_all_mod, "send_csv", lambda **kw: called.append(kw))

    send_csv_all_mod.send_csv_all(today=date(2026, 12, 2))
    assert called == [{"site_name": "kohls", "force_flg": False, "reset_flg": True}]


def test_send_csv_all_continues_after_single_site_exception(monkeypatch):
    monkeypatch.setattr(
        send_csv_all_mod.job,
        "get_job_progress",
        lambda: [
            _site_row(36, "macys", page_progress=100.0, product_total=1000),
            _site_row(33, "kohls", page_progress=100.0, product_total=1000),
        ],
    )
    monkeypatch.setattr(send_csv_all_mod.job, "has_pending_pages", lambda _sid: False)
    monkeypatch.setattr(send_csv_all_mod.job, "get_last_product_count", lambda _sid: 1000)

    called = []

    def fake_send_csv(**kw):
        if kw["site_name"] == "macys":
            raise RuntimeError("boom")
        called.append(kw)

    monkeypatch.setattr(send_csv_all_mod, "send_csv", fake_send_csv)

    send_csv_all_mod.send_csv_all(today=date(2026, 12, 2))
    assert called == [{"site_name": "kohls", "force_flg": False, "reset_flg": True}]


# ---------------------------------------------------------------------------
# 12-16: send_csv & send_csv_debug safety checks
# ---------------------------------------------------------------------------


def test_send_csv_blocks_zero_baseline_without_force_and_allows_with_force(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "TEMP_CSV_DIR", tmp_path)
    monkeypatch.setattr(send_csv_mod.utils, "get_site_id", lambda _name: 36)
    monkeypatch.setattr(send_csv_mod.job, "get_status", lambda _name: _site_row(36, "macys"))
    monkeypatch.setattr(send_csv_mod.job, "has_pending_pages", lambda _sid: False)
    monkeypatch.setattr(send_csv_mod.job, "get_last_product_count", lambda _sid: 0)
    create_log_mock = MagicMock(return_value=True)
    monkeypatch.setattr(send_csv_mod.job, "create_log", create_log_mock)
    reset_mock = MagicMock()
    monkeypatch.setattr(send_csv_mod.reset_site, "reset_site", reset_mock)
    slack = _mock_slack(monkeypatch)
    _mock_export(monkeypatch, rows=1000)

    # Without --force: alert sent, no file upload, no log, no reset
    send_csv_mod.send_csv("macys", force_flg=False, reset_flg=True)
    assert slack.send_message.called
    assert not slack.send_file.called
    assert not create_log_mock.called
    assert not reset_mock.called

    # With --force: proceeds end-to-end
    send_csv_mod.send_csv("macys", force_flg=True, reset_flg=True)
    assert slack.send_file.called
    assert create_log_mock.called
    assert reset_mock.called


def test_send_csv_aborts_if_exported_rows_zero(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "TEMP_CSV_DIR", tmp_path)
    monkeypatch.setattr(send_csv_mod.utils, "get_site_id", lambda _name: 36)
    monkeypatch.setattr(
        send_csv_mod.job, "get_status", lambda _name: _site_row(36, "macys", product_total=1000)
    )
    monkeypatch.setattr(send_csv_mod.job, "has_pending_pages", lambda _sid: False)
    monkeypatch.setattr(send_csv_mod.job, "get_last_product_count", lambda _sid: 1000)
    create_log_mock = MagicMock(return_value=True)
    monkeypatch.setattr(send_csv_mod.job, "create_log", create_log_mock)
    reset_mock = MagicMock()
    monkeypatch.setattr(send_csv_mod.reset_site, "reset_site", reset_mock)
    slack = _mock_slack(monkeypatch)
    _mock_export(monkeypatch, rows=0)

    send_csv_mod.send_csv("macys", force_flg=True, reset_flg=True)
    assert not slack.send_file.called
    assert not create_log_mock.called
    assert not reset_mock.called
    assert list(tmp_path.iterdir()) == []


def test_send_csv_aborts_if_exported_rows_below_80_percent(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "TEMP_CSV_DIR", tmp_path)
    monkeypatch.setattr(send_csv_mod.utils, "get_site_id", lambda _name: 36)
    monkeypatch.setattr(
        send_csv_mod.job, "get_status", lambda _name: _site_row(36, "macys", product_total=1000)
    )
    monkeypatch.setattr(send_csv_mod.job, "has_pending_pages", lambda _sid: False)
    monkeypatch.setattr(send_csv_mod.job, "get_last_product_count", lambda _sid: 1000)
    create_log_mock = MagicMock(return_value=True)
    monkeypatch.setattr(send_csv_mod.job, "create_log", create_log_mock)
    reset_mock = MagicMock()
    monkeypatch.setattr(send_csv_mod.reset_site, "reset_site", reset_mock)
    slack = _mock_slack(monkeypatch)
    _mock_export(monkeypatch, rows=799)

    send_csv_mod.send_csv("macys", force_flg=False, reset_flg=True)
    assert slack.send_message.called
    assert not slack.send_file.called
    assert not create_log_mock.called
    assert not reset_mock.called
    assert list(tmp_path.iterdir()) == []


def test_send_csv_skips_reset_if_backup_zip_corrupt_or_missing(monkeypatch, tmp_path):
    missing = tmp_path / "missing.zip"
    assert send_csv_mod._verify_backup_zip(str(missing)) is False

    empty = tmp_path / "empty.zip"
    empty.write_bytes(b"")
    assert send_csv_mod._verify_backup_zip(str(empty)) is False

    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip archive")
    assert send_csv_mod._verify_backup_zip(str(bad)) is False

    empty_archive = tmp_path / "empty_archive.zip"
    with zipfile.ZipFile(empty_archive, "w"):
        pass
    assert send_csv_mod._verify_backup_zip(str(empty_archive)) is False

    monkeypatch.setattr(settings, "TEMP_CSV_DIR", tmp_path)
    monkeypatch.setattr(send_csv_mod.utils, "get_site_id", lambda _name: 36)
    monkeypatch.setattr(send_csv_mod.job, "get_status", lambda _name: _site_row(36, "macys"))
    monkeypatch.setattr(send_csv_mod.job, "has_pending_pages", lambda _sid: False)
    monkeypatch.setattr(send_csv_mod.job, "get_last_product_count", lambda _sid: 1000)
    monkeypatch.setattr(send_csv_mod.job, "create_log", lambda _sid: True)
    monkeypatch.setattr(send_csv_mod, "_verify_backup_zip", lambda _path: False)
    reset_mock = MagicMock()
    monkeypatch.setattr(send_csv_mod.reset_site, "reset_site", reset_mock)
    slack = _mock_slack(monkeypatch)
    _mock_export(monkeypatch, rows=1000)

    send_csv_mod.send_csv("macys", force_flg=False, reset_flg=True)
    assert slack.send_file.called
    assert not reset_mock.called
    assert slack.send_message.called


def test_send_csv_debug_never_calls_create_log(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "TEMP_CSV_DIR", tmp_path)
    monkeypatch.setattr(send_csv_mod.utils, "get_site_id", lambda _name: 36)
    monkeypatch.setattr(send_csv_mod.job, "get_page_progress_by_id", lambda _sid: 100)
    monkeypatch.setattr(send_csv_mod.job, "get_status", lambda _name: _site_row(36, "macys"))
    monkeypatch.setattr(send_csv_mod.job, "get_last_product_count", lambda _sid: 1000)
    create_log_mock = MagicMock(return_value=True)
    monkeypatch.setattr(send_csv_mod.job, "create_log", create_log_mock)
    slack = _mock_slack(monkeypatch)
    _mock_export(monkeypatch, rows=1000)

    send_csv_mod.send_csv_debug("macys", force_flg=False, reset_flg=False, backup_flg=False)
    assert slack.send_file_debug.called
    assert not create_log_mock.called
