"""Panel identities and their product database contracts."""

from dataclasses import dataclass

from .blob import RcpError
from .project import Project


@dataclass(frozen=True)
class Profile:
    code: int
    family: str
    display: str
    revision: str

    @property
    def assembly(self) -> str:
        suffix = "_" + self.revision if self.revision else ""
        return f"PDB_{self.family}_{self.display}{suffix}"

    @property
    def order_number(self) -> str:
        suffix = "-" + self.revision if self.revision else ""
        return f"{self.family}/{self.display}{suffix}"

    @property
    def image_version(self) -> int:
        return 3 if self.code > 12 else 2

    @property
    def encoding(self) -> str | None:
        """The code page of the image's texts; None for UTF-8. The first generation stores
        texts in the Windows code page of the tool's computer, taken as Western European."""
        return None if self.code > 6 else "cp1252"


PROFILES = tuple(
    Profile(
        1 + revision_index * 6 + family_index * 3 + display_index,
        family,
        display,
        revision,
    )
    for revision_index, revision in enumerate(("", "101", "102"))
    for family_index, family in enumerate(("6136", "6936"))
    for display_index, display in enumerate(("30M", "100M", "100C"))
)


def profile_for_code(code: int) -> Profile:
    for profile in PROFILES:
        if profile.code == code:
            return profile
    raise RcpError(f"Unknown RCP panel code {code}")


def profile_for_order(order_number: str) -> Profile:
    value = order_number.strip()
    aliases = {
        "GJB000 6136 A0119": 3,
        "GJB000 6136 A0121": 3,
        "GJB000 6136 A0123": 3,
        "GJB000 6136 A0132": 7,
        "GJB000 6136 A0134": 8,
        "GJB000 6136 A0136": 9,
        # "CPC/U 3.1", a product of the 6136/100C-102 hardware (07/6136/102).
        "2CDG 006 136 R0185": 15,
    }
    if value in aliases:
        return profile_for_code(aliases[value])
    if value.endswith("-500"):
        value = value[:-4]
    for profile in PROFILES:
        if profile.order_number == value:
            return profile
    raise RcpError(f"Unknown RCP order number {order_number!r}")


def project_profile(project: Project) -> Profile:
    code = project.root.members.get("code")
    if type(code) is not int:
        raise RcpError("RCP project has no panel code")
    profile = profile_for_code(code)
    libraries = tuple(project.document.libraries.values())
    databases = {name.split(",", 1)[0] for name in libraries if name.startswith("PDB_")}
    if databases != {profile.assembly}:
        raise RcpError("RCP project code and product database identity disagree")
    return profile
