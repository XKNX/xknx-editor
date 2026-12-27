from xknxeditor.app.plugins.project.service_mixins.griesser import griesser_refs


def device(proj, node_id):
    found = proj.find_device_by_node_id(node_id)
    assert found is not None
    return found


def value(proj, node_id, name):
    current = device(proj, node_id)
    return current.get_param_value(griesser_refs(current)[name])


def set_value(proj, node_id, name, text):
    current = device(proj, node_id)
    ref = griesser_refs(current)[name]
    proj.set_param(current, ref, text)
