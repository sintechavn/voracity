from logging import getLogger

import click
import sqlalchemy as sa

from voracity2.lib import job, utils
from voracity2.models.category import Category
from voracity2.models.item import Item, ItemBackup
from voracity2.models.page_ import Page_

logger = getLogger(__name__)

BATCH_SIZE = 10_000

BACKUP_COLUMNS = (
    "id",
    "site_id",
    "page_id",
    "url",
    "name",
    "brand",
    "product_code",
    "product_code2",
    "sku",
    "color",
    "gender",
    "category1",
    "category2",
    "category3",
    "category4",
    "category5",
    "category6",
    "category7",
    "category8",
    "category9",
    "category10",
    "price",
    "sale_price",
    "currency",
    "size",
    "image1",
    "image2",
    "image3",
    "image4",
    "image5",
    "image6",
    "image7",
    "image8",
    "image9",
    "image10",
    "created_at",
    "updated_at",
    "status",
    "key",
    "updated_by",
    "result_text",
)


def _batched_delete_by_site(
    session,
    model_class,
    site_id: int,
    batch_size: int = BATCH_SIZE,
) -> int:
    """Delete rows for site_id in PK-bounded chunks to avoid long MySQL locks."""
    total_deleted = 0
    last_id = 0
    table_name = model_class.__tablename__

    while True:
        ids = (
            session.execute(
                sa.select(model_class.id)
                .where(model_class.site_id == site_id, model_class.id > last_id)
                .order_by(model_class.id)
                .limit(batch_size)
            )
            .scalars()
            .all()
        )
        if not ids:
            break

        min_id, max_id = ids[0], ids[-1]
        last_id = max_id

        res = session.execute(
            sa.delete(model_class).where(
                model_class.site_id == site_id,
                model_class.id >= min_id,
                model_class.id <= max_id,
            )
        )
        session.commit()
        deleted = res.rowcount or 0
        total_deleted += deleted
        logger.info(
            f"Deleted batch ({deleted} rows, total={total_deleted}) from {table_name} "
            f"for site_id={site_id} (id {min_id}..{max_id})"
        )

    return total_deleted


def _build_backup_insert_stmt(site_id: int, min_id: int, max_id: int):
    """Build Core INSERT ... SELECT statement for backing up a PK range."""
    select_stmt = sa.select(*[Item.__table__.c[col] for col in BACKUP_COLUMNS]).where(
        Item.site_id == site_id,
        Item.id >= min_id,
        Item.id <= max_id,
    )
    return sa.insert(ItemBackup.__table__).from_select(BACKUP_COLUMNS, select_stmt)


def _batched_backup_products(
    session,
    site_id: int,
    batch_size: int = BATCH_SIZE,
) -> int:
    """Copy products_new rows to products_new_backup server-side in PK-bounded batches."""
    total_backed_up = 0
    last_id = 0

    while True:
        ids = (
            session.execute(
                sa.select(Item.id)
                .where(Item.site_id == site_id, Item.id > last_id)
                .order_by(Item.id)
                .limit(batch_size)
            )
            .scalars()
            .all()
        )
        if not ids:
            break

        min_id, max_id = ids[0], ids[-1]
        last_id = max_id

        stmt = _build_backup_insert_stmt(site_id, min_id, max_id)
        res = session.execute(stmt)
        session.commit()
        inserted = res.rowcount if res.rowcount is not None and res.rowcount >= 0 else len(ids)
        total_backed_up += inserted
        logger.info(
            f"Backed up batch ({inserted} rows, total={total_backed_up}) to products_new_backup "
            f"for site_id={site_id} (id {min_id}..{max_id})"
        )

    return total_backed_up


def reset_category(site_id: int) -> None:
    with job.get_db_session() as session:
        try:
            res = session.execute(
                sa.update(Category)
                .where(Category.site_id == site_id, Category.status != 99)
                .values(status=0)
            )
            session.commit()
            logger.info(
                f"Reset {res.rowcount or 0} categories to status=0 for site_id={site_id}"
            )
        except Exception:
            session.rollback()
            raise


def delete_pages(site_id: int, batch_size: int = BATCH_SIZE) -> None:
    with job.get_db_session() as session:
        try:
            deleted_main = _batched_delete_by_site(session, Page_, site_id, batch_size)
            deleted_list = _batched_delete_by_site(session, Page_, site_id + 900, batch_size)
            logger.info(
                f"Deleted pages_new for site_id={site_id}: main={deleted_main}, list={deleted_list}"
            )
        except Exception:
            session.rollback()
            raise


def delete_products(site_id: int, batch_size: int = BATCH_SIZE) -> None:
    with job.get_db_session() as session:
        try:
            has_products = session.execute(
                sa.select(Item.id).where(Item.site_id == site_id).limit(1)
            ).first()

            if not has_products:
                logger.info(
                    f"No products found to backup for site_id={site_id}, preserving existing backup"
                )
                return

            deleted_backup = _batched_delete_by_site(session, ItemBackup, site_id, batch_size)
            logger.info(
                f"Cleared {deleted_backup} previous backup rows in products_new_backup for site_id={site_id}"
            )

            backup_count = _batched_backup_products(session, site_id, batch_size)
            logger.info(
                f"Backed up {backup_count} products to products_new_backup for site_id={site_id}"
            )

            deleted_count = _batched_delete_by_site(session, Item, site_id, batch_size)
            logger.info(
                f"Deleted {deleted_count} products from products_new for site_id={site_id}"
            )
        except Exception:
            session.rollback()
            raise


def reset_site(site_name: str) -> bool:
    site_id = utils.get_site_id(site_name)
    if not site_id:
        logger.error("Invalid site")
        return False

    logger.info(f"start cleanup: {site_id}:{site_name}")
    delete_products(site_id)
    delete_pages(site_id)
    reset_category(site_id)
    logger.info(f"cleanup done: {site_id}:{site_name}")

    return True


@click.command()
@click.argument("site_name")
def reset_site_command(site_name: str) -> None:
    """
    Command to reset site information.
    """

    reset_site(site_name)
