namespace TestApp
{
    using System.AddIn;
    using System.ComponentModel;
    using System.Runtime.Loader;
    using System.Windows;
    using System.Windows.Controls;
    using System.Xml;
    using Knx.Ets.Sdk;
    using Knx.Ets.Sdk.AddIns.AddInViews;
    using Knx.Ets.Sdk.Project;

    [AddIn("Test", Version = "1.0.0.0")]
    public sealed class App : IDeviceConfigurationAddIn, IEts5ClosableAddin, INotifyPropertyChanged
    {
        private static readonly Logger Log = new(typeof(App));
        private readonly int _number = Random.Shared.Next();
        private IInitializationContext? _context;
        private int _starts;
        private static string? _transient;

        public event PropertyChangedEventHandler? PropertyChanged;

        public string AppId => "TEST-1";
        internal IInitializationContext Context => _context!;
        public string Headline => $"{Context.Project.Name} with {Context.Project.DefaultInstallation.AllDevices.Count} devices, start {_starts}";
        public string Selected { get; private set; } = "nothing";

        public void Initialize(IInitializationContext initializationContext)
        {
            var loader = AssemblyLoadContext.GetLoadContext(typeof(App).Assembly)!;
            void CheckBinding(string name, Type expected)
            {
                var assembly = loader.LoadFromAssemblyName(new(name));
                if (assembly.GetType(expected.FullName!, true) != expected)
                    throw new InvalidOperationException($"Unexpected type from {name}.");
            }
            CheckBinding("Knx.Ets.Common.Types", typeof(Knx.Ets.Common.Types.GroupAddressValue));
            CheckBinding("Knx.Ets.Common.Resources", typeof(Knx.Ets.Common.Resources.IEtsResources));
            CheckBinding("Knx.Ets.Sdk", typeof(Device));
            CheckBinding("Knx.Ets.Sdk", typeof(Project.OnlineOperationsEvents));
            var sql = loader.LoadFromAssemblyName(new("System.Data.SqlClient"));
            sql.GetType("System.Data.SqlClient.SqlConnection", throwOnError: true);
            CheckBinding("Knx.Ets.Sdk.AddIns.AddInViews", typeof(IDeviceConfigurationAddIn));
            CheckBinding("System.AddIn", typeof(AddInAttribute));
            const string ribbon = "System.Windows.Controls.Ribbon";
            CheckBinding(ribbon + ", Version=10.0.0.0, Culture=neutral, PublicKeyToken=b77a5c561934e089", typeof(System.Windows.Controls.Ribbon.Ribbon));
            var theme = new Uri($"/{ribbon};component/Themes/Generic.xaml", UriKind.Relative);
            if (Application.LoadComponent(theme) is not ResourceDictionary { Count: > 0 })
                throw new InvalidOperationException($"Missing styles in {theme}.");
            foreach (var icon in new[] { "minus", "plus" })
            {
                var uri = new Uri($"/Knx.Ets.UI.ParameterDialog;component/Assets/{icon}.png", UriKind.Relative);
                using var stream = Application.GetResourceStream(uri)?.Stream;
                if (stream?.ReadByte() != 0x89) throw new InvalidOperationException($"Missing icon {icon}.");
            }
            if (Environment.GetEnvironmentVariable("CONFIG_APP_TEST_MODAL") == "1")
                MessageBox.Show("Continue?", "Start", MessageBoxButton.OK);
            _context = initializationContext;
            var device = _context.Project.DefaultInstallation.AllDevices.OfType<Device>().First();
            if (device.Root.IsConnectionAvailable(device)) throw new InvalidOperationException();
            void CheckOffline(Action operation)
            {
                try { operation(); }
                catch (NotSupportedException error) when (error.Message.Contains("not available")) { return; }
                throw new InvalidOperationException("Expected an offline operation to fail.");
            }
            CheckOffline(() => device.Root.CreateSyncKnxGroupCommunication());
            CheckOffline(() => device.Root.CreateDeviceManagementAsync(device, false).GetAwaiter().GetResult());
            CheckOffline(() => device.Root.ResetDevice(device));
            if (Environment.GetEnvironmentVariable("CONFIG_APP_TEST_IMAGE") == "1")
            {
                var segments = device.Root.ReconstructionSupport.ConstructDeviceImage(device, null!, null!, default, null!);
                if (segments.Count != 4 || segments[3].ResourceLocation.StartAddressOrOffset != 256 ||
                    segments[3].Data is not [1, 2] || segments[3].Mask is not [255, 0])
                    throw new InvalidOperationException("Unexpected offline device image.");
            }
            _starts = 1 + int.Parse(_context.Configuration?.DocumentElement?.GetAttribute("Starts") ?? "0");
            Log.Info("Initialize");
        }

        public XmlDocument Configuration
        {
            get
            {
                var d = new XmlDocument();
                ((XmlElement)d.AppendChild(d.CreateElement("Test"))!).SetAttribute("Starts", _starts.ToString());
                return d;
            }
        }

        public XmlDocument? UserConfiguration => null;
        public FrameworkElement GetAddInUI() => new Panel(this);
        public FrameworkElement GetDcaUi(IEnumerable<Device> devices)
        {
            var selected = devices.ToList();
            var title = new TextBlock
            {
                Text = "Set up " + string.Join(", ", selected.Select(d => d.IndividualAddressString))
                    + ", configuration " + Context.Configuration?.DocumentElement?.GetAttribute("Starts")
            };
            if (selected.Count != 1 || selected[0].ParameterInstanceRefs.FindByName("channels") is not { } channels)
            {
                var target = selected.Single();
                var fields = new StackPanel();
                fields.Children.Add(title);
                var name = new TextBox { Name = "Description", Text = target.Description };
                name.TextChanged += (_, _) => target.Description = name.Text;
                name.PreviewKeyDown += (_, e) =>
                {
                    if (e.Key == System.Windows.Input.Key.F2)
                    {
                        var pick = new Microsoft.Win32.OpenFileDialog { Title = "Choose", Filter = "Data|*.dat|Text|*.txt", FilterIndex = 2, Multiselect = true };
                        if (pick.ShowDialog() == true && pick.FilterIndex == 1) name.Text = File.ReadAllText(pick.FileName);
                    }
                    if (e.Key == System.Windows.Input.Key.F3)
                    {
                        var save = new Microsoft.Win32.SaveFileDialog { FileName = "result", DefaultExt = "txt", Filter = "Text|*.txt|Data|*.dat", FilterIndex = 2 };
                        if (save.ShowDialog() == true && save.FilterIndex == 1) File.WriteAllText(save.FileName, name.Text);
                    }
                    if (e.Key == System.Windows.Input.Key.F4) Context.HostNotification.ShowAppHelp();
                    if (e.Key == System.Windows.Input.Key.F5) System.Windows.Forms.Help.ShowHelp(null, "https://example.org/help");
                    if (e.Key == System.Windows.Input.Key.F6) System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo("https://example.org/document") { UseShellExecute = true });
                    if (e.Key == System.Windows.Input.Key.F7) System.Diagnostics.Process.Start("https://example.org/link");
                    if (e.Key == System.Windows.Input.Key.F8)
                    {
                        File.WriteAllText("document.txt", "Document");
                        System.Diagnostics.Process.Start("document.txt");
                    }
                    if (e.Key == System.Windows.Input.Key.F9)
                    {
                        File.WriteAllText("example.pdf", "%PDF-1.4\n%%EOF");
                        new Portable.Printing.PdfPrinter().PrintFile("example.pdf", "example");
                    }
                };
                fields.Children.Add(name);
                fields.Children.Add(new PasswordBox());
                fields.Children.Add(new TextBox { Name = "ApiKey", Text = "private marker" });
                var button = new Button { Content = "Change" };
                button.Click += (_, _) => name.Text = "Test change";
                fields.Children.Add(button);
                var row = new StackPanel { Orientation = Orientation.Horizontal };
                row.Children.Add(new TextBlock { Text = "Password: private marker" });
                row.Children.Add(new Button { Width = 24, Height = 20 });
                fields.Children.Add(row);
                var help = new Button { Content = "Help" };
                help.Click += (_, _) => Context.HostNotification.ShowAppHelp();
                fields.Children.Add(help);
                return fields;
            }
            var device = selected[0];
            var panel = new StackPanel();
            panel.Children.Add(title);
            var value = new TextBlock { Text = $"Stored channels {channels.Value}" };
            panel.Children.Add(value);
            var change = new Button { Content = "Set two channels" };
            change.Click += (_, _) =>
            {
                channels.Value = 2L;
                var data = device.BinaryDatas.OfType<DeviceBinaryData>().FirstOrDefault(b => b.Name == "Test panel") ?? device.BinaryDatas.Add("Test panel");
                data.Data = [2, 0, 1];
                value.Text = $"Stored channels {channels.Value}";
            };
            panel.Children.Add(change);
            // The negative control saves a different setting and keeps the text in memory only.
            var lostEdit = Environment.GetEnvironmentVariable("CONFIG_APP_TEST_TRANSIENT");
            bool transient = lostEdit == "1" || (lostEdit == "2" && device.Description == "Test");
            // A stale panel can keep showing the second revision after a correct restore.
            if (lostEdit == "3" && device.Description == "Room") _transient = device.Description;
            var editor = new TextBox { Name = "Description", Text = _transient ?? device.Description };
            editor.TextChanged += (_, _) =>
            {
                if (transient)
                {
                    _transient = editor.Text;
                    device.Comment = "unrelated change";
                }
                else device.Description = editor.Text;
            };
            panel.Children.Add(editor);
            return panel;
        }
        public FrameworkElement? GetSidebarControl(IEnumerable<object> selectedObjects) => selectedObjects.OfType<string>().FirstOrDefault() is { } s ? new TextBlock { Text = "Beside " + s } : null;
        public FrameworkElement? GetSidebarProperties(IEnumerable<object> selectedObjects) => null;

        public void Ets4SelectionChanged(IEnumerable<DomObject> selectedObjects)
        {
            Selected = string.Join(", ", selectedObjects);
            PropertyChanged?.Invoke(this, new(nameof(Selected)));
        }

        public void ToolbarItemClick(string itemIdentifier)
        {
            if (itemIdentifier == "Fail") throw new InvalidOperationException("The button is broken.");
            Context.HostNotification.SetStatusbarText("Pressed", itemIdentifier);
            if (Context.HostNotification.GetToolbarItem("Second") is IAddInToolbarButton b) b.IsEnabled = !b.IsEnabled;
        }

        public bool ShowConfigurationDialog(XmlDocument configuration, XmlDocument userConfiguration) => false;
        public void OnProjectOpened(Project openedProject) => File.AppendAllText("events.txt", "opened ");
        public void OnProjectClosing(Project closingProject, bool changesSinceProjectOpened) => File.AppendAllText("events.txt", "closing ");
        public bool OnPanelClosing()
        {
            Log.Error("Recoverable input error");
            if (Environment.GetEnvironmentVariable("CONFIG_APP_TEST_STAYS") == "1") return false;
            if (Environment.GetEnvironmentVariable("CONFIG_APP_TEST_SAVE") == "1")
            {
                var device = Context.Project.DefaultInstallation.AllDevices.OfType<Device>().First();
                device.Description = "Test change";
                var data = device.BinaryDatas.Add("Gerät");
                data.Data = [1, 2, 3];
                data.DoNotCopy = true;
            }
            return true;
        }
        public void Dispose()
        {
            if (_context != null && Environment.GetEnvironmentVariable("CONFIG_APP_TEST_DISPOSE") == "1")
            {
                Context.Project.DefaultInstallation.AllDevices.OfType<Device>().First().Description = "Partial";
                throw new InvalidOperationException();
            }
        }
        public override string ToString() => $"App {_number}";
    }

    public partial class Panel : UserControl
    {
        private readonly App _app;
        public Panel(App app)
        {
            InitializeComponent();
            DataContext = _app = app;
        }

        private void Note(object sender, RoutedEventArgs e) => _app.Context.Project.AddinData.Add("Note", [1, 2, 3]);
        private void Choose(object sender, RoutedEventArgs e) => _app.Context.HostNotification.SelectionChanged(new object[] { "a thing" });
    }
}
