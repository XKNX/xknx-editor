from xknxeditor.app.plugins.recover.service import RecoverEntry
from xknxeditor.recover import RecoveredDevice, RecoveredParameters


def _recovered(device, *, values=None, entries=None):
    return RecoveredDevice(
        address="1.1.50",
        application_id=device.app.id,
        device_address=0x1132,
        group_addresses=[],
        links=[],
        group_objects={},
        parameters=RecoveredParameters(values=values or {}, unknown=[]),
        addin_data=entries or {},
    )


def _entry(project, device, recovered):
    product = next(
        p for p in project._catalog.get_products() if p.application_id == device.app.id
    )
    return RecoverEntry(
        address=recovered.address,
        mask_version=0x07B0,
        application=device.app,
        product_ref_id=product.product_ref_id,
        hardware2program_ref_id=product.hardware2program_ref_id,
        recovered=recovered,
    )
