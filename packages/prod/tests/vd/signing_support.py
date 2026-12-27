from __future__ import annotations

_HEAD = (
    '<?xml version="1.0"?>\r\n<KNX xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
    'xmlns:xsd="http://www.w3.org/2001/XMLSchema" CreatedBy="knxconv" ToolVersion="5.6.241.33672" '
    'xmlns="http://knx.org/xml/project/14">\r\n  <ManufacturerData>\r\n    <Manufacturer RefId="M-00FA">\r\n'
)
_TAIL = "    </Manufacturer>\r\n  </ManufacturerData>\r\n</KNX>"
_A = "M-00FA_A-0001-01-0000"

APP = (
    _HEAD
    + f"""      <ApplicationPrograms>
        <ApplicationProgram Id="{_A}" ApplicationNumber="1" ApplicationVersion="1" ProgramType="ApplicationProgram" MaskVersion="MV-0012" Name="Test" LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="de-DE" DynamicTableManagement="false" Linkable="false">
          <Static>
            <Code>
              <AbsoluteSegment Id="{_A}_AS-0100" Address="256" Size="4">
                <Data>AAECAw==</Data>
              </AbsoluteSegment>
              <AbsoluteSegment Id="{_A}_AS-0010" Address="16" Size="2" />
            </Code>
            <ParameterTypes>
              <ParameterType Id="{_A}_PT-Zähler" Name="Zähler">
                <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" />
              </ParameterType>
              <ParameterType Id="{_A}_PT-Zahl" Name="Zahl">
                <TypeFloat Encoding="DPT 9" minInclusive="-10" maxInclusive="1.5E2" />
              </ParameterType>
              <ParameterType Id="{_A}_PT-a-b" Name="ab">
                <TypeRestriction Base="Value" SizeInBit="1">
                  <Enumeration Text="Aus" Value="0" Id="{_A}_PT-a-b_EN-0" />
                  <Enumeration Text="Ein" Value="1" Id="{_A}_PT-a-b_EN-1" />
                </TypeRestriction>
              </ParameterType>
              <ParameterType Id="{_A}_PT-ab" Name="ab2">
                <TypeNone />
              </ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{_A}_P-1" Name="P1" ParameterType="{_A}_PT-Zähler" Text="Zähler" Value="7">
                <Memory CodeSegment="{_A}_AS-0100" Offset="1" BitOffset="0" />
              </Parameter>
              <Parameter Id="{_A}_P-2" Name="P2" ParameterType="{_A}_PT-Zahl" Text="Zahl" Value="2.50" />
              <Union SizeInBit="8">
                <Memory CodeSegment="{_A}_AS-0100" Offset="2" BitOffset="0" />
                <Parameter Id="{_A}_P-3" Name="P3" ParameterType="{_A}_PT-a-b" Text="Wahl" Offset="0" BitOffset="0" Value="1" DefaultUnionParameter="true" />
              </Union>
              <Parameter Id="{_A}_P-10" Name="P10" ParameterType="{_A}_PT-ab" Text="Info&#10;Zeile" Value="" />
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{_A}_P-1_R-1" RefId="{_A}_P-1" />
              <ParameterRef Id="{_A}_P-2_R-2" RefId="{_A}_P-2" Value="3" />
              <ParameterRef Id="{_A}_P-3_R-3" RefId="{_A}_P-3" />
              <ParameterRef Id="{_A}_P-10_R-10" RefId="{_A}_P-10" />
            </ParameterRefs>
            <ComObjectTable CodeSegment="{_A}_AS-0010" Offset="0" />
            <ComObjects>
              <ComObject Id="{_A}_O-0" Name="Schalten" Text="Schalten" Number="0" FunctionText="Ein/Aus" ObjectSize="1 Bit" />
            </ComObjects>
            <ComObjectRefs>
              <ComObjectRef Id="{_A}_O-0_R-1" RefId="{_A}_O-0" />
            </ComObjectRefs>
            <AddressTable MaxEntries="10" />
            <AssociationTable CodeSegment="{_A}_AS-0010" Offset="1" MaxEntries="10" />
            <LoadProcedures>
              <LoadProcedure>
                <LdCtrlConnect />
                <LdCtrlRestart />
                <LdCtrlDisconnect />
              </LoadProcedure>
            </LoadProcedures>
            <Extension>
              <Baggage RefId="M-00FA_BG-x-y.2Etxt" />
            </Extension>
            <Options />
          </Static>
          <Dynamic>
            <Channel Name="C" Text="" Number="1" Id="{_A}_CH-1">
              <ParameterBlock Id="{_A}_PB-1" Name="B" Text="Allgemein &amp; mehr">
                <ParameterRefRef RefId="{_A}_P-1_R-1" />
                <choose ParamRefId="{_A}_P-1_R-1">
                  <when test="7">
                    <ParameterRefRef RefId="{_A}_P-2_R-2" />
                    <ComObjectRefRef RefId="{_A}_O-0_R-1" />
                  </when>
                  <when default="true">
                    <ParameterRefRef RefId="{_A}_P-3_R-3" />
                  </when>
                </choose>
              </ParameterBlock>
            </Channel>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
      <Languages>
        <Language Identifier="en-US">
          <TranslationUnit RefId="{_A}">
            <TranslationElement RefId="{_A}_P-1">
              <Translation AttributeName="Text" Text="Counter&#9;tab" />
            </TranslationElement>
          </TranslationUnit>
        </Language>
      </Languages>
"""
    + _TAIL
)

APP2 = (
    _HEAD
    + """      <ApplicationPrograms>
        <ApplicationProgram Id="M-00FA_A-0002-01-0000" ApplicationNumber="2" ApplicationVersion="1" ProgramType="ApplicationProgram" MaskVersion="MV-0012" Name="Unused" LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="de-DE" DynamicTableManagement="false" Linkable="false">
          <Static />
        </ApplicationProgram>
      </ApplicationPrograms>
"""
    + _TAIL
)

HARDWARE = (
    _HEAD
    + f"""      <Hardware>
        <Hardware Id="M-00FA_H-1-1" Name="Device&#9;1" SerialNumber="1" VersionNumber="1" BusCurrent="10" HasIndividualAddress="true" HasApplicationProgram="true">
          <Products>
            <Product Id="M-00FA_H-1-1_P-1" Text="Device 1" OrderNumber="1" IsRailMounted="true" DefaultLanguage="de-DE">
              <RegistrationInfo RegistrationStatus="Registered" RegistrationDate="2010-01-01" />
            </Product>
          </Products>
          <Hardware2Programs>
            <Hardware2Program Id="M-00FA_H-1-1_HP-0001-01-0000" MediumTypes="MT-0">
              <ApplicationProgramRef RefId="{_A}" />
              <RegistrationInfo RegistrationStatus="Registered" RegistrationNumber="2010/1" RegistrationDate="2010-01-01" />
            </Hardware2Program>
          </Hardware2Programs>
        </Hardware>
        <Hardware Id="M-00FA_H-2-1" Name="Accessory" SerialNumber="2" VersionNumber="1" IsAccessory="true" HasIndividualAddress="false" HasApplicationProgram="false">
          <Products>
            <Product Id="M-00FA_H-2-1_P-2" Text="Accessory" OrderNumber="2" IsRailMounted="false" DefaultLanguage="de-DE">
              <RegistrationInfo RegistrationStatus="Unregistered" />
            </Product>
          </Products>
          <Hardware2Programs>
            <Hardware2Program Id="M-00FA_H-2-1_HP" MediumTypes="MT-0" />
          </Hardware2Programs>
        </Hardware>
      </Hardware>
"""
    + _TAIL
)

CATALOG = (
    _HEAD
    + """      <Catalog>
        <CatalogSection Id="M-00FA_CS-1" Name="Devices" Number="1" DefaultLanguage="de-DE">
          <CatalogItem Id="M-00FA_H-1-1_HP-0001-01-0000_CI-1-1" Name="Device 1" Number="1" ProductRefId="M-00FA_H-1-1_P-1" Hardware2ProgramRefId="M-00FA_H-1-1_HP-0001-01-0000" DefaultLanguage="de-DE" />
        </CatalogSection>
        <CatalogSection Id="M-00FA_CS-2" Name="Accessories" Number="2" DefaultLanguage="de-DE">
          <CatalogItem Id="M-00FA_H-2-1_HP_CI-2-1" Name="Accessory" Number="1" ProductRefId="M-00FA_H-2-1_P-2" Hardware2ProgramRefId="M-00FA_H-2-1_HP" DefaultLanguage="de-DE" />
        </CatalogSection>
      </Catalog>
      <Languages>
        <Language Identifier="en-US">
          <TranslationUnit RefId="M-00FA_H-1-1_HP-0001-01-0000_CI-1-1">
            <TranslationElement RefId="M-00FA_H-1-1_HP-0001-01-0000_CI-1-1">
              <Translation AttributeName="Name" Text="Device one" />
            </TranslationElement>
          </TranslationUnit>
        </Language>
        <Language Identifier="fr-FR">
          <TranslationUnit RefId="M-00FA_H-2-1_HP_CI-2-1">
            <TranslationElement RefId="M-00FA_H-2-1_HP_CI-2-1">
              <Translation AttributeName="Name" Text="Accessoire" />
            </TranslationElement>
          </TranslationUnit>
        </Language>
      </Languages>
"""
    + _TAIL
)

BAGGAGES = '<?xml version="1.0"?>\r\n<KNX />'


def package() -> dict[str, bytes]:
    return {
        f"M-00FA/{_A}.xml": APP.encode(),
        "M-00FA/M-00FA_A-0002-01-0000.xml": APP2.encode(),
        "M-00FA/Hardware.xml": HARDWARE.encode(),
        "M-00FA/Catalog.xml": CATALOG.encode(),
        "M-00FA/Baggages.xml": BAGGAGES.encode(),
        "M-00FA/Baggages/x/y.txt": b"baggage",
    }
