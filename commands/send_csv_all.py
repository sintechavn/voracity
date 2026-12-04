from datetime import date

import click

from voracity2 import settings
from voracity2.commands.send_csv import send_csv
from voracity2.lib import job

logger = settings.logger

PROGRESS_THRESHOLD = 100
COUNT_RATIO_THRESHOLD = 0.8
MONDAY_ONLY_SITES = frozenset({"dsw", "yoox_men", "yoox_women"})


def send_csv_all(today: date | None = None) -> None:
    """
    Check every site; for each site whose page_progress has reached 100%
    with 0 pending/running pages AND whose product_total is at least 80%
    of a valid (> 0) last crawl_logs product_total, send the CSV and reset
    the site (send_csv --reset).
    Sites in MONDAY_ONLY_SITES are only exported on Mondays (weekday() == 0).
    """
    current_date = today or date.today()
    is_monday = current_date.weekday() == 0

    for site in job.get_job_progress():
        site_id = site["site_id"]
        site_name = site["site_name"]

        try:
            if site_id >= 900:
                logger.info(f"Skipping site {site_name} with ID {site_id} (reserved for future use)")
                continue

            if site_name in MONDAY_ONLY_SITES and not is_monday:
                logger.info(
                    f"{site_name}({site_id}): Monday-only site "
                    f"(today={current_date.isoformat()}, weekday={current_date.weekday()}), skip"
                )
                continue

            page_total = int(site.get("page_total") or 0)
            page_progress = float(site.get("page_progress") or 0)
            page_pending = int(site.get("page_pending") or 0)
            page_running = int(site.get("page_running") or 0)
            if (
                page_total <= 0
                or page_progress < PROGRESS_THRESHOLD
                or page_pending > 0
                or page_running > 0
            ):
                logger.info(
                    f"{site_name}({site_id}): not 100% complete "
                    f"(progress={page_progress}%, pending={page_pending}, running={page_running}, total={page_total}), skip"
                )
                continue

            if job.has_pending_pages(site_id):
                logger.info(f"{site_name}({site_id}): still has pending/running pages in pages_new, skip")
                continue

            product_total = int(site.get("product_total") or 0)
            if product_total <= 0:
                logger.info(f"{site_name}({site_id}): product_total is 0, skip")
                continue

            last_product_count = job.get_last_product_count(site_id)
            if last_product_count <= 0:
                logger.warning(
                    f"{site_name}({site_id}): no valid last crawl_logs (product_total > 0), "
                    f"skip auto send (current={product_total:,})"
                )
                continue

            if product_total < last_product_count * COUNT_RATIO_THRESHOLD:
                logger.warning(
                    f"{site_name}({site_id}): product_total {product_total:,} < "
                    f"{COUNT_RATIO_THRESHOLD:.0%} of last crawl {last_product_count:,}, skip"
                )
                continue

            logger.info(
                f"{site_name}({site_id}): page_progress {page_progress}% >= {PROGRESS_THRESHOLD}%, "
                f"product_total {product_total:,} (last {last_product_count:,}), send csv with reset"
            )
            send_csv(site_name=site_name, force_flg=False, reset_flg=True)
        except Exception as e:
            logger.error(f"{site_name}({site_id}): unexpected error in send_csv_all: {e}")


@click.command()
def send_csv_all_command() -> None:
    """
    Send CSV (with reset) for every site at 100% completion (0 pending/running)
    and product count >= 80% of a valid (> 0) last crawl_logs count.
    dsw, yoox_men, and yoox_women are only exported on Mondays.
    """
    send_csv_all()
