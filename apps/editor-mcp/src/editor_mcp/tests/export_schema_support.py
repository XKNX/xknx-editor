from typing import Any


def _export_offline(export: Any, *args: Any, **kwargs: Any) -> Any:
    return export(*args, **{**kwargs, "fetch_master": False})
