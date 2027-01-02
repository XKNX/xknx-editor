using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;
using System.Text;
using System.Text.RegularExpressions;
using System.Xml.Linq;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

namespace AppHost.Build
{

internal static class Program
{
    static int Main(string[] args) => args[0] switch
    {
        "drawing" => Drawing.Patch(args[1..]),
        "forward" => Forward(args[1], args[2..]),
        "wpf" => Prepare(args[1..]),
        _ => throw new ArgumentException(args[0])
    };

    private static int Forward(string output, string[] contracts)
    {
        using var host = Mono.Cecil.AssemblyDefinition.ReadAssembly(Path.Combine(output, "config-app-host.dll"));
        var names = contracts.OrderByDescending(n => n.Length).ToArray();
        string? Contract(string ns) => names.FirstOrDefault(n => ns == n || ns.StartsWith(n + ".", StringComparison.Ordinal));
        foreach (var name in names)
        {
            var version = new Version(name == "System.AddIn" ? "10.0.0.0" : "6.3.0.0");
            using var facade = Mono.Cecil.AssemblyDefinition.CreateAssembly(new(name, version), name + ".dll", Mono.Cecil.ModuleKind.Dll);
            var module = facade.MainModule;
            module.AssemblyReferences.Add(host.Name);
            void Export(Mono.Cecil.TypeDefinition type, Mono.Cecil.ExportedType? parent = null)
            {
                var entry = new Mono.Cecil.ExportedType(type.Namespace, type.Name, module, host.Name)
                {
                    IsForwarder = parent == null,
                    DeclaringType = parent
                };
                module.ExportedTypes.Add(entry);
                foreach (var nested in type.NestedTypes.Where(t => t.IsNestedPublic)) Export(nested, entry);
            }
            foreach (var type in host.MainModule.Types.Where(t => t.IsPublic && Contract(t.Namespace) == name)) Export(type);
            if (module.ExportedTypes.Count == 0) throw new InvalidDataException(name);
            facade.Write(Path.Combine(output, "compat", name + ".dll"), new Mono.Cecil.WriterParameters { DeterministicMvid = true });
        }
        return 0;
    }

    private static int Prepare(string[] args)
    {
        var options = new Dictionary<string, string>();
        for (var i = 0; i + 1 < args.Length; i += 2) options[args[i].TrimStart('-')] = args[i + 1].Trim('"');
        string Option(string name) => options.GetValueOrDefault(name) ?? "";

        var root = Path.GetFullPath(Option("root"));
        Dictionary<string, string>? names = null;
        var project = Named(Path.Combine(root, Option("project").Replace('\\', '/')));
        var home = Path.GetDirectoryName(project)!;
        var into = Path.GetFullPath(Option("out"));
        var edits = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        var sections = Regex.Split(File.ReadAllText(Option("edits")).Replace("\r\n", "\n"), @"(?m)^@@ (.+)\n");
        for (int i = 1; i < sections.Length; i += 2) edits.Add(sections[i], sections[i + 1]);
        var defines = Option("defines").Split([';', ','], StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
        var name = Option("name");
        Directory.CreateDirectory(into);

        var dropped = edits["drop.txt"].Split('\n').Select(l => l.Split('#')[0].Trim()).Where(l => l.Length > 0).ToHashSet(StringComparer.OrdinalIgnoreCase);
        var known = Ours();
        var missing = new SortedSet<string>();
        var failed = false;

        var list = new List<string>();
        foreach (var file in Option("list") == "none" ? [] : Sources(project).Distinct(StringComparer.OrdinalIgnoreCase))
        {
            var path = Path.GetRelativePath(root, file).Replace('\\', '/');
            if (dropped.Contains(path) || dropped.Contains(name + ":" + path)) continue;
            if (!File.Exists(file)) continue; // The list names a few that are gone.
            var text = File.ReadAllText(file).Replace("\r\n", "\n");
            var now = AsOnWindows(Natives(Edited(text, path), path));
            if (ReferenceEquals(now, text) || now == text) { list.Add(file); continue; }
            list.Add(Put(path, now));
        }
        if (Resources() is { } made) list.Add(made);
        Pack();
        Keep(Path.Combine(into, "sources.txt"), string.Join('\n', list) + "\n");
        Keep(Path.Combine(into, "missing.txt"), string.Join('\n', missing) + "\n");
        return failed ? 1 : 0;

        void Say(string line) => Console.WriteLine(line);

        // What .NET answers in another way on other systems. Only Windows has apartments of threads: our class tells what there is elsewhere.
        // Texts keep the line ends that the apps know.
        string AsOnWindows(string text)
        {
            if (text.Contains("ApartmentState("))
                text = Regex.Replace(Regex.Replace(text, @"([\w.]+)\.GetApartmentState\(\)", "global::Portable.Apartment.Of($1)"), @"(\w+)\.SetApartmentState\(", "global::Portable.Apartment.Set($1, ");
            return text.Contains("Environment.NewLine") ? Regex.Replace(text, @"(?<![\w.])Environment\.NewLine\b", "\"\\r\\n\"") : text;
        }

        void Keep(string path, string text)
        {
            // What is the same stays as old as it is, and the compiler has nothing to do.
            if (File.Exists(path) && File.ReadAllText(path) == text) return;
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            File.WriteAllText(path, text);
        }

        // Microsoft builds on Windows only, and the project files write "MS/Internal" for a folder that is "MS/internal". Elsewhere these are two.
        string Named(string path)
        {
            path = Path.GetFullPath(path);
            if (OperatingSystem.IsWindows() || Path.Exists(path)) return path;
            names ??= Directory.EnumerateFileSystemEntries(root, "*", SearchOption.AllDirectories).DistinctBy(static f => f, StringComparer.OrdinalIgnoreCase).ToDictionary(static f => f, StringComparer.OrdinalIgnoreCase);
            return names.GetValueOrDefault(path) ?? path;
        }

        string Put(string path, string text)
        {
            var to = Path.Combine(into, path);
            Keep(to, text);
            return to;
        }

        // --- the list in the project file of Microsoft

        IEnumerable<string> Sources(string csproj)
        {
            var doc = XDocument.Load(csproj);
            var all = new List<string>();
            var standard = !doc.Descendants().Any(e => e.Name.LocalName is "EnableDefaultCompileItems" or "EnableDefaultItems" && e.Value.Trim() == "false");
            if (standard)
                all.AddRange(Directory.EnumerateFiles(home, "*.cs", SearchOption.AllDirectories)
                    .Where(f => Path.GetRelativePath(home, f).Replace('\\', '/').Split('/')[0] is not ("ref" or "obj" or "bin" or "tests")));
            foreach (var e in doc.Descendants().Where(e => e.Name.LocalName == "Compile"))
            {
                if (e.Attribute("Include") is { } add) foreach (var p in add.Value.Split(';')) all.AddRange(Expand(p));
                if (e.Attribute("Remove") is { } take) foreach (var p in take.Value.Split(';')) { var gone = Expand(p).ToHashSet(StringComparer.OrdinalIgnoreCase); all.RemoveAll(gone.Contains); }
            }
            return all;
        }

        IEnumerable<string> Expand(string pattern)
        {
            pattern = pattern.Trim().Replace("$(WpfCommonDir)", root + "/Common/").Replace("$(WpfSharedDir)", root + "/Shared/").Replace("$(WpfSourceDir)", root + "/")
                .Replace("$(MSBuildThisFileDirectory)", home + "/").Replace("$(WpfGraphicsDir)", root + "/WpfGfx/").Replace('\\', '/');
            pattern = Regex.Replace(pattern, "(?<!^)/{2,}", "/");
            if (pattern.Contains("$(") || pattern.Length == 0) { if (pattern.Length > 0) Say($"warning WS002: {pattern} is not understood"); return []; }
            var full = Path.IsPathRooted(pattern) ? pattern : home + "/" + pattern;
            if (!full.Contains('*')) return [Named(full)];
            var dir = full[..full.IndexOf('*')];
            dir = dir[..dir.LastIndexOf('/')];
            var rest = full[dir.Length..];
            dir = Named(dir);
            if (!Directory.Exists(dir)) return [];
            var rule = new Regex("^" + Regex.Escape(Path.GetFullPath(dir).Replace('\\', '/') + rest).Replace(@"\*\*/", "(.*/)?").Replace(@"\*", "[^/]*") + "$", RegexOptions.IgnoreCase);
            return Directory.EnumerateFiles(dir, "*", SearchOption.AllDirectories).Where(f => rule.IsMatch(Path.GetFullPath(f).Replace('\\', '/'))).Select(Path.GetFullPath).Order();
        }

        // --- our changes: blocks of what is there and what it becomes

        string Edited(string text, string path)
        {
            foreach (var own in new[] { "", name + "/" })
            {
                var file = own + path;
                if (!edits.TryGetValue(file, out var all)) continue;
                foreach (Match m in Regex.Matches(all, @"^<{7}[^\n]*\n(.*?)^={7}\n(.*?)^>{7}[^\n]*$", RegexOptions.Singleline | RegexOptions.Multiline))
                {
                    var (old, now) = (m.Groups[1].Value, m.Groups[2].Value);
                    var at = text.IndexOf(old, StringComparison.Ordinal);
                    var line = all.AsSpan(0, m.Index).Count('\n') + 1;
                    if (at < 0) { Say($"{file}({line}): error WS010: what is to be changed is not in {path}"); failed = true; continue; }
                    if (text.IndexOf(old, at + 1, StringComparison.Ordinal) >= 0) { Say($"{file}({line}): error WS011: what is to be changed is in {path} more than once"); failed = true; continue; }
                    text = text[..at] + now + text[(at + old.Length)..];
                }
            }
            return text;
        }

        // --- the calls into Windows

        Dictionary<(string, int), string> Ours()
        {
            var found = new Dictionary<(string, int), string>();
            var source = File.ReadAllText(Option("port"));
            foreach (var symbol in Option("natives").Split(';', StringSplitOptions.RemoveEmptyEntries))
            {
                var parse = new CSharpParseOptions(LanguageVersion.Preview, preprocessorSymbols: [symbol]);
                foreach (var m in CSharpSyntaxTree.ParseText(source, parse).GetRoot().DescendantNodes().OfType<MethodDeclarationSyntax>())
                    if (m.Parent is ClassDeclarationSyntax c && m.Modifiers.Any(SyntaxKind.StaticKeyword) && !m.Modifiers.Any(SyntaxKind.PrivateKeyword))
                        found.TryAdd(((c.Ancestors().OfType<BaseNamespaceDeclarationSyntax>().FirstOrDefault()?.Name.ToString().EndsWith(".Standard") == true ? "Standard/" : "") + c.Identifier.Text + "." + m.Identifier.Text, m.ParameterList.Parameters.Count), (c.Ancestors().OfType<BaseNamespaceDeclarationSyntax>().FirstOrDefault()?.Name + "." + c.Identifier.Text + "." + m.Identifier.Text).TrimStart('.'));
            }
            return found;
        }

        string Natives(string text, string path)
        {
            if (!text.Contains("extern") && !text.Contains("LibraryImport")) return text;
            var tree = CSharpSyntaxTree.ParseText(text, new CSharpParseOptions(LanguageVersion.Preview, preprocessorSymbols: defines));
            var changes = new List<(int From, int To, string Text)>();
            foreach (var m in tree.GetRoot().DescendantNodes().OfType<MethodDeclarationSyntax>())
            {
                var import = m.AttributeLists.SelectMany(l => l.Attributes).FirstOrDefault(a => a.Name.ToString().Split('.')[^1] is "DllImport" or "DllImportAttribute" or "LibraryImport");
                if (import?.ArgumentList == null) continue;
                var dll = Library(import.ArgumentList.Arguments[0].Expression.ToString());
                var entry = import.ArgumentList.Arguments.FirstOrDefault(a => a.NameEquals?.Name.Identifier.Text == "EntryPoint")?.Expression is LiteralExpressionSyntax s ? s.Token.ValueText : m.Identifier.Text;
                if (entry.StartsWith('#')) entry = m.Identifier.Text;
                // The attribute goes: what is left is a method as any other.
                foreach (var l in m.AttributeLists)
                {
                    if (!l.Attributes.Contains(import)) continue;
                    if (l.Attributes.Count == 1) changes.Add((l.SpanStart, l.Span.End, ""));
                    else { var i = l.Attributes.IndexOf(import); changes.Add(i + 1 < l.Attributes.Count ? (import.SpanStart, l.Attributes[i + 1].SpanStart, "") : (l.Attributes[i - 1].Span.End, import.Span.End, "")); }
                }
                foreach (var l in m.AttributeLists.Where(l => l.Target?.Identifier.Text == "return")) changes.Add((l.SpanStart, l.Span.End, ""));
                foreach (var word in m.Modifiers.Where(t => t.IsKind(SyntaxKind.ExternKeyword) || t.IsKind(SyntaxKind.PartialKeyword))) changes.Add((word.SpanStart, word.FullSpan.End, ""));
                foreach (var p in m.ParameterList.Parameters) foreach (var l in p.AttributeLists.Where(l => !l.ToString().Contains("Optional"))) changes.Add((l.SpanStart, l.Span.End, ""));
                var full = dll + "." + entry;
                var given = m.ParameterList.Parameters;
                string call;
                // The windows' chrome has a set of types of its own, and so has the namespace with the functions for them.
                if (known.TryGetValue(((path.Contains("/Standard/") ? "Standard/" : "") + full, given.Count), out var method))
                    call = $"global::{method}({string.Join(", ", given.Select(p => (p.Modifiers.FirstOrDefault(t => t.Kind() is SyntaxKind.RefKeyword or SyntaxKind.OutKeyword or SyntaxKind.InKeyword) is { RawKind: not 0 } k ? k.Text + " " : "") + p.Identifier.Text))})";
                else
                {
                    missing.Add($"{full}\t{m.ReturnType} ({string.Join(", ", given.Select(p => string.Join(' ', p.Modifiers.Select(t => t.Text).Append(p.Type!.ToString()).Append(p.Identifier.Text))))})\t{path}");
                    call = $"throw global::Portable.Missing.Call(\"{dll}\", \"{entry}\")";
                }
                // Callers ask for the last error afterwards, and there must not be one that something else has left.
                if (!call.StartsWith("throw") && m.ReturnType.ToString() != "void" && m.ReturnType is not PointerTypeSyntax && import.ArgumentList.Arguments.Any(a => a.NameEquals?.Name.Identifier.Text == "SetLastError" && a.Expression.ToString() == "true"))
                    call = $"global::Portable.Missing.NoError({call})";
                changes.Add((m.SemicolonToken.SpanStart, m.SemicolonToken.Span.End, " => " + call + ";"));
            }
            if (changes.Count == 0) return text;
            var b = new StringBuilder(text);
            foreach (var (from, to, with) in changes.OrderByDescending(c => c.From)) b.Remove(from, to - from).Insert(from, with);
            return b.ToString();
        }

        static string Library(string expression)
        {
            var n = expression.Trim('"', '@').Split('\\')[^1];
            n = n.EndsWith(".dll", StringComparison.OrdinalIgnoreCase) || n.EndsWith(".drv", StringComparison.OrdinalIgnoreCase) ? n[..^4] : n.Split('.')[^1];
            n = Regex.Replace(n, "[^A-Za-z0-9]", "");
            return n.ToLowerInvariant() switch
            {
                "user32" => "User32", "kernel32" => "Kernel32", "gdi32" => "Gdi32", "milcore" => "MilCore", "wpfgfx" => "MilCore", "windowscodecs" => "WindowsCodecs", "windowscodecsext" => "WindowsCodecs",
                "presentationnative" or "presentationnativedll" => "PresentationNative", "shell32" => "Shell32", "ole32" => "Ole32", "uxtheme" => "UxTheme", "dwmapi" => "DwmApi", "advapi32" => "Advapi32",
                var x => char.ToUpperInvariant(x[0]) + x[1..],
            };
        }

        // --- the files that lie in the assembly, under the names by which WPF looks for them

        void Pack()
        {
            var to = Path.Combine(into, name + ".g.resources");
            var files = XDocument.Load(project).Descendants().Where(e => e.Name.LocalName == "Resource" && e.Attribute("Include") != null)
                .SelectMany(e => e.Attribute("Include")!.Value.Split(';').SelectMany(Expand).Select(f => (File: f, Link: e.Elements().FirstOrDefault(x => x.Name.LocalName == "Link")?.Value ?? e.Attribute("Link")?.Value)))
                .Where(f => File.Exists(f.File)).Select(f => (f.File, Key: (f.Link ?? Path.GetRelativePath(home, f.File)).Replace('\\', '/').ToLowerInvariant())).DistinctBy(f => f.Key).OrderBy(f => f.Key, StringComparer.Ordinal).ToList();
            if (files.Count == 0) { File.Delete(to); return; }
            if (File.Exists(to) && files.All(f => File.GetLastWriteTimeUtc(f.File) < File.GetLastWriteTimeUtc(to)) && File.GetLastWriteTimeUtc(project) < File.GetLastWriteTimeUtc(to)) return;
            using var writer = new System.Resources.ResourceWriter(to);
            foreach (var (file, key) in files) writer.AddResource(key, new MemoryStream(File.ReadAllBytes(file)), closeAfterWrite: true);
        }

        // --- the texts of the messages

        string? Resources()
        {
            if (Option("resx").Length == 0) return null;
            var resx = Path.Combine(home, Option("resx"));
            var dot = Option("sr").LastIndexOf('.');
            var (space, type) = (Option("sr")[..dot], Option("sr")[(dot + 1)..]);
            var b = new StringBuilder($"#nullable disable\nnamespace {space}\n{{\n    internal static partial class {type}\n    {{\n        private static global::System.Resources.ResourceManager s_resourceManager;\n"
                + $"        internal static global::System.Resources.ResourceManager ResourceManager => s_resourceManager ??= new(\"{Option("manifest")}\", typeof({type}).Assembly);\n");
            foreach (var d in XDocument.Load(resx).Root!.Elements("data"))
            {
                var key = d.Attribute("name")!.Value;
                if (Regex.IsMatch(key, @"^[A-Za-z_]\w*$")) b.Append($"        internal static string @{key} => GetResourceString(\"{key}\");\n");
            }
            return Put("SR.Strings.cs", b.Append("    }\n}\n").ToString());
        }

    }
}

[Generator(LanguageNames.CSharp)]
public sealed class FacadeGenerator : IIncrementalGenerator
{
    private static readonly SymbolDisplayFormat Full = SymbolDisplayFormat.FullyQualifiedFormat.AddMiscellaneousOptions(SymbolDisplayMiscellaneousOptions.ExpandNullable);

    private static readonly DiagnosticDescriptor Lost = new("NETFACADE1", "A type gets lost", "{0} is in a package that is not referred to: an app would not find it any more", "Facade", DiagnosticSeverity.Warning, true);

    public void Initialize(IncrementalGeneratorInitializationContext context)
    {
        var real = context.AnalyzerConfigOptionsProvider.Select(static (o, _) => o.GlobalOptions.TryGetValue("build_property.FacadeOf", out var p) ? p : "");
        context.RegisterSourceOutput(context.CompilationProvider.Combine(real), static (c, x) => Write(c, x.Left, x.Right));
    }

    private static void Write(SourceProductionContext context, Compilation compilation, string file)
    {
        var files = file.Split(['|'], System.StringSplitOptions.RemoveEmptyEntries).Where(File.Exists).ToList();
        if (files.Count == 0) return;
        var forwards = new StringBuilder("#pragma warning disable\n");
        var rest = new StringBuilder("#pragma warning disable\nextern alias real;\n");
        foreach (var name in files.SelectMany(Passed).Distinct())
        {
            var all = compilation.GetTypesByMetadataName(name);
            var there = all.FirstOrDefault(t => !SymbolEqualityComparer.Default.Equals(t.ContainingAssembly, compilation.Assembly) && t.DeclaredAccessibility == Accessibility.Public);
            var own = all.FirstOrDefault(t => SymbolEqualityComparer.Default.Equals(t.ContainingAssembly, compilation.Assembly));
            // Tools of the compiler have some names of their own in there.
            if (there == null && (name.Contains(".AssemblyAttributesGoHere") || name.EndsWith(".SuppressMergeCheckAttribute"))) continue;
            // It is all ours.
            if (there == null && own != null) continue;
            if (there == null) { context.ReportDiagnostic(Diagnostic.Create(Lost, Location.None, name)); continue; }
            if (own == null) forwards.Append("[assembly: global::System.Runtime.CompilerServices.TypeForwardedTo(typeof(").Append((there.IsGenericType ? there.ConstructUnboundGenericType() : there).ToDisplayString(Full)).Append("))]\n");
            else if (own.IsStatic && there.IsStatic) Fill(rest, own, there);
        }
        context.AddSource("Forwards.g.cs", forwards.ToString());
        context.AddSource("Rest.g.cs", rest.ToString());
    }

    private static List<string> Passed(string file)
    {
        var names = new List<string>();
        using var pe = new PEReader(File.OpenRead(file));
        var r = pe.GetMetadataReader();
        foreach (var h in r.ExportedTypes)
        {
            var t = r.GetExportedType(h);
            if (t.Implementation.Kind != HandleKind.AssemblyReference) continue; // a type in another one comes along with that
            var ns = r.GetString(t.Namespace);
            names.Add((ns.Length > 0 ? ns + "." : "") + r.GetString(t.Name));
        }
        // A package has types itself.
        foreach (var h in r.TypeDefinitions)
        {
            var t = r.GetTypeDefinition(h);
            if ((t.Attributes & System.Reflection.TypeAttributes.VisibilityMask) != System.Reflection.TypeAttributes.Public) continue;
            var ns = r.GetString(t.Namespace);
            names.Add((ns.Length > 0 ? ns + "." : "") + r.GetString(t.Name));
        }
        return names;
    }

    /// <summary>The members of the real static class that ours does not have itself.</summary>
    private static void Fill(StringBuilder b, INamedTypeSymbol own, INamedTypeSymbol there)
    {
        var has = new HashSet<string>(own.GetMembers().Select(Signature));
        var real = "real::" + there.ToDisplayString(Full).Substring("global::".Length);
        b.Append($"namespace {own.ContainingNamespace.ToDisplayString()}\n{{\n    public static unsafe partial class {own.Name}\n    {{\n");
        foreach (var m in there.GetMembers().Where(m => m.DeclaredAccessibility == Accessibility.Public && !has.Contains(Signature(m))))
            switch (m)
            {
                case IFieldSymbol f:
                    b.Append($"        public static readonly {f.Type.ToDisplayString(Full)} {f.Name} = {real}.{f.Name};\n");
                    break;
                case IMethodSymbol { MethodKind: MethodKind.Ordinary } f:
                    var types = f.IsGenericMethod ? "<" + string.Join(", ", f.TypeParameters.Select(t => t.Name)) + ">" : "";
                    b.Append($"        public static {f.ReturnType.ToDisplayString(Full)} {f.Name}{types}({string.Join(", ", f.Parameters.Select(p => Kind(p.RefKind, false) + p.Type.ToDisplayString(Full) + " @" + p.Name))}){string.Concat(f.TypeParameters.Select(Limits))} => {real}.{f.Name}{types}({string.Join(", ", f.Parameters.Select(p => Kind(p.RefKind, true) + "@" + p.Name))});\n");
                    break;
            }
        b.Append("    }\n}\n");
    }

    private static string Signature(ISymbol m) => m is IMethodSymbol f ? $"{f.Name}`{f.Arity}({string.Join(",", f.Parameters.Select(p => p.RefKind == RefKind.None ? "" : "&") .Zip(f.Parameters, (r, p) => r + p.Type.ToDisplayString(Full)))})" : m.Name;

    private static string Kind(RefKind k, bool call) => k switch { RefKind.None => "", RefKind.Ref => "ref ", RefKind.Out => "out ", RefKind.In => "in ", _ => call ? "in " : "ref readonly " };

    private static string Limits(ITypeParameterSymbol t)
    {
        var all = new List<string>();
        if (t.HasUnmanagedTypeConstraint) all.Add("unmanaged");
        else if (t.HasValueTypeConstraint) all.Add("struct");
        else if (t.HasReferenceTypeConstraint) all.Add("class");
        all.AddRange(t.ConstraintTypes.Select(c => c.ToDisplayString(Full)));
        if (t.HasConstructorConstraint) all.Add("new()");
        return all.Count == 0 ? "" : $" where {t.Name} : {string.Join(", ", all)}";
    }
}
}

namespace AppHost.Build
{
    using Mono.Cecil;
    using Mono.Cecil.Cil;
    internal static class Drawing
    {
        internal static int Patch(string[] args)
        {
            var (from, ours, to) = (args[0], args[1], args[2]);
            string[] files = ["System.Private.Windows.Core.dll", "System.Private.Windows.GdiPlus.dll", "System.Drawing.Common.dll"];

            var resolver = new DefaultAssemblyResolver();
            resolver.AddSearchDirectory(from);
            resolver.AddSearchDirectory(Path.GetDirectoryName(ours)!);
            resolver.AddSearchDirectory(Path.GetDirectoryName(typeof(object).Assembly.Location)!);

            using var mine = AssemblyDefinition.ReadAssembly(ours, new() { AssemblyResolver = resolver });
            var functions = mine.MainModule.GetType("Portable.Drawing.Flat").Methods.Where(m => m.IsPublic && m.IsStatic && !m.IsConstructor).ToDictionary(m => m.Name);
            var own = mine.MainModule.GetType("Portable.Drawing.Own");
            var (isOn, missing, hear) = (own.Methods.Single(m => m.Name == "get_IsOn"), own.Methods.Single(m => m.Name == "Missing"), own.Methods.Single(m => m.Name == "Hear"));

            Directory.CreateDirectory(to);
            var (wrong, absent, used, heard) = (new List<string>(), new SortedSet<string>(StringComparer.Ordinal), new HashSet<string>(), 0);
            foreach (var file in files)
            {
                using var a = AssemblyDefinition.ReadAssembly(Path.Combine(from, file), new() { AssemblyResolver = resolver, InMemory = true });
                foreach (var type in a.MainModule.GetTypes().ToList())
                    foreach (var m in type.Methods.Where(m => m.IsPInvokeImpl).ToList()) Change(a.MainModule, m);
                foreach (var i in a.MainModule.GetTypes().SelectMany(t => t.Methods).Where(m => m.HasBody).SelectMany(m => m.Body.Instructions))
                    if (i.Operand is MethodReference { Name: "add_UserPreferenceChanged", DeclaringType.FullName: "Microsoft.Win32.SystemEvents" }) (i.Operand, heard) = (a.MainModule.ImportReference(hear), heard + 1);
                a.Write(Path.Combine(to, file));
            }
            if (heard == 0) wrong.Add("Nobody wants to hear of the colors of the system any more.");
            wrong.AddRange(functions.Keys.Where(f => !used.Contains(f)).Select(f => $"{f} is asked for by nobody."));
            foreach (var w in wrong) Console.Error.WriteLine($"DrawingPatch : error : {w}");
            File.WriteAllLines(Path.Combine(to, "absent.txt"), absent);
            Console.WriteLine($"{used.Count} functions of Windows have a double, {absent.Count} have none.");
            return wrong.Count == 0 ? 0 : 1;

            void Change(ModuleDefinition module, MethodDefinition m)
            {
                var windows = new MethodDefinition("Windows_" + m.Name, MethodAttributes.Private | MethodAttributes.Static | MethodAttributes.HideBySig | MethodAttributes.PInvokeImpl, m.ReturnType) { ImplAttributes = m.ImplAttributes };
                foreach (var p in m.Parameters) windows.Parameters.Add(new(p.Name, p.Attributes, p.ParameterType));
                windows.PInvokeInfo = new(m.PInvokeInfo.Attributes, m.PInvokeInfo.EntryPoint, m.PInvokeInfo.Module);
                // Where to look for the library: that belongs to the call into it.
                foreach (var c in m.CustomAttributes.Where(c => c.AttributeType.Name == "DefaultDllImportSearchPathsAttribute").ToList()) { m.CustomAttributes.Remove(c); windows.CustomAttributes.Add(c); }
                m.DeclaringType.Methods.Add(windows);

                var name = m.PInvokeInfo.EntryPoint;
                m.PInvokeInfo = null;
                m.Attributes &= ~MethodAttributes.PInvokeImpl;
                m.ImplAttributes = MethodImplAttributes.IL | MethodImplAttributes.Managed;
                var il = (m.Body = new(m) { InitLocals = true }).GetILProcessor();

                var other = il.Create(OpCodes.Nop);
                il.Emit(OpCodes.Call, module.ImportReference(isOn));
                il.Emit(OpCodes.Brtrue, other);
                foreach (var p in m.Parameters) il.Emit(OpCodes.Ldarg, p);
                il.Emit(OpCodes.Call, windows);
                il.Emit(OpCodes.Ret);
                il.Append(other);

                var result = KindOf(m.ReturnType);
                if (!functions.TryGetValue(name, out var mine))
                {
                    absent.Add(name);
                    il.Emit(OpCodes.Ldstr, name);
                    il.Emit(OpCodes.Call, module.ImportReference(missing)); // 6: "not implemented" in the numbers of GDI+
                    if (!name.StartsWith("Gdip", StringComparison.Ordinal) || result != "i4") { il.Emit(OpCodes.Pop); Nothing(); }
                }
                else
                {
                    used.Add(name);
                    var (theirs, here) = (string.Join(", ", m.Parameters.Select(p => KindOf(p.ParameterType))), string.Join(", ", mine.Parameters.Select(p => KindOf(p.ParameterType))));
                    if (theirs != here) wrong.Add($"{name} takes ({theirs}) and not ({here}).");
                    foreach (var p in m.Parameters)
                        // A number in a wrapper of its own comes as that number.
                        if (Inner(p.ParameterType) is { } n) { il.Emit(OpCodes.Ldarga, p); il.Emit(OpCodes.Ldobj, module.ImportReference(n)); }
                        else il.Emit(OpCodes.Ldarg, p);
                    il.Emit(OpCodes.Call, module.ImportReference(mine));
                    if (mine.ReturnType.MetadataType == MetadataType.Void) Nothing();
                    else if (KindOf(mine.ReturnType) != result) wrong.Add($"{name} gives {result} and not {KindOf(mine.ReturnType)}.");
                    else if (Inner(m.ReturnType) is { } n)
                    {
                        var kept = new VariableDefinition(module.ImportReference(n));
                        m.Body.Variables.Add(kept);
                        il.Emit(OpCodes.Stloc, kept);
                        il.Emit(OpCodes.Ldloca, kept);
                        il.Emit(OpCodes.Ldobj, m.ReturnType);
                    }
                }
                il.Emit(OpCodes.Ret);

                void Nothing()
                {
                    if (result == "void") return;
                    var zero = new VariableDefinition(m.ReturnType);
                    m.Body.Variables.Add(zero);
                    il.Emit(OpCodes.Ldloc, zero);
                }
            }

            // What lies in a structure that has nothing but one number or address, null for everything else.
            TypeReference? Inner(TypeReference t)
            {
                if (t is TypeSpecification || t.IsPrimitive || t.Resolve() is not { IsValueType: true, IsEnum: false } d) return null;
                var fields = d.Fields.Where(f => !f.IsStatic).Take(2).ToList();
                return fields.Count != 1 ? null : fields[0].FieldType is PointerType or FunctionPointerType ? t.Module.TypeSystem.IntPtr : fields[0].FieldType.IsPrimitive ? fields[0].FieldType : Inner(fields[0].FieldType);
            }

            string KindOf(TypeReference t)
            {
                if (t is PointerType or FunctionPointerType or ByReferenceType) return "i";
                if (t.IsPrimitive || t.MetadataType == MetadataType.Void)
                    return t.MetadataType switch
                    {
                        MetadataType.IntPtr or MetadataType.UIntPtr => "i",
                        MetadataType.Int32 or MetadataType.UInt32 or MetadataType.Boolean => "i4",
                        MetadataType.Int16 or MetadataType.UInt16 or MetadataType.Char => "i2",
                        MetadataType.Void => "void",
                        var other => other.ToString(),
                    };
                if (t.Resolve() is { IsEnum: true } e) return KindOf(e.Fields.Single(f => f.Name == "value__").FieldType);
                return Inner(t) is { } n ? KindOf(n) : t.FullName;
            }

        }
    }
}
