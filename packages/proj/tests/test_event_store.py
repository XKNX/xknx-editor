"""SQL round trips and transaction semantics of the undo history."""

from collections.abc import Iterator

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from xknxeditor.proj.core.event_store import EventStore, history_origin
from xknxeditor.proj.core.events import CreateArea, SetProjectName
from xknxeditor.proj.core.modified import stamp_project
from xknxeditor.proj.db import make_engine
from xknxeditor.proj.models import Base, Installation, Project, ProjectTimes


@pytest.fixture
def session() -> Iterator[Session]:
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def statements(session: Session) -> list[str]:
    statements: list[str] = []

    def record(
        connection: object, cursor: object, statement: str, *args: object
    ) -> None:
        statements.append(statement)

    event.listen(session.get_bind(), "before_cursor_execute", record)
    return statements


def test_stamp_updates_only_first_project_and_keeps_loaded_row_current(
    session: Session, statements: list[str]
) -> None:
    stamp_project(session, "empty")
    first = Project(id="Z", last_modified="old")
    second = Project(id="A", last_modified="other")
    session.add_all([first, second])
    session.flush()
    statements.clear()

    stamp_project(session, "new")
    assert first.last_modified == "new"
    assert second.last_modified == "other"
    assert len(statements) == 1
    assert statements[0].startswith("UPDATE project_times")


def test_the_first_stamp_of_a_new_project(session: Session) -> None:
    project = Project(id="P")
    session.add(project)
    session.commit()
    assert project.last_modified == ""

    stamp_project(session, "first")
    assert project.last_modified == "first"
    session.commit()
    stamp_project(session, "second")
    session.commit()
    assert project.last_modified == "second"
    session.delete(project)
    session.commit()
    assert session.query(ProjectTimes).all() == []


def test_an_edit_leaves_the_project_row_alone(
    session: Session, statements: list[str]
) -> None:
    # The row holds the product data of an import: writing it costs tens of megabytes.
    session.add_all([Project(id="P", last_modified="old"), Installation(id=1, index=0)])
    session.commit()
    store = EventStore(session)
    statements.clear()
    store.append(CreateArea(installation_id=1, address=1, name="A"))
    store.undo()
    store.redo()
    assert session.query(Project).one().last_modified != "old"
    assert not [sql for sql in statements if sql.startswith("UPDATE projects")]


def test_group_keeps_mcp_origin_even_when_last_edit_is_manual(session: Session) -> None:
    session.add(Project(id="P", name="Before"))
    session.commit()
    store = EventStore(session)
    token = history_origin.set("mcp")
    try:
        store.append(SetProjectName(project_id="P", name="First"))
    finally:
        history_origin.reset(token)
    store.append(SetProjectName(project_id="P", name="Second"))
    store.group_since(0)
    assert [step.origin for step in store.history()] == ["mcp"]


def test_append_and_group_do_not_reload_event_ids(
    session: Session, statements: list[str]
) -> None:
    session.add(Project(id="P", name="Before", last_modified="old"))
    session.commit()
    store = EventStore(session)

    statements.clear()
    store.append(SetProjectName(project_id="P", name="First"))
    reads = [sql for sql in statements if sql.startswith("SELECT")]
    assert len(reads) == 1 and "FROM projects" in reads[0]

    store.append(SetProjectName(project_id="P", name="Second"))
    statements.clear()
    store.group_since(0)
    reads = [sql for sql in statements if sql.startswith("SELECT")]
    assert len(reads) == 1 and "FROM events" in reads[0]
    assert store.cursor == store.history()[0].id
    assert store.undo()
    assert session.get_one(Project, "P").name == "Before"
    assert store.redo()
    assert session.get_one(Project, "P").name == "Second"


def test_append_only_discards_possible_redo_history(
    session: Session, statements: list[str]
) -> None:
    session.add(Project(id="P", name="Before"))
    session.commit()
    store = EventStore(session)
    store.append(SetProjectName(project_id="P", name="First"))
    statements.clear()
    store.append(SetProjectName(project_id="P", name="Second"))
    assert not any(sql.startswith("DELETE FROM events") for sql in statements)

    assert store.undo()
    assert store.undo()
    store = EventStore(session)  # Reopened before the menu has queried can_redo().
    store.append(SetProjectName(project_id="P", name="Replacement"))
    assert len(store.history()) == 1
    assert not store.redo()
    assert store.undo()
    assert session.get_one(Project, "P").name == "Before"


def test_append_after_undo_discards_redo_in_same_store(session: Session) -> None:
    session.add(Project(id="P", name="Before"))
    session.commit()
    store = EventStore(session)
    store.append(SetProjectName(project_id="P", name="First"))
    store.append(SetProjectName(project_id="P", name="Second"))
    assert store.undo()
    store.append(SetProjectName(project_id="P", name="Replacement"))

    assert not store.redo()
    assert [entry.data["name"] for entry in store.history()] == ["Replacement", "First"]


@pytest.mark.parametrize("group", [False, True])
def test_commit_failure_preserves_cursor_and_history(
    session: Session, group: bool
) -> None:
    session.add(Project(id="P", name="Before"))
    session.commit()
    store = EventStore(session)
    store.append(SetProjectName(project_id="P", name="First"))
    store.append(SetProjectName(project_id="P", name="Second"))
    if not group:
        assert store.undo()
    cursor = store.cursor
    redo_available = store.can_redo()
    history = store.history()
    project = session.get_one(Project, "P")
    before = (project.name, project.last_modified)

    def fail_commit(session: Session) -> None:
        assert store.cursor == cursor
        raise RuntimeError("commit failed")

    event.listen(session, "before_commit", fail_commit, once=True)
    with pytest.raises(RuntimeError, match="commit failed"):
        if group:
            store.group_since(0)
        else:
            store.append(SetProjectName(project_id="P", name="Replacement"))

    assert store.cursor == cursor
    assert store.history() == history
    assert store.can_redo() == redo_available
    assert (project.name, project.last_modified) == before
    if group:
        store.group_since(0)
        assert store.undo()
        assert project.name == "Before"
    assert store.redo()
    assert project.name == "Second"


def test_redo_availability_between_edits(
    session: Session, statements: list[str]
) -> None:
    session.add(Project(id="P", name="Before"))
    session.commit()
    store = EventStore(session)
    store.append(SetProjectName(project_id="P", name="First"))
    store.append(SetProjectName(project_id="P", name="Second"))
    assert store.undo()
    store = EventStore(session)  # Reopened with a redo branch.
    assert store.can_redo()
    statements.clear()
    for _ in range(60):
        assert store.can_redo()
    assert len(statements) == 0

    branch = store.redo_branch()
    store.restore_redo([])
    assert not store.can_redo()
    store.restore_redo(branch)
    assert store.can_redo()
    assert store.redo()
    assert not store.can_redo()
    assert store.undo()
    assert store.can_redo()
    store.append(SetProjectName(project_id="P", name="Replacement"))
    assert not store.can_redo()


@pytest.mark.parametrize("failure", ["undo_lookup", "undo_commit", "redo_commit"])
def test_failed_history_move_can_be_retried(session: Session, failure: str) -> None:
    session.add(Project(id="P", name="Before"))
    session.commit()
    store = EventStore(session)
    store.append(SetProjectName(project_id="P", name="After"))
    redo = failure == "redo_commit"
    if redo:
        assert store.undo()
    move = store.redo if redo else store.undo
    cursor = store.cursor
    history = store.history()
    assert store.can_redo() == redo

    def fail_lookup(
        connection: object, cursor: object, statement: str, *args: object
    ) -> None:
        if "events.id <" in statement:
            raise RuntimeError("lookup failed")

    def fail_commit(session: Session) -> None:
        raise RuntimeError("commit failed")

    if failure == "undo_lookup":
        event.listen(session.get_bind(), "before_cursor_execute", fail_lookup)
    else:
        event.listen(session, "before_commit", fail_commit, once=True)
    with pytest.raises(RuntimeError, match="failed"):
        move()
    if failure == "undo_lookup":
        event.remove(session.get_bind(), "before_cursor_execute", fail_lookup)

    assert not session.in_transaction()
    assert store.cursor == cursor
    assert store.can_redo() == redo
    assert store.history() == history
    assert session.get_one(Project, "P").name == ("Before" if redo else "After")
    assert move()
    assert session.get_one(Project, "P").name == ("After" if redo else "Before")
    assert store.can_redo() != redo


@pytest.mark.parametrize("written", [True, False])
def test_what_waits_for_a_commit_stays_when_a_try_is_taken_back(
    session: Session, written: bool
) -> None:
    project = Project(id="P", name="Before")
    session.add(project)
    session.commit()
    store = EventStore(session)
    project.name = "After"
    if written:
        session.flush()
    with store.taken_back():
        project.name = "Tried"
        session.flush()
    assert project.name == "After"
    session.commit()
    assert project.name == "After"


def test_a_try_inside_a_trial_leaves_the_trial_running(session: Session) -> None:
    session.add(Project(id="P", name="Before"))
    session.commit()
    store = EventStore(session)
    with store.trial():
        store.append(SetProjectName(project_id="P", name="Trial"))
        with store.taken_back():
            session.get_one(Project, "P").name = "Tried"
            session.flush()
        assert session.get_one(Project, "P").name == "Trial"
    assert session.get_one(Project, "P").name == "Before"
    assert store.history() == []


def test_history_steps(session: Session) -> None:
    session.add(Project(id="P", name="Before"))
    session.commit()
    store = EventStore(session)
    changes: list[int] = []
    store.on_history_change = lambda: changes.append(store.history_steps)
    assert store.history_steps == 0
    store.append(SetProjectName(project_id="P", name="After"))
    assert store.history_steps == 1
    store.undo()
    assert store.history_steps == 2
    store.redo()
    assert store.history_steps == 3
    store.jump_to(0)
    assert store.history_steps == 4
    with store.trial():
        store.append(SetProjectName(project_id="P", name="Trial"))
        assert store.history_steps == 4
    assert store.history_steps == 4
    assert changes == [1, 2, 3, 4]
