"""KNX IP Secure configuration written to the KNXnet/IP Parameter Object (object type 11)."""

from __future__ import annotations

import base64
import importlib
from types import SimpleNamespace
from typing import Any, cast

import pytest

from xknxeditor.download.ip_secure import (
    EMPTY_PASSWORD_HASH,
    IpSecureConfig,
    device_authentication_code,
    ip_secure_controls,
    password_hash,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp

_BACKBONE = bytes(range(16))


def test_derivations_match_the_standard() -> None:
    # The hash of the empty password is the well-known value of 3/8/9 2.3.1.4.3.
    assert password_hash("") == EMPTY_PASSWORD_HASH
    assert len(device_authentication_code("secret")) == 16
    # The two salts differ, so the same passphrase gives different results.
    assert password_hash("abc") != device_authentication_code("abc")


def test_derivations_match_the_hashes_ets_stores() -> None:
    # A project stores these hashes base64-encoded next to the passphrases (xknxproject's public
    # "xknx_test_project"): the same derivations.
    assert device_authentication_code("authcode") == base64.b64decode(
        "2W7vedSbsgBROAkSj5XhEg=="
    )
    assert password_hash("test1234") == base64.b64decode("hVH0H6qL7jwBo8nJHdnx7g==")


def _writes(controls: list[object], start: int = 1) -> dict[int, tuple[int, bytes]]:
    return {
        c.prop_id: (c.count, c.inline_data or b"")
        for c in controls
        if isinstance(c, LdCtrlWriteProp) and c.start_element == start
    }


def test_backbone_key_and_latencies() -> None:
    writes = _writes(ip_secure_controls(IpSecureConfig(backbone_key=_BACKBONE)))
    assert writes[91] == (1, _BACKBONE)
    assert writes[95] == (1, (2000).to_bytes(2, "big"))
    assert writes[96] == (1, bytes([0x1A]))
    assert 92 not in writes and 93 not in writes


def test_password_hashes_and_tunnelling_users() -> None:
    config = IpSecureConfig(
        device_authentication_passphrase="dev",
        user_passwords={1: "mgmt", 3: "user3"},
        tunnelling_users=[(3, 2), (1, 0)],  # user 1 (management) is dropped
    )
    controls = ip_secure_controls(config)
    writes = _writes(controls)
    assert writes[92] == (1, device_authentication_code("dev"))
    count, table = writes[93]
    assert count == 3 and len(table) == 48
    assert table[0:16] == password_hash("mgmt")
    assert table[16:32] != EMPTY_PASSWORD_HASH  # user 2 unset: no usable password
    assert table[32:48] == password_hash("user3")
    assert writes[97] == (1, bytes([3, 2]))


def test_users_the_device_had_before_are_gone() -> None:
    """Written from element 1 on, a shorter table leaves the last ones of the former one in the
    device. Their number comes first, as ETS 6.4.1 writes it."""
    controls = ip_secure_controls(
        IpSecureConfig(
            user_passwords={1: "mgmt", 2: "two"}, tunnelling_users=[(2, 1), (2, 2)]
        )
    )
    written = [
        (c.prop_id, c.start_element, c.count)
        for c in controls
        if isinstance(c, LdCtrlWriteProp) and c.prop_id in (93, 97)
    ]
    assert written == [(93, 0, 1), (93, 1, 2), (97, 0, 1), (97, 1, 2)]
    assert _writes(controls, start=0) == {
        93: (1, b"\x00\x02"),
        97: (1, b"\x00\x02"),
    }


def test_without_tunnelling_users_those_in_the_device_stay() -> None:
    """A project that knows only the management password says nothing about the tunnels."""
    controls = ip_secure_controls(IpSecureConfig(user_passwords={1: "mgmt"}))
    assert _writes(controls, start=0) == {}
    assert _writes(controls)[93] == (1, password_hash("mgmt"))


def test_empty_config_writes_only_defaults() -> None:
    writes = _writes(ip_secure_controls(IpSecureConfig()))
    assert set(writes) == {95, 96}


def test_secured_service_families_come_last() -> None:
    from xknxeditor.namespaces.intermediate.ld_ctrl_invoke_function_prop_t import (
        LdCtrlInvokeFunctionProp,
    )

    controls = ip_secure_controls(
        IpSecureConfig(
            user_passwords={1: "mgmt"},
            secured_families={4: True, 3: True, 5: False},
        )
    )
    commands = [c for c in controls if isinstance(c, LdCtrlInvokeFunctionProp)]
    assert [c.inline_data for c in commands] == [
        bytes([0, 0, 3, 1]),
        bytes([0, 0, 4, 1]),
        bytes([0, 0, 5, 0]),
    ]
    assert all(c.prop_id == 94 and c.obj_type == 11 for c in commands)
    assert controls.index(commands[0]) > max(
        i for i, c in enumerate(controls) if isinstance(c, LdCtrlWriteProp)
    )


def test_a_partial_download_that_gets_the_settings_writes_them() -> None:
    """Whoever starts the download decides whether it writes them: a changed password also goes
    into a device whose application is loaded."""
    from xknxeditor.download.scope import DownloadScope, scoped_controls

    controls = ip_secure_controls(
        IpSecureConfig(
            backbone_key=_BACKBONE,
            device_authentication_passphrase="dev",
            user_passwords={1: "mgmt", 2: "user"},
            tunnelling_users=[(2, 1)],
            secured_families={4: True},
        )
    )
    assert len(controls) == 9
    for scope in (
        DownloadScope.FULL,
        DownloadScope.APPLICATION,
        DownloadScope.PARAMETERS,
        DownloadScope.GROUP_COMMUNICATION,
        DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION,
    ):
        assert scoped_controls(controls, scope) == controls


_FDSK = bytes(range(48, 64))
_OPEN = [(11, 94, None, bytes([0, 0, family, 0])) for family in (3, 4, 5)]
_CODE = (11, 92, 1, _FDSK)
_NO_USERS = (11, 97, 0, b"\x00\x00")
# Only the management user is left, with the password of an unconfigured one.
_NO_PASSWORDS = [(11, 93, 0, b"\x00\x01"), (11, 93, 1, EMPTY_PASSWORD_HASH)]


@pytest.mark.parametrize(
    ("users", "interfaces", "factory_key", "settings"),
    [
        # As ETS 6.4.1 does with the project of an interface.
        (
            15,
            ["Tunneling", "Tunneling"],
            _FDSK,
            [*_OPEN, _CODE, _NO_USERS, *_NO_PASSWORDS],
        ),
        # Without its certificate the FDSK is not known.
        (15, ["Tunneling"], None, [*_OPEN, _NO_USERS, *_NO_PASSWORDS]),
        # It has no tunnels to open.
        (15, ["Routing"], _FDSK, [_OPEN[0], _OPEN[2], _CODE, *_NO_PASSWORDS]),
        (15, [], None, [_OPEN[0], _OPEN[2], *_NO_PASSWORDS]),
        # It has no passwords.
        (0, ["Tunneling"], _FDSK, []),
    ],
)
def test_switching_to_plain_opens_the_interface(
    monkeypatch: pytest.MonkeyPatch,
    users: int,
    interfaces: list[str],
    factory_key: bytes | None,
    settings: list[tuple[int, int, int | None, bytes]],
) -> None:
    """A device without its secure commissioning no longer gets passwords from the project, so it
    must not go on asking for them."""
    from xknx.telegram import IndividualAddress

    from xknxeditor.download.data_secure import DeviceSecurity
    from xknxeditor.download.image import DownloadImage
    from xknxeditor.download.scope import DownloadScope
    from xknxeditor.namespaces.intermediate import (
        LdCtrlInvokeFunctionProp,
        LdCtrlRestart,
        LdCtrlWriteProp,
    )

    # The package's own ``download`` is the function.
    dl = importlib.import_module("xknxeditor.download.download")
    monkeypatch.setattr(dl, "_resolve_procedure", lambda *_a: [LdCtrlRestart()])
    application = SimpleNamespace(
        program=SimpleNamespace(
            mask_version="MV-07B0",
            max_user_entries=users,
            max_security_p2_pkey_table_entries=0,
            static=SimpleNamespace(
                bus_interfaces=SimpleNamespace(
                    bus_interface=[
                        SimpleNamespace(access_type=SimpleNamespace(value=kind))
                        for kind in interfaces
                    ]
                )
                if interfaces
                else None
            ),
        )
    )
    controls = dl._resolve_controls(
        cast("Any", application),
        None,
        DownloadImage(segments=(), properties=()),
        DownloadScope.GROUP_COMMUNICATION,
        security=DeviceSecurity(IndividualAddress("1.1.5"), bytes(16)),
        disable_security=True,
        factory_key=factory_key,
    )
    steps = [
        (c.obj_type, c.prop_id, getattr(c, "start_element", None), c.inline_data)
        for c in controls
        if isinstance(c, LdCtrlInvokeFunctionProp | LdCtrlWriteProp)
    ]
    assert [step for step in steps if step[0] == 11] == settings
    # The Security Mode goes after them: in the clear the device lets nobody change them. The
    # FDSK is the last thing written with the key the device had.
    end = [(17, 51, None, bytes(3))]
    if factory_key is not None:
        end.append((17, 56, 1, factory_key))
    assert steps[-len(end) :] == end
    assert isinstance(controls[-1], LdCtrlRestart)
