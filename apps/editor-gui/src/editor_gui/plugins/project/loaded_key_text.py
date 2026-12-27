"""What a question before deleting devices says about the KNX Secure keys that go with them."""

from __future__ import annotations

from collections.abc import Collection, Iterable

from xknxeditor.app.plugins.project.messages import S


def loaded_key_text(node_ids: Iterable[int], loaded: Collection[int]) -> str:
    """How many of the devices ``node_ids`` hold a key of the project (``loaded``: all that do,
    ``ProjectService.loaded_key_ids``) and what deleting them means; "" when none does."""
    count = len(set(node_ids).intersection(loaded))
    return S.DELETE_LOADED_KEYS(count).format(count=count) if count else ""
