"""Refresh instance indexes and discard obsolete image and wrapper caches."""

from xknxeditor.vendor.powertool.nrbf import Record

from .compile_model import ProjectView


def refresh_caches(view: ProjectView) -> None:
    project = view.graph.record(view.member(view.project.root, "project", "persObject"))
    factory = view.graph.record(view.member(project, "database", "factory"))
    records: dict[str, list[Record]] = {
        key: []
        for key in (
            "devices",
            "channels",
            "applications",
            "parameters",
            "prjObjects",
            "associations",
        )
    }
    for device in view.devices():
        records["devices"].append(device)
        records["parameters"].extend(view.tree(device, "prjParameters"))
        for channel in view.tree(device, "prjChannels"):
            records["channels"].append(channel)
            application = view.graph.record(view.member(channel, "prjApplication"))
            records["applications"].append(application)
            records["parameters"].extend(view.tree(application, "prjParameters"))
            for obj in view.collection(application, "communicationObjects"):
                records["prjObjects"].append(obj)
                records["associations"].extend(view.collection(obj, "associations"))
    records["actions"] = list(view.actions())
    for name, items in records.items():
        view.graph.set(
            factory,
            name,
            view.graph.table(
                (item.members["itemID"], view.graph.reference(item)) for item in items
            ),
        )


def invalidate(view: ProjectView) -> None:
    for device in view.devices():
        view.graph.set(device, "applicationProgrammed", False)
        view.graph.set(device, "projectedImage", None)
        view.graph.set(device, "loadedImage", None)
        view.graph.set(device, "isDirty", True)
    project = view.graph.record(view.member(view.project.root, "project", "persObject"))
    view.graph.set(project, "isDirty", True)
    database = view.graph.record(view.member(project, "database"))
    view.graph.set(database, "changedSinceLastSave", True)
    wrapper = view.graph.record(view.member(view.project.root, "project"))
    # A project saved with a database path keeps no wrapper database.
    if view.graph.resolve(wrapper.members.get("database")) is None:
        return
    object_factory = view.graph.record(
        view.member(wrapper, "database", "objectFactory")
    )
    view.graph.set(
        object_factory,
        "objects",
        view.graph.table(((project.members["itemID"], view.graph.reference(wrapper)),)),
    )
    view.graph.set(object_factory, "collections", view.graph.table())
