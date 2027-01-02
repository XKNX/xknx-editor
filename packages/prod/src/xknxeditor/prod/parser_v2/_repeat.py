from __future__ import annotations

from xknxeditor.namespaces.intermediate import Repeat


def count_parameter(elem: Repeat) -> str | None:
    """The parameter the number of passes of ``elem`` depends on; ``None`` with a fixed
    ``Count``, where a ``ParameterRefId`` has no effect."""
    return (elem.parameter_ref_id or None) if elem.count == 0 else None
