"""Build the ETSApp host and check its runtime."""

import argparse
import json
import os
import subprocess
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

HOST = Path(__file__).resolve().parents[1] / "packages/config-app-host/host"
WPF = "29242afaffae5e8eb8a6ac936617222f0446bb8c"
PROJECTS = HOST / "artifacts/projects"
TOOLS = HOST / "artifacts/bin/BuildTools/release/BuildTools.dll"
# The expand and collapse icons of the parameter dialog, as PNG.
ICONS = {
    "plus": (
        "89504e470d0a1a0a0000000d49484452000000100000001008060000001ff3ff6100000020494441"
        "5478da636018dea0a0a0e03f088f2403601a0861da19301a0b43150000c09e531dd1fe6aad000000"
        "0049454e44ae426082"
    ),
    "minus": (
        "89504e470d0a1a0a0000000d49484452000000100000001008060000001ff3ff610000001a494441"
        "5478da63601805c30d141414fc2706d3ce805130540100c2212e2d499128750000000049454e44ae"
        "426082"
    ),
}
# Public keys used in the assembly identities requested by WPF.
PUBLIC_KEYS = {
    "Ecma": ("00000000000000000400000000000000"),
    "MicrosoftShared": (
        "0024000004800000940000000602000000240000525341310004000001000100b5fc90e7027f6787"
        "1e773a8fde8938c81dd402ba65b9201d60593e96c492651e889cc13f1415ebb53fac1131ae0bd333"
        "c5ee6021672d9718ea31a8aebd0da0072f25d87dba6fc90ffd598ed4da35e44c398c454307e8e33b"
        "8426143daec9f596836f97c8f74750e5975c64e2189f45def46b2a2b1247adc3652bf5c308055da9"
    ),
    "Open": (
        "00240000048000009400000006020000002400005253413100040000010001004b86c4cb78549b34"
        "bab61a3b1800e23bfeb5b3ec390074041536a7e3cbd97f5f04cf0f857155a8928eaa29ebfd11cfbb"
        "ad3ba70efea7bda3226c6a8d370a4cd303f714486b6ebc225985a638471e6ef571cc92a4613c00b8"
        "fa65d61ccee0cbe5f36330c9a01f4183559f1bef24cc2917c6d913e3a541333a1d05d9bed22b38cb"
    ),
}
# Applications bind to these names even when the implementation lives in the launcher.
CONTRACTS = (
    "Knx.Ets.Common.Types",
    "Knx.Ets.Common.Resources",
    "Knx.Ets.Sdk",
    "Knx.Ets.Sdk.AddIns.AddInViews",
    "System.AddIn",
)
FACADES = (
    "mscorlib",
    "System",
    "System.Drawing",
    "System.Web",
    "System.ServiceModel",
    "Microsoft.Win32.Registry",
)
EXTENSIONS = tuple(
    "PresentationFramework-System" + suffix
    for suffix in ("Core", "Data", "Drawing", "Xml", "XmlLinq")
)
THEMES = ("Aero", "Aero2", "Classic")
PORT = (
    "System.Xaml",
    "WindowsBase",
    "PresentationCore",
    "UIAutomationTypes",
    "UIAutomationProvider",
    "PresentationFramework",
    "DirectWriteForwarder",
    "PresentationUI",
    "ReachFramework",
    "System.Printing",
    "System.Windows.Input.Manipulations",
    "System.Windows.Controls.Ribbon",
    *EXTENSIONS,
    *("PresentationFramework." + theme for theme in THEMES),
)

PROPS = r"""<Project>
  <PropertyGroup>
    <TargetFramework>net10.0</TargetFramework>
    <HostRoot>$([System.IO.Path]::GetFullPath('$(MSBuildThisFileDirectory)../../'))</HostRoot>
    <EnableDefaultItems>false</EnableDefaultItems>
    <BuildTool>$(MSBuildThisFileDirectory)../bin/BuildTools/release/BuildTools.dll</BuildTool>
    <AssemblyVersion>1.0.0.0</AssemblyVersion>
    <Copyright>Copyright (c) 2026 Vladimir Shabunin</Copyright>
    <LangVersion>latest</LangVersion>
    <Nullable>enable</Nullable>
    <ImplicitUsings>enable</ImplicitUsings>
    <InvariantGlobalization>false</InvariantGlobalization>
    <NuGetAudit>true</NuGetAudit>
    <GenerateDocumentationFile>false</GenerateDocumentationFile>
    <UseArtifactsOutput>true</UseArtifactsOutput>
    <ArtifactsPath>$([System.IO.Path]::GetFullPath('$(MSBuildThisFileDirectory)../'))</ArtifactsPath>
  </PropertyGroup>
</Project>"""

PACKAGES = {
    "6.0.0": ("Microsoft.Bcl.HashCode",),
    "10.0.16": (
        "System.ComponentModel.Composition",
        "Microsoft.Win32.SystemEvents",
        "System.CodeDom",
        "System.Configuration.ConfigurationManager",
        "System.Diagnostics.EventLog",
        "System.Diagnostics.PerformanceCounter",
        "System.Drawing.Common",
        "System.IO.Packaging",
        "System.IO.Ports",
        "System.Management",
        "System.Runtime.Caching",
        "System.Runtime.Serialization.Formatters",
        "System.Security.Cryptography.Pkcs",
        "System.Security.Cryptography.Xml",
        "System.Security.Permissions",
        "System.ServiceProcess.ServiceController",
    ),
    "10.1.0": (
        "System.ServiceModel.Http",
        "System.ServiceModel.NetFramingBase",
        "System.ServiceModel.NetNamedPipe",
        "System.ServiceModel.NetTcp",
        "System.ServiceModel.Primitives",
    ),
    "12.2.2": (
        "Avalonia",
        "Avalonia.Desktop",
    ),
    "8.3.1.3": (
        "HarfBuzzSharp",
        "HarfBuzzSharp.NativeAssets.Linux",
    ),
    "4.9.1": ("System.Data.SqlClient",),
    "4.18.2": ("Jint",),
    "4.14.0": ("Microsoft.CodeAnalysis.CSharp",),
    "0.11.6": ("Mono.Cecil",),
    "3.119.4": (
        "SkiaSharp",
        "SkiaSharp.NativeAssets.Linux",
    ),
}

TARGETS = r"""<Project>
  <Target Name="AvaloniaStats" />
  <PropertyGroup Condition="'$(WpfMarkup)' == 'true'">
    <PresentationSdk>$(NetCoreRoot)/sdk/$(NETCoreSdkVersion)/Sdks/Microsoft.NET.Sdk.WindowsDesktop/</PresentationSdk>
  </PropertyGroup>
  <Import Project="$(PresentationSdk)targets/Microsoft.WinFX.targets" Condition="'$(WpfMarkup)' == 'true'" />
  <Target Name="TakeOwnDrawing" AfterTargets="ResolvePackageAssets" Condition="'$(MSBuildProjectName)' != 'Platform'">
    <ItemGroup>
      <_OwnDrawing Include="@(RuntimeCopyLocalItems)" Condition="'%(RuntimeCopyLocalItems.NuGetPackageId)' == 'System.Drawing.Common'" />
      <RuntimeCopyLocalItems Remove="@(_OwnDrawing)" />
      <RuntimeCopyLocalItems Include="@(_OwnDrawing->'$(ArtifactsPath)/drawing/%(Filename)%(Extension)')" />
    </ItemGroup>
  </Target>
  <Target Name="DropEmptyWindowsBase" AfterTargets="ResolveTargetingPackAssets">
    <ItemGroup>
      <Reference Remove="@(Reference)" Condition="'%(Filename)' == 'WindowsBase' and '%(Reference.FrameworkReferenceName)' == 'Microsoft.NETCore.App'" />
    </ItemGroup>
  </Target>
  <PropertyGroup>
    <WpfResourceName>FxResources.$(AssemblyName).SR</WpfResourceName>
  </PropertyGroup>
  <ItemGroup Condition="'$(WpfStrings)' != ''">
    <EmbeddedResource Include="$(WpfSources)$([System.IO.Path]::GetDirectoryName('$(WpfProject)'))/$(WpfStrings)" ManifestResourceName="$(WpfResourceName)" WithCulture="false" Type="Resx" />
  </ItemGroup>
  <Target Name="DropInternalTypeHelper" BeforeTargets="CoreCompile" Condition="'$(WpfMarkup)' == 'true'">
    <ItemGroup>
      <Compile Remove="@(Compile)" Condition="'%(Filename)' == 'GeneratedInternalTypeHelper.g'" />
    </ItemGroup>
  </Target>
  <Target Name="PrepareWpfSources" BeforeTargets="CoreCompile" DependsOnTargets="ResolveProjectReferences" Condition="'$(WpfProject)' != ''">
    <PropertyGroup>
      <WpfPrepared>$(MSBuildProjectDirectory)/$(IntermediateOutputPath)wpf</WpfPrepared>
      <WpfPrepared Condition="$([System.IO.Path]::IsPathRooted('$(IntermediateOutputPath)'))">$(IntermediateOutputPath)wpf</WpfPrepared>
      <WpfDefines>$(DefineConstants.Replace(';', ','))</WpfDefines>
    </PropertyGroup>
    <Exec Command="dotnet &quot;$(BuildTool)&quot; wpf --root &quot;$(WpfSources.TrimEnd('/'))&quot; --project &quot;$(WpfProject)&quot; --name &quot;$(AssemblyName)&quot; --edits &quot;$(HostRoot)/Wpf.edits&quot; --port &quot;$(HostRoot)/Wpf.cs&quot; --natives &quot;$(WpfNatives)&quot; --out &quot;$(WpfPrepared)&quot; --defines &quot;$(WpfDefines)&quot; --resx &quot;$(WpfStrings)&quot; --sr &quot;$(WpfStringsClass)&quot; --manifest &quot;$(WpfResourceName)&quot; --list &quot;$(WpfSourceList)&quot;" />
    <ReadLinesFromFile File="$(WpfPrepared)/sources.txt">
      <Output TaskParameter="Lines" ItemName="WpfSourceFile" />
    </ReadLinesFromFile>
    <ItemGroup>
      <Compile Include="@(WpfSourceFile)" />
      <_CoreCompileResourceInputs Include="$(WpfPrepared)/$(AssemblyName).g.resources" LogicalName="$(AssemblyName).g.resources" WithCulture="false" Type="Non-Resx" Condition="'$(WpfMarkup)' != 'true' and Exists('$(WpfPrepared)/$(AssemblyName).g.resources')" />
    </ItemGroup>
  </Target>
</Project>"""

PORT_PROPS = r"""  <PropertyGroup>
    <WpfSources>$(HostRoot)/upstream/wpf/src/Microsoft.DotNet.Wpf/src/</WpfSources>
    <EnableDefaultCompileItems>false</EnableDefaultCompileItems>
    <Nullable>disable</Nullable>
    <ImplicitUsings>disable</ImplicitUsings>
    <AllowUnsafeBlocks>true</AllowUnsafeBlocks>
    <NoInternalTypeHelper>true</NoInternalTypeHelper>
    <LangVersion>preview</LangVersion>
    <AssemblyVersion>10.0.0.0</AssemblyVersion>
    <RootNamespace />
    <TreatWarningsAsErrors>false</TreatWarningsAsErrors>
    <WarningLevel>0</WarningLevel>
    <NoWarn>$(NoWarn);CS0436;CS0618;CS8981;CS3016;CS1058;CS1705;CS8002;SYSLIB5005;SYSLIB0003;SYSLIB0011;SYSLIB0050;SYSLIB0051;CA1416;CA1420;WPF0001;NU1701;MSB3277</NoWarn>
    <DisableTransitiveProjectReferences>true</DisableTransitiveProjectReferences>
    <RunAnalyzers>false</RunAnalyzers>
    <EnableNETAnalyzers>false</EnableNETAnalyzers>
    <GenerateDependencyFile>false</GenerateDependencyFile>
    <Optimize>true</Optimize>
    <ProduceReferenceAssembly>true</ProduceReferenceAssembly>
    <SignAssembly>true</SignAssembly>
    <PublicSign>true</PublicSign>
    <AssemblyOriginatorKeyFile>$(ArtifactsPath)/projects/MicrosoftShared.snk</AssemblyOriginatorKeyFile>
    <AppendRuntimeIdentifierToOutputPath>false</AppendRuntimeIdentifierToOutputPath>
  </PropertyGroup>"""

MARKUP = r"""  <PropertyGroup>
    <WpfMarkup>true</WpfMarkup>
    <WpfNamesVersion>$(BundledNETCoreAppPackageVersion)</WpfNamesVersion>
    <WpfNames>$(NetCoreTargetingPackRoot)/Microsoft.WindowsDesktop.App.Ref/$(WpfNamesVersion)/ref/net10.0/</WpfNames>
  </PropertyGroup>
  <PropertyGroup Condition="!Exists('$(WpfNames)')">
    <WpfNames>$([MSBuild]::EnsureTrailingSlash('$(NuGetPackageRoot)'))microsoft.windowsdesktop.app.ref/$(WpfNamesVersion)/ref/net10.0/</WpfNames>
    <WpfNamesFromPackage>true</WpfNamesFromPackage>
  </PropertyGroup>
  <ItemGroup Condition="'$(WpfNamesFromPackage)' == 'true'">
    <PackageDownload Include="Microsoft.WindowsDesktop.App.Ref" Version="[$(WpfNamesVersion)]" />
  </ItemGroup>
  <Target Name="LendNames1" BeforeTargets="MarkupCompilePass1" DependsOnTargets="FindNames">
    <ItemGroup>
      <ReferencePath Remove="@(_OwnWpf)" />
      <ReferencePath Include="@(_WpfNames)" />
    </ItemGroup>
  </Target>
  <Target Name="ReturnNames1" AfterTargets="MarkupCompilePass1">
    <ItemGroup>
      <ReferencePath Remove="@(_WpfNames)" />
      <ReferencePath Include="@(_OwnWpf)" />
    </ItemGroup>
  </Target>
  <Target Name="LendNames2" BeforeTargets="MarkupCompilePass2" DependsOnTargets="FindNames">
    <ItemGroup>
      <ReferencePath Remove="@(_OwnWpf)" />
      <ReferencePath Include="@(_WpfNames)" />
    </ItemGroup>
  </Target>
  <Target Name="ReturnNames2" AfterTargets="MarkupCompilePass2">
    <ItemGroup>
      <ReferencePath Remove="@(_WpfNames)" />
      <ReferencePath Include="@(_OwnWpf)" />
    </ItemGroup>
  </Target>
  <Target Name="FindNames" DependsOnTargets="ResolveReferences">
    <Error Condition="!Exists('$(WpfNames)WindowsBase.dll')" Text="The reference assemblies of WPF are missing: $(WpfNames)" />
    <ItemGroup>
      <_OwnWpf Include="@(ReferencePath)" Condition="'%(ReferencePath.FrameworkReferenceName)' == '' and Exists('$(WpfNames)%(Filename)%(Extension)')" />
      <_WpfNames Include="@(_OwnWpf->'$(WpfNames)%(Filename)%(Extension)')" />
      <_WpfNames Include="$(WpfNames)System.Windows.Forms.Primitives.dll" Condition="'%(_OwnWpf.Filename)' == 'System.Windows.Forms'" />
    </ItemGroup>
  </Target>"""

FACADE = r"""  <PropertyGroup>
    <AllowUnsafeBlocks>true</AllowUnsafeBlocks>
    <AssemblyVersion>4.0.0.0</AssemblyVersion>
    <ImplicitUsings>disable</ImplicitUsings>
    <RootNamespace></RootNamespace>
    <NoWarn>$(NoWarn);CS0436;CS0612;CS0618;CS0619;CS0672;CA1416;SYSLIB0001;SYSLIB0003;SYSLIB0004;SYSLIB0011;SYSLIB0014;SYSLIB0021;SYSLIB0022;SYSLIB0023;SYSLIB0032;SYSLIB0050;SYSLIB0051</NoWarn>
    <NoWarn>$(NoWarn);SYSLIB0005;SYSLIB0006;SYSLIB0007;SYSLIB0009;SYSLIB0010;SYSLIB0012;SYSLIB0013;SYSLIB0015;SYSLIB0016;SYSLIB0017;SYSLIB0018;SYSLIB0019;SYSLIB0020;SYSLIB0024;SYSLIB0025;SYSLIB0026;SYSLIB0027;SYSLIB0028;SYSLIB0029;SYSLIB0030;SYSLIB0031;SYSLIB0033;SYSLIB0036;SYSLIB0037;SYSLIB0039;SYSLIB0040;SYSLIB0041;SYSLIB0043;SYSLIB0044;SYSLIB0045;SYSLIB0047;SYSLIB0048;SYSLIB0052;SYSLIB0057;SYSLIB0058;SYSLIB0059;SYSLIB0060;SYSLIB0062</NoWarn>
  </PropertyGroup>
  <ItemGroup>
    <Analyzer Include="$(BuildTool)" />
    <CompilerVisibleProperty Include="FacadeOf" />
  </ItemGroup>
  <Target Name="FindFacade" AfterTargets="ResolveTargetingPackAssets">
    <ItemGroup>
      <_Facade Include="@(Reference)" Condition="'%(Filename)' == '$(AssemblyName)'" />
      <Reference Remove="@(_Facade)" />
      <Reference Update="@(Reference)" Aliases="global,real" />
    </ItemGroup>
    <PropertyGroup Condition="'$(FacadeOfAll)' != 'true'">
      <FacadeOf>@(_Facade->'%(FullPath)')</FacadeOf>
    </PropertyGroup>
  </Target>
  <Target Name="FindPackages" AfterTargets="ResolvePackageAssets" Condition="'$(FacadeOfAll)' == 'true'">
    <ItemGroup>
      <_Same Include="@(ResolvedCompileFileDefinitions)" Condition="'%(Filename)' == '$(AssemblyName)'" />
      <ResolvedCompileFileDefinitions Remove="@(_Same)" />
      <_Described Include="@(ResolvedCompileFileDefinitions)" Condition="$([System.String]::Copy('%(Filename)').StartsWith('$(AssemblyName).'))" />
      <ResolvedCompileFileDefinitions Remove="@(_Described)" />
      <_Passed Include="$([System.String]::Copy('%(_Described.FullPath)').Replace('\ref\', '\lib\').Replace('/ref/', '/lib/'))" />
      <Reference Include="@(_Passed)" Aliases="global,real" />
    </ItemGroup>
    <PropertyGroup>
      <FacadeOf>@(_Passed->'%(FullPath)', '|')</FacadeOf>
    </PropertyGroup>
  </Target>"""

PATCH_DRAWING = r"""  <Target Name="PatchDrawing" AfterTargets="CopyFilesToOutputDirectory" Inputs="@(IntermediateAssembly);$(BuildTool)" Outputs="$(ArtifactsPath)/drawing/System.Drawing.Common.dll">
    <Exec Command="dotnet &quot;$(BuildTool)&quot; drawing &quot;$(PkgSystem_Drawing_Common)/lib/net10.0&quot; &quot;@(IntermediateAssembly->'%(FullPath)')&quot; &quot;$(ArtifactsPath)/drawing&quot;" />
  </Target>"""

LAUNCHER = r"""  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <!-- Apps use the public assembly names provided by the generated forwarders. -->
    <AssemblyName>config-app-host</AssemblyName>
    <RootNamespace>AppHost.Launcher</RootNamespace>
    <TieredPGO>false</TieredPGO>
    <SatelliteResourceLanguages>cs;da;de;el;en;es;fi;fr;hu;is;it;ja;nb;nl;pl;pt;pt-PT;ro;ru;sk;sl;sq;sv;tr;uk;zh;zh-Hans;zh-CN</SatelliteResourceLanguages>
  </PropertyGroup>
  <ItemGroup>
    <RuntimeHostConfigurationOption Include="System.Runtime.TieredCompilation.CallCountingDelayMs" Value="0" />
    <Content Include="$(HostRoot)/LICENSE;$(HostRoot)/THIRD-PARTY-NOTICES.txt" Link="%(Filename)%(Extension)" CopyToOutputDirectory="PreserveNewest" CopyToPublishDirectory="PreserveNewest" />
    <Content Include="$(HostRoot)/licenses/*" Link="licenses/%(Filename)%(Extension)" CopyToOutputDirectory="PreserveNewest" CopyToPublishDirectory="PreserveNewest" />
    <ProjectReference Include="@(StandIn)" ReferenceOutputAssembly="false" OutputItemType="StandInFile" />
  </ItemGroup>
  <Target Name="TakeStandIns" BeforeTargets="AssignTargetPaths" DependsOnTargets="ResolveProjectReferences">
    <ItemGroup>
      <Content Include="@(StandInFile)" Link="compat/%(Filename)%(Extension)" CopyToOutputDirectory="PreserveNewest" CopyToPublishDirectory="PreserveNewest" />
    </ItemGroup>
  </Target>
  <Target Name="KeepRuntimeFiles" AfterTargets="ComputeFilesToPublish">
    <ItemGroup>
      <ResolvedFileToPublish Remove="@(ResolvedFileToPublish)"
        Condition="'%(Filename)' == 'createdump' Or '%(Extension)' == '.pdb'" />
    </ItemGroup>
  </Target>"""


def write_project(
    name: str,
    *,
    sources: str = "",
    refs: tuple[str, ...] = (),
    packages: tuple[str, ...] = (),
    port: bool = False,
    properties: str = "",
    items: str = "",
    extra: str = "",
    natives: tuple[str, ...] = (),
) -> None:
    def symbol(project: str) -> str:
        return "BUILD_" + project.upper().replace(".", "_").replace("-", "_")

    defines = symbol(name)
    if port:
        sources = "Wpf"
        if name == "Platform":
            sources += " Compat"
            defines += ";BUILD_DRAWING"
    native_symbols = ";".join(map(symbol, (name, *natives)))
    body = [
        '<Project Sdk="Microsoft.NET.Sdk">',
        PORT_PROPS if port else "",
        "<PropertyGroup>",
        f"<DefineConstants>$(DefineConstants);{defines}</DefineConstants>",
        f"<WpfNatives>{native_symbols}</WpfNatives>",
        properties,
        "</PropertyGroup>",
        "<ItemGroup>",
    ]
    for source in sources.split():
        body.append(f'<Compile Include="$(HostRoot)/{source}.cs" />')
    for ref in refs:
        flags = (
            ' Private="false" PrivateAssets="all"'
            if ref.endswith((".ForPrinting", ".ForFramework", ".ForReach", ".ForUI"))
            else ""
        )
        body.append(f'<ProjectReference Include="../{ref}/{ref}.csproj"{flags} />')
    for package in packages:
        flags = (
            ' GeneratePathProperty="true" PrivateAssets="all"'
            if name == "Platform" and package == "System.Drawing.Common"
            else ""
        )
        body.append(f'<PackageReference Include="{package}"{flags} />')
    body += [items, "</ItemGroup>", extra, "</Project>"]
    folder = PROJECTS / name
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.csproj").write_text("\n".join(body), encoding="utf-8")


def generate_projects() -> None:
    PROJECTS.mkdir(parents=True, exist_ok=True)
    (PROJECTS / "global.json").write_text(
        json.dumps({"sdk": {"version": "10.0.405", "rollForward": "disable"}}),
        encoding="utf-8",
    )
    for name, key in PUBLIC_KEYS.items():
        (PROJECTS / f"{name}.snk").write_bytes(bytes.fromhex(key))
    (PROJECTS / "Assets").mkdir(exist_ok=True)
    for name, png in ICONS.items():
        (PROJECTS / "Assets" / f"{name}.png").write_bytes(bytes.fromhex(png))
    (PROJECTS / "Directory.Build.props").write_text(PROPS, encoding="utf-8")
    (PROJECTS / "Directory.Build.targets").write_text(TARGETS, encoding="utf-8")
    versions = "".join(
        f'<PackageVersion Include="{";".join(packages)}" Version="{version}" />\n'
        for version, packages in PACKAGES.items()
    )
    (PROJECTS / "Directory.Packages.props").write_text(
        "<Project><PropertyGroup><ManagePackageVersionsCentrally>true</ManagePackageVersionsCentrally></PropertyGroup><ItemGroup>"
        + versions
        + "</ItemGroup></Project>",
        encoding="utf-8",
    )
    write_project(
        "BuildTools",
        sources="BuildTools",
        packages=("Mono.Cecil",),
        properties="<OutputType>Exe</OutputType><NoWarn>$(NoWarn);MSB3277</NoWarn>",
        items="""
    <Reference Include="Microsoft.CodeAnalysis" HintPath="$(RoslynTargetsPath)/bincore/Microsoft.CodeAnalysis.dll" />
    <Reference Include="Microsoft.CodeAnalysis.CSharp" HintPath="$(RoslynTargetsPath)/bincore/Microsoft.CodeAnalysis.CSharp.dll" />""",
    )
    write_project("Microsoft.Win32.Registry", sources="Compat", extra=FACADE)
    write_project(
        "System",
        sources="Compat",
        refs=("System.Windows.Extensions", "Platform"),
        packages=(
            "System.CodeDom",
            "System.Security.Permissions",
            "System.Configuration.ConfigurationManager",
            "System.Diagnostics.PerformanceCounter",
            "Microsoft.Win32.SystemEvents",
            "System.IO.Ports",
            "Microsoft.CodeAnalysis.CSharp",
        ),
        extra=FACADE,
    )
    write_project(
        "System.Drawing",
        sources="Compat",
        refs=("System.Windows.Forms",),
        packages=("System.Drawing.Common",),
        extra=FACADE,
    )
    write_project(
        "System.ServiceModel",
        sources="Compat",
        packages=(
            "System.ServiceModel.Http",
            "System.ServiceModel.NetTcp",
            "System.ServiceModel.NetNamedPipe",
            "System.ServiceModel.Primitives",
            "System.ServiceModel.NetFramingBase",
        ),
        properties="<FacadeOfAll>true</FacadeOfAll>",
        extra=FACADE,
    )
    write_project("System.Web", sources="Compat", extra=FACADE)
    write_project(
        "System.Web.Extensions",
        sources="Compat",
        properties="<AssemblyVersion>4.0.0.0</AssemblyVersion>",
    )
    write_project(
        "System.Windows.Extensions",
        sources="Compat",
        refs=("Platform",),
        properties="""
<AssemblyVersion>10.0.0.0</AssemblyVersion>
<RootNamespace></RootNamespace>
<SignAssembly>true</SignAssembly>
<PublicSign>true</PublicSign>
<AssemblyOriginatorKeyFile>$(ArtifactsPath)/projects/Open.snk</AssemblyOriginatorKeyFile>
<NoWarn>$(NoWarn);SYSLIB0051</NoWarn>""",
    )
    write_project(
        "System.Windows.Forms",
        sources="Compat",
        refs=(
            "Platform",
            "WindowsBase",
            "PresentationCore",
            "PresentationFramework",
            "ReachFramework",
            "System.Printing",
        ),
        packages=("System.Drawing.Common",),
        properties="""
<AssemblyVersion>10.0.0.0</AssemblyVersion>
<RootNamespace>System.Windows.Forms</RootNamespace>
<NoWarn>$(NoWarn);CA1416</NoWarn>""",
        items='<InternalsVisibleTo Include="WindowsFormsIntegration" />',
    )
    write_project(
        "WindowsFormsIntegration",
        sources="Compat",
        refs=("System.Windows.Forms",),
        properties="""
<AssemblyVersion>10.0.0.0</AssemblyVersion>
<RootNamespace>System.Windows.Forms.Integration</RootNamespace>""",
    )
    write_project(
        "mscorlib",
        sources="Compat",
        refs=("Platform",),
        packages=("System.Security.Permissions",),
        extra=FACADE,
    )
    write_project(
        "Accessibility",
        port=True,
        properties="<AssemblyVersion>4.0.0.0</AssemblyVersion>",
    )
    write_project(
        "DirectWriteForwarder",
        port=True,
        refs=("Platform", "Accessibility", "WindowsBase"),
        properties="""
<WarningLevel>9999</WarningLevel>
<ImplicitUsings>enable</ImplicitUsings>
<Nullable>enable</Nullable>""",
    )
    write_project(
        "Platform",
        port=True,
        refs=("Accessibility",),
        packages=(
            "HarfBuzzSharp",
            "HarfBuzzSharp.NativeAssets.Linux",
            "SkiaSharp",
            "SkiaSharp.NativeAssets.Linux",
            "System.Drawing.Common",
        ),
        properties="""
<AssemblyName>AppHost.Platform</AssemblyName>
<Nullable>enable</Nullable>
<ImplicitUsings>enable</ImplicitUsings>
<WarningLevel>9999</WarningLevel>
<GenerateDependencyFile>true</GenerateDependencyFile>
<NoWarn>$(NoWarn);CA1401;CA1416;CS0649</NoWarn>""",
        extra=PATCH_DRAWING,
    )
    write_project(
        "PresentationCore",
        port=True,
        refs=(
            "Platform",
            "Accessibility",
            "System.Xaml",
            "WindowsBase",
            "DirectWriteForwarder",
            "UIAutomationTypes",
            "UIAutomationProvider",
            "System.Windows.Input.Manipulations",
            "System.Windows.Extensions",
        ),
        packages=(
            "SkiaSharp",
            "System.Configuration.ConfigurationManager",
            "System.IO.Packaging",
        ),
        properties="""
<WpfProject>PresentationCore/PresentationCore.csproj</WpfProject>
<WpfStrings>Resources/Strings.resx</WpfStrings>
<WpfStringsClass>MS.Internal.PresentationCore.SR</WpfStringsClass>
<DefineConstants>$(DefineConstants);CORE_NATIVEMETHODS;PRESENTATION_CORE;COMMONDPS</DefineConstants>""",
        items='<EmbeddedResource Include="$(WpfSources)PresentationCore/System/Windows/Media/Resources/ColorProfiles/ColorProfiles.resx" ManifestResourceName="ColorProfiles" WithCulture="false" Type="Resx" />',
        natives=("WindowsBase",),
    )
    write_project(
        "PresentationFramework",
        port=True,
        refs=(
            "Platform",
            "Accessibility",
            "DirectWriteForwarder",
            "System.Xaml",
            "WindowsBase",
            "UIAutomationTypes",
            "UIAutomationProvider",
            "PresentationCore",
            "System.Printing",
            "ReachFramework",
            "PresentationUI.ForFramework",
            "System.Windows.Extensions",
        ),
        packages=("System.Configuration.ConfigurationManager", "System.IO.Packaging"),
        properties="""
<WpfProject>PresentationFramework/PresentationFramework.csproj</WpfProject>
<WpfStrings>Resources/Strings.resx</WpfStrings>
<WpfStringsClass>System.Windows.SR</WpfStringsClass>
<DefineConstants>$(DefineConstants);FRAMEWORK_NATIVEMETHODS;COMMONDPS;PRESENTATIONFRAMEWORK_ONLY;PRESENTATIONFRAMEWORK;RIBBON_IN_FRAMEWORK</DefineConstants>""",
        items="""
<EmbeddedResource Include="$(WpfSources)PresentationFramework/Resources/win32res/split.cur" LogicalName="split.cur" WithCulture="false" Type="Non-Resx" />
<EmbeddedResource Include="$(WpfSources)PresentationFramework/Resources/win32res/splitopen.cur" LogicalName="splitopen.cur" WithCulture="false" Type="Non-Resx" />""",
        natives=("WindowsBase", "PresentationCore"),
    )
    write_project(
        "PresentationUI",
        port=True,
        refs=(
            "Platform",
            "Accessibility",
            "System.Xaml",
            "WindowsBase",
            "UIAutomationTypes",
            "UIAutomationProvider",
            "PresentationCore",
            "System.Printing",
            "ReachFramework",
            "PresentationFramework",
        ),
        properties="""
<WpfProject>PresentationUI/PresentationUI.csproj</WpfProject>
<WpfSourceList>none</WpfSourceList>
<WpfStrings>Resources/Strings.resx</WpfStrings>
<WpfStringsClass>System.Windows.TrustUI.SR</WpfStringsClass>
<WpfMarkup>true</WpfMarkup>
<DefineConstants>$(DefineConstants);PRESENTATIONUI</DefineConstants>""",
        items="""
<Compile Include="$(WpfSources)Common/src/System/SR.cs" />
<Compile Include="$(WpfSources)Shared/RefAssemblyAttrs.cs" />
<Compile Include="$(WpfSources)PresentationUI/OtherAssemblyAttrs.cs" Link="OtherAssemblyAttrs.cs" />
<Compile Include="$(WpfSources)PresentationUI/PresentationUIStyleResources.cs" />
<Compile Include="$(WpfSources)PresentationUI/MS/Internal/Documents/FindToolBar.xaml.cs" Link="MS/Internal/Documents/FindToolBar.xaml.cs" />
<Compile Include="$(WpfSources)PresentationUI/MS/Internal/Documents/Application/DocumentApplicationState.cs" />
<Page Include="$(WpfSources)PresentationUI/MS/Internal/Documents/FindToolBar.xaml" Link="MS/Internal/Documents/FindToolBar.xaml" Generator="MSBuild:Compile" />
<Page Include="$(WpfSources)PresentationUI/Themes/Generic.xaml;$(WpfSources)PresentationUI/Themes/Aero2.NormalColor.xaml" Link="themes/%(Filename)%(Extension)" Generator="MSBuild:Compile" />""",
    )
    write_project(
        "ReachFramework",
        port=True,
        refs=(
            "Platform",
            "Accessibility",
            "DirectWriteForwarder",
            "System.Xaml",
            "WindowsBase",
            "UIAutomationTypes",
            "UIAutomationProvider",
            "PresentationCore",
            "System.Printing.ForReach",
            "PresentationFramework.ForReach",
        ),
        packages=("System.Security.Cryptography.Xml", "System.IO.Packaging"),
        properties="""
<WpfProject>ReachFramework/ReachFramework.csproj</WpfProject>
<WpfStrings>Resources/Strings.resx</WpfStrings>
<WpfStringsClass>System.Windows.Xps.SR</WpfStringsClass>
<DefineConstants>$(DefineConstants);REACHFRAMEWORK</DefineConstants>""",
        items='<EmbeddedResource Include="$(WpfSources)System.Printing/Resources/System.Printing.resx" LogicalName="System.Printing.resources" />',
    )
    write_project(
        "System.Printing",
        port=True,
        refs=(
            "Platform",
            "System.Xaml",
            "WindowsBase",
            "UIAutomationTypes",
            "UIAutomationProvider",
            "PresentationCore",
            "ReachFramework",
            "PresentationFramework.ForPrinting",
        ),
        packages=("System.IO.Packaging",),
        properties="""
<Nullable>enable</Nullable>
<WarningLevel>4</WarningLevel>
<NoWarn>$(NoWarn);CS8600;CS8601;CS8602;CS8603;CS8604;CS8618;CS8625;CS8765;CS8767;CS0067;CS0672</NoWarn>""",
        items='<Compile Include="$(WpfSources)Shared/RefAssemblyAttrs.cs" />',
    )
    write_project(
        "System.Windows.Input.Manipulations",
        port=True,
        properties="""
<WpfProject>System.Windows.Input.Manipulations/System.Windows.Input.Manipulations.csproj</WpfProject>
<WpfStrings>Resources/Strings.resx</WpfStrings>
<WpfStringsClass>System.SR</WpfStringsClass>
<AssemblyOriginatorKeyFile>$(ArtifactsPath)/projects/Ecma.snk</AssemblyOriginatorKeyFile>""",
    )
    write_project(
        "System.Xaml",
        port=True,
        refs=("System.Windows.Extensions", "Platform"),
        packages=("System.Security.Permissions",),
        properties="""
<WpfProject>System.Xaml/System.Xaml.csproj</WpfProject>
<WpfStrings>Resources/Strings.resx</WpfStrings>
<WpfStringsClass>System.SR</WpfStringsClass>
<DefineConstants>$(DefineConstants);OLDRESOURCES;SYSTEM_XAML</DefineConstants>
<Nullable>enable</Nullable>
<AssemblyOriginatorKeyFile>$(ArtifactsPath)/projects/Ecma.snk</AssemblyOriginatorKeyFile>""",
    )
    write_project(
        "UIAutomationProvider",
        port=True,
        refs=("Platform", "Accessibility", "WindowsBase", "UIAutomationTypes"),
        properties="""
<WpfProject>UIAutomation/UIAutomationProvider/UIAutomationProvider.csproj</WpfProject>
<WpfStrings>Resources/Strings.resx</WpfStrings>
<WpfStringsClass>MS.Internal.Automation.SR</WpfStringsClass>
<DefineConstants>$(DefineConstants);AUTOMATION</DefineConstants>""",
    )
    write_project(
        "UIAutomationTypes",
        port=True,
        refs=("Platform", "Accessibility", "WindowsBase"),
        properties="""
<WpfProject>UIAutomation/UIAutomationTypes/UIAutomationTypes.csproj</WpfProject>
<WpfStrings>Resources/Strings.resx</WpfStrings>
<WpfStringsClass>System.SR</WpfStringsClass>
<DefineConstants>$(DefineConstants);UIAUTOMATIONTYPES</DefineConstants>""",
    )
    write_project(
        "WindowsBase",
        port=True,
        refs=("Platform", "Accessibility", "System.Xaml", "System.Windows.Extensions"),
        packages=(
            "SkiaSharp",
            "System.Diagnostics.EventLog",
            "System.Security.Cryptography.Xml",
            "System.Configuration.ConfigurationManager",
            "System.IO.Packaging",
            "System.Security.Permissions",
        ),
        properties="""
<WpfProject>WindowsBase/WindowsBase.csproj</WpfProject>
<WpfStrings>Resources/Strings.resx</WpfStrings>
<WpfStringsClass>MS.Internal.WindowsBase.SR</WpfStringsClass>
<DefineConstants>$(DefineConstants);BASE_NATIVEMETHODS;WINDOWS_BASE</DefineConstants>""",
    )

    base = (
        "System.Xaml",
        "WindowsBase",
        "UIAutomationTypes",
        "UIAutomationProvider",
        "PresentationCore",
    )
    cycles: dict[str, tuple[str, ...]] = {
        "PresentationFramework.ForPrinting": (
            "../cycle-breakers/PresentationFramework/System.Windows.Documents.FixedDocument.cs",
            "../cycle-breakers/PresentationFramework/System.Windows.Documents.FixedDocumentSequence.cs",
            "../cycle-breakers/PresentationFramework/System.Windows.Documents.FixedPage.cs",
            "../cycle-breakers/PresentationFramework/System.Windows.Controls.PageRange.cs",
            "../cycle-breakers/PresentationFramework/System.Windows.Controls.PageRangeSelection.cs",
            "../cycle-breakers/PresentationFramework/System.Windows.Documents.Serialization.Delegates.cs",
            "../cycle-breakers/PresentationFramework/System.Windows.Documents.Serialization.SerializerWriter.cs",
            "../cycle-breakers/PresentationFramework/System.Windows.Documents.Serialization.SerializerWriterCollator.cs",
        ),
        "PresentationFramework.ForReach": (
            "../cycle-breakers/PresentationFramework/PresentationFramework.cs",
        ),
        "PresentationFramework.ForUI": (
            "../cycle-breakers/PresentationFramework/System.Windows.Controls.DocumentViewer.cs",
            "../cycle-breakers/PresentationFramework/System.Windows.Controls.ToolBar.cs",
        ),
        "PresentationUI.ForFramework": (
            "../cycle-breakers/PresentationUI/PresentationUI.cs",
            "../cycle-breakers/PresentationUI/PresentationUI.internals.cs",
            "Shared/RefAssemblyAttrs.cs",
        ),
        "ReachFramework.ForFramework": (
            "../cycle-breakers/ReachFramework/System.Printing.PrintTicket.cs",
            "../cycle-breakers/ReachFramework/System.Windows.Xps.Serialization.PrintTicketLevel.cs",
            "Shared/RefAssemblyAttrs.cs",
        ),
        "ReachFramework.ForPrinting": (
            "../cycle-breakers/ReachFramework/System.Printing.PrintTicket.cs",
            "../cycle-breakers/ReachFramework/System.Printing.PrintTicketScope.cs",
            "../cycle-breakers/ReachFramework/System.Printing.PrintCapabilities.cs",
            "../cycle-breakers/ReachFramework/System.Printing.ValidationResult.cs",
            "../cycle-breakers/ReachFramework/System.Windows.Xps.Packaging.PackagingProgressEventArgs.cs",
            "../cycle-breakers/ReachFramework/System.Windows.Xps.Packaging.XpsDocument.cs",
            "Shared/RefAssemblyAttrs.cs",
        ),
        "System.Printing.ForFramework": (
            "../cycle-breakers/System.Printing/System.Printing.PrintQueue.cs",
            "Shared/RefAssemblyAttrs.cs",
        ),
        "System.Printing.ForReach": (
            "System.Printing/ref/System.Printing.cs",
            "System.Printing/ref/System.Printing.internals.cs",
            "Shared/RefAssemblyAttrs.cs",
        ),
    }
    dependencies = {
        "PresentationFramework.ForPrinting": (
            "System.Printing.ForFramework",
            "ReachFramework.ForFramework",
        ),
        "PresentationFramework.ForReach": (
            "ReachFramework.ForFramework",
            "System.Printing.ForFramework",
        ),
        "PresentationUI.ForFramework": ("PresentationFramework.ForUI",),
        "System.Printing.ForReach": (
            "PresentationFramework.ForPrinting",
            "ReachFramework.ForPrinting",
        ),
    }

    for name, files in cycles.items():
        assembly = name.split(".For")[0]
        write_project(
            name,
            port=True,
            refs=(*base, *dependencies.get(name, ())),
            properties=f"<AssemblyName>{assembly}</AssemblyName><PackageId>{name}</PackageId>",
            items="".join(
                f'<Compile Include="$(WpfSources){path}" />' for path in files
            ),
        )
    for name in EXTENSIONS:
        drawing = name.endswith("Drawing")
        write_project(
            name,
            port=True,
            refs=(
                "System.Xaml",
                "WindowsBase",
                "PresentationCore",
                "PresentationFramework",
            )
            + (("Platform",) if drawing else ()),
            packages=("System.Drawing.Common",) if drawing else (),
            properties=f"""<WpfProject>Extensions/{name}/{name}.csproj</WpfProject>
            <AssemblyOriginatorKeyFile>$(ArtifactsPath)/projects/Ecma.snk</AssemblyOriginatorKeyFile>""",
        )
    for theme in THEMES:
        name = "PresentationFramework." + theme
        shared = "DataGridHeaderBorder PlatformCulture SystemDropShadowChrome KnownTypeHelper"
        if theme == "Classic":
            shared += " ProgressBarBrushConverter"
            specific = "ClassicBorderDecorator DataGridHeaderBorder"
        else:
            specific = "ScrollChrome ScrollGlyph ButtonChrome ListBoxChrome BulletChrome ProgressBarHighlightConverter DataGridHeaderBorder"
        files = '<Compile Include="$(WpfSources)Shared/RefAssemblyAttrs.cs" />'
        for directory, classes in (("Shared", shared), (name, specific)):
            files += "".join(
                f'<Compile Include="$(WpfSources)Themes/{directory}/Microsoft/Windows/Themes/{c}.cs" />'
                for c in classes.split()
            )
        folder = "themes" if theme == "Aero" else "Themes"
        page = theme + ("" if theme == "Classic" else ".NormalColor") + ".xaml"
        write_project(
            name,
            port=True,
            refs=(*base, "PresentationFramework", "PresentationUI"),
            properties=f"<WpfMarkup>true</WpfMarkup><DefineConstants>$(DefineConstants);THEME_{theme.upper()}</DefineConstants>",
            items=files
            + f'<Page Include="$(WpfSources)Themes/{name}/{folder}/{page}" Link="Themes/{page}" Generator="MSBuild:Compile" />',
        )
    write_project(
        "System.Windows.Controls.Ribbon",
        port=True,
        refs=(
            *base,
            "Platform",
            "PresentationFramework",
            "PresentationFramework.Classic",
        ),
        natives=("WindowsBase",),
        properties="""
<WpfProject>System.Windows.Controls.Ribbon/System.Windows.Controls.Ribbon.csproj</WpfProject>
<WpfStrings>Resources/Strings.resx</WpfStrings>
<WpfStringsClass>Microsoft.Windows.Controls.SR</WpfStringsClass>
<WpfMarkup>true</WpfMarkup>
<DefineConstants>$(DefineConstants);RIBBON_IN_FRAMEWORK</DefineConstants>
<AssemblyOriginatorKeyFile>$(ArtifactsPath)/projects/Ecma.snk</AssemblyOriginatorKeyFile>""",
        items="""
<Page Include="$(WpfSources)System.Windows.Controls.Ribbon/Themes/*.xaml" Link="Themes/%(Filename)%(Extension)" Generator="MSBuild:Compile" />
<Resource Include="$(WpfSources)System.Windows.Controls.Ribbon/Images/*.png" Link="Images/%(Filename)%(Extension)" />""",
    )
    write_project(
        "Icons",
        refs=PORT,
        properties="""<!-- Apps bind to this assembly name and resource paths. -->
        <AssemblyName>Knx.Ets.UI.ParameterDialog</AssemblyName>
        <AssemblyVersion>6.3.0.0</AssemblyVersion>""",
        items='<Resource Include="$(ArtifactsPath)/projects/Assets/*.png" Link="Assets/%(Filename)%(Extension)" />',
        extra=MARKUP,
    )
    runtime_packages = (
        "System.Data.SqlClient",
        "System.Drawing.Common",
        "System.Configuration.ConfigurationManager",
        "System.CodeDom",
        "System.Diagnostics.PerformanceCounter",
        "System.Management",
        "System.Runtime.Caching",
        "System.Runtime.Serialization.Formatters",
        "System.Security.Cryptography.Pkcs",
        "System.Security.Permissions",
        "System.ServiceProcess.ServiceController",
        "System.ServiceModel.Http",
        "System.ServiceModel.NetTcp",
        "System.ServiceModel.NetNamedPipe",
        "Microsoft.Win32.SystemEvents",
        "System.IO.Ports",
        "Mono.Cecil",
        "Microsoft.Bcl.HashCode",
        "System.ComponentModel.Composition",
        "Microsoft.CodeAnalysis.CSharp",
        "Avalonia",
        "Avalonia.Desktop",
        "Jint",
    )

    stand_ins = "".join(
        f'<StandIn Include="../{name}/{name}.csproj" />' for name in FACADES
    )
    write_project(
        "Launcher",
        sources="Runtime Sdk",
        refs=(
            *PORT,
            "Icons",
            "Platform",
            "System.Windows.Forms",
            "WindowsFormsIntegration",
            "System.Windows.Extensions",
            "System.Web.Extensions",
        ),
        packages=runtime_packages,
        properties="<AllowUnsafeBlocks>true</AllowUnsafeBlocks><NoWarn>$(NoWarn);CS1701;CS1702;CS0672</NoWarn>",
        items=stand_ins,
        extra=LAUNCHER,
    )
    write_project(
        "TestApp",
        sources="TestApp",
        refs=(*PORT, "System.Windows.Forms", "Platform"),
        items="""<Reference Include="config-app-host" HintPath="$(HostAssembly)" />
        <Page Include="$(HostRoot)/Panel.xaml" Link="Panel.xaml" />""",
        extra=MARKUP,
    )


def fetch_wpf() -> None:
    source = HOST / "upstream/wpf"
    if not (source / ".git").is_dir():
        subprocess.run(["git", "init", "-q", source], check=True)
    git = ["git", "-C", str(source)]
    current = subprocess.run(
        [*git, "rev-parse", "--verify", "HEAD"], capture_output=True, text=True
    )
    if current.returncode:
        subprocess.run(
            [*git, "fetch", "--depth", "1", "https://github.com/dotnet/wpf", WPF],
            check=True,
        )
        subprocess.run([*git, "checkout", "--detach", WPF], check=True)
    elif current.stdout.strip() != WPF:
        raise ValueError("Unexpected WPF checkout")


def executable(folder: Path) -> Path:
    return folder / ("config-app-host.exe" if os.name == "nt" else "config-app-host")


def build(rid: str, out: Path, *, cross: bool = False, shared: bool = False) -> None:
    fetch_wpf()
    generate_projects()
    subprocess.run(
        ["dotnet", "build", "BuildTools", "-c", "Release"], cwd=PROJECTS, check=True
    )
    subprocess.run(
        [
            "dotnet",
            "publish",
            "Launcher",
            "-c",
            "Release",
            "-r",
            rid,
            "--no-self-contained" if shared else "--self-contained",
            "-p:RuntimeFrameworkVersion=10.0.16",
            "-o",
            str(out),
        ],
        cwd=PROJECTS,
        check=True,
    )
    subprocess.run(
        ["dotnet", TOOLS, "forward", out, *CONTRACTS], cwd=PROJECTS, check=True
    )
    if rid == "osx-arm64":
        for path in (executable(out), *out.rglob("*.dylib")):
            if subprocess.run(
                ["codesign", "--verify", path], capture_output=True
            ).returncode:
                subprocess.run(["codesign", "--force", "--sign", "-", path], check=True)
    if not cross:
        subprocess.run([executable(out), "--check"], check=True, timeout=90)


def check_app(out: Path) -> None:
    subprocess.run(
        [
            "dotnet",
            "build",
            "TestApp",
            "-c",
            "Release",
            f"-p:HostAssembly={out / 'config-app-host.dll'}",
        ],
        cwd=PROJECTS,
        check=True,
    )
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        device = "P-0001-0_DI-1"
        program = "M-00FA_A-0007-01-0000"
        hardware = "M-00FA_H-1-1_HP-1"
        with zipfile.ZipFile(folder / "test.etsapp", "w") as app:
            app.write(HOST / "artifacts/bin/TestApp/release/TestApp.dll", "TestApp.dll")
            app.writestr("help.txt", "Test help")
            app.writestr(
                "AddInManifest.xml",
                f'<Knxapp AppId="TEST-1" AddInAssembly="TestApp.dll"><Configuration SubscribeToProjectOpenedEvent="true" SubscribeToProjectClosingEvent="true"/><HelpFiles><HelpFile Name="help.txt"/></HelpFiles><DeviceConfiguration><ApplicationProgram Id="{program}"/></DeviceConfiguration></Knxapp>',
            )

        def xml(content: str) -> str:
            return f'<KNX xmlns="http://knx.org/xml/project/20">{content}</KNX>'

        def product(content: str) -> str:
            return xml(
                f'<ManufacturerData><Manufacturer RefId="M-00FA">{content}</Manufacturer></ManufacturerData>'
            )

        with zipfile.ZipFile(folder / "in.knxproj", "w") as project:
            project.writestr(
                "knx_master.xml",
                xml(
                    '<MasterData Id="MD-1" Version="1"><MaskVersions>'
                    '<MaskVersion Id="MV-07B0" MaskVersion="1968" ManagementModel="SystemB"/>'
                    "</MaskVersions></MasterData>"
                ),
            )
            project.writestr(
                "P-0001/project.xml",
                xml(
                    '<Project Id="P-0001"><ProjectInformation Name="Example"/></Project>'
                ),
            )
            project.writestr(
                "P-0001/0.xml",
                xml(f'''<Project Id="P-0001"><Installations><Installation Id="P-0001-0">
                <Topology><Area Address="1"><Line Address="1" MediumTypeRefId="MT-0">
                <DeviceInstance Id="{device}" Address="1" Hardware2ProgramRefId="{hardware}" ProductRefId="M-00FA_H-1-1_P-1"/>
                <DeviceInstance Id="P-0001-0_DI-2" Address="0" CommunicationPartLoaded="true" Hardware2ProgramRefId="{hardware}" ProductRefId="M-00FA_H-1-1_P-1"/>
                <DeviceInstance Id="P-0001-0_DI-3" Address="3" MediumConfigLoaded="true" Hardware2ProgramRefId="M-00FA_H-2_HP-1" ProductRefId="M-00FA_H-2_P-1"/>
                <DeviceInstance Id="P-0001-0_DI-4" Address="4" Hardware2ProgramRefId="M-00FA_H-3_HP-1" ProductRefId="M-00FA_H-3_P-1"/>
                </Line></Area></Topology></Installation></Installations></Project>'''),
            )
            project.writestr(
                "M-00FA/Hardware.xml",
                product(f'''<Hardware><Hardware Id="M-00FA_H-1-1">
                <Products><Product Id="M-00FA_H-1-1_P-1" Text="Example"/></Products>
                <Hardware2Programs><Hardware2Program Id="{hardware}">
                <ApplicationProgramRef RefId="{program}"/></Hardware2Program></Hardware2Programs>
                </Hardware><Hardware Id="M-00FA_H-2" IsIPEnabled="true">
                <Products><Product Id="M-00FA_H-2_P-1" Text="Network"/></Products>
                <Hardware2Programs><Hardware2Program Id="M-00FA_H-2_HP-1">
                <ApplicationProgramRef RefId="{program}"/></Hardware2Program></Hardware2Programs>
                </Hardware><Hardware Id="M-00FA_H-3">
                <Products><Product Id="M-00FA_H-3_P-1" Text="Passive"/></Products>
                <Hardware2Programs><Hardware2Program Id="M-00FA_H-3_HP-1"/></Hardware2Programs>
                </Hardware></Hardware>'''),
            )
            project.writestr(
                f"M-00FA/{program}.xml",
                product(
                    f'<ApplicationPrograms><ApplicationProgram Id="{program}" Name="Example" '
                    'ProgramType="ApplicationProgram" MaskVersion="MV-07B0"><Static><Code>'
                    '<AbsoluteSegment Id="S-1" Address="256" Size="2"><Data>AQI=</Data>'
                    "<Mask>/wA=</Mask></AbsoluteSegment></Code></Static><Dynamic/>"
                    "</ApplicationProgram></ApplicationPrograms>"
                ),
            )
            project.writestr("M-00FA/Baggages/legacy-x.png", b"old")
            project.writestr("M-00FA/Baggages/新.png", b"new")
        archive = folder / "in.knxproj"
        archive.write_bytes(
            archive.read_bytes().replace(
                b"legacy-x.png", "legacy-ä.png".encode("cp437")
            )
        )
        job = folder / "job.json"
        result = folder / "result.json"
        job.write_text(
            json.dumps(
                dict(
                    run_id="test",
                    device=device,
                    app=str(folder / "test.etsapp"),
                    project=str(folder / "in.knxproj"),
                    out=str(folder / "out.knxproj"),
                    result=str(result),
                    data=str(folder / "data"),
                    language="en-US",
                    labels={},
                )
            ),
            encoding="utf-8",
        )
        process = subprocess.run([executable(out), "--check", "--job", job], timeout=90)
        record = json.loads(result.read_bytes())
        if process.returncode or record != dict(
            run_id="test",
            device=device,
            app_id="TEST-1",
            status="unchanged",
            changes=0,
            error=None,
        ):
            raise ValueError(f"Test app check failed: {record}")
        if (out / "createdump").exists():
            raise ValueError("Unexpected dump helper")
        (extracted,) = folder.rglob("TestApp.dll")
        extracted.write_bytes(b"changed")
        if extracted.is_relative_to(folder / "data"):
            raise ValueError("Shared app extraction")
        failed = subprocess.run(
            [executable(out), "--test-app", "--job", job],
            cwd=folder,
            env=os.environ | {"CONFIG_APP_TEST_DISPOSE": "1"},
            timeout=90,
        )
        if (
            not failed.returncode
            or json.loads(result.read_bytes())["status"] != "error"
            or (folder / "out.knxproj").exists()
        ):
            raise ValueError("Partial result after failed disposal")
        events = folder / "events.txt"
        for veto in (True, False):
            events.write_text("")
            subprocess.run(
                [executable(out), "--test-app", "--job", job],
                cwd=folder,
                env=os.environ
                | {
                    "CONFIG_APP_TEST_STAYS": str(int(veto)),
                    "CONFIG_APP_TEST_SAVE": "1",
                    "CONFIG_APP_TEST_IMAGE": "1",
                },
                check=True,
                timeout=90,
            )
            if (
                events.read_text() != "opened closing "
                or json.loads(result.read_bytes())["status"]
                != ("canceled" if veto else "saved")
                or (folder / "out.knxproj").exists() == veto
            ):
                raise ValueError("Unexpected save decision")
        with zipfile.ZipFile(folder / "out.knxproj") as saved:
            for name, content in (("legacy-ä.png", b"old"), ("新.png", b"new")):
                if saved.read(f"M-00FA/Baggages/{name}") != content:
                    raise ValueError(f"Changed archive entry {name}")
            target = ET.fromstring(saved.read("P-0001/0.xml")).find(
                ".//{*}DeviceInstance"
            )
            if (
                len(
                    ET.fromstring(saved.read("P-0001/0.xml")).findall(
                        ".//{*}DeviceInstance"
                    )
                )
                != 4
            ):
                raise ValueError("Missing devices")
            if target is None or target.get("Description") != "Test change":
                raise ValueError("Missing panel edit")
        actions = [
            [],
            ["set 2 = ignored"],
            ["set 3 = ignored"],
            ["set 1 = Example"],
            [],
            ['press "Help"'],
            ["press 4"],
            ["press 4", "leave"],
        ]
        check = subprocess.run(
            [executable(out), "--test-panel", "--job", job],
            cwd=folder,
            input="".join(
                json.dumps(
                    dict(
                        id=i,
                        actions=a,
                        read="5" if i == 4 else "all",
                        expires=1 if i == 6 else 0,
                    )
                )
                + "\n"
                for i, a in enumerate(actions)
            ),
            stdout=subprocess.PIPE,
            text=True,
            timeout=90,
            check=True,
        )
        ready, *answers = [json.loads(line) for line in check.stdout.splitlines()]
        if (
            not ready.get("ready")
            or [a["state"] for a in answers]
            != [
                "open",
                "refused",
                "refused",
                "open",
                "open",
                "open",
                "refused",
                "closing",
            ]
            or "5 button" not in answers[4]["panel"]
            or not answers[5]["held"]
            or answers[6]["completed"]
            or "private marker" in check.stdout
            or "Example" not in answers[3]["panel"]
            or json.loads(result.read_bytes())["status"] != "saved"
        ):
            raise ValueError("Panel control check failed")
        with zipfile.ZipFile(folder / "in.knxproj") as original:
            files = {key: original.read(key) for key in original.namelist()}
        files["P-0001/0.xml"] = files["P-0001/0.xml"].replace(
            b'_P-1"/>',
            b'_P-1"><ComObjectInstanceRefs><ComObjectInstanceRef RefId="O-1" ChannelId="CH-1"/><ComObjectInstanceRef RefId="O-1" ChannelId="CH-2"/></ComObjectInstanceRefs></DeviceInstance>',
            1,
        )
        with zipfile.ZipFile(folder / "in.knxproj", "w") as repeated:
            for key, data in files.items():
                repeated.writestr(key, data)
        rejected = subprocess.run(
            [executable(out), "--check", "--job", job], timeout=90
        )
        if (
            not rejected.returncode
            or json.loads(result.read_bytes())["status"] != "error"
        ):
            raise ValueError("Ambiguous channels accepted")


def check_bundle(rid: str, bundle: Path) -> None:
    relative = Path("xknxeditor/config_app_host/_prebuilt") / rid
    source = HOST.parent / "src" / relative
    if not source.is_dir() or not any(source.iterdir()):
        print("No host artifact for", rid)
        return
    packaged = bundle / relative

    def inventory(root: Path) -> set[Path]:
        return {
            path.relative_to(root)
            for path in root.rglob("*", recurse_symlinks=True)
            if path.is_file()
        }

    files = inventory(source)
    if not files or files != inventory(packaged):
        raise ValueError("Incomplete packaged ETSApp host")
    if rid == "osx-arm64":
        for path in (
            executable(packaged),
            *(packaged / name for name in files if name.suffix == ".dylib"),
        ):
            subprocess.run(["codesign", "--verify", path], check=True)
    subprocess.run([executable(packaged), "--check"], check=True, timeout=90)
    installed = sum((packaged / name).stat().st_size for name in files)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "size.zip"
        with zipfile.ZipFile(
            path, "w", zipfile.ZIP_DEFLATED, compresslevel=6
        ) as archive:
            for name in files:
                archive.write(packaged / name, name)
        summary = f"{rid} ETSApp host in {bundle}: {installed:,} bytes installed, {path.stat().st_size:,} bytes as ZIP."
        print(summary)
        if output := os.getenv("GITHUB_STEP_SUMMARY"):
            with Path(output).open("a", encoding="utf-8") as stream:
                print(summary, file=stream)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "rid", choices=["linux-x64", "linux-arm64", "win-x64", "win-arm64", "osx-arm64"]
    )
    parser.add_argument("out", type=Path)
    parser.add_argument(
        "--cross",
        action="store_true",
        help="Run the runtime check separately on the target platform",
    )
    parser.add_argument(
        "--shared", action="store_true", help="Use the shared .NET runtime in Docker"
    )
    parser.add_argument("--test-app", action="store_true")
    parser.add_argument("--check-bundle", action="store_true")
    args = parser.parse_args()
    if args.check_bundle:
        check_bundle(args.rid, args.out.resolve())
        return
    build(args.rid, args.out.resolve(), cross=args.cross, shared=args.shared)
    if args.test_app:
        check_app(args.out.resolve())


if __name__ == "__main__":
    main()
