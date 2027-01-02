# Desktop host size and compatibility

## Source files

The count includes documentation, assets and licences. It excludes ignored build output and the WPF checkout. From the repository root, `git ls-files -co --exclude-standard -- packages/config-app-host/host/` lists the inputs. Bytes are the sum of file lengths.

| Inputs | Files before | Files after | Bytes before | Bytes after |
| --- | ---: | ---: | ---: | ---: |
| Host directory | 464 | 17 | 4,241,405 | 3,653,985 |
| C# within the host | 326 | 6 | 3,836,687 | 3,319,922 |
| Build script outside the host | 1 | 1 | 11,931 | 55,995 |
| Host and script together | 465 | 18 | 4,253,336 | 3,709,980 |

`scripts/build_config_app_host.py` generates 45 projects under `artifacts/projects`. The previous tree contained 55 project files. One `Wpf.edits` now holds the source edits and the list of excluded files in 57 sections. The launcher, project model, desktop adapter and SDK implementation share one assembly. A single build tool prepares WPF, adapts drawing and generates forwarding assemblies.

The offline host omits the bus transport, commissioning, device reads, key provisioning and download jobs. It retains device image construction and filter calculations for offline use and tracks changes to saved load flags. The synthetic app verifies the bytes and mask of a reconstructed segment. Connection availability is false and bus operations throw `NotSupportedException`.

## Published runtime

Local development measurement on Apple silicon with .NET SDK 10.0.405. Each publish went to an empty directory. Installed bytes sum file lengths. ZIP bytes include relative paths and use Deflate level 6. Both include the licences. These measurements cover the host alone. CI measures the files in each desktop bundle separately.

| Publish stage | Files | Installed bytes | ZIP bytes | Entry types resolved |
| --- | ---: | ---: | ---: | ---: |
| Baseline with entry type check | 453 | 180,973,311 | 73,097,338 | 21/21 |
| Only editor UI languages and no launcher symbols | 431 | 178,527,837 | 72,313,333 | 21/21 |
| Remove referenced project symbols and build tool metadata | 384 | 160,814,859 | 58,513,882 | 21/21 |
| Reduce project references and remove unused code | 375 | 157,670,271 | 57,657,426 | 21/21 |
| Trial with compressed single file | 18 | 74,050,818 | 55,083,015 | 20/21 |
| Separate assemblies, remove both remaining build executables | 373 | 157,421,487 | 57,595,889 | 21/21 |
| Private extraction and save checks, remove crash dump helper | 372 | 157,213,439 | 57,538,280 | 21/21 |
| Validate product data for all devices | 372 | 157,213,439 | 57,538,385 | 21/21 |
| Single panel, control over standard input and output | 372 | 157,387,519 | 57,612,744 | 21/21 |
| Offline host with generated projects and forwarders | 367 | 156,498,823 | 57,204,360 | 21/21 |
| Windowless stage and desktop host | 367 | 156,512,135 | 57,209,421 | 21/21 |

The next build with Ribbon, SQL client support and nested type forwarding has 369 files, 158,252,616 installed bytes and 57,762,317 ZIP bytes. A separate windowless test created a panel, read its controls and requested close for all 21 device packages. With matching project or product data where available, 19 produced a result. One more returned a limited panel on a minimal project but required a licensed control with product data. One needed a native database library. A returned panel can be a version notice or a prompt for an additional tool.

For each stage in the table, the runtime check ran first. A separate process then ran `--check --job` for each of 46 local packages, using a synthetic project with the first declared program when present. The check opens the project, requires a matching device and resolves the app entry type without creating the panel. All 25 packages without a device declaration were refused. The same 21 device packages loaded in the baseline and final builds. The compressed single file lost one of these packages. We keep separate assemblies. The loader and runtime compiler both use physical assembly paths. No IL trimming is enabled. These checks say nothing about interactive editing or saving.

## Container runtime

The Linux image uses the same .NET 10.0.16 runtime for the helpers and the ETSApp host. The desktop host stays self-contained. Matched builds using SDK 10.0.405 differed only by the host publish mode. The measurements below sum the compressed layer sizes from the manifest and the uncompressed layer tar lengths in bytes. Both modes passed a non-root, windowless synthetic panel round trip on each architecture. The amd64 run used emulation on Apple silicon.

| Platform | Self-contained compressed | Shared compressed | Self-contained unpacked | Shared unpacked |
| --- | ---: | ---: | ---: | ---: |
| linux/arm64 | 347,871,722 | 313,544,602 | 1,019,823,616 | 931,269,632 |
| linux/amd64 | 355,537,836 | 319,037,838 | 1,030,909,440 | 948,419,584 |

## What stays separate

- Five small DLLs in `compat/` forward the public types to the launcher, including public nested types. The earlier comparison covered 452 top-level types and 4,111 public and protected API entries. Removing the SDK, add-in views or System.AddIn forwarder individually reduced successful loads to 0/21 in each trial. Omitting either Common library alone still allowed 21/21 entry types to load. Apps reference both libraries, and the synthetic app resolves a type through each of the five DLLs.
- WPF resolves themes and icons by assembly and resource name. The synthetic app opens both PNGs through their pack URIs. Its XAML and test assembly are separate so the host loads it like an app. The load check does not exercise every theme or every dynamically loaded dependency.
- `AppHost.Platform` contains the platform and drawing adapters needed by WPF and the compatibility assemblies. Putting those adapters in the launcher would introduce a circular build dependency. The temporary projects that break cycles within WPF are build inputs only.

- Keep the full .NET runtime, Forms, drawing, printing, ReachFramework, UI automation provider and types, and the legacy framework facades. The registry facade is used by the core library facade. Keep System.Data.SqlClient, Roslyn and the service model libraries for apps that use them.
- Keep the WPF project dependencies and the data, drawing, XML and LINQ extensions loaded on demand. The default look requests Aero. WPF can select Aero2 for it and uses Classic as a fallback.
- Keep System.Windows.Controls.Ribbon, its four compiled theme dictionaries and its icons. A theme provider loads it through XAML during panel creation. An assembly reference inventory misses that dependency.
- The assembly reference inventory did not find direct references to the UI automation client, System.Windows.Presentation, WebView2, AeroLite, Fluent, Luna, Royale, Autofac or OleDb. The browser adapter and its helper, unused shell, password store and session services are excluded.
- A future app may need an omitted assembly. Repeat the load checks before changing the selection.

## Assembly references

The inventory uses only the assembly reference table from PE metadata. The 46 archives contained 1,023 managed DLL or EXE entries and 397 entries without readable managed metadata. Each count is the number of packages referencing the name at least once, including references from packaged dependencies. This includes app-supplied libraries and does not imply the host implements each name.

| Assembly | Packages | Assembly | Packages |
| --- | ---: | --- | ---: |
| Knx.Ets.Common.Resources | 23 | System.Net.Primitives | 2 |
| Knx.Ets.Common.Types | 42 | System.Net.Sockets | 5 |
| Knx.Ets.Sdk | 46 | System.Numerics | 16 |
| Knx.Ets.Sdk.AddIns.AddInViews | 46 | System.Numerics.Vectors | 8 |
| Microsoft.Bcl.AsyncInterfaces | 3 | System.ObjectModel | 3 |
| Microsoft.Bcl.HashCode | 1 | System.Printing | 6 |
| Microsoft.CodeAnalysis | 2 | System.Reflection | 3 |
| Microsoft.CodeAnalysis.CSharp | 2 | System.Reflection.Extensions | 3 |
| Microsoft.CodeAnalysis.CSharp.Scripting | 2 | System.Reflection.Metadata | 2 |
| Microsoft.CodeAnalysis.Scripting | 2 | System.Resources.ResourceManager | 3 |
| Microsoft.CSharp | 15 | System.Runtime | 3 |
| Microsoft.Extensions.DependencyInjection.Abstractions | 3 | System.Runtime.Caching | 1 |
| Microsoft.VisualBasic | 11 | System.Runtime.CompilerServices.Unsafe | 10 |
| Microsoft.Xaml.Behaviors | 2 | System.Runtime.Extensions | 3 |
| mscorlib | 46 | System.Runtime.InteropServices.RuntimeInformation | 5 |
| netstandard | 15 | System.Runtime.Loader | 2 |
| PresentationCore | 46 | System.Runtime.Remoting | 1 |
| PresentationFramework | 46 | System.Runtime.Serialization | 22 |
| ReachFramework | 9 | System.Runtime.Serialization.Primitives | 7 |
| System | 46 | System.Runtime.Serialization.Xml | 5 |
| System.AddIn | 46 | System.Security | 1 |
| System.Buffers | 8 | System.Security.Cryptography.Algorithms | 5 |
| System.Collections | 3 | System.Security.Permissions | 1 |
| System.Collections.Concurrent | 1 | System.Security.SecureString | 5 |
| System.Collections.Immutable | 3 | System.ServiceModel | 5 |
| System.ComponentModel.Composition | 5 | System.ServiceProcess | 1 |
| System.ComponentModel.DataAnnotations | 11 | System.Text.Encoding | 2 |
| System.Configuration | 6 | System.Text.Encoding.CodePages | 3 |
| System.Core | 46 | System.Text.RegularExpressions | 2 |
| System.Data | 20 | System.Threading | 3 |
| System.Data.Common | 5 | System.Threading.Overlapped | 5 |
| System.Data.DataSetExtensions | 3 | System.Threading.Tasks | 3 |
| System.Data.SQLite | 4 | System.Threading.Tasks.Extensions | 6 |
| System.Data.SQLite.EF6 | 1 | System.Transactions | 9 |
| System.Diagnostics.Contracts | 2 | System.ValueTuple | 8 |
| System.Diagnostics.Debug | 3 | System.Web | 13 |
| System.Diagnostics.StackTrace | 5 | System.Web.Extensions | 3 |
| System.Diagnostics.Tracing | 5 | System.Windows.Forms | 19 |
| System.Drawing | 26 | System.Windows.Interactivity | 7 |
| System.Dynamic.Runtime | 2 | System.Xaml | 46 |
| System.Globalization | 3 | System.Xml | 46 |
| System.Globalization.Extensions | 5 | System.Xml.Linq | 27 |
| System.IO | 2 | System.Xml.XDocument | 2 |
| System.IO.Compression | 10 | System.Xml.XmlSerializer | 2 |
| System.IO.Compression.FileSystem | 15 | System.Xml.XPath.XDocument | 5 |
| System.Linq | 3 | UIAutomationProvider | 8 |
| System.Linq.Expressions | 3 | UIAutomationTypes | 7 |
| System.Management | 5 | WindowsBase | 45 |
| System.Memory | 10 | WindowsFormsIntegration | 1 |
| System.Net.Http | 9 |  |  |
