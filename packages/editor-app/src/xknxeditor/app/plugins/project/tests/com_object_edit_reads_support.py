from __future__ import annotations

import threading

from xknxeditor.app.plugins.project.service import ProjectService


def _wait_for_product_data(proj: ProjectService) -> None:
    """Let the background sync of the product data end and store what it read. A clearing edit asks
    for a sync: that takes two statements, but none while the sync of an earlier edit runs."""
    while proj._product_running or proj._product_results or proj._product_again:
        for thread in threading.enumerate():
            if thread.name == "product-data":
                thread.join()
        proj.take_product_data()
