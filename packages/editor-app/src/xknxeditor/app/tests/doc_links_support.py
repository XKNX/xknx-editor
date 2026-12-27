"""PDFs for the tests of the documentation links."""

from io import BytesIO


def character_ranges(size: int) -> bytes:
    """A character map of ``size`` bytes with a range of many short codes."""
    return b"1 beginbfrange\n" + b"<41>" * (size // 4) + b"\nendbfrange\n"


def one_long_character(size: int) -> bytes:
    """A character map of ``size`` bytes with a single code, which pypdf skips and reports."""
    return b"1 beginbfchar\n" + b"4" * size + b"\nendbfchar\n"


def pdf_with_character_map(character_map: bytes) -> bytes:
    """A small PDF with the text "A" on its only page, whose font has this character map."""
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=600, height=800)
    characters = DecodedStreamObject()
    characters.set_data(character_map)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
            NameObject("/ToUnicode"): writer._add_object(characters.flate_encode()),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    text = DecodedStreamObject()
    text.set_data(b"BT /F1 12 Tf 20 750 Td (A) Tj ET")
    page[NameObject("/Contents")] = text
    output = BytesIO()
    writer.write(output)
    return output.getvalue()
