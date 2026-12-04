from datetime import datetime
from decimal import Decimal

import pytest
import sqlalchemy as sa
from sqlalchemy import create_engine
from sqlalchemy.dialects import mysql
from sqlalchemy.pool import StaticPool

from voracity2.commands import reset_site as reset_site_mod
from voracity2.lib import job
from voracity2.models import database as db_mod
from voracity2.models.category import Category
from voracity2.models.database import Base
from voracity2.models.item import Item, ItemBackup
from voracity2.models.page_ import Page_


@pytest.fixture()
def memory_db(monkeypatch):
    """Isolated SQLite in-memory database with full ORM tables."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    monkeypatch.setattr(job, "engine", engine)
    monkeypatch.setattr(db_mod, "engine", engine)
    yield engine
    engine.dispose()


def _make_item(site_id: int, idx: int) -> Item:
    now = datetime(2026, 12, 4, 10, 0, 0)
    return Item(
        site_id=site_id,
        page_id=idx,
        url=f"https://example.com/item/{site_id}/{idx}",
        name=f"Item {idx}",
        brand="BrandX",
        product_code=f"PC{idx}",
        product_code2=f"PC2_{idx}",
        sku=f"SKU_{site_id}_{idx}",
        color="Black",
        gender="Women",
        category1="Cat1",
        category2="Cat2",
        category3="Cat3",
        category4="Cat4",
        category5="",
        category6="",
        category7="",
        category8="",
        category9="",
        category10="",
        price=Decimal("100.00"),
        sale_price=Decimal("80.00"),
        currency="USD",
        size="S M L",
        image1="https://img/1.jpg",
        image2="",
        image3="",
        image4="",
        image5="",
        image6="",
        image7="",
        image8="",
        image9="",
        image10="",
        created_at=now,
        updated_at=now,
        status=2,
        key=f"KEY_{site_id}_{idx}",
        updated_by="test-host",
        result_text="OK",
    )


def _make_backup_item(backup_id: int, site_id: int, key: str) -> ItemBackup:
    now = datetime(2026, 11, 20, 10, 0, 0)
    return ItemBackup(
        id=backup_id,
        site_id=site_id,
        page_id=backup_id,
        url=f"https://example.com/old/{site_id}/{backup_id}",
        name=f"Old Item {backup_id}",
        brand="OldBrand",
        product_code=f"OLD{backup_id}",
        product_code2=f"OLD2_{backup_id}",
        sku=f"OLDSKU_{site_id}_{backup_id}",
        color="White",
        gender="Women",
        category1="Cat1",
        category2="",
        category3="",
        category4="",
        category5="",
        category6="",
        category7="",
        category8="",
        category9="",
        category10="",
        price=Decimal("50.00"),
        sale_price=Decimal("40.00"),
        currency="USD",
        size="M",
        image1="https://img/old.jpg",
        image2="",
        image3="",
        image4="",
        image5="",
        image6="",
        image7="",
        image8="",
        image9="",
        image10="",
        created_at=now,
        updated_at=now,
        status=2,
        key=key,
        updated_by="old-host",
        result_text="OK",
    )


def test_delete_products_batches_backup_and_delete(memory_db):
    with job.get_db_session() as sess:
        for i in range(1, 26):
            sess.add(_make_item(32, i))
        for i in range(1, 6):
            sess.add(_make_item(31, i))
        for i in range(1, 11):
            sess.add(_make_backup_item(1000 + i, 32, f"OLD_KEY_32_{i}"))
        for i in range(1, 4):
            sess.add(_make_backup_item(2000 + i, 31, f"OLD_KEY_31_{i}"))
        sess.commit()

    reset_site_mod.delete_products(32, batch_size=7)

    with job.get_db_session() as sess:
        items_32 = sess.query(Item).filter(Item.site_id == 32).all()
        items_31 = sess.query(Item).filter(Item.site_id == 31).all()
        backups_32 = sess.query(ItemBackup).filter(ItemBackup.site_id == 32).all()
        backups_31 = sess.query(ItemBackup).filter(ItemBackup.site_id == 31).all()

    assert len(items_32) == 0
    assert len(items_31) == 5
    assert len(backups_32) == 25
    assert {b.key for b in backups_32} == {f"KEY_32_{i}" for i in range(1, 26)}
    assert len(backups_31) == 3
    assert {b.key for b in backups_31} == {f"OLD_KEY_31_{i}" for i in range(1, 4)}


def test_delete_products_preserves_existing_backup_when_no_products(memory_db):
    with job.get_db_session() as sess:
        for i in range(1, 5):
            sess.add(_make_backup_item(3000 + i, 32, f"KEEP_KEY_{i}"))
        sess.commit()

    reset_site_mod.delete_products(32, batch_size=2)

    with job.get_db_session() as sess:
        backups_32 = sess.query(ItemBackup).filter(ItemBackup.site_id == 32).all()

    assert len(backups_32) == 4
    assert {b.key for b in backups_32} == {f"KEEP_KEY_{i}" for i in range(1, 5)}


def test_delete_pages_removes_site_and_plus_900_in_batches(memory_db):
    with job.get_db_session() as sess:
        for i in range(1, 8):
            sess.add(
                Page_(
                    site_id=32,
                    category_id=1,
                    category_url="https://example.com/cat",
                    status=2,
                    url=f"https://example.com/p/{i}",
                    sku=f"S{i}",
                    updated_by="test",
                    result_text="OK",
                )
            )
        for i in range(1, 6):
            sess.add(
                Page_(
                    site_id=932,
                    category_id=1,
                    category_url="https://example.com/cat",
                    status=2,
                    url=f"https://example.com/list/{i}",
                    sku=f"L{i}",
                    updated_by="test",
                    result_text="OK",
                )
            )
        for i in range(1, 4):
            sess.add(
                Page_(
                    site_id=31,
                    category_id=2,
                    category_url="https://example.com/cat31",
                    status=2,
                    url=f"https://example.com/p31/{i}",
                    sku=f"P31_{i}",
                    updated_by="test",
                    result_text="OK",
                )
            )
        sess.commit()

    reset_site_mod.delete_pages(32, batch_size=3)

    with job.get_db_session() as sess:
        assert sess.query(Page_).filter(Page_.site_id == 32).count() == 0
        assert sess.query(Page_).filter(Page_.site_id == 932).count() == 0
        assert sess.query(Page_).filter(Page_.site_id == 31).count() == 3


def test_reset_category_preserves_status_99(memory_db):
    with job.get_db_session() as sess:
        for idx, st in enumerate((0, 1, 2, 99), start=1):
            sess.add(
                Category(
                    site_id=32,
                    status=st,
                    url=f"https://example.com/c32/{idx}",
                    group_url="https://example.com/g32",
                    updated_by="test",
                )
            )
        sess.add(
            Category(
                site_id=31,
                status=2,
                url="https://example.com/c31/1",
                group_url="https://example.com/g31",
                updated_by="test",
            )
        )
        sess.commit()

    reset_site_mod.reset_category(32)

    with job.get_db_session() as sess:
        cats_32 = sess.query(Category).filter(Category.site_id == 32).order_by(Category.id).all()
        cat_31 = sess.query(Category).filter(Category.site_id == 31).one()

    assert [c.status for c in cats_32] == [0, 0, 0, 99]
    assert cat_31.status == 2


def test_reset_site_runs_in_safe_order(monkeypatch):
    order = []
    monkeypatch.setattr(
        reset_site_mod.utils,
        "get_site_id",
        lambda name: 32 if name == "yoox_women" else None,
    )
    monkeypatch.setattr(reset_site_mod, "delete_products", lambda sid: order.append(("delete_products", sid)))
    monkeypatch.setattr(reset_site_mod, "delete_pages", lambda sid: order.append(("delete_pages", sid)))
    monkeypatch.setattr(reset_site_mod, "reset_category", lambda sid: order.append(("reset_category", sid)))

    assert reset_site_mod.reset_site("unknown") is False
    assert order == []

    assert reset_site_mod.reset_site("yoox_women") is True
    assert order == [
        ("delete_products", 32),
        ("delete_pages", 32),
        ("reset_category", 32),
    ]


def test_mysql_dialect_quotes_reserved_key_column():
    stmt = reset_site_mod._build_backup_insert_stmt(32, 1, 100)
    compiled = str(stmt.compile(dialect=mysql.dialect()))
    assert "`key`" in compiled
    assert "INSERT INTO products_new_backup" in compiled
    assert "FROM products_new" in compiled

