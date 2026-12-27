import io
import zipfile

_NS = "http://knx.org/xml/project/20"
_HEAD = (
    '﻿<?xml version="1.0" encoding="utf-8"?>\r\n'
    f'<KNX CreatedBy="Tool" ToolVersion="1.0" xmlns="{_NS}">\r\n'
    "  <ManufacturerData>\r\n"
)
_TAIL = "  </ManufacturerData>\r\n</KNX>"


def _doc(mid: str, body: str) -> bytes:
    lines = [
        f'    <Manufacturer RefId="{mid}">',
        body.rstrip("\r\n"),
        "    </Manufacturer>",
    ]
    return (_HEAD + "\r\n".join(lines) + "\r\n" + _TAIL).encode("utf-8")


def _hardware(hw_id: str, products: list[str], programs: dict[str, str]) -> str:
    out = [f'        <Hardware Id="{hw_id}" Name="{hw_id}" SerialNumber="1">']
    out.append("          <Products>")
    for p in products:
        out.append(f'            <Product Id="{p}" Text="{p}" OrderNumber="{p}">')
        out.append("              <Attributes>")
        out.append(
            f'                <Attribute Id="{p}_AT-Series" Name="Series" Value="S" />'
        )
        out.append("              </Attributes>")
        out.append("            </Product>")
    out.append("          </Products>")
    out.append("          <Hardware2Programs>")
    for hp, app in programs.items():
        out.append(f'            <Hardware2Program Id="{hp}" MediumTypes="MT-0">')
        out.append(f'              <ApplicationProgramRef RefId="{app}" />')
        out.append("            </Hardware2Program>")
    out.append("          </Hardware2Programs>")
    out.append("        </Hardware>")
    return "\r\n".join(out)


def _translations(refs: list[str]) -> str:
    out = ["      <Languages>", '        <Language Identifier="de-DE">']
    for ref in refs:
        out += [
            f'          <TranslationUnit RefId="{ref}">',
            f'            <TranslationElement RefId="{ref}">',
            f'              <Translation AttributeName="Text" Text="de {ref}" />',
            "            </TranslationElement>",
            "          </TranslationUnit>",
        ]
    out += ["        </Language>", "      </Languages>"]
    return "\r\n".join(out)


def _app(app_id: str, baggages: list[str]) -> bytes:
    refs = "".join(f'<Baggage RefId="{b}" />' for b in baggages)
    return (
        f'<?xml version="1.0" encoding="utf-8"?><KNX xmlns="{_NS}"><ManufacturerData>'
        f'<Manufacturer RefId="{app_id[:6]}"><ApplicationPrograms>'
        f'<ApplicationProgram Id="{app_id}" Name="App &amp; {app_id[-4:]}" '
        f'ApplicationVersion="18" IconFile="{baggages[0] if baggages else ""}">'
        f"{refs}</ApplicationProgram></ApplicationPrograms></Manufacturer>"
        "</ManufacturerData></KNX>"
    ).encode()


M1 = "M-0001"
H1, H2, H3 = f"{M1}_H-1", f"{M1}_H-2", f"{M1}_H-3"
P1A, P1B, P2, P3 = f"{H1}_P-1a", f"{H1}_P-1b", f"{H2}_P-2", f"{H3}_P-3"
HP1X, HP1Y, HP2, HP3, HP3B = (
    f"{H1}_HP-1x",
    f"{H1}_HP-1y",
    f"{H2}_HP-2",
    f"{H3}_HP-3",
    f"{H3}_HP-3b",
)
A1, A2, A3 = f"{M1}_A-0001", f"{M1}_A-0002", f"{M1}_A-0003"
BG_SHARED, BG_A1, BG_A2, BG_A3, BG_ORPHAN = (
    f"{M1}_BG--shared.2Epng",
    f"{M1}_BG--a1.2Epng",
    f"{M1}_BG-sub.5Cdir-a2.2Ezip",
    f"{M1}_BG--a3.2Epng",
    f"{M1}_BG--orphan.2Epng",
)
M2 = "M-0002"


def _synthetic() -> dict[str, bytes]:
    hardware = "\r\n".join(
        [
            "      <Hardware>",
            _hardware(H1, [P1A, P1B], {HP1X: A1, HP1Y: A2}),
            _hardware(H2, [P2], {HP2: A1}),
            _hardware(H3, [P3], {HP3: A1, HP3B: A3}),
            "      </Hardware>",
            _translations([P1A, P1B, f"{P3}_AT-Series", H3]),
        ]
    )
    catalog = "\r\n".join(
        [
            "      <Catalog>",
            f'        <CatalogSection Id="{M1}_CS-1" Name="One" Number="1">',
            f'          <CatalogItem Id="{M1}_CI-1" ProductRefId="{P1A}" Hardware2ProgramRefId="{HP1X}" />',
            f'          <CatalogItem Id="{M1}_CI-2" ProductRefId="{P1B}" Hardware2ProgramRefId="{HP1X}" />',
            f'          <CatalogItem Id="{M1}_CI-3" ProductRefId="{P1A}" Hardware2ProgramRefId="{HP1Y}" />',
            f'          <CatalogItem Id="{M1}_CI-4" ProductRefId="{P2}" Hardware2ProgramRefId="{HP2}" />',
            "        </CatalogSection>",
            f'        <CatalogSection Id="{M1}_CS-2" Name="Two" Number="2">',
            f'          <CatalogSection Id="{M1}_CS-2-1" Name="Two one" Number="1">',
            f'            <CatalogItem Id="{M1}_CI-5" ProductRefId="{P3}" Hardware2ProgramRefId="{HP3}" />',
            "          </CatalogSection>",
            "        </CatalogSection>",
            "      </Catalog>",
            _translations(
                [f"{M1}_CS-1", f"{M1}_CI-1", f"{M1}_CI-2", f"{M1}_CS-2", f"{M1}_CI-5"]
            ),
        ]
    )

    def bag(target: str, name: str, bg_id: str) -> str:
        return (
            f'        <Baggage TargetPath="{target}" Name="{name}" Id="{bg_id}">\r\n'
            '          <FileInfo TimeInfo="2024-01-01T00:00:00Z" />\r\n'
            "        </Baggage>"
        )

    baggages = "\r\n".join(
        [
            "      <Baggages>",
            bag("", "shared.png", BG_SHARED),
            bag("", "a1.png", BG_A1),
            bag("sub\\dir", "a2.zip", BG_A2),
            bag("", "a3.png", BG_A3),
            bag("", "orphan.png", BG_ORPHAN),
            "      </Baggages>",
        ]
    )
    m2_hw = "\r\n".join(
        [
            "      <Hardware>",
            _hardware(
                f"{M2}_H-9", [f"{M2}_H-9_P-9"], {f"{M2}_H-9_HP-9": f"{M2}_A-0009"}
            ),
            "      </Hardware>",
        ]
    )
    m2_cat = (
        f'      <Catalog>\r\n        <CatalogItem Id="{M2}_CI-9" '
        f'ProductRefId="{M2}_H-9_P-9" Hardware2ProgramRefId="{M2}_H-9_HP-9" />\r\n'
        "      </Catalog>"
    )
    return {
        f"{M1}/Hardware.xml": _doc(M1, hardware),
        f"{M1}/Catalog.xml": _doc(M1, catalog),
        f"{M1}/Baggages.xml": _doc(M1, baggages),
        f"{M1}/{A1}.xml": _app(A1, [BG_SHARED, BG_A1]),
        f"{M1}/{A2}.xml": _app(A2, [BG_SHARED, BG_A2]),
        f"{M1}/{A3}.xml": _app(A3, [BG_A3]),
        f"{M1}/Baggages/shared.png": b"shared",
        f"{M1}/Baggages/a1.png": b"a1",
        f"{M1}/Baggages/sub/dir/a2.zip": b"a2",
        f"{M1}/Baggages/a3.png": b"a3",
        f"{M1}/Baggages/orphan.png": b"orphan",
        f"{M1}.signature": b"c2ln",
        f"{M2}/Hardware.xml": _doc(M2, m2_hw),
        f"{M2}/Catalog.xml": _doc(M2, m2_cat),
        f"{M2}/{M2}_A-0009.xml": _app(f"{M2}_A-0009", []),
        f"{M2}/Baggages/x.png": b"x",
        f"{M2}.signature": b"c2ln",
    }


def _zip(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buffer.getvalue()


def _unzip(blob: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        return {n: zf.read(n) for n in zf.namelist()}
