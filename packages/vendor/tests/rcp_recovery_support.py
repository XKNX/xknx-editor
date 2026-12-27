from packages.vendor.tests.rcp_compiler_support import compiler_database
from xknxeditor.vendor.rcp.assets import Language
from xknxeditor.vendor.rcp.compiler import compile_project
from xknxeditor.vendor.rcp.defaults import create_project
from xknxeditor.vendor.rcp.pdb.model import Recipe
from xknxeditor.vendor.rcp.recovery import DeviceImage


def sample():
    database = compiler_database()
    app = database.applications[0]
    app.recipes = (Recipe(app.methods["CompileImage"], (1,), (1,), ()),)
    compiled = compile_project(
        create_project(database, 7),
        database,
        individual_address=0x1101,
        language=Language(True),
    )
    return database, DeviceImage.from_image(compiled.image)


class Memory:
    def __init__(self, image: DeviceImage):
        self.bases = {1: 0x4000, 2: 0x5000, 3: 0x9000, 4: 0xFFF0}
        self.memory = {
            1: image.tables.addresses,
            2: image.tables.associations,
            3: image.tables.objects,
            4: image.application,
        }
        self.speakers = image.tables.speakers
        self.reads = []
        self.width = 2 if image.tables.short else 4

    async def read_table_reference(self, object_index):
        return self.bases[object_index]

    async def read_property_element_size(self, object_index, property_id):
        assert (object_index, property_id) == (2, 23)
        return self.width

    async def read_property(self, object_index, property_id, *, start_index=1, count=1):
        assert (object_index, property_id) == (1, 53)
        if start_index == 0:
            assert count == 1
            return len(self.speakers).to_bytes(2, "big")
        assert 1 <= count <= 10
        return self.speakers[start_index - 1 : start_index - 1 + count]

    async def read_memory(self, address, count, *, user=False):
        assert user == (address >= 0x10000)
        assert user or address + count <= 0x10000
        self.reads.append((address, count, user))
        for key, base in self.bases.items():
            if base <= address and address + count <= base + len(self.memory[key]):
                return self.memory[key][address - base : address - base + count]
        raise AssertionError(f"Unexpected read {address:x}+{count}")
