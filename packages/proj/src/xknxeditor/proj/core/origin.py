"""Reading and storing which state a project's history starts from (see :class:`ProjectOrigin`)."""

from sqlalchemy import inspect
from sqlalchemy.orm import Session

from xknxeditor.proj.models import Base, ProjectOrigin

_TABLE = Base.metadata.tables[ProjectOrigin.__tablename__]


def read_origin(session: Session, project_id: str) -> str:
    """The stored origin of the project, empty without one."""
    # The table is only there once an origin was stored.
    if not inspect(session.connection()).has_table(_TABLE.name):
        return ""
    row = session.get(ProjectOrigin, project_id)
    return row.origin if row is not None else ""


def store_origin(session: Session, project_id: str, origin: str) -> None:
    """Add the origin of a project that has none yet; the caller commits."""
    _TABLE.create(session.connection(), checkfirst=True)
    session.add(ProjectOrigin(project_id=project_id, origin=origin))
