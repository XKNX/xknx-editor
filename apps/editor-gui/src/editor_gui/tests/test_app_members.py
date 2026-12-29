def test_app_members_have_one_owner() -> None:
    """A second definition would silently shadow a method in another mixin."""
    from editor_gui.classic import KnxGuiApp

    owners: dict[str, type] = {}
    for cls in KnxGuiApp.__mro__:
        if cls is object:
            continue
        for name in vars(cls):
            if name.startswith("__") and name != "__init__":
                continue
            assert name not in owners, (name, owners.get(name), cls)
            owners[name] = cls
