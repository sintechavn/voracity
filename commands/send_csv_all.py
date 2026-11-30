import click

from voracity2 import settings
from voracity2.commands.send_csv import send_csv
from voracity2.lib import job

logger = settings.logger

PROGRESS_THRESHOLD = 98
COUNT_RATIO_THRESHOLD = 0.8


def send_csv_all() -> None:
    """
    Check every site; for each site whose page_progress has reached
    PROGRESS_THRESHOLD (%) AND whose product_total is more than
    COUNT_RATIO_THRESHOLD of the last crawl_logs product_total,
    send the CSV and reset the site (send_csv --reset).
    """
    for site in job.get_job_progress():
        site_id = site["site_id"]
        site_name = site["site_name"]

        if site_id >= 900:
            logger.info(f"Skipping site {site_name} with ID {site_id} (reserved for future use)")
            continue

        page_progress = float(site.get("page_progress") or 0)
        if page_progress < PROGRESS_THRESHOLD:
            logger.info(f"{site_name}({site_id}): page_progress {page_progress}% < {PROGRESS_THRESHOLD}%, skip")
            continue

        product_total = int(site.get("product_total") or 0)
        last_product_count = job.get_last_product_count(site_id)
        if not product_total > last_product_count * COUNT_RATIO_THRESHOLD:
            logger.info(
                f"{site_name}({site_id}): product_total {product_total:,} is not more than "
                f"{COUNT_RATIO_THRESHOLD:.0%} of last crawl {last_product_count:,}, skip"
            )
            continue

        logger.info(
            f"{site_name}({site_id}): page_progress {page_progress}% >= {PROGRESS_THRESHOLD}%, "
            f"product_total {product_total:,} (last {last_product_count:,}), send csv with reset"
        )
        send_csv(site_name=site_name, force_flg=False, reset_flg=True)


@click.command()
def send_csv_all_command() -> None:
    """
    Send CSV (with reset) for every site whose page_progress is 98% or more
    and whose product count is more than 80% of the last crawl_logs count.
    """
    send_csv_all()
