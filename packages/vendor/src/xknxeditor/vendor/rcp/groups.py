"""Synchronize external action addresses with their owning project."""

from collections.abc import Mapping

from xknxeditor.vendor.powertool.nrbf import Reference

from .blob import RcpError
from .compile_model import ProjectView
from .mutation import invalidate, refresh_caches
from .project import Project


def update_groups(
    data: bytes | Project,
    changes: Mapping[int, tuple[int, str] | None],
    *,
    other: bool = False,
) -> bytes:
    """Rename, renumber or delete external actions, preserving surviving identities.

    Keys are previous numeric addresses. A value supplies the new number and name;
    None removes its associations at both endpoints. Internal actions stay unchanged.
    With ``other`` a new number is another group address, which does not take over the id the
    old one has in its project.
    Pass a freshly opened project to validate its profile and edit the same graph.
    """
    project = Project(data) if isinstance(data, bytes) else data
    view = ProjectView(project)
    graph = view.graph
    owner = graph.record(view.member(project.root, "project", "persObject"))
    actions = view.actions()
    remaining: list[Reference] = []
    changed = False
    for action in actions:
        number = view.number(action, "groupAddress")
        if view.member(action, "internalAddress") or number not in changes:
            remaining.append(graph.reference(action))
            continue
        target = changes[number]
        if target is not None:
            address, name = target
            if not 1 <= address < 0xF800 or "\0" in name:
                raise RcpError("Invalid external group address or name")
            if number != address or view.text(action, "name") != name:
                graph.set(action, "groupAddress", address)
                graph.set(action, "name", name)
                if other:
                    graph.set(action, "externalGroupAddressID", None)
                graph.set(action, "isDirty", True)
                changed = True
            remaining.append(graph.reference(action))
            continue
        for association in view.collection(action, "associations"):
            obj = graph.record(view.member(association, "communicationObject"))
            graph.replace_items(
                graph.record(view.member(obj, "associations")),
                (
                    graph.reference(item)
                    for item in view.collection(obj, "associations")
                    if item is not association
                ),
            )
            graph.set(obj, "isDirty", True)
        room = view.member(action, "room")
        if room is not None and view.member(room, "actions") is not None:
            graph.replace_items(
                graph.record(view.member(room, "actions")),
                (
                    graph.reference(item)
                    for item in view.collection(room, "actions")
                    if item is not action
                ),
            )
        graph.replace_items(graph.record(view.member(action, "associations")), ())
        changed = True
    if changed:
        if len(remaining) != len(actions) and view.member(owner, "actions") is not None:
            surviving = {r.id for r in remaining}
            graph.replace_items(
                graph.record(view.member(owner, "actions")),
                (
                    graph.reference(a)
                    for a in view.collection(owner, "actions")
                    if graph.reference(a).id in surviving
                ),
            )
        refresh_caches(view)
        invalidate(view)
    return project.save(changed=changed)
