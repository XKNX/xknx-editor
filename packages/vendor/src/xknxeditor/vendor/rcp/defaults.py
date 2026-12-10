"""Build a new project from a qualified product database."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime

from xknxeditor.vendor.powertool.nrbf import (
    ArrayInfo,
    Reference,
    TypeInfo,
    Value,
    write_document,
)

from .definitions import PD, PRODUCTS, assembly
from .graph import Graph
from .instances import Instances
from .pdb.evaluation import Values
from .pdb.layout import Layout
from .pdb.model import CONTRACTS, Database, PdbError
from .profiles import PROFILES
from .project import LIMITS, Project

_RCP = "BJE.rcp.RCPData."
_LOGIC = "BJE.pp.BLogic."


class _Builder:
    def __init__(self, database: Database, code: int, culture: str, path: str) -> None:
        self.database = database
        self.code = code
        self.culture = culture
        self.path = path
        self.graph = Graph()
        self.layout = Layout(database)
        self.instances = Instances(self.graph, self.layout, culture)

    def rcp(
        self,
        name: str,
        fields: Mapping[str, Value],
        *,
        types: Mapping[str, int] | None = None,
    ) -> Reference:
        return self.graph.object(
            _RCP + name, fields, library=assembly("RCPData", "1.3.447.0"), types=types
        )

    def logic(self, name: str, fields: Mapping[str, Value]) -> Reference:
        return self.graph.object(
            _LOGIC + name,
            fields,
            library=assembly("BLogic"),
            types={"tag": 15, "prjModus": 15},
        )

    def logic_collection(
        self, name: str, parent: Reference, persistence: Reference
    ) -> Reference:
        return self.logic(
            name, {"Collection+parent": parent, "Collection+persObject": persistence}
        )

    def shared(self) -> Reference:
        items: list[Reference] = []
        for name, value in self.layout.shared.items():
            definition = self.layout.definition(name)
            fields = self.layout.fields(definition, Values(shared=self.layout.shared))
            parameter = self.graph.object(
                "System.UnitySerializationHolder",
                {
                    "Data": name,
                    "UnityType": 4,
                    "AssemblyName": assembly(
                        self.database.assembly_name, self.database.assembly_version
                    ),
                },
            )
            item = self.graph.object(
                PD + "SuperGlobalParameterList+SubTypeValue",
                {
                    "<ObjectValue>k__BackingField": value,
                    "<SubType>k__BackingField": self.instances.definitions.enum(
                        "ParameterSubType",
                        self.layout.integer(fields.get("SubType", 0), Values()),
                    ),
                    "<Parameter>k__BackingField": parameter,
                },
                library=assembly("ProductData"),
                types={"<ObjectValue>k__BackingField": TypeInfo(2)},
            )
            self.graph.document.primitives[item.id, "<ObjectValue>k__BackingField"] = 9
            items.append(item)
        element = PD + "SuperGlobalParameterList+SubTypeValue"
        array = self.graph.array(items)
        self.graph.document.arrays[array.id] = ArrayInfo(
            7, TypeInfo(4, element, self.graph.library(assembly("ProductData")))
        )
        list_ = self.graph.object(
            f"System.Collections.Generic.List`1[[{element}, {assembly('ProductData')}]]",
            {"_items": array, "_size": len(items), "_version": len(items)},
            types={
                "_items": TypeInfo(
                    4, element + "[]", self.graph.library(assembly("ProductData"))
                )
            },
        )
        return self.graph.object(
            PD + "SuperGlobalParameterList",
            {"usesSuperGlobalParameter": None, "list2": list_},
            library=assembly("ProductData"),
        )

    def product_factory(self) -> Reference:
        descriptions: list[Reference] = []
        for definition in self.database.products:
            fields = self.layout.fields(definition, Values(shared=self.layout.shared))
            texts = {
                key: self.layout.text(fields.get(key), self.culture)
                for key in ("OrderNo", "Name", "TopBitMap", "BottomBitMap", "PDFFile")
            }
            descriptions.append(
                self.instances.object(
                    "ProductDescription",
                    {
                        "productTypeName": definition.type_name.removeprefix(PRODUCTS),
                        "description": (texts["OrderNo"] or "")
                        + " "
                        + (texts["Name"] or ""),
                        "name": texts["Name"],
                        "topBitMap": texts["TopBitMap"],
                        "bottomBitMap": texts["BottomBitMap"],
                        "pDFFile": texts["PDFFile"],
                        "pDFPage": self.layout.integer(
                            fields.get("PDFPage", 0), Values()
                        ),
                    },
                    types={"pDFPage": 15},
                )
            )
        library = assembly(self.database.assembly_name, self.database.assembly_version)
        return self.instances.object(
            "ProductFactory",
            {
                "assembly": self.graph.object(
                    "System.UnitySerializationHolder",
                    {"Data": library, "UnityType": 6, "AssemblyName": library},
                ),
                "elements": self.graph.table(
                    (
                        self.graph.record(
                            self.instances.definitions.products[name]
                        ).members["Element+itemID"],
                        ref,
                    )
                    for name, ref in self.instances.definitions.holders.items()
                ),
                "products": self.graph.list(descriptions),
                "isGetAllElements": False,
                "assembliesNamespace": PRODUCTS.rstrip("."),
                "productDatabasePath": self.path,
                "productDatabaseVersion": "1.0.0.0",
                "manufacturerCode": "7",
            },
        )

    def factory(self) -> Reference:
        names = {
            "domains": "Domain",
            "projects": "Project",
            "rooms": "Room",
            "devices": "Device",
            "channels": "PrjChannel",
            "applications": "PrjApplication",
            "parameters": "PrjParameter",
            "prjObjects": "CommunicationObject",
            "functions": "Function",
            "associations": "Association",
            "actions": "Action",
            "controllers": "Controller",
            "scenes": "Scene",
            "sceneCommands": "SceneCommand",
            "settings": "Setting",
            "timeEvents": "TimeEvent",
            "specialDayNames": "SpecialDayName",
            "specialDays": "SpecialDay",
        }
        fields: dict[str, Value] = {
            name: self.graph.table(
                (r.members["itemID"], self.graph.reference(r))
                for r in self.instances.records(kind)
            )
            for name, kind in names.items()
        }
        fields.update(
            {
                name: self.graph.table()
                for name in (
                    "controllersSnapshot",
                    "channelsSnapshot",
                    "parametersSnapshot",
                    "prjObjectsSnapshot",
                    "associationsSnapshot",
                    "collections",
                )
            }
        )
        fields["devicesSnapshot"] = self.graph.list()
        return self.instances.object("Factory", fields)

    def build(self, now: datetime) -> Project:
        g = self.graph
        i = self.instances
        root = self.rcp(
            "InnerProject",
            {
                "version": 3,
                "project": None,
                "internalAddresses": None,
                "newProject": True,
                "rcpSupports": None,
                "rcpUserBitmaps": None,
                "rcpFont": None,
                "rcpSystemTexts": None,
                "code": self.code,
                "channelNameList": None,
                "superGlobalList": None,
            },
        )
        if now.tzinfo is None:
            raise PdbError("Project creation time must include a timezone")
        elapsed = now.astimezone(UTC) - datetime(1, 1, 1, tzinfo=UTC)
        ticks = (
            elapsed.days * 86400 + elapsed.seconds
        ) * 10_000_000 + elapsed.microseconds * 10
        project = i.object(
            "Project",
            {
                **i.data(dirty=True),
                "serializeAll": True,
                "database": None,
                "productFactory": None,
                "domains": None,
                "rooms": None,
                "devices": None,
                "controllers": None,
                "functions": None,
                "actions": None,
                "settings": 0,
                "controllerProject": False,
                "groupAddressLevel": 0,
                "projectID": "1",
                "name": "ppTest",
                "number": 1,
                "customer": None,
                "contact": None,
                "street": None,
                "city": None,
                "phone": None,
                "fax": None,
                "created": ticks | (1 << 62),
                "changed": ticks | (1 << 62),
                "languageID": 1033,
                "password": None,
                "manufacturer": 7,
                "productDatabaseName": "BJE_RCP",
                "productDatabasePath": self.path.rsplit("/", 1)[0] + "/"
                if "/" in self.path
                else "",
                "productDatabaseVersion": "1.0.0.0",
                "productDatabaseCode": 0,
                "vendorName": None,
                "vendorStreet": None,
                "vendorCity": None,
                "vendorPhone": None,
                "vendorFax": None,
                "productDatabaseCompletePath": self.path,
                "sortDevices": 0,
                "sortActions": 0,
            },
            types={"created": 13, "changed": 13},
        )
        domain_data = i.data(plugin=True)
        domain = i.object(
            "Domain",
            {
                "rooms": None,
                "devices": None,
                "controllers": None,
                "project": project,
                "name": None,
                "domainAddress": 0,
                "functions": None,
                "displayOrder": 0,
                "domainAddressOK": False,
                "subnetworkAddress": 0,
                **domain_data,
                **{"Data+" + k: v for k, v in domain_data.items()},
            },
        )
        room = i.object(
            "Room",
            {
                **i.data(plugin=True),
                "serializeAll": True,
                "serializeFlat": False,
                "displayOrder": 0,
                "functions": None,
                "actions": None,
                "domain": domain,
                "number": 0,
                "name": None,
                "devices": None,
            },
        )
        i.set(domain, rooms=i.collection("Rooms", domain, (room,)))
        devices = i.collection(
            "Devices",
            project,
            (
                i.device(item, room)
                for item in self.layout.defaults(culture=self.culture)
            ),
        )
        domains = i.collection("Domains", project, (domain,))
        actions = i.collection("Actions", project)
        i.set(
            project,
            domains=domains,
            actions=actions,
            productFactory=self.product_factory(),
        )
        database = i.object(
            "PrjDatabase",
            {
                **i.data(plugin=True),
                "serializeAll": True,
                "factory": self.factory(),
                "projectInfos": None,
                "settings": None,
                "projects": None,
                "changedSinceLastSave": True,
                "dbName": None,
                "dbPath": None,
                "con": None,
            },
        )
        project_list = g.list((project,))
        projects = i.object(
            "Projects",
            {
                "parent": database,
                "factory": None,
                "ar": project_list,
                "con": None,
                "Collection+parent": database,
                "Collection+factory": None,
                "Collection+ar": project_list,
                "Collection+con": None,
                "Collection+isEventsAttached": True,
            },
        )
        i.set(database, projects=projects)
        i.set(project, database=database)
        wrapper = self.logic(
            "Project",
            {
                "tag": 0,
                "persObject": project,
                "copyCount": 1,
                "serializeAll": True,
                "database": None,
                "domains": None,
                "rooms": None,
                "devices": None,
                "devicesList": None,
                "controllers": None,
                "functions": None,
                "actions": None,
                "products": None,
                "prjModus": 0,
            },
        )
        wrapper_database = self.logic(
            "PrjDatabase",
            {
                "tag": 0,
                "persObject": database,
                "copyCount": 1,
                "settings": None,
                "projects": None,
                "prjDBInfos": None,
                "objectFactory": self.logic(
                    "ObjectFactory",
                    {
                        "objects": g.table(
                            ((g.record(project).members["itemID"], wrapper),)
                        ),
                        "collections": g.table(),
                    },
                ),
                "projectDatabase": None,
                "projectDatabasePath": None,
                "project": wrapper,
            },
        )
        i.set(
            wrapper_database,
            projects=self.logic_collection("Projects", wrapper_database, projects),
        )
        i.set(
            wrapper,
            database=wrapper_database,
            domains=self.logic_collection("Domains", wrapper, domains),
            devicesList=self.logic_collection("DevicesList", wrapper, devices),
            actions=self.logic_collection("ActionsList", wrapper, actions),
        )
        names = self.rcp(
            "ChannelNameList",
            {
                "ar": g.list(
                    self.rcp(
                        "ChannelName",
                        {"name": None, "newName": None, "key": key},
                        types={"key": 9},
                    )
                    for key in range(21)
                )
            },
        )
        i.set(
            root,
            project=wrapper,
            internalAddresses=self.rcp(
                "InternalAddresses",
                {
                    "ArrayList+_items": g.array(()),
                    "ArrayList+_size": 0,
                    "ArrayList+_version": 0,
                },
            ),
            rcpSupports=self.rcp("RCPSupports", {"code": self.code}),
            channelNameList=names,
            superGlobalList=self.shared(),
        )
        return Project(write_document(g.document, LIMITS))


def create_project(
    database: Database,
    code: int,
    *,
    culture: str = "",
    product_path: str = "",
    now: datetime | None = None,
) -> Project:
    """Create a raw project with fresh instance IDs and no programmed image.

    The database must match the selected panel code. Symbols, font data and language
    resources are left uninitialized until explicitly provided by their owner.
    """
    profile = next((p for p in PROFILES if p.code == code), None)
    if profile is None or profile.assembly != database.assembly_name:
        raise PdbError("The product database does not match the panel code")
    if database.assembly_references.get("ProductData") not in CONTRACTS:
        raise PdbError("Unsupported product serialization contract")
    return _Builder(database, code, culture, product_path).build(
        now or datetime.now(UTC)
    )
