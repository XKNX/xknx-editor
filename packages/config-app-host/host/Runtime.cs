using System.Collections.Concurrent;
using System.Diagnostics;
using System.Globalization;
using System.IO.Compression;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Runtime.Loader;
using System.Security.Cryptography;
using System.Text.Json.Serialization;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Text;
using System.Xml.Linq;
using System.Xml;

namespace AppHost.Runtime
{
    using System.Windows.Interop;
    using System.Windows.Threading;
    using AppHost.ProjectModel;

    internal static class ItsThread
    {

        private static readonly TimeSpan MostBusy = TimeSpan.FromSeconds(1);

        public static T? On<T>(DispatcherObject its, Func<T?> ask)
        {
            if (its.CheckAccess()) return ask();
            try { return its.Dispatcher.Invoke(ask, DispatcherPriority.Loaded, CancellationToken.None, MostBusy); }
            catch (Exception e) when (e is TimeoutException or OperationCanceledException) { return default; }
        }
    }
}

namespace AppHost.Runtime
{
    using AppHost.ProjectModel;

    internal enum PanelVerb { Press, Double, Menu, Set, Open, Close, Drag, Key, Wait, WaitFor, WaitUntilGone, Ask, Leave }

    internal sealed record PanelTarget(int Id, string Name, string Part)
    {
        public override string ToString() => $"{(Id > 0 ? $"{Id}" : $"\"{Name}\"")}{(Part.Length > 0 ? $"/{Part}" : "")}";
    }

    internal sealed partial record PanelAction(PanelVerb Verb)
    {
        public PanelTarget Target { get; init; } = new(0, "", "");
        public PanelTarget To { get; init; } = new(0, "", "");
        public string Value { get; init; } = "";
        public TimeSpan Time { get; init; }

        internal static readonly TimeSpan Patience = TimeSpan.FromSeconds(10), MostPatience = TimeSpan.FromSeconds(30);

        public static PanelAction Of(string text)
        {
            text = text.Trim();
            var (verb, rest) = text.IndexOf(' ', StringComparison.Ordinal) is > 0 and var i ? (text[..i].ToLowerInvariant(), text[(i + 1)..].Trim()) : (text.ToLowerInvariant(), "");
            static PanelTarget Target(string what) => TargetOf(what) ?? throw new ValueException("Invalid target.");
            switch (verb)
            {
                case "press" or "click": return new(PanelVerb.Press) { Target = Target(rest) };
                case "double": return new(PanelVerb.Double) { Target = Target(rest) };
                case "menu": return new(PanelVerb.Menu) { Target = Target(rest) };
                case "open": return new(PanelVerb.Open) { Target = Target(rest) };
                case "close": return new(PanelVerb.Close) { Target = Target(rest) };
                case "set":
                    if (Setting().Match(rest) is not { Success: true } set) throw new ValueException("Invalid setting.");
                    var value = set.Groups["value"].Value;
                    if (value is ['"', .., '"'] && value.Length > 1) value = value[1..^1];
                    return new(PanelVerb.Set) { Target = Target(set.Groups["target"].Value.Trim()), Value = value.Replace("\\n", "\n", StringComparison.Ordinal) };
                case "drag":
                    if (Dragging().Match(rest) is not { Success: true } drag) throw new ValueException("it does not say where to");
                    return new(PanelVerb.Drag) { Target = Target(drag.Groups["from"].Value.Trim()), To = Target(drag.Groups["to"].Value.Trim()) };
                case "key": return new(PanelVerb.Key) { Value = rest.Length > 0 ? rest : throw new ValueException("it does not say which key") };
                case "ask": return new(PanelVerb.Ask) { Value = rest.Length > 0 ? rest : throw new ValueException("it does not say what the user should do") };

                case "leave" when rest.Length == 0: return new(PanelVerb.Leave);
                case "wait":
                    if (Waiting().Match(rest) is { Success: true } wait)
                        return new(wait.Groups["gone"].Success ? PanelVerb.WaitUntilGone : PanelVerb.WaitFor) { Value = wait.Groups["text"].Value, Time = Seconds(wait.Groups["time"].Value) ?? Patience };
                    return new(PanelVerb.Wait) { Time = Seconds(rest) ?? throw new ValueException("it does not say how many seconds, or for which text in quotes") };
                default: throw new ValueException("Unknown action.");
            }
            static TimeSpan? Seconds(string t) => double.TryParse(t.TrimEnd('s', ' '), NumberStyles.Float, CultureInfo.InvariantCulture, out var s) && s >= 0 ? TimeSpan.FromSeconds(Math.Min(s, MostPatience.TotalSeconds)) : null;
        }

        private static PanelTarget? TargetOf(string text)
        {
            if (Targeting().Match(text) is not { Success: true } m) return null;
            var part = m.Groups["part"].Value.Trim();
            if (part is ['"', .., '"'] && part.Length > 1) part = part[1..^1];
            return new(int.TryParse(m.Groups["id"].Value, out var id) ? id : 0, m.Groups["name"].Value, part);
        }

        private const string One = "(\\d+|\"[^\"]*\")(\\s*/\\s*(\"[^\"]*\"|[^=\"]+?))?";
        [GeneratedRegex("^((?<id>\\d+)|\"(?<name>[^\"]+)\")(\\s*/\\s*(?<part>.+))?$", RegexOptions.ExplicitCapture)] private static partial Regex Targeting();
        [GeneratedRegex("^(?<target>" + One + ")\\s*=\\s?(?<value>.*)$", RegexOptions.ExplicitCapture | RegexOptions.Singleline)] private static partial Regex Setting();
        [GeneratedRegex("^(?<from>" + One + ")\\s+(to|on|onto|into)\\s+(?<to>" + One + ")$", RegexOptions.ExplicitCapture | RegexOptions.IgnoreCase)] private static partial Regex Dragging();
        [GeneratedRegex("^(for|until)\\s+\"(?<text>[^\"]+)\"(?<gone>\\s+is\\s+gone)?(\\s+(for\\s+)?(?<time>[\\d.]+\\s*s?))?$", RegexOptions.ExplicitCapture | RegexOptions.IgnoreCase)] private static partial Regex Waiting();
    }
}

namespace AppHost.Launcher
{
    using System.Windows;
    using System.Windows.Controls;
    using System.Windows.Interop;
    using System.Windows.Threading;
    using Knx.Ets.Sdk.Project;
    using Portable;
    using AppHost.Runtime;

    internal sealed class BrowserHost : Portable.Windows.HiddenHost
    {
        private readonly BinaryWriter _pipe;
        private readonly Portable.Windows.Stage _stage;
        private readonly object _paint = new();
        private bool _waiting, _dirty;
        private int _width, _height;
        private uint[] _last = [], _next = [];
        private TaskCompletionSource<Input>? _picker;
        private string _clipboard = "";

        public BrowserHost(string handle, Portable.Windows.Stage stage)
        {
            _pipe = new(new System.IO.Pipes.AnonymousPipeClientStream(System.IO.Pipes.PipeDirection.Out, handle));
            _stage = stage;
            Portable.Windows.Host.Current = this;
            Portable.Clipboard.GetText = () => _clipboard;
            Portable.Clipboard.SetText = text => { _clipboard = text; Send(new { copy = text }); };
            stage.Picture.Changed += Paint;
            stage.CursorChanged += () => Send(new { cursor = stage.CursorId });
            stage.CaretMoved += () => Send(new { caret = stage.Caret is { } c ? new[] { c.X, c.Y } : null });
        }

        private void Send(object value)
        {
            var header = JsonSerializer.SerializeToUtf8Bytes(value);
            lock (_pipe)
            {
                _pipe.Write(header.Length);
                _pipe.Write(header);
            }
        }

        public void Change(string? question)
        {
            if (question == null && _stage.IsForUser) _stage.CancelInput();
            _stage.IsForUser = question != null;
            Send(new { question });
        }

        public override bool RoutesShell => true;
        public override void Saved(string path)
        {
            Log.Write("Browser", "INFO", "PDF written and closed. Reporting completion.");
            Send(new { saved = path });
        }
        public void CancelPicker() => Interlocked.Exchange(ref _picker, null)?.TrySetCanceled();
        public void Modal(bool waiting)
        {
            Log.Write("Browser", "DEBUG", waiting ? "Waiting for a modal dialog." : "Modal dialog closed.");
            Send(new { waiting });
        }

        public override void Open(string what)
        {
            if (!_stage.IsForUser) { _stage.Open(what); return; }
            var uri = Uri.TryCreate(what, UriKind.Absolute, out var u) ? u : null;
            if (uri is { Scheme: "http" or "https" }) Send(new { url = what });
            else if (uri == null || uri.IsFile) Send(new { file = Path.GetFullPath(uri?.LocalPath ?? what) });
            else { Log.Write("Browser", "WARN", $"Cannot open a link with scheme {uri.Scheme}."); return; }
            Log.Write("Browser", "DEBUG", $"Sent a {uri?.Scheme ?? "file"} request to the editor.");
        }

        public override string[] Pick(Portable.Windows.Window? owner, Portable.Windows.Pick what)
        {
            var answer = new TaskCompletionSource<Input>(TaskCreationOptions.RunContinuationsAsynchronously);
            if (Interlocked.CompareExchange(ref _picker, answer, null) != null)
            {
                Log.Write("Browser", "WARN", "Another file dialog is already open.");
                return [];
            }
            Log.Write("Browser", "DEBUG", $"Opening a file dialog (save={what.Save}, folder={what.Folder}, filter={what.Filter}).");
            var filters = what.Filters?.SelectMany(f => new[] { f.Name, string.Join(' ', f.Patterns) });
            Send(new { pick = what.Folder ? "folder" : what.Save ? "save" : "open",
                title = what.Title, name = what.Name, extension = what.Extension, many = what.Many, filters,
                filter = what.Filter, completion = what.ReportsCompletion });
            var response = answer.Task.GetAwaiter().GetResult();
            _stage.CancelInput();
            Send(new { picked = true });
            var paths = response.paths ?? [];
            what.SelectedFilter = response.filter;
            Log.Write("Browser", "DEBUG", $"File dialog returned {paths.Length} paths, filter {response.filter}.");
            if (what.Save && paths is [var file])
                what.Accepted = path => { if (path != file) Send(new { renamed = file, path }); };
            return paths;
        }

        internal sealed record Input(string kind, int x = 0, int y = 0, int code = 0,
            bool down = false, string text = "", string[]? paths = null, int filter = 0);

        public void InputEvent(Input e)
        {
            if (e.kind == "painted")
            {
                lock (_paint)
                {
                    _waiting = false;
                    if (_dirty) Paint();
                }
                return;
            }
            if (e.kind == "files")
            {
                Interlocked.Exchange(ref _picker, null)?.TrySetResult(e);
                return;
            }
            if (e.kind == "size")
            {
                _stage.Resize(Math.Clamp(e.x, 1, 4096), Math.Clamp(e.y, 1, 4096));
                return;
            }
            if (!_stage.IsForUser || _picker != null) return;
            var (x, y) = _stage.FromView(e.x, e.y);
            switch (e.kind)
            {
                case "move": _stage.MoveMouse(x, y); break;
                case "button": _stage.PressMouse(e.code, e.down, x, y); break;
                case "wheel": _stage.TurnWheel(e.code, e.down, x, y); break;
                case "leave": _stage.LeaveMouse(); break;
                case "blur":
                    Log.Write("Browser", "DEBUG", "Canceling pointer and keyboard input.");
                    _stage.CancelInput();
                    break;
                case "key": _stage.PressKey(e.code, e.down); break;
                case "text": _stage.Type(e.text); break;
                case "clipboard": _clipboard = e.text; break;
            }
        }

        // Keep at most one frame in flight. Compare the next picture with the last one sent.
        private unsafe void Paint()
        {
            lock (_paint)
            {
                if (_waiting) { _dirty = true; return; }
                _dirty = false;
                var (picture, _, width, height) = _stage.Picture.Now;
                if (picture == null) return;
                var resized = width != _width || height != _height;
                if (resized)
                {
                    (_width, _height) = (width, height);
                    _last = new uint[width * height];
                    _next = new uint[_last.Length];
                }
                fixed (uint* pixels = _next)
                {
                    using var surface = SkiaSharp.SKSurface.Create(new SkiaSharp.SKImageInfo(width, height,
                        SkiaSharp.SKColorType.Rgba8888, SkiaSharp.SKAlphaType.Premul), (nint)pixels, width * 4);
                    surface.Canvas.Clear(SkiaSharp.SKColors.White);
                    surface.Canvas.DrawPicture(picture);
                    surface.Flush();
                }
                int x = 0, y = 0, right = width, bottom = height;
                if (!resized)
                {
                    x = width; y = height; right = bottom = 0;
                    for (var row = 0; row < height; row++)
                    {
                        var at = row * width;
                        var a = _next.AsSpan(at, width);
                        var b = _last.AsSpan(at, width);
                        var first = a.CommonPrefixLength(b);
                        if (first == width) continue;
                        var end = width;
                        while (end > right && a[end - 1] == b[end - 1]) end--;
                        x = Math.Min(x, first);
                        right = Math.Max(right, end);
                        y = Math.Min(y, row);
                        bottom = row + 1;
                    }
                    if (bottom == 0) return;
                }
                var w = right - x;
                lock (_pipe)
                {
                    Send(new { rect = new[] { width, height, x, y, w, bottom - y } });
                    for (var row = y; row < bottom; row++)
                        _pipe.Write(MemoryMarshal.AsBytes(_next.AsSpan(row * width + x, w)));
                }
                (_last, _next) = (_next, _last);
                _waiting = true;
            }
        }
    }

    internal sealed class PanelControl
    {
        private readonly StageThread _thread = new("Panel", 1050, 700);
        private readonly PanelIds _ids = new();
        private readonly CancellationTokenSource _stop = new();
        private readonly StreamWriter _out = new(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true };
        private readonly StreamReader _in = new(Console.OpenStandardInput(), Encoding.UTF8);
        private readonly Action<string?> _show;
        private readonly BrowserHost? _browser;
        private readonly bool _controlled;
        private Window _panel = null!;
        private Func<bool>? _save;
        private Action? _finish;
        private Exception? _failure;
        private bool _asked, _working, _accepted;
        private volatile bool _ready;
        private bool _windowless;
        private int _held;

        private PanelControl(Action<string?> show, bool controlled = true, string? pipe = null)
        {
            Console.SetOut(TextWriter.Null);
            Console.SetIn(TextReader.Null);
            _controlled = controlled;
            if (pipe != null)
            {
                _browser = new BrowserHost(pipe, _thread.Stage);
                _show = _browser.Change;
                _show(controlled ? null : "");
                _ = Task.Run(Listen);
            }
            else _show = show;
            _thread.Stage.KeptBack += _ => Interlocked.Exchange(ref _held, 1);
            _thread.Failed += e => { Fail(e); _thread.End(); };
        }

        /// <summary>Keeps the first error, which ends the run and is logged there; later ones are logged here.</summary>
        private void Fail(Exception e)
        {
            var first = Interlocked.CompareExchange(ref _failure, e, null);
            if (first != null && first != e) Log.Write("Host", "ERROR", e.ToString());
        }

        private void ThrowIfFailed()
        {
            if (_failure is { } e) System.Runtime.ExceptionServices.ExceptionDispatchInfo.Throw(e);
        }

        internal static void Windowless(Job job, Func<PanelControl, int> run)
        {
            var host = new PanelControl(_ => { }, job.Pipe == null || job.Controlled, job.Pipe) { _windowless = true };
            try
            {
                host._thread.Dispatcher.Invoke(() =>
                {
                    if (host._browser is { } browser)
                    {
                        ComponentDispatcher.EnterThreadModal += (_, _) => browser.Modal(true);
                        ComponentDispatcher.LeaveThreadModal += (_, _) => browser.Modal(false);
                    }
                    run(host);
                });
            }
            finally
            {
                host._thread.End();
                if (!host._thread.Over.Wait(TimeSpan.FromSeconds(2)))
                    Log.Write("Host", "WARN", "The panel did not stop within two seconds.");
            }
        }

        internal static int Run(Job job, Func<PanelControl, int> run)
        {
            var labels = job.Labels;
            var app = new Application { ShutdownMode = ShutdownMode.OnMainWindowClose };
            var window = new Window { Title = labels["title"], Width = 1050, Height = 760 };
            var layout = new DockPanel();
            var bar = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            DockPanel.SetDock(bar, Dock.Bottom);
            layout.Children.Add(bar);
            Button Add(string name)
            {
                var button = new Button { Content = labels[name], Margin = new Thickness(6), Padding = new Thickness(10, 5, 10, 5) };
                bar.Children.Add(button);
                return button;
            }
            var take = Add("take");
            var done = Add("done");
            var apply = Add("apply");
            var cancel = Add("cancel");
            var question = new TextBlock { TextWrapping = TextWrapping.Wrap, Margin = new Thickness(6) };
            DockPanel.SetDock(question, Dock.Top);
            layout.Children.Add(question);
            StageView view = null!;
            var control = new PanelControl(Change, job.Controlled);
            view = new StageView(control._thread.Stage);
            layout.Children.Add(view);
            window.Content = layout;
            void Change(string? text) => window.Dispatcher.Invoke(() =>
            {
                view.IsForUser = text != null;
                question.Text = text ?? labels["agent"];
                done.Visibility = text is { Length: > 0 } ? Visibility.Visible : Visibility.Collapsed;
                take.Visibility = text == "" ? Visibility.Collapsed : Visibility.Visible;
                apply.IsEnabled = text == "";
            });
            Change(job.Controlled ? null : "");
            apply.IsEnabled = false;
            var dispatcher = control._thread.Dispatcher;
            take.Click += (_, _) => control.Button("take");
            done.Click += (_, _) => control.Button("done");
            apply.Click += (_, _) => control.Button("apply");
            cancel.Click += (_, _) => window.Close();
            window.Closed += (_, _) => control._stop.Cancel();
            Task<int>? task = null;
            window.Loaded += async (_, _) =>
            {
                task = dispatcher.InvokeAsync(() => run(control)).Task;
                try { await task; }
                catch (Exception e) { control.Fail(e); }
                if (window.IsVisible) window.Close();
            };
            app.Run(window);
            control._thread.End();
            control.ThrowIfFailed();
            if (task != null && !task.IsCompleted && !task.Wait(TimeSpan.FromSeconds(2)))
                throw new TimeoutException("The app did not end after its window was closed.");
            return 0;
        }

        private void Button(string name)
        {
            if (name == "take") _stop.Cancel();
            _thread.Dispatcher.BeginInvoke(() =>
            {
                if (name == "take")
                {
                    _asked = false;
                    if (!_working) _show("");
                }
                else if (name == "done" && _asked && !_stop.IsCancellationRequested)
                {
                    _show(null);
                    _asked = false;
                }
                else if (name == "apply" && !_working && _thread.Stage.IsForUser && !_asked)
                    _save?.Invoke();
            });
        }

        private async Task Listen()
        {
            try { await ReadInput(); }
            catch (Exception e)
            {
                Log.Write("Host", "ERROR", $"Reading the editor input failed: {e}");
                Fail(e);
            }
            if (_browser == null && (!_windowless || _accepted)) return;
            new Thread(() =>
            {
                Thread.Sleep(TimeSpan.FromSeconds(2));
                Log.Write("Host", "ERROR", "The panel did not stop after the editor disconnected. Terminating.");
                Process.GetCurrentProcess().Kill();
            }) { IsBackground = true }.Start();
            Log.Write("Host", "WARN", "Editor input closed. Stopping the panel and canceling any file dialog.");
            _browser?.CancelPicker();
            _stop.Cancel();
            _thread.End();
        }

        private async Task ReadInput()
        {
            while (await _in.ReadLineAsync() is { } line)
            {
                if (_browser != null && line.StartsWith("{\"kind\"", StringComparison.Ordinal))
                {
                    var e = JsonSerializer.Deserialize<BrowserHost.Input>(line)!;
                    if (e.kind == "apply" && !_ready) continue;
                    if (e.kind is "take" or "done" or "apply") Button(e.kind);
                    else _browser.InputEvent(e);
                }
                else
                {
                    if (!_ready) continue;
                    var command = _thread.Dispatcher.InvokeAsync(() => Use(line)).Task.Unwrap();
                    if (_browser == null)
                    {
                        await command;
                        if (_accepted) return;
                    }
                }
            }
        }

        internal bool Show(EngineeringRuntime runtime, AppPackage package, Device device)
        {
            var frame = new DispatcherFrame();
            _panel = new Window { WindowStyle = WindowStyle.None, ResizeMode = ResizeMode.NoResize, Title = package.Name };
            runtime.Owner = () => _panel;
            _panel.Closed += (_, _) => frame.Continue = false;
            _panel.Show();
            runtime.Select([device]);
            Log.Write("Host", "INFO", $"Initializing {package.Name}.");
            var panel = runtime.Start(package);
            runtime.Activate(package);
            Log.Write("Host", "INFO", $"Creating the panel for {package.Name}.");
            _panel.Content = panel.GetUI([device]) ?? throw new InvalidDataException("The app has no window for this device.");
            Log.Write("Host", "INFO", $"Laying out the panel for {package.Name}.");
            _panel.UpdateLayout();
            _save = () =>
            {
                System.Windows.Input.Keyboard.ClearFocus();
                if (!_panel.IsEnabled) return false;
                Log.Write("Host", "INFO", $"Requesting close for {package.Name}.");
                try { if (!runtime.Close(package)) return false; }
                catch (Exception e)
                {
                    Fail(e);
                    frame.Continue = false;
                    throw;
                }
                _accepted = true;
                if (!_working) frame.Continue = false;
                return true;
            };
            _show(_controlled && !_stop.IsCancellationRequested ? null : "");
            _ready = true;
            _out.WriteLine("""{"ready":true}""");
            Log.Write("Host", "INFO", $"The app {package.Name} is open.");
            if (_browser == null) _ = Task.Run(Listen);
            _finish = () => frame.Continue = false;
            Dispatcher.PushFrame(frame);
            _ready = false;
            _save = null;
            if (_panel.IsVisible) _panel.Close();
            ThrowIfFailed();
            return _accepted;
        }

        private List<PanelPage> Look()
        {
            var pages = new List<PanelPage>();
            foreach (var w in _thread.Stage.Windows)
                if (w.IsEnabled && HwndSource.FromHwnd(w.Handle) is { } source &&
                    ItsThread.On(source, () => PanelReader.Read(source, _ids, _panel)) is { } page) pages.Add(page);
            return pages;
        }

        private string Read(string read)
        {
            if (int.TryParse(read, out var id) && id > 0)
            {
                var found = new PanelHand(_thread.Stage, _ids, Look).Find(new(id, "", ""));
                return ItsThread.On(found.Element, () => PanelReader.Alone(found, _ids)) ?? "";
            }
            var lines = Look().SelectMany(p => p.Lines).ToList();
            if (read.StartsWith("after ", StringComparison.Ordinal) && int.TryParse(read[6..], out var after))
                lines = lines.SkipWhile(t => t.Id != after).Skip(1).ToList();
            return string.Join('\n', lines.Select(t => t.Line));
        }

        private sealed record Request(int id, string[] actions, string read, long expires = 0);

        private async Task Use(string line)
        {
            var id = 0;
            var completed = 0;
            var panel = "";
            var state = "open";
            using var limit = CancellationTokenSource.CreateLinkedTokenSource(_stop.Token);
            var stop = limit.Token;
            _working = true;
            try
            {
                var request = JsonSerializer.Deserialize<Request>(line)!;
                id = request.id;
                var remaining = request.expires == 0 ? 45000 : request.expires - DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
                if (remaining <= 0) throw new TimeoutException();
                limit.CancelAfter(TimeSpan.FromMilliseconds(Math.Min(remaining, 45000)));
                stop.ThrowIfCancellationRequested();
                if (_asked) state = "waiting";
                else
                {
                    if (_thread.Stage.IsForUser) _show(null);
                    var hand = new PanelHand(_thread.Stage, _ids, Look);
                    await PanelHand.Idle();
                    foreach (var text in request.actions)
                    {
                        stop.ThrowIfCancellationRequested();
                        var a = PanelAction.Of(text);
                        switch (a.Verb)
                        {
                            case PanelVerb.Ask:
                                _asked = true;
                                _show(a.Value);
                                state = "waiting";
                                break;
                            case PanelVerb.Leave:
                                state = _save!() ? "closing" : "veto";
                                break;
                            case PanelVerb.Wait:
                                await Task.Delay(a.Time, stop);
                                break;
                            case PanelVerb.WaitFor or PanelVerb.WaitUntilGone:
                                var end = Environment.TickCount64 + a.Time.TotalMilliseconds;
                                while (Read("all").Contains(a.Value, StringComparison.CurrentCultureIgnoreCase) != (a.Verb == PanelVerb.WaitFor))
                                {
                                    if (Environment.TickCount64 >= end) throw new TimeoutException();
                                    await Task.Delay(80, stop);
                                }
                                break;
                            default: await hand.Do(a, stop); break;
                        }
                        completed++;
                        if (state != "open") break;
                    }
                    stop.ThrowIfCancellationRequested();
                    if (!_asked && !_accepted && request.read != "none") panel = Read(request.read);
                }
            }
            catch (Exception error)
            {
                Log.Write("Host", "WARN", $"Panel request {id} refused after {completed} actions: {error}");
                state = "refused";
            }
            finally
            {
                _working = false;
                if (state == "refused" && !_thread.Stage.IsForUser) _thread.Stage.LetGo();
                if (_stop.IsCancellationRequested)
                {
                    state = "taken_over";
                    panel = "";
                    _show("");
                }
                var held = Interlocked.Exchange(ref _held, 0) != 0;
                Log.Write("Host", "DEBUG", $"Panel request {id}: {state}, {completed} actions, {panel.Length} characters.");
                _out.WriteLine(JsonSerializer.Serialize(new { id, state, completed, panel, held }));
                if (_accepted) _finish?.Invoke();
            }
        }
    }
}

namespace AppHost.Runtime
{
    using System.Windows;
    using System.Windows.Controls;
    using System.Windows.Controls.Primitives;
    using System.Windows.Documents;
    using System.Windows.Input;
    using System.Windows.Interop;
    using System.Windows.Media;
    using System.Windows.Threading;
    using AppHost.ProjectModel;
    using Portable.Windows;
    using Readable = Portable.Readable;

    internal sealed partial class PanelHand(Stage stage, PanelIds ids, Func<IReadOnlyList<PanelPage>> look)
    {
        private const int MostTyped = 60;

        private const int MostSearched = 500, MostTold = 30;

        public PanelThing Find(PanelTarget what)
        {
            var pages = look();
            var found = what.Id > 0 ? ById(what.Id, pages) : ByName(what.Name, pages);
            return what.Part.Length > 0 ? ItsThread.On(found.Element, () => PartOf(found, what.Part)) ?? throw NotNow(what) : found;
        }

        private static ValueException NotNow(PanelTarget what) => new($"{what} cannot be seen now.");

        private PanelThing ById(int id, IReadOnlyList<PanelPage> pages)
        {
            if (pages.SelectMany(p => p.Things).FirstOrDefault(t => t.Id == id) is { } here) return here;
            if (ids.Find(id) is not { } element) throw new ValueException(ids.WasThere(id) ? $"{id} is not there any more. Read it again." : $"There is no {id}. Read it again.");
            if (pages is [{ } first, ..] && WindowOf(element) is var its && pages.All(p => p.Source != its)) throw new ValueException($"{first} has to be answered first.");

            return look().SelectMany(p => p.Things).Concat(ItsThread.On(element, () => PanelReader.Whole(element, ids)) ?? []).FirstOrDefault(t => t.Id == id) ?? throw NotNow(new(id, "", ""));
        }

        private static PanelThing ByName(string name, IReadOnlyList<PanelPage> pages)
        {
            foreach (var page in pages)
            {
                var all = page.Things.Where(t => !t.IsText && t.Is(name)).ToList();

                foreach (var same in new[] { all.Where(t => t.Name == name).ToList(), all })
                    foreach (var some in new[] { same, same.Where(t => t.Row == null).ToList(), same.Where(t => t.IsEnabled).ToList(), same.Where(t => t is { IsEnabled: true, Row: null }).ToList() })
                        if (some.Count == 1) return some[0];
                if (all.Count > 1) throw new ValueException($"\"{name}\" is there {all.Count} times: {string.Join(", ", all.Take(MostTold).Select(t => t.Id))}. Say by its number which one.");
            }

            var rows = pages.Take(1).SelectMany(p => p.Things).Where(t => t.IsLine && t.Said.Contains(name, StringComparison.CurrentCultureIgnoreCase)).ToList();
            if (rows.Count == 1) return rows[0];
            if (rows.Count > 1) throw new ValueException($"\"{name}\" is in {rows.Count} rows: {string.Join(", ", rows.Take(MostTold).Select(t => t.Id))}. Say by its number which one.");
            if (pages.SelectMany(p => p.Things).Any(t => t.IsText && (t.Is(name) || PanelThing.IsSame(t.Value ?? "", name)))) throw new ValueException($"\"{name}\" is only a text here. There is nothing to do with it.");
            var names = pages.Take(1).SelectMany(p => p.Things).Where(t => t is { IsText: false, IsInner: false, Row: null, Name.Length: > 0, Kind: not "list" }).Select(t => $"\"{t.Name}\"").Distinct().Take(MostTold).ToList();
            throw new ValueException($"There is no \"{name}\" here.{(names.Count > 0 ? $" There is {string.Join(", ", names)}." : "")}");
        }

        private static PanelThing PartOf(PanelThing whole, string part)
        {
            var heads = (whole.Kind == "list" ? whole : whole.List)?.Heads ?? [];
            var column = heads.ToList().FindIndex(h => PanelThing.IsSame(h, part));
            if (column < 0 && int.TryParse(part, out var n) && n > 0 && n <= heads.Count) column = n - 1;
            ValueException Not(string where) => new($"There is no \"{part}\" in {where} {whole.Id}.{(heads.Count > 0 ? $" Its columns: {string.Join(", ", heads)}." : "")}");
            if (whole is { Kind: "list", Element: ItemsControl list })
            {
                var columns = PanelReader.ColumnsOf(list);
                if (column < 0 || PanelReader.HeadsOf(list).FirstOrDefault(h => (h as DataGridColumnHeader)?.Column == columns[column].Column || h is GridViewColumnHeader { Column: { } c } && c == columns[column].Column) is not { } head) throw Not("list");
                return new() { Element = head, Kind = "column", Id = whole.Id, Name = heads[column], IsEnabled = head.IsEnabled };
            }
            if (!whole.IsLine) throw new ValueException($"{Called(whole)} is no row, so there is no \"{part}\" in it.");
            var inner = whole.Parts.Where(p => !p.IsText && p.Is(part)).ToList();
            if (inner.Count == 0) inner = [.. whole.Parts.Where(p => !p.IsText && column >= 0 && p.Column == column)];
            if (inner.Count > 1) throw new ValueException($"\"{part}\" is in row {whole.Id} {inner.Count} times: {string.Join(", ", inner.Select(t => t.Id))}. Say by its number which one.");
            if (inner.Count == 1) return inner[0];
            if (column < 0 || PanelReader.CellsOf((FrameworkElement)whole.Element)?[column] is not { } cell) throw Not("row");
            return new() { Element = cell, Kind = "cell", Id = whole.Id, Name = heads[column], Row = whole, Column = column, IsEnabled = cell.IsEnabled, Value = PanelReader.TextOf(cell), IsForUser = PanelReader.IsSecret(heads[column]) };
        }

        private static PanelThing Settable(PanelThing t) => t.IsLine && t.Parts.Where(p => p.Kind is "field" or "choice" or "check" or "toggle" or "slider" or "date" or "calendar" or "password").ToList() is [var only] ? only : t;

        internal static string Called(PanelThing t) => $"{(t.Kind is "cell" or "column" ? $"{t.Id}/{t.Name}" : t.Name.Length > 0 && !t.IsInner ? $"{t.Id} \"{t.Name}\"" : $"{t.Id}")}";

        private static HwndSource? WindowOf(DependencyObject element) => ItsThread.On(element, () => PresentationSource.FromDependencyObject(element) as HwndSource);

        private PanelPage? Titled(PanelTarget what) => what is { Id: 0, Part: "" } ? look().FirstOrDefault(p => !p.IsPanel && !p.IsPopup && PanelThing.IsSame(p.Title, what.Name)) : null;

        private HwndSource? Elsewhere(PanelAction a)
        {
            if (stage.Windows.All(w => HwndSource.FromHwnd(w.Handle)?.CheckAccess() != false)) return null;
            var window = a.Verb == PanelVerb.Key ? stage.Active is { } active ? HwndSource.FromHwnd(active.Handle) : null
                : a.Verb == PanelVerb.Close && Titled(a.Target) is { } page ? page.Source : WindowOf(Find(a.Target).Element);
            return window?.CheckAccess() == false ? window : null;
        }

        public async Task Do(PanelAction a, CancellationToken cancel)
        {
            cancel.ThrowIfCancellationRequested();
            if (Elsewhere(a) is { } window)
            {
                await window.Dispatcher.InvokeAsync(() => Do(a, cancel), DispatcherPriority.Normal, cancel).Task.Unwrap();
                return;
            }
            (var written, _written) = (_written, null);
            switch (a.Verb)
            {
                case PanelVerb.Press: await Press(Find(a.Target), cancel); break;
                case PanelVerb.Double: await Press(Find(a.Target), cancel, times: 2); break;
                case PanelVerb.Menu: await Press(Find(a.Target), cancel, button: 1); break;
                case PanelVerb.Set: await Set(Find(a.Target), a.Value, cancel); break;
                case PanelVerb.Open: await Open(Find(a.Target), true, cancel); break;
                case PanelVerb.Close when Titled(a.Target) is { Source.RootVisual: System.Windows.Window w }:
                    SystemCommands.CloseWindow(w);
                    await Idle();
                    break;
                case PanelVerb.Close: await Open(Find(a.Target), false, cancel); break;
                case PanelVerb.Drag: await Drag(Find(a.Target), a.To, cancel); break;
                case PanelVerb.Key:
                    if (written?.CheckAccess() == true && written is { IsVisible: true, IsEnabled: true } && written.Focus()) await Idle();
                    await Key(a.Value, cancel);
                    break;
                default: throw new ArgumentOutOfRangeException(nameof(a), a.Verb, null);
            }
        }

        private Control? _written;

        private static void MayUse(PanelThing t)
        {
            if (t.IsForUser) throw new ValueException($"Only the user can do that with {Called(t)}. Ask them with: ask <what to do>.");
            if (!t.IsEnabled) throw new ValueException($"{Called(t)} is disabled now.");
            if (t.IsText) throw new ValueException($"{Called(t)} can only be read.");
        }

        private async Task Press(PanelThing t, CancellationToken cancel, int button = 0, int times = 1)
        {
            MayUse(t);

            if (button == 0 && times == 1 && t.Element is ButtonBase { Focusable: true } b && PointOf(t) == null && Above(b) != null && b.Focus() && b.IsKeyboardFocused)
            {
                await Idle();
                Strike(0x20);
                await Idle();
                return;
            }
            var (x, y) = await Come(t, cancel);
            for (var i = 0; i < times; i++)
            {
                stage.PressMouse(button, true, x, y, i == 0);
                if (times == 1) await Idle();
                stage.PressMouse(button, false, x, y);
            }
            await Idle();
        }

        private async Task Set(PanelThing t, string value, CancellationToken cancel)
        {
            t = Settable(t);
            MayUse(t);
            switch (t.Element)
            {
                case ComboBox c: await Choose(c, t, value, cancel); break;
                case Slider s: await Slide(s, t, value, cancel); break;
                case DatePicker or System.Windows.Controls.Calendar: await SetDate(t, value, cancel); break;
                case ToggleButton b when t.Kind is "check" or "toggle" or "radio": await Turn(t, () => b.IsChecked, OnOff(value) ?? throw new ValueException($"{Called(t)} is only on or off, and not \"{value}\"."), cancel); break;
                case ToggleButton { TemplatedParent: Expander }: await Open(t, OnOff(value) ?? throw new ValueException($"{Called(t)} is only open or closed."), cancel); break;
                case UIElement cell when t.Kind == "cell": await SetCell(cell, t, value, cancel); break;
                case Control box when t.Kind == "field":
                    await Press(t, cancel);
                    if (!box.IsKeyboardFocusWithin && !box.Focus()) throw new ValueException($"{Called(t)} does not take the keyboard.");
                    await Write(value, cancel);

                    if (box is TextBoxBase { AcceptsTab: true } || box is not TextBoxBase) box.MoveFocus(new(FocusNavigationDirection.Next)); else Strike(9);
                    await Idle();
                    _written = box;
                    break;
                default: throw new ValueException($"{Called(t)} is a {t.Kind}. It has no value that can be set.");
            }
            if (t.Kind != "cell") HasTaken(t, OnOff(value) is { } isOn && t.Element is ToggleButton ? isOn ? "on" : "off" : value);
        }

        private void HasTaken(PanelThing t, string wanted)
        {

            if (look().SelectMany(p => p.Things).FirstOrDefault(x => x.Element == t.Element) is not { Value: { } now } its) return;
            if (its.Notes.Find(n => n.StartsWith("wrong: ", StringComparison.Ordinal)) is { } wrong) throw new ValueException($"{Called(t)} does not take \"{wanted}\": {wrong["wrong: ".Length..]}");

            if (now != t.Value || now.EndsWith('…') || (wanted.Trim().Length == 0 ? now.Length == 0 : now.Contains(wanted.Trim(), StringComparison.CurrentCultureIgnoreCase))) return;
            throw new ValueException($"{Called(t)} has not taken \"{wanted}\". It is still {(now.Length > 0 ? $"\"{now}\"" : "empty")}.");
        }

        private static bool? OnOff(string value) => value.Trim().ToLowerInvariant() switch { "on" or "yes" or "true" or "1" or "open" or "checked" => true, "off" or "no" or "false" or "0" or "closed" or "unchecked" => false, _ => null };

        private async Task Turn(PanelThing t, Func<bool?> now, bool wanted, CancellationToken cancel)
        {

            for (var i = 0; i < 2 && now() != wanted && (i == 0 || look().Any(p => p.Things.Any(x => x.Element == t.Element))); i++) await Press(t, cancel);
        }

        private async Task Open(PanelThing t, bool wanted, CancellationToken cancel)
        {
            MayUse(t);
            switch (t.Element)
            {
                case ComboBox c when c.IsDropDownOpen != wanted:
                    await Press(t, cancel);
                    c.IsDropDownOpen = wanted;
                    await Idle();
                    break;
                case ComboBox: break;
                case ToggleButton { TemplatedParent: Expander e }: if (e.IsExpanded != wanted) await Press(t, cancel); break;
                case ToggleButton b when t.Kind == "toggle": await Turn(t, () => b.IsChecked, wanted, cancel); break;
                case HeaderedItemsControl branch when t.Kind == "branch":
                    bool IsOpen() => branch is TreeViewItem i ? i.IsExpanded : PanelReader.Flag(branch, "IsExpanded");
                    if (IsOpen() == wanted) break;
                    if (!branch.HasItems) throw new ValueException($"There is nothing in {Called(t)}.");

                    if (PanelReader.Below(branch).TakeWhile(x => x is not ItemsPresenter).OfType<ToggleButton>().FirstOrDefault(b => b.TemplatedParent == branch && b.IsVisible) is { } arrow)
                        await Press(new() { Element = arrow, Kind = "toggle", Id = t.Id, Name = t.Name, IsEnabled = arrow.IsEnabled }, cancel);
                    if (IsOpen() != wanted) await Press(t, cancel, times: 2);
                    if (IsOpen() != wanted) branch.GetType().GetProperty("IsExpanded")?.SetValue(branch, wanted);
                    await Idle();
                    break;
                default:
                    if (!wanted) throw new ValueException($"{Called(t)} is a {t.Kind} and cannot be closed.");
                    await Press(t, cancel, times: t.Kind == "row" ? 2 : 1);
                    break;
            }
        }

        private async Task Choose(ComboBox c, PanelThing t, string value, CancellationToken cancel)
        {
            if (!c.IsDropDownOpen) { await Press(t, cancel); c.IsDropDownOpen = true; await Idle(); }
            c.UpdateLayout();
            var (index, words) = IndexOf(c, value);
            if (index < 0)
            {
                c.IsDropDownOpen = false;
                await Idle();
                if (!c.IsEditable) throw new ValueException($"{Called(t)} has no choice \"{value}\". It has: {string.Join(" | ", words.Take(MostTold))}{(words.Count > MostTold ? $" and {words.Count - MostTold} more, read \"{t.Id}\"" : "")}.");
                c.Focus();
                await Write(value, cancel);
                Strike(9);
                await Idle();
                return;
            }
            if (PanelReader.Bring(c, index) is not { } row) throw new ValueException($"\"{value}\" cannot be reached in {Called(t)}.");
            await Press(new() { Element = row, Kind = "row", Id = t.Id, Name = value, IsEnabled = row.IsEnabled }, cancel);
            if (c.IsDropDownOpen) { c.IsDropDownOpen = false; await Idle(); }
        }

        internal static (int Index, IReadOnlyList<string> Words) IndexOf(ItemsControl list, string value)
        {
            var said = list.Items.Cast<object>().Select(i => PanelReader.WordsOrSign(Readable.WordsOf(list, i))).ToList();
            int In(List<string> words) => words.IndexOf(value) is >= 0 and var i ? i : words.FindIndex(w => PanelThing.IsSame(w, value));
            if (In(said) is >= 0 and var index) return (index, said);

            var seen = Enumerable.Range(0, Math.Min(list.Items.Count, MostSearched)).Select(i => PanelReader.Bring(list, i) is { } row ? PanelReader.TextOf(row) : "").ToList();
            return (In(seen), seen.All(w => w.Length == 0) ? said : seen);
        }

        private async Task Slide(Slider s, PanelThing t, string text, CancellationToken cancel)
        {
            if (!double.TryParse(text, NumberStyles.Float, CultureInfo.InvariantCulture, out var value) && !double.TryParse(text, out value) || value < s.Minimum || value > s.Maximum)
                throw new ValueException($"{Called(t)} goes from {s.Minimum.ToString("0.##", CultureInfo.InvariantCulture)} to {s.Maximum.ToString("0.##", CultureInfo.InvariantCulture)}, and not to \"{text}\".");
            bool IsThere() => Math.Abs(s.Value - value) < 1e-6 * Math.Max(1, s.Maximum - s.Minimum);
            if (IsThere()) return;
            await Come(t, cancel);

            if (PanelReader.Below(s).OfType<Track>().FirstOrDefault() is { Thumb: { } knob } track && PointOf(knob, null) is { } from)
            {
                var isAcross = s.Orientation == Orientation.Horizontal;
                var each = isAcross ? track.ValueFromDistance(1, 0) : track.ValueFromDistance(0, 1);
                if (each != 0 && !double.IsNaN(each))
                {
                    var way = (value - s.Value) / each * ScaleOf(s);
                    var (x, y) = isAcross ? (from.X + (int)Math.Round(way), from.Y) : (from.X, from.Y + (int)Math.Round(way));
                    await MoveTo(from.X, from.Y, cancel);
                    stage.PressMouse(0, true, from.X, from.Y, true);
                    await MoveTo(x, y, cancel);
                    stage.PressMouse(0, false, x, y);
                    await Idle();
                }
            }

            for (var i = 0; i < 20 && !IsThere() && s.SmallChange > 0 && Math.Abs(s.Value - value) >= s.SmallChange * 0.99; i++)
            {
                s.Focus();
                Strike(s.Value < value ? 0x27 : 0x25);
                await Idle();
            }
            if (!IsThere()) s.SetCurrentValue(RangeBase.ValueProperty, value);
        }

        private async Task SetDate(PanelThing t, string value, CancellationToken cancel)
        {
            if (!DateTime.TryParseExact(value, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var day)) throw new ValueException($"{Called(t)} takes a date like 2026-12-24, and not \"{value}\".");
            if (t.Element is DatePicker p)
            {
                if (PanelReader.Below(p).OfType<DatePickerTextBox>().FirstOrDefault() is not { } box) { p.SetCurrentValue(DatePicker.SelectedDateProperty, day); return; }
                await Press(new() { Element = box, Kind = "field", Id = t.Id, Name = t.Name, IsEnabled = box.IsEnabled }, cancel);
                await Write(day.ToString("d", CultureInfo.CurrentCulture), cancel);
                Strike(13);
                await Idle();
                return;
            }
            var all = (System.Windows.Controls.Calendar)t.Element;
            all.SetCurrentValue(System.Windows.Controls.Calendar.DisplayDateProperty, day);
            all.UpdateLayout();
            if (PanelReader.Below(all).OfType<CalendarDayButton>().FirstOrDefault(b => b.DataContext is DateTime d && d.Date == day) is not { } button) throw new ValueException($"{value} cannot be chosen in {Called(t)}.");
            await Press(new() { Element = button, Kind = "button", Id = t.Id, Name = value, IsEnabled = button.IsEnabled }, cancel);
        }

        private async Task SetCell(UIElement place, PanelThing t, string value, CancellationToken cancel)
        {
            if (place is not DataGridCell { Column: { } column } || ItemsControl.ItemsControlFromItemContainer(t.Row!.Element) is not DataGrid grid) throw new ValueException($"There is nothing in {Called(t)} that can be changed there. Perhaps \"double {t.Id}\" opens it.");
            if (grid.IsReadOnly || column.IsReadOnly) throw new ValueException($"{Called(t)} cannot be changed.");
            DataGridCell Cell() => PanelReader.CellsOf((FrameworkElement)t.Row.Element)?[t.Column] as DataGridCell ?? throw new ValueException($"{Called(t)} is not there any more.");
            await Press(t, cancel);
            if (column is DataGridCheckBoxColumn)
            {
                bool? Now() => PanelReader.Below(Cell()).OfType<CheckBox>().FirstOrDefault()?.IsChecked;
                var wanted = OnOff(value) ?? throw new ValueException($"{Called(t)} is only on or off, and not \"{value}\".");
                for (var i = 0; i < 2 && Now() != wanted; i++) { Strike(0x20, " "); await Idle(); }
                Strike(13);
                await Idle();
                return;
            }
            if (!Cell().IsEditing) { Strike(0x71); await Idle(); }
            if (!Cell().IsEditing) { grid.BeginEdit(); await Idle(); }
            Cell().UpdateLayout();
            var editor = PanelReader.Below(Cell()).FirstOrDefault(x => x is TextBox or ComboBox);
            if (!Cell().IsEditing || editor == null) throw new ValueException($"{Called(t)} cannot be changed there.");
            GuardFocus();
            if (editor is ComboBox c) await Choose(c, new() { Element = c, Kind = "choice", Id = t.Id, Name = t.Name }, value, cancel);
            else { ((UIElement)editor).Focus(); await Write(value, cancel); }
            Strike(13);
            await Idle();

            if (!Cell().IsEditing) return;
            var why = Validation.GetErrors(editor).FirstOrDefault()?.ErrorContent;
            for (var i = 0; i < 2; i++) { Strike(0x1B); await Idle(); }
            throw new ValueException($"{Called(t)} does not take \"{value}\"{(why != null ? $": {why}" : "")}.");
        }

        private async Task Drag(PanelThing from, PanelTarget target, CancellationToken cancel)
        {
            MayUse(from);
            var to = Find(target);
            if (to.IsForUser) MayUse(to);
            if (!to.Element.CheckAccess()) throw new ValueException($"{Called(from)} and {Called(to)} are in windows that know nothing of each other.");

            var (bx, by) = await Come(to, cancel, isMoved: false);
            var (ax, ay) = await Come(from, cancel);
            if (PointOf(to) is not { } there) throw new ValueException($"{Called(from)} and {Called(to)} are too far from each other to be seen at once.");
            (bx, by) = there;
            stage.PressMouse(0, true, ax, ay, true);

            for (var i = 1; i <= 8; i++) { stage.MoveMouse(ax + 2 * i, ay + (Cells.On ? 0 : i)); await Idle(); }
            await MoveTo(bx, by, cancel);
            for (var i = 0; i < 2; i++) { stage.MoveMouse(bx + (i + 1) % 2, by); await Idle(); }
            await Idle();
            var isRefused = stage.Desktop.MayDrop == false;
            if (isRefused) { Strike(0x1B); await Idle(); }
            stage.PressMouse(0, false, bx, by);
            await Idle();
            if (isRefused) throw new ValueException($"{Called(from)} cannot be let go on {Called(to)}.");
        }

        private async Task<(int X, int Y)> Come(PanelThing t, CancellationToken cancel, bool isMoved = true)
        {

            for (var i = 0; i < 3 && look() is [{ IsPopup: true, Title: "Menu" or "Choices" }, ..] open && PresentationSource.FromDependencyObject(t.Element) is var its && open.All(p => !p.IsPopup || p.Source != its); i++)
            {
                Strike(0x1B);
                await Idle();
            }
            if (PointOf(t) is not { } at)
            {
                var shown = t.Kind == "branch" ? PanelReader.OwnParts(t.Element).OfType<FrameworkElement>().FirstOrDefault(e => e.IsVisible) ?? t.Element : t.Element;
                if (shown is FrameworkElement e) { e.BringIntoView(); e.UpdateLayout(); }
                else (shown as FrameworkContentElement)?.BringIntoView();
                await Idle();
                var there = PointOf(t);

                for (var i = 0; i < 3 && there == null && Enlarge(shown as UIElement); i++) { await Idle(); there = PointOf(t); }
                at = there ?? throw new ValueException($"The mouse does not get to {Called(t)}. {WhyNot(shown as UIElement)}");
            }
            if (isMoved) await MoveTo(at.X, at.Y, cancel);
            return at;
        }

        private bool Enlarge(UIElement? e)
        {
            if (e == null || PresentationSource.FromVisual(e) is not HwndSource { RootVisual: UIElement root } source) return false;
            var end = e.TransformToAncestor(root).TransformBounds(new(e.RenderSize)).BottomRight;

            var room = PanelReader.RoomOf(e, root, out _);
            if (room.IsEmpty) room = new(root.RenderSize);
            var (more, below) = (Math.Max(end.X - room.Right, 0), Math.Max(end.Y - room.Bottom, 0));
            if (more == 0 && below == 0) return false;
            var (width, height) = (root.RenderSize.Width + more, root.RenderSize.Height + below);
            if (source.Handle == stage.First?.Handle)
            {
                var size = (Vector)root.PointToScreen(new(width, height)) - (Vector)root.PointToScreen(new());
                return stage.Enlarge((int)Math.Ceiling(size.X), (int)Math.Ceiling(size.Y));
            }
            if (root is not System.Windows.Window { ResizeMode: ResizeMode.CanResize or ResizeMode.CanResizeWithGrip } window) return false;
            (window.Width, window.Height) = (Math.Min(width, window.MaxWidth), Math.Min(height, window.MaxHeight));
            return true;
        }

        private static string WhyNot(UIElement? e) =>
            e == null || PresentationSource.FromVisual(e) == null ? "It is gone."
            : PanelReader.Reach(e) is "out of sight" or "squeezed" ? "It is out of sight, and nothing there can be scrolled."
            : Above(e) is not { } above ? "Something lies over it."
            : ItsThread.On(above, () => (above.RootVisual as System.Windows.Window)?.Title) is { } title ? $"The window \"{title}\" lies over it." : "A popup lies over it.";

        private static HwndSource? Above(UIElement e) => PresentationSource.FromVisual(e) is not HwndSource { RootVisual: UIElement root } source ? null : PanelReader.Points
            .Select(p => OnScreen(e, root, new(e.RenderSize.Width * p.X, e.RenderSize.Height * p.Y)))
            .Select(at => Portable.Windows.Window.At((int)at.X, (int)at.Y)?.Root?.Handle)
            .FirstOrDefault(h => h != null && h != source.Handle) is { } over ? HwndSource.FromHwnd(over) : null;

        private async Task MoveTo(int x, int y, CancellationToken cancel)
        {
            cancel.ThrowIfCancellationRequested();
            stage.MoveMouse(x, y);
            await Idle();
        }

        private static double ScaleOf(Visual e) => PresentationSource.FromVisual(e)?.CompositionTarget?.TransformToDevice.M11 ?? 1;

        private static (int X, int Y)? PointOf(PanelThing t)
        {
            if (t.Element is ContentElement piece) return PointOf(piece);
            if (t.Element is not UIElement e) return null;
            if (t is not { Kind: "row" or "branch" }) return PointOf(e, null);

            var texts = t.Kind == "branch" ? PanelReader.OwnParts(e).Where(p => p is TextBlock) : t.Parts.Where(p => p.Kind == "text").Select(p => p.Element);
            foreach (var text in texts.OfType<UIElement>().Where(x => x.IsVisible)) if (PointOf(text, e) is { } at) return at;
            return t.Kind == "branch" && PanelReader.OwnParts(e).OfType<UIElement>().FirstOrDefault(p => p is { IsVisible: true } and not (ToggleButton or TextBoxBase or ComboBox)) is { } own ? PointOf(own, e) : PointOf(e, e);
        }

        private static (int X, int Y)? PointOf(ContentElement piece)
        {
            if (piece is not TextElement text) return null;
            DependencyObject? holder = text;
            while (holder is not (null or UIElement)) holder = ContentOperations.GetParent((ContentElement)holder) ?? LogicalTreeHelper.GetParent(holder);
            if (holder is not UIElement e || PresentationSource.FromVisual(e) is not HwndSource { RootVisual: UIElement root }) return null;
            var place = text.ContentStart.GetCharacterRect(LogicalDirection.Forward);
            var at = OnScreen(e, root, new(place.X + 3, place.Y + place.Height / 2));
            return root.InputHitTest(root.PointFromScreen(at)) != null ? ((int)at.X, (int)at.Y) : null;
        }

        private static Point OnScreen(UIElement e, UIElement root, Point p)
        {
            if (!Cells.On) return e.PointToScreen(p);
            var at = e == root ? p : e.TransformToAncestor(root).Transform(p);
            return root.PointToScreen(new(Math.Floor(at.X / 8) * 8, Math.Floor(at.Y / 16) * 16));
        }

        private static (int X, int Y)? PointOf(UIElement e, UIElement? row)
        {
            if (PresentationSource.FromVisual(e) is not HwndSource { RootVisual: UIElement root } source) return null;
            foreach (var (x, y) in PanelReader.Points)
            {
                var at = OnScreen(e, root, new(e.RenderSize.Width * x, e.RenderSize.Height * y));
                if (Portable.Windows.Window.At((int)at.X, (int)at.Y)?.Root?.Handle != source.Handle) continue;
                if (PanelReader.HitAt(root, root.PointFromScreen(at)) is not { } hit) continue;
                var its = row ?? e;
                if (hit != its && !its.IsAncestorOf(hit)) continue;
                if (row != null && IsOther(hit, row)) continue;
                return ((int)at.X, (int)at.Y);
            }
            return null;
        }

        private static bool IsOther(DependencyObject hit, UIElement row)
        {
            for (var e = hit; e != null && e != row; e = VisualTreeHelper.GetParent(e)) if (e is ButtonBase or TextBoxBase or PasswordBox or Selector or RangeBase or Thumb && e is not DataGridRowHeader) return true;
            return false;
        }

        private static readonly Dictionary<string, int> Names = new(StringComparer.OrdinalIgnoreCase)
        {
            ["Enter"] = 13, ["Return"] = 13, ["Escape"] = 27, ["Esc"] = 27, ["Tab"] = 9, ["Space"] = 32, ["Delete"] = 46, ["Del"] = 46, ["Backspace"] = 8, ["Insert"] = 45, ["Home"] = 36, ["End"] = 35,
            ["PageUp"] = 33, ["PageDown"] = 34, ["Left"] = 37, ["Up"] = 38, ["Right"] = 39, ["Down"] = 40, ["Ctrl"] = 0x11, ["Control"] = 0x11, ["Shift"] = 0x10, ["Alt"] = 0x12,
        };

        [GeneratedRegex(@"^(?<keys>\S+)(\s+(?<times>\d{1,2}))?$")] private static partial Regex Keys();

        private async Task Key(string text, CancellationToken cancel)
        {
            ValueException Wrong() => new($"There is no key \"{text}\". There is Enter, Escape, Tab, Space, Delete, Backspace, Up, Down, Left, Right, Home, End, PageUp, PageDown, F1 to F12, a letter or a digit, also Ctrl+A, or Down 3 for three times.");
            if (Keys().Match(text.Trim()) is not { Success: true } m) throw Wrong();
            var all = m.Groups["keys"].Value.Split('+', StringSplitOptions.RemoveEmptyEntries).Select(k => (Name: k, Number: Names.TryGetValue(k, out var n) ? n : k.Length == 1 && char.IsAsciiLetterOrDigit(k[0]) ? char.ToUpperInvariant(k[0]) : k[0] is 'F' or 'f' && int.TryParse(k[1..], out var f) && f is > 0 and <= 24 ? 0x6F + f : 0)).ToList();
            if (all.Count == 0 || all.Any(k => k.Number == 0)) throw Wrong();
            var (held, last) = (all[..^1], all[^1]);
            for (var i = m.Groups["times"].Success ? int.Parse(m.Groups["times"].Value, CultureInfo.InvariantCulture) : 1; i > 0; i--)
            {
                cancel.ThrowIfCancellationRequested();
                if (last.Number is not (9 or 27) || held.Count > 0) GuardFocus();
                foreach (var k in held) stage.PressKey(k.Number, true);
                Strike(last.Number, held.Count == 0 && last.Name.Length == 1 ? last.Name : last.Number == 32 && held.Count == 0 ? " " : "");
                foreach (var k in held.AsEnumerable().Reverse()) stage.PressKey(k.Number, false);
                await Idle();
            }
        }

        private void Strike(int key, string text = "")
        {
            if (key > 0) stage.PressKey(key, true);
            if (text.Length > 0) stage.Type(text);
            if (key > 0) stage.PressKey(key, false);
        }

        private void GuardFocus()
        {
            if (Keyboard.FocusedElement is PasswordBox) throw new ValueException("Private field.");
            foreach (var t in look().SelectMany(p => p.Things).Where(t => t.IsForUser && t.Element.CheckAccess()))
                if (t.Element is UIElement { IsKeyboardFocusWithin: true } or Button { IsDefault: true }) MayUse(t);
        }

        private async Task Write(string text, CancellationToken cancel)
        {
            cancel.ThrowIfCancellationRequested();
            GuardFocus();
            stage.PressKey(0x11, true);
            Strike('A');
            stage.PressKey(0x11, false);
            if (text.Length == 0) Strike(46);
            else if (text.Length > MostTyped || text.Contains('\n', StringComparison.Ordinal))
            {

                Clipboard.SetText(text.ReplaceLineEndings());
                stage.PressKey(0x11, true);
                Strike('V');
                stage.PressKey(0x11, false);
            }
            else
                foreach (var c in text)
                {
                    Strike(char.IsAsciiLetterOrDigit(c) ? char.ToUpperInvariant(c) : c == ' ' ? 32 : 0, c.ToString());
                    cancel.ThrowIfCancellationRequested();
                }
            await Idle();
        }

        internal static async Task Idle()
        {
            for (var i = 0; i < 2; i++) await Task.WhenAny(Dispatcher.CurrentDispatcher.InvokeAsync(static () => { }, DispatcherPriority.ContextIdle).Task, Task.Delay(1000));
        }
    }
}

namespace AppHost.Runtime
{
    using System.Windows;
    using System.Windows.Controls;
    using System.Windows.Media;

    internal sealed class PanelIds
    {

        private sealed record Spot(ItemsControl List, object Item, int Index, string Way)
        {
            public bool Equals(Spot? o) => o != null && o.List == List && o.Index == Index && o.Way == Way && (Index < 0 ? ReferenceEquals(o.Item, Item) : Equals(o.Item, Item));
            public override int GetHashCode() => HashCode.Combine(RuntimeHelpers.GetHashCode(List), Index, Way, Index < 0 ? RuntimeHelpers.GetHashCode(Item) : Item.GetHashCode());
        }

        private readonly ConditionalWeakTable<DependencyObject, StrongBox<int>> _ofElements = [];
        private readonly Dictionary<int, WeakReference<DependencyObject>> _elements = [];
        private readonly Dictionary<Spot, int> _ofSpots = [];
        private readonly Dictionary<int, Spot> _spots = [];

        private readonly Dictionary<int, string> _said = [];
        private readonly Dictionary<(DependencyObject Window, string Look, int X, int Y), int> _stood = [];
        private int _last, _lastText;

        public int Of(PanelThing thing)
        {
            if (thing is { IsText: true, Row: not null }) return 0;
            if (SpotOf(thing) is { } spot)
            {
                var isRow = spot.Way.Length == 0;
                if (!_ofSpots.TryGetValue(spot, out var known) && !(isRow && TakesOver(spot, thing.Said) && _ofSpots.TryGetValue(spot, out known))) _spots[_ofSpots[spot] = known = ++_last] = spot;
                if (isRow) _said[known] = thing.Said;
                return known;
            }
            var place = PlaceOf(thing);

            bool IsFree(int number) => !(_elements[number].TryGetTarget(out var its) && its != thing.Element && IsShown(its));
            int Next() => thing.IsText ? --_lastText : ++_last;
            if (!_ofElements.TryGetValue(thing.Element, out var id)) _ofElements.Add(thing.Element, id = new(_stood.TryGetValue(place, out var before) && IsFree(before) ? before : Next()));
            else if (!IsFree(id.Value)) id.Value = Next();
            if (!(_elements.TryGetValue(id.Value, out var its) && its.TryGetTarget(out var e) && e == thing.Element)) _elements[id.Value] = new(thing.Element);
            return _stood[place] = id.Value;
        }

        private static (DependencyObject, string, int, int) PlaceOf(PanelThing t) =>
            (PresentationSource.FromDependencyObject(t.Element)?.RootVisual ?? t.Element, t.IsText ? t.Line : $"{t.Kind} {t.Name}", t.Place.IsEmpty ? -1 : (int)t.Place.X, t.Place.IsEmpty ? -1 : (int)t.Place.Y);

        private bool TakesOver(Spot spot, string said)
        {
            if (spot.Index >= 0 || said.Length == 0) return false;
            var before = _ofSpots.Where(o => o.Key is { Way: "", Index: < 0 } && o.Key.List == spot.List && _said.GetValueOrDefault(o.Value) == said && IndexOf(o.Key) < 0).OrderBy(o => o.Value).FirstOrDefault().Key;
            if (before == null) return false;
            foreach (var (its, id) in _ofSpots.Where(o => o.Key.List == spot.List && ReferenceEquals(o.Key.Item, before.Item)).ToList())
            {
                _ofSpots.Remove(its);
                _spots[_ofSpots[its with { Item = spot.Item }] = id] = its with { Item = spot.Item };
            }
            return true;
        }

        private static Spot? SpotOf(PanelThing thing)
        {

            if ((thing.Row ?? thing) is not { Kind: "row", Element: { } row } || ItemsControl.ItemsControlFromItemContainer(row) is not { } list) return null;
            var item = list.ItemContainerGenerator.ItemFromContainer(row);
            if (item == DependencyProperty.UnsetValue || item == null) return null;
            return new(list, item, item is ValueType or string ? list.ItemContainerGenerator.IndexFromContainer(row) : -1, thing.Row == null ? "" : WayTo(thing.Element, row));
        }

        private static string WayTo(DependencyObject element, DependencyObject row)
        {
            var way = "";
            for (var e = element; e != row;)
            {
                if (e is not Visual)
                {
                    var above = LogicalTreeHelper.GetParent(e);
                    if (above == null) return way;
                    way = $"/{LogicalTreeHelper.GetChildren(above).Cast<object>().TakeWhile(c => c != e).Count()}!{way}";
                    e = above;
                    continue;
                }
                if (VisualTreeHelper.GetParent(e) is not { } p) return way;
                var i = 0;
                while (VisualTreeHelper.GetChild(p, i) != e) i++;
                way = $"/{i}{way}";
                e = p;
            }
            return way;
        }

        private static DependencyObject? Follow(DependencyObject row, string way)
        {
            var e = row;
            foreach (var step in way.Split('/', StringSplitOptions.RemoveEmptyEntries))
            {
                if (step.EndsWith('!')) e = LogicalTreeHelper.GetChildren(e).Cast<object>().ElementAtOrDefault(int.Parse(step[..^1])) as DependencyObject;
                else e = int.Parse(step) is var i && i < VisualTreeHelper.GetChildrenCount(e) ? VisualTreeHelper.GetChild(e, i) : null;
                if (e == null) return null;
            }
            return e;
        }

        public bool WasThere(int id) => id > 0 && id <= _last;

        private static int IndexOf(Spot s) => s.Index < 0 ? s.List.Items.IndexOf(s.Item) : s.Index < s.List.Items.Count && Equals(s.List.Items[s.Index], s.Item) ? s.Index : -1;
        private static bool IsShown(DependencyObject e) => PresentationSource.FromDependencyObject(e) != null && (e as UIElement)?.IsVisible != false;

        public DependencyObject? Find(int id)
        {
            if (_spots.TryGetValue(id, out var s))
                return ItsThread.On(s.List, () => IsShown(s.List) && IndexOf(s) is >= 0 and var i && PanelReader.Bring(s.List, i) is { } row ? Follow(row, s.Way) : null);
            return _elements.TryGetValue(id, out var its) && its.TryGetTarget(out var e) && ItsThread.On(e, () => IsShown(e)) ? e : null;
        }
    }
}

namespace AppHost.Runtime
{
    using System.Windows;
    using System.Windows.Automation;
    using System.Windows.Automation.Peers;
    using System.Windows.Automation.Provider;
    using System.Windows.Controls;
    using System.Windows.Controls.Primitives;
    using System.Windows.Documents;
    using System.Windows.Interop;
    using System.Windows.Media;
    using System.Windows.Shapes;
    using Calendar = System.Windows.Controls.Calendar;
    using Readable = Portable.Readable;

    internal sealed partial class PanelReader
    {

        internal const int MostRows = 25, MostBranches = 60;
        private const int MostName = 160, MostText = 600, MostValue = 300, MostChoices = 6;

        private const int MostInRow = 80;

        private readonly UIElement _root;
        private readonly List<PanelThing> _things = [];
        private readonly List<PanelThing> _nameless = [];
        private readonly List<PanelThing> _labels = [];
        private readonly Dictionary<ItemsControl, PanelThing> _lists = [];

        private readonly DependencyObject? _wanted;

        private bool _isWhole;

        private readonly HashSet<PanelThing> _found = [];

        private PanelReader(UIElement root, DependencyObject? wanted = null) => (_root, _wanted) = (root, wanted);

        public static PanelPage? Read(HwndSource source, PanelIds ids, Window? panel = null)
        {
            if (source is not { IsDisposed: false, RootVisual: UIElement { IsVisible: true } root }) return null;

            if (LogicalTreeHelper.GetParent(root) is Popup { IsOpen: false }) return null;
            var title = (root as Window)?.Title;
            if (title == null)
            {
                var first = Below(root).OfType<FrameworkElement>().Take(12).ToList();
                if (first.Any(e => e is ToolTip)) return null;
                title = first.Any(e => e is ContextMenu || e.TemplatedParent is MenuItem) ? "Menu" : first.Any(e => e.TemplatedParent is ComboBox) ? "Choices" : "Popup";
            }
            var r = new PanelReader(root);
            r.Go(root, default);
            return new(source, title, r.Finish(ids)) { IsPanel = root == panel, IsPopup = root is not Window };
        }

        public static IReadOnlyList<PanelThing> Whole(DependencyObject element, PanelIds ids)
        {
            if (RootOf(element) is not { } root) return [];

            foreach (var from in new[] { root, LineOf(element), element })
            {
                if (from == null) continue;
                var r = new PanelReader(root, element);
                r.Go(from, default);

                if (r._found.Count > 0) return r.Finish(ids, from == root);
            }
            return [];
        }

        public static string Alone(PanelThing thing, PanelIds ids)
        {

            if (thing.IsForUser) return thing.Line;
            if (thing.Element is ComboBox box) return $"{thing.Line}\n{AllChoices(box)}";
            return string.Join('\n', Lines(Whole(thing.Element, ids)));
        }

        public static IEnumerable<string> Lines(IReadOnlyList<PanelThing> things)
        {
            var all = things.ToHashSet();
            return things.Where(t => t.IsLine || !t.IsLabel && (t.Row == null || !all.Contains(t.Row))).Select(t => t.Line);
        }

        private static string AllChoices(ComboBox box)
        {
            var words = box.Items.Cast<object>().Select(i => WordsOrSign(Readable.WordsOf(box, i))).ToList();
            return words.TrueForAll(w => w.Length == 0) || !SaysWhatIsSeen(box) ? "Its choices can be read when it is open." : string.Join('\n', words.Select(w => $"- {w}"));
        }

        private static UIElement? RootOf(DependencyObject e) => PresentationSource.FromDependencyObject(e)?.RootVisual as UIElement;

        private static DependencyObject? LineOf(DependencyObject element)
        {
            static bool IsLine(DependencyObject d) => d is DataGridRow or ListBoxItem or TreeViewItem || IsOwnLine(d);
            static DependencyObject? Above(DependencyObject d) => d is Visual ? VisualTreeHelper.GetParent(d) : LogicalTreeHelper.GetParent(d);
            if (IsLine(element)) return null;
            for (var d = Above(element); d != null; d = Above(d))
                if (IsLine(d)) return d;
            return null;
        }

        private readonly record struct At(PanelThing? Row, int Column, bool IsNamed, int Level);

        private void All(DependencyObject d, At at)
        {
            var count = VisualTreeHelper.GetChildrenCount(d);

            var own = d is Panel { Children: var all } && all.Count == count ? all : null;
            for (var i = 0; i < count; i++) Go(own?[i] ?? VisualTreeHelper.GetChild(d, i), at);
        }

        private void Go(DependencyObject d, At at)
        {
            if (d != _wanted || _isWhole) { Walk(d, at); return; }

            _isWhole = true;
            try { Walk(d, at with { Level = 0 }); }
            finally { _isWhole = false; }
        }

        private void Walk(DependencyObject d, At at)
        {
            if (d is UIElement { IsVisible: false } or UIElement { Opacity: < 0.02 }) return;
            if (d is UIElement { RenderSize: { Width: < 0.5 } or { Height: < 0.5 } } and not Panel and not Decorator) return;
            if (IsWeb(d)) { Add(d, "web page", at); return; }
            if (IsSign(d)) return;
            switch (d)
            {
                case PasswordBox p: Add(p, "password", at); return;
                case TextBox t: Field(t, t.Text, t.IsReadOnly, at); return;
                case RichTextBox t: Field(t, new TextRange(t.Document.ContentStart, t.Document.ContentEnd).Text, t.IsReadOnly, at); return;
                case FlowDocumentScrollViewer { Document: { } text }: Say(d, new TextRange(text.ContentStart, text.ContentEnd).Text, at); return;
                case FlowDocumentReader { Document: { } text }: Say(d, new TextRange(text.ContentStart, text.ContentEnd).Text, at); return;
                case ComboBox c when Readable.IsOnlyShown(c) || !c.IsHitTestVisible: Say(c, Chosen(c), at); return;
                case ComboBox c: Add(c, "choice", at, value: Chosen(c), notes: [Choices(c)]); return;
                case DatePicker p: Add(p, "date", at, value: p.SelectedDate?.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture) ?? ""); return;
                case Calendar c: Add(c, "calendar", at, value: c.SelectedDate?.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture) ?? ""); return;
                case Slider s: Add(s, "slider", at, value: Number(s.Value), notes: [$"{Number(s.Minimum)} to {Number(s.Maximum)}"]); return;
                case ProgressBar b: Add(b, "progress", at, value: b.IsIndeterminate ? "busy" : $"{Number(b.Value)} of {Number(b.Maximum)}"); return;

                case ScrollBar or GridSplitter or Thumb or Separator: return;

                case ToggleButton { TemplatedParent: TreeViewItem or ComboBox }: return;
                case ToggleButton { TemplatedParent: HeaderedItemsControl line } when IsOwnLine(line): return;
                case ToggleButton { TemplatedParent: ToolBar, IsEnabled: false }: return;
                case ToggleButton { TemplatedParent: Expander e } b: Add(b, "expander", at, TextOf(b), notes: [e.IsExpanded ? "open" : "closed"]); return;

                case CheckBox { IsHitTestVisible: false } c when at.Row != null: Say(c, OnOff(c.IsChecked), at); return;
                case CheckBox c: Add(c, "check", at, TextOf(c), notes: [OnOff(c.IsChecked)]); return;
                case RadioButton c: Add(c, "radio", at, TextOf(c), notes: [c.IsChecked == true ? "on" : null]); return;
                case ToggleButton b: Add(b, "toggle", at, TextOf(b), notes: [OnOff(b.IsChecked)]); return;

                case DataGridColumnHeader or GridViewColumnHeader or DataGridColumnHeadersPresenter or GridViewHeaderRowPresenter or DataGridRowHeader: return;

                case ButtonBase { Command: { } all } when all == DataGrid.SelectAllCommand: return;
                case ButtonBase b: Add(b, "button", at, TextOf(b)); return;
                case TabItem t: Add(t, "tab", at, TextOf(t), notes: [t.IsSelected ? "open" : null]); All(t, at with { IsNamed = true }); return;
                case TreeViewItem or HeaderedItemsControl when d is TreeViewItem || IsOwnLine(d): Branch((HeaderedItemsControl)d, at); return;
                case DataGridRow or ListBoxItem: Row((FrameworkElement)d, at); return;

                case MenuItem m when Below(m).Any(x => x is TextBox { IsVisible: true } or ComboBox { IsVisible: true }): All(m, at); return;
                case MenuItem m: Add(m, "menu", at, TextOf(m), notes: [m.HasItems ? "has more" : null, m.IsChecked ? "on" : null]); return;
                case TextBlock t:
                    if (!at.IsNamed) Say(t, t.Text, at);
                    foreach (var h in Links(t)) Add(h, "link", at, Clean(new TextRange(h.ContentStart, h.ContentEnd).Text));

                    All(t, at with { IsNamed = true });
                    return;
                case AccessText t: if (!at.IsNamed) Say(t, WithoutKeys(t.Text), at); return;
                case Image { Source: { } from } i: Picture(i, from, at); return;
                case ItemsControl list when list is ListBox or DataGrid or TreeView: ListOf(list, at); All(list, at); return;
            }
            if (d is Control { Focusable: true } own && !IsOfWpf(own) && !Below(own).Any(x => x is TextBoxBase or PasswordBox or ButtonBase or Selector or RangeBase)
                && UIElementAutomationPeer.CreatePeerForElement(own)?.GetPattern(PatternInterface.Value) is IValueProvider text0)
            {

                Field(own, text0.Value, text0.IsReadOnly, at);
                return;
            }

            if (!at.IsNamed && at.Row == null && d is FrameworkElement { IsEnabled: true } any and not (Window or ScrollViewer or UserControl) && Readable.IsPressed(any) && IsOneThing(any))
            {
                Add(any, "area", at, Short(TextOf(any), MostName));
                All(any, at with { IsNamed = true });
                return;
            }
            if (d is FrameworkElement drawn && !IsOfWpf(drawn)) Drawing(drawn, at);
            All(d, at);
        }

        private void Branch(HeaderedItemsControl d, At at)
        {
            var top = d;
            while (ItemsControl.ItemsControlFromItemContainer(top) is HeaderedItemsControl above && (above is TreeViewItem || IsOwnLine(above))) top = above;
            var list = ItemsControl.ItemsControlFromItemContainer(top) is { } tree ? ListOf(tree, at) : null;
            if (list != null && ++list.Last > MostBranches && !_isWhole) return;
            var parts = OwnParts(d);
            var isOpen = d is TreeViewItem i ? i.IsExpanded : Flag(d, "IsExpanded");

            var text = string.Join(' ', parts.Where(p => p is not (ToggleButton or TextBoxBase or ComboBox or PasswordBox)).Select(p => TextOf(p)).Where(t => t.Length > 0));
            var line = Add(d, "branch", at with { Row = null }, Short(text, MostName), notes: [d.HasItems ? isOpen ? "open" : $"closed, {d.Items.Count} in it" : null, (d is TreeViewItem t ? t.IsSelected : Flag(d, "IsSelected")) ? "chosen" : null], list: list);
            foreach (var p in parts) Go(p, at with { Row = line, IsNamed = true });

            if (line is { Name: "", Tip: "", Parts.Count: 0 } && !d.HasItems && !Below(d).Any(x => x is Image or Shape and not Rectangle)) { _things.Remove(line); _nameless.Remove(line); }
            if (isOpen && Below(d).OfType<ItemsPresenter>().FirstOrDefault() is { } below) All(below, at with { Level = at.Level + 1 });
        }

        private void Row(FrameworkElement d, At at)
        {
            var list = ItemsControl.ItemsControlFromItemContainer(d) is { } owner ? ListOf(owner, at) : null;
            if (list != null)
            {
                var number = ((ItemsControl)list.Element).ItemContainerGenerator.IndexFromContainer(d) + 1;
                if (list.First > 0 && number >= list.First + MostRows || list.Last - list.First >= MostRows - 1 && list.First > 0) return;
                if (list.First == 0) list.First = number;
                list.Last = number;
            }

            if (!d.IsEnabled && TextOf(d).Length == 0 && Tip(d).Length == 0) return;
            var row = Add(d, "row", at with { Row = null }, notes: [d is DataGridRow { IsSelected: true } or ListBoxItem { IsSelected: true } ? "chosen" : null], list: list);
            if (CellsOf(d) is { } cells)
            {
                for (var i = 0; i < cells.Count; i++) if (cells[i] is { } cell) Go(cell, at with { Row = row, Column = i, IsNamed = false });
                foreach (var more in Below(d).OfType<DataGridDetailsPresenter>().Where(p => p.IsVisible).Take(1)) All(more, at with { Row = null });
            }
            else All(d, at with { Row = row, Column = 0, IsNamed = false });
        }

        private PanelThing ListOf(ItemsControl list, At at)
        {
            if (_lists.TryGetValue(list, out var known)) return known;
            return _lists[list] = Add(list, "list", at, heads: [.. ColumnsOf(list).Select(c => c.Head)], count: list.Items.Count);
        }

        internal static IReadOnlyList<(object Column, string Head)> ColumnsOf(ItemsControl list)
        {
            IEnumerable<(object Column, object? Head)> all = list switch
            {
                DataGrid g => g.Columns.Where(c => c.Visibility == Visibility.Visible).OrderBy(c => c.DisplayIndex).Select(c => ((object)c, (object?)c.Header)),
                ListView { View: GridView v } => v.Columns.Select(c => ((object)c, (object?)c.Header)),
                _ => [],
            };
            var heads = HeadsOf(list).ToList();
            return [.. all.Select(c => (c.Column, heads.FirstOrDefault(h => ColumnOf(h) == c.Column) is { } head && TextOf(head) is { Length: > 0 } text ? Short(text, 60) : c.Head is string s ? Clean(s) : "?"))];
        }

        private static object? ColumnOf(FrameworkElement head) => head switch { DataGridColumnHeader h => h.Column, GridViewColumnHeader h => h.Column, _ => null };

        internal static IEnumerable<FrameworkElement> HeadsOf(ItemsControl list)
        {
            IEnumerable<FrameworkElement> In(DependencyObject d)
            {
                for (var i = 0; i < VisualTreeHelper.GetChildrenCount(d); i++)
                {
                    var c = VisualTreeHelper.GetChild(d, i);
                    if (c is DataGridColumnHeader { Column: not null } or GridViewColumnHeader { Column: not null }) yield return (FrameworkElement)c;

                    else if (c is not (DataGridRow or ListBoxItem)) foreach (var h in In(c)) yield return h;
                }
            }
            return list is DataGrid or ListView { View: GridView } ? In(list) : [];
        }

        internal static IReadOnlyList<UIElement?>? CellsOf(FrameworkElement row)
        {
            if (row is DataGridRow && ItemsControl.ItemsControlFromItemContainer(row) is DataGrid grid)
            {
                var cells = Below(row).OfType<DataGridCell>().ToList();
                return [.. ColumnsOf(grid).Select(c => cells.FirstOrDefault(x => x.Column == c.Column))];
            }
            if (row is ListViewItem && ItemsControl.ItemsControlFromItemContainer(row) is ListView { View: GridView v } && Below(row).OfType<GridViewRowPresenter>().FirstOrDefault() is { } line)
                return [.. v.Columns.Select((_, i) => i < VisualTreeHelper.GetChildrenCount(line) ? VisualTreeHelper.GetChild(line, i) as UIElement : null)];
            return null;
        }

        internal static FrameworkElement? Bring(ItemsControl list, int index)
        {
            if (index < 0 || index >= list.Items.Count) return null;
            var rows = list.ItemContainerGenerator;
            if (rows.ContainerFromIndex(index) is FrameworkElement { IsVisible: true } there) return there;
            if (!list.IsGrouping && Readable.PanelOf(list) is VirtualizingPanel panel) panel.BringIndexIntoViewPublic(index);
            else if (list is DataGrid g) g.ScrollIntoView(list.Items[index]);
            else if (list is ListBox b) b.ScrollIntoView(list.Items[index]);
            list.UpdateLayout();
            return rows.ContainerFromIndex(index) as FrameworkElement;
        }

        private PanelThing Add(DependencyObject e, string kind, At at, string words = "", string? value = null, IEnumerable<string?>? notes = null, IReadOnlyList<string>? heads = null, int count = 0, PanelThing? list = null)
        {
            var name = Clean(words);
            if (name.Length == 0 && kind is not ("row" or "text")) name = Clean(AutomationProperties.GetName(e));
            if (name.Length == 0 && WholeOf(e) is { } whole && whole != e) name = Clean(AutomationProperties.GetName(whole));
            if (name.Length == 0 && kind is not ("row" or "text") && e is UIElement u && AutomationProperties.GetLabeledBy(u) is { } by) name = TextOf(by);
            var thing = new PanelThing
            {
                Element = e, Kind = kind, Name = Short(name, MostName), Value = value, Row = at.Row, Column = at.Column, Level = at.Level, List = list, Heads = heads ?? [], Count = count,
                IsEnabled = (e as UIElement)?.IsEnabled ?? (e as ContentElement)?.IsEnabled ?? true, Place = Where(e as UIElement ?? AboveOf(e)), Tip = Tip(e),
            };
            foreach (var note in notes ?? []) if (note != null) thing.Notes.Add(note);
            if (!thing.IsText && !thing.IsEnabled) thing.Notes.Add("disabled");
            if (e is FrameworkElement && Validation.GetHasError(e)) thing.Notes.Add($"wrong: {Short(Clean(Validation.GetErrors(e).FirstOrDefault()?.ErrorContent?.ToString()), MostName)}");
            _things.Add(thing);
            if (_isWhole) _found.Add(thing);
            at.Row?.Parts.Add(thing);
            if (thing.Name.Length == 0 && !thing.IsLine && kind != "web page") _nameless.Add(thing);
            return thing;
        }

        private void Say(DependencyObject d, string? words, At at)
        {
            var text = Clean(words);

            if (text.Length == 0 && at.Row != null && SignOf(words) is { Length: > 0 } sign) text = Tip(d) is { Length: > 0 } tip ? tip : sign;
            if (text.Length == 0) return;
            var isCut = at.Row != null && d is TextBlock { TextTrimming: not TextTrimming.None, TextWrapping: TextWrapping.NoWrap };
            var thing = Add(d, "text", at, value: Short(text, _isWhole ? int.MaxValue : isCut ? MostInRow : MostText));

            _nameless.Remove(thing);
            if (text.Length < 120 && HasWords(text)) _labels.Add(thing);
        }

        private void Field(UIElement e, string text, bool isReadOnly, At at)
        {

            var value = text.TrimEnd('\r', '\n').ReplaceLineEndings("\\n").Replace('\t', ' ');
            if (!_isWhole && value.Length > MostValue) value = $"{value[..MostValue]}… ({value.Length} letters)";
            if (!isReadOnly) Add(e, "field", at, value: value);
            else if (value.Trim().Length > 0) Add(e, "text", at, value: value);
        }

        private void Picture(Image i, ImageSource from, At at)
        {
            var file = FileOf(from);

            if (at.Row != null) { if (!at.IsNamed && (Tip(i) is { Length: > 0 } tip ? tip : file) is { Length: > 0 } name) _nameless.Remove(Add(i, "picture", at, name)); return; }
            if (at.IsNamed) return;
            if (Readable.IsPressed(i)) Add(i, "area", at);
            else if (i.RenderSize is { Width: >= 48, Height: >= 48 }) Add(i, "picture", at);
        }

        private void Drawing(FrameworkElement e, At at)
        {
            if (at.IsNamed) return;
            DrawingGroup? all;
            try { all = VisualTreeHelper.GetDrawing(e); } catch (InvalidOperationException) { return; }
            if (all == null) return;
            var (words, hasPicture) = (new List<(double Y, double X, string Text)>(), false);
            void Look(System.Windows.Media.Drawing d, Matrix to)
            {
                switch (d)
                {
                    case DrawingGroup g:
                        var inner = to;
                        if (g.Transform is { } t) inner.Prepend(t.Value);
                        foreach (var c in g.Children) Look(c, inner);
                        break;
                    case GlyphRunDrawing { GlyphRun: { Characters: { } letters } run }: words.Add((Math.Round(to.Transform(run.BaselineOrigin).Y / 4), to.Transform(run.BaselineOrigin).X, string.Concat(letters))); break;
                    case ImageDrawing { Rect: { Width: >= 40, Height: >= 40 } }: hasPicture = true; break;
                    case GeometryDrawing { Geometry: { } shape and not RectangleGeometry } when shape.Bounds is { Width: >= 40, Height: >= 20 }: hasPicture = true; break;
                }
            }
            Look(all, Matrix.Identity);
            var text = Clean(string.Join(' ', words.OrderBy(w => w.Y).ThenBy(w => w.X).Select(w => w.Text)));
            if (text.Length > 0 || hasPicture) Add(e, "drawing", at, value: text.Length > 0 ? Short(text, MostText) : null);
        }

        private IReadOnlyList<PanelThing> Finish(PanelIds ids, bool isAll = true)
        {
            if (isAll)
            {

                bool IsWanted(PanelThing t) => _found.Contains(t) || t.Parts.Exists(_found.Contains);
                var hidden = _things.Where(t => t.Row == null && !IsWanted(t) && t.Element is UIElement e && Reach(e) switch { "squeezed" => true, "covered" => !(t.IsText && IsSeen(e)), _ => false }).ToHashSet();
                _things.RemoveAll(t => hidden.Contains(t) || t.Row != null && hidden.Contains(t.Row));
                _nameless.RemoveAll(hidden.Contains);
                _labels.RemoveAll(hidden.Contains);
            }

            foreach (var t in _things.Where(IsPrivate).ToArray()) Protect(t);
            foreach (var t in _nameless.Where(t => !t.IsForUser).OrderBy(t => OnItsLine(t) == null))
            {
                NameFromAround(t);
                if (IsPrivate(t)) Protect(t);
            }
            foreach (var t in _things) t.Notes.RemoveAll(IsSecret);
            foreach (var t in _things.Where(t => t.IsForUser && t.Row?.Kind == "branch")) t.Row!.Name = "";
            if (_things.Any(t => Terms().IsMatch(t.Value ?? "") || Terms().IsMatch(t.Name)))
                foreach (var t in _things.Where(t => t.Kind is "button" or "check" or "radio" or "toggle" or "link" && Agree().IsMatch(t.Name))) OnlyUser(t, "only the user agrees to terms");
            foreach (var t in _things) t.Id = ids.Of(t);
            if (_wanted == null) return _things;
            var whole = _things.Where(_found.Contains).ToList();

            if (whole is [{ IsLine: true, List: { } list }, ..] && !_found.Contains(list) && _things.Contains(list)) whole.Insert(0, list);
            return whole;
        }

        private void NameFromAround(PanelThing t)
        {
            var isPressed = t.Kind is "button" or "area" or "toggle" or "drawing" or "picture" or "tab" or "menu" or "expander";
            if (isPressed && t.Tip.Length > 0) { t.Name = Short(t.Tip, MostName); return; }

            if (isPressed && t.Element is UIElement e && Below(e).Take(12).Select(Tip).FirstOrDefault(x => x.Length > 0) is { } inner) { t.Name = Short(inner, MostName); return; }
            if (t.Row is { List: { Heads.Count: > 0 } table } && t.Column < table.Heads.Count) { t.Name = table.Heads[t.Column]; return; }
            if (Beside(t) is { IsForUser: false } label)
            {

                if (isPressed && t.Kind != "toggle") { t.Notes.Add($"beside \"{Short(label.Value!, 40)}\""); (t.Name, t.IsInner) = (InnerNameOf(t.Element), true); return; }
                t.Name = label.Value!.TrimEnd(':', ' ');
                label.IsLabel = true;
                if (OnItsLine(t) == label) _taken.Add(label);
                return;
            }
            if (t.Tip.Length > 0) { t.Name = Short(t.Tip, MostName); return; }
            if (t.Kind == "field" && HintOf(t.Element) is { Length: > 0 } hint) { t.Name = Short(hint, MostName); return; }
            if (t.Kind != "text") (t.Name, t.IsInner) = (InnerNameOf(t.Element), true);

            if (isPressed && Below(t.Element).OfType<TextBlock>().Select(x => SignOf(x.Text)).FirstOrDefault(x => x.Length > 0) is { } icon) t.Notes.Add(icon);
        }

        private static string HintOf(DependencyObject field) => field is TextBox ? Below(field).OfType<TextBlock>().Select(t => Clean(t.Text)).FirstOrDefault(HasWords) ?? "" : "";
        private static bool HasWords(string text) => text.Any(char.IsLetterOrDigit);

        private static bool IsInOtherList(PanelThing label, PanelThing t)
        {
            for (var d = label.Element; d != null; d = VisualTreeHelper.GetParent(d))
                if (d is ListBox or DataGrid or TreeView) return !((Visual)d).IsAncestorOf(AboveOf(t.Element) ?? t.Element);
            return false;
        }

        private PanelThing? Beside(PanelThing t) => OnItsLine(t) ?? Over(t);

        private readonly HashSet<PanelThing> _taken = [];
        private IEnumerable<PanelThing> Near(PanelThing t) => t.Place.IsEmpty || t.Kind is "picture" or "drawing" ? [] : _labels.Where(l => l.Row == t.Row && l != t && !l.Place.IsEmpty);

        private PanelThing? OnItsLine(PanelThing t)
        {
            if (t.Kind == "list") return null;
            var r = t.Place;
            static double Middle(Rect x) => x.Top + x.Height / 2;
            var near = Near(t).ToList();
            if (t.Kind is "check" or "radio" or "toggle" && near.Where(l => l.Place.Left >= r.Right - 6 && l.Place.Left - r.Right < 40 && Math.Abs(Middle(l.Place) - Middle(r)) < 12).MinBy(l => l.Place.Left) is { } right) return right;
            return near.Where(l => l.Place.Right <= r.Left + 6 && r.Left - l.Place.Right < 420 && Math.Abs(Middle(l.Place) - Middle(r)) < Math.Max(10, Math.Min(r.Height, 40) / 2) && !IsInOtherList(l, t)).MaxBy(l => l.Place.Right);
        }

        private PanelThing? Over(PanelThing t)
        {
            var r = t.Place;

            var most = Portable.Windows.Cells.On ? 8 : 26;

            bool IsOver(Rect l) => l.Bottom <= r.Top + 4 && r.Top - l.Bottom < most && l.Left < r.Right && l.Right > r.Left && (r.Width < 200 || l.Left - r.Left < 40 || Math.Abs(l.Left + l.Right - r.Left - r.Right) < 32);
            return Near(t).Where(l => !_taken.Contains(l) && l.Value!.Length <= 60 && !l.Value.EndsWith('.') && IsOver(l.Place) && !IsInOtherList(l, t)).MaxBy(l => l.Place.Bottom);
        }

        private bool IsPrivate(PanelThing t)
        {
            if (IsSecret(t.Name) && t.Name.IndexOfAny([':', '=']) >= 0) return true;
            if (t.Kind is not ("field" or "choice" or "text" or "password" or "date" or "slider" or "calendar" or "check" or "toggle" or "radio")) return false;
            var label = Beside(t);
            return t.Kind == "password" || IsSecret(t.Name) || IsSecret(InnerNameOf(t.Element))
                || IsSecret(t.Row?.List?.Heads.ElementAtOrDefault(t.Column) ?? "")
                || IsSecret(t.Tip) || label is { IsForUser: true } || IsSecret(label?.Value ?? "")
                || t.Kind == "text" && IsSecret(t.Value ?? "") && t.Value!.IndexOfAny([':', '=']) >= 0;
        }

        private static void Protect(PanelThing t)
        {
            if (t.Name.Contains(':') || t.Name.Contains('=') || t.Name == t.Value) t.Name = "";
            t.Notes.Clear();
            t.Value = t.Kind == "text" ? "(private)" : null;
            OnlyUser(t, "only the user fills it in");
        }

        private static void OnlyUser(PanelThing t, string why)
        {
            t.IsForUser = true;
            t.Notes.Add(why);
        }

        [GeneratedRegex(@"(?i:\b(pin|puk|fdsk)\b|key\b|key(box|field|value|input|text|edit|entry|code)|clé\b|chiave|sleutel|clave|klucz|chave|anahtar|klíč|kľúč|nyckel|nøkkel|密钥|金鑰|鍵|ключ|passwort|schlüssel|pass(wor[dt]|phrase|code)|kennwort|mot de passe|contrase[ñn]a|wachtwoord|has[łl]o\b|парол|密码|密碼|パスワード|\bpin.?code|secret|geheim|(tool|backbone|group|encryption|access|api|device|security|licen[cs]e|product)[ -]?key\b|(netzwerk|geräte|gruppen|sicherheits|zugangs|lizenz)schlüssel|(access|door|entry|security|unlock|master)[ -]?code\b|zugangscode|\btoken\b|credential)")]
        private static partial Regex Secret();
        internal static bool IsSecret(string name) => Secret().IsMatch(name);
        [GeneratedRegex(@"licen[cs]e (agreement|terms)|end.?user licen|lizenz(bedingung|vertrag|vereinbarung)|\beula\b|terms (of use|of service|and conditions)|nutzungsbedingung|许可协议|用户协议|conditions d.utilisation|contrat de licence|condizioni d.uso|contratto di licenza", RegexOptions.IgnoreCase)]
        private static partial Regex Terms();
        [GeneratedRegex("accept|agree|akzept|zustimm|einverstanden|annehm|accett|acept|同意|接受", RegexOptions.IgnoreCase)]
        private static partial Regex Agree();

        internal static string Reach(UIElement e)
        {
            if (RootOf(e) is not { } root) return "gone";

            var r = new Rect(e is TreeViewItem || IsOwnLine(e) ? new Size(e.RenderSize.Width, Math.Min(e.RenderSize.Height, 18)) : e.RenderSize);
            try
            {
                if (e != root) r = e.TransformToAncestor(root).TransformBounds(r);
                r.Intersect(RoomOf(e, root, out var least));
                if (least < 3) return "squeezed";
            }
            catch (InvalidOperationException) { return "gone"; }
            if (r.IsEmpty || r.Width < 2 || r.Height < 2) return "out of sight";
            var isFree = false;
            foreach (var (x, y) in Points)
            {
                if (HitAt(root, new(r.X + r.Width * x, r.Y + r.Height * y)) is not { } v) { isFree = true; continue; }
                if (v == e || e.IsAncestorOf(v)) return "free";

                if (v.IsAncestorOf(e) || !IsAbove(v, e)) isFree = true;
            }
            return isFree ? "free" : "covered";
        }

        internal static readonly (double X, double Y)[] Points = [(0.5, 0.5), (0.2, 0.5), (0.8, 0.5), (0.5, 0.2), (0.05, 0.5)];

        internal static Visual? HitAt(UIElement root, Point at)
        {
            var hit = root.InputHitTest(at) as DependencyObject;
            for (var i = 0; i < 40 && hit is not (null or Visual); i++) hit = AboveOf(hit);
            return hit as Visual;
        }
        private static UIElement? AboveOf(DependencyObject d)
        {
            while (d is not (null or UIElement)) d = (d is ContentElement c ? ContentOperations.GetParent(c) : null) ?? LogicalTreeHelper.GetParent(d)!;
            return d as UIElement;
        }

        internal static Rect RoomOf(UIElement e, UIElement root, out double least)
        {
            var (room, shortest) = (new Rect(root.RenderSize), double.MaxValue);
            void Cut(UIElement p, Rect to)
            {
                shortest = Math.Min(shortest, Math.Min(to.Width, to.Height));
                room.Intersect(p.TransformToAncestor(root).TransformBounds(to));
            }
            for (var p = e; p != null && p != root; p = VisualTreeHelper.GetParent(p) as UIElement)
            {
                if (p != e && (p.ClipToBounds || p is ScrollContentPresenter)) Cut(p, new(p.RenderSize));
                if (VisualTreeHelper.GetClip(p) is { Bounds: { IsEmpty: false } clip }) Cut(p, clip);
            }
            least = shortest;
            return room;
        }

        private static bool IsSeen(UIElement e)
        {
            if (RootOf(e) is not { } root) return false;
            var at = e.TransformToAncestor(root).Transform(new Point(e.RenderSize.Width / 2, e.RenderSize.Height / 2));
            bool? seen = null;
            VisualTreeHelper.HitTest(root, null, hit =>
            {
                var v = hit.VisualHit;
                if (v == e || v is Visual x && (e.IsAncestorOf(x) || x.IsAncestorOf(e) || !IsAbove(x, e))) { seen = true; return HitTestResultBehavior.Stop; }
                var brush = v switch { Border b => b.Background, Panel p => p.Background, Control c => c.Background, Shape s => s.Fill, _ => null };
                if (brush is null or SolidColorBrush { Color.A: < 100 } || brush.Opacity < 0.4) return HitTestResultBehavior.Continue;
                seen = false;
                return HitTestResultBehavior.Stop;
            }, new PointHitTestParameters(at));
            return seen ?? true;
        }

        private static bool IsAbove(Visual v, Visual e)
        {
            if (v.FindCommonVisualAncestor(e) is not { } both) return true;
            DependencyObject a = v, b = e;
            while (VisualTreeHelper.GetParent(a) is { } p && p != both) a = p;
            while (VisualTreeHelper.GetParent(b) is { } p && p != both) b = p;
            for (var i = 0; i < VisualTreeHelper.GetChildrenCount(both); i++)
            {
                var c = VisualTreeHelper.GetChild(both, i);
                if (c == a) return false;
                if (c == b) return true;
            }
            return true;
        }

        private Rect Where(UIElement? e)
        {
            try { return e == null ? Rect.Empty : e == _root ? new(e.RenderSize) : e.TransformToAncestor(_root).TransformBounds(new Rect(e.RenderSize)); }
            catch (InvalidOperationException) { return Rect.Empty; }
        }

        internal static string Clean(string? text) => string.Join(' ', string.Concat((text ?? "").Where(c => char.IsWhiteSpace(c) || !IsUnreadable(c))).Split([' ', '\r', '\n', '\t', '\u00a0'], StringSplitOptions.RemoveEmptyEntries));
        private static bool IsUnreadable(char c) => char.GetUnicodeCategory(c) is UnicodeCategory.Control or UnicodeCategory.PrivateUse or UnicodeCategory.Format;

        private static string SignOf(string? text) => text?.FirstOrDefault(c => char.GetUnicodeCategory(c) == UnicodeCategory.PrivateUse) is > '\0' and var c && Clean(text).Length == 0 ? $"sign {(int)c:X4}" : "";
        internal static string WordsOrSign(string? text) => Clean(text) is { Length: > 0 } words ? words : SignOf(text);
        private static string Short(string text, int most) => text.Length > most ? text[..most] + "…" : text;
        private static string Number(double n) => n.ToString("0.##", CultureInfo.InvariantCulture);
        private static string OnOff(bool? isOn) => isOn switch { true => "on", false => "off", _ => "partly on" };

        private static string WithoutKeys(string text) => text.Replace("__", "\0", StringComparison.Ordinal).Replace("_", "", StringComparison.Ordinal).Replace('\0', '_');

        private static bool IsSign(DependencyObject d) => Portable.Windows.Cells.On && d is TextBlock { TemplatedParent: Control } t && Signs().IsMatch(t.Text);
        [GeneratedRegex(@"^\s*(\[.\]|\(.\)|[^\p{L}\p{N}]*)\s*$")]
        private static partial Regex Signs();

        internal static string TextOf(DependencyObject? d)
        {
            var all = new List<string>();
            void Look(DependencyObject x)
            {
                if (x is UIElement { IsVisible: false } || IsSign(x)) return;
                switch (x)
                {
                    case TextBlock t: all.Add(Clean(t.Text)); return;
                    case AccessText a: all.Add(Clean(WithoutKeys(a.Text))); return;
                    case PasswordBox or TextBoxBase or ComboBox: return;
                }
                for (var i = 0; i < VisualTreeHelper.GetChildrenCount(x); i++) Look(VisualTreeHelper.GetChild(x, i));
            }
            if (d is Visual) Look(d);
            return string.Join(' ', all.Where(t => t.Length > 0));
        }

        private static string Chosen(ComboBox c)
        {
            if (c.IsEditable) return Clean(c.Text);
            if (c.SelectedItem == null) return "";

            string? shown = null;
            void Look(DependencyObject x)
            {
                if (shown != null || IsSign(x)) return;
                if (x is TextBlock t && WordsOrSign(t.Text) is { Length: > 0 } text) { shown = text; return; }
                for (var i = 0; i < VisualTreeHelper.GetChildrenCount(x); i++) Look(VisualTreeHelper.GetChild(x, i));
            }
            Look(c);
            return shown ?? WordsOrSign(Readable.WordsOf(c, c.SelectedItem));
        }

        private static string Choices(ComboBox c)
        {
            if (c.Items.Count is > 0 and <= MostChoices && SaysWhatIsSeen(c))
            {
                var all = c.Items.Cast<object>().Select(i => WordsOrSign(Readable.WordsOf(c, i))).ToList();
                if (all.All(w => w.Length > 0) && all.Sum(w => w.Length) <= 80) return string.Join(" | ", all);
            }
            return c.Items.Count == 1 ? "1 choice" : $"{c.Items.Count} choices";
        }

        internal static bool SaysWhatIsSeen(ComboBox c)
        {
            if (c.IsEditable || c.SelectedItem == null) return true;
            var (seen, said) = (Chosen(c).Split(' '), WordsOrSign(Readable.WordsOf(c, c.SelectedItem)).Split(' '));

            return seen is [""] || !seen.Except(said, StringComparer.CurrentCultureIgnoreCase).Any() || !said.Except(seen, StringComparer.CurrentCultureIgnoreCase).Any();
        }

        private static string Tip(DependencyObject e) => (e as FrameworkElement)?.ToolTip switch
        {
            string s => Clean(s),
            ToolTip { Content: string s } => Clean(s),

            TextBlock t => Clean(t.Text),
            ToolTip { Content: TextBlock t } => Clean(t.Text),
            DependencyObject d => TextOf(d),
            _ => "",
        };

        private static string FileOf(ImageSource from) => from.ToString() is { } s && s.LastIndexOfAny(['/', '\\']) is >= 0 and var at && s[(at + 1)..] is var name && name.Contains('.', StringComparison.Ordinal) ? Uri.UnescapeDataString(name) : "";

        private static string InnerNameOf(DependencyObject d)
        {
            var e = d as FrameworkElement;
            if (e?.Name is { Length: > 0 } name) return name.StartsWith("PART_", StringComparison.Ordinal) ? name[5..] : name;
            if (WholeOf(d) is { Name: { Length: > 0 } outer }) return outer;
            string? PathOf(DependencyProperty p) => e?.GetBindingExpression(p)?.ParentBinding.Path?.Path is { Length: > 0 } path ? path : null;
            if (d switch
                {
                    TextBox => PathOf(TextBox.TextProperty),
                    MenuItem => PathOf(MenuItem.CommandProperty),
                    ComboBox => PathOf(Selector.SelectedItemProperty) ?? PathOf(Selector.SelectedValueProperty) ?? PathOf(Selector.SelectedIndexProperty),
                    ToggleButton => PathOf(ToggleButton.IsCheckedProperty) ?? PathOf(ButtonBase.CommandProperty),
                    ButtonBase { Command: System.Windows.Input.RoutedCommand { Name: { Length: > 0 } command } } => command,
                    ButtonBase => PathOf(ButtonBase.CommandProperty),
                    RangeBase => PathOf(RangeBase.ValueProperty),
                    ItemsControl => PathOf(ItemsControl.ItemsSourceProperty),
                    _ => null,
                } is { } inner) return inner;
            if (e == null) return "";
            if (Below(e).OfType<Image>().Take(3).Select(i => i.Source is { } s ? FileOf(s) : "").FirstOrDefault(f => f.Length > 0) is { } file) return file;
            return e is Image { Source: { } own } ? FileOf(own) : IsOfWpf(e) ? "" : e.GetType().Name;
        }

        private static FrameworkElement? WholeOf(DependencyObject d)
        {
            if (d is not Control part || IsOfWpf(part)) return null;
            FrameworkElement? whole = null;
            for (var up = VisualTreeHelper.GetParent(part); up is not (null or UserControl or Window); up = VisualTreeHelper.GetParent(up))
                if (up is Control c && c.GetType().Assembly == part.GetType().Assembly && c.RenderSize.Width * c.RenderSize.Height < 2 * part.RenderSize.Width * part.RenderSize.Height) whole = c;
            return whole;
        }

        internal static IEnumerable<DependencyObject> Below(DependencyObject d)
        {
            for (var i = 0; i < VisualTreeHelper.GetChildrenCount(d); i++)
            {
                var c = VisualTreeHelper.GetChild(d, i);
                yield return c;
                foreach (var x in Below(c)) yield return x;
            }
        }

        private static bool IsOfWpf(DependencyObject d) => d.GetType().Assembly.GetName().Name is { } a && (a.StartsWith("Presentation", StringComparison.Ordinal) || a is "System.Windows.Controls.Ribbon" or "WindowsFormsIntegration" or "System.Windows.Forms");
        private static bool IsWeb(DependencyObject d) => d.GetType().Name is { } n && (n.Contains("WebView", StringComparison.Ordinal) || n.Contains("WebBrowser", StringComparison.Ordinal) || n.Contains("Chromium", StringComparison.Ordinal));

        internal static bool IsOwnLine(DependencyObject d) => d is HeaderedItemsControl and not (MenuItem or TreeViewItem or ToolBar) && ItemsControl.ItemsControlFromItemContainer(d) is not null;
        internal static bool Flag(DependencyObject d, string name) => d.GetType().GetProperty(name)?.GetValue(d) is true;

        internal static IReadOnlyList<DependencyObject> OwnParts(DependencyObject branch)
        {
            var own = new List<DependencyObject>();
            void Take(DependencyObject x)
            {
                for (var n = 0; n < VisualTreeHelper.GetChildrenCount(x); n++)
                    if (VisualTreeHelper.GetChild(x, n) is var c && c is not ItemsPresenter) { if (c is TextBlock or Image || c is Control && !HoldsLines(c)) own.Add(c); else Take(c); }
            }

            bool HoldsLines(DependencyObject c) => Below(c).Any(p => p is ItemsPresenter { TemplatedParent: { } its } && its == branch);
            Take(branch);
            return own;
        }

        private static IEnumerable<Hyperlink> Links(DependencyObject text) => LogicalTreeHelper.GetChildren(text).OfType<Inline>().SelectMany(i => i is Hyperlink h ? [h] : i is Span ? Links(i) : []);

        private static bool IsOneThing(FrameworkElement e)
        {
            var texts = 0;
            foreach (var x in Below(e))
            {
                if (x is TextBoxBase or PasswordBox or ButtonBase or ItemsControl or RangeBase) return false;
                if (x is TextBlock { IsVisible: true } && ++texts > 4) return false;
            }
            return true;
        }
    }
}

namespace AppHost.Runtime
{
    using System.Windows;
    using System.Windows.Interop;

    internal sealed class PanelThing
    {
        public required DependencyObject Element { get; init; }
        public required string Kind { get; init; }
        public int Id { get; set; }
        public string Name { get; set; } = "";
        public bool IsInner { get; set; }
        public string? Value { get; set; }

        public List<string> Notes { get; } = [];
        public bool IsEnabled { get; init; } = true;
        public bool IsForUser { get; set; }
        public Rect Place { get; init; }
        public PanelThing? Row { get; init; }
        public int Column { get; init; }

        public List<PanelThing> Parts { get; } = [];
        public int Level { get; init; }
        public PanelThing? List { get; init; }

        public IReadOnlyList<string> Heads { get; init; } = [];
        public int Count { get; init; }
        public int First { get; set; }
        public int Last { get; set; }
        public bool IsLabel { get; set; }
        public string Tip { get; init; } = "";

        public bool IsText => Kind is "text" or "picture" or "drawing" or "progress" or "web page";
        public bool IsLine => Kind is "row" or "branch";

        private string Named => Name.Length == 0 ? "" : IsInner ? $" ({Name})" : $" \"{Name}\"";
        private string Noted => Notes.Count == 0 ? "" : $" ({string.Join(", ", Notes)})";

        public string Line => Kind switch
        {
            "text" => "- " + Words,
            "picture" or "drawing" or "progress" or "web page" => $"- {Words}",
            "list" => $"{Id} list{Named}, {(Count == 0 ? "no rows" : Count == 1 ? "1 row" : $"{Count} rows")}{(First > 0 && (First > 1 || Last < Count) ? $", {First} to {Last} here" : "")}{(Heads.Count > 0 ? ": " + string.Join(" | ", Heads) : "")}{Noted}",
            "row" => $"{Id} row{(Cells is { Length: > 0 } cells ? " " + cells : "")}{Noted}",
            "branch" => $"{new string(' ', 2 * Level)}{Id} branch{Named}{Noted}{string.Concat(Parts.Where(p => p is { IsText: false, IsLabel: false }).Select(p => $" | {p.Within}"))}",
            _ => $"{Id} {Kind}{Named}{(Value != null ? $" = {Value}" : "")}{Noted}",
        };

        private string Words => Kind switch
        {
            "text" => Name.Length > 0 ? $"{Name}: {Value}" : Value ?? "",
            "progress" => $"progress{(IsInner ? "" : Named)} {Value}",
            "drawing" when Value != null => $"drawing{Named}: {Value}",
            _ => $"{Kind}{Named}",
        };

        private string Within => IsText ? Kind == "picture" ? $"({Name})" : Words : List == null && Row?.List?.Heads.ElementAtOrDefault(Column) == Name ? $"{Id} {Kind}{(Value != null ? $" = {Value}" : "")}{Noted}" : Line;

        private string Cells => List is { Heads.Count: > 0 and var columns }
            ? string.Join(" | ", Enumerable.Range(0, columns).Select(i => string.Join(' ', Parts.Where(p => p.Column == i && !p.IsLabel).Select(p => p.Within)) is { Length: > 0 } cell ? cell : "-"))
            : string.Join(" | ", Parts.Where(p => !p.IsLabel).Select(p => p.Within).Where(w => w.Length > 0));

        public string Said => Name.Length > 0 ? Name : string.Join(' ', Parts.Where(p => p.Kind == "text").Select(p => p.Value));

        public bool Is(string words) => !IsInner && IsSame(Name, words) || Kind == "row" && Parts.Any(p => p.Kind == "text" && IsSame(p.Value ?? "", words));

        internal static bool IsSame(string a, string b) => string.Equals(Bare(a), Bare(b), StringComparison.CurrentCultureIgnoreCase);
        private static string Bare(string text) => string.Join(' ', text.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries)).TrimEnd('…', '.', ':', ' ');
    }

    internal sealed record PanelPage(HwndSource Source, string Title, IReadOnlyList<PanelThing> Things)
    {

        public IEnumerable<PanelThing> Lines => Things.Where(t => t is { Row: null, IsLabel: false } || t.IsLine);
        public bool IsPanel { get; init; }
        public bool IsPopup { get; init; }

        public override string ToString() => IsPanel ? "The panel" : IsPopup ? Title : Title.Length > 0 ? $"Window \"{Title}\"" : "Window without a title";
    }
}

namespace AppHost.Launcher
{
    using Knx.Ets.Sdk.Project;
    using AppHost.Runtime;

    internal sealed record Job(string RunId, string Project, string App, string Device, string Out,
        string Result, string Data, string Language, Dictionary<string, string> Labels, bool Controlled = false, string? Pipe = null);

    internal static class Program
    {
        internal static Dictionary<string, string> Labels { get; private set; } = [];
        private static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };

        [STAThread]
        public static int Main(string[] args)
        {
            // Every line of the log goes to the editor, which writes it into its own log.
            var errors = new StreamWriter(Console.OpenStandardError(), new UTF8Encoding(false)) { AutoFlush = true };
            Log.Written += line =>
            {
                var text = JsonSerializer.Serialize(new { source = line.Source, level = line.Level, text = line.Text });
                lock (errors)
                    try { errors.WriteLine(text); } catch (IOException) { }
            };
            if (args is ["--check-render"])
            {
                CheckRender();
                return 0;
            }
            if (args is ["--check"])
            {
                var temp = Directory.CreateTempSubdirectory("config-app-");
                try { using var runtime = Runtime(temp.FullName); }
                finally { temp.Delete(true); }
                return 0;
            }
            var headless = args is ["--test-panel", "--job", _];
            var test = args is ["--test-app", "--job", _];
            var check = test || args is ["--check", "--job", _];
            if (!check && !headless && args is not ["--job", _]) return 2;
            var job = JsonSerializer.Deserialize<Job>(File.ReadAllBytes(args[^1]), Json)!;
            Labels = job.Labels;
            var clock = Stopwatch.StartNew();
            var mode = test ? "test" : check ? "check" : headless ? "test panel" : job.Pipe != null ? "browser" : "window";
            Log.Write("Host", "INFO", $"Run {job.RunId} for device {job.Device} ({mode}, {job.Language}, .NET {Environment.Version}, {RuntimeInformation.RuntimeIdentifier}).");
            var status = "canceled";
            var appId = "";
            var changes = 0;
            string? error = null;
            try
            {
                var culture = CultureInfo.GetCultureInfo(job.Language);
                CultureInfo.DefaultThreadCurrentUICulture = culture;
                int Run(PanelControl? control = null)
                {
                    CultureInfo.CurrentUICulture = culture;
                    using var runtime = Runtime(job.Data, Path.GetDirectoryName(Path.GetFullPath(job.Result)));
                    runtime.Open(job.Project);
                    Log.Write("Host", "INFO", $"Project opened after {clock.ElapsedMilliseconds} ms.");
                    var workspace = runtime.Model!;
                    workspace.Language = culture;
                    var file = workspace.File;
                    var device = runtime.Project!.DefaultInstallation.AllDevices.OfType<Device>().Single(d => d.Id == job.Device);
                    foreach (var item in runtime.Project.DefaultInstallation.AllDevices.OfType<Device>())
                    {
                        item.CheckObjectReferences();
                        if (item.Product == null || item.Hardware2Program is not { } hardware ||
                            !hardware.ProgramsResolved || item == device && hardware.ApplicationProgram == null)
                            throw new InvalidDataException("Missing product data.");
                    }
                    var package = runtime.Load(job.App, device);
                    appId = package.AppId;
                    Log.Write("Host", "INFO", $"App {package.AppId} {package.Name} loaded after {clock.ElapsedMilliseconds} ms.");
                    if (!check || test) runtime.ProjectOpened(package);
                    if (file.IsChanged) throw new InvalidDataException("Project changed on open.");
                    if (check && !test)
                    {
                        HostedApp.EntryPoint(package, Path.Combine(job.Data, "settings"));
                        status = "unchanged";
                    }
                    else if (test ? Test(runtime, package, device) : control!.Show(runtime, package, device))
                    {
                        changes = file.Changes;
                        if (file.IsChanged)
                        {
                            Log.Write("Host", "INFO", $"Saving the project copy with {changes} changes.");
                            runtime.Save(job.Out);
                            status = "saved";
                        }
                        else status = "unchanged";
                    }
                    runtime.FinishProject();
                    return 0;
                }
                if (check) Run();
                else if (headless || job.Pipe != null) PanelControl.Windowless(job, Run);
                else Portable.Windows.On.AvaloniaHost.Run(() => PanelControl.Run(job, Run));
            }
            catch (Exception e)
            {
                status = "error";
                error = Log.Explain(e);
                Log.Write("Host", "ERROR", e.ToString());
            }
            Log.Write("Host", "INFO", $"Ended {status} with {changes} changes after {clock.ElapsedMilliseconds} ms.");
            if (status != "saved")
            {
                File.Delete(job.Out);
                File.Delete(job.Out + ".new");
            }
            var result = new { job.RunId, job.Device, appId, status, changes, error };
            File.WriteAllBytes(job.Result + ".tmp", JsonSerializer.SerializeToUtf8Bytes(result, Json));
            File.Move(job.Result + ".tmp", job.Result, overwrite: true);
            return status == "error" ? 1 : 0;
        }

        private static void CheckRender()
        {
            Log.Write("Host", "INFO", $"Rendering a windowless text sample on {RuntimeInformation.RuntimeIdentifier}, .NET {Environment.Version}.");
            var font = Portable.Fonts.FontSet.Installed.Find("DejaVu Sans") ?? throw new InvalidDataException("DejaVu Sans is missing.");
            var face = font.Fonts[0].Face;
            var glyphs = Portable.Fonts.Shaping.Shape(face, "office", false, Portable.Fonts.Shaping.ScriptOf('o'), "en", []);
            if (glyphs.Length == 0 || glyphs.Any(g => g.Glyph == 0)) throw new InvalidDataException("Missing glyphs");
            var thread = new Portable.StageThread("Render check", 400, 240);
            using var drawn = new ManualResetEventSlim();
            thread.Stage.Picture.Changed += () =>
            {
                var (picture, _, width, height) = thread.Stage.Picture.Now;
                if (picture == null) return;
                using var bitmap = new SkiaSharp.SKBitmap(width, height);
                using var canvas = new SkiaSharp.SKCanvas(bitmap);
                canvas.Clear(SkiaSharp.SKColors.White);
                canvas.DrawPicture(picture);
                if (bitmap.Pixels.Any(p => p.Red < 128 && p.Alpha > 0)) drawn.Set();
            };
            thread.Dispatcher.Invoke(() => new System.Windows.Window
            {
                WindowStyle = System.Windows.WindowStyle.None,
                Content = new System.Windows.Controls.TextBlock { Text = "office", FontSize = 48 }
            }.Show());
            if (!drawn.Wait(TimeSpan.FromSeconds(30))) throw new TimeoutException("No text in stage picture");
            thread.End();
            if (!thread.Over.Wait(TimeSpan.FromSeconds(5))) throw new TimeoutException("The render check did not stop.");
            Log.Write("Host", "INFO", $"Shaped {glyphs.Length} glyphs and rendered the stage picture.");
        }

        private static EngineeringRuntime Runtime(string folder, string? run = null)
        {
            AppContext.SetData("AppHost.Registry", Path.Combine(folder, "registry.json"));
            return new(new Settings(Path.Combine(folder, "settings")), Path.Combine(run ?? folder, Guid.NewGuid().ToString("N")));
        }

        private static bool Test(EngineeringRuntime runtime, AppPackage package, Device device)
        {
            if (package.AppId != "TEST-1") throw new InvalidDataException();
            runtime.Select([device]);
            runtime.Start(package);
            runtime.Activate(package);
            return runtime.Close(package);
        }
    }
}

namespace AppHost.Runtime
{
    using System.Reflection;

    /// <summary>
    /// The assemblies of one app. What the program has itself, and that are also the assemblies of WPF and of the
    /// SDK, is the same for all apps, whatever version they ask for; everything else comes out of the app's folder,
    /// so that two apps may bring different versions of the same library. An app that was made for .NET Framework asks
    /// for its assemblies: where .NET has dropped parts of one, ours in the folder "compat" takes its place.
    /// </summary>
    internal sealed class AppLoadContext(AppPackage package, string? settingsFolder = null) : Portable.LibrariesOfApp(package.AppId)
    {
        internal string? SettingsFolder { get; } = settingsFolder;
        private static readonly HashSet<string> Ours =
            [.. ((string?)AppContext.GetData("TRUSTED_PLATFORM_ASSEMBLIES") ?? "").Split(Path.PathSeparator).Select(Path.GetFileNameWithoutExtension).OfType<string>()];

        // Libraries that the program has for itself. An app that brings the same gets its own, for it knows no other version.
        private static readonly string[] Private = ["Acornima", "Avalonia", "HarfBuzzSharp", "Jint", "MicroCom.", "Microsoft.CodeAnalysis", "Microsoft.Extensions.", "Mono.Cecil", "SkiaSharp", "Tmds."];

        private static readonly string StandIns = Path.Combine(AppContext.BaseDirectory, "compat");
        // One for all apps: they share the types in it as they share those of .NET.
        private static readonly AssemblyLoadContext Compat = new StandInContext();

        /// <summary>One may need another: mscorlib passes the registry on.</summary>
        private sealed class StandInContext() : AssemblyLoadContext("compat")
        {
            protected override Assembly? Load(AssemblyName name) => StandIn(name) is { } file ? LoadFromAssemblyPath(file) : null;
        }

        private static string? StandIn(AssemblyName name)
        {
            // Windows has a registry of its own.
            if (name.CultureName is { Length: > 0 } || name.Name == "Microsoft.Win32.Registry" && OperatingSystem.IsWindows()) return null;
            var file = Path.Combine(StandIns, name.Name + ".dll");
            return System.IO.File.Exists(file) ? file : null;
        }

        static AppLoadContext()
        {
            Default.Resolving += ForSomeApp;
            if (!OperatingSystem.IsWindows()) Portable.Drawing.NativeFonts.Register();
        }

        /// <summary>.NET looks for a type by its name, as when it reads objects from a file, and does not know that it does so for an app.</summary>
        private static Assembly? ForSomeApp(AssemblyLoadContext asking, AssemblyName name)
        {
            if (name.CultureName is { Length: > 0 } || Portable.Copies.Asking() is not AppLoadContext app) return null;
            return app.Assemblies.FirstOrDefault(x => x.GetName().Name == name.Name) ?? app.Load(new AssemblyName(name.Name!));
        }

        // The files do not change while it runs, and this is asked often.
        private readonly ConcurrentDictionary<string, bool> _has = new(StringComparer.OrdinalIgnoreCase);

        public override bool Has(string name) => _has.GetOrAdd(name, n => StandIn(new AssemblyName { Name = n }) == null
            && FileOf(n) != null && (!Ours.Contains(n) || IsPrivate(n)));

        private string? FileOf(string name) => package.File(name + ".dll") ?? package.File(name + ".exe");
        private static bool IsPrivate(string name) => Private.Any(p => name.StartsWith(p, StringComparison.Ordinal));

        protected override Assembly? Load(AssemblyName name)
        {
            if (name.Name is not { } n) return null;
            // It makes types out of those of the app, and would mix up two apps that have one of the same name.
            if (name.CultureName is not { Length: > 0 } && n.StartsWith("System.ServiceModel", StringComparison.Ordinal)
                && (StandIn(name) ?? Path.Combine(AppContext.BaseDirectory, n + ".dll")) is var own && System.IO.File.Exists(own)) return LoadFromAssemblyPath(own);
            if (StandIn(name) is { } standIn) return Compat.LoadFromAssemblyPath(standIn);
            var file = name.CultureName is { Length: > 0 } c ? package.File($"{c}/{n}.dll") : FileOf(n);
            if (Ours.Contains(n) && !(file != null && IsPrivate(n)))
            {
                // Without the version: an app may be made for a later one than ours.
                try { return Default.LoadFromAssemblyName(new AssemblyName(n)); }
                catch (FileNotFoundException) { }
            }
            return file != null ? LoadFromAssemblyPath(file) : null;
        }

        // WPF can look up an attached property while loading a template, with no app
        // frame on the stack. Load the packaged behaviors before WPF needs the type.
        internal void LoadPanelDependencies()
        {
            if (package.File("System.Windows.Interactivity.dll") is { } file) From(file);
        }

        /// <summary>What an app loads by the name of a file. A library that it has already, or that all share, is not loaded a second time.</summary>
        internal Assembly From(string file)
        {
            var name = AssemblyName.GetAssemblyName(file).Name!;
            return Assemblies.FirstOrDefault(a => a.GetName().Name == name) ?? Load(new AssemblyName(name)) ?? LoadFromAssemblyPath(file);
        }

        protected override nint LoadUnmanagedDll(string name)
        {
            var plain = name.EndsWith(".dll", StringComparison.OrdinalIgnoreCase) ? name[..^4] : name;
            string[] names = OperatingSystem.IsWindows() ? [name, name + ".dll"] : OperatingSystem.IsMacOS() ? [$"lib{plain}.dylib", plain + ".dylib"] : [$"lib{plain}.so", plain + ".so"];
            if (names.Select(package.File).OfType<string>().FirstOrDefault() is { } file) return LoadUnmanagedDllFromPath(file);
            if (Portable.WindowsLibraries.Find(name, Assemblies) is not 0 and var library) return library;
            // The database that many bring along for Windows alone is on every other system.
            if (!OperatingSystem.IsWindows() && plain == "e_sqlite3")
                foreach (var n in new[] { "libsqlite3.so.0", "libsqlite3.dylib" })
                    if (System.Runtime.InteropServices.NativeLibrary.TryLoad(n, out var sqlite)) return sqlite;
            return 0;
        }
    }
}

namespace AppHost.Runtime
{
    using System.Collections.Frozen;
    using AppHost.ProjectModel;

    /// <summary>A button of an app in its toolbar, or a button that opens a menu with entries.</summary>
    /// <param name="Id">What the app is told when it is pressed; a button with a menu has none.</param>
    public sealed record AppButton(string Id, string Text, string? Icon, IReadOnlyList<AppButton> Menu);

    internal sealed class AppPackage
    {
        private readonly Dictionary<string, string> _files;
        private readonly XElement _manifest;
        // WPF caches templates and dependency properties by type. Reusing the package's
        // assemblies keeps those types identical when a new panel opens in the same profile.
        private readonly Dictionary<string, AppLoadContext> _contexts = new(StringComparer.Ordinal);

        internal AppLoadContext Context(string profile)
        {
            lock (_contexts)
            {
                if (!_contexts.TryGetValue(profile, out var context))
                    _contexts[profile] = context = new AppLoadContext(this, profile);
                return context;
            }
        }

        private AppPackage(string folder, string source)
        {
            Folder = folder;
            Source = source;
            WindowsPaths.Apps[folder] = true;
            // The names in a manifest are those of Windows: \ between folders, and small and capital letters mixed.
            _files = new(StringComparer.OrdinalIgnoreCase);
            foreach (var f in Directory.EnumerateFiles(folder, "*", SearchOption.AllDirectories)) _files.TryAdd(Path.GetRelativePath(folder, f).Replace('\\', '/'), f);
            var manifest = File("AddInManifest.xml") ?? throw new InvalidDataException($"{source} has no AddInManifest.xml.");
            _manifest = XDocument.Load(manifest).Root!;
            AppId = (string?)_manifest.Attribute("AppId") ?? throw new InvalidDataException($"AppId is missing in the manifest of {source}.");
            Programs = DevicePrograms(_manifest).ToFrozenSet(StringComparer.Ordinal);
        }

        public string? HelpFile => Best(All(Part("HelpFiles"), "HelpFile")) is { } h ? File(((string?)h.Attribute("Path") is { Length: > 0 } p ? p.TrimEnd('\\', '/') + "/" : "") + (string?)h.Attribute("Name")) : null;

        /// <param name="cache">Where the files of packages are unpacked to: a place of the user, where nobody else can put a library.</param>
        public static AppPackage Open(string path, string cache)
        {
            if (Directory.Exists(path)) return new(Path.GetFullPath(path), path);
            string hash;
            using (var s = System.IO.File.OpenRead(path)) hash = Convert.ToHexStringLower(SHA256.HashData([.. SHA256.HashData(s), .. Encoding.UTF8.GetBytes("ZIP names 2\n" + Retarget.Rules)]))[..20];
            var folder = Path.Combine(cache, $"{Path.GetFileNameWithoutExtension(path)}-{hash}");
            if (!Directory.Exists(folder)) Unpack(path, folder);
            return new(folder, path);
        }

        // Some packages use the original ZIP character set for unflagged names.
        // Decode the directory before writing files. Substituting replacement
        // characters can merge names or yield a path the file system rejects.
        private static ZipArchive OpenArchive(string path)
        {
            var archive = ZipFile.Open(path, ZipArchiveMode.Read, new UTF8Encoding(false, true));
            try
            {
                _ = archive.Entries;
                return archive;
            }
            catch (DecoderFallbackException)
            {
                archive.Dispose();
                return ZipFile.Open(path, ZipArchiveMode.Read, CodePagesEncodingProvider.Instance.GetEncoding(437));
            }
            catch
            {
                archive.Dispose();
                throw;
            }
        }

        private static void Unpack(string path, string folder)
        {
            var temporary = $"{folder}.{Environment.ProcessId}";
            if (Directory.Exists(temporary)) Directory.Delete(temporary, true);
            Directory.CreateDirectory(temporary);
            var root = Path.GetFullPath(temporary) + Path.DirectorySeparatorChar;
            try
            {
                using (var zip = OpenArchive(path))
                    foreach (var e in zip.Entries)
                    {
                        var name = e.FullName.Replace('\\', '/');
                        if (name.EndsWith('/')) continue;
                        var to = Path.GetFullPath(Path.Combine(temporary, name));
                        if (!to.StartsWith(root, StringComparison.Ordinal)) throw new InvalidDataException($"{path} contains an entry outside of its folder: {name}");
                        Directory.CreateDirectory(Path.GetDirectoryName(to)!);
                        // Some Windows ZIPs have DOS attributes in the Unix mode field. Extracting
                        // with those bits can make a new library unreadable even by its owner.
                        using var input = e.Open();
                        using var output = new FileStream(to, FileMode.CreateNew, FileAccess.Write, FileShare.None);
                        input.CopyTo(output);
                    }
                Retarget.All(temporary);
                // From here on it is there for good, and nobody looks at it again. So all of it has to be right.
                SharedFile.MoveFolder(temporary, folder);
            }
            catch (Exception e)
            {
                // Half of it is of no use to anybody.
                Directory.Delete(temporary, true);
                // Somebody else was faster with the same file.
                if (e is not IOException || !Directory.Exists(folder)) throw;
            }
        }

        /// <summary>What was opened.</summary>
        public string Source { get; }
        public string Folder { get; }
        public string AppId { get; }

        /// <summary>A file of the app by the name that the manifest has for it.</summary>
        public string? File(string? name) => name == null ? null : _files.GetValueOrDefault(name.Replace('\\', '/').TrimStart('/'));

        public string Assembly => File((string?)_manifest.Attribute("AddInAssembly")) ?? throw new FileNotFoundException($"The assembly {_manifest.Attribute("AddInAssembly")?.Value} is missing in {Source}.");
        public string? Icon => File((string?)_manifest.Attribute("Icon"));

        private static IEnumerable<XElement> All(XElement? e, string name) => e?.Elements().Where(c => c.Name.LocalName == name) ?? [];
        private XElement? Part(string name) => All(_manifest, name).FirstOrDefault();
        private bool Flag(string name) => (string?)Part("Configuration")?.Attribute(name) is { } v && v.Equals("true", StringComparison.OrdinalIgnoreCase);

        public bool IsSingleInstance => Flag("IsSingleInstanceAddIn");
        public bool HasConfigurationDialog => Flag("HasConfigurationDialog");
        public bool WantsProjectOpened => Flag("SubscribeToProjectOpenedEvent");
        public bool WantsProjectClosing => Flag("SubscribeToProjectClosingEvent");

        /// <summary>The entry for the language of the user, for one like it, for English, or the first.</summary>
        private static XElement? Best(IEnumerable<XElement> all)
        {
            var wanted = CultureInfo.CurrentUICulture;
            string Of(XElement e) => (string?)e.Attribute("LanguageId") ?? "";
            var list = all.ToList();
            return list.Find(e => Of(e).Equals(wanted.Name, StringComparison.OrdinalIgnoreCase)) ?? list.Find(e => Of(e).StartsWith(wanted.TwoLetterISOLanguageName + "-", StringComparison.OrdinalIgnoreCase))
                ?? list.Find(e => Of(e).StartsWith("en", StringComparison.OrdinalIgnoreCase)) ?? list.FirstOrDefault();
        }

        private static string? NameOf(XElement? names, string entry) => (string?)Best(All(names, entry))?.Attribute("Name");

        public string Name => NameOf(Part("DisplayNames"), "DisplayName") ?? AppId;

        public IReadOnlyList<AppButton> Buttons => [.. (Part("AddInToolbarButtons")?.Elements() ?? []).Select(b =>
            new AppButton((string?)b.Attribute("ButtonId") ?? "", NameOf(All(b, "ButtonNames").FirstOrDefault(), "ButtonName") ?? (string?)b.Attribute("ButtonId") ?? "", File((string?)b.Attribute("Icon")),
                [.. All(All(b, "MenuItems").FirstOrDefault(), "MenuItem").Select(m =>
                    new AppButton((string?)m.Attribute("MenuItemId") ?? "", NameOf(All(m, "MenuItemNames").FirstOrDefault(), "MenuItemName") ?? (string?)m.Attribute("MenuItemId") ?? "", File((string?)m.Attribute("Icon")), []))]))];

        /// <summary>The application programs whose devices the app sets up itself; none for an ordinary app.</summary>
        public IReadOnlySet<string> Programs { get; }
        internal static IEnumerable<string> DevicePrograms(XElement manifest) =>
            All(All(manifest, "DeviceConfiguration").FirstOrDefault(), "ApplicationProgram")
                .Select(p => (string?)p.Attribute("Id")).OfType<string>().Where(id => id.Length > 0);

        public bool SupportsProgram(string id) => Programs.Contains(id) || Programs.Any(request => MatchesProgram(request, id));

        // The DCA manifest identifies an application by manufacturer, number and version.
        // A rebuild can change the fingerprint. Preserve an explicit OEM restriction.
        private static readonly Regex ProgramId = new(
            @"\A(?<key>M-[0-9A-F]{4}_A-[0-9A-F]{4}-[0-9A-F]{2})-[0-9A-F]{4}(?<oem>-O[0-9A-F]{4})?\z");

        internal static bool MatchesProgram(string request, string actual)
        {
            if (request == actual) return true;
            var wanted = ProgramId.Match(request);
            var found = ProgramId.Match(actual);
            return wanted.Success && found.Success && wanted.Groups["key"].Value == found.Groups["key"].Value
                && (!wanted.Groups["oem"].Success || wanted.Groups["oem"].Value == found.Groups["oem"].Value);
        }

        public bool IsForDevices => Part("DeviceConfiguration") != null;

        public override string ToString() => $"{Name} ({AppId})";
    }
}

namespace AppHost.Runtime
{
    using System.Configuration;

    public static partial class Instead
    {
        // Framework settings classes initialize their Default instance with Synchronized.
        // .NET's file provider otherwise reads and writes the configuration of the host.
        [InsteadOf(typeof(SettingsBase))]
        public static SettingsBase Synchronized(SettingsBase settings)
        {
            if (settings is ApplicationSettingsBase app && AssemblyLoadContext.GetLoadContext(app.GetType().Assembly)
                is AppLoadContext { SettingsFolder: { } folder })
                AppSettings.Attach(app, folder);
            return SettingsBase.Synchronized(settings);
        }
    }

    /// <summary>Defaults from the declaring library and saved values from the user's app folder.</summary>
    internal sealed class AppSettings(string folder, string config) : SettingsProvider, IApplicationSettingsProvider
    {
        public override string ApplicationName { get; set; } = Path.GetFileNameWithoutExtension(config);

        internal static void Attach(ApplicationSettingsBase settings, string folder)
        {
            var properties = settings.Properties.Cast<SettingsProperty>()
                .Where(p => p.Provider?.GetType() == typeof(LocalFileSettingsProvider)).ToList();
            if (properties.Count == 0) return;
            var provider = new AppSettings(folder, settings.GetType().Assembly.Location + ".config");
            provider.Initialize(nameof(AppSettings), null);
            foreach (var existing in properties.Select(p => p.Provider!.Name).Distinct())
                settings.Providers.Remove(existing);
            settings.Providers.Add(provider);
            foreach (var p in properties) p.Provider = provider;
        }

        private static bool User(SettingsProperty p) => p.Attributes[typeof(UserScopedSettingAttribute)] != null;

        private string FileOf(SettingsContext context)
        {
            var key = $"{context["GroupName"]}\n{context["SettingsKey"]}";
            var id = System.Security.Cryptography.SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(key));
            return Path.Combine(folder, Convert.ToHexString(id) + ".xml");
        }

        private static XElement? Read(string file)
        {
            if (!File.Exists(file)) return null;
            try { return XElement.Load(file); }
            catch (System.Xml.XmlException e) { Log.Write("Settings", "WARN", $"Cannot read {file}: {e.Message}"); return null; }
        }

        private static XElement? Value(XElement? group, string name) =>
            group?.Elements("setting").FirstOrDefault(e => (string?)e.Attribute("name") == name)?.Element("value");

        public override SettingsPropertyValueCollection GetPropertyValues(SettingsContext context, SettingsPropertyCollection properties)
        {
            var saved = Read(FileOf(context));
            var defaults = Read(config);
            var result = new SettingsPropertyValueCollection();
            foreach (SettingsProperty p in properties)
            {
                var group = defaults?.Element(User(p) ? "userSettings" : "applicationSettings")?.Elements()
                    .FirstOrDefault(e => e.Name.LocalName == (string?)context["GroupName"]);
                var value = (User(p) ? Value(saved, p.Name) : null) ?? Value(group, p.Name);
                var item = new SettingsPropertyValue(p);
                if (value != null)
                    item.SerializedValue = p.SerializeAs == SettingsSerializeAs.Xml && value.HasElements
                        ? string.Concat(value.Nodes().Select(n => n.ToString(SaveOptions.DisableFormatting))) : value.Value;
                item.IsDirty = false;
                result.Add(item);
            }
            return result;
        }

        public override void SetPropertyValues(SettingsContext context, SettingsPropertyValueCollection values)
        {
            var changed = values.Cast<SettingsPropertyValue>().Where(v => User(v.Property) && v.IsDirty).ToList();
            if (changed.Count == 0) return;
            var path = FileOf(context);
            Directory.CreateDirectory(folder);
            var root = Read(path) ?? new XElement("settings");
            foreach (var item in changed)
            {
                Value(root, item.Name)?.Parent?.Remove();
                if (item.SerializedValue is { } data)
                    root.Add(new XElement("setting", new XAttribute("name", item.Name),
                        new XElement("value", data is byte[] bytes ? Convert.ToBase64String(bytes) : data)));
            }
            var temp = path + "." + Guid.NewGuid().ToString("N");
            try { root.Save(temp); File.Move(temp, path, true); }
            finally { File.Delete(temp); }
            foreach (var item in changed) item.IsDirty = false;
        }

        public void Reset(SettingsContext context)
        {
            if (Directory.Exists(folder)) File.Delete(FileOf(context));
        }
        // This profile is shared across upgrades. There is no separate previous version.
        public void Upgrade(SettingsContext context, SettingsPropertyCollection properties) { }
        public SettingsPropertyValue GetPreviousVersion(SettingsContext context, SettingsProperty property) => new(property);
    }
}

namespace AppHost.Runtime
{
    /// <summary>What WPF finds odd in itself is for the messages, and no reason to stop the program, as .NET does it.</summary>
    public sealed class Doubts : TraceListener
    {
        private Doubts() { }
        private readonly HashSet<string> _told = [];

        public static void Listen()
        {
            Trace.Listeners.Clear();
            Trace.Listeners.Add(new Doubts());
        }

        /// <summary>
        /// AvalonEdit freezes its key bindings on purpose, so that they hold on to nothing, and gives them to a list then. Only the debug
        /// build of WPF looks for that, and it does no harm.
        /// </summary>
        private static bool IsKnown(string? message, StackTrace way) => message == "A Sealed DO cannot be modified" && way.GetFrames().Any(f => f.GetMethod()?.Name == "ProvideSelfAsInheritanceContext");

        public override void Write(string? message) { }
        public override void WriteLine(string? message) { }
        public override void Fail(string? message, string? detail)
        {
            var way = new StackTrace(1);
            if (IsKnown(message, way)) return;
            // One place can doubt the same thing hundreds of times. Once is enough to know of it.
            var place = message + string.Concat(way.GetFrames().Take(12).Select(f => f.GetMethod() is { } m ? $"|{m.DeclaringType}.{m.Name}" : "|"));
            lock (_told) if (!_told.Add(place)) return;
            Log.Write("WPF", "WARN", $"{message} {detail}".Trim() + Environment.NewLine + way);
        }
    }
}

namespace AppHost.Runtime
{
    using System.Windows;
    using Knx.Ets.Sdk;
    using Knx.Ets.Sdk.Project;
    using AppHost.ProjectModel;

    /// <summary>One open project, a set of installed packages and the apps belonging to that project.</summary>
    internal sealed class EngineeringRuntime(Settings settings, string cache) : IDisposable
    {
        private readonly List<AppPackage> _packages = [];
        private readonly HashSet<AppPackage> _started = [];
        private readonly Dictionary<AppPackage, HostedApp> _running = [];
        private bool _disposed;
        internal Model? Model { get; private set; }

        public Func<Window?> Owner { get; set; } = () => null;
        public void Activate(AppPackage? package)
        {
            if (package != null && !_running.ContainsKey(package))
                throw new ArgumentException("Start the app first.", nameof(package));
            Current.CurrentApp = package?.AppId ?? "";
        }
        public Project? Project => Model?.Project;
        public IReadOnlyList<DomObject> Selection { get; private set; } = [];
        public AppPackage Load(string path, Device target)
        {
            ObjectDisposedException.ThrowIf(_disposed, this);
            var package = AppPackage.Open(path, cache);
            if (_packages.Find(p => p.Folder == package.Folder) is { } known) return known;
            _packages.Add(package);
            if (!ForDevice(target).Contains(package))
            {
                _packages.Remove(package);
                throw new InvalidDataException("App does not support this device.");
            }
            return package;
        }

        public void Open(string file)
        {
            EnsureEmpty();
            var project = KnxProject.Open(file);
            try { Attach(new Model(project)); }
            catch { if (Model == null) project.Dispose(); throw; }
        }

        private void EnsureEmpty()
        {
            ObjectDisposedException.ThrowIf(_disposed, this);
            if (Model != null) throw new InvalidOperationException("Close the current project first.");
        }

        internal void Attach(Model model)
        {
            EnsureEmpty();
            Model = model;
        }

        internal void ProjectOpened(AppPackage package)
        {
            if (package.WantsProjectOpened)
                Notify(package, a => a.App.OnProjectOpened(Current.Project));
        }

        public void Save(string file) => Current.File.Save(file);
        private Model Current => Model ?? throw new InvalidOperationException("Open a project first.");

        private void Notify(AppPackage package, Action<HostedApp> work)
        {
            try
            {
                using var app = new HostedApp(package, Current, settings, Owner);
                app.Try("Project event", () => work(app));
            }
            catch (Exception e) { Log.Write(package.Name, "ERROR", e.ToString()); }
        }

        public IEnumerable<AppPackage> ForDevice(Device device) =>
            _packages.Where(p => p.IsForDevices && device.Hardware2Program?.ApplicationProgram is { } program && p.SupportsProgram(program.Id));

        public void Select(IEnumerable<DomObject> objects)
        {
            var next = objects.ToList().AsReadOnly();
            if (Selection.SequenceEqual(next)) return;
            if (next.Any(o => o.Model != Current)) throw new ArgumentException("Selection belongs to another project.", nameof(objects));
            Selection = next;
            foreach (var app in _running.Values.ToArray())
                if (!app.Package.IsForDevices) app.Select(next);
        }

        public HostedApp Start(AppPackage package)
        {
            if (_running.TryGetValue(package, out var app)) return app;
            if (!_packages.Contains(package)) throw new ArgumentException("Load the package first.", nameof(package));
            var model = Current;
            if (package.IsForDevices && !Selection.OfType<Device>().Any())
                throw new InvalidOperationException("Select a device first.");
            app = new HostedApp(package, model, settings, Owner);
            _running.Add(package, app);
            try { app.Start(); _started.Add(package); return app; }
            catch { Release(package); throw; }
        }

        public bool Close(AppPackage package)
        {
            if (_running.TryGetValue(package, out var app) && !app.MayClose) return false;
            Release(package, accepted: true);
            return true;
        }

        private void Release(AppPackage package, bool accepted = false)
        {
            if (!_running.Remove(package, out var app)) return;
            try { app.Dispose(); }
            catch (Exception e) when (!accepted) { Log.Write(package.Name, "ERROR", e.ToString()); }
            finally { if (Model?.CurrentApp == package.AppId) Model.CurrentApp = ""; }
        }

        internal void FinishProject()
        {
            if (Model is not { } model) return;
            foreach (var p in _packages.Where(p => p.WantsProjectClosing && _started.Contains(p)).ToArray())
                Notify(p, a => a.App.OnProjectClosing(model.Project, model.File.History.Undoable.Count > 0));
            foreach (var p in _running.Keys.ToArray()) Release(p);
            Selection = [];
            Model = null;
            model.File.Dispose();
        }

        public void Dispose()
        {
            if (_disposed) return;
            _disposed = true;
            FinishProject();
        }
    }

}

namespace AppHost.Runtime
{
    using System.Windows.Media;
    using Knx.Ets.Common.Resources;
    using Knx.Ets.Common.Resources.Enumerations;

    // App icons and brushes follow the current theme.
    internal sealed class AppResources : IEtsResources
    {
        [ThreadStatic] private static AppResources? _here;
        /// <summary>Those of this thread.</summary>
        public static AppResources Here => _here ??= new();
        private readonly ConcurrentDictionary<EtsImageResource, ImageSource> _made = [];

        // An app keeps the pictures and brushes that it was given, so they change their colour themselves when the theme does.
        private readonly SolidColorBrush _blue = Of(0x2F6FAF), _green = Of(0x3A8A4A), _orange = Of(0xC7721E), _red = Of(0xC0392B), _gray = Of(0x6B7580), _violet = Of(0x7A4F9E),
            _chosen = Of(0xCCE0F2), _quiet = Of(0xF0F2F4);

        private static Color Rgb(uint rgb) => Color.FromRgb((byte)(rgb >> 16), (byte)(rgb >> 8), (byte)rgb);
        private static SolidColorBrush Of(uint rgb) => new(Rgb(rgb));

        private const string Device = "M2,3 H14 V13 H2 Z M4,5 V8 H12 V5 Z M4,10 V11 H6 V10 Z", Tree = "M2,2 H7 V5 H5 V7 H9 V6 H14 V9 H9 V8 H5 V12 H9 V11 H14 V14 H9 V13 H4 V5 H2 Z",
            House = "M8,2 L15,8 H13 V14 H9 V10 H7 V14 H3 V8 H1 Z", Door = "M3,14 V2 H11 L13,4 V14 Z M9,8 V9 H10 V8 Z", Arrows = "M1,6 L5,2 V5 H11 V7 H5 V10 Z M15,10 L11,14 V11 H5 V9 H11 V6 Z",
            Wire = "M1,7 H4 V4 H7 V7 H9 V4 H12 V7 H15 V9 H12 V12 H9 V9 H7 V12 H4 V9 H1 Z", Plus = "M7,2 H9 V7 H14 V9 H9 V14 H7 V9 H2 V7 H7 Z", Cross = "M3,4 L4,3 L8,7 L12,3 L13,4 L9,8 L13,12 L12,13 L8,9 L4,13 L3,12 L7,8 Z",
            Down = "M7,2 H9 V8 H12 L8,12 L4,8 H7 Z M2,13 H14 V14 H2 Z", Up = "M7,12 H9 V6 H12 L8,2 L4,6 H7 Z M2,13 H14 V14 H2 Z", Back = "M6,3 V6 H10 L14,10 V13 L12,9 H6 V12 L1,7.5 Z", Forth = "M10,3 V6 H6 L2,10 V13 L4,9 H10 V12 L15,7.5 Z",
            Sheet = "M3,1 H10 L13,4 V15 H3 Z M5,6 V7 H11 V6 Z M5,9 V10 H11 V9 Z M5,12 V13 H9 V12 Z", Box = "M2,4 H7 L8,6 H14 V13 H2 Z", Stairs = "M2,14 V11 H5 V8 H8 V5 H11 V2 H14 V14 Z",
            Info = "M7,2 H9 V4 H7 Z M6,6 H9 V12 H11 V14 H5 V12 H7 V8 H6 Z", Circle = "M8,2 C16,2 16,14 8,14 C0,14 0,2 8,2 Z";

        private (string Shape, SolidColorBrush Color) Look(EtsImageResource r) => r switch
        {
            EtsImageResource.Device or EtsImageResource.DeviceView or EtsImageResource.DeviceParameter => (Device, _green),
            EtsImageResource.DeviceBroken => (Device, _red),
            EtsImageResource.DeviceObject or EtsImageResource.Channel => (Wire, _green),
            EtsImageResource.Building or EtsImageResource.BuildingView => (House, _orange),
            EtsImageResource.BuildingPart or EtsImageResource.Floor or EtsImageResource.Corridor or EtsImageResource.Room => (Door, _orange),
            EtsImageResource.Stairway => (Stairs, _orange),
            EtsImageResource.Cabinet or EtsImageResource.Folder or EtsImageResource.ProjectView => (Box, _orange),
            EtsImageResource.Trade or EtsImageResource.BuildingFunction => (Circle, _violet),
            EtsImageResource.GroupAddress or EtsImageResource.GroupAddressView => (Arrows, _blue),
            EtsImageResource.GroupRange or EtsImageResource.GroupRangeMain or EtsImageResource.GroupRangeMiddle => (Box, _blue),
            EtsImageResource.TopologyView or EtsImageResource.BackboneTp or EtsImageResource.BackboneIp => (Tree, _green),
            EtsImageResource.AreaTp or EtsImageResource.AreaIp or EtsImageResource.AreaPl or EtsImageResource.AreaRf or EtsImageResource.Area or EtsImageResource.AreaIoT => (Tree, _green),
            EtsImageResource.Line or EtsImageResource.LinePowerline or EtsImageResource.LineIp or EtsImageResource.LineTp or EtsImageResource.LineRf or EtsImageResource.LineIoT => (Wire, _green),
            EtsImageResource.Segment or EtsImageResource.SegmentIoT or EtsImageResource.SegmentRf or EtsImageResource.SegmentTp => (Wire, _gray),
            EtsImageResource.New or EtsImageResource.Add => (Plus, _green),
            EtsImageResource.Delete => (Cross, _red),
            EtsImageResource.Cut or EtsImageResource.Copy or EtsImageResource.Paste or EtsImageResource.Print or EtsImageResource.View or EtsImageResource.SidebarComments => (Sheet, _gray),
            EtsImageResource.Undo or EtsImageResource.Refresh => (Back, _blue),
            EtsImageResource.Redo => (Forth, _blue),
            EtsImageResource.Download or EtsImageResource.Import => (Down, _blue),
            EtsImageResource.Export => (Up, _blue),
            EtsImageResource.Help or EtsImageResource.SidebarInformation => (Info, _blue),
            _ => (Circle, _gray),
        };

        public ImageSource GetImage(EtsImageResource imageResource) => _made.GetOrAdd(imageResource, r =>
        {
            var (shape, color) = Look(r);
            return new DrawingImage(new GeometryDrawing { Geometry = Geometry.Parse("F0 " + shape), Brush = color });
        });

        public Brush GetBrush(EtsBrushResource brushResource) => brushResource switch
        {
            EtsBrushResource.SelectionBackground => _chosen,
            EtsBrushResource.SelectionBorder => _blue,
            _ => _quiet,
        };

        public string GetIconUriForBuildPart(string buildingPartType) => null!;
        public string GetIconUriForSpaceByUsageId(string usageId) => null!;
    }
}

namespace AppHost.Runtime
{
    using System.AddIn;
    using System.Reflection;
    using System.Windows;
    using System.Windows.Controls;
    using Knx.Ets.Common.Resources;
    using Knx.Ets.Sdk;
    using Knx.Ets.Sdk.AddIns.AddInViews;
    using Knx.Ets.Sdk.Project;
    using Microsoft.Win32;

    internal sealed class HostedApp : IInitializationContext, IHostNotification, IDisposable
    {
        private readonly Model _model;
        private readonly Settings _settings;
        private readonly Dictionary<string, ToolbarItem> _items = [];
        private bool _isDisposed, _initialized;
        /// <summary>The settings as this copy has got them, or has saved them last: for the computer, and for the user.</summary>
        private readonly string?[] _known = new string?[2];

        public HostedApp(AppPackage package, Model model, Settings settings, Func<Window?> owner)
        {
            (Package, _model, _settings) = (package, model, settings);
            DialogService = new DialogService(owner, package.Name);
            // Legacy panels use these keys as the base for their own WPF styles.
            if (Application.Current?.Resources is { } resources)
            {
                if (!resources.Contains(typeof(Image))) resources[typeof(Image)] = new Style(typeof(Image));
                if (!resources.Contains("DefaultButton")) resources["DefaultButton"] = new Style(typeof(Button));
            }
            foreach (var b in package.Buttons.SelectMany(b => b.Menu.Prepend(b)).Where(b => b.Id.Length > 0)) _items.TryAdd(b.Id, new ToolbarItem(b.Text));
            Configuration = settings.Load(package.AppId, false)!;
            UserConfiguration = settings.Load(package.AppId, true)!;
            Know();
            App = Guard(() => Create(package));
        }

        public AppPackage Package { get; }
        public IEts4AddIn App { get; }

        private IEts4AddIn Create(AppPackage package)
        {
            OldFramework.Prepare(package);
            if (!OperatingSystem.IsWindows())
            {
                // Some apps check the font list before they try to launch the Windows installer.
                foreach (var file in Directory.EnumerateFiles(package.Folder, "*", SearchOption.AllDirectories)
                    .Where(Portable.Fonts.FontSet.IsFont))
                {
                    try
                    {
                        Portable.Fonts.FontSet.RegisterFile(file);
                        Log.Write("Fonts", "INFO", $"Loaded {Path.GetFileName(file)} for this process.");
                    }
                    catch (Exception e) when (e is IOException or InvalidDataException or UnauthorizedAccessException)
                    {
                        Log.Write("Fonts", "WARN", $"Could not load {Path.GetFileName(file)}: {e.Message}");
                    }
                }
            }
            return (IEts4AddIn)Activator.CreateInstance(EntryPoint(package, _settings.Profile(package.AppId)))!;
        }

        internal static Type EntryPoint(AppPackage package, string profile)
        {
            var context = package.IsForDevices ? package.Context(profile) : new AppLoadContext(package, profile);
            // So its threads belong there too, whatever they show or start.
            if (Portable.Windows.Desktop.Current is var desktop && desktop != Portable.Windows.Desktop.Main) context.Desktop = desktop;
            var assembly = context.LoadFromAssemblyPath(package.Assembly);
            if (package.IsForDevices) context.LoadPanelDependencies();
            Type?[] types;
            try { types = assembly.GetTypes(); }
            // Some types need something that is missing here: the others may still do.
            catch (ReflectionTypeLoadException e)
            {
                types = e.Types;
                foreach (var why in e.LoaderExceptions.OfType<Exception>().Select(Log.Explain).Distinct()) Log.Write(package.Name, "WARN", why);
            }
            var apps = types.OfType<Type>().Where(t => typeof(IEts4AddIn).IsAssignableFrom(t) && t is { IsAbstract: false, IsInterface: false }).ToList();
            var type = apps.Find(t => t.GetCustomAttribute<AddInAttribute>() != null) ?? apps.FirstOrDefault() ?? throw new InvalidDataException($"{Path.GetFileName(package.Assembly)} contains no app class.");
            return type;
        }

        /// <summary>Work for the app: its data in the project are those of its own name.</summary>
        public T Guard<T>(Func<T> work)
        {
            var before = _model.CurrentApp;
            _model.CurrentApp = Package.AppId;
            try { return work(); }
            finally { _model.CurrentApp = before; }
        }

        /// <summary>The same, but what goes wrong is written into the log, and the program goes on.</summary>
        public T? Try<T>(string what, Func<T> work)
        {
            try { return Guard(work); }
            catch (Exception e)
            {
                Log.Write(Package.Name, "ERROR", $"{what}: {Log.Explain(e)}\n{e}");
                return default;
            }
        }

        public void Try(string what, Action work) => Try(what, () => { work(); return true; });

        public void Start() => Guard(() =>
        {
            App.Initialize(this);
            _initialized = true;
            // A DCA can create its first configuration during initialization. Make that
            // document available when the panel reads its language through the context.
            if (Package.IsForDevices)
            {
                Configuration ??= Try("Configuration", () => App.Configuration)!;
                UserConfiguration ??= Try("UserConfiguration", () => App.UserConfiguration)!;
                Know();
            }
            return true;
        });
        // There are apps that can do nothing with any other kind of list.
        public FrameworkElement? GetUI(IReadOnlyList<Device> devices) => Guard(() => (App as IDeviceConfigurationAddIn)?.GetDcaUi(devices.ToList()));
        public void Select(IReadOnlyList<DomObject> selected) => Try("Ets4SelectionChanged", () => App.Ets4SelectionChanged(selected.ToList()));

        /// <summary>Asks the app before its panel goes away.</summary>
        public bool MayClose => App is not IEts5ClosableAddin c || Guard(c.OnPanelClosing);

        private void KeepSettings()
        {
            if (Try("Configuration", () => App.Configuration) is { } machine) Keep(false, Configuration = machine);
            if (Try("UserConfiguration", () => App.UserConfiguration) is { } user) Keep(true, UserConfiguration = user);
            void Keep(bool isUser, XmlDocument now)
            {
                if (TextOf(now) == _known[isUser ? 1 : 0] && _settings.Has(Package.AppId, isUser)) return;
                _settings.Save(Package.AppId, isUser, now);
                _known[isUser ? 1 : 0] = TextOf(now);
            }
        }

        // An app may change the document that it was given, so it is the text that is kept.
        private void Know() { _known[0] ??= TextOf(Configuration); _known[1] ??= TextOf(UserConfiguration); }
        private static string? TextOf(XmlDocument? settings) => settings?.DocumentElement?.OuterXml;

        public void Dispose()
        {
            if (_isDisposed) return;
            _isDisposed = true;
            // A short-lived project event instance has never read the user's settings.
            // Saving its defaults here would overwrite the last panel's configuration.
            if (_initialized) KeepSettings();
            Guard(() => { App.Dispose(); return true; });
        }

        public Project Project => _model.Project;
        public XmlDocument Configuration { get; private set; }
        public XmlDocument UserConfiguration { get; private set; }
        public IDialogService DialogService { get; }
        public IHostNotification HostNotification => this;
        public IEtsResources Resources { get; } = AppResources.Here;

        IAddInToolbarItem IHostNotification.GetToolbarItem(string id) => _items.TryGetValue(id, out var i) ? i : throw new KeyNotFoundException($"The manifest contains no button {id}.");
        void IHostNotification.SelectionChanged(IEnumerable<object> selectedObjects) { }
        void IHostNotification.SetStatusbarText(string a, string b) { }
        void IHostNotification.SuggestContentSelectorWidth(double width) { }

        private readonly Portable.Windows.Host _host = Portable.Windows.Host.Current;

        public void ShowAppHelp()
        {
            var labels = AppHost.Launcher.Program.Labels;
            if (Package.HelpFile is { } file)
            {
                try { _host.Open(file); return; }
                catch (System.ComponentModel.Win32Exception) { }
                DialogService.ShowMessageBox(labels["help"] + "\n" + file, Package.Name, MessageBoxButton.OK, MessageBoxImage.Information, ModalScope.Panel);
            }
            else DialogService.ShowMessageBox(labels["no_help"], Package.Name, MessageBoxButton.OK, MessageBoxImage.Information, ModalScope.Panel);
        }
    }

    /// <summary>The state of a button or of an entry in a menu, as an app sees and changes it.</summary>
    public sealed class ToolbarItem(string text) : Observable, IAddInToolbarButton, IAddInToolbarToggleButton, IAddInToolbarMenuItem
    {
        private string _text = text, _toolTip = text;
        private bool _isEnabled = true, _isVisible = true, _isChecked;
        public string Text { get => _text; set => Set(ref _text, value); }
        public string ToolTip { get => _toolTip; set => Set(ref _toolTip, value); }
        public bool IsEnabled { get => _isEnabled; set => Set(ref _isEnabled, value); }
        public bool IsVisible { get => _isVisible; set => Set(ref _isVisible, value); }
        public bool IsChecked { get => _isChecked; set => Set(ref _isChecked, value); }
    }

    internal sealed class DialogService(Func<Window?> owner, string title) : IDialogService
    {
        public MessageBoxResult ShowMessageBox(string messageBoxText, string caption, MessageBoxButton button, MessageBoxImage icon, ModalScope scope) =>
            owner() is { } w ? MessageBox.Show(w, messageBoxText, caption, button, icon) : MessageBox.Show(messageBoxText, caption, button, icon);

        public bool? ShowModal(CommonDialog dialog, ModalScope scope) => owner() is { } w ? dialog.ShowDialog(w) : dialog.ShowDialog();

        public bool? ShowModal(Control dialog, ModalScope scope)
        {
            if (dialog is Window own)
            {
                own.Owner ??= owner();
                return own.ShowDialog();
            }
            var modal = dialog as IModalDialog ?? dialog.DataContext as IModalDialog ?? throw new ArgumentException("A modal dialog or its DataContext must implement IModalDialog.", nameof(dialog));
            var window = new Window { Content = dialog, Title = title, Owner = owner(), SizeToContent = SizeToContent.WidthAndHeight, UseLayoutRounding = true, WindowStartupLocation = WindowStartupLocation.CenterOwner, ShowInTaskbar = false };
            void End(object? sender, EventArgs e) => window.Close();
            modal.EndDialog += End;
            try { window.ShowDialog(); }
            finally
            {
                modal.EndDialog -= End;
                window.Content = null;
            }
            return modal.Result;
        }
    }

    /// <summary>Where the settings of the apps are kept: one file for each, and one more for what is the same for all users.</summary>
    internal sealed class Settings(string folder)
    {
        internal string Profile(string appId) => Path.ChangeExtension(FileOf(appId, false), ".profile");
        private string FileOf(string appId, bool user) => Path.Combine(folder, string.Concat(appId.Split(Path.GetInvalidFileNameChars())) + (user ? ".user.xml" : ".xml"));

        internal bool Has(string appId, bool user) => File.Exists(FileOf(appId, user));

        // An app without saved settings expects null.
        public XmlDocument? Load(string appId, bool user)
        {
            var file = FileOf(appId, user);
            if (!File.Exists(file)) return null;
            var d = new XmlDocument { XmlResolver = null };
            try { d.Load(file); return d; }
            catch (XmlException e) { Log.Write(appId, "WARN", $"The settings in {file} cannot be read: {e.Message}"); return null; }
        }

        public void Save(string appId, bool user, XmlDocument d)
        {
            if (d.DocumentElement == null) return;
            Directory.CreateDirectory(folder);
            d.Save(FileOf(appId, user));
        }
    }
}

namespace AppHost.Runtime
{
    using System.Reflection;
    using System.Runtime;

    /// <summary>
    /// The end of a thread from outside. .NET can still do that, but offers it only for work that was started for it with
    /// <see cref="ControlledExecution"/>, as a thread that is stopped anywhere may leave things behind half done. An app that was
    /// made for .NET Framework has lived with that: without it, its thread would go on after its end.
    /// One thing is different: a thread that waits is woken with a <see cref="ThreadInterruptedException"/> first.
    /// </summary>
    public static partial class Instead
    {
        private static readonly MethodInfo? Stop = typeof(ControlledExecution).GetMethod("AbortThread", BindingFlags.NonPublic | BindingFlags.Static);
        private static readonly MethodInfo? Stay = typeof(ControlledExecution).GetMethod("ResetAbortThread", BindingFlags.NonPublic | BindingFlags.Static);
        private static readonly MethodInfo? Native = typeof(Thread).GetMethod("GetNativeHandle", BindingFlags.NonPublic | BindingFlags.Instance);
        private static bool IsPossible => Stop != null && Stay != null && Native != null;

        private sealed class Asked { public volatile bool ToStop; }
        // Those where somebody waits for the exception. In any other it would end the program.
        private static readonly ConditionalWeakTable<Thread, Asked> Ours = [];

        private static void Guard(Action start)
        {
            var asked = Ours.GetOrCreateValue(Thread.CurrentThread);
            try
            {
                try { start(); }
                catch (ThreadInterruptedException) when (asked.ToStop) { }
                // The exception is on its way, and has to come while there is somebody to catch it.
                for (var since = Stopwatch.StartNew(); asked.ToStop && since.ElapsedMilliseconds < 2000;) Thread.SpinWait(100);
            }
            catch (ThreadAbortException) { Stay!.Invoke(null, null); }
        }

        // Named ones with rights of access. Only Windows has those rights; elsewhere they are named ones like any other, there for the user who made them.
        [InsteadOf(typeof(Mutex), IsMade = true)]
        public static Mutex NewMutex(bool initiallyOwned, string name, out bool createdNew, System.Security.AccessControl.MutexSecurity mutexSecurity) =>
            OperatingSystem.IsWindows() ? MutexAcl.Create(initiallyOwned, name, out createdNew, mutexSecurity) : new Mutex(initiallyOwned, name, out createdNew);

        [InsteadOf(typeof(Semaphore), IsMade = true)]
        public static Semaphore NewSemaphore(int initialCount, int maximumCount, string name, out bool createdNew, System.Security.AccessControl.SemaphoreSecurity semaphoreSecurity) =>
            OperatingSystem.IsWindows() ? SemaphoreAcl.Create(initialCount, maximumCount, name, out createdNew, semaphoreSecurity) : new Semaphore(initialCount, maximumCount, name, out createdNew);

        [InsteadOf(typeof(EventWaitHandle), IsMade = true)]
        public static EventWaitHandle NewEventWaitHandle(bool initialState, EventResetMode mode, string name, out bool createdNew, System.Security.AccessControl.EventWaitHandleSecurity eventSecurity) =>
            OperatingSystem.IsWindows() ? EventWaitHandleAcl.Create(initialState, mode, name, out createdNew, eventSecurity) : new EventWaitHandle(initialState, mode, name, out createdNew);

        private static Thread Keep(Thread t) { Ours.GetOrCreateValue(t); return t; }

        [InsteadOf(typeof(Thread), IsMade = true)]
        public static Thread NewThread(ThreadStart start) => start != null && IsPossible ? Keep(new(() => Guard(() => start()))) : new(start!);

        [InsteadOf(typeof(Thread), IsMade = true)]
        public static Thread NewThread(ThreadStart start, int maxStackSize) => start != null && IsPossible ? Keep(new(() => Guard(() => start()), maxStackSize)) : new(start!, maxStackSize);

        [InsteadOf(typeof(Thread), IsMade = true)]
        public static Thread NewThread(ParameterizedThreadStart start) => start != null && IsPossible ? Keep(new(x => Guard(() => start(x)))) : new(start!);

        [InsteadOf(typeof(Thread), IsMade = true)]
        public static Thread NewThread(ParameterizedThreadStart start, int maxStackSize) => start != null && IsPossible ? Keep(new(x => Guard(() => start(x)), maxStackSize)) : new(start!, maxStackSize);

        [InsteadOf(typeof(Thread), true)]
        public static void Abort(Thread thread)
        {
            ArgumentNullException.ThrowIfNull(thread);
            if (!Ours.TryGetValue(thread, out var asked)) throw new PlatformNotSupportedException("Only a thread started by the app can be aborted.");
            if (!thread.IsAlive) return;
            asked.ToStop = true;
            object[] handle = [Native!.Invoke(thread, null)!];
            // This comes back when the thread has got the exception. One that waits does not get it until it is woken.
            var stop = new Thread(() => Stop!.Invoke(null, handle)) { IsBackground = true };
            stop.Start();
            // Its own end: it does not go on from here.
            for (var since = Stopwatch.StartNew(); thread == Thread.CurrentThread && since.ElapsedMilliseconds < 2000;) Thread.SpinWait(100);
            if (stop.Join(20)) return;
            for (var since = Stopwatch.StartNew(); since.ElapsedMilliseconds < 2000 && thread.IsAlive; )
            {
                if ((thread.ThreadState & System.Threading.ThreadState.WaitSleepJoin) != 0) { thread.Interrupt(); stop.Join(1000); return; }
                if (stop.Join(20)) return;
            }
        }

        [InsteadOf(typeof(Thread), true)]
        public static void Abort(Thread thread, object stateInfo) => Abort(thread);

        [InsteadOf(typeof(Thread))]
        public static void ResetAbort()
        {
            if (!Ours.TryGetValue(Thread.CurrentThread, out var asked) || !asked.ToStop) throw new ThreadStateException("No abort was requested for this thread.");
            asked.ToStop = false;
            Stay!.Invoke(null, null);
        }
    }
}

namespace AppHost.Runtime
{
    using System.Reflection;

    /// <summary>Marks what takes the place of a method of .NET. One that belongs to an object gets the object first.</summary>
    [AttributeUsage(AttributeTargets.Method)]
    internal sealed class InsteadOfAttribute(Type type, bool ofObject = false) : Attribute
    {
        public Type Type => type;
        public bool OfObject => ofObject;
        /// <summary>Stands for "new", and gives back what is made.</summary>
        public bool IsMade { get; init; }
        /// <summary>The name there, when it cannot have the same here.</summary>
        public string? Name { get; init; }
        /// <summary>The only library that it is replaced in. An app for .NET Framework may know the type from another one, where a class of ours stands in for it.</summary>
        public string? Library { get; init; }
    }

    /// <summary>
    /// What apps call in place of methods that .NET has too, but that do something else there than in .NET Framework.
    /// Nobody calls these by name: <see cref="Retarget"/> puts them into the unpacked apps.
    /// </summary>
    public static partial class Instead
    {
        /// <summary>The Windows Fonts folder starts a modal installer, even in a windowless host.</summary>
        public static void CopyHere(object folder, object item, object options)
        {
            if (item is string path && Portable.Fonts.FontSet.IsFont(path))
            {
                var self = folder.GetType().InvokeMember("Self", BindingFlags.GetProperty, null, folder, null)!;
                var destination = self.GetType().InvokeMember("Path", BindingFlags.GetProperty, null, self, null) as string;
                if (string.Equals(destination, Environment.GetFolderPath(Environment.SpecialFolder.Fonts), StringComparison.OrdinalIgnoreCase))
                {
                    Portable.Fonts.FontSet.RegisterFile(path);
                    Log.Write("Fonts", "INFO", $"Loaded {Path.GetFileName(path)} for this process.");
                    return;
                }
            }
            folder.GetType().InvokeMember("CopyHere", BindingFlags.InvokeMethod, null, folder, [item, options]);
        }

        // .NET loads these for the program as a whole. A library of the app would be there twice then, with types that do not fit each other.
        [InsteadOf(typeof(Assembly)), MethodImpl(MethodImplOptions.NoInlining)]
        public static Assembly LoadFrom(string assemblyFile) => From(Assembly.GetCallingAssembly(), assemblyFile);

        [InsteadOf(typeof(Assembly)), MethodImpl(MethodImplOptions.NoInlining)]
        public static Assembly UnsafeLoadFrom(string assemblyFile) => From(Assembly.GetCallingAssembly(), assemblyFile);

        [InsteadOf(typeof(Assembly)), MethodImpl(MethodImplOptions.NoInlining)]
        public static Assembly LoadFile(string path) => From(Assembly.GetCallingAssembly(), path);

        [InsteadOf(typeof(Assembly)), MethodImpl(MethodImplOptions.NoInlining)]
        public static Assembly Load(byte[] rawAssembly) => From(Assembly.GetCallingAssembly(), rawAssembly);

        [InsteadOf(typeof(AppDomain), true), MethodImpl(MethodImplOptions.NoInlining)]
        public static Assembly Load(AppDomain domain, byte[] rawAssembly) => From(Assembly.GetCallingAssembly(), rawAssembly);

        [InsteadOf(typeof(AppDomain), true), MethodImpl(MethodImplOptions.NoInlining)]
        public static Assembly Load(AppDomain domain, string assemblyString) => ContextOf(Assembly.GetCallingAssembly()).LoadFromAssemblyName(new AssemblyName(assemblyString));

        [InsteadOf(typeof(AppDomain), true), MethodImpl(MethodImplOptions.NoInlining)]
        public static Assembly Load(AppDomain domain, AssemblyName assemblyRef) => ContextOf(Assembly.GetCallingAssembly()).LoadFromAssemblyName(assemblyRef);

        /// <summary>Only Windows has apartments. Everywhere else a thread for windows is one like any other.</summary>
        [InsteadOf(typeof(Thread), true)]
        public static void SetApartmentState(Thread thread, ApartmentState state)
        {
            ArgumentNullException.ThrowIfNull(thread);
            if (OperatingSystem.IsWindows()) thread.SetApartmentState(state);
        }

        /// <summary>In .NET Framework each domain had a file of settings. .NET has that of the program, the one System.Configuration reads.</summary>
        [InsteadOf(typeof(AppDomainSetup), true)]
        public static string get_ConfigurationFile(AppDomainSetup setup) =>
            AppContext.GetData("APP_CONFIG_FILE") as string ?? Path.Combine(AppContext.BaseDirectory, $"{Assembly.GetEntryAssembly()?.GetName().Name}.dll.config");

        /// <summary>Folders below the program where .NET Framework looked for libraries too: there are none.</summary>
        [InsteadOf(typeof(AppDomainSetup), true)]
        public static string? get_PrivateBinPath(AppDomainSetup setup) => null;

        // Methods with spans in them came with .NET, like the operator that makes a span of a string. An old app that finds one by its name
        // takes it for one it knows, and cannot call it.
        [InsteadOf(typeof(Type), true)]
        public static MethodInfo? GetMethod(Type type, string name) => Old(type.GetMethod(name));

        [InsteadOf(typeof(Type), true)]
        public static MethodInfo? GetMethod(Type type, string name, BindingFlags bindingAttr) => Old(type.GetMethod(name, bindingAttr));

        [InsteadOf(typeof(Type), true)]
        public static MethodInfo? GetMethod(Type type, string name, Type[] types) => Old(type.GetMethod(name, types));

        [InsteadOf(typeof(Type), true)]
        public static MethodInfo? GetMethod(Type type, string name, BindingFlags bindingAttr, Binder? binder, Type[] types, ParameterModifier[]? modifiers) => Old(type.GetMethod(name, bindingAttr, binder, types, modifiers));

        private static MethodInfo? Old(MethodInfo? m) => m != null && (m.ReturnType.IsByRefLike || m.GetParameters().Any(p => p.ParameterType.IsByRefLike)) ? null : m;

        /// <summary>
        /// .NET Framework filled the whole buffer from streams that decrypt or unpack, unless they ended. Since .NET 6 they give what they have at hand,
        /// and old code that reads once gets a piece: a file of settings that ends in the middle of a word.
        /// </summary>
        [InsteadOf(typeof(Stream), true)]
        public static int Read(Stream stream, byte[] buffer, int offset, int count) =>
            stream is System.Security.Cryptography.CryptoStream or System.IO.Compression.DeflateStream or System.IO.Compression.GZipStream && buffer != null && (uint)offset <= (uint)buffer.Length && (uint)count <= (uint)(buffer.Length - offset)
                ? stream.ReadAtLeast(buffer.AsSpan(offset, count), count, false) : stream.Read(buffer!, offset, count);

        // Whoever asked for an algorithm without saying which one got the usual one. .NET refuses that. These are the ones that the documentation of .NET Framework names.
    #pragma warning disable SYSLIB0021, SYSLIB0022
        [InsteadOf(typeof(HMAC), Name = "Create")] public static HMAC UsualHmac() => new HMACSHA1();
        [InsteadOf(typeof(KeyedHashAlgorithm), Name = "Create")] public static KeyedHashAlgorithm UsualKeyedHash() => new HMACSHA1();
        [InsteadOf(typeof(HashAlgorithm), Name = "Create")] public static HashAlgorithm UsualHash() => new SHA1CryptoServiceProvider();
        [InsteadOf(typeof(SymmetricAlgorithm), Name = "Create")] public static SymmetricAlgorithm UsualSymmetric() => new RijndaelManaged();
        [InsteadOf(typeof(AsymmetricAlgorithm), Name = "Create")] public static AsymmetricAlgorithm UsualAsymmetric() => new RSACryptoServiceProvider();
    #pragma warning restore SYSLIB0021, SYSLIB0022

        [InsteadOf(typeof(Environment))]
        public static string GetFolderPath(Environment.SpecialFolder folder) => WindowsPaths.Folder(folder);

        // While an agent works with an app, nothing is opened on the screen of the user. The classes of .NET Framework do the same by themselves.
        private const string OfProcesses = "System.Diagnostics.Process";

        [InsteadOf(typeof(Process), Library = OfProcesses)]
        public static Process? Start(ProcessStartInfo startInfo) =>
            Portable.Windows.Host.RouteStart(startInfo) ? null : Process.Start(startInfo);

        [InsteadOf(typeof(Process), Library = OfProcesses)]
        public static Process? Start(string fileName) => Start(new ProcessStartInfo(WindowsPaths.Here(fileName)!));

        [InsteadOf(typeof(Process), Library = OfProcesses)]
        public static Process? Start(string fileName, string arguments) => Start(new ProcessStartInfo(WindowsPaths.Here(fileName)!, arguments));

        [InsteadOf(typeof(Process), true, Library = OfProcesses)]
        public static bool Start(Process process) => !Portable.Windows.Host.RouteStart(process.StartInfo) && process.Start();

        // This host loads add-ins directly. Its domain has no ClickOnce activation manifest.
        [InsteadOf(typeof(AppDomain), true)]
        public static object? get_ActivationContext(AppDomain domain) => null;

        // Framework apps use Windows IDs, including when passing a zone to a converter.
        [InsteadOf(typeof(TimeZoneInfo), true)]
        public static string get_Id(TimeZoneInfo zone) =>
            !OperatingSystem.IsWindows() && ReferenceEquals(zone, TimeZoneInfo.Local)
                && TimeZoneInfo.TryConvertIanaIdToWindowsId(zone.Id, out var windows) ? windows : zone.Id;

        [InsteadOf(typeof(System.Windows.Markup.XamlReader)), MethodImpl(MethodImplOptions.NoInlining)]
        public static object Parse(string xaml)
        {
            // A missing translation can leave a resource key in place of a FlowDocument.
            // Keep the text visible until the control has a translation. Never parse it as markup.
            if (xaml is { Length: > 1 } && xaml[0] == '$' && !xaml.Contains('<')
                && new System.Diagnostics.StackFrame(1, false).GetMethod()?.DeclaringType is { } caller
                && typeof(System.Windows.Controls.RichTextBox).IsAssignableFrom(caller))
            {
                Log.Write("Translation", "WARN", "The translated document is unavailable. Showing its key as text.");
                return new System.Windows.Documents.FlowDocument(new System.Windows.Documents.Paragraph(new System.Windows.Documents.Run(xaml)));
            }
            return System.Windows.Markup.XamlReader.Parse(xaml);
        }

        [InsteadOf(typeof(Environment))]
        public static string GetFolderPath(Environment.SpecialFolder folder, Environment.SpecialFolderOption option) => WindowsPaths.Folder(folder, option);

        private static AssemblyLoadContext ContextOf(Assembly asking) => AssemblyLoadContext.GetLoadContext(asking) ?? AssemblyLoadContext.Default;
        private static Assembly From(Assembly asking, string file) => ContextOf(asking) is AppLoadContext app ? app.From(Path.GetFullPath(WindowsPaths.Here(file)!)) : Assembly.LoadFrom(file);
        private static Assembly From(Assembly asking, byte[] raw) => ContextOf(asking).LoadFromStream(new MemoryStream(raw));
    }
}

#pragma warning restore

namespace AppHost.Runtime
{
    using Knx.Ets.Common.Types;
    using Knx.Ets.Sdk;

    public sealed record LogLine(DateTime Time, string Source, string Level, string Text)
    {
        /// <summary>The desktop that it comes from, when that is not the one of the user: an agent works in an app there.</summary>
        public Portable.Windows.Stage? Stage { get; init; }
        /// <summary>The first line: a list of them stays a list, also when some tell where they come from.</summary>
        public string Short => HasMore ? Text.TrimStart().Split('\n')[0].TrimEnd() + " …" : Text.Trim();
        public bool HasMore => Text.Trim().Contains('\n', StringComparison.Ordinal);
        public string Clock => Time.ToString("HH:mm:ss", System.Globalization.CultureInfo.InvariantCulture);
    }

    public static class Log
    {
        private static readonly Lock Gate = new();
        private static readonly List<LogLine> All = [];

        static Log()
        {
            Logger.Written += (name, level, text, e) => Write(name, level, e == null ? text : $"{text}\n{e}");
            Portable.WindowsLibraries.Silent += (library, functions) => Write("Windows", "GAP", $"{library}: {string.Join(", ", functions)} not supported on this system.");
            SdkGap.Missed += member => Write("SDK", "GAP", $"{member} is not supported yet.");
        }

        public static event Action<LogLine>? Written;
        public static IReadOnlyList<LogLine> Lines { get { lock (Gate) return [.. All]; } }

        public static void Write(string source, string level, string text)
        {
            var stage = Portable.Windows.Desktop.IsAlone ? null : Portable.Windows.Desktop.Asking.Host as Portable.Windows.Stage;
            // The same app may be open for the user as well.
            var line = new LogLine(DateTime.Now, stage is { Name.Length: > 0 } ? $"{source}, {stage.Name}" : source, level, text) { Stage = stage };
            lock (Gate) All.Add(line);
            Written?.Invoke(line);
        }

        /// <summary>What went wrong, without the wrapping that reflection and data binding put around it.</summary>
        public static string Explain(Exception e)
        {
            while (e is System.Reflection.TargetInvocationException or TypeInitializationException or System.Xaml.XamlException or System.Windows.Markup.XamlParseException && e.InnerException is { } inner) e = inner;
            return e switch
            {
                FileNotFoundException { FileName: { } f } when f.Contains("Culture=", StringComparison.Ordinal) => $"The app requires the library {f.Split(',')[0]}, which is missing.",
                TypeLoadException { TypeName.Length: > 0 } t => $"The app requires the type {t.TypeName}, which is missing.",
                MissingMemberException m => $"The app requires a member that is missing. {m.Message}",
                // A call of the window system that failed without a reason: its text on Linux is "Success".
                System.ComponentModel.Win32Exception { NativeErrorCode: 0 } => "A call of the window system failed. See the panel Messages for details.",
                _ => e.Message,
            };
        }
    }
}

namespace AppHost.Runtime
{
    using System.ComponentModel;

    public abstract class Observable : INotifyPropertyChanged
    {
        public event PropertyChangedEventHandler? PropertyChanged;
        protected void Raise(string? name) => PropertyChanged?.Invoke(this, new(name));
        protected bool Set<T>(ref T field, T value, [CallerMemberName] string? name = null)
        {
            if (EqualityComparer<T>.Default.Equals(field, value)) return false;
            field = value;
            Raise(name);
            return true;
        }
    }
}

namespace AppHost.Runtime
{
    using System.Reflection.Metadata;
    using System.Reflection.PortableExecutable;

    /// <summary>What has to be switched on in .NET for apps that were made for .NET Framework.</summary>
    internal static class OldFramework
    {
        private const string BinaryFormatter = "System.Runtime.Serialization.EnableUnsafeBinaryFormatterSerialization";

        static OldFramework() => Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);

        /// <summary>
        /// The part of .NET that reads resources looks at the switch once, long before an app comes. It is told yes here, and it alone:
        /// BinaryFormatter, which it needs for the pictures of Windows Forms, looks when it is first used, and is off until <see cref="Prepare"/>.
        /// </summary>
    #pragma warning disable CA2255 // The tools all begin with this library. The program and its tests say it before anything else.
        [ModuleInitializer]
    #pragma warning restore CA2255
        internal static void AllowResources()
        {
            if (AppContext.TryGetSwitch(BinaryFormatter, out var on) && on) return;
            AppContext.SetSwitch(BinaryFormatter, true);
            RuntimeHelpers.RunClassConstructor(typeof(System.Resources.ResourceReader).TypeHandle);
            AppContext.SetSwitch(BinaryFormatter, false);
        }

        internal static void Prepare(AppPackage package)
        {
            // Whoever reads somebody else's file with it may run somebody else's code. So only for an app that wants it.
            if (AppContext.TryGetSwitch(BinaryFormatter, out var on) && on) return;
            if (!Directory.EnumerateFiles(package.Folder, "*.dll", SearchOption.AllDirectories).Any(NeedsBinaryFormatter)) return;
            AppContext.SetSwitch(BinaryFormatter, true);
            Log.Write(package.Name, "INFO", "The app uses BinaryFormatter, which is not safe for untrusted files. BinaryFormatter is enabled.");
        }

        private static bool NeedsBinaryFormatter(string file)
        {
            try
            {
                using var pe = new PEReader(File.OpenRead(file));
                if (!pe.HasMetadata) return false;
                var r = pe.GetMetadataReader();
                return r.TypeReferences.Select(r.GetTypeReference).Any(t => r.StringComparer.Equals(t.Name, "BinaryFormatter") && r.StringComparer.Equals(t.Namespace, "System.Runtime.Serialization.Formatters.Binary"))
                    || r.ManifestResources.Select(r.GetManifestResource).Any(q => q.Implementation.IsNil && r.GetString(q.Name).EndsWith(".resources", StringComparison.Ordinal) && HasObjects(pe, (int)q.Offset));
            }
            catch (Exception e) when (e is BadImageFormatException or IOException) { return false; }
        }

        /// <summary>Whether there is more than texts, numbers and bytes in some resources. Pictures of Windows Forms are written with BinaryFormatter there.</summary>
        private static bool HasObjects(PEReader pe, int offset)
        {
            if (pe.PEHeaders.CorHeader?.ResourcesDirectory is not { Size: > 0 } at) return false;
            var all = pe.GetSectionData(at.RelativeVirtualAddress);
            var r = all.GetReader(offset, all.Length - offset);
            r.ReadInt32(); // The length.
            if (r.ReadUInt32() != 0xBEEFCACE) return false;
            r.ReadInt32();
            var skip = r.ReadInt32();
            r.Offset += skip;
            if (r.ReadInt32() < 2) return true; // The oldest have a type for everything.
            r.ReadInt32(); // How many there are, and then how many types of objects.
            return r.ReadInt32() > 0;
        }
    }
}

#pragma warning restore

namespace AppHost.Runtime
{
    using System.Reflection;
    using System.Reflection.Metadata;
    using System.Reflection.PortableExecutable;
    using Mono.Cecil;
    using Mono.Cecil.Cil;
    using Mono.Cecil.Rocks;
    using AppHost.ProjectModel;
    using ModuleDefinition = Mono.Cecil.ModuleDefinition;
    using GenericParameter = Mono.Cecil.GenericParameter;
    using MethodImplAttributes = System.Reflection.MethodImplAttributes;
    using TypeReference = Mono.Cecil.TypeReference;

    /// <summary>
    /// Makes an app call <see cref="Instead"/> where .NET would do something else than .NET Framework, and <see cref="WindowsPaths"/> for names
    /// of files where there is no Windows. An assembly of ours that stands in for one of theirs cannot do that: these are methods of types that
    /// the app shares with everyone. Only the unpacked copy of an app is changed, never the file that the user has.
    /// </summary>
    internal static partial class Retarget
    {
        private static readonly Dictionary<string, MethodInfo> Methods = typeof(Instead).GetMethods(BindingFlags.Public | BindingFlags.Static | BindingFlags.DeclaredOnly)
            .Select(m => (Method: m, Of: m.GetCustomAttribute<InsteadOfAttribute>())).Where(m => m.Of != null)
            .ToDictionary(m => NameOf(m.Of!.Type.FullName!, m.Of.IsMade ? ".ctor" : m.Of.Name ?? m.Method.Name, m.Method.GetParameters().Skip(m.Of.OfObject ? 1 : 0).Select(p => p.ParameterType.FullName!)), m => m.Method);

        /// <summary>The methods that take names of files, and which of their parameters do.</summary>
        private static readonly Dictionary<string, int[]> WithPaths = new[]
        {
            typeof(File), typeof(Directory), typeof(Path), typeof(FileInfo), typeof(DirectoryInfo), typeof(FileStream), typeof(StreamReader), typeof(StreamWriter), typeof(FileSystemWatcher), typeof(Uri),
            typeof(ZipFile), typeof(ZipFileExtensions), typeof(System.Net.WebClient), typeof(AssemblyName), typeof(Microsoft.VisualBasic.FileIO.TextFieldParser), typeof(Microsoft.VisualBasic.FileIO.FileSystem),
            typeof(Process), typeof(ProcessStartInfo), typeof(FileVersionInfo), typeof(XmlDocument), typeof(XDocument), typeof(XElement), typeof(XmlReader), typeof(XmlWriter),
            typeof(XmlTextReader), typeof(XmlTextWriter), typeof(System.IO.Packaging.Package), typeof(System.Windows.Xps.Packaging.XpsDocument), typeof(System.Drawing.Image),
            typeof(System.Drawing.Bitmap), typeof(System.Drawing.Icon), typeof(System.Windows.Input.Cursor), typeof(Microsoft.Win32.FileDialog), typeof(System.Windows.Forms.FileDialog),
            typeof(System.Windows.Forms.FolderBrowserDialog), typeof(System.Windows.Forms.Cursor), typeof(System.Windows.Forms.Help),
        }.Where(t => !OperatingSystem.IsWindows() || t.Namespace == "System.IO")
            .SelectMany(t => t.GetMembers(BindingFlags.Public | BindingFlags.Instance | BindingFlags.Static | BindingFlags.FlattenHierarchy).OfType<MethodBase>().Where(m => !m.ContainsGenericParameters).Select(m => (Type: t, Method: m)))
            .Select(m => (Name: NameOf(m.Type.FullName!, m.Method.Name, m.Method.GetParameters().Select(p => p.ParameterType.FullName!)),
                // What a property is set to is always called "value": there its own name tells it.
                At: m.Method.GetParameters().Where(p => p.ParameterType == typeof(string) && Path_().IsMatch(m.Method.Name.StartsWith("set_", StringComparison.Ordinal) ? m.Method.Name : p.Name!)).Select(p => p.Position).ToArray()))
            .Where(m => m.At.Length > 0).DistinctBy(m => m.Name).ToDictionary(m => m.Name, m => m.At);

        [GeneratedRegex("path|file|dir|uri|url|source|dest", RegexOptions.IgnoreCase)] private static partial Regex Path_();

        private static readonly HashSet<string> Names = [.. Methods.Keys.Concat(WithPaths.Keys).Select(k => k[..k.IndexOf('(')])];

        // Reflection writes a nested type with +, Cecil with /.
        private static string NameOf(string type, string method, IEnumerable<string> parameters) => $"{type}::{method}({string.Join(",", parameters)})".Replace('+', '/');

        /// <summary>Stands for what is done here: an app that was unpacked with other rules has to be unpacked again.</summary>
        public static string Rules { get; } = "BeginInvoke 1\nShellFonts 1\nNone left out 1\n" + string.Join('\n', Methods.Keys.Concat(WithPaths.Keys).Order(StringComparer.Ordinal));

        /// <summary>Changes the libraries in a folder that call one of the methods.</summary>
        /// <exception cref="IOException">One of them cannot be read or written now. The folder is of no use then: some in it still call what .NET does not have.</exception>
        public static void All(string folder)
        {
            foreach (var f in Directory.EnumerateFiles(folder, "*", SearchOption.AllDirectories).Where(f => Path.GetExtension(f).ToLowerInvariant() is ".dll" or ".exe").ToList())
                try { if (Calls(f)) Change(f); }
                // One that is not made of IL alone stays as it is, or one that ends too early. The next time it would be the same.
                catch (Exception e) when (e is BadImageFormatException or NotSupportedException or AssemblyResolutionException or EndOfStreamException or InvalidOperationException) { Log.Write("Apps", "WARN", $"{Path.GetFileName(f)} was not changed: {e.Message}"); }
        }

        private static bool Calls(string file)
        {
            using var pe = new PEReader(SharedFile.Open(file));
            if (!pe.HasMetadata) return false;
            // Made with C++ and holding machine code: Cecil can neither read all of it nor write it again.
            if ((pe.PEHeaders.CorHeader!.Flags & CorFlags.ILOnly) == 0) { Log.Write("Apps", "INFO", $"{Path.GetFileName(file)} was not changed: it contains native code."); return false; }
            var r = pe.GetMetadataReader();
            // The shell interfaces can be embedded in the caller instead of referenced.
            return r.TypeDefinitions.Select(r.GetTypeDefinition).Any(t => r.StringComparer.Equals(t.Namespace, "Shell32") && r.StringComparer.Equals(t.Name, "Folder"))
                || CallsLater(pe, r) || r.MemberReferences.Select(r.GetMemberReference).Any(m => m.Parent.Kind == HandleKind.TypeReference && r.GetTypeReference((TypeReferenceHandle)m.Parent) is var t
                && Names.Contains($"{r.GetString(t.Namespace)}.{r.GetString(t.Name)}::{r.GetString(m.Name)}"));
        }

        private static void Change(string file)
        {
            using var others = new Others(Path.GetDirectoryName(file)!);
            using var assembly = SharedFile.Try(() => Mono.Cecil.AssemblyDefinition.ReadAssembly(file, new ReaderParameters(ReadingMode.Deferred) { InMemory = true, AssemblyResolver = others }));
            var changed = false;
            foreach (var m in assembly.Modules)
                foreach (var method in m.GetTypes().SelectMany(t => t.Methods).Where(x => x.HasBody))
                    changed |= Change(m, method);
            if (!changed) return;
            using var all = new MemoryStream();
            try { assembly.Write(all); }
            // Some libraries load in the runtime but cannot be written back by Cecil.
            // Keep the original file, as for other unsupported assembly formats.
            catch (NullReferenceException e) { throw new NotSupportedException("Cecil could not write the assembly.", e); }
            Replace(file, all.ToArray());
        }

        /// <summary>
        /// Where the types of other libraries are: in those of .NET and of the program, else beside the app. Not the other way round: an app may bring libraries
        /// that only say where the types of .NET have gone, and together with ours these send each other around in a circle. Cecil asks for enums in attributes.
        /// </summary>
        private sealed class Others : DefaultAssemblyResolver
        {
            private static readonly Dictionary<string, string> Shared = ((string?)AppContext.GetData("TRUSTED_PLATFORM_ASSEMBLIES") ?? "")
                .Split(Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries).DistinctBy(Path.GetFileNameWithoutExtension).ToDictionary(f => Path.GetFileNameWithoutExtension(f)!, StringComparer.OrdinalIgnoreCase);
            private readonly Dictionary<string, Mono.Cecil.AssemblyDefinition> _known = new(StringComparer.OrdinalIgnoreCase);

            public Others(string folder)
            {
                AddSearchDirectory(Path.Combine(AppContext.BaseDirectory, "compat"));
                AddSearchDirectory(folder);
            }

            public override Mono.Cecil.AssemblyDefinition Resolve(AssemblyNameReference name)
            {
                if (_known.TryGetValue(name.Name, out var known)) return known;
                return _known[name.Name] = Shared.GetValueOrDefault(name.Name) is { } file ? Mono.Cecil.AssemblyDefinition.ReadAssembly(file, new ReaderParameters { AssemblyResolver = this }) : base.Resolve(name);
            }

            protected override void Dispose(bool disposing)
            {
                foreach (var a in _known.Values) a.Dispose();
                base.Dispose(disposing);
            }
        }

        private static bool Change(ModuleDefinition module, Mono.Cecil.MethodDefinition method)
        {
            var (changed, grown) = (false, false);
            foreach (var i in method.Body.Instructions.ToList())
            {
                if (i.OpCode.Code is not (Code.Call or Code.Callvirt or Code.Newobj) || i.Operand is not Mono.Cecil.MethodReference { DeclaringType: { } type } called || called is GenericInstanceMethod) continue;
                var name = NameOf(type.FullName, called.Name, called.Parameters.Select(p => p.ParameterType.FullName));
                // A class that is made out of another calls its constructor too, but then nothing new is made.
                if (Methods.TryGetValue(name, out var other) && (i.OpCode.Code == Code.Newobj) == (called.Name == ".ctor")
                    && (other.GetCustomAttribute<InsteadOfAttribute>()!.Library is not { } library || type.Scope.Name == library))
                {
                    (i.OpCode, i.Operand) = (OpCodes.Call, module.ImportReference(other));
                    changed = true;
                }
                else if (name == "Shell32.Folder::CopyHere(System.Object,System.Object)" && called.HasThis && called.ReturnType.FullName == "System.Void")
                {
                    (i.OpCode, i.Operand) = (OpCodes.Call, module.ImportReference(typeof(Instead).GetMethod(nameof(Instead.CopyHere))!));
                    changed = true;
                }
                else if (IsLater(called) && i.Previous?.OpCode.OpCodeType != OpCodeType.Prefix)
                {
                    if (!grown) method.Body.SimplifyMacros();
                    Later(module, method.Body, i, called);
                    (changed, grown) = (true, true);
                }
                else if (WithPaths.TryGetValue(name, out var at) && i.Previous?.OpCode.OpCodeType != OpCodeType.Prefix)
                {
                    if (!grown) method.Body.SimplifyMacros(); // The code gets longer, and a short jump may not reach any more.
                    Translate(module, method.Body, i, called, at);
                    (changed, grown) = (true, true);
                }
            }
            if (grown) method.Body.OptimizeMacros();
            return changed;
        }

        /// <summary>Sends some of the arguments of a call through <see cref="WindowsPaths.Here"/>. Those that lie above them are put aside meanwhile.</summary>
        private static void Translate(ModuleDefinition module, Mono.Cecil.Cil.MethodBody body, Instruction call, Mono.Cecil.MethodReference called, int[] at)
        {
            var here = module.ImportReference(typeof(WindowsPaths).GetMethod(nameof(WindowsPaths.Here))!);
            var code = new List<Instruction>();
            var aside = new VariableDefinition[called.Parameters.Count];
            for (var p = called.Parameters.Count - 1; p > at[0]; p--)
            {
                body.Variables.Add(aside[p] = new(called.Parameters[p].ParameterType));
                code.Add(Instruction.Create(OpCodes.Stloc, aside[p]));
            }
            code.Add(Instruction.Create(OpCodes.Call, here));
            for (var p = at[0] + 1; p < called.Parameters.Count; p++)
            {
                code.Add(Instruction.Create(OpCodes.Ldloc, aside[p]));
                if (at.Contains(p)) code.Add(Instruction.Create(OpCodes.Call, here));
            }
            code.Add(Instruction.Create(call.OpCode, called));
            Put(body, call, code);
        }

        private static void Put(Mono.Cecil.Cil.MethodBody body, Instruction call, List<Instruction> code)
        {
            // Jumps that went to the call have to come to the first of these, so that takes its place.
            (call.OpCode, call.Operand) = (code[0].OpCode, code[0].Operand);
            var il = body.GetILProcessor();
            var after = call;
            foreach (var c in code.Skip(1)) { il.InsertAfter(after, c); after = c; }
        }

        private const string Result = "System.IAsyncResult", Callback = "System.AsyncCallback";

        /// <summary>Whether this is the method that every delegate has, and not one of a control or a dispatcher.</summary>
        private static bool IsLater(Mono.Cecil.MethodReference m) =>
            (m.Name == "BeginInvoke" && m.ReturnType.FullName == Result && m.Parameters.Count >= 2 && m.Parameters[^2].ParameterType.FullName == Callback
                || m.Name == "EndInvoke" && m.Parameters.Count >= 1 && m.Parameters[^1].ParameterType.FullName == Result)
            && m.DeclaringType.Resolve()?.BaseType?.FullName == "System.MulticastDelegate";

        /// <summary>Puts the arguments into an array, and lets a method of ours in the stand-in for mscorlib do the rest.</summary>
        private static void Later(ModuleDefinition module, Mono.Cecil.Cil.MethodBody body, Instruction call, Mono.Cecil.MethodReference called)
        {
            var library = module.AssemblyReferences.FirstOrDefault(r => r.Name == "mscorlib");
            if (library == null) module.AssemblyReferences.Add(library = new("mscorlib", new(4, 0, 0, 0)) { PublicKeyToken = [0xb7, 0x7a, 0x5c, 0x56, 0x19, 0x34, 0xe0, 0x89] });
            TypeReference Old(string space, string name) => module.ImportReference(new TypeReference(space, name, module, library));
            var system = module.TypeSystem;
            var objects = new Mono.Cecil.ArrayType(system.Object);
            TypeReference some = Old("System", "Delegate"), result = Old("System", "IAsyncResult"), callback = Old("System", "AsyncCallback"), ours = Old("System.Runtime.Remoting.Messaging", "AsyncResult");
            var given = called.Parameters.Select(p => Known(module, p.ParameterType, called.DeclaringType)).ToList();
            var code = new List<Instruction>();
            var aside = given.Select(t => new VariableDefinition(t)).ToList();
            foreach (var v in aside) body.Variables.Add(v);
            for (var i = aside.Count - 1; i >= 0; i--) code.Add(Instruction.Create(OpCodes.Stloc, aside[i]));
            if (called.Name == "BeginInvoke")
            {
                code.Add(Instruction.Create(OpCodes.Ldc_I4, given.Count - 2));
                code.Add(Instruction.Create(OpCodes.Newarr, system.Object));
                for (var i = 0; i < given.Count - 2; i++)
                {
                    code.Add(Instruction.Create(OpCodes.Dup));
                    code.Add(Instruction.Create(OpCodes.Ldc_I4, i));
                    code.Add(Instruction.Create(OpCodes.Ldloc, aside[i]));
                    var plain = given[i] is ByReferenceType { ElementType: var e } ? e : given[i];
                    if (plain != given[i]) code.Add(Instruction.Create(OpCodes.Ldobj, plain));
                    code.Add(Instruction.Create(OpCodes.Box, plain));
                    code.Add(Instruction.Create(OpCodes.Stelem_Ref));
                }
                code.Add(Instruction.Create(OpCodes.Ldloc, aside[^2]));
                code.Add(Instruction.Create(OpCodes.Ldloc, aside[^1]));
                var begin = new Mono.Cecil.MethodReference("Begin", result, ours);
                foreach (var t in new[] { some, objects, callback, system.Object }) begin.Parameters.Add(new(t));
                code.Add(Instruction.Create(OpCodes.Call, begin));
            }
            else
            {
                var changed = new VariableDefinition(objects);
                body.Variables.Add(changed);
                code.Add(Instruction.Create(OpCodes.Ldloc, aside[^1]));
                code.Add(Instruction.Create(OpCodes.Ldloca, changed));
                var end = new Mono.Cecil.MethodReference("End", system.Object, ours);
                foreach (var t in new[] { some, result, new ByReferenceType(objects) }) end.Parameters.Add(new(t));
                code.Add(Instruction.Create(OpCodes.Call, end));
                for (var i = 0; i < given.Count - 1; i++)
                {
                    var plain = ((ByReferenceType)given[i]).ElementType;
                    code.Add(Instruction.Create(OpCodes.Ldloc, aside[i]));
                    code.Add(Instruction.Create(OpCodes.Ldloc, changed));
                    code.Add(Instruction.Create(OpCodes.Ldc_I4, i));
                    code.Add(Instruction.Create(OpCodes.Ldelem_Ref));
                    code.Add(Instruction.Create(OpCodes.Unbox_Any, plain));
                    code.Add(Instruction.Create(OpCodes.Stobj, plain));
                }
                code.Add(called.ReturnType.MetadataType == MetadataType.Void ? Instruction.Create(OpCodes.Pop) : Instruction.Create(OpCodes.Unbox_Any, Known(module, called.ReturnType, called.DeclaringType)));
            }
            body.InitLocals = true;
            Put(body, call, code);
        }

        /// <summary>A type of a generic delegate as it is for this one: T of Func&lt;T&gt; is int for Func&lt;int&gt;.</summary>
        private static TypeReference Known(ModuleDefinition module, TypeReference t, TypeReference of) => t switch
        {
            GenericParameter { Type: GenericParameterType.Type } p when of is GenericInstanceType g => g.GenericArguments[p.Position],
            ByReferenceType r => new ByReferenceType(Known(module, r.ElementType, of)),
            Mono.Cecil.ArrayType a => new Mono.Cecil.ArrayType(Known(module, a.ElementType, of), a.Rank),
            GenericInstanceType g => Instance(module, g, of),
            _ => module.ImportReference(t),
        };

        private static GenericInstanceType Instance(ModuleDefinition module, GenericInstanceType g, TypeReference of)
        {
            var made = new GenericInstanceType(module.ImportReference(g.ElementType));
            foreach (var a in g.GenericArguments) made.GenericArguments.Add(Known(module, a, of));
            return made;
        }

        /// <summary>Not into the file at once: what breaks off halfway would leave a piece of it. Nor over it: off Windows a library that is in use already would change under those who use it.</summary>
        private static void Replace(string file, byte[] bytes)
        {
            var made = file + ".new";
            File.WriteAllBytes(made, bytes);
            try { SharedFile.Replace(file, made); }
            catch { File.Delete(made); throw; }
        }

        /// <summary>Whether a method of a delegate in this library, or of one that it knows, is called. The compilers of old gave these methods to every delegate.</summary>
        private static bool CallsLater(PEReader pe, MetadataReader r)
        {
            static bool IsName(MetadataReader r, StringHandle h) => r.StringComparer.Equals(h, "BeginInvoke") || r.StringComparer.Equals(h, "EndInvoke");
            // One of another library, or of a generic delegate.
            if (r.MemberReferences.Select(r.GetMemberReference).Any(m => IsName(r, m.Name) && m.Parent.Kind is HandleKind.TypeReference or HandleKind.TypeSpecification)) return true;
            var own = new HashSet<int>(r.MethodDefinitions.Where(h => r.GetMethodDefinition(h) is var m && (m.ImplAttributes & MethodImplAttributes.Runtime) != 0 && IsName(r, m.Name)).Select(h => System.Reflection.Metadata.Ecma335.MetadataTokens.GetToken(h)));
            if (own.Count == 0) return false;
            foreach (var h in r.MethodDefinitions)
            {
                if (r.GetMethodDefinition(h) is not { RelativeVirtualAddress: > 0 and var at } m || (m.ImplAttributes & MethodImplAttributes.CodeTypeMask) != MethodImplAttributes.IL) continue;
                var code = pe.GetMethodBody(at).GetILBytes()!;
                // The bytes may mean something else here and there. Then the library is looked at for nothing.
                for (var i = 0; i + 4 < code.Length; i++) if (code[i] is 0x28 or 0x6F && own.Contains(BitConverter.ToInt32(code, i + 1))) return true;
            }
            return false;
        }
    }
}

namespace AppHost.Runtime
{
    /// <summary>
    /// Names of files as apps put them together, on a system that is not Windows: \ between the folders, large and small letters as it
    /// comes, and drives. <see cref="Retarget"/> sends every name of a file through here that an app gives to .NET.
    /// </summary>
    public static class WindowsPaths
    {
        // Set only in a disposable, single-app test process.
        internal static string? TestProfile { get; set; }
        /// <summary>Where apps lie. One is added when it is opened.</summary>
        internal static readonly System.Collections.Concurrent.ConcurrentDictionary<string, bool> Apps = new(StringComparer.Ordinal);
        private static string Drives => Path.Combine(TestProfile ?? Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData, Environment.SpecialFolderOption.DoNotVerify), "AppHost", "drives");

        public static string? Here(string? path)
        {
            // "file://" and "pack://" are no names of files.
            if (string.IsNullOrEmpty(path) || path.Contains("://", StringComparison.Ordinal)) return path;
            // A few older apps use a literal placeholder instead of the current user's data folder.
            const string data = "C:/User/AppData";
            if (path.Length >= data.Length && path[..data.Length].Replace('\\', '/').Equals(data, StringComparison.OrdinalIgnoreCase)
                && (path.Length == data.Length || path[data.Length] is '/' or '\\'))
                return PrivatePath(Path.Combine(Drives, "c", "User", "AppData"), path[data.Length..]);
            if (OperatingSystem.IsWindows()) return path;
            if (path.Length > 1 && path[1] == ':' && char.IsAsciiLetter(path[0])) path = $"{Drives}/{char.ToLowerInvariant(path[0])}/{path[2..].TrimStart('\\', '/')}";
            path = path.Replace('\\', '/');
            // Many apps cut "file:///" off the address of their library. On Windows a drive is left, here the first / is gone with it.
            if (path[0] != '/' && Apps.Keys.Any(a => path.StartsWith(a[1..], StringComparison.Ordinal))) path = "/" + path;
            return AsItIs(path);
        }

        internal static string PrivatePath(string root, string suffix)
        {
            var relative = suffix.Replace('\\', '/').TrimStart('/');
            if (relative.Split('/').Any(s => s == ".." || s.Contains(':')))
                throw new IOException("Invalid application data path.");
            return Path.GetFullPath(Path.Combine(root, relative));
        }

        /// <summary>
        /// Folders that Windows has for all users. Elsewhere .NET gives folders of the system there, where a user may not write: apps keep their
        /// catalogs and settings in them, so they get the folders that the same names on drive C: have here.
        /// </summary>
        public static string Folder(Environment.SpecialFolder folder, Environment.SpecialFolderOption option = Environment.SpecialFolderOption.None)
        {
            if (TestProfile is { } profile && folder is Environment.SpecialFolder.ApplicationData or Environment.SpecialFolder.LocalApplicationData
                or Environment.SpecialFolder.CommonApplicationData or Environment.SpecialFolder.UserProfile)
                return Directory.CreateDirectory(Path.Combine(profile, folder.ToString())).FullName;
            var windows = OperatingSystem.IsWindows() ? null : folder switch
            {
                Environment.SpecialFolder.CommonApplicationData => @"C:\ProgramData",
                Environment.SpecialFolder.CommonDocuments => @"C:\Users\Public\Documents",
                Environment.SpecialFolder.CommonDesktopDirectory => @"C:\Users\Public\Desktop",
                Environment.SpecialFolder.CommonTemplates => @"C:\ProgramData\Microsoft\Windows\Templates",
                _ => null,
            };
            if (windows == null) return Environment.GetFolderPath(folder, option);
            // Windows has them all the time.
            return Directory.CreateDirectory(Here(windows)!).FullName;
        }

        /// <summary>The name with the letters that it has on the disk. What is not there yet stays as the app says it.</summary>
        internal static string AsItIs(string path)
        {
            if (path[0] != '/' || File.Exists(path) || Directory.Exists(path)) return path;
            var (at, parts) = ("/", path.Split('/', StringSplitOptions.RemoveEmptyEntries));
            for (var i = 0; i < parts.Length; i++)
            {
                var next = Path.Combine(at, parts[i]);
                if (!File.Exists(next) && !Directory.Exists(next))
                {
                    string? alike = null;
                    try { if (Directory.Exists(at)) alike = Directory.EnumerateFileSystemEntries(at).FirstOrDefault(e => Path.GetFileName(e).Equals(parts[i], StringComparison.OrdinalIgnoreCase)); }
                    catch (UnauthorizedAccessException) { }
                    if (alike == null) return Path.Combine(at, string.Join('/', parts[i..])) + (path.EndsWith('/') ? "/" : "");
                    next = alike;
                }
                at = next;
            }
            return at;
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>
    /// What apps keep in a project. Each piece has the identifier of its app and a name, and two apps may use the same name.
    /// The element that holds all of them is called like each of them.
    /// </summary>
    public static class AppData
    {
        private const string Element = "AddinData";
        /// <summary>Under this identifier the program keeps notes of its own there, such as what was taken over from a draft. They are no work of anybody.</summary>
        public const string Notes = "6f0c2f4e-3c0b-4d5b-9a53-1f0f5f6f7a21";

        /// <summary>Whether something is such a piece, and not what holds them.</summary>
        public static bool Is(XElement e) => e.Name.LocalName == Element && e.Attribute("AddinId") != null;
        public static bool IsNote(XElement e) => Is(e) && AppOf(e) == Notes;
        /// <summary>Whether something is what holds all the pieces.</summary>
        internal static bool IsHolder(XElement e) => e.Name.LocalName == Element && !Is(e);
        public static string AppOf(XElement data) => (string?)data.Attribute("AddinId") ?? "";
        public static string NameOf(XElement data) => (string?)data.Attribute("Name") ?? "";

        public static IEnumerable<XElement> In(KnxProject file) => file.Information.Element(file.Information.Name.Namespace + Element)?.Elements().Where(Is) ?? [];
        public static XElement? Find(KnxProject file, string app, string name) => In(file).FirstOrDefault(e => AppOf(e) == app && NameOf(e) == name);

        /// <summary>Keeps something under a name that the app has not used yet.</summary>
        /// <param name="text">The data in the letters of base64.</param>
        public static void Add(KnxProject file, string app, string name, string text) =>
            file.Container(file.Information, Element).Add(new XElement(file.Information.Name.Namespace + Element, new XAttribute("AddinId", app), new XAttribute("Name", name), text));

        public static void Remove(XElement data)
        {
            if (data.Parent is not { } around) return;
            data.Remove();
            if (!around.HasElements) around.Remove();
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>
    /// Older programs have their calculations in VBScript. They use little of it: assignments, conditions, loops and a few
    /// functions. This writes them anew in JavaScript. Names are the same in capital and small letters, so all come out small.
    /// </summary>
    internal sealed partial class BasicScript
    {
        /// <summary>What the language brings itself; rounding goes to the even number.</summary>
        public const string Functions = """
            function $n(a) { return a === true ? -1 : a === false || a === undefined || a === null ? 0 : Number(a); }
            function $and(a, b) { return typeof a === 'boolean' && typeof b === 'boolean' ? a && b : $n(a) & $n(b); }
            function $or(a, b) { return typeof a === 'boolean' && typeof b === 'boolean' ? a || b : $n(a) | $n(b); }
            function $xor(a, b) { return typeof a === 'boolean' && typeof b === 'boolean' ? a !== b : $n(a) ^ $n(b); }
            function $not(a) { return typeof a === 'boolean' ? !a : ~$n(a); }
            function $add(a, b) { return typeof a === 'string' && typeof b === 'string' ? a + b : $n(a) + $n(b); }
            function cint(a) { a = $n(a); var f = Math.floor(a), r = a - f; return r < 0.5 ? f : r > 0.5 ? f + 1 : f % 2 === 0 ? f : f + 1; }
            function clng(a) { return cint(a); }
            function cbyte(a) { return cint(a); }
            function cdbl(a) { return $n(a); }
            function csng(a) { return $n(a); }
            function cbool(a) { return $n(a) !== 0; }
            function cstr(a) { return String(a); }
            function int(a) { return Math.floor($n(a)); }
            function fix(a) { return Math.trunc($n(a)); }
            function abs(a) { return Math.abs($n(a)); }
            function sgn(a) { return Math.sign($n(a)); }
            function sqr(a) { return Math.sqrt($n(a)); }
            function exp(a) { return Math.exp($n(a)); }
            function log(a) { return Math.log($n(a)); }
            function round(a, d) { var f = Math.pow(10, d || 0); return cint($n(a) * f) / f; }
            function hex(a) { return ($n(a) >>> 0).toString(16).toUpperCase(); }
            function len(a) { return String(a).length; }
            function left(a, n) { return String(a).substr(0, n); }
            function right(a, n) { a = String(a); return n >= a.length ? a : a.substr(a.length - n); }
            function mid(a, s, n) { return n === undefined ? String(a).substr(s - 1) : String(a).substr(s - 1, n); }
            """;

        private static readonly HashSet<string> Known = [.. FunctionNames().Matches(Functions).Select(m => m.Groups[1].Value)];

        [GeneratedRegex(@"function (\w+)\(")] private static partial Regex FunctionNames();
        [GeneratedRegex("""(?<space>[ \t\r]+|_[ \t]*\r?\n|'[^\n]*|\bRem\b[^\n]*)|(?<end>[\n:])|(?<hex>&[hH][0-9a-fA-F]+&?)|(?<number>\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+)|(?<text>"(?:[^"]|"")*")|(?<name>[A-Za-z]\w*)|(?<sign><>|<=|>=|=<|=>|[-+*/\\^&=<>(),])""")] private static partial Regex Tokens();

        private readonly List<(string Kind, string Text)> _tokens = [];
        private readonly StringBuilder _out = new();
        private int _at;

        /// <exception cref="FormatException">There is something in it that is not understood.</exception>
        public static string ToJavaScript(string text)
        {
            var s = new BasicScript();
            var next = 0;
            foreach (Match m in Tokens().Matches(text))
            {
                if (m.Index != next) throw new FormatException($"“{text[next]}” is not valid here.");
                next = m.Index + m.Length;
                var kind = m.Groups.Values.First(g => g.Success && g.Name != "0").Name;
                if (kind != "space") s._tokens.Add((kind, kind == "name" ? m.Value.ToLowerInvariant() : m.Value));
            }
            if (next != text.Length) throw new FormatException($"“{text[next]}” is not valid here.");
            s.Block();
            if (s._at < s._tokens.Count) throw new FormatException($"Unexpected “{s.Now}”.");
            return s._out.ToString();
        }

        private string Now => _at < _tokens.Count ? _tokens[_at].Text : "";
        private string Kind => _at < _tokens.Count ? _tokens[_at].Kind : "end";
        private string Ahead => _at + 1 < _tokens.Count ? _tokens[_at + 1].Text : "";
        private bool Take(string text) { if (Now != text || Kind == "text") return false; _at++; return true; }
        private void Need(string text) { if (!Take(text)) throw new FormatException($"“{text}” expected instead of “{Now.Trim()}”."); }
        private string Name() => Kind == "name" ? _tokens[_at++].Text : throw new FormatException($"Name expected instead of “{Now.Trim()}”.");

        private void Block()
        {
            while (true)
            {
                while (Kind == "end" && _at < _tokens.Count) _at++;
                if (_at >= _tokens.Count || Now is "wend" or "loop" or "next" or "else" or "elseif" or "end") return;
                Statement();
            }
        }

        private void Statement()
        {
            if (Take("dim")) { do _out.Append("var ").Append(Name()).Append(";\n"); while (Take(",")); }
            else if (Take("if")) If();
            else if (Take("while")) { _out.Append("while (").Append(Expression()).Append(") {\n"); Block(); Need("wend"); _out.Append("}\n"); }
            else if (Take("do"))
            {
                string? Condition() => Take("while") ? Expression() : Take("until") ? $"!({Expression()})" : null;
                _out.Append("while (true) {\n");
                if (Condition() is { } before) _out.Append($"if (!({before})) break;\n");
                Block();
                Need("loop");
                if (Condition() is { } after) _out.Append($"if (!({after})) break;\n");
                _out.Append("}\n");
            }
            else if (Take("for"))
            {
                var name = Name();
                Need("=");
                var from = Expression();
                Need("to");
                var to = Expression();
                var step = Take("step") ? Expression() : "1";
                _out.Append($"for ({name} = {from}; ({step}) >= 0 ? {name} <= {to} : {name} >= {to}; {name} += {step}) {{\n");
                Block();
                Need("next");
                if (Kind == "name") _at++;
                _out.Append("}\n");
            }
            else if (Take("exit")) { _at++; _out.Append("break;\n"); }
            // What goes wrong is told, whatever the script wants.
            else if (Take("on")) while (Kind != "end") _at++;
            else { var name = Name(); Need("="); _out.Append(name).Append(" = ").Append(Expression()).Append(";\n"); }
        }

        private void If()
        {
            _out.Append("if (").Append(Expression()).Append(") {\n");
            Need("then");
            if (Kind != "end")
            {
                // All in one line; some write an End If there too.
                void Line() { do { if (Kind != "end") Statement(); } while (Now == ":" && _at++ >= 0); }
                Line();
                if (Take("else")) { _out.Append("} else {\n"); Line(); }
                if (Now == "end" && Ahead == "if") _at += 2;
                _out.Append("}\n");
                return;
            }
            Block();
            if (Take("elseif")) { _out.Append("} else "); If(); return; }
            if (Take("else")) { _out.Append("} else {\n"); Block(); }
            Need("end");
            Need("if");
            _out.Append("}\n");
        }

        private string Expression()
        {
            var a = Or();
            while (Take("xor")) a = $"$xor({a}, {Or()})";
            return a;
        }

        private string Or() { var a = And(); while (Take("or")) a = $"$or({a}, {And()})"; return a; }
        private string And() { var a = Not(); while (Take("and")) a = $"$and({a}, {Not()})"; return a; }
        private string Not() => Take("not") ? $"$not({Not()})" : Comparison();

        private string Comparison()
        {
            var a = Joined();
            while (Kind == "sign" && Now is "=" or "<>" or "<" or ">" or "<=" or ">=" or "=<" or "=>")
            {
                var sign = _tokens[_at++].Text switch { "=" => "==", "<>" => "!=", "=<" => "<=", "=>" => ">=", var s => s };
                a = $"({a} {sign} {Joined()})";
            }
            return a;
        }

        private string Joined() { var a = Sum(); while (Take("&")) a = $"(String({a}) + String({Sum()}))"; return a; }

        private string Sum()
        {
            var a = Rest();
            while (Kind == "sign" && Now is "+" or "-") a = _tokens[_at++].Text == "+" ? $"$add({a}, {Rest()})" : $"({a} - {Rest()})";
            return a;
        }

        private string Rest() { var a = Whole(); while (Take("mod")) a = $"(cint({a}) % cint({Whole()}))"; return a; }
        private string Whole() { var a = Product(); while (Take("\\")) a = $"Math.trunc(cint({a}) / cint({Product()}))"; return a; }

        private string Product()
        {
            var a = Signed();
            while (Kind == "sign" && Now is "*" or "/") a = $"({a} {_tokens[_at++].Text} {Signed()})";
            return a;
        }

        private string Signed() => Take("-") ? $"(-{Signed()})" : Take("+") ? Signed() : Power();
        private string Power() { var a = Atom(); while (Take("^")) a = $"Math.pow({a}, {(Take("-") ? "-" : "")}{Atom()})"; return a; }

        private string Atom()
        {
            var (kind, text) = _at < _tokens.Count ? _tokens[_at++] : ("end", "");
            switch (kind)
            {
                case "number": return text.TrimEnd('.');
                case "hex": return long.Parse(text[2..].TrimEnd('&'), NumberStyles.HexNumber, CultureInfo.InvariantCulture).ToString(CultureInfo.InvariantCulture);
                case "text": return "\"" + text[1..^1].Replace("\\", "\\\\").Replace("\"\"", "\\\"") + "\"";
                case "name" when text is "true" or "false": return text;
                case "name" when text is "empty" or "null" or "nothing": return "null";
                case "name":
                    if (Now != "(") return text;
                    if (!Known.Contains(text)) throw new FormatException($"Unknown function {text}.");
                    _at++;
                    var all = new List<string>();
                    while (Now != ")") { all.Add(Expression()); if (!Take(",")) break; }
                    Need(")");
                    return $"{text}({string.Join(", ", all)})";
                case "sign" when text == "(": var e = Expression(); Need(")"); return $"({e})";
                default: throw new FormatException($"Unexpected “{text.Trim()}”.");
            }
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>What a program is made of, worked out once for all devices that have it.</summary>
    public sealed class ProgramPart
    {
        private readonly Dictionary<string, XElement> _types = [];
        private readonly Dictionary<string, ValueFormat> _formats = [];
        private readonly List<XElement> _calculations, _validations;
        private Dictionary<XElement, int>? _places;

        public ProgramPart(XElement program, Translations? texts = null)
        {
            Xml = program;
            Texts = texts ?? new Translations(program.Document!, CultureInfo.CurrentUICulture);
            Dynamic = new DynamicPart(program);
            foreach (var e in program.Descendants().Where(e => e.Name.LocalName == "ParameterType")) if ((string?)e.Attribute("Id") is { } id) _types[id] = e;
            _calculations = [.. program.Descendants().Where(e => e.Name.LocalName == "ParameterCalculation")];
            _validations = [.. program.Descendants().Where(e => e.Name.LocalName == "ParameterValidation")];
            Scripts = new ProgramScripts(program, Format, r => (string?)Dynamic.Reference(r)?.Attribute("Name") ?? (string?)Dynamic.Parameter(r)?.Attribute("Name") ?? "");
            TextEncodingName = (string?)program.Elements().Where(e => e.Name.LocalName == "Static").Elements().FirstOrDefault(e => e.Name.LocalName == "Options")?.Attribute("TextParameterEncoding") ?? "";
            TextEncoding = EncodingOf(TextEncodingName);
        }

        /// <summary>How the program says that its texts are written into the device. Empty when it does not say.</summary>
        public string TextEncodingName { get; }

        /// <summary>
        /// How the texts of the parameters become bytes. It is asked in one place, so that a text is as long for who sets it
        /// as for the device, and is read from the memory as it was written. Null when the program names a way that is not known here.
        /// </summary>
        public System.Text.Encoding? TextEncoding { get; }

        private static System.Text.Encoding? EncodingOf(string name)
        {
            switch (name.ToLowerInvariant())
            {
                case "" or "utf-8": return System.Text.Encoding.UTF8;
                // A device takes the bytes above 127 as they come.
                case "iso-8859-1" or "latin1" or "us-ascii": return System.Text.Encoding.Latin1;
            }
            try { return System.Text.Encoding.GetEncoding(name); }
            // .NET itself knows few names. The others are in a table that nobody has turned on for the whole program.
            catch (ArgumentException) { return System.Text.CodePagesEncodingProvider.Instance.GetEncoding(name); }
        }

        public XElement Xml { get; }
        public string Id => (string)Xml.Attribute("Id")!;
        public DynamicPart Dynamic { get; }
        public Translations Texts { get; }
        internal ProgramScripts Scripts { get; }

        internal IReadOnlyList<XElement> Calculations => _calculations;
        internal IReadOnlyList<XElement> Validations => _validations;

        /// <summary>What stands before a parameter in its dialog.</summary>
        public string? TextOf(string reference) => Texts.Read(Dynamic.Reference(reference), "Text") ?? Texts.Read(Dynamic.Parameter(reference), "Text");

        /// <summary>The same for a list of changes, where nobody knows what fills the gaps in it.</summary>
        public string? PlainTextOf(string reference) => TextOf(reference) is { } text && ParameterPages.WithoutGaps(text).Trim(' ', ':') is { Length: > 0 } plain ? plain : null;

        /// <summary>What stands behind the value of a parameter, such as its unit.</summary>
        public string SuffixOf(string reference) => Texts.Read(Dynamic.Reference(reference), "SuffixText") ?? Texts.Read(Dynamic.Parameter(reference), "SuffixText") ?? "";

        /// <summary>The type of the parameter that a reference is for.</summary>
        public ValueFormat Format(string reference)
        {
            var type = (string?)Dynamic.Parameter(reference)?.Attribute("ParameterType") ?? "";
            return _formats.TryGetValue(type, out var f) ? f : _formats[type] = new ValueFormat(_types.GetValueOrDefault(type), Texts, TextEncoding);
        }

        /// <summary>Whether two values of a parameter are the same, however the numbers are written.</summary>
        public bool IsSame(string reference, string a, string b) =>
            a == b || Format(reference).Kind is ValueKind.Number or ValueKind.Float or ValueKind.Time
            && double.TryParse(a, CultureInfo.InvariantCulture, out var x) && double.TryParse(b, CultureInfo.InvariantCulture, out var y) && Math.Abs(x - y) <= 1e-12 * Math.Max(Math.Abs(x), Math.Abs(y));

        /// <summary>None: nobody sees it. Read: the user sees it and cannot change it.</summary>
        public string Access(string reference) => (string?)Dynamic.Reference(reference)?.Attribute("Access") ?? (string?)Dynamic.Parameter(reference)?.Attribute("Access") ?? "ReadWrite";

        /// <summary>The identifier as the parts of the program have it: newer projects leave out the program.</summary>
        public string Full(string id) => id.StartsWith(Id + "_", StringComparison.Ordinal) ? id : id.StartsWith("M-", StringComparison.Ordinal) && id.Contains("_A-", StringComparison.Ordinal) ? id : Id + "_" + id;
        public string Short(string id) => id.StartsWith(Id + "_", StringComparison.Ordinal) ? id[(Id.Length + 1)..] : id;

        /// <summary>What the project has for the instances of the modules of a device.</summary>
        internal ModuleArguments ArgumentsOf(XElement device)
        {
            var all = new ModuleArguments();
            foreach (var m in device.Elements().Where(e => e.Name.LocalName == "ModuleInstances").Elements())
            {
                var name = Full((string?)m.Attribute("Id") ?? "");
                var made = DynamicPart.Definition(name);
                foreach (var a in m.Descendants().Where(e => e.Name.LocalName == "Argument"))
                    if (Full((string?)a.Attribute("RefId") ?? "") is var id && id.StartsWith(made + "_", StringComparison.Ordinal) && (string?)a.Attribute("Value") is { } value) all[name + id[made.Length..]] = value;
            }
            return all;
        }

        // Each nested repeat contributes its position in the dynamic tree and its iteration.
        internal string RepeatIndex(ModuleScope m)
        {
            if (_places == null)
            {
                _places = [];
                foreach (var d in Xml.Descendants().Where(e => e.Name.LocalName == "Dynamic"))
                    foreach (var (e, i) in d.DescendantsAndSelf().Select((e, i) => (e, i))) _places[e] = i;
            }
            string Of(XElement e, int turn) => string.Create(CultureInfo.InvariantCulture, $"{_places.GetValueOrDefault(e)}x{turn}");
            return string.Join(' ', new[] { m.Outer == null ? null : RepeatIndex(m.Outer), m.Repeat == null ? null : Of(m.Repeat, m.Turn), Of(m.Call, 1) }.Where(s => s != null));
        }
    }

    /// <summary>A parameter that has got another value: by the user, or by the program itself.</summary>
    public sealed record ParameterChange(string Reference, string Value, bool IsOwn);

    public sealed class DeviceConfiguration(KnxProject file, XElement device, ProgramPart program)
    {
        private DynamicPart Dynamic => program.Dynamic;

        /// <summary>The values that the project has for the device, by the full identifiers of the references.</summary>
        public DeviceValues Values()
        {
            var values = new DeviceValues([], program.ArgumentsOf(device));
            foreach (var e in Instances()) if ((string?)e.Attribute("Value") is { } v) values[program.Full((string)e.Attribute("RefId")!)] = v;
            return values;
        }

        private IEnumerable<XElement> Instances() => device.Element(file.Ns + "ParameterInstanceRefs")?.Elements().Where(e => e.Attribute("RefId") != null) ?? [];

        /// <summary>What the values bring up, and the pages that the user sees of it.</summary>
        public Shown Shown() => Dynamic.Evaluate(Values());
        public IReadOnlyList<ParameterPage> Pages()
        {
            var values = Values();
            var shown = Evaluate(values);
            return new ParameterPages(file, device, program, values).Build(shown);
        }

        private Shown Evaluate(DeviceValues values)
        {
            var shown = Dynamic.Evaluate(values);
            values.Arguments = shown.Arguments;
            return shown;
        }

        /// <summary>Sets parameters.</summary>
        /// <param name="wanted">The values as the file has them, by the references.</param>
        /// <param name="isFree">Whether hidden parameters may be set too, and those that are only to be read.</param>
        /// <exception cref="ValueException">A value is not allowed; nothing has been changed then.</exception>
        public IReadOnlyList<ParameterChange> Set(IEnumerable<KeyValuePair<string, string>> wanted, bool isFree = false)
        {
            var (values, all) = (Values(), new List<ParameterChange>());
            // That takes the longest with large programs, and there are apps that set thousands of values which are there already.
            Shown? before = null, shown = null;
            foreach (var (id, text) in wanted)
            {
                var reference = program.Full(id);
                if (!Dynamic.Knows(reference)) throw new ValueException($"The application program has no parameter {id}.");
                if (!isFree) shown ??= before = Evaluate(values);
                if (!isFree && (!shown!.ParameterSet.Contains(reference) || program.Access(reference) != "ReadWrite")) throw new ValueException($"Parameter {Name(reference)} is not available or read-only.");
                var value = program.Format(reference).Check(text);
                if (program.IsSame(reference, Dynamic.Value(reference, values), value)) continue;
                shown ??= before = Evaluate(values);
                (values, shown) = Apply(values, shown, [new(reference, value, false)], false, all);
                Judge(reference, values, shown);
            }
            if (all.Count > 0) Write(values, before!, shown!, all);
            return all;
        }

        // Opening a device also applies initial assignments and updates the active group objects.
        public IReadOnlyList<ParameterChange> Open()
        {
            var all = new List<ParameterChange>();
            var (values, shown) = Apply(Values(), null, [], true, all);
            Write(values, all.Count > 0 ? Shown() : shown, shown, all);
            return all;
        }

        /// <summary>Presses a button that the program has among its parameters.</summary>
        public IReadOnlyList<ParameterChange> Press(ViewNode button)
        {
            var values = Values();
            string? Find(string key)
            {
                var full = button.Scope?.In(program.Full(key)) ?? program.Full(key);
                if (Dynamic.Knows(full)) return full;
                return Dynamic.Evaluate(values).Parameters.FirstOrDefault(p => (string?)Dynamic.Parameter(p)?.Attribute("Name") == key);
            }
            return Set(program.Scripts.Press(button.Element, Find, r => Dynamic.Value(r, values)).Select(c => new KeyValuePair<string, string>(c.Reference, c.Value)), true);
        }

        private string Name(string reference) => program.TextOf(reference) ?? reference;

        private static string Beside(string reference, string definition) => DynamicPart.Beside(reference, definition);
        private static string Instance(string reference) => DynamicPart.Instance(reference);

        /// <summary>Takes changes over, with the assignments and calculations that follow, until nothing changes any more.</summary>
        private (DeviceValues, Shown) Apply(DeviceValues values, Shown? before, List<ParameterChange> changes, bool isFresh, List<ParameterChange> all)
        {
            var now = values.Copy();
            var calculated = new Dictionary<(XElement, string), bool>();
            var queue = new Queue<ParameterChange>(changes);
            var whens = before?.Whens ?? [];
            for (var round = 0; round < 32; round++)
            {
                while (queue.TryDequeue(out var c))
                {
                    if (program.IsSame(c.Reference, Dynamic.Value(c.Reference, now), c.Value)) continue;
                    now[c.Reference] = c.Value;
                    all.RemoveAll(o => o.Reference == c.Reference);
                    all.Add(c);
                    foreach (var follows in Calculated(c.Reference, now, calculated)) queue.Enqueue(follows);
                }
                var after = Evaluate(now);
                foreach (var a in after.Assignments)
                {
                    if (a.When == null ? !isFresh || round > 0 : whens.Contains((a.When, a.Module)) || !after.Whens.Contains((a.When, a.Module))) continue;
                    if (!Dynamic.Knows(a.Target) || a.Value == null && (a.Source == null || !Dynamic.Knows(a.Source))) continue;
                    var value = a.Value ?? Dynamic.Value(a.Source!, now);
                    if (!program.IsSame(a.Target, Dynamic.Value(a.Target, now), value)) queue.Enqueue(new(a.Target, value, true));
                }
                whens = after.Whens;
                if (queue.Count == 0) return (now, after);
                calculated.Clear();
            }
            throw new ValueException("The application program assigns its parameters in a loop.");
        }

        /// <summary>What the calculations make of a parameter that has changed.</summary>
        private IEnumerable<ParameterChange> Calculated(string reference, DeviceValues values, Dictionary<(XElement, string), bool> done)
        {
            var definition = DynamicPart.Definition(reference);
            foreach (var c in program.Calculations)
            {
                var (left, right) = program.Scripts.Sides(c);
                var isLeft = left.Exists(l => l.Reference == definition);
                if (!isLeft && !right.Exists(r => r.Reference == definition)) continue;
                // What a calculation has set does not start it again from the other side.
                if (done.TryGetValue((c, Instance(reference)), out var wasLeft) && wasLeft != isLeft) continue;
                done[(c, Instance(reference))] = isLeft;
                foreach (var (r, v) in program.Scripts.Calculate(c, isLeft, r => Dynamic.Value(Beside(reference, r), values)))
                {
                    var target = Beside(reference, r);
                    if (!program.IsSame(target, Dynamic.Value(target, values), v)) yield return new(target, v, true);
                }
            }
        }

        /// <summary>Asks the checks that the program has for a parameter.</summary>
        private void Judge(string reference, DeviceValues values, Shown shown)
        {
            var definition = DynamicPart.Definition(reference);
            foreach (var v in program.Validations)
            {
                var parts = v.Descendants().Where(e => e.Name.LocalName == "ParameterRefRef").Select(e => (string?)e.Attribute("RefId") ?? "").ToList();
                if (!parts.Contains(definition) || !parts.All(p => shown.ParameterSet.Contains(Beside(reference, p)))) continue;
                if (!program.Scripts.IsValid(v, r => Dynamic.Value(Beside(reference, r), values))) throw new ValueException($"The value of {Name(reference)} is not compatible with: {string.Join(", ", parts.Where(p => p != definition).Select(Name))}.");
            }
        }

        private void Write(DeviceValues values, Shown before, Shown shown, List<ParameterChange> changes) => file.History.Do(StepNames.Of("Device.Parameters"), () =>
        {
            if (changes.Count > 0)
            {
                var kept = Instances().GroupBy(e => program.Full((string)e.Attribute("RefId")!)).ToDictionary(g => g.Key, g => g.First());
                foreach (var c in changes)
                {
                    // The project has only the values that are not the default.
                    var isDefault = program.IsSame(c.Reference, values[c.Reference], Dynamic.Default(c.Reference, values));
                    if (!kept.TryGetValue(c.Reference, out var e))
                    {
                        if (isDefault) continue;
                        e = new(file.Ns + "ParameterInstanceRef", new XAttribute("RefId", c.Reference));
                        // Whether somebody has set another value meanwhile is asked for each value, and not for what it is in.
                        if (!file.History.IsLate) e.SetAttributeValue("Value", values[c.Reference]);
                        file.Container(device, "ParameterInstanceRefs").Add(e);
                    }
                    if (!isDefault) { if ((string?)e.Attribute("Value") != values[c.Reference]) e.SetAttributeValue("Value", values[c.Reference]); continue; }
                    if (file.History.IsLate) e.SetAttributeValue("Value", null);
                    e.Remove();
                }
                if (device.Element(file.Ns + "ParameterInstanceRefs") is { HasElements: false } empty) empty.Remove();
                // What is in the device is not what is in the project any more.
                KnxProject.Changed(device, "ParametersLoaded");
                // The table of the group objects is loaded with the links, and not with the parameters alone.
                if (!before.ObjectSet.SetEquals(shown.ObjectSet)) device.SetAttributeValue("CommunicationPartLoaded", null);
            }
            Follow(shown);
        });

        /// <summary>Works out anew what follows from the parameters, after those of several people have come together.</summary>
        internal void Follow() { if (Follow(Shown())) device.SetAttributeValue("CommunicationPartLoaded", null); }

        /// <returns>Whether other group objects were noted before.</returns>
        private bool Follow(Shown shown)
        {
            WriteModules(shown);
            var isOther = NoteActive(shown);
            var (old, tree) = (device.Element(file.Ns + "GroupObjectTree"), GroupObjectTree.Build(shown, program.Id, file.Ns, file.SchemaVersion == 20));
            if (old == null ? tree == null || !file.HasTrees : tree != null && Same(old, tree)) return isOther;
            old?.Remove();
            if (tree != null) file.Place(device, tree);
            return isOther || old != null;
        }

        /// <summary>Notes in the group objects which of them there are, in projects of the versions that have it there.</summary>
        public void NoteActive() { if (file.NotesActive) NoteActive(Shown()); }

        private bool NoteActive(Shown shown)
        {
            if (!file.NotesActive) return false;
            var (missing, isOther) = (shown.Objects.Distinct().ToList(), false);
            foreach (var e in device.Element(file.Ns + "ComObjectInstanceRefs")?.Elements() ?? [])
            {
                if ((string?)e.Attribute("RefId") is not { } id) continue;
                var isActive = shown.ObjectSet.Contains(program.Full(id));
                if (isActive) missing.Remove(program.Full(id));
                var was = (string?)e.Attribute("IsActive");
                if (was != null && was is "true" or "1" == isActive) continue;
                isOther |= was != null;
                e.SetAttributeValue("IsActive", file.YesNo(isActive));
            }
            foreach (var id in missing) file.Container(device, "ComObjectInstanceRefs").Add(new XElement(file.Ns + "ComObjectInstanceRef", new XAttribute("RefId", id), new XAttribute("IsActive", file.YesNo(true))));
            return isOther;
        }

        // Object order within a node can vary between saves.
        private static bool Same(XElement a, XElement b)
        {
            static string Text(XElement e) => $"{e.Name.LocalName} {e.Attribute("Type")?.Value} {e.Attribute("RefId")?.Value} {string.Join(' ', (e.Attribute("GroupObjectInstances")?.Value ?? "").Split(' ').Order(StringComparer.Ordinal))}({string.Join(',', e.Elements().Select(Text))})";
            return Text(a) == Text(b);
        }

        /// <summary>Notes the instances of modules that have come into use, each with numbers of its own from the allocators.</summary>
        private void WriteModules(Shown shown)
        {
            if (shown.Modules.Count == 0) return;
            var known = (device.Element(file.Ns + "ModuleInstances")?.Elements() ?? []).Select(e => program.Full((string?)e.Attribute("Id") ?? "")).ToHashSet();
            foreach (var m in shown.Modules)
            {
                if (!known.Add(m.Name)) continue;
                var arguments = new XElement(file.Ns + "Arguments");
                foreach (var id in m.Call.Elements().Where(a => a.Name.LocalName is "NumericArg" or "TextArg").Select(a => (string)a.Attribute("RefId")!))
                    arguments.Add(new XElement(file.Ns + "Argument", new XAttribute("RefId", program.Short(id)), new XAttribute("Value", shown.Arguments.GetValueOrDefault(m.In(id)) ?? throw new ValueException("The maximum number of modules of the application program is reached."))));
                file.Container(device, "ModuleInstances").Add(new XElement(file.Ns + "ModuleInstance", new XAttribute("Id", program.Short(m.Name)), new XAttribute("RefId", program.Short((string)m.Call.Attribute("Id")!)), new XAttribute("RepeatIndex", program.RepeatIndex(m)), arguments));
            }
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>A device cannot be loaded, with the reason for the user.</summary>
    public sealed class DownloadException(string message) : Exception(message);

    /// <summary>A piece of the memory of a device that its program asks for.</summary>
    public sealed class ImagePart
    {
        internal ImagePart(XElement segment, bool isRelative)
        {
            string? Read(string name) => (string?)segment.Attribute(name);
            static uint Number(string? s) => uint.TryParse(s, CultureInfo.InvariantCulture, out var n) ? n : 0;
            (Id, Name, IsRelative) = (Read("Id") ?? "", Read("Name") ?? "", isRelative);
            Address = Number(Read(isRelative ? "Offset" : "Address"));
            Machine = isRelative ? (byte)Number(Read("LoadStateMachine")) : (byte)0;
            Data = new byte[Number(Read("Size"))];
            Known = new bool[Data.Length];
            byte[]? Bytes(string name) => segment.Elements().FirstOrDefault(e => e.Name.LocalName == name)?.Value.Trim() is { Length: > 0 } s ? Convert.FromBase64String(s) : null;
            var (data, mask) = (Bytes("Data"), Bytes("Mask"));
            if (data == null) return;
            if (data.Length > Data.Length) throw new DownloadException($"The data of the application program exceeds the size of {Id}.");
            data.CopyTo(Data, 0);
            HasData = true;
            // The mask tells which of the data the manufacturer means; the rest is not told, or comes from the project.
            for (var i = 0; i < data.Length; i++) Known[i] = mask == null || i < mask.Length && mask[i] != 0;
        }

        public string Id { get; }
        public string Name { get; }
        /// <summary>Whether the device decides where it is.</summary>
        public bool IsRelative { get; }
        /// <summary>The place in the memory, or within what the device gives.</summary>
        public uint Address { get; }
        /// <summary>The load state machine that it belongs to; for absolute ones the procedure tells it.</summary>
        public byte Machine { get; }
        public byte[] Data { get; }
        /// <summary>Which of the bytes are told: by the manufacturer, by a parameter, by a table.</summary>
        public bool[] Known { get; }
        public bool HasData { get; }
        /// <summary>Where the parameters end.</summary>
        public int ParameterEnd { get; internal set; }
        public bool HasTable { get; internal set; }
        /// <summary>Nothing is told of it: the device only has to have the room.</summary>
        public bool IsEmpty => !HasData && !HasTable && ParameterEnd == 0;

        /// <summary>Leaves something as it is in the device.</summary>
        internal void Leave(int at, int count) => Known.AsSpan(at, count).Clear();

        internal void Put(int at, ReadOnlySpan<byte> bytes)
        {
            if (at + bytes.Length > Data.Length) throw new DownloadException($"{bytes.Length} bytes do not fit at {at} of {Id}.");
            bytes.CopyTo(Data.AsSpan(at));
            Known.AsSpan(at, bytes.Length).Fill(true);
        }

        /// <summary>Puts bits in, the highest first.</summary>
        internal void Put(int bit, int size, ulong value)
        {
            if (size is < 1 or > 64 || bit < 0 || bit + size > Data.Length * 8) throw new DownloadException($"{size} bits do not fit at {bit / 8} of {Id}.");
            for (var i = 0; i < size; i++)
            {
                var (at, mask) = ((bit + i) / 8, (byte)(0x80 >> (bit + i) % 8));
                if ((value >> (size - 1 - i) & 1) != 0) Data[at] |= mask; else Data[at] &= (byte)~mask;
                Known[at] = true;
            }
        }
    }

    /// <summary>A group object as the device has it.</summary>
    /// <param name="IsUsed">Whether the parameters bring it up.</param>
    /// <param name="Groups">The group addresses, the sending one first.</param>
    public sealed record ImageObject(int Number, bool IsUsed, IReadOnlyList<ushort> Groups, string Size, string Priority, GroupFlags Flags);

    [Flags]
    public enum GroupFlags { None = 0, Communication = 4, Read = 8, Write = 16, ReadOnInit = 32, Transmit = 64, Update = 128 }

    // Offline reconstruction uses the memory segments and group tables of the project.
    public sealed class DeviceImage
    {
        private readonly KnxProject _file;
        private readonly XElement _device;
        private readonly Dictionary<string, ImagePart> _parts = [];
        private readonly bool _isLittleEndian, _hasHidden;
        private readonly DeviceValues _values;

        public DeviceImage(KnxProject file, XElement device)
        {
            (_file, _device) = (file, device);
            Program = file.ProgramOf(device) ?? throw new DownloadException("The application program of the device is missing in the project.");
            string? Read(string name) => (string?)Program.Xml.Attribute(name);
            var maskId = Read("MaskVersion") ?? "";
            var mask = file.FindMaster(maskId) ?? throw new DownloadException($"{maskId} is missing in the master data of the project.");
            Mask = ushort.Parse((string)mask.Attribute("MaskVersion")!, CultureInfo.InvariantCulture);
            Model = (string?)mask.Attribute("ManagementModel") ?? "";

            var ns = Program.Xml.Name.Namespace;
            Static = Program.Xml.Element(ns + "Static") ?? throw new DownloadException("The application program has no static section.");
            var options = Static.Element(ns + "Options");
            _isLittleEndian = (string?)options?.Attribute("ParameterByteOrder") == "LittleEndian";
            // Older programs leave hidden parameter bytes unchanged.
            _hasHidden = (string?)options?.Attribute("DownloadInvisibleParameters") is null or "DefaultValue" && double.TryParse(Read("MinEtsVersion")?[..1], CultureInfo.InvariantCulture, out var version) && version >= 5;
            foreach (var s in Static.Element(ns + "Code")?.Elements() ?? [])
                if (s.Name.LocalName is "AbsoluteSegment" or "RelativeSegment" && (string?)s.Attribute("Id") is { } id) _parts[id] = new ImagePart(s, s.Name.LocalName == "RelativeSegment");

            var configuration = new DeviceConfiguration(file, device, Program);
            var values = _values = configuration.Values();
            var shown = Program.Dynamic.Evaluate(values);
            if (shown.Modules.FirstOrDefault(m => !_device.Descendants(_file.Ns + "ModuleInstance").Any(i => Program.Full((string?)i.Attribute("Id") ?? "") == m.Name)) is { } missing)
                throw new DownloadException($"The memory location of module {Program.Short(missing.Name)} is missing in the project. Open the parameters of the device once.");
            Objects = ReadObjects(shown);
            Addresses = [.. Objects.Where(o => o.IsUsed).SelectMany(o => o.Groups).Distinct().Order()];
            Associations = Associate();
            ReadParameters(shown, values);
            // Couplers are BCU 1 too, without such tables.
            if (Model == "BimM112" || Model is "Bcu1" or "Bcu2" && Place("AddressTable") != null) PutTables();
        }

        private ProgramPart Program { get; }
        public ushort Mask { get; }
        private XElement Static { get; }
        /// <summary>How such devices are loaded: SystemB, BimM112, Bcu1, Bcu2.</summary>
        public string Model { get; }
        /// <summary>All group objects of the program itself, and those of its modules that are in use, by their numbers.</summary>
        public IReadOnlyList<ImageObject> Objects { get; }
        public IReadOnlyList<ushort> Addresses { get; }
        /// <summary>Which address, counted from 1, goes with which group object.</summary>
        public IReadOnlyList<(int Address, int Object)> Associations { get; }
        public IReadOnlyCollection<ImagePart> Parts => _parts.Values;

        private int Argument(string? id, ModuleScope? scope) => id == null ? 0
            : _values.Noted.TryGetValue(scope?.In(id) ?? id, out var text) && long.TryParse(text, CultureInfo.InvariantCulture, out var v) ? (int)v
            : throw new DownloadException($"The project has no value for {Program.Short(id)}.");

        /// <summary>The static parts with what they are in: the program itself, and every instance of a module.</summary>
        private IEnumerable<(XElement Static, ModuleScope? Scope)> Statics(Shown shown)
        {
            yield return (Static, null);
            foreach (var m in shown.Modules)
                if (Program.Xml.Descendants().FirstOrDefault(e => e.Name.LocalName == "ModuleDef" && (string?)e.Attribute("Id") == m.Definition)?.Elements().FirstOrDefault(e => e.Name.LocalName == "Static") is { } s) yield return (s, m);
        }

        internal static IEnumerable<string> Links(XElement e) => (string?)e.Attribute("Links") is { } links ? links.Split(' ', StringSplitOptions.RemoveEmptyEntries)
            : e.Elements().Where(c => c.Name.LocalName == "Connectors").Elements().Where(c => c.Name.LocalName is "Send" or "Receive").OrderBy(c => c.Name.LocalName == "Send" ? 0 : 1).Select(c => (string?)c.Attribute("GroupAddressRefId")).OfType<string>();

        private List<ImageObject> ReadObjects(Shown shown)
        {
            var instances = new Dictionary<string, XElement>();
            foreach (var e in _device.Element(_file.Ns + "ComObjectInstanceRefs")?.Elements() ?? []) if ((string?)e.Attribute("RefId") is { } id) instances[Program.Full(id)] = e;
            var all = new List<ImageObject>();
            // Some programs do not tell which objects are in use: then all are.
            var isTold = Program.Xml.Descendants().Any(e => e.Name.LocalName == "ComObjectRefRef");
            foreach (var (part, scope) in Statics(shown))
            {
                var references = part.Elements().Where(e => e.Name.LocalName == "ComObjectRefs").Elements().ToLookup(e => (string?)e.Attribute("RefId") ?? "");
                foreach (var o in part.Elements().Where(e => e.Name.LocalName is "ComObjectTable" or "ComObjects").Elements().Where(e => e.Name.LocalName == "ComObject"))
                {
                    string Id(XElement e) => scope?.In((string)e.Attribute("Id")!) ?? (string)e.Attribute("Id")!;
                    var own = references[(string)o.Attribute("Id")!].ToList();
                    var reference = isTold ? own.Find(r => shown.ObjectSet.Contains(Id(r))) : own.Find(r => instances.ContainsKey(Id(r))) ?? own.FirstOrDefault();
                    // Those of a module that are not in use do not count at all, not even for the size of the table.
                    if (reference == null && scope != null) continue;
                    var instance = reference == null ? null : instances.GetValueOrDefault(Id(reference));
                    string Read(string name) => (string?)instance?.Attribute(name) ?? (string?)reference?.Attribute(name) ?? (string?)o.Attribute(name) ?? "";
                    var flags = GroupFlags.None;
                    foreach (var f in new[] { GroupFlags.Communication, GroupFlags.Read, GroupFlags.Write, GroupFlags.Transmit, GroupFlags.Update }) if (Read(f + "Flag") == "Enabled") flags |= f;
                    if (Read("ReadOnInitFlag") == "Enabled") flags |= GroupFlags.ReadOnInit;
                    var groups = instance == null ? [] : Links(instance).Select(_file.Find).OfType<XElement>().Select(g => ushort.Parse((string)g.Attribute("Address")!, CultureInfo.InvariantCulture)).Distinct().ToList();
                    var number = int.Parse((string)o.Attribute("Number")!, CultureInfo.InvariantCulture) + Argument((string?)o.Attribute("BaseNumber"), scope);
                    all.Add(new(number, reference != null, groups, Read("ObjectSize"), Read("Priority"), flags));
                }
            }
            // Several objects may have the same number, when only one of them can be in use.
            return [.. all.GroupBy(o => o.Number).OrderBy(g => g.Key).Select(g => g.FirstOrDefault(o => o.IsUsed) ?? g.First())];
        }

        /// <summary>The sending address of each object comes first, in the order of the objects, and then all the others.</summary>
        private List<(int, int)> Associate()
        {
            var places = Addresses.Select((a, i) => (a, i)).ToDictionary(p => p.a, p => p.i + 1);
            var used = Objects.Where(o => o.IsUsed && o.Groups.Count > 0).ToList();
            return [.. used.Select(o => (places[o.Groups[0]], o.Number)), .. used.SelectMany(o => o.Groups.Skip(1).Select(g => places[g]).Order().Select(p => (p, o.Number)))];
        }

        private static readonly byte[] ByteSizes = [7, 8, 9, 10, 15, 11, 16, 12, 17, 13, 18, 19, 20, 14];

        /// <summary>How the size of a group object is told in the tables.</summary>
        public static byte SizeCode(string size)
        {
            var words = size.Split(' ');
            if (words.Length == 2 && int.TryParse(words[0], NumberStyles.None, CultureInfo.InvariantCulture, out var n))
            {
                if (words[1].StartsWith("Bit", StringComparison.Ordinal) && n is >= 1 and <= 7) return (byte)(n - 1);
                if (words[1].StartsWith("Byte", StringComparison.Ordinal))
                    switch (n)
                    {
                        case >= 1 and <= 14: return ByteSizes[n - 1];
                        case >= 15 and <= 248: return (byte)(n + 6);
                    }
            }
            throw new DownloadException($"Unknown size “{size}” of a group object.");
        }

        private static int PriorityBits(string priority) => priority switch { "" or "Low" => 3, "High" => 1, "Alert" => 2, "System" => 0, _ => throw new DownloadException($"Unknown priority “{priority}” of a group object.") };

        /// <summary>A table as System B has it: 1 addresses, 2 associations, 3 group objects.</summary>
        public byte[] Table(int number)
        {
            ushort[] words = number switch
            {
                1 => [(ushort)Addresses.Count, .. Addresses],
                2 => [(ushort)Associations.Count, .. Associations.SelectMany(a => new[] { (ushort)a.Address, (ushort)a.Object })],
                3 => ObjectTable(),
                _ => throw new ArgumentOutOfRangeException(nameof(number)),
            };
            return [.. words.SelectMany(w => new[] { (byte)(w >> 8), (byte)w })];
        }

        private ushort[] ObjectTable()
        {
            var table = new ushort[(Objects.Count == 0 ? 0 : Objects[^1].Number) + 1];
            table[0] = (ushort)(table.Length - 1);
            foreach (var o in Objects)
            {
                if (!o.IsUsed) continue;
                if (o.Number < 1) throw new DownloadException("The application program has a group object with the number 0.");
                var bits = PriorityBits(o.Priority) << 8 | SizeCode(o.Size);
                // An object without a group address has nobody to talk to.
                if (o.Flags.HasFlag(GroupFlags.Communication) && o.Groups.Count > 0) bits |= 1 << 10;
                foreach (var (f, bit) in new[] { (GroupFlags.Read, 11), (GroupFlags.Write, 12), (GroupFlags.ReadOnInit, 13), (GroupFlags.Transmit, 14), (GroupFlags.Update, 15) })
                    if (o.Flags.HasFlag(f)) bits |= 1 << bit;
                table[o.Number] = (ushort)bits;
            }
            return table;
        }

        /// <summary>The place of a table of the program, with how much it may hold.</summary>
        internal (ImagePart Part, int At, int Most)? Place(string table)
        {
            var e = Static.Elements().FirstOrDefault(e => e.Name.LocalName == table);
            if ((string?)e?.Attribute("CodeSegment") is not { } id || !_parts.TryGetValue(id, out var part)) return null;
            return (part, (int?)e!.Attribute("Offset") ?? 0, (int?)e.Attribute("MaxEntries") ?? int.MaxValue);
        }

        private void PutTables()
        {
            if (Place("AddressTable") is not { } addresses || Place("AssociationTable") is not { } links || Place("ComObjectTable") is not { } objects) throw new DownloadException("The application program does not define the location of its tables.");
            if (Addresses.Count > Math.Min(addresses.Most, 254)) throw new DownloadException($"Too many group addresses: {Addresses.Count}, maximum {Math.Min(addresses.Most, 254)}.");
            if (Associations.Count > Math.Min(links.Most, 255)) throw new DownloadException($"Too many links to group addresses: {Associations.Count}, maximum {Math.Min(links.Most, 255)}.");
            // The individual address is counted too; it comes behind the number, and stays as it is.
            addresses.Part.Put(addresses.At, [(byte)(Addresses.Count + 1)]);
            addresses.Part.Leave(addresses.At + 1, 2);
            addresses.Part.Put(addresses.At + 3, [.. Addresses.SelectMany(a => new[] { (byte)(a >> 8), (byte)a })]);
            links.Part.Put(links.At, [(byte)Associations.Count, .. Associations.SelectMany(a => new[] { (byte)a.Address, (byte)a.Object })]);
            // What lies behind the last entry of a table does not matter to anyone, up to the end of the table. Where that is, only a
            // program tells that says how much the table may hold. Without it the bytes behind may be anything, and they stay.
            void End((ImagePart Part, int At, int Most) table, int head, int count)
            {
                if (table.Most == int.MaxValue) return;
                var (from, to) = (table.At + head + 2 * count, Math.Min(table.Part.Data.Length, table.At + head + 2 * table.Most));
                if (to > from) table.Part.Leave(from, to - from);
            }
            End(addresses, 3, Addresses.Count);
            End(links, 1, Associations.Count);
            foreach (var (part, _, _) in new[] { addresses, links, objects }) part.HasTable = true;
            // The number, a pointer to the flags, and for each object a pointer to its value, its settings and its size. BIM M112 has pointers of two bytes, the older ones of one.
            var pointer = Model == "BimM112" ? 2 : 1;
            var known = Objects.ToDictionary(o => o.Number);
            var count = Math.Max(objects.Part.Data[objects.At], Objects.Count == 0 ? 0 : Objects[^1].Number + 1);
            for (var n = 0; n < count; n++)
            {
                var at = objects.At + 1 + pointer + (pointer + 2) * n + pointer;
                if (at >= objects.Part.Data.Length) throw new DownloadException($"No memory for group object {n}.");
                var was = objects.Part.Data[at];
                // The table may have places for objects that the program does not tell of.
                var o = known.GetValueOrDefault(n) ?? new(n, false, [], "", "", GroupFlags.None);
                var bits = o.IsUsed ? was & 0x20 | PriorityBits(o.Priority) | (int)(o.Flags & ~GroupFlags.ReadOnInit) : was;
                // An object without a group address has nobody to talk to.
                if (o.Groups.Count == 0) bits &= ~(int)GroupFlags.Communication;
                objects.Part.Put(at, o.IsUsed ? [(byte)bits, SizeCode(o.Size)] : [(byte)bits]);
            }
        }

        private void ReadParameters(Shown shown, DeviceValues values)
        {
            var types = Program.Xml.Descendants().Where(e => e.Name.LocalName == "ParameterType").ToDictionary(e => (string)e.Attribute("Id")!, e => e.Elements().FirstOrDefault());
            // Some overlap: they come in the order of the numbers of their references, and the last one counts.
            var puts = new List<(int Order, Action Put)>();
            foreach (var (part, scope) in Statics(shown))
            {
                string In(string id) => scope?.In(id) ?? id;
                var references = part.Elements().Where(e => e.Name.LocalName == "ParameterRefs").Elements().ToLookup(e => (string?)e.Attribute("RefId") ?? "", e => (string)e.Attribute("Id")!);
                (string Value, bool IsUsed, bool IsHidden, int Order, string Reference) Of(XElement p)
                {
                    var own = references[(string)p.Attribute("Id")!].ToList();
                    var used = own.Find(r => shown.ParameterSet.Contains(In(r))) ?? own.Find(r => shown.Given.Contains(In(r)));
                    // Nobody has thought of it: not the user, not the program. Then what the manufacturer has there stays.
                    var isHidden = used == null && !_hasHidden && (own.Exists(Program.Dynamic.IsEverShown) || own.Exists(Program.Dynamic.IsAssigned) && !own.Exists(r => values.ContainsKey(In(r)))) && (string?)p.Attribute("LegacyPatchAlways") is not ("true" or "1");
                    var reference = used ?? own.Find(r => values.ContainsKey(In(r))) ?? own.Find(r => Program.Dynamic.Reference(r)?.Attribute("Value") != null) ?? own.FirstOrDefault();
                    return (reference == null ? (string?)p.Attribute("Value") ?? "" : Program.Dynamic.Value(In(reference), values), used != null, isHidden,
                        reference != null && int.TryParse(reference[(reference.LastIndexOf('-') + 1)..], CultureInfo.InvariantCulture, out var order) ? order : 0, reference == null ? "" : In(reference));
                }
                bool IsTold(XElement p) => references.Contains((string)p.Attribute("Id")!) || (string?)p.Attribute("LegacyPatchAlways") is "true" or "1";
                // Many a device learns from such a number which of its channels the module is for. It must not be a wrong one.
                void Know(XElement p, string reference)
                {
                    if ((string?)p.Attribute("BaseValue") is not { } argument || values.ContainsKey(reference)) return;
                    Argument(argument, scope);
                    if (!Program.Dynamic.IsArgument(reference)) throw new DownloadException("a module argument is added to a value that is not the minimum of its type. This is not supported.");
                }
                void Put(XElement p, XElement memory, int bit, string value, bool isWritten, string reference)
                {
                    var id = (string?)memory.Attribute("CodeSegment") ?? "";
                    if (!_parts.TryGetValue(id, out var to)) throw new DownloadException($"Parameter {Program.Short((string)p.Attribute("Id")!)} is in {id}, which is missing in the application program.");
                    int Number(string name) => (int?)memory.Attribute(name) ?? 0;
                    var at = (Number("Offset") + Argument((string?)memory.Attribute("BaseOffset"), scope)) * 8 + Number("BitOffset") + bit;
                    var type = types.GetValueOrDefault((string?)p.Attribute("ParameterType") ?? "");
                    try
                    {
                        if (isWritten) Know(p, reference);
                        var size = Write(to, at, type, value, isWritten);
                        var end = (at + size + 7) / 8;
                        to.ParameterEnd = Math.Max(to.ParameterEnd, end);
                        if (end > to.Data.Length) throw new DownloadException($"exceeds the size of {to.Id} at {at / 8}.");
                    }
                    catch (Exception e) when (e is FormatException or OverflowException or DownloadException) { throw About(p, value, e); }
                }
                foreach (var e in part.Elements().Where(e => e.Name.LocalName == "Parameters").Elements())
                {
                    var memory = e.Elements().FirstOrDefault(c => c.Name.LocalName == "Memory");
                    if (memory == null) continue;
                    if (e.Name.LocalName == "Parameter" && IsTold(e))
                    {
                        var (value, _, isHidden, order, reference) = Of(e);
                        puts.Add((order, () => Put(e, memory, 0, value, !isHidden, reference)));
                    }
                    else if (e.Name.LocalName == "Union")
                    {
                        // Of the parameters that share the same place those in use are written, or else the usual one.
                        var all = e.Elements().Where(c => c.Name.LocalName == "Parameter" && IsTold(c)).Select(p => (Parameter: p, Of: Of(p))).ToList();
                        var isUsed = all.Exists(p => p.Of.IsUsed);
                        var usual = isUsed ? default : all.Find(p => (string?)p.Parameter.Attribute("DefaultUnionParameter") is "true" or "1");
                        if (usual.Parameter == null && all.Count == 1 && !isUsed) usual = all[0];
                        foreach (var (p, of) in all) puts.Add((of.Order, () => Put(p, memory, ((int?)p.Attribute("Offset") ?? 0) * 8 + ((int?)p.Attribute("BitOffset") ?? 0), of.Value, of.IsUsed || p == usual.Parameter && !of.IsHidden, of.Reference)));
                    }
                }
            }
            foreach (var (_, put) in puts.OrderBy(p => p.Order)) put();
        }

        /// <summary>What is wrong with a parameter, with its name and its value.</summary>
        private DownloadException About(XElement p, string value, Exception e) => new($"Parameter {Program.Short((string)p.Attribute("Id")!)} ({(string?)p.Attribute("Name")}), value “{value}”: {e.Message}");

        /// <summary>Writes a value, or only tells how many bits it would take.</summary>
        private int Write(ImagePart to, int at, XElement? type, string value, bool isWritten)
        {
            string? Read(string name) => (string?)type?.Attribute(name);
            var size = int.TryParse(Read("SizeInBit"), CultureInfo.InvariantCulture, out var s) ? s : 0;
            static ulong Whole(string text) => text.StartsWith('-') ? unchecked((ulong)long.Parse(text, CultureInfo.InvariantCulture)) : ulong.Parse(text, CultureInfo.InvariantCulture);
            void Number(ulong v)
            {
                if (!isWritten) return;
                if (_isLittleEndian && size > 8 && size % 8 == 0)
                    for (var i = 0; i < size; i += 8) to.Put(at + i, 8, v >> i & 0xFF);
                else to.Put(at, size, v);
            }
            void Bytes(byte[] bytes)
            {
                if (!isWritten) return;
                if (at % 8 != 0) throw new DownloadException("not aligned to a byte.");
                to.Put(at / 8, bytes);
            }
            switch (type?.Name.LocalName)
            {
                case "TypeNumber" or "TypeTime": Number(Whole(value)); return size;
                case "TypeRestriction":
                    if (Read("Base") == "BinaryValue") Bytes(Binary(type, value)); else Number(Whole(value));
                    return size;
                case "TypeText":
                    var text = (Program.TextEncoding ?? throw new DownloadException($"text encoding {Program.TextEncodingName} is not supported.")).GetBytes(value);
                    if (text.Length > size / 8) throw new DownloadException($"longer than {size / 8} bytes.");
                    Array.Resize(ref text, size / 8);
                    Bytes(text);
                    return size;
                case "TypeFloat":
                    var number = double.Parse(value, CultureInfo.InvariantCulture);
                    (size, var bits) = Read("Encoding") switch
                    {
                        "DPT 9" => (16, Float16(number)),
                        "IEEE-754 Single" => (32, BitConverter.SingleToUInt32Bits((float)number)),
                        "IEEE-754 Double" => (64, BitConverter.DoubleToUInt64Bits(number)),
                        var other => throw new DownloadException($"number format {other} is not supported."),
                    };
                    Number(bits);
                    return size;
                case "TypeIPAddress":
                    // Such an address has sixteen bytes. In which order a device keeps them is not known here.
                    if (Read("Version") == "IPv6") return isWritten ? throw new DownloadException("IPv6 addresses are not supported.") : 128;
                    // One with more or fewer than four bytes would lie over what comes after it, or leave a part of it as it was.
                    if (isWritten) Bytes(ValueFormat.Address(value) ?? throw new DownloadException("not a valid IPv4 address."));
                    return 32;
                case "TypeColor":
                    var color = ValueFormat.Color(value, Read("Space")) ?? throw new DownloadException("not a valid colour, for example FF8000.");
                    if (Read("Space") == "HSV") color = Hsv(color);
                    Bytes(color);
                    return color.Length * 8;
                case "TypeRawData" or "TypeRaw":
                    // How many bytes there are comes first.
                    var raw = Convert.FromBase64String(value);
                    raw = [(byte)(raw.Length >> 24), (byte)(raw.Length >> 16), (byte)(raw.Length >> 8), (byte)raw.Length, .. raw];
                    Bytes(raw);
                    return raw.Length * 8;
                case "TypeDate":
                    var day = DateOnly.Parse(value, CultureInfo.InvariantCulture);
                    Bytes([(byte)day.Day, (byte)day.Month, (byte)(day.Year % 100)]);
                    return 24;
                case "TypeNone" or "TypePicture" or null: return 0;
                case var other: throw new DownloadException($"value type {other} is not supported.");
            }
        }

        private static byte[] Binary(XElement type, string value) =>
            Convert.FromBase64String((string?)type.Elements().FirstOrDefault(e => (string?)e.Attribute("Value") == value)?.Attribute("BinaryValue") ?? throw new DownloadException("the application program has no binary value for it."));

        /// <summary>The number with two bytes that datapoint type 9 has: the smallest exponent that will do.</summary>
        private static ulong Float16(double v)
        {
            if (!(v is >= -671088.64 and <= 670760.96)) throw new DownloadException("outside of the range from -671088.64 to 670760.96.");
            var e = 0;
            var m = Math.Round(v * 100, MidpointRounding.AwayFromZero);
            while (m is > 2047 or < -2048) m = Math.Round(v * 100 / (1 << ++e), MidpointRounding.AwayFromZero);
            return (ulong)(e << 11 | (int)m & 0x87FF);
        }

        private static byte[] Hsv(byte[] rgb)
        {
            var (r, g, b) = (rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0);
            var (max, min) = (Math.Max(r, Math.Max(g, b)), Math.Min(r, Math.Min(g, b)));
            var d = max - min;
            var h = d == 0 ? 0 : max == r ? ((g - b) / d + 6) % 6 : max == g ? (b - r) / d + 2 : (r - g) / d + 4;
            static byte Scale(double v) => (byte)Math.Round(v * 255);
            return [Scale(h / 6), Scale(max == 0 ? 0 : d / max), Scale(max)];
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>The values that the project has for the parameters of a device, by the full identifiers of the references, and what the modules of the device were made with.</summary>
    public sealed class DeviceValues : Dictionary<string, string>
    {
        public DeviceValues() : this([]) { }
        public DeviceValues(IEnumerable<KeyValuePair<string, string>> values) : this(values, []) { }
        internal DeviceValues(IEnumerable<KeyValuePair<string, string>> values, ModuleArguments noted) : base(values) => Arguments = Noted = noted;

        /// <summary>The arguments that the project has for the instances of modules.</summary>
        internal ModuleArguments Noted { get; }
        /// <summary>The same, with those of modules that have come into use and are not in the project yet. An evaluation works them out.</summary>
        internal IReadOnlyDictionary<string, string> Arguments { get; set; }

        internal DeviceValues Copy() => new(this, Noted) { Arguments = Arguments };
        /// <summary>Whether everything in it is the same as in another one.</summary>
        public bool IsSame(DeviceValues other) => Same(this, other) && Same(Noted, other.Noted);
        private static bool Same(Dictionary<string, string> a, Dictionary<string, string> b) => a == b || a.Count == b.Count && a.All(v => b.TryGetValue(v.Key, out var other) && other == v.Value);
    }

    /// <summary>What the instances of modules were made with, by the identifiers that the arguments have there: MD-1_M-2_MI-1_A-3 is MD-1_A-3 of one instance.</summary>
    internal sealed class ModuleArguments : Dictionary<string, string>
    {
        /// <summary>The numbers that these have from each allocator, once somebody has asked.</summary>
        internal Dictionary<string, HashSet<long>>? Taken;
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>An instance of a module: the identifiers of its parts name the instance too.</summary>
    /// <param name="Definition">The module that it is made from.</param>
    /// <param name="Name">What stands in place of the definition in the identifiers: M-00FA_A-0001-10-ABCD_MD-1_M-2_MI-3.</param>
    /// <param name="Call">The element Module or SubModule that calls it, with the arguments.</param>
    /// <param name="Repeat">The element Repeat around the call, if there is one, and which of its turns this is.</param>
    public sealed record ModuleScope(string Definition, string Name, XElement Call, XElement? Repeat, int Turn, ModuleScope? Outer)
    {
        /// <summary>The identifier that a part of the definition has in this instance.</summary>
        public string In(string id) => id.StartsWith(Definition + "_", StringComparison.Ordinal) ? Name + id[Definition.Length..] : Outer?.In(id) ?? id;
    }

    /// <summary>Something that the dynamic part shows now: a channel, a block, a parameter, a group object, a separator.</summary>
    public sealed class ViewNode(XElement element, string id, ModuleScope? scope)
    {
        /// <summary>The element of the dynamic part.</summary>
        public XElement Element { get; } = element;
        public string Kind => Element.Name.LocalName;
        /// <summary>What it refers to, or else its own identifier. In a module it names the instance.</summary>
        public string Id { get; } = id;
        public ModuleScope? Scope { get; } = scope;
        public List<ViewNode> Children { get; } = [];
        /// <summary>The element Rename that is active for it, with another text.</summary>
        public XElement? Renamed { get; internal set; }
        public string? Read(string attribute) => (string?)Element.Attribute(attribute);
        public bool Is(string attribute) => Read(attribute) is "true" or "1";
        public IEnumerable<ViewNode> All => Children.SelectMany(c => c.All.Prepend(c));
        public override string ToString() => $"{Kind} {Id}";
    }

    /// <summary>What the dynamic part of an application program shows for the parameters of one device.</summary>
    public sealed class Shown
    {
        /// <param name="parameters">Where there is no program, only what the project has is known.</param>
        public Shown(IEnumerable<string> parameters, IEnumerable<string> objects) =>
            (Parameters, Objects) = ([.. parameters], [.. objects]);

        internal Shown(ViewNode root)
        {
            Root = root;
            var (parameters, objects, channels) = (new List<string>(), new List<string>(), new Dictionary<string, string>());
            Walk(root, null);
            (Parameters, Objects, Channels) = (parameters, objects, channels);

            void Walk(ViewNode at, string? channel)
            {
                foreach (var n in at.Children)
                    switch (n.Kind)
                    {
                        case "ParameterRefRef": parameters.Add(n.Id); break;
                        case "ComObjectRefRef":
                            objects.Add(n.Id);
                            if (channel == null) break;
                            // An object that is in several channels belongs to none of them.
                            if (!channels.TryAdd(n.Id, channel) && channels[n.Id] != channel) channels[n.Id] = "";
                            break;
                        case "Channel": ActiveChannels.Add(n.Id); Walk(n, n.Id); break;
                        default: Walk(n, channel); break;
                    }
            }
        }

        /// <summary>The channels and blocks with what is in them; nothing without the program.</summary>
        public ViewNode? Root { get; }
        public IReadOnlyList<string> Parameters { get; }
        public IReadOnlyList<string> Objects { get; }
        /// <summary>The channel of each group object that is in one.</summary>
        public IReadOnlyDictionary<string, string> Channels { get; } = new Dictionary<string, string>();
        /// <summary>All channels that are reached, those without group objects too.</summary>
        public HashSet<string> ActiveChannels { get; } = [];
        public HashSet<string> ParameterSet => _parameters ??= [.. Parameters];
        public HashSet<string> ObjectSet => _objects ??= [.. Objects];
        public HashSet<string> Given => _given ??= [.. Assignments.Select(a => a.Target)];
        private HashSet<string>? _parameters, _objects, _given;

        /// <summary>The conditions that are met, each in its instance of a module.</summary>
        internal HashSet<(XElement When, string? Module)> Whens { get; init; } = [];
        internal IReadOnlyList<Assignment> Assignments { get; init; } = [];
        /// <summary>The instances of modules that are in use, in their order.</summary>
        public IReadOnlyList<ModuleScope> Modules { get; init; } = [];
        /// <summary>What they were made with, and what those get that have just come into use.</summary>
        internal IReadOnlyDictionary<string, string> Arguments { get; init; } = new Dictionary<string, string>();
    }

    /// <summary>The value that a parameter takes when a condition comes to be met.</summary>
    internal sealed record Assignment(XElement? When, string? Module, string Target, string? Value, string? Source);

    public sealed partial class DynamicPart
    {
        private enum Kind { Other, Choose, Parameter, Object, Named, Assign, Rename, Module, Repeat }

        /// <summary>An element of the dynamic part, read once and walked many times.</summary>
        private sealed class Step
        {
            public required XElement Element;
            public Kind Kind;
            public string Id = "";
            public string? By;
            public Step[] Children = [];
            // Of a when.
            public Condition[]? Test;
            public bool IsDefault;
            // Of a module.
            public Given[] Given = [];
        }

        private readonly record struct Condition(string Operator, string Text, double? Number);

        /// <summary>What a module is called with: a number from an allocator, one that is counted on from an argument of the module around it, or a value.</summary>
        private sealed record Given(string Argument, string? Allocator, string? Base, string? Value);

        private sealed class Pass(DeviceValues values, Pass? before, HashSet<string>? seen)
        {
            public readonly DeviceValues Values = values;
            /// <summary>The parameters that the pass before has shown, and those that were shown at some time.</summary>
            public readonly HashSet<string>? Before = before?.Parameters, Seen = seen;
            public readonly HashSet<string>? AssignedBefore = before?.Targets;
            public readonly HashSet<string> Parameters = [], Targets = [];
            /// <summary>Only the last pass has to tell what is where.</summary>
            public bool Builds;
            public ViewNode? Root;
            public readonly HashSet<(XElement, string?)> Whens = [];
            public readonly List<Assignment> Assignments = [];
            public readonly Dictionary<string, XElement> Renames = [];
            public readonly List<ModuleScope> Modules = [];
            /// <summary>What the instances of modules were made with, and what those get that the project does not have yet.</summary>
            public IReadOnlyDictionary<string, string> Arguments => (IReadOnlyDictionary<string, string>?)_given ?? Values.Noted;
            private Dictionary<string, string>? _given;
            public void Give(string argument, string value) => (_given ??= new(Values.Noted))[argument] = value;
            public readonly Dictionary<string, HashSet<long>> Taken = [];
        }

        private readonly Dictionary<string, XElement> _parameters, _references;
        private readonly Dictionary<string, Step> _modules, _calls = [];
        private readonly Dictionary<string, (long First, long Last)> _allocators = [];
        private readonly Dictionary<string, long> _sizes = [];
        /// <summary>The parameters that get their number from an argument of their module, and what is added to it.</summary>
        private readonly Dictionary<string, (string Argument, long More)> _counted = [];
        private readonly HashSet<string> _everShown, _calculated, _assigned = [], _triggers = [];
        private readonly Step _dynamic;

        public DynamicPart(XElement program)
        {
            Program = program;
            var ns = program.Name.Namespace;
            _parameters = ById(program.Descendants(ns + "Parameter"));
            _references = ById(program.Descendants(ns + "ParameterRef"));
            _everShown = [];
            _calculated = [.. program.Descendants(ns + "ParameterCalculation").Descendants(ns + "ParameterRefRef").Select(e => (string?)e.Attribute("RefId")).OfType<string>()];
            _modules = [];
            foreach (var m in program.Descendants(ns + "ModuleDef"))
                if ((string?)m.Attribute("Id") is { } id && m.Element(ns + "Dynamic") is { } d) _modules[id] = Read(d);
            _dynamic = program.Element(ns + "Dynamic") is { } dynamic ? Read(dynamic) : new Step { Element = program };
            if (_modules.Count == 0) return;
            foreach (var (id, r) in _references)
                if (_parameters.GetValueOrDefault((string?)r.Attribute("RefId") ?? "") is { } p && (string?)p.Attribute("BaseValue") is { } argument && Whole(Own(id)) is { } value)
                    _counted[id] = (argument, value - (Least(program.Descendants(ns + "ParameterType").FirstOrDefault(t => (string?)t.Attribute("Id") == (string?)p.Attribute("ParameterType"))) ?? 0));
            foreach (var a in program.Descendants(ns + "Allocator")) if ((string?)a.Attribute("Id") is { } id) _allocators[id] = (Whole((string?)a.Attribute("Start")) ?? 0, Whole((string?)a.Attribute("maxInclusive")) ?? long.MaxValue);
            foreach (var a in program.Descendants(ns + "Argument")) if ((string?)a.Attribute("Id") is { } id && Whole((string?)a.Attribute("Allocates")) is { } size and > 0) _sizes[id] = size;
        }

        public XElement Program { get; }

        private static Dictionary<string, XElement> ById(IEnumerable<XElement> all)
        {
            var d = new Dictionary<string, XElement>();
            foreach (var e in all) if ((string?)e.Attribute("Id") is { } id) d[id] = e;
            return d;
        }

        private Step Read(XElement e)
        {
            var s = new Step { Element = e };
            (s.Kind, s.Id, s.By) = e.Name.LocalName switch
            {
                "choose" => (Kind.Choose, "", (string?)e.Attribute("ParamRefId") ?? ""),
                "ParameterRefRef" => (Kind.Parameter, (string?)e.Attribute("RefId") ?? "", null),
                "ComObjectRefRef" => (Kind.Object, (string?)e.Attribute("RefId") ?? "", null),
                "Assign" => (Kind.Assign, (string?)e.Attribute("TargetParamRefRef") ?? "", (string?)e.Attribute("SourceParamRefRef")),
                "Rename" => (Kind.Rename, (string?)e.Attribute("RefId") ?? "", null),
                "Module" or "SubModule" => (Kind.Module, (string?)e.Attribute("Id") ?? "", (string?)e.Attribute("RefId")),
                "Repeat" => (Kind.Repeat, (string?)e.Attribute("Id") ?? "", (string?)e.Attribute("ParameterRefId")),
                "Dynamic" or "when" => (Kind.Other, "", (string?)null),
                _ => (Kind.Named, (string?)e.Attribute("Id") ?? "", null),
            };
            if (s.Kind == Kind.Parameter) _everShown.Add(s.Id);
            if (s.Kind == Kind.Assign) _assigned.Add(s.Id);
            if (s.Kind is Kind.Choose or Kind.Repeat && s.By != null) _triggers.Add(s.By);
            if (s.Kind == Kind.Module)
            {
                s.Given = [.. e.Elements().Where(a => a.Name.LocalName is "NumericArg" or "TextArg").Select(a =>
                    new Given((string?)a.Attribute("RefId") ?? "", (string?)a.Attribute("AllocatorRefId"), (string?)a.Attribute("BaseValue"), (string?)a.Attribute("Value")))];
                _calls[s.Id] = s;
            }
            if (e.Name.LocalName == "when")
            {
                if ((string?)e.Attribute("test") is { Length: > 0 } test) s.Test = Parse(test);
                s.IsDefault = (string?)e.Attribute("default") is "true" or "1";
            }
            // The rows and columns of a table are no part of what is in it.
            if (e.HasElements && s.Kind is not Kind.Module) s.Children = [.. e.Elements().Where(c => c.Name.LocalName is not "Rows" and not "Columns").Select(Read)];
            return s;
        }

        /// <summary>The part of a program that a part of an instance of a module is made from: MD-1_M-2_MI-1_O-3 is made from MD-1_O-3.</summary>
        public static string Definition(string id) => id.Contains("_MI-", StringComparison.Ordinal) ? Instances().Replace(Inner().Replace(id, ""), "") : id;

        // A module in a module is called MD-1_M-2_MI-1_SM-3_M-1_MI-1, and its parts are defined as MD-1_SM-3_O-2.
        [GeneratedRegex(@"_M-\d+_MI-\d+(?=_|$)")] private static partial Regex Instances();
        [GeneratedRegex(@"(?<=_MD-\d+)_M-\d+_MI-\d+(?=_SM-)")] private static partial Regex Inner();

        /// <summary>The instance of a module that a reference is in, or nothing.</summary>
        internal static string Instance(string reference)
        {
            var at = reference.LastIndexOf("_MI-", StringComparison.Ordinal);
            return at < 0 ? "" : reference[..(reference.IndexOf('_', at + 1) is >= 0 and var end ? end : reference.Length)];
        }

        /// <summary>What stands for a part of a definition in the instance of a module that a reference is in, or in one around it.</summary>
        internal static string Beside(string reference, string definition)
        {
            for (var at = Instance(reference); at.Length > 0; at = at.LastIndexOf("_SM-", StringComparison.Ordinal) is >= 0 and var sub ? Instance(at[..sub]) : "")
                if (Definition(at) is var made && definition.StartsWith(made + "_", StringComparison.Ordinal)) return at + definition[made.Length..];
            return definition;
        }

        /// <summary>Whether there are values with which the user sees it, of whatever kind.</summary>
        public bool IsEverShown(string reference) => _everShown.Contains(Definition(reference));
        /// <summary>Whether the program itself gives it a value sometimes.</summary>
        public bool IsAssigned(string reference) => _assigned.Contains(Definition(reference));
        public bool Knows(string reference) => _references.ContainsKey(Definition(reference));
        public XElement? Reference(string reference) => _references.GetValueOrDefault(Definition(reference));
        public XElement? Parameter(string reference) => Reference(reference) is { } r && (string?)r.Attribute("RefId") is { } p ? _parameters.GetValueOrDefault(p) : null;

        /// <summary>The value of a parameter where the device has none of its own.</summary>
        /// <param name="values">Tells what the modules of the device were made with, for the parameters that get their number from there.</param>
        public string Default(string reference, DeviceValues? values = null)
        {
            var definition = Definition(reference);
            return values != null && _counted.TryGetValue(definition, out var c) && Count(c, values.Arguments.GetValueOrDefault(Beside(reference, c.Argument))) is { } number ? number : Own(definition);
        }

        private string Own(string definition) =>
            _references.GetValueOrDefault(definition) is not { } r ? "" : (string?)r.Attribute("Value") ?? ((string?)r.Attribute("RefId") is { } p && _parameters.TryGetValue(p, out var parameter) ? (string?)parameter.Attribute("Value") ?? "" : "");

        public string Value(string reference, DeviceValues values) => values.TryGetValue(reference, out var v) ? v : Default(reference, values);

        /// <summary>
        /// What an argument makes of the value of a parameter. The documentation of the SDK only says that the argument moves the value.
        /// In the programs of all makers that use it the value is the least one of its type, such as 1 of 1 to 64, and the conditions
        /// count from the argument itself: the first module has the argument 1, and 1 is what is asked for, not 2.
        /// </summary>
        private static string? Count((string Argument, long More) c, string? argument) => Whole(argument) is { } n ? (n + c.More).ToString(CultureInfo.InvariantCulture) : null;

        internal bool IsArgument(string reference) => _counted.TryGetValue(Definition(reference), out var c) && c.More == 0;

        private static long? Whole(string? text) => long.TryParse(text, CultureInfo.InvariantCulture, out var n) ? n : null;
        private static long? Least(XElement? type) => type?.Elements().FirstOrDefault() is not { } t ? null
            : t.Name.LocalName == "TypeRestriction" ? t.Elements().Select(e => Whole((string?)e.Attribute("Value"))).Min() : Whole((string?)t.Attribute("minInclusive"));

        /// <summary>What a module gets for an argument when it comes into use.</summary>
        /// <returns>Nothing when the program has no room for one more.</returns>
        private string? Next(Given given, ModuleScope? outer, Pass pass)
        {
            if (given.Allocator is { } allocator && _allocators.TryGetValue(allocator, out var room))
            {
                if (!pass.Taken.TryGetValue(allocator, out var taken)) pass.Taken[allocator] = taken = [.. (pass.Values.Noted.Taken ??= Taken(pass.Values.Noted)).GetValueOrDefault(allocator) ?? []];
                for (var n = room.First; n <= room.Last; n += _sizes.GetValueOrDefault(given.Argument, 1)) if (taken.Add(n)) return n.ToString(CultureInfo.InvariantCulture);
                return null;
            }
            if (given.Base is not { } from) return given.Value ?? "";
            return ((Whole(pass.Arguments.GetValueOrDefault(outer?.In(from) ?? from)) ?? 0) + (Whole(given.Value) ?? 0)).ToString(CultureInfo.InvariantCulture);
        }

        /// <summary>The numbers that are taken from each allocator. A module may be called in several places, and each of them can count for itself: the groups and the devices of a gateway.</summary>
        private Dictionary<string, HashSet<long>> Taken(ModuleArguments noted)
        {
            var all = new Dictionary<string, HashSet<long>>();
            foreach (var (id, value) in noted)
                if (Whole(value) is { } n && Instance(id) is { Length: > 0 } name && _calls.TryGetValue(Definition(name[..name.LastIndexOf("_MI-", StringComparison.Ordinal)]), out var call)
                    && Definition(id) is var argument && Array.Find(call.Given, g => g.Argument == argument)?.Allocator is { } allocator)
                    (all.TryGetValue(allocator, out var taken) ? taken : all[allocator] = []).Add(n);
            return all;
        }

        /// <param name="values">The values that the device has, by the full identifiers of the references.</param>
        public Shown Evaluate(DeviceValues values)
        {
            var last = Settle(values, Seen(values), true);
            if (last.Renames.Count > 0) foreach (var n in last.Root!.All) n.Renamed = last.Renames.GetValueOrDefault(n.Id);
            return new Shown(last.Root!) { Whens = last.Whens, Assignments = last.Assignments, Modules = last.Modules, Arguments = last.Arguments };
        }

        /// <summary>Repeats the evaluation until it shows the parameters that it takes for shown.</summary>
        private Pass Settle(DeviceValues values, HashSet<string>? seen, bool builds)
        {
            Pass? before = null;
            for (var i = 0; i < 8; i++)
            {
                var pass = new Pass(values, before, seen);
                Walk(_dynamic, pass, null, null, null);
                if (before != null && pass.Parameters.SetEquals(before.Parameters) && pass.Targets.SetEquals(before.Targets)) break;
                before = pass;
            }
            if (!builds) return before!;
            var last = new Pass(values, before, seen) { Builds = true, Root = new ViewNode(_dynamic.Element, "", null) };
            Walk(_dynamic, last, null, last.Root, null);
            return last;
        }

        // Replay assignments to include parameters that were visible only during evaluation.
        private HashSet<string>? Seen(DeviceValues values)
        {
            if (_assigned.Count == 0) return null;
            bool IsOwn(string reference) => Definition(reference) is var d && _assigned.Contains(d) && !_everShown.Contains(d);
            var now = new DeviceValues(values.Where(v => !IsOwn(v.Key)), values.Noted);
            var seen = new HashSet<string>();
            var done = new HashSet<(XElement, string?)>();
            for (var round = 0; round < 32; round++)
            {
                var pass = Settle(now, seen, true);
                now.Arguments = pass.Arguments;
                seen.UnionWith(pass.Parameters);
                var isChanged = false;
                foreach (var a in pass.Assignments)
                {
                    if (a.When == null || done.Contains((a.When, a.Module)) || !IsOwn(a.Target)) continue;
                    var value = a.Value ?? Value(a.Source ?? "", now);
                    if (Value(a.Target, now) == value) continue;
                    now[a.Target] = value;
                    isChanged = true;
                    if (_triggers.Contains(Definition(a.Target))) seen.UnionWith(Settle(now, seen, false).Parameters);
                }
                done.UnionWith(pass.Whens);
                if (!isChanged) break;
            }
            return seen;
        }

        private void Walk(Step at, Pass pass, ModuleScope? scope, ViewNode? node, XElement? when)
        {
            foreach (var s in at.Children)
            {
                ViewNode? Add()
                {
                    if (node == null) return null;
                    var n = new ViewNode(s.Element, scope?.In(s.Id) ?? s.Id, scope);
                    node.Children.Add(n);
                    return n;
                }
                switch (s.Kind)
                {
                    case Kind.Choose:
                        foreach (var w in Active(s, pass, scope))
                        {
                            if (pass.Builds) pass.Whens.Add((w.Element, scope?.Name));
                            Walk(w, pass, scope, node, w.Element);
                        }
                        break;
                    case Kind.Parameter: pass.Parameters.Add(scope?.In(s.Id) ?? s.Id); Add(); break;
                    case Kind.Assign:
                        pass.Targets.Add(scope?.In(s.Id) ?? s.Id);
                        if (pass.Builds) pass.Assignments.Add(new(when, scope?.Name, scope?.In(s.Id) ?? s.Id, (string?)s.Element.Attribute("Value"), s.By is { } by ? scope?.In(by) ?? by : null));
                        break;
                    case Kind.Rename: if (pass.Builds) pass.Renames[scope?.In(s.Id) ?? s.Id] = s.Element; break;
                    case Kind.Module: Module(s, null, 1, pass, scope, node); break;
                    case Kind.Repeat:
                        var count = s.By is { } parameter ? Value(parameter, scope, pass) : (string?)s.Element.Attribute("Count");
                        for (var i = 1; i <= (int.TryParse(count, out var n) ? Math.Min(n, 1000) : 0); i++)
                            foreach (var m in s.Children) if (m.Kind == Kind.Module) Module(m, s.Element, i, pass, scope, node);
                        break;
                    case Kind.Other: Walk(s, pass, scope, node, when); break;
                    case Kind.Object: Add(); break;
                    default: Walk(s, pass, scope, Add(), when); break;
                }
            }
        }

        private void Module(Step call, XElement? repeat, int turn, Pass pass, ModuleScope? outer, ViewNode? node)
        {
            if (call.By is not { } definition || !_modules.TryGetValue(definition, out var dynamic)) return;
            var scope = new ModuleScope(definition, (outer?.In(call.Id) ?? call.Id) + "_MI-" + turn.ToString(CultureInfo.InvariantCulture), call.Element, repeat, turn, outer);
            foreach (var g in call.Given)
                if (scope.In(g.Argument) is var id && !pass.Arguments.ContainsKey(id) && Next(g, outer, pass) is { } value) pass.Give(id, value);
            if (pass.Builds) pass.Modules.Add(scope);
            Walk(dynamic, pass, scope, node, null);
        }

        /// <summary>The value of a parameter while the evaluation is on its way.</summary>
        private string Value(string definition, ModuleScope? scope, Pass pass) =>
            pass.Values.TryGetValue(scope?.In(definition) ?? definition, out var v) ? v
            : _counted.TryGetValue(definition, out var c) && Count(c, pass.Arguments.GetValueOrDefault(scope?.In(c.Argument) ?? c.Argument)) is { } number ? number : Own(definition);

        private IEnumerable<Step> Active(Step choose, Pass pass, ModuleScope? scope)
        {
            var definition = choose.By!;
            var by = scope?.In(definition) ?? definition;
            var found = false;
            if (_references.ContainsKey(definition) && (pass.Before == null || pass.Before.Contains(by) || pass.Values.ContainsKey(by) || pass.Seen?.Contains(by) == true || pass.AssignedBefore!.Contains(by) || !_everShown.Contains(definition) && !_assigned.Contains(definition) || _calculated.Contains(definition) && !_assigned.Contains(definition)))
            {
                var value = Value(definition, scope, pass);
                double? number = double.TryParse(value, CultureInfo.InvariantCulture, out var n) ? n : null;
                foreach (var w in choose.Children)
                    if (w.Test != null && Matches(w.Test, value, number)) { found = true; yield return w; }
            }
            if (found) yield break;
            foreach (var w in choose.Children) if (w.Test == null && w.IsDefault) yield return w;
        }

        private static Condition[] Parse(string test) => [.. test.Split(' ', StringSplitOptions.RemoveEmptyEntries).Select(part =>
        {
            var op = Array.Find(["<=", ">=", "!=", "<", ">", "="], o => part.StartsWith(o, StringComparison.Ordinal));
            var text = op == null ? part : part[op.Length..];
            return new Condition(op ?? "=", text, double.TryParse(text, CultureInfo.InvariantCulture, out var n) ? n : null);
        })];

        private static bool Matches(Condition[] test, string value, double? number)
        {
            foreach (var (op, text, wanted) in test)
                if (number is { } v && wanted is { } w)
                {
                    if (op switch { "=" => v == w, "!=" => v != w, "<" => v < w, "<=" => v <= w, ">" => v > w, _ => v >= w }) return true;
                }
                else if (op == "=" && value == text || op == "!=" && value != text) return true;
            return false;
        }

        /// <summary>Whether a value meets one of the conditions of a test, such as "1 3 >=7".</summary>
        public static bool Matches(string test, string value) => Matches(Parse(test), value, double.TryParse(value, CultureInfo.InvariantCulture, out var n) ? n : null);
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>
    /// Computes the 8192-byte KNX group address filter table (65536 bits, 1 bit per group address)
    /// for a line coupler (A.L.0) or area/backbone coupler (A.0.0) in a project.
    /// </summary>
    public sealed class FilterTable
    {
        public const int Size = 8192;

        private FilterTable(ushort couplerAddress, byte[] bits, IReadOnlyList<ushort> routed) =>
            (CouplerAddress, Bits, RoutedAddresses) = (couplerAddress, bits, routed);

        /// <summary>The individual address of the coupler (A.L.0 or A.0.0).</summary>
        public ushort CouplerAddress { get; }
        /// <summary>8192-byte bitmask: bit (ga &amp; 7) of Bits[ga &gt;&gt; 3] is 1 when group address ga passes through this coupler.</summary>
        public byte[] Bits { get; }
        /// <summary>The sorted list of group addresses routed by this coupler.</summary>
        public IReadOnlyList<ushort> RoutedAddresses { get; }

        public bool Routes(ushort groupAddress) => (Bits[groupAddress >> 3] & (1 << (groupAddress & 7))) != 0;

        /// <summary>Returns the minimal prefix of the 8192-byte table containing all set bits (at least 1 byte if any bit is set, or 64 bytes minimum).</summary>
        public byte[] Compact(int minLength = 64)
        {
            var last = Bits.Length - 1;
            while (last >= 0 && Bits[last] == 0) last--;
            var length = Math.Max(minLength, last + 1);
            return Bits[..Math.Min(length, Size)];
        }

        /// <summary>True when a device element is a line coupler (A.L.0) or backbone/area coupler (A.0.0).</summary>
        public static bool IsCoupler(KnxProject file, XElement device)
        {
            var ns = file.Ns;
            var a = (int?)device.Ancestors(ns + "Area").FirstOrDefault()?.Attribute("Address");
            var l = (int?)device.Ancestors(ns + "Line").FirstOrDefault()?.Attribute("Address");
            var d = (int?)device.Attribute("Address");
            return a is > 0 && l is >= 0 && d == 0;
        }

        /// <summary>Calculates the KNX filter table for a coupler device in the project.</summary>
        public static FilterTable Of(KnxProject file, XElement coupler) => Of(file, [coupler])[coupler];

        /// <summary>The same for several couplers, with one look at the devices.</summary>
        public static Dictionary<XElement, FilterTable> Of(KnxProject file, IReadOnlyCollection<XElement> couplers)
        {
            var all = new Dictionary<XElement, FilterTable>();
            // Each installation of a project has its own addresses.
            foreach (var some in couplers.GroupBy(c => c.Ancestors(file.Ns + "Installation").FirstOrDefault() ?? file.Data))
            {
                var used = new Usage(file, some.Key);
                foreach (var c in some) all[c] = Of(file, c, used);
            }
            return all;
        }

        /// <summary>The group addresses of an installation, and which devices use them where.</summary>
        private sealed class Usage
        {
            /// <summary>By the identifier: the number, and whether every coupler lets it through.</summary>
            public Dictionary<string, (ushort Address, bool Unfiltered)> Groups { get; } = new(StringComparer.Ordinal);
            public Dictionary<string, List<(XElement Device, int Area, int Line)>> Places { get; } = new(StringComparer.Ordinal);

            public Usage(KnxProject file, XElement installation)
            {
                var ns = file.Ns;
                foreach (var ga in installation.Descendants(ns + "GroupAddress"))
                {
                    if ((string?)ga.Attribute("Id") is not { Length: > 0 } id) continue;
                    if (!ushort.TryParse((string?)ga.Attribute("Address"), CultureInfo.InvariantCulture, out var num)) continue;
                    Groups[id] = (num, (string?)ga.Attribute("Unfiltered") is "true" or "1");
                }

                static IEnumerable<string> LinksOf(XElement co) => (string?)co.Attribute("Links") is { } links
                    ? links.Split(' ', StringSplitOptions.RemoveEmptyEntries)
                    : co.Elements().Where(c => c.Name.LocalName == "Connectors").Elements()
                        .Where(c => c.Name.LocalName is "Send" or "Receive")
                        .Select(c => (string?)c.Attribute("GroupAddressRefId")).OfType<string>();
                string? ResolveId(string refId) => Groups.ContainsKey(refId) ? refId : (string?)file.Find(refId)?.Attribute("Id");

                foreach (var dev in installation.Descendants(ns + "DeviceInstance"))
                {
                    var da = Number(dev.Ancestors(ns + "Area").FirstOrDefault());
                    var dl = Number(dev.Ancestors(ns + "Line").FirstOrDefault());
                    if (da == null || dl == null || Number(dev) == null) continue;
                    foreach (var co in dev.Element(ns + "ComObjectInstanceRefs")?.Elements(ns + "ComObjectInstanceRef") ?? [])
                        foreach (var rawRef in LinksOf(co))
                            if (ResolveId(rawRef) is { Length: > 0 } refId && Groups.ContainsKey(refId))
                            {
                                if (!Places.TryGetValue(refId, out var at)) Places[refId] = at = [];
                                at.Add((dev, da.Value, dl.Value));
                            }
                }
            }
        }

        private static int? Number(XElement? e) => (int?)e?.Attribute("Address");

        private static FilterTable Of(KnxProject file, XElement coupler, Usage used)
        {
            var ns = file.Ns;
            var area = Number(coupler.Ancestors(ns + "Area").FirstOrDefault()) ?? 0;
            var line = Number(coupler.Ancestors(ns + "Line").FirstOrDefault()) ?? 0;
            var addr = Number(coupler) ?? 0;
            var couplerAddress = (ushort)(area << 12 | line << 8 | addr);
            var isAreaCoupler = area > 0 && line == 0;
            // Behind an area coupler is the whole area: its main line A.0.x as well as the lines below it.
            bool IsIn((XElement Device, int Area, int Line) p) => p.Area == area && (isAreaCoupler || p.Line == line);
            // What is used on both sides has to go through.
            bool IsOnBoth(string id) => used.Places.TryGetValue(id, out var at) && at.Any(p => p.Device != coupler && IsIn(p)) && at.Any(p => p.Device != coupler && !IsIn(p));

            // Manually added group addresses on the line (AdditionalGroupAddresses / GroupAddressRef).
            var forced = new HashSet<string>(StringComparer.Ordinal);
            if (coupler.Ancestors(ns + "Line").FirstOrDefault()?.Element(ns + "AdditionalGroupAddresses") is { } add)
                foreach (var r in add.Elements(ns + "GroupAddress"))
                    if ((string?)r.Attribute("Address") is { Length: > 0 } aText && ushort.TryParse(aText, CultureInfo.InvariantCulture, out var manualGa))
                        forced.Add($"#MANUAL:{manualGa}");

            var bits = new byte[Size];
            var routed = new SortedSet<ushort>();
            foreach (var (id, (num, unfiltered)) in used.Groups)
            {
                if (unfiltered || IsOnBoth(id))
                {
                    bits[num >> 3] |= (byte)(1 << (num & 7));
                    routed.Add(num);
                }
            }
            foreach (var m in forced)
            {
                var num = ushort.Parse(m["#MANUAL:".Length..], CultureInfo.InvariantCulture);
                bits[num >> 3] |= (byte)(1 << (num & 7));
                routed.Add(num);
            }

            return new(couplerAddress, bits, [.. routed]);
        }
    }
}

namespace AppHost.ProjectModel
{
    // The saved tree preserves channel and folder membership without the program.
    public static class GroupObjectTree
    {
        public static XElement? Build(Shown shown, string programId, XNamespace ns, bool withTexts = false)
        {
            if (shown.Root == null) return null;
            string Short(string id) => id.StartsWith(programId + "_", StringComparison.Ordinal) ? id[(programId.Length + 1)..] : id;

            var root = new XElement(ns + "GroupObjectTree");
            Fill(root, shown.Root);
            return root.HasAttributes || root.HasElements ? root : null;

            void Fill(XElement at, ViewNode from)
            {
                var (objects, nodes) = (new List<string>(), new List<XElement>());
                Collect(from);
                if (objects.Count > 0) at.SetAttributeValue("GroupObjectInstances", string.Join(' ', objects));
                if (nodes.Count > 0) at.Add(new XElement(ns + "Nodes", nodes));

                void Collect(ViewNode n)
                {
                    foreach (var c in n.Children)
                    {
                        if (c.Kind == "ComObjectRefRef") { if (Short(c.Id) is var o && !objects.Contains(o)) objects.Add(o); continue; }
                        var text = (string?)c.Renamed?.Attribute("Text") ?? c.Read("Text");
                        var type = c.Kind switch { "Channel" when !string.IsNullOrEmpty(text) => "Channel", "ParameterBlock" when c.Is("ShowInComObjectTree") => "Folder", _ => null };
                        if (type == null) { Collect(c); continue; }
                        var node = new XElement(ns + "Node", new XAttribute("Type", type), new XAttribute("RefId", Short(c.Id)), withTexts ? new XAttribute("Text", text ?? "") : null);
                        Fill(node, c);
                        // Folders without group objects are left out, channels are not.
                        if (type == "Channel" || node.HasElements || node.Attribute("GroupObjectInstances") != null) nodes.Add(node);
                    }
                }
            }
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>A change that can be taken back: several edits under one description.</summary>
    public sealed class HistoryStep(string description)
    {
        internal List<HistoryEdit> Edits { get; set; } = [];
        public string Description { get; set; } = description;
        public DateTime Time { get; } = DateTime.Now;
        /// <summary>What the clock of the history said when it began.</summary>
        internal long Began { get; set; }
        /// <summary>The number of what was done, by which those who follow know it. Nobody did when it is 0.</summary>
        internal int Number { get; set; }
        /// <summary>What it has taken back, when it is not work of its own.</summary>
        internal Taken? Taken { get; set; }
        /// <summary>What it is there to take back, the newest first. When others were faster it is taken back once more from this.</summary>
        internal Func<IReadOnlyList<Done>>? Source { get; init; }
        /// <summary>All that was done, whoever has done it. What of it was taken back before stays gone, also when it shows again now.</summary>
        internal Func<IEnumerable<Done>>? Before { get; init; }
        /// <summary>These are only some of the values that were set, and the rest stays.</summary>
        internal bool IsPart { get; init; }
    }

    /// <summary>What was taken back by something, and what counts again since then: the numbers of that.</summary>
    internal sealed record Taken(IReadOnlyList<int> Back, IReadOnlyList<int> Again)
    {
        public static readonly Taken Nothing = new([], []);
    }

    /// <summary>All that has happened to a project since the last time: a step, or taking some back, or something quiet.</summary>
    /// <param name="Back">Makes it as if it had never been there. Nothing else may have happened since.</param>
    /// <param name="Again">Does it once more after that, with what is there then. Nothing may be left of it.</param>
    /// <param name="IsTurn">Steps were taken back or done again.</param>
    /// <param name="IsNote">It only tells of the one before, and is worth nothing without that.</param>
    internal sealed record HistoryMove(string Description, Action Back, Action Again, bool IsTurn, bool IsNote)
    {
        /// <summary>What it has done, to take it back when it is not the last one any more.</summary>
        public required Func<Done> Done { get; init; }
    }

    /// <summary>What was done at once, by one who works in the project.</summary>
    /// <param name="Clock">What the clock of the history said before it, or after it when somebody else has done it.</param>
    /// <param name="Number">All that is done has a number, one after the other. What is done once more gets a new one.</param>
    /// <param name="IsWork">It is not only the way back from something, or to it again.</param>
    internal sealed record Done(IReadOnlyList<HistoryEdit> Edits, long Clock, int Number, bool IsWork, Taken Taken);

    /// <summary>What has become of something that was taken back or done again after others had worked on the project.</summary>
    /// <param name="Description">What it was.</param>
    /// <param name="IsGone">Nothing is left of it.</param>
    /// <param name="Texts">What is another now than one would expect, and why.</param>
    /// <param name="IsTurn">Something was taken back or done again. Otherwise it was new, and has met what others had done at the same moment.</param>
    public sealed record HistoryNews(string Description, bool IsGone, IReadOnlyList<string> Texts, bool IsTurn)
    {
        /// <summary>All of it for the user.</summary>
        public string Text => $"{Description}: {(!IsGone ? "" : !IsTurn ? "not applied. " : Texts.Count == 0 ? "no effect, all of it was changed since." : "no effect. ")}{string.Join(" ", Texts)}".TrimEnd();
    }

    /// <summary>Records every change of the documents that it watches.</summary>
    public sealed class History
    {
        private readonly List<HistoryStep> _undo = [], _redo = [];
        private readonly Stack<HistoryStep> _open = [];
        private Mode _mode;
        /// <summary>All since the last time that something was told, for those who follow.</summary>
        private readonly List<HistoryEdit> _since = [];
        /// <summary>What is really done of the step that is taken back or done again now.</summary>
        private List<HistoryEdit>? _doing;
        /// <summary>It is put right just now what has come out of that and the work of others. That is no part of the step.</summary>
        private bool _isRepairing;
        // Something is done once more as it was, and not taken back or done again by the user.
        private bool _isAgain, _hasStep, _isQuietNow, _isTelling;
        /// <summary>Somebody else does something, and it is written down to be taken back one day.</summary>
        private bool _isKeeping;

        private enum Mode { Recorded, Quiet, Turning, Silent }

        public IReadOnlyList<HistoryStep> Undoable => _undo;
        public IReadOnlyList<HistoryStep> Redoable => _redo;
        /// <summary>Raised after each edit: the changed object, the element around it, and what happened.</summary>
        public event Action<XObject, XElement?, XObjectChange>? Edited;
        /// <summary>Raised when the lists of steps have changed.</summary>
        public event Action? Changed;
        /// <summary>Raised when something that was taken back or done again has met what others have done.</summary>
        public event Action<HistoryNews>? Met;

        /// <summary>Whether someone follows what happens, with the next three.</summary>
        public bool IsFollowed { get; set { field = value; IsShared |= value; } }
        /// <summary>Somebody has followed at some time, so others may have gone on from what was done here.</summary>
        internal bool IsShared { get; private set; }
        /// <summary>Raised when some changes are complete.</summary>
        internal event Action<HistoryMove>? Settled;
        /// <summary>Raised when all that was done since the last time is as if it had not been.</summary>
        public event Action? Discarded;
        /// <summary>Raised before steps are taken back or done again.</summary>
        internal event Action? Turning;
        /// <summary>Raised when steps were taken back or done again. What is changed then goes with it, but is no part of a step.</summary>
        internal event Action? Turned;
        /// <summary>Raised when a step was done once more after others: what it had changed before, what it has changed now, and whether it was an undo or a redo.</summary>
        internal event Action<Done, Done, bool>? Remade;
        /// <summary>Tells which marks of devices are off that a step has to do with. It is the last one now, and will be done once more.</summary>
        internal Func<IReadOnlyList<HistoryEdit>, IReadOnlySet<(string Device, string Mark)>>? AsksWhatIsOff;
        /// <summary>What was off after the step that is done once more now, when it was done the first time.</summary>
        internal IReadOnlySet<(string Device, string Mark)>? WasOff { get; private set; }
        /// <summary>Goes on when something comes from elsewhere that a step does not know of, such as what a device was loaded with. The time of the day may go back.</summary>
        internal long Clock { get; set; }
        /// <summary>When the step began that is taken back or done again now; before that, when the first one of them did.</summary>
        internal long Since { get; private set; }
        /// <summary>Raised before a step begins that lies in no other.</summary>
        internal event Action? Beginning;
        /// <summary>Raised before such a step ends well. What is changed then still belongs to it.</summary>
        internal event Action? Completing;
        /// <summary>Raised when the last open step has ended, in whichever way.</summary>
        public event Action? Closed;
        /// <summary>Raised for each step that was done here, taken back or done again, with its description.</summary>
        internal event Action<string>? Told;
        /// <summary>What is changed now belongs to a step, and can be taken back.</summary>
        internal bool IsRecording => _mode == Mode.Recorded;
        /// <summary>A step is being taken back or done again.</summary>
        internal bool IsTurning => _mode == Mode.Turning;
        /// <summary>What is changed now belongs to no step.</summary>
        internal bool IsQuiet => _mode == Mode.Quiet;
        /// <summary>Something is made as if it had not been.</summary>
        internal bool IsSilent => _mode == Mode.Silent;
        /// <summary>Who does what is changed now, when it is somebody else.</summary>
        internal string? Author { get; private set; }
        /// <summary>The number of what is done now.</summary>
        internal int Number { get; private set; } = 1;
        /// <summary>Steps are taken back that are not the last ones, or that others have made. Nobody knows then what was loaded in between.</summary>
        internal bool IsTakingBack { get; private set; }
        /// <summary>The number of the round that something is done in. These only go up.</summary>
        internal int Round { get; private set; }
        internal void BeginRound() => (Round, _isRepairing) = (Round + 1, false);
        /// <summary>Knows how a step goes together with what others have done. Without it a step is turned as it was made.</summary>
        internal Meeting? Meeting { get; set; }

        /// <summary>Where the element was that is removed just now, counted among its siblings.</summary>
        public int RemovedAt { get; private set; }
        /// <summary>The value that something had which has got another one just now.</summary>
        internal string? Old { get; private set; }
        /// <summary>What is set now takes the place of a value that nobody knew of who has made the step.</summary>
        internal bool IsOver { get; private set; }
        /// <summary>Tells whether somebody else has set a value since a time.</summary>
        internal Func<XElement, XName, long, bool>? IsNewSince { get; set; }
        private bool _isOver;
        private long? _late;
        /// <summary>What is done now was decided before, see <see cref="Late"/>.</summary>
        internal bool IsLate => _late != null;

        /// <summary>The time in the project. It goes on when somebody else does something.</summary>
        public long Time => Clock;

        /// <summary>
        /// Does something that was decided before, such as to write a text that somebody began to type at that time. They have not seen
        /// the values that others have set since. So both are told, as when they set the same at the same moment.
        /// </summary>
        /// <param name="since">What <see cref="Time"/> was then.</param>
        public void Late(long since, Action work)
        {
            var before = _late;
            _late = since;
            try { work(); } finally { _late = before; }
        }
        private XElement? _removedFrom, _copy;
        private XNode? _next;
        /// <summary>What was taken out of something that is deleted, and from where.</summary>
        private (XNode Part, XElement Around, XNode? Next)? _loose;

        public void Watch(XDocument d)
        {
            d.Changing += Changing;
            d.Changed += Done;
        }

        private void Changing(object? sender, XObjectChangeEventArgs e)
        {
            if (_asksLater) Ask();
            var x = (XObject)sender!;
            if (e.ObjectChange == XObjectChange.Value) Old = x switch { XAttribute a => a.Value, XText t => t.Value, _ => null };
            else if (e.ObjectChange == XObjectChange.Remove && x.Parent is { } parent)
            {
                (_removedFrom, _next, _copy) = (parent, (x as XNode)?.NextNode, null);
                if (x is not XElement part) return;
                if (IsFollowed) RemovedAt = part.ElementsBeforeSelf().Count();
                if (_mode != Mode.Silent) _copy = ProjectParts.CopyOf(part);
                ProjectParts.Leave(part, parent);
            }
        }

        private void Done(object? sender, XObjectChangeEventArgs e)
        {
            var x = (XObject)sender!;
            var around = e.ObjectChange == XObjectChange.Remove ? _removedFrom : x.Parent;
            HistoryEdit? made = null;
            IsOver = _isOver || _late is { } since && x is XAttribute late && around != null && IsNewSince?.Invoke(around, late.Name, since) == true;
            if (around != null && (_mode == Mode.Recorded || _mode != Mode.Silent && KeepsAll))
            {
                made = (e.ObjectChange, x) switch
                {
                    (XObjectChange.Value, XAttribute a) => new ValueEdit(around, a.Name, Old, a.Value) { IsOver = IsOver },
                    (XObjectChange.Value, XText t) => new TextEdit(t, Old!, t.Value),
                    (XObjectChange.Add, XAttribute a) => new ValueEdit(around, a.Name, null, a.Value) { IsOver = IsOver },
                    (XObjectChange.Add, XNode n) => new PartEdit(around, n, n.NextNode, true, ProjectParts.CopyOf(n)) { Was = _loose is { } l && l.Part == n ? (l.Around, l.Next) : null },
                    (XObjectChange.Remove, XAttribute a) => new ValueEdit(around, a.Name, a.Value, null) { IsOver = IsOver },
                    (XObjectChange.Remove, XNode n) => new PartEdit(around, n, _next, false, _copy),
                    _ => null,
                };
                if (made != null) Record(made);
            }
            var isStep = made != null && _mode == Mode.Recorded && _open.Count == 0;
            if (made != null && _mode == Mode.Recorded && !isStep) _open.Peek().Edits.Add(made);
            Count++;
            Edited?.Invoke(x, around, e.ObjectChange);
            // A change by itself is a step, and the step is told of when the change is.
            if (isStep) Push("", made!);
        }

        /// <summary>Grows with each edit.</summary>
        internal int Count { get; private set; }

        /// <summary>Something that belongs to no step is done once more, since others were faster.</summary>
        internal bool IsQuietAgain => _isAgain && !_hasStep;

        /// <summary>Whether all that happens is written down, and not only what a step needs.</summary>
        private bool KeepsAll => IsFollowed || _isKeeping || IsShared && _mode == Mode.Turning;

        /// <summary>What has happened since the last time that something was told.</summary>
        internal IReadOnlyList<HistoryEdit> Recent => _since;

        private void Record(HistoryEdit made)
        {
            if (_mode == Mode.Silent) return;
            made.IsQuiet = _mode == Mode.Turning ? _isQuietNow : _mode != Mode.Recorded;
            made.Round = Round;
            if (KeepsAll) _since.Add(made);
            if (_mode == Mode.Turning && !_isRepairing) _doing?.Add(made);
        }

        /// <summary>Takes in something that was done elsewhere and can be taken back.</summary>
        public void Add(string description, Action undo, Action redo) => Add(description, new ForeignEdit(undo, redo));

        internal void Add(string description, HistoryEdit made)
        {
            if (_asksLater) Ask();
            Count++;
            Record(made);
            if (_mode != Mode.Recorded) return;
            if (_open.Count > 0) _open.Peek().Edits.Add(made); else Push(description, made);
        }

        /// <summary>Changes that are no part of the history.</summary>
        public void Quietly(Action work)
        {
            var isWhole = _mode == Mode.Recorded && _open.Count == 0;
            As(Mode.Quiet, work);
            if (isWhole) Settle("");
        }

        /// <summary>Changes that somebody else has made. When they cannot be done to the end, nothing of them stays.</summary>
        internal Done Quietly(string author, Action work)
        {
            var start = _since.Count;
            (Author, _isKeeping) = (author, true);
            try { As(Mode.Quiet, work); }
            catch { Refuse(start); throw; }
            finally { (Author, _isKeeping) = (null, false); }
            var done = _since[start..];
            _since.RemoveRange(start, done.Count);
            return new(done, Clock, Number++, true, Taken.Nothing);
        }

        private void As(Mode mode, Action what)
        {
            var before = _mode;
            _mode = mode;
            try { what(); } finally { _mode = before; }
        }

        /// <summary>Why the user may not change anything now; null when they may.</summary>
        internal Func<string?>? Forbids { get; set; }
        /// <summary>Why nothing may be changed now, as in a session where the user may only look; null when they may.</summary>
        public string? Forbidden => Forbids?.Invoke();

        /// <exception cref="ValueException">Nothing may be changed now.</exception>
        private void Ask() { if (_mode == Mode.Recorded && Forbidden is { } why) throw new ValueException(why); }

        public bool IsOpen(HistoryStep step) => _open.Contains(step);
        /// <summary>The step that edits belong to now.</summary>
        public HistoryStep? Current => _open.TryPeek(out var s) ? s : null;

        /// <summary>The step that is open need not change anything, so it is only asked with its first change.</summary>
        private bool _asksLater;

        /// <summary>Begins a step; all edits until its end belong to it. Steps may lie in each other.</summary>
        /// <param name="isTrial">All of it is taken back at the end. So it can be done where nothing may be changed too.</param>
        /// <param name="asksLater">Nobody knows yet whether it will change anything. So where nothing may be changed the first change is refused, and not the step.</param>
        public HistoryStep Begin(string description, bool isTrial = false, bool asksLater = false)
        {
            if (_open.Count == 0)
            {
                if (!isTrial && !asksLater) Ask();
                _asksLater = asksLater;
                Beginning?.Invoke();
            }
            else if (_asksLater) Ask();
            var s = new HistoryStep(description) { Began = Clock };
            _open.Push(s);
            return s;
        }

        public void Commit(HistoryStep step)
        {
            if (_open.LastOrDefault() == step) Completing?.Invoke();
            Close(step);
            if (_open.Count > 0) { _open.Peek().Edits.AddRange(step.Edits); return; }
            if (step.Edits.Count == 0) Settle(""); else Push(step);
            Closed?.Invoke();
        }

        /// <summary>Ends a step and takes back what was done in it.</summary>
        public void Discard(HistoryStep step)
        {
            Close(step);
            // Something came from elsewhere while it was open, and that is not taken back with it.
            var isOld = step.Began < Clock;
            if (isOld) { Since = step.Began; Turning?.Invoke(); }
            As(Mode.Silent, () => { foreach (var e in Reversed(step.Edits)) Exactly(e); });
            if (IsFollowed)
            {
                var gone = step.Edits.ToHashSet();
                _since.RemoveAll(gone.Contains);
            }
            if (isOld) { _isQuietNow = true; As(Mode.Turning, () => Turned?.Invoke()); if (!IsFollowed) _since.Clear(); }
            if (_open.Count > 0) return;
            if (_since.Count == 0) { Meeting?.Forget(Number++); Discarded?.Invoke(); } else Settle("");
            Closed?.Invoke();
        }

        private void Close(HistoryStep step)
        {
            if (!_open.Contains(step)) throw new InvalidOperationException("This step has ended already.");
            while (_open.Peek() != step) Commit(_open.Peek());
            _open.Pop();
            if (_open.Count == 0) _asksLater = false;
        }

        /// <summary>One step for all that a piece of work does; nothing remains of it when it fails.</summary>
        public T Do<T>(string description, Func<T> work)
        {
            var s = Begin(description);
            T result;
            try { result = work(); }
            catch { Discard(s); throw; }
            Commit(s);
            return result;
        }

        public void Do(string description, Action work) => Do(description, () => { work(); return 0; });

        private void Push(string description, HistoryEdit edit)
        {
            var step = new HistoryStep(description) { Began = Clock };
            step.Edits.Add(edit);
            Push(step);
        }

        private void Push(HistoryStep step)
        {
            HistoryStep[] lost = [.. _redo];
            _undo.Add(step);
            _redo.Clear();
            Tell(step.Description, Settle(step.Description, step, lost));
        }

        private void Tell(string description, bool stays)
        {
            _isTelling = true;
            try { if (stays) Told?.Invoke(description); else Discarded?.Invoke(); }
            finally { _isTelling = false; }
            Changed?.Invoke();
        }

        private static List<HistoryEdit> Reversed(IReadOnlyList<HistoryEdit> edits)
        {
            var all = new List<HistoryEdit>(edits.Count);
            for (var i = edits.Count - 1; i >= 0; i--) all.Add(edits[i].Reversed);
            return all;
        }

        /// <summary>Does what an edit says, when all is as it was then.</summary>
        internal void Exactly(HistoryEdit edit)
        {
            // The files of products are read anew when they come back.
            XElement Here(XElement e) => e.Document != null && Meeting?.At(e) is { } now ? now : e;
            switch (edit)
            {
                case ValueEdit v: SetOver(Here(v.Of), v.Name, v.To, v.IsOver && _isAgain); break;
                case TextEdit t: t.Of.Value = t.To; break;
                case PartEdit { HasCome: false } p:
                    if (p.Part.Parent != null) (p.Part is XElement gone ? Here(gone) : p.Part).Remove();
                    p.Return();
                    break;
                case PartEdit p:
                    var around = Here(p.Around);
                    if (p.Part.Parent == around) break;
                    Loosen(p.Part);
                    if (p.Next?.Parent == around) p.Next.AddBeforeSelf(p.Part); else if (p.Part is XElement part && around != p.Around) ProjectParts.Place(around, part); else around.Add(p.Part);
                    break;
                // Of the files of products that others bring nobody keeps what was there before. So what has come stays.
                case FileEdit { From: null, To: null }: break;
                case FileEdit f: Meeting!.SetFile(f.Name, f.To); break;
                case ForeignEdit f: f.Do(); Count++; Record(f.Copied()); break;
            }
        }

        /// <summary>Takes something out of where it is, to put it elsewhere at once.</summary>
        internal void Loosen(XNode part)
        {
            _loose = part.Parent is { Document: null } dead ? (part, dead, part.NextNode) : null;
            if (part.Parent != null) part.Remove();
        }

        /// <param name="isOver">The value takes the place of one that nobody knew of who has made the step.</param>
        internal void SetOver(XElement of, XName name, string? value, bool isOver)
        {
            _isOver = isOver;
            try { of.SetAttributeValue(name, value); } finally { _isOver = false; }
        }

        /// <summary>Whether an edit belongs to a step that is done once more now, or to none.</summary>
        internal void Begin(HistoryEdit edit) { if (_isAgain) _isQuietNow = edit.IsQuiet; }

        /// <summary>From now on it is put right what has come out of a step and the work of others. That belongs to the step only when it is done once more.</summary>
        internal void BeginRepairs() { if (_isAgain) _isQuietNow = !_hasStep; else _isRepairing = true; }

        /// <summary>What is done now belongs to the step in any case, for it follows from that alone.</summary>
        internal void EndRepairs() => _isRepairing = false;

        /// <summary>Some steps that go from one list into the other, the last one first, and what was in them before that.</summary>
        private sealed class Moved(List<HistoryStep> from, List<HistoryStep> to, List<HistoryStep> steps, bool isForward)
        {
            private readonly (List<HistoryEdit> Edits, int Number)[] _before = [.. steps.Select(s => (s.Edits, s.Number))];
            public readonly List<HistoryStep> From = from, To = to, Steps = steps;
            public readonly bool IsForward = isForward;
            /// <summary>Those that went with all that was in them.</summary>
            public readonly HashSet<HistoryStep> Whole = [];

            /// <summary>It brings back something that was work.</summary>
            public bool IsWork => IsForward && Steps.Exists(s => s.Taken == null);

            /// <summary>What is taken back with it, and what counts again.</summary>
            public IEnumerable<(int Number, bool IsGone)> Words()
            {
                foreach (var s in Steps)
                {
                    var (back, again) = (s.Taken?.Back ?? [], s.Taken?.Again ?? []);
                    foreach (var n in IsForward ? again : back) yield return (n, false);
                    if (!Whole.Contains(s)) continue;
                    foreach (var n in IsForward ? back : again) yield return (n, true);
                    // Several may have been done again at once.
                    if (!IsForward && s.Number > 0 && !From.Exists(o => o.Number == s.Number)) yield return (s.Number, true);
                }
            }

            /// <summary>What is still there of them.</summary>
            public Moved Again() => new(From, To, [.. Steps.Where(From.Contains)], IsForward);

            public void Back()
            {
                for (var i = Steps.Count - 1; i >= 0; i--)
                {
                    if (To.LastIndexOf(Steps[i]) is var at and >= 0) To.RemoveAt(at);
                    From.Add(Steps[i]);
                    (Steps[i].Edits, Steps[i].Number) = _before[i];
                }
            }
        }

        /// <summary>Tells those who follow of all that has happened since the last time.</summary>
        /// <param name="step">The step that it was.</param>
        /// <param name="lost">What could have been done again before that step.</param>
        /// <param name="moved">Or the steps that were taken back or done again.</param>
        /// <returns>Whether it stays. Those who follow may have made it as if it had not been.</returns>
        private bool Settle(string description, HistoryStep? step = null, HistoryStep[]? lost = null, Moved? moved = null)
        {
            if (!IsFollowed || _since.Count == 0) return true;
            var (stays, done, off) = (true, Take(step?.Began ?? Clock), (IReadOnlySet<(string, string)>?)null);
            Settled?.Invoke(new(description, Back, Again, moved != null, _isTelling) { Done = () => done });
            return stays;

            // All that has happened gets its number.
            Done Take(long began)
            {
                var (number, isWork) = (Number++, moved?.IsWork ?? step?.Taken == null);
                // When nothing is left to do, nobody hears of it.
                var words = _since.Count == 0 ? [] : moved?.Words() ?? (step?.Taken is { } t ? [.. t.Again.Select(n => (n, false)), .. t.Back.Select(n => (n, true))] : []);
                var all = new Done([.. _since], began, number, isWork, Meeting?.Note(number, isWork, words) ?? Taken.Nothing);
                if (step != null) step.Number = number;
                if (moved is { IsForward: true }) foreach (var s in moved.Steps) s.Number = number;
                _since.Clear();
                return all;
            }

            void Back()
            {
                stays = false;
                off = step != null || moved != null ? AsksWhatIsOff?.Invoke(done.Edits) : null;
                Meeting?.Forget(done);
                As(Mode.Silent, () => { foreach (var e in Reversed(done.Edits)) Exactly(e); });
                if (step != null && _undo.LastIndexOf(step) is var at and >= 0) { _undo.RemoveAt(at); _redo.AddRange(lost!); }
                moved?.Back();
            }

            void Again()
            {
                WasOff = off;
                // One of them may not have come again itself.
                if (moved != null) Turn(moved = moved.Again());
                // What was done of it the first time does not tell why, and what others have changed since then has to stay as it would have then.
                else if (step?.Source != null) TakeBack(step);
                else
                {
                    (_isAgain, _hasStep) = (true, step != null);
                    try
                    {
                        As(Mode.Turning, () =>
                        {
                            Since = done.Clock;
                            Turning?.Invoke();
                            if (Meeting is { } m) m.Do(done.Edits, false, done.Clock); else foreach (var e in done.Edits) { Begin(e); Exactly(e); }
                            _isQuietNow = true;
                            Turned?.Invoke();
                        });
                    }
                    finally { _isAgain = false; }
                }
                WasOff = null;
                if (Meeting?.IsRefused == true || step?.Source != null && _since.TrueForAll(e => e.IsQuiet))
                {
                    Refuse(0);
                    moved?.Back();
                    moved = moved != null ? new(moved.From, moved.To, [], moved.IsForward) : null;
                    Discarded?.Invoke();
                }
                // What it was done to may be another now, and that is what taking it back has to lead to.
                var before = done;
                done = Take(Clock);
                if (step != null || moved != null) Remade?.Invoke(before, done, moved != null);
                stays = done.Edits.Count > 0;
                if (step != null)
                {
                    step.Began = done.Clock;
                    step.Edits = [.. done.Edits.Where(e => !e.IsQuiet)];
                    if (step.Edits.Count > 0) { lost = [.. _redo]; _undo.Add(step); _redo.Clear(); }
                }
                News(description, step != null ? step.Edits.Count == 0 : moved != null && done.Edits.Count == 0, moved != null || step?.Source != null);
                if (step != null || moved != null) Changed?.Invoke();
            }
        }

        /// <summary>Makes what has happened since then as if it had not been.</summary>
        private void Refuse(int start)
        {
            As(Mode.Silent, () => { foreach (var e in Reversed(_since[start..])) Exactly(e); });
            _since.RemoveRange(start, _since.Count - start);
            Meeting?.Forget(Number++);
        }

        private void News(string description, bool isGone, bool isTurn = true)
        {
            if (Meeting?.TakeNews() is { } texts && (isGone || texts.Count > 0)) Met?.Invoke(new(description, isGone, texts, isTurn));
        }

        /// <summary>Takes some steps from one list and does or undoes them into the other.</summary>
        private void Turn(Moved m)
        {
            if (m.Steps.Count == 0) return;
            _isQuietNow = true;
            As(Mode.Turning, () =>
            {
                Since = m.Steps.Min(s => s.Began);
                Turning?.Invoke();
                Meeting?.Begin();
                List<HistoryEdit> Way(HistoryStep s) => m.IsForward ? s.Edits : Reversed(s.Edits);
                for (var i = 0; i < m.Steps.Count; i++)
                {
                    var s = m.Steps[i];
                    Since = s.Began;
                    m.From.RemoveAt(m.From.LastIndexOf(s));
                    var (wanted, next) = (Way(s), i + 1);
                    if (IsShared && Meeting is { } others)
                    {
                        var done = _doing = [];
                        try { others.Do(wanted, !m.IsForward, s.Began, m.Steps.Skip(next).SelectMany(Way)); } finally { (_doing, _isRepairing) = (null, false); }
                        // The way back leads from what was really done. When that is nothing, there is no way back.
                        s.Edits = m.IsForward ? done : Reversed(done);
                        if (others.IsWhole) m.Whole.Add(s);
                        if (done.Count == 0) continue;
                    }
                    else foreach (var e in wanted) Exactly(e);
                    m.To.Add(s);
                }
                Turned?.Invoke();
            });
        }

        /// <summary>Who has taken something back, or null when it stands.</summary>
        internal string? TakenBackBy(int number) => Meeting?.TakenBackBy(number);

        /// <summary>Takes something back that is not the last step here, or that others have done. What was built on it since stays. That is a step of its own.</summary>
        /// <param name="all">What it is, the newest first.</param>
        /// <param name="before">All that was done, whoever has done it.</param>
        /// <param name="isPart">These are only some of the values that were set, and the rest of the step stays.</param>
        /// <returns>False when nothing could be taken back.</returns>
        internal bool TakeBack(string description, Func<IReadOnlyList<Done>> all, Func<IEnumerable<Done>>? before = null, bool isPart = false)
        {
            if (_open.Count > 0) throw new InvalidOperationException("A step is still open.");
            Ask();
            var step = new HistoryStep(description) { Source = all, Before = before, IsPart = isPart };
            TakeBack(step);
            step.Edits = [.. _since.Where(e => !e.IsQuiet)];
            step.Began = Clock;
            var isDone = Meeting!.IsRefused != true && step.Edits.Count > 0;
            if (isDone) Push(step); else { Refuse(0); Discarded?.Invoke(); }
            News(description, !isDone);
            return isDone;
        }

        /// <summary>Takes back what a step is there for, with what is there now.</summary>
        private void TakeBack(HistoryStep step)
        {
            var all = step.Source!();
            (_isAgain, _hasStep, IsTakingBack) = (true, true, true);
            try
            {
                As(Mode.Turning, () =>
                {
                    Since = all.Min(d => d.Clock);
                    Turning?.Invoke();
                    step.Taken = Meeting!.TakeBack(all, step.Before?.Invoke() ?? [], step.IsPart, d =>
                    {
                        Since = d.Clock;
                        var way = Reversed(d.Edits);
                        foreach (var e in way) e.IsQuiet = false;
                        return way;
                    });
                    _isQuietNow = true;
                    Turned?.Invoke();
                });
            }
            finally { (_isAgain, IsTakingBack) = (false, false); }
        }

        public void Undo() => Back(_undo.Count - 1);
        public void UndoTo(HistoryStep step) => Back(_undo.IndexOf(step));

        private void Back(int first)
        {
            if (first < 0) return;
            Move(_undo, _redo, _undo.Count - first, false);
        }

        public void Redo() => Forward(_redo.Count - 1);
        public void RedoTo(HistoryStep step) => Forward(_redo.IndexOf(step));

        private void Forward(int last)
        {
            if (last < 0) return;
            Move(_redo, _undo, _redo.Count - last, true);
        }

        private void Move(List<HistoryStep> from, List<HistoryStep> to, int count, bool isForward)
        {
            Ask();
            var description = $"{(isForward ? "Redo" : "Undo")} {from[^1].Description}".TrimEnd();
            var (start, moved) = (_since.Count, new Moved(from, to, [.. from.AsEnumerable().Reverse().Take(count)], isForward));
            Turn(moved);
            var isGone = !moved.Steps.Any(to.Contains);
            if (Meeting?.IsRefused == true)
            {
                Refuse(start);
                moved.Back();
                Tell(description, false);
            }
            else
            {
                if (!IsFollowed) _since.Clear();
                Tell(description, _open.Count > 0 || Settle(description, moved: moved));
            }
            News(description, isGone);
        }

        public void Clear()
        {
            _undo.Clear();
            _redo.Clear();
            Changed?.Invoke();
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>One change of a project. Turned round, it takes the change back.</summary>
    internal abstract class HistoryEdit
    {
        /// <summary>It belongs to no step.</summary>
        public bool IsQuiet { get; set; }
        /// <summary>When several things were taken back at once, that was done in rounds, one after the other. It goes in rounds as well the other way.</summary>
        public int Round { get; set; }
        /// <summary>It is the way back from something that was taken back before, as far as that shows again only now.</summary>
        public bool IsRest { get; set; }
        public abstract HistoryEdit Reversed { get; }
        /// <summary>The same once more, for another step or for none.</summary>
        public HistoryEdit Copied() => (HistoryEdit)MemberwiseClone();
    }

    /// <summary>An attribute has got another value. Null stands for none.</summary>
    internal sealed class ValueEdit(XElement of, XName name, string? from, string? to) : HistoryEdit
    {
        public readonly XElement Of = of;
        public readonly XName Name = name;
        public readonly string? From = from, To = to;
        /// <summary>It took the place of a value that somebody else had set at the same moment. Whoever has made it did not know of that.</summary>
        public bool IsOver { get; init; }
        public override HistoryEdit Reversed => new ValueEdit(Of, Name, To, From) { IsQuiet = IsQuiet, Round = Round };
    }

    /// <summary>A part has come into another one, or has gone from it.</summary>
    /// <param name="next">What stands behind it there.</param>
    /// <param name="copy">What it was like at that moment. There is none of the things that people make and look for, see <see cref="ProjectParts.CopyOf"/>.</param>
    internal sealed class PartEdit(XElement around, XNode part, XNode? next, bool hasCome, XElement? copy = null) : HistoryEdit
    {
        public readonly XElement Around = around;
        public readonly XNode Part = part;
        public readonly XNode? Next = next;
        public readonly bool HasCome = hasCome;
        public readonly XElement? Copy = copy;
        /// <summary>It was taken out of something that had been deleted together with it, and goes back into that on the way back. That may come again some time.</summary>
        public (XElement Around, XNode? Next)? Was { get; init; }
        public override HistoryEdit Reversed => new PartEdit(Around, Part, Next, !HasCome, Copy) { IsQuiet = IsQuiet, Round = Round, Was = Was };

        /// <summary>Puts it back into what was deleted with it, when it is nowhere else.</summary>
        public void Return()
        {
            if (HasCome || Was is not { } was || Part.Parent != null || was.Around.Document != null) return;
            if (was.Next?.Parent == was.Around) was.Next.AddBeforeSelf(Part); else was.Around.Add(Part);
        }
    }

    /// <summary>A text was changed where it stands.</summary>
    internal sealed class TextEdit(XText of, string from, string to) : HistoryEdit
    {
        public readonly XText Of = of;
        public readonly string From = from, To = to;
        public override HistoryEdit Reversed => new TextEdit(Of, To, From) { IsQuiet = IsQuiet, Round = Round };
    }

    /// <summary>A file of the archive has got other contents. Null stands for no file.</summary>
    internal sealed class FileEdit(string name, byte[]? from, byte[]? to) : HistoryEdit
    {
        public readonly string Name = name;
        public readonly byte[]? From = from, To = to;
        public override HistoryEdit Reversed => new FileEdit(Name, To, From) { IsQuiet = IsQuiet, Round = Round };
    }

    /// <summary>Something that neither the documents nor the archive tell of.</summary>
    internal sealed class ForeignEdit(Action undo, Action redo) : HistoryEdit
    {
        public void Do() => redo();
        public override HistoryEdit Reversed => new ForeignEdit(redo, undo) { IsQuiet = IsQuiet, Round = Round };
    }
}

namespace AppHost.ProjectModel
{
    using System.Net;
    using System.Net.Sockets;

    /// <summary>The settings of a router or another device in an IP network that belong to the project, and not to the program of the device.</summary>
    public static class IpSettings
    {
        private const string Flag = "MediumConfigLoaded";
        public static readonly IPAddress UsualMulticast = IPAddress.Parse("224.0.23.12");
        private const byte UsualTtl = 16;

        private static string? Read(XElement? e, string name) => (string?)e?.Attribute(name);

        /// <summary>Whether a device gets its IP settings from the project. The product tells it; some manufacturers do it with parameters of their own.</summary>
        public static bool IsFor(KnxProject file, XElement device) =>
            HasNetwork(file, device) && file.ProgramOf(device)?.Xml is { } program && Read(program, "IPConfig") != "Custom"
            // BCU 1 has no properties.
            && Read(program, "MaskVersion") is not ("MV-0010" or "MV-0011" or "MV-0012" or "MV-0013");

        private static bool HasNetwork(KnxProject file, XElement device) =>
            file.FindProduct(Read(device, "ProductRefId"))?.Ancestors().FirstOrDefault(e => e.Name.LocalName == "Hardware") is { } hardware && Read(hardware, "IsIPEnabled") is "true" or "1";

        private static bool HasToolKey(KnxProject file, XElement device) => Read(device.Element(file.Ns + "Security"), "ToolKey") is { Length: > 0 };

        /// <summary>The key that all routers of an installation share.</summary>
        public static byte[]? KeyOf(XElement installation)
        {
            var key = new byte[16];
            return Convert.TryFromBase64String(Read(installation, "IPRoutingBackboneKey") ?? "", key, out var n) && n == key.Length ? key : null;
        }

        /// <summary>Whether a device passes telegrams on over the IP network, or listens to these: a router, or a device on an IP line.</summary>
        private static bool Routes(KnxProject file, XElement device) => HasNetwork(file, device) && Read(file.ProgramOf(device)?.Xml, "MaskVersion") is { } mask
            && (mask.StartsWith("MV-5", StringComparison.Ordinal) || (mask.StartsWith("MV-09", StringComparison.Ordinal) || mask == "MV-2920") && FilterTable.IsCoupler(file, device));

        /// <summary>
        /// Whether the routers of an installation talk secured with each other. When the project leaves it open, they do once
        /// all of them can: a single one without the key would be cut off.
        /// </summary>
        public static bool IsRoutingSecured(KnxProject file, XElement installation)
        {
            if (KeyOf(installation) == null || Read(installation, "IPRoutingBackboneSecurity") == "Off") return false;
            if (Read(installation, "IPRoutingBackboneSecurity") == "On") return true;
            var common = Common(installation);
            var all = installation.Descendants(file.Ns + "DeviceInstance").Where(d => Routes(file, d) && Routing(file, d).Address.Equals(common)).ToList();
            return all.Count > 0 && all.All(d => HasToolKey(file, d));
        }

        private static IPAddress Common(XElement installation) => IPAddress.TryParse(Read(installation, "IPRoutingMulticastAddress"), out var a) ? a : UsualMulticast;

        /// <summary>With which address the routers of the network talk to each other: that of the line, where it is one in the IP network, or that of the backbone.</summary>
        private static (IPAddress Address, byte Ttl) Routing(KnxProject file, XElement device)
        {
            var line = device.Ancestors().FirstOrDefault(e => e.Name.LocalName == "Line");
            // A router belongs to the line below it, and its network is the one above.
            if (line != null && Read(device, "Address") == "0")
                line = Read(line, "Address") == "0" ? null : line.Parent!.Elements().FirstOrDefault(l => l.Name.LocalName == "Line" && Read(l, "Address") == "0");
            if (line != null && !IsIp(line)) line = null;
            var installation = device.Ancestors().FirstOrDefault(e => e.Name.LocalName == "Installation");
            string? Setting(string name) => Read(line, name) is { Length: > 0 } own ? own : Read(installation, name);
            return (IPAddress.TryParse(Setting("IPRoutingMulticastAddress"), out var a) && a.AddressFamily == AddressFamily.InterNetwork ? a : UsualMulticast,
                int.TryParse(Setting("MulticastTTL"), CultureInfo.InvariantCulture, out var ttl) ? (byte)Math.Clamp(ttl, 1, 255) : UsualTtl);
        }

        /// <summary>Whether the medium of a line is the IP network.</summary>
        public static bool IsIp(XElement line) => (Read(line, "MediumTypeRefId") ?? Read(line.Elements().FirstOrDefault(e => e.Name.LocalName == "Segment"), "MediumTypeRefId")) == "MT-5";

        /// <summary>Marks the devices whose IP settings a step has changed. The mark belongs to the step, so that undo takes it back.</summary>
        internal static void Watch(KnxProject file)
        {
            var touched = new HashSet<XElement>();
            // One more router, or one secured more, may change how all of them talk.
            var secured = new List<(XElement Installation, bool IsSecured)>();
            file.History.Beginning += () => { touched.Clear(); secured = Secured(file); };
            file.History.Edited += (x, around, _) => { if (file.History.Current != null && Place(x, around) is { } place) touched.Add(place); };
            file.History.Completing += () =>
            {
                foreach (var (i, was) in secured) if (i.Document != null && IsRoutingSecured(file, i) != was) touched.Add(i);
                foreach (var t in touched.ToList()) foreach (var d in Marked(file, t)) KnxProject.Changed(d, Flag);
                touched.Clear();
            };
        }

        /// <summary>The installations that have a key for routing, and whether their routers use it.</summary>
        internal static List<(XElement Installation, bool IsSecured)> Secured(KnxProject file) =>
            [.. file.Data.Descendants(file.Ns + "Installation").Where(i => KeyOf(i) != null).Select(i => (i, IsRoutingSecured(file, i)))];

        /// <summary>The device, the line or the installation whose IP settings something is, or that it lies in; null when it is something else.</summary>
        internal static XElement? Place(XObject x, XElement? around)
        {
            var place = (x as XAttribute)?.Parent ?? around;
            var name = x switch { XAttribute a => a.Name.LocalName, XElement e => e.Name.LocalName, _ => "" };
            return place?.Name.LocalName switch
            {
                "DeviceInstance" => name is "Name" or "IPConfig" or "AdditionalAddresses",
                "IPConfig" => name is "Assign" or "IPAddress" or "SubnetMask" or "DefaultGateway",
                "AdditionalAddresses" => true,
                "Address" => place.Parent?.Name.LocalName == "AdditionalAddresses",
                "Installation" or "Line" => name is "IPRoutingMulticastAddress" or "MulticastTTL" or "IPRoutingBackboneKey" or "IPRoutingBackboneSecurity" or "IPRoutingLatencyTolerance",
                _ => false,
            } ? place : null;
        }

        /// <summary>The devices that get the settings of such a place, and are marked as if they had them.</summary>
        internal static List<XElement> Marked(KnxProject file, XElement place)
        {
            var one = place.AncestorsAndSelf(file.Ns + "DeviceInstance").FirstOrDefault();
            // The lines have their routers on other lines.
            var all = one != null ? [one] : (place.AncestorsAndSelf(file.Ns + "Installation").FirstOrDefault() ?? place).Descendants(file.Ns + "DeviceInstance");
            return [.. all.Where(d => d.Attribute(Flag) != null && IsFor(file, d))];
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>The files of a project (.knxproj) or of a product database (.knxprod), read when they are first asked for.</summary>
    public sealed class KnxArchive : IDisposable
    {
        private readonly Lock _lock = new();
        private readonly ZipArchive _zip;
        private readonly Dictionary<string, Func<Stream>> _entries = new(StringComparer.OrdinalIgnoreCase);
        private readonly Dictionary<string, XDocument> _documents = new(StringComparer.OrdinalIgnoreCase);
        private readonly Dictionary<string, byte[]?> _changed = new(StringComparer.OrdinalIgnoreCase); // null: deleted

        private KnxArchive(string path, byte[] source)
        {
            (Path, _zip) = (path, Unpack(source));
            foreach (var e in _zip.Entries)
            {
                var name = NameOf(e);
                if (IsProtected(name)) throw new InvalidDataException("Expected an unprotected project.");
                if (!name.EndsWith('/')) _entries[name] = e.Open;
            }
        }

        private static ZipArchive Unpack(byte[] source) =>
            new(new MemoryStream(source, false), ZipArchiveMode.Read, false, CodePagesEncodingProvider.Instance.GetEncoding(437));
        private static string NameOf(ZipArchiveEntry e) => e.FullName.Replace('\\', '/').TrimStart('/');

        /// <summary>The data of a project with a password are an archive in the archive, P-0123.zip.</summary>
        internal static bool IsProtected(string name) => name.StartsWith("P-", StringComparison.OrdinalIgnoreCase) && name.EndsWith(".zip", StringComparison.OrdinalIgnoreCase) && !name.Contains('/');

        public string? Path { get; internal set; }
        public IEnumerable<string> Names
        {
            get { lock (_lock) return [.. _entries.Keys.Concat(_changed.Keys).Distinct(StringComparer.OrdinalIgnoreCase).Where(HasUnlocked)]; }
        }

        public static KnxArchive Open(string path) => new(System.IO.Path.GetFullPath(path), File.ReadAllBytes(path));

        private bool HasUnlocked(string name) => _changed.TryGetValue(name, out var c) ? c != null : _entries.ContainsKey(name);

        public bool Has(string name) { lock (_lock) return HasUnlocked(name); }

        public byte[]? Read(string name)
        {
            lock (_lock)
            {
                if (_changed.TryGetValue(name, out var c))
                {
                    if (c == null || !_documents.TryGetValue(name, out var changed)) return c;
                    var written = new MemoryStream();
                    Write(changed, written);
                    return written.ToArray();
                }
                if (!_entries.TryGetValue(name, out var e)) return null;
                using var s = e();
                var m = new MemoryStream();
                s.CopyTo(m);
                return m.ToArray();
            }
        }

        /// <summary>A file of XML, always the same object, so that changes to it are kept and saved.</summary>
        public XDocument? Document(string name)
        {
            lock (_lock)
            {
                if (_documents.TryGetValue(name, out var d)) return d;
                if (_changed.TryGetValue(name, out var c) && c == null || c == null && !_entries.ContainsKey(name)) return null;
                using var s = c != null ? new MemoryStream(c, false) : _entries[name]();
                return _documents[name] = Read(s);
            }
        }

        internal static XDocument Read(Stream s)
        {
            using var r = XmlReader.Create(s, new XmlReaderSettings { DtdProcessing = DtdProcessing.Prohibit, IgnoreWhitespace = true });
            return XDocument.Load(r);
        }

        /// <summary>The attributes of the first element of a name. Only the beginning of the file is read, because a program may have many megabytes.</summary>
        /// <returns>Null when there is no such file, or no such element.</returns>
        public IReadOnlyDictionary<string, string>? Attributes(string name, string element)
        {
            lock (_lock)
            {
                if (_documents.ContainsKey(name) || _changed.ContainsKey(name))
                    return Document(name)?.Descendants().FirstOrDefault(e => e.Name.LocalName == element)?.Attributes().Where(a => !a.IsNamespaceDeclaration).ToDictionary(a => a.Name.LocalName, a => a.Value);
                if (!_entries.TryGetValue(name, out var open)) return null;
                using var s = open();
                using var r = XmlReader.Create(s, new XmlReaderSettings { DtdProcessing = DtdProcessing.Prohibit, IgnoreWhitespace = true });
                while (r.Read())
                {
                    if (r.NodeType != XmlNodeType.Element || r.LocalName != element) continue;
                    var all = new Dictionary<string, string>();
                    while (r.MoveToNextAttribute()) if (r.Prefix != "xmlns" && r.Name != "xmlns") all[r.LocalName] = r.Value;
                    return all;
                }
                return null;
            }
        }

        /// <summary>Raised when a file has come, gone or got other contents as a whole: its name, and the document that was read from it.</summary>
        public event Action<string, XDocument?>? Replaced;

        public void Write(string name, byte[] data)
        {
            XDocument? old;
            lock (_lock) { _documents.Remove(name, out old); _changed[name] = data; }
            Replaced?.Invoke(name, old);
        }

        public void Write(string name, XDocument d)
        {
            XDocument? old;
            lock (_lock) { _documents.TryGetValue(name, out old); _documents[name] = d; _changed[name] = []; }
            Replaced?.Invoke(name, old);
        }

        public void Delete(string name)
        {
            XDocument? old;
            lock (_lock) { _documents.Remove(name, out old); _changed[name] = null; }
            Replaced?.Invoke(name, old);
        }

        /// <summary>The name of the file that a document was read from.</summary>
        public string? NameOf(XDocument d) { lock (_lock) return _documents.FirstOrDefault(n => n.Value == d).Key; }
        /// <summary>Tells that a document was changed and has to be written anew.</summary>
        public void Touch(string name) { lock (_lock) if (_documents.ContainsKey(name)) _changed[name] = []; }

        public static void Write(XDocument d, Stream to)
        {
            // Use CRLF for markup and preserve line endings inside text values.
            using var w = XmlWriter.Create(to, new XmlWriterSettings { Indent = true, NewLineChars = "\r\n", NewLineHandling = NewLineHandling.Entitize, Encoding = new System.Text.UTF8Encoding(true) });
            XmlText.Clean(d).Save(w);
        }

        /// <param name="keep">Whether the archive belongs to that file from now on.</param>
        public void Save(string path, bool keep = true)
        {
            var temp = path + ".new";
            using (var to = File.Create(temp)) Save(to, CompressionLevel.Optimal);
            SharedFile.Replace(path, temp);
            if (keep) Path = System.IO.Path.GetFullPath(path);
        }

        public void Save(Stream to, CompressionLevel level)
        {
            lock (_lock)
                Pack(to, level, Names, (name, s) =>
                {
                    if (_changed.TryGetValue(name, out var data))
                    {
                        if (_documents.TryGetValue(name, out var d)) Write(d, s); else s.Write(data);
                    }
                    else { using var from = _entries[name](); from.CopyTo(s); }
                });
        }

        private static void Pack(Stream to, CompressionLevel level, IEnumerable<string> names, Action<string, Stream> copy)
        {
            using var z = new ZipArchive(to, ZipArchiveMode.Create, true);
            foreach (var name in names)
            {
                using var s = z.CreateEntry(name, level).Open();
                copy(name, s);
            }
        }

        public void Dispose() { lock (_lock) _zip.Dispose(); }
    }
}

namespace AppHost.ProjectModel
{
    public sealed partial class KnxProject
    {
        /// <summary>A file that comes into the archive, changes or goes, as a part of the history.</summary>
        public void SetFile(string name, byte[]? data)
        {
            var old = Archive.Read(name);
            if (data == null) Archive.Delete(name); else Archive.Write(name, data);
            IsChanged = true;
            History.Add("", new FileEdit(name, old, data));
        }

        /// <summary>Where the data lie that an app keeps with a device.</summary>
        /// <param name="id">The identifier of their element.</param>
        public string BinaryFile(string id) => $"{Id}/BinaryData/{id}.dat";

        /// <summary>The identifier of the element that a file with such data belongs to; null for any other file.</summary>
        internal string? DataOf(string file) => BinaryFile("|").Split('|') is [var first, var last] && file.StartsWith(first, StringComparison.OrdinalIgnoreCase) && file.EndsWith(last, StringComparison.OrdinalIgnoreCase) ? file[first.Length..^last.Length] : null;

        /// <summary>Whether a file belongs to the products, or to KNX itself, and not to the project.</summary>
        internal static bool IsOfProducts(string file) => file.StartsWith("M-", StringComparison.OrdinalIgnoreCase) || file == "knx_master.xml";

        /// <summary>Whether a file is the project itself, as P-0001/0.xml. Such a one changes by its parts, and never as a whole. What a user has added lies deeper.</summary>
        internal static bool IsOfProject(string file) => file.StartsWith("P-", StringComparison.OrdinalIgnoreCase) && file.EndsWith(".xml", StringComparison.OrdinalIgnoreCase) && file.AsSpan().Count('/') == 1;

        /// <summary>Brings a file of the products again, after somebody else may have brought it too. What is there stays.</summary>
        internal void Bring(string file, byte[] data)
        {
            if (!Archive.Has(file)) { SetFile(file, data); return; }
            var isMaster = file == "knx_master.xml";
            // A program or a picture never changes.
            if (!isMaster && file.Split('/')[^1] is not ("Hardware.xml" or "Catalog.xml" or "Baggages.xml")) return;
            using var s = new MemoryStream(data, false);
            var root = KnxArchive.Read(s).Root!;
            if (!isMaster)
            {
                var there = Archive.Document(file)!;
                Watch(there);
                Join(there.Root!, root);
            }
            else if ((int?)root.Elements().First().Attribute("Version") > (int?)Master.Attribute("Version")) SetFile(file, data);
        }

        /// <summary>Adds what is missing; elements with the same name and identifier are the same.</summary>
        internal static void Join(XElement to, XElement from)
        {
            static string Key(XElement e) => e.Name.LocalName + "|" + ProjectParts.ProductKey(e);
            var known = to.Elements().GroupBy(Key).ToDictionary(g => g.Key, g => g.First());
            foreach (var e in from.Elements()) if (known.TryGetValue(Key(e), out var same)) Join(same, e); else ProjectParts.Place(to, new XElement(e));
        }
    }
}

namespace AppHost.ProjectModel
{
    using System.Text.Json.Nodes;

    // Edit the XML in place so unknown elements survive a round trip.
    public sealed partial class KnxProject : IDisposable
    {
        private readonly Dictionary<XDocument, Dictionary<string, XElement>> _ids = [];
        private KnxProject(KnxArchive archive)
        {
            Archive = archive;
            var zero = archive.Names.FirstOrDefault(n => n.StartsWith("P-", StringComparison.OrdinalIgnoreCase) && n.EndsWith("/0.xml", StringComparison.OrdinalIgnoreCase));
            if (zero == null) throw new InvalidDataException("The file contains no project.");
            var folder = zero[..^"0.xml".Length];
            var data = archive.Document(zero)!;
            var info = archive.Document(folder + "project.xml") ?? throw new InvalidDataException("The file project.xml is missing.");
            Ns = data.Root!.Name.Namespace;
            Data = data.Root.Element(Ns + "Project") ?? throw new InvalidDataException("The file 0.xml contains no project.");
            Information = info.Root!.Element(info.Root.Name.Namespace + "Project")?.Element(info.Root.Name.Namespace + "ProjectInformation") ?? throw new InvalidDataException("The file project.xml contains no project information.");
            (_data, _information) = (data, info);
            foreach (var d in new[] { data, info }) Watch(d);
            _ = new Meeting(this);
            TableWatch.Of(this);
            IpSettings.Watch(this);
            Marks = new(this);
            Tracing = new(this);
            History.Edited += (x, around, change) =>
            {
                IsChanged = true;
                if ((x.Document ?? around?.Document) is { } d && Archive.NameOf(d) is { } name) Archive.Touch(name);
                Reindex(x, around, change);
            };
            History.Turned += CountOn;
            // What was read from a file is worth nothing when another takes its place.
            Archive.Replaced += (name, old) =>
            {
                IsChanged = true;
                if (name == "knx_master.xml") _master = null;
                if (old == null) return;
                _ids.Remove(old);
                _texts.Remove(old);
                _watched.Remove(old);
                foreach (var p in _programs.Keys.Where(p => p.Document == old).ToList()) _programs.Remove(p);
                old.RemoveAnnotations<FormerFile>();
                old.AddAnnotation(new FormerFile(name));
            };
        }

        private readonly XDocument _data, _information;

        private readonly HashSet<XDocument> _watched = [];

        /// <summary>Has the history record the changes of a document.</summary>
        public void Watch(XDocument d) { if (_watched.Add(d)) History.Watch(d); }

        public static KnxProject Open(string path) => new(KnxArchive.Open(path));

        public KnxArchive Archive { get; }
        public History History { get; } = new();
        /// <summary>The log of what is done to the project.</summary>
        public ProjectTracing Tracing { get; }
        /// <summary>Keeps true what the project says of what the devices were loaded with.</summary>
        internal LoadedMarks Marks { get; }
        public XNamespace Ns { get; }
        public int SchemaVersion => int.TryParse(Ns.NamespaceName.Split('/')[^1], CultureInfo.InvariantCulture, out var v) ? v : 0;
        /// <summary>The element Project of 0.xml: installations with their topology, buildings and group addresses.</summary>
        public XElement Data { get; }
        /// <summary>The element ProjectInformation of project.xml: name, dates, history.</summary>
        public XElement Information { get; }
        public string Id => (string)Data.Attribute("Id")!;
        public string Name => (string?)Information.Attribute("Name") ?? "";
        public string? Path => Archive.Path;
        /// <summary>Where the file is, for the user: the path, and the computer when it is not on this one. Null when there is none yet.</summary>
        public string? FilePlace => PlaceElsewhere ?? Path;
        internal string? PlaceElsewhere { get; set; }
        public bool IsChanged
        {
            get;
            private set
            {
                var isFirst = value && !field;
                field = value;
                if (value) Changes++;
                if (isFirst) BecameChanged?.Invoke();
            }
        }
        /// <summary>Raised when there is something to save, and there was nothing before. That can be in the middle of a step.</summary>
        public event Action? BecameChanged;
        /// <summary>Grows with each change, for those who want to know whether there was another one since they looked.</summary>
        public int Changes { get; private set; }

        private string SignatureFile => Id + ".signature";

        /// <summary>Why nothing may be changed in it now, as in a session where the user may only look; null when they may.</summary>
        public string? Forbidden => History.Forbidden;

        /// <summary>Raised before a project with changes is saved. What is written into it then goes into the file too.</summary>
        public event Action? Saving;
        /// <summary>Raised when the project is in its file. In a session somebody else may have saved it, and there can be new changes already.</summary>
        public event Action? Saved;
        internal void NoteSaved() => Saved?.Invoke();

        public void Save(string? path = null)
        {
            path ??= Path ?? throw new InvalidOperationException("The project has no file yet.");
            Stamp();
            Archive.Save(path);
            IsChanged = false;
            NoteSaved();
        }

        /// <summary>Notes in the project that it is changed. It has to be done before it is saved.</summary>
        internal void Stamp()
        {
            if (!IsChanged) return;
            Saving?.Invoke();
            History.Quietly(() =>
            {
                // The signature covers the original archive contents.
                if (Archive.Has(SignatureFile)) SetFile(SignatureFile, null);
                Information.SetAttributeValue("LastModified", Now);
                WriteInfo();
            });
        }

        private void WriteInfo()
        {
            var name = Id + ".info";
            if (Archive.Read(name) is not { } old) return;
            try
            {
                if (JsonNode.Parse(new MemoryStream(old)) is not JsonObject info) return;
                var guid = (string?)Information.Attribute("Guid") ?? (string?)info["ProjectGuid"];
                if ((string?)info["ProjectName"] == Name && (bool?)info["IsPasswordProtected"] == false && (string?)info["ProjectGuid"] == guid) return;
                (info["ProjectGuid"], info["ProjectName"], info["IsPasswordProtected"]) = (guid, Name, false);
                SetFile(name, JsonSerializer.SerializeToUtf8Bytes(info, InfoFormat));
            }
            // It has another form than we know. Then it stays as it is.
            catch (Exception e) when (e is JsonException or InvalidOperationException or FormatException) { }
        }

        private static readonly JsonSerializerOptions InfoFormat = new() { WriteIndented = true, NewLine = "\r\n", Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

        public void Dispose() => Archive.Dispose();

        private Dictionary<string, XElement> IdsOf(XDocument d)
        {
            if (_ids.TryGetValue(d, out var all)) return all;
            all = [];
            var (isOwn, twice) = (d == Data.Document, new HashSet<string>());
            foreach (var e in d.Descendants())
            {
                var id = (string?)e.Attribute("Id");
                if (id != null && !all.TryAdd(id, e)) twice.Add(id);
                if (isOwn) Note(id, (string?)e.Attribute("Puid"));
            }
            if (isOwn) (_twice, _hadTwice) = (twice, _hadTwice ?? twice);
            return _ids[d] = all;
        }

        /// <summary>The identifiers that more than one element has now, and those of which it was so when the file came.</summary>
        private HashSet<string> _twice = [];
        private HashSet<string>? _hadTwice;
        /// <summary>What was taken out, by its identifier. When somebody else brings it back it stays the same for all that refers to it.</summary>
        private readonly Dictionary<string, XElement> _removed = [];

        private void Reindex(XObject x, XElement? around, XObjectChange change)
        {
            if ((x.Document ?? around?.Document) is not { } d) return;
            if (x is XAttribute a)
            {
                if (a.Name.LocalName is "Puid" or "LastUsedPuid") Note(Number + a.Value);
                else if (a.Name.LocalName == "Id") { _ids.Remove(d); Note(a.Value); }
                return;
            }
            var isOwn = d == Data.Document;
            if (x is not XElement e || _ids.GetValueOrDefault(d) is var all && all == null && !isOwn) return;
            foreach (var part in e.DescendantsAndSelf())
            {
                var id = (string?)part.Attribute("Id");
                if (isOwn) Note(id, (string?)part.Attribute("Puid"));
                if (id == null) continue;
                if (isOwn) { if (change == XObjectChange.Remove) _removed[id] = part; else if (change == XObjectChange.Add) _removed.Remove(id); }
                if (all == null) continue;
                // Where one of them is found that is there twice, it is the first in the file, as when it is opened again.
                if (change != XObjectChange.Remove ? !all.TryAdd(id, part) && all[id] != part : isOwn && _twice.Contains(id)) { _ids.Remove(d); all = null; }
                else if (change == XObjectChange.Remove) all.Remove(id);
            }
        }

        /// <summary>Some files come with the same identifier for two things.</summary>
        internal bool CameTwice(string id)
        {
            IdsOf(_data);
            return _hadTwice!.Contains(id);
        }

        /// <summary>What had an identifier before it was taken out.</summary>
        internal XElement? Removed(string id) => _removed.GetValueOrDefault(id);

        /// <summary>Noted at a document in whose place there is another one now, or none.</summary>
        private sealed record FormerFile(string Name);

        internal bool IsCurrent(XDocument d) => d == _data || d == _information || Archive.NameOf(d) != null;

        /// <summary>What stands for an element of a file that was exchanged as a whole. Only those of products are.</summary>
        internal XElement? InCurrent(XElement e)
        {
            if (e.Document?.Annotation<FormerFile>() is not { } file || Archive.Document(file.Name) is not { Root: { } now } d) return null;
            Watch(d);
            foreach (var step in e.AncestorsAndSelf().Reverse().Skip(1))
            {
                if (ProjectParts.Find(now, step) is not { } next) return null;
                now = next;
            }
            return now;
        }

        private const string Number = "Puid-";
        /// <summary>The highest number of each kind that was ever seen here, such as 17 for P-04B9-0_GA-. What had it may be gone, and may come back.</summary>
        private readonly Dictionary<string, int> _highest = [];

        private void Note(string? id, string? number)
        {
            if (id != null) Note(id);
            if (number != null) Note(Number + number);
        }

        private void Note(string id)
        {
            // What is named after a part of the project, such as P-04B9-0_DI-5_AA-1, has no numbers of its own.
            if (!id.StartsWith(Number, StringComparison.Ordinal) && (!id.StartsWith("P-", StringComparison.Ordinal) || id.AsSpan().Count('_') != 1)) return;
            var kind = id.AsSpan(0, id.LastIndexOf('-') + 1);
            // One that is near the end of all numbers was not counted.
            if (!int.TryParse(id.AsSpan(kind.Length), NumberStyles.None, CultureInfo.InvariantCulture, out var n) || n > int.MaxValue / 2) return;
            var highest = _highest.GetAlternateLookup<ReadOnlySpan<char>>();
            if (!highest.TryGetValue(kind, out var before) || before < n) highest[kind] = n;
        }

        /// <summary>
        /// In a session each one counts in steps of their own: with 16 lanes the third one gives the numbers 18, 34 and 50. So two
        /// who make something new at the same moment never give it the same number, and neither has to ask the other.
        /// </summary>
        internal (int Own, int Of)? Lane { get; set; }

        private int After(int n) => Lane is not { } lane ? n + 1 : n + 1 + (lane.Own - (n + 1) % lane.Of + lane.Of) % lane.Of;

        /// <summary>The highest identifiers and the highest number, for those who come later and have not seen what is gone.</summary>
        internal string Highest()
        {
            IdsOf(Data.Document!);
            return string.Join(' ', _highest.Select(h => h.Key + h.Value.ToString(CultureInfo.InvariantCulture)));
        }

        /// <summary>Takes in what somebody else has seen, before anything is done here.</summary>
        internal void NoteHighest(string? all)
        {
            // Now what is there twice came with the file, and later it did not.
            IdsOf(Data.Document!);
            foreach (var id in all?.Split(' ', StringSplitOptions.RemoveEmptyEntries) ?? []) Note(id);
        }

        /// <summary>Others have seen the numbers that were given here, and count on from there. So the counter does not go back with a step.</summary>
        private void CountOn()
        {
            if (History.IsShared && _highest.GetValueOrDefault(Number) is var n && (int?)Information.Attribute("LastUsedPuid") < n) Information.SetAttributeValue("LastUsedPuid", n);
        }

        /// <summary>An element of the project itself, by its full identifier or by the short one that newer files write (GA-5).</summary>
        public XElement? Find(string? id)
        {
            if (string.IsNullOrEmpty(id)) return null;
            var all = IdsOf(Data.Document!);
            if (all.TryGetValue(id, out var e)) return e;
            if (id.StartsWith("P-", StringComparison.Ordinal)) return null;
            // Not all of the project is searched for them: types of datapoints are asked for here too, once for each cell.
            foreach (var i in Data.Elements(Ns + "Installations").Elements(Ns + "Installation"))
                if (all.TryGetValue($"{Id}-{(string?)i.Attribute("InstallationId") ?? "0"}_{id}", out e)) return e;
            return null;
        }

        /// <summary>An element of the data of a manufacturer: hardware, product, program, catalog, or a part of a program.</summary>
        public XElement? FindProduct(string? id)
        {
            if (string.IsNullOrEmpty(id) || !id.StartsWith("M-", StringComparison.Ordinal)) return null;
            var parts = id.Split('_');
            if (parts.Length == 1) return Master.Element(Master.Name.Namespace + "Manufacturers")?.Elements().FirstOrDefault(m => (string?)m.Attribute("Id") == id);
            var kind = parts[1];
            var files = kind.StartsWith("A-", StringComparison.Ordinal) ? [$"{parts[0]}_{kind}.xml"]
                : kind.StartsWith("BG-", StringComparison.Ordinal) ? ["Baggages.xml"] : kind.StartsWith("CS-", StringComparison.Ordinal) || id.Contains("_CI-") ? ["Catalog.xml"] : new[] { "Hardware.xml" };
            foreach (var f in files)
                if (Archive.Document($"{parts[0]}/{f}") is { } d && IdsOf(d).TryGetValue(id, out var e)) return e;
            return null;
        }

        /// <summary>The manufacturers whose data are in the file.</summary>
        public IEnumerable<string> ManufacturerIds => Archive.Names.Select(n => n.Split('/')).Where(p => p.Length > 1 && p[0].StartsWith("M-", StringComparison.OrdinalIgnoreCase)).Select(p => p[0]).Distinct(StringComparer.OrdinalIgnoreCase);

        /// <summary>The data of KNX that all projects share: masks, datapoint types, media, manufacturers.</summary>
        public XElement Master => _master ??= Archive.Document("knx_master.xml")?.Root is { } r && r.Element(r.Name.Namespace + "MasterData") is { } m ? m : throw new InvalidDataException("The file knx_master.xml is missing.");
        private XElement? _master;

        public XElement? FindMaster(string? id) => id != null && IdsOf(Master.Document!).TryGetValue(id, out var e) ? e : null;

        /// <summary>The language that the texts of products are wanted in.</summary>
        public CultureInfo Language
        {
            get => _language;
            set { _language = value; _texts.Clear(); _programs.Clear(); _help.Clear(); }
        }
        private CultureInfo _language = CultureInfo.CurrentUICulture;
        private readonly Dictionary<XDocument, Translations> _texts = [];
        private readonly Dictionary<XElement, ProgramPart> _programs = [];

        /// <summary>An attribute of an element of the products or of the master data, in the language of the user.</summary>
        public string? Text(XElement? e, string attribute)
        {
            if (e?.Document is not { } d || d == Data.Document || d == Information.Document) return (string?)e?.Attribute(attribute);
            return TextsOf(d).Read(e, attribute);
        }

        private Translations TextsOf(XDocument d)
        {
            lock (_texts) return _texts.TryGetValue(d, out var t) ? t : _texts[d] = new Translations(d, Language);
        }

        /// <summary>The file in the archive that a product brings along: a picture, or texts for its parameters.</summary>
        public string? FileOfBaggage(string? id)
        {
            if (FindProduct(id) is not { } b) return null;
            var path = string.Join('/', new[] { id!.Split('_')[0], "Baggages", ((string?)b.Attribute("TargetPath") ?? "").Replace('\\', '/').Trim('/'), (string?)b.Attribute("Name") }.Where(p => !string.IsNullOrEmpty(p)));
            return Archive.Has(path) ? path : null;
        }

        /// <summary>What the manufacturer says about the parameters of a program, in the language of the user. Null when it says nothing.</summary>
        public ParameterHelp? HelpFor(ProgramPart program)
        {
            lock (_help)
            {
                if (_help.TryGetValue(program, out var known)) return known;
                ParameterHelp? help = null;
                if (FileOfBaggage(program.Texts.Read(program.Xml, "ContextHelpFile")) is { } file && Archive.Read(file) is { } data)
                    try { help = new ParameterHelp(data); }
                    catch (InvalidDataException) { }
                return _help[program] = help;
            }
        }
        private readonly Dictionary<ProgramPart, ParameterHelp?> _help = [];

        /// <summary>An application program, by its identifier.</summary>
        public ProgramPart? Program(string? id)
        {
            if (FindProduct(id) is not { Name.LocalName: "ApplicationProgram" } e) return null;
            lock (_programs) return _programs.TryGetValue(e, out var p) ? p : _programs[e] = new ProgramPart(e, TextsOf(e.Document!));
        }

        /// <summary>What a program is called of which a device tells only the numbers. Null when the project does not have it.</summary>
        /// <remarks>Only the beginning of its file is read, and this may be asked from any thread.</remarks>
        public string? NameOfProgram(int manufacturer, int number, int version)
        {
            var maker = $"M-{manufacturer:X4}";
            var file = Archive.Names.FirstOrDefault(n => n.StartsWith($"{maker}/{maker}_A-{number:X4}-{version:X2}-", StringComparison.OrdinalIgnoreCase) && n.EndsWith(".xml", StringComparison.OrdinalIgnoreCase));
            return file == null ? null : Archive.Attributes(file, "ApplicationProgram")?.GetValueOrDefault("Name");
        }

        /// <summary>The application program that a device has.</summary>
        public ProgramPart? ProgramOf(XElement device) =>
            Program((string?)FindProduct((string?)device.Attribute("Hardware2ProgramRefId"))?.Elements().FirstOrDefault(e => e.Name.LocalName == "ApplicationProgramRef")?.Attribute("RefId"));

        /// <summary>The parameters of a device, if its program is in the file.</summary>
        public DeviceConfiguration? Configuration(XElement device) => ProgramOf(device) is { } p ? new(this, device, p) : null;

        /// <summary>Notes that a device has to be loaded again.</summary>
        /// <param name="part">Which part of what it has is not the same any more, such as ParametersLoaded.</param>
        public static void Changed(XElement device, string? part = null)
        {
            if (part != null) device.SetAttributeValue(part, null);
            device.SetAttributeValue("LastModified", Now);
        }

        public static string Now => DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss.FFFFFFF'Z'", CultureInfo.InvariantCulture);

        /// <summary>The element at a path, made where it is missing, at the place that the schema has for it.</summary>
        public XElement Container(XElement from, string path)
        {
            foreach (var step in path.Split('/', StringSplitOptions.RemoveEmptyEntries))
            {
                if (from.Element(from.Name.Namespace + step) is not { } next) Place(from, next = new XElement(from.Name.Namespace + step));
                from = next;
            }
            return from;
        }

        /// <summary>Puts a new part in where the schema has it.</summary>
        public void Place(XElement to, XElement part) => ProjectParts.Place(to, part);

        /// <summary>The next identifier of a kind, such as P-04B9-0_GA-17. None is given twice, also when what had it is gone.</summary>
        public string NewId(XElement installation, string kind)
        {
            var known = IdsOf(Data.Document!);
            var prefix = $"{Id}-{(string?)installation.Attribute("InstallationId") ?? "0"}_{kind}-";
            var n = _highest.GetValueOrDefault(prefix);
            do n = After(n); while (known.ContainsKey(prefix + n.ToString(CultureInfo.InvariantCulture)));
            _highest[prefix] = n;
            return prefix + n.ToString(CultureInfo.InvariantCulture);
        }

        // Avoid introducing persistent IDs into older projects that have none.
        private bool HasPuids => _hasPuids ??= SchemaVersion >= 20 || Information.Attribute("LastUsedPuid") != null || Data.Descendants().Any(e => e.Attribute("Puid") != null);
        private bool? _hasPuids;

        internal bool HasTrees => _hasTrees ??= SchemaVersion >= 20 || Data.Descendants(Ns + "GroupObjectTree").Any();
        private bool? _hasTrees;

        /// <summary>The number of a new part of the project, or nothing in a project without them.</summary>
        public XAttribute? NumberOfNew() => HasPuids ? new("Puid", NewPuid()) : null;

        public IEnumerable<XAttribute> NewDevice()
        {
            yield return new("Name", "");
            if (SchemaVersion >= 13)
            {
                yield return new("Description", "");
                yield return new("Comment", "");
            }
            yield return new(NotesActive ? "IsCommunicationObjectVisibilityCalculated" : "IsActivityCalculated", YesNo(true));
            yield return new("LastModified", Now);
        }

        // Earlier schemas store activity on individual group objects.
        internal bool NotesActive => SchemaVersion < 20;

        internal string YesNo(bool yes) => SchemaVersion <= 11 ? yes ? "1" : "0" : yes ? "true" : "false";

        /// <summary>
        /// The identifier that a part of a device has in a copy of the device. Most are named after the device. Data of old
        /// plug-ins may have a GUID instead, and the file with the data has the same name: so the copy needs one of its own.
        /// </summary>
        /// <returns>Nothing for a part that is named after something else in a project.</returns>
        public static string? NameInCopy(string id, string device, string copy) =>
            id.StartsWith(device + "_", StringComparison.Ordinal) ? copy + id[device.Length..] : id.StartsWith("P-", StringComparison.Ordinal) ? null : Guid.NewGuid().ToString();

        public int NewPuid()
        {
            IdsOf(Data.Document!);
            var n = After(Math.Max((int?)Information.Attribute("LastUsedPuid") ?? 0, _highest.GetValueOrDefault(Number)));
            Information.SetAttributeValue("LastUsedPuid", n);
            _highest[Number] = n;
            return n;
        }
    }
}

namespace AppHost.ProjectModel
{
    // Clear stale load flags when project edits are undone or redone.
    internal sealed class LoadedMarks
    {
        private const string Address = "IndividualAddressLoaded", Parameters = "ParametersLoaded", Groups = "CommunicationPartLoaded", Settings = "MediumConfigLoaded";
        private static readonly string[] All = [Address, "ApplicationProgramLoaded", Parameters, Groups, Settings, "LoadedImage", "CheckSums"];

        private readonly KnxProject _file;
        private readonly History _history;

        private readonly Dictionary<string, long> _written = [], _numbers = [];
        private readonly Dictionary<(string Device, string Mark), long> _changed = [];
        private long _network, _others;

        /// <param name="When">When a device was taken out of the project.</param>
        /// <param name="Address">Which address it had.</param>
        /// <param name="Turned">What had been taken back or done again of it just before, and nobody has looked at yet.</param>
        /// <param name="By">The number of what has taken it out.</param>
        private readonly record struct Gone(long When, string? Address, IReadOnlyList<(string Mark, long Since)> Turned, int By);
        /// <summary>All the times that a device was taken out. When one of them is as if it had not been, those before it still count.</summary>
        private readonly Dictionary<string, Stack<Gone>> _gone = [];

        // What the steps have to do with that are taken back or done again now, and when they began.
        private bool _isTurn;
        private long _first;
        private readonly Dictionary<(XElement Device, string Mark), long> _turned = [];
        private readonly Dictionary<string, long> _groups = [];
        private readonly Dictionary<XElement, long> _settings = [];
        private readonly Dictionary<XElement, Gone> _back = [];
        private List<(XElement Installation, bool IsSecured)> _secured = [];
        private readonly List<string> _again = [];

        public LoadedMarks(KnxProject file)
        {
            (_file, _history) = (file, file.History);
            _history.Edited += Edited;
            _history.Turning += () =>
            {
                Clear();
                _isTurn = _history.Clock > (_first = _history.Since) || _history.IsTakingBack;
                _secured = _isTurn ? IpSettings.Secured(file) : [];
            };
            _history.Turned += Check;
            _history.Remade += (before, now, _) => Remade(before.Edits, now.Edits);
            _history.AsksWhatIsOff = Off;
        }

        private static string Id(XElement e) => (string?)e.Attribute("Id") ?? "";

        /// <param name="around">Where it was before it was taken out, by itself or with its line.</param>
        private static string? AddressOf(XElement device, XElement? around = null)
        {
            string? Of(string name) => (string?)device.Ancestors().Concat(around?.AncestorsAndSelf() ?? []).FirstOrDefault(e => e.Name.LocalName == name)?.Attribute("Address");
            return (Of("Area"), Of("Line"), (string?)device.Attribute("Address")) is ({ } a, { } l, { } d) ? $"{a}.{l}.{d}" : null;
        }

        /// <summary>Newer files leave the first part of an identifier out in a link. The address itself may be gone.</summary>
        private static string Short(string id) => id[(id.LastIndexOf('_') + 1)..];
        private IEnumerable<string> GroupsOf(XElement device) => device.Elements(_file.Ns + "ComObjectInstanceRefs").Elements().SelectMany(DeviceImage.Links).Select(Short).Distinct();

        public bool IsNoted(XElement device, string mark, long since) =>
            _written.GetValueOrDefault(Id(device)) > since || _changed.GetValueOrDefault((Id(device), mark)) > since
            || mark == Settings && _network > since && IpSettings.IsFor(_file, device) || mark == Groups && _numbers.Count > 0 && GroupsOf(device).Any(g => _numbers.GetValueOrDefault(g) > since);

        private void Edited(XObject x, XElement? around, XObjectChange change)
        {
            if (around == null) return;
            var isMark = x is XAttribute { Name.LocalName: var name } && around.Name.LocalName == "DeviceInstance" && (name == "LastModified" || All.Contains(name));
            if (isMark && _history.IsQuietAgain) _again.Add(Id(around));
            foreach (var d in Devices(x).ToList())
            {
                if (change == XObjectChange.Remove)
                {
                    if (_history.IsSilent) continue;
                    if (!_gone.TryGetValue(Id(d), out var all)) _gone[Id(d)] = all = [];
                    all.Push(new(_back.TryGetValue(d, out var before) ? before.When : _history.Clock, AddressOf(d, around), _isTurn ? [.. TurnedOf(d)] : [], _history.Number));
                    continue;
                }
                if (_isTurn && LastGone(d) is { } gone)
                {
                    // It has the marks that it went with.
                    _back[d] = gone;
                    if (AddressOf(d) != gone.Address) Add(_turned, (d, Address));
                }
                // What others were quicker than is as if it had not been, and is done once more.
                if (_history.IsSilent && _gone.GetValueOrDefault(Id(d)) is { Count: > 0 } times) times.Pop();
            }
            if (_isTurn) Turned(x, around);
            else if (_history.Author != null)
            {
                Other(x, around);
                if (change != XObjectChange.Add) return;
                foreach (var d in Devices(x))
                {
                    // While it was not there, no mark of it went off, whatever was done here.
                    if (LastGone(d) is not { } gone || gone.By != _history.Number) foreach (var mark in All) _changed[(Id(d), mark)] = _others;
                    // In another line it has another address, even if its own number is the same.
                    else if (gone.Address != AddressOf(d)) _changed[(Id(d), Address)] = _others;
                }
            }
            else if (isMark && _history.IsQuiet) _written[Id(around)] = ++_history.Clock;
        }

        /// <summary>When a device was taken out the last time.</summary>
        private Gone? LastGone(XElement device) => _gone.TryGetValue(Id(device), out var all) && all.TryPeek(out var gone) ? gone : null;

        /// <summary>Others have changed something, or it is another now because of them.</summary>
        private void Other(XObject x, XElement around)
        {
            _others = ++_history.Clock;
            foreach (var (device, mark) in Of(x, around)) _changed[(Id(device), mark)] = _others;
            foreach (var g in Numbers(x, around)) _numbers[g] = _others;
            // One more device, or one secured more, may change how all of them talk.
            if (IpSettings.Place(x, around) is { } place && place.AncestorsAndSelf(_file.Ns + "DeviceInstance").FirstOrDefault() is { } one) _changed[(Id(one), Settings)] = _others;
            else if (x is XElement { Name.LocalName: "DeviceInstance" or "Segment" or "Line" or "Area" or "Security" } || around.Name.LocalName is "Security" or "Line" or "Installation") _network = _others;
        }

        private IEnumerable<XElement> Devices(XObject x) => x is XElement { Name.LocalName: "DeviceInstance" or "Segment" or "Line" or "Area" } part ? part.DescendantsAndSelf(_file.Ns + "DeviceInstance") : [];

        /// <summary>
        /// The marks that are off after a step, of those that it has to do with. When the step is done once more, they have to be
        /// off again. The step may not have taken them off itself, for they were off already after the one before. That one may
        /// come to nothing the next time.
        /// </summary>
        private HashSet<(string Device, string Mark)> Off(IReadOnlyList<HistoryEdit> edits)
        {
            var (off, groups, places) = (new HashSet<(string, string)>(), new HashSet<string>(), new HashSet<XElement>());
            void Look(XElement device, string mark) { if (device.Attribute(mark) == null) off.Add((Id(device), mark)); }
            foreach (var edit in edits)
            {
                (XObject What, XElement Around)? one = edit switch
                {
                    ValueEdit v when !IsMark(v) => (new XAttribute(v.Name, ""), v.Of),
                    PartEdit p => (p.Part, p.Around),
                    _ => null,
                };
                if (one is not var (x, around)) continue;
                foreach (var (device, mark) in Of(x, around)) Look(device, mark);
                foreach (var d in Devices(x)) Look(d, Address);
                groups.UnionWith(Numbers(x, around));
                if (IpSettings.Place(x, around) is { } place) places.Add(place);
            }
            if (groups.Count > 0) foreach (var d in _file.Data.Descendants(_file.Ns + "DeviceInstance")) if (d.Attribute(Groups) == null && GroupsOf(d).Any(groups.Contains)) Look(d, Groups);
            foreach (var place in places) foreach (var d in IpSettings.Marked(_file, place)) Look(d, Settings);
            return off;
        }

        private static bool IsMark(HistoryEdit e) => e is ValueEdit { Of.Name.LocalName: "DeviceInstance", Name.LocalName: var name } && (name == "LastModified" || All.Contains(name));

        /// <summary>
        /// A step was done once more, since others were faster. A device that was loaded after it has what the step had come to
        /// the first time. When it has come to something else now, that is as if others had changed it. So it is when a mark is on
        /// now that was off then: what was done after the step had no mark to take off.
        /// </summary>
        private void Remade(IReadOnlyList<HistoryEdit> before, IReadOnlyList<HistoryEdit> now)
        {
            static object Key(HistoryEdit e) => e switch { ValueEdit v => (v.Of, v.Name, v.To), PartEdit p => (p.Part, p.Around, p.HasCome), _ => e };
            static bool IsNothing(HistoryEdit e) => e is ValueEdit { From: var from, To: var to } && from == to;
            var rest = before.Where(e => !IsMark(e)).ToLookup(Key);
            var same = new HashSet<HistoryEdit>();
            foreach (var e in now)
                if (rest[Key(e)].FirstOrDefault(o => e is not PartEdit p || XNode.DeepEquals(p.Copy, ((PartEdit)o).Copy)) is { } old) { same.Add(e); same.Add(old); }
            foreach (var e in before.Concat(now))
            {
                if (IsMark(e) || IsNothing(e) || same.Contains(e)) continue;
                if (e is ValueEdit v) Other(new XAttribute(v.Name, ""), v.Of);
                else if (e is PartEdit p)
                {
                    Other(p.Part, p.Around);
                    foreach (var d in Devices(p.Part)) foreach (var mark in All) _changed[(Id(d), mark)] = _others;
                }
            }
            var marks = before.Where(IsMark).Cast<ValueEdit>().ToLookup(v => (v.Of, v.Name));
            foreach (var mark in now.Where(IsMark).Cast<ValueEdit>().GroupBy(v => (v.Of, v.Name)))
                if (mark.Last().To != null && marks[mark.Key].LastOrDefault()?.To == null) _changed[(Id(mark.Key.Of), mark.Key.Name.LocalName)] = ++_history.Clock;
        }

        private void Turned(XObject x, XElement around)
        {
            foreach (var one in Of(x, around)) Add(_turned, one);
            foreach (var g in Numbers(x, around)) Add(_groups, g);
            if (IpSettings.Place(x, around) is { } place) Add(_settings, place);
        }

        private void Add<T>(Dictionary<T, long> to, T what) where T : notnull => to[what] = Math.Min(to.GetValueOrDefault(what, long.MaxValue), _history.Since);

        /// <summary>The group addresses that come or go, or change in what the devices have of them. Somebody else may have linked one just now, so it is not enough to look at the devices.</summary>
        private static IEnumerable<string> Numbers(XObject x, XElement around) => x switch
        {
            XAttribute { Name.LocalName: "Address" or "Key" or "Security" } when around.Name.LocalName == "GroupAddress" => [Short(Id(around))],
            XElement { Name.LocalName: "GroupAddress" or "GroupRange" } e => e.DescendantsAndSelf().Where(g => g.Name.LocalName == "GroupAddress").Select(g => Short(Id(g))),
            _ => [],
        };

        /// <summary>Which marks tell of something that is changed in the project.</summary>
        private IEnumerable<(XElement Device, string Mark)> Of(XObject x, XElement around)
        {
            var attribute = (x as XAttribute)?.Name.LocalName ?? "";
            if (around.Name.LocalName is "Line" or "Area") return attribute == "Address" ? around.Descendants(_file.Ns + "DeviceInstance").Select(d => (d, Address)) : [];
            // The part of the device that it lies in.
            var part = x as XElement;
            for (var e = around; e != null; (part, e) = (e, e.Parent))
            {
                if (e.Name.LocalName != "DeviceInstance") continue;
                string[] marks = part?.Name.LocalName switch
                {
                    null => attribute switch
                    {
                        "Address" => [Address],
                        // With another program the rest means something else.
                        "ProductRefId" or "Hardware2ProgramRefId" or "IsSecureMode" => All,
                        _ => All.Contains(attribute) ? [attribute] : [],
                    },
                    "ParameterInstanceRefs" or "ModuleInstances" or "ChannelInstances" or "BinaryData" => [Parameters],
                    "ComObjectInstanceRefs" => attribute is "Text" or "FunctionText" or "Description" or "Context" ? [] : [Groups],
                    // The parameters have brought other group objects.
                    ProjectParts.Tree => [Groups],
                    "Security" => All,
                    _ => [],
                };
                return marks.Select(m => (e, m));
            }
            return [];
        }

        /// <summary>What has been turned of a device until now. When it goes, nobody can look at it any more until it comes back.</summary>
        private IEnumerable<(string Mark, long Since)> TurnedOf(XElement device)
        {
            foreach (var ((d, mark), since) in _turned) if (d == device) yield return (mark, since);
            if (_groups.Count > 0) foreach (var g in GroupsOf(device)) if (_groups.TryGetValue(g, out var since)) yield return (Groups, since);
            if (_settings.Count + _secured.Count > 0) yield return (Settings, _first);
            if (_back.TryGetValue(device, out var gone)) foreach (var t in gone.Turned) yield return t;
        }

        private void Clear()
        {
            _isTurn = false;
            _turned.Clear();
            _groups.Clear();
            _settings.Clear();
            _back.Clear();
        }

        private void Check()
        {
            if (_isTurn) CheckTurned();
            foreach (var device in _again) _written[device] = ++_history.Clock;
            _again.Clear();
        }

        private void CheckTurned()
        {
            void Mark(XElement device, string mark, long since) => _turned[(device, mark)] = Math.Min(_turned.GetValueOrDefault((device, mark), long.MaxValue), since);
            // What belongs to a group address or to a network belongs to all devices there.
            if (_groups.Count > 0) foreach (var d in _file.Data.Descendants(_file.Ns + "DeviceInstance")) foreach (var g in GroupsOf(d)) if (_groups.TryGetValue(g, out var since)) Mark(d, Groups, since);
            foreach (var (i, was) in _secured) if (i.Document != null && IpSettings.IsRoutingSecured(_file, i) != was) Add(_settings, i);
            foreach (var (place, since) in _settings) foreach (var d in IpSettings.Marked(_file, place)) Mark(d, Settings, since);
            foreach (var (d, gone) in _back)
            {
                foreach (var mark in All) Mark(d, mark, gone.When);
                foreach (var (mark, since) in gone.Turned) Mark(d, mark, since);
            }
            var (turned, back) = (_turned.ToList(), _back.ToList());
            Clear();
            foreach (var ((d, mark), since) in turned)
            {
                if (d.Document == null)
                {
                    if (_gone.TryGetValue(Id(d), out var all) && all.TryPop(out var gone)) all.Push(gone with { Turned = [.. gone.Turned, (mark, since)] });
                    continue;
                }
                if (_history.IsTakingBack || _history.WasOff?.Contains((Id(d), mark)) == true || IsNoted(d, mark, since)) d.SetAttributeValue(mark, null);
            }
            // Its group addresses, its network and its line may have been changed by others while it was not there.
            foreach (var (d, gone) in back)
                if (d.Document != null && _others > gone.When)
                    foreach (var name in AddressOf(d) == gone.Address ? new[] { Groups, Settings } : [Groups, Settings, Address]) d.SetAttributeValue(name, null);
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>
    /// How a step meets what others have done to the project since it was made. Done once more, it is the last word: its
    /// values count, and lists are put together. Taken back, it takes only what is still as the step has left it. In both
    /// ways nothing goes that others have worked on in the meantime, and nothing comes to a place that is not there any more.
    /// </summary>
    internal sealed class Meeting
    {
        private const string Device = "DeviceInstance", Parameter = "ParameterInstanceRef", Program = "program";
        private static readonly HashSet<string> Marks = ["IndividualAddressLoaded", "ApplicationProgramLoaded", "ParametersLoaded", "CommunicationPartLoaded", "MediumConfigLoaded", "LoadedImage", "CheckSums", "LastDownload"];

        private readonly KnxProject _file;
        private readonly History _history;
        /// <summary>Somebody has worked on something.</summary>
        /// <param name="Number">The number of what was done.</param>
        /// <param name="When">When it was, by the clock of the history.</param>
        /// <param name="By">Who it was, and nobody for the one who works here.</param>
        private readonly record struct Touched(int Number, long When, string? By);

        /// <summary>What was done to each thing, and at which element.</summary>
        private readonly Dictionary<string, Dictionary<XElement, List<Touched>>> _touched = [];
        /// <summary>What was done to a part of a device, by a name such as P-1-0_DI-1/ParameterInstanceRefs.</summary>
        private readonly Dictionary<string, List<Touched>> _parts = [];
        /// <summary>What was done to each single value, link and place, see <see cref="SpotOf(XElement, XElement?)"/>.</summary>
        private readonly Dictionary<object, List<Touched>> _spots = [];
        /// <summary>The numbers of what is as if it had never been; of what was no work, and only took something back or brought it again; and of what was taken back.</summary>
        private readonly HashSet<int> _void = [], _ways = [], _gone = [];
        /// <summary>Who has taken something back, and the number of the step that did it.</summary>
        private readonly Dictionary<int, List<(int Number, string? By)>> _takers = [];
        /// <summary>What is taken back now, and the numbers of all that is taken back with it.</summary>
        private (Done What, HashSet<int> With)? _back;
        /// <summary>What is done after what is turned now, when several things are turned at once.</summary>
        private IEnumerable<HistoryEdit> _ahead = [];
        /// <summary>The numbers that something has because the one that it should have was taken. When it goes on from there, the other one counts.</summary>
        private readonly Dictionary<(XElement Of, XName Name), (string? Wanted, string? Given)> _instead = [];
        /// <summary>What is gone, or counts again, by what was taken back before in the same step.</summary>
        private readonly Dictionary<int, bool> _turned = [];
        /// <summary>Who has taken something out: a thing by its identifier, or a device out of a room. What has only moved is not in it.</summary>
        private readonly Dictionary<object, List<Touched>> _out = [];
        /// <summary>What others have deleted, and what it was called, or what it has gone with.</summary>
        private readonly Dictionary<string, (string By, string Name)> _deleted = [];
        private readonly List<(object? About, string Text)> _news = [];
        private string? _refusal;
        /// <summary>The values that took the place of others which nobody here knew of, since this was emptied the last time.</summary>
        public List<(XElement Of, XName Name)> Over { get; } = [];
        /// <summary>When somebody else has done something the last time, or a step was undone or done again together with that. What began before cannot be turned just as it was made.</summary>
        private long _last;

        public Meeting(KnxProject file)
        {
            (_file, _history) = (file, file.History);
            _history.Meeting = this;
            _history.Edited += Edited;
            // The data of an app have changed in their file only.
            file.Archive.Replaced += (name, _) => { if ((_history.Author != null || _history.IsFollowed && !_history.IsSilent) && file.DataOf(name) is { } id && file.Find(id) is { } e)
                {
                    if (_history.Author != null) _last = ++_history.Clock;
                    Touch(e, e, new(_history.Number, _history.Clock, _history.Author));
                }
            };
        }

        private static string? IdOf(XElement e) => (string?)e.Attribute("Id");

        /// <param name="why">What they have made or changed. As long as it is there, the thing is needed.</param>
        private void Touch(XElement? e, XElement why, Touched now)
        {
            for (; e != null; e = e.Parent) if (ProjectParts.IsThing(e) && IdOf(e) is { } id) Touch(id, why, now);
        }

        private void Touch(string id, XElement why, Touched now)
        {
            if (!_touched.TryGetValue(id, out var all)) _touched[id] = all = [];
            if (!all.TryGetValue(why, out var each)) all[why] = each = [];
            Touch(each, now);
        }

        private void TouchPart(string name, Touched now)
        {
            if (!_parts.TryGetValue(name, out var each)) _parts[name] = each = [];
            Touch(each, now);
        }

        private void TouchSpot(object spot, Touched now)
        {
            if (!_spots.TryGetValue(spot, out var each)) _spots[spot] = each = [];
            Touch(each, now);
        }

        /// <summary>What stands for a part also when it has gone and come again: the identifier of a thing, which device is in a room, and of others what they are known by in their place.</summary>
        private static object SpotOf(XElement e, XElement? around = null)
        {
            if (ProjectParts.IsThing(e) && IdOf(e) is { } id) return id;
            if ((around ?? ProjectParts.HomeOf(e)) is not { } to) return e;
            if (e.Name.LocalName == "DeviceInstanceRef") return PlaceOf(e, to);
            return ProjectParts.KeyOf(e, to) is { } key ? (SpotOf(to), key) : e;
        }

        /// <summary>A parameter is there for its value, and has the usual one when it is not there. So both are the same.</summary>
        private static object SpotOf(XElement of, string value) => value == "Value" && of.Name.LocalName == Parameter ? SpotOf(of) : (SpotOf(of), "@" + value);
        private static object SpotOfLink(XElement of, string id) => (SpotOf(of), "@Links " + id);

        /// <param name="hasCome">It has come. When the same step had taken it out, it was only moved.</param>
        private void TouchOut(object key, Touched now, bool hasCome)
        {
            if (!_out.TryGetValue(key, out var each)) { if (hasCome) return; _out[key] = each = []; }
            if (!hasCome) Touch(each, now); else if (each.Count > 0 && each[^1].Number == now.Number) each.RemoveAt(each.Count - 1);
        }

        private static void Touch(List<Touched> each, Touched now) { if (each.Count > 0 && each[^1].Number == now.Number) each[^1] = now; else each.Add(now); }

        /// <summary>Something was done.</summary>
        /// <param name="words">What was taken back with it and what counts again, one after the other.</param>
        /// <param name="by">Who it was, when it was somebody else.</param>
        /// <returns>What is another now.</returns>
        public Taken Note(int number, bool isWork, IEnumerable<(int Number, bool IsGone)> words, string? by = null)
        {
            if (!isWork) _ways.Add(number);
            var (back, again) = (new List<int>(), new List<int>());
            foreach (var (n, isGone) in words.Reverse().DistinctBy(w => w.Number))
            {
                if (isGone) { if (_takers.TryGetValue(n, out var all)) all.Add((number, by)); else _takers[n] = [(number, by)]; }
                if (isGone ? _gone.Add(n) : _gone.Remove(n)) (isGone ? back : again).Add(n);
            }
            return new(back, again);
        }

        /// <summary>It is as if something had never been done.</summary>
        public void Forget(Done done)
        {
            Forget(done.Number);
            _gone.ExceptWith(done.Taken.Back);
            _gone.UnionWith(done.Taken.Again);
        }

        public void Forget(int number) => _void.Add(number);

        public string? TakenBackBy(int number) => IsGone(number) ? TakerOf(number)?.By ?? You : null;
        /// <summary>What has taken something back the last time.</summary>
        private (int Number, string? By)? TakerOf(int number) => _takers.TryGetValue(number, out var all) && all.FindLastIndex(t => !_void.Contains(t.Number)) is var at and >= 0 ? all[at] : null;
        private bool IsGone(int number) => _turned.TryGetValue(number, out var isGone) ? isGone : _gone.Contains(number);

        private void Edited(XObject x, XElement? around, XObjectChange change)
        {
            if (around == null) return;
            var (part, name) = (x as XElement, (x as XAttribute)?.Name.LocalName);
            var by = _history.Author;
            if (by != null) _last = ++_history.Clock;
            // Who has deleted it the last time is not somebody else.
            else if (_deleted.Count > 0 && part != null && change == XObjectChange.Remove) foreach (var d in part.DescendantsAndSelf()) if (IdOf(d) is { } id) _deleted.Remove(id);
            // While nobody else is there, no step is taken back but the last one.
            if (by == null && (!_history.IsFollowed || _history.IsSilent)) return;
            // What is set to the value that it has already is not another now, and nobody has said that they want it so.
            if (change == XObjectChange.Value && _history.Old == x switch { XAttribute a => a.Value, XText t => t.Value, _ => "" }) return;
            var now = new Touched(_history.Number, _history.Clock, by);
            // These follow from other changes. But when somebody has loaded a device, they have worked on it.
            if (name is "LastModified" or "Puid" or "LastUsedPuid" || name != null && change == XObjectChange.Remove && Marks.Contains(name)) return;
            if (name == "Links") foreach (var id in ObjectLinks.Between(change == XObjectChange.Value ? _history.Old : null, ((XAttribute)x).Value)) TouchSpot(SpotOfLink(around, id), now);
            else if (name != null) TouchSpot(SpotOf(around, name), now);
            else if (part != null) TouchSpot(SpotOf(part, around), now);
            if (part != null)
            {
                var isOut = change == XObjectChange.Remove;
                if (part.Name.LocalName == "DeviceInstanceRef") TouchOut(PlaceOf(part, around), now, !isOut);
                else if (ProjectParts.IsThing(part)) foreach (var d in part.DescendantsAndSelf()) if (ProjectParts.IsThing(d) && IdOf(d) is { } id) TouchOut(id, now, !isOut);
            }
            if (part != null && change == XObjectChange.Remove)
            {
                // To take something out of a place says nothing of what else is there.
                if (part.Name.LocalName == "DeviceInstanceRef") return;
                if (ProjectParts.IsThing(part))
                {
                    if (by == null) return;
                    var called = _file.Tracing.NameOf(part, around);
                    foreach (var d in part.DescendantsAndSelf()) if (ProjectParts.IsThing(d) && IdOf(d) is { } id) _deleted[id] = (by, called);
                    return;
                }
            }
            Touch(around, change == XObjectChange.Remove ? around : part ?? around, now);
            var inner = part;
            for (var e = around; e != null; (inner, e) = (e, e.Parent))
            {
                if (e.Name.LocalName != Device) continue;
                if (inner != null) TouchPart($"{IdOf(e)}/{inner.Name.LocalName}", now);
                else if (name is "Hardware2ProgramRefId" or "ProductRefId") TouchPart($"{IdOf(e)}/{Program}", now);
                break;
            }
            if (change == XObjectChange.Remove) return;
            // Whoever links a group address, or puts a device into a room, needs it.
            if (part == null) foreach (var n in ProjectParts.Named(name ?? "", (x as XAttribute)?.Value).Except(change == XObjectChange.Value ? ProjectParts.Named(name ?? "", _history.Old) : [])) Touch(_file.Find(n), around, now);
            else
                foreach (var d in part.DescendantsAndSelf())
                {
                    if (ProjectParts.IsThing(d) && IdOf(d) is { } id) Touch(id, d, now);
                    foreach (var n in ProjectParts.NamedBy(d)) Touch(_file.Find(n), d, now);
                }
        }

        /// <summary>Who has worked on a thing since then. What was taken back, or has gone to another place, does not count.</summary>
        private string? TouchedBy(XElement thing, long since)
        {
            bool IsReason(XElement why) => IsLive(why) && (why.AncestorsAndSelf().Contains(thing) || ProjectParts.NamedBy(why).Any(n => _file.Find(n)?.AncestorsAndSelf().Contains(thing) == true));
            if (IdOf(thing) is { } id && _touched.TryGetValue(id, out var all)) foreach (var (why, each) in all) if (Later(each, since, true) is { } who && IsReason(why)) return who;
            return null;
        }

        /// <summary>Whether nobody else has worked on just this since then, be it a value, a link or a place.</summary>
        private bool IsFree(object spot, long since) => !_spots.TryGetValue(spot, out var each) || Later(each, since, true) == null;

        /// <summary>Who has taken something out since then, and that stands.</summary>
        private string? TakenOutBy(object key, long since) => _out.TryGetValue(key is XElement e ? IdOf(e) ?? "" : key, out var each) ? Later(each, since, true) : null;

        private string? TouchedBy(XElement device, string part, long since) => _parts.TryGetValue($"{IdOf(device)}/{part}", out var each) ? Later(each, since, part == Program) : null;

        /// <summary>Who has worked on something after the step that is turned now.</summary>
        /// <param name="isWork">What was taken back does not count. What follows from the parameters is worked out anew all the same.</param>
        private string? Later(List<Touched> each, long since, bool isWork)
        {
            for (var i = each.Count - 1; i >= 0; i--)
            {
                var (number, when, by) = each[i];
                if (_back is { } b ? number <= b.What.Number : when <= since) break;
                // When the last step is taken back, all that was done here is as it was then.
                if (_back is { } own ? own.With.Contains(number) : by == null) continue;
                if (!_void.Contains(number) && !(isWork && (_ways.Contains(number) || IsGone(number)))) return by ?? You;
            }
            return null;
        }

        internal const string You = "You";
        private static string Has(string by) => by == You ? "You have" : $"{by} has";

        /// <summary>All that was in the last step is gone with it when it was taken back, or there when it was done again.</summary>
        public bool IsWhole { get; private set; } = true;
        /// <summary>It cannot be done at all, and has to be as if it had not been tried.</summary>
        public bool IsRefused => _refusal != null;
        public void Refuse(string why) => _refusal ??= why;
        public void Tell(string text) => Tell(text, null);
        /// <param name="about">It is told only if nothing comes of this thing later.</param>
        private void Tell(string text, object? about) { if (!_news.Exists(n => n.Text == text)) _news.Add((about, text)); }

        /// <summary>Tells that something is not there any more, when others have deleted it.</summary>
        /// <returns>Whether it was somebody else.</returns>
        public bool TellGone(string? id)
        {
            if (id == null || !_deleted.TryGetValue(id, out var gone) && !_deleted.TryGetValue($"{_file.Id}-0_{id}", out gone)) return false;
            Tell($"{gone.Name} no longer exists. {Has(gone.By)} deleted it.");
            return true;
        }

        private string NameOf(XElement e) => _file.Tracing.NameOf(e);

        public IReadOnlyList<string> TakeNews()
        {
            List<string> all = _refusal != null ? [_refusal] : [.. _news.Select(n => n.Text)];
            _refusal = null;
            _news.Clear();
            return all;
        }

        public void SetFile(string name, byte[]? data) => _file.SetFile(name, data);

        private bool IsLive(XElement e) => e.Document is { } d && _file.IsCurrent(d);

        /// <summary>What stands for an element now: itself, or what is there in its place when it was taken out. A thing with an identifier has nothing in its place.</summary>
        /// <param name="make">Whether it is made when there is none.</param>
        public XElement? At(XElement e, bool make = false)
        {
            if (e.Document is { } d) return _file.IsCurrent(d) ? e : _file.InCurrent(e);
            if (ProjectParts.HomeOf(e) is not { } home || ProjectParts.KeyOf(e, home) == null || At(home, make) is not { } around) return null;
            if (ProjectParts.Find(around, e) is { } same) return same;
            if (!make) return null;
            var made = ProjectParts.IsEmpty(e, home) ? e : new XElement(e.Name, e.Attributes().Where(a => ProjectParts.IsKey(e, home, a.Name)));
            Insert(around, made, null);
            return made;
        }

        /// <summary>Something that had to go because a thing was gone that it names: a device out of a room, or a link.</summary>
        /// <param name="Id">The thing.</param>
        /// <param name="Of">What had named it.</param>
        /// <param name="Around">Where that was, when it had to go as a whole.</param>
        /// <param name="Links">All links that a group object had before.</param>
        public sealed record Parting(string Id, XElement Of, XElement? Around, List<string> Links);

        private readonly List<Parting> _partings = [];
        private int _partedIn;

        /// <summary>What had to go in the present step. Several steps may be turned in one, and what is gone after the first of them may be there again after the last.</summary>
        public List<Parting> Partings
        {
            get
            {
                if (_partedIn != _history.Number) (_partedIn, _) = (_history.Number, _partings.RemoveAll(_ => true));
                return _partings;
            }
        }

        public void Insert(XElement to, XElement part, XNode? next)
        {
            _history.Loosen(part);
            if (next?.Parent == to) next.AddBeforeSelf(part); else ProjectParts.Place(to, part);
        }

        /// <summary>Everything that says where a device is, among the rooms and among the trades.</summary>
        public static IEnumerable<XElement> Places(KnxProject file) =>
            file.Data.Elements(file.Ns + "Installations").Elements().Elements().Where(e => e.Name.LocalName is "Locations" or "Buildings" or "Trades").Descendants(file.Ns + "DeviceInstanceRef");

        /// <summary>The device, and whether it is about a trade. A device is in one room and in one trade.</summary>
        public static (string Device, bool IsTrade) PlaceOf(XElement name) => PlaceOf(name, name.Parent!);
        public static (string Device, bool IsTrade) PlaceOf(XElement name, XElement around) => (ProjectParts.Short((string?)name.Attribute("RefId") ?? ""), around.Name.LocalName == "Trade");

        /// <summary>Takes back what is not the last step here.</summary>
        /// <param name="wanted">What is taken back together.</param>
        /// <param name="former">All that was done. What of it was taken back before goes too as far as it shows again now.</param>
        /// <param name="isPart">These are only some of its values. What had followed from them has to be worked out anew.</param>
        /// <param name="begin">Told before each of them. It gives the way back.</param>
        /// <returns>What is gone by it, and what counts again.</returns>
        public Taken TakeBack(IReadOnlyList<Done> wanted, IEnumerable<Done> former, bool isPart, Func<Done, IReadOnlyList<HistoryEdit>> begin)
        {
            // What is done on the way back is nobody's work.
            HashSet<int> together = [.. wanted.Select(d => d.Number), _history.Number];
            var newest = wanted.Max(d => d.Number);
            List<Done> all = isPart ? [.. wanted] : [.. wanted.Concat(former.Where(d => d.Number < newest && !together.Contains(d.Number))).OrderByDescending(d => d.Number)];
            // What is turned now. Several go together when something has its place only with the next one.
            var (rounds, some, isWhole, shown) = (new List<IReadOnlyList<HistoryEdit>>(), new List<Done>(), true, new Shown(this));
            Dictionary<int, bool>? before = null;
            _turned.Clear();
            Begin();
            try
            {
                for (var i = 0; i < all.Count && !IsRefused; i++)
                {
                    var isWanted = together.Contains(all[i].Number);
                    // Somebody else was faster, or it was taken back before.
                    if (!isPart && IsGone(all[i].Number))
                    {
                        _back = (all[i], together);
                        var isAlone = rounds.Count == 0;
                        foreach (var r in rounds) shown.Add(r);
                        if (shown.Of(all[i], isWanted) is not { Count: > 0 } rest) continue;
                        begin(all[i]);
                        foreach (var e in rest) (e.IsQuiet, e.IsRest) = (false, true);
                        rounds.AddRange(Rounds(rest));
                        if (isAlone) InRounds(rounds, [], false, Turn);
                        continue;
                    }
                    if (!isWanted) continue;
                    _back = (all[i], together);
                    some.Add(all[i]);
                    rounds.AddRange(Rounds(begin(all[i])));
                    var isDone = InRounds(rounds, Following(i + 1), true, Turn);
                    isWhole &= IsWhole;
                    if (!isDone) before ??= new(_turned);
                    Count(isDone);
                }
                // The next one was not to be turned after all.
                if (rounds.Count > 0 && !IsRefused) { InRounds(rounds, [], false, Turn); isWhole &= IsWhole; Count(true); }
                return new([.. _turned.Where(t => t.Value).Select(t => t.Key)], [.. _turned.Where(t => !t.Value).Select(t => t.Key)]);
            }
            finally { _back = null; _turned.Clear(); }

            int Turn(IReadOnlyList<HistoryEdit> way, int most) => new Turn(this, way, true, _back!.Value.What.Clock, isPart).Run(most);

            // What it had taken back itself counts again from here on. An older one of them has to leave what that needs.
            void Count(bool isDone)
            {
                if (isPart) { some.Clear(); return; }
                if (isDone && before != null) { _turned.Clear(); foreach (var (n, isGone) in before) _turned[n] = isGone; before = null; }
                foreach (var d in some) Turned(_turned, d, isWhole || !isDone);
                if (isDone) { some.Clear(); isWhole = true; }
            }

            IEnumerable<HistoryEdit> Following(int next)
            {
                var turned = new Dictionary<int, bool>(_turned);
                foreach (var d in some) Turned(turned, d, true);
                foreach (var d in all.Skip(next))
                {
                    if (!together.Contains(d.Number) || !isPart && (turned.TryGetValue(d.Number, out var isGone) ? isGone : _gone.Contains(d.Number))) continue;
                    Turned(turned, d, true);
                    foreach (var e in d.Edits.Reverse()) yield return e.Reversed;
                }
            }

            static void Turned(Dictionary<int, bool> turned, Done d, bool isWhole)
            {
                foreach (var n in d.Taken.Back) turned[n] = false;
                if (isWhole) foreach (var n in d.Taken.Again.Append(d.Number)) turned[n] = true;
            }
        }

        /// <summary>
        /// What has become another in a step that takes something back. Something that was taken back before may show again by
        /// that: a value that had been covered by a later one, or a thing that was not there then.
        /// </summary>
        private sealed class Shown(Meeting own)
        {
            /// <summary>The values, links and places, see <see cref="SpotOf(XElement, XElement?)"/>.</summary>
            private readonly HashSet<object> _spots = [];
            /// <summary>What was taken out, and what has come from nowhere, with all that is in it.</summary>
            private readonly HashSet<XElement> _out = [], _came = [];
            private int _seen;

            public void Add(IEnumerable<HistoryEdit> all)
            {
                foreach (var edit in all)
                    switch (edit)
                    {
                        case ValueEdit { Name.LocalName: "Links" } v: foreach (var id in ObjectLinks.Between(v.From, v.To)) _spots.Add(SpotOfLink(v.Of, id)); break;
                        case ValueEdit v: _spots.Add(SpotOf(v.Of, v.Name.LocalName)); break;
                        case PartEdit { Part: XElement e } p:
                            _spots.Add(SpotOf(e, p.Around));
                            if (ProjectParts.IsThing(e)) { if (!p.HasCome) _out.Add(e); else if (!_out.Remove(e)) _came.Add(e); }
                            else if (p.HasCome && ProjectParts.KeyOf(e, p.Around) != null) _came.Add(e);
                            break;
                    }
            }

            /// <summary>The way back from something, as far as it shows again. Nobody else may have worked on just that since.</summary>
            /// <param name="isWanted">It shall be taken back now too. Otherwise nothing goes away that has come just now.</param>
            public List<HistoryEdit> Of(Done done, bool isWanted)
            {
                var recent = own._history.Recent;
                Add(recent.Skip(_seen));
                _seen = recent.Count;
                var ways = done.Edits.OfType<PartEdit>().Where(p => p.Part is XElement e && Turn.KeyOf(e, p.Around) != null).ToLookup(p => Turn.KeyOf((XElement)p.Part, p.Around)!);
                return [.. done.Edits.Reverse().Select(Back).OfType<HistoryEdit>()];

                HistoryEdit? Back(HistoryEdit edit) => edit switch
                {
                    // It is worked out anew from the parameters.
                    PartEdit { Part: XElement { Name.LocalName: ProjectParts.Tree } } => null,
                    ValueEdit { Name.LocalName: "Links" } v => own.At(v.Of) is { } of ? Links(v, of) : null,
                    ValueEdit v when !Turn.IsBook(v) => Value(v),
                    PartEdit { Part: XElement e } p when Turn.KeyOf(e, p.Around) is { } key => SpotOf(e, p.Around) is var spot && (isWanted || !ways[key].First().HasCome) && IsFree(spot)
                        && (IsNew(spot) || ways[key].Any(w => IsIn(w.Around))) ? p.Reversed : null,
                    PartEdit { Part: XElement e } p when Turn.RecordOf(p, e) == null => There(p.Around) is { } to && SpotOf(e, p.Around) is var spot && (IsIn(to) || IsNew(spot))
                        && (ProjectParts.IsHolder(e) || IsFree(spot)) ? p.Reversed : null,
                    _ => null,
                };

                HistoryEdit? Value(ValueEdit v)
                {
                    // A parameter is not there while it has its usual value.
                    var now = own.At(v.Of);
                    if ((now ?? (v.Of.Name.LocalName == Parameter ? There(ProjectParts.HomeOf(v.Of)) : null)) is not { } of) return null;
                    var spot = SpotOf(now ?? v.Of, v.Name.LocalName);
                    return (IsIn(of) || IsNew(spot)) && IsFree(spot) && (ProjectParts.IsThing(of) || ProjectParts.IsHolder(of) || IsFree(SpotOf(of))) ? v.Reversed : null;
                }

                // What only holds others is not there when there is nothing in it.
                XElement? There(XElement? around)
                {
                    for (var e = around; e != null; e = ProjectParts.HomeOf(e)) if (own.At(e) is { } now) return now; else if (!ProjectParts.IsHolder(e)) break;
                    return null;
                }

                // Only some of the links may show again.
                HistoryEdit? Links(ValueEdit v, XElement of)
                {
                    var all = ObjectLinks.Between(v.From, v.To).ToList();
                    var some = all.Where(id => SpotOfLink(of, id) is var spot && (IsIn(of) || IsNew(spot)) && IsFree(spot)).ToHashSet();
                    if (some.Count == 0 || some.Count == all.Count) return some.Count == 0 ? null : v.Reversed;
                    var (from, to) = (ObjectLinks.Split(v.From), ObjectLinks.Split(v.To));
                    return new ValueEdit(v.Of, v.Name, v.To, string.Join(' ', from.Where(id => to.Contains(id) || some.Contains(id)).Concat(to.Where(id => !from.Contains(id) && !some.Contains(id))))) { Round = v.Round };
                }

                bool IsFree(object spot) => own.IsFree(spot, done.Clock);
                // It has become another now. Or it was covered when the step was taken back, and shows since something else has uncovered it.
                bool IsNew(object spot) => _spots.Contains(spot) || isWanted && own.TakerOf(done.Number) is { } taker && !(own._spots.TryGetValue(spot, out var each) && each.Exists(t => t.Number == taker.Number));
            }

            private bool IsIn(XElement e) => own.IsLive(e) && e.AncestorsAndSelf().Any(_came.Contains);
        }

        /// <summary>Some things are turned now, one after the other. What was before does not matter to them.</summary>
        public void Begin() => _instead.Clear();

        private static List<IReadOnlyList<HistoryEdit>> Rounds(IReadOnlyList<HistoryEdit> all)
        {
            if (all.All(e => e.Round == all[0].Round)) return all.Count == 0 ? [] : [all];
            var rounds = new List<IReadOnlyList<HistoryEdit>>();
            for (int start = 0, end; start < all.Count; start = end)
            {
                for (end = start + 1; end < all.Count && all[end].Round == all[start].Round;) end++;
                rounds.Add([.. all.Skip(start).Take(end - start)]);
            }
            return rounds;
        }

        /// <summary>What was done in several rounds is turned in as many. In between each thing is where it was then, and whatever counts for one counts there.</summary>
        /// <param name="rounds">What is to be done. What was done is taken out.</param>
        /// <param name="ahead">What follows after all of it.</param>
        /// <param name="canWait">What cannot be done alone may be left, to be done together with that.</param>
        /// <param name="turn">Does a round. It tells how much of what follows has to be done together with it, and has done nothing then. So much of it can be.</param>
        /// <returns>Whether all is done.</returns>
        private bool InRounds(List<IReadOnlyList<HistoryEdit>> rounds, IEnumerable<HistoryEdit> ahead, bool canWait, Func<IReadOnlyList<HistoryEdit>, int, int> turn)
        {
            var (isWhole, isDone, left) = (true, true, rounds.Sum(r => r.Count));
            while (rounds.Count > 0 && isDone && !IsRefused)
            {
                (IsWhole, _ahead) = (true, rounds.Skip(1).SelectMany(r => r).Concat(ahead));
                _history.BeginRound();
                var next = left - rounds[0].Count;
                var more = turn(rounds[0], canWait ? int.MaxValue : next);
                if (more > next) isDone = false;
                else if (more > 0)
                {
                    var together = rounds[0].ToList();
                    var count = 1;
                    for (; more > 0; count++) { together.AddRange(rounds[count]); more -= rounds[count].Count; }
                    rounds.RemoveRange(1, count - 1);
                    rounds[0] = together;
                }
                else
                {
                    rounds.RemoveAt(0);
                    (left, isWhole) = (next, isWhole && IsWhole);
                }
            }
            (IsWhole, _ahead) = (isWhole, []);
            return isDone;
        }

        /// <param name="wanted">What is to be done, one after the other.</param>
        /// <param name="isUndo">A step is taken back.</param>
        /// <param name="since">When the step began.</param>
        /// <param name="ahead">What is done after it, when several steps are turned at once.</param>
        public void Do(IReadOnlyList<HistoryEdit> wanted, bool isUndo, long since, IEnumerable<HistoryEdit>? ahead = null) => InRounds(Rounds(wanted), ahead ?? [], false, (way, most) =>
        {
            if (_last > since)
            {
                var more = new Turn(this, way, isUndo, since).Run(most);
                // What comes out of that may be other than it was, also for a step that is done again after this one and began when the others were through.
                if (more == 0 && ahead != null) _last = ++_history.Clock;
                return more;
            }
            // Nobody else has done anything since then, so all is as it was.
            foreach (var e in way)
            {
                _history.Begin(e);
                if (!Products(e, isUndo)) _history.Exactly(e);
            }
            return 0;
        });

        /// <summary>Gives something another number than it should have, because that one is taken.</summary>
        public void Give(XElement e, XName name, string given)
        {
            var now = (string?)e.Attribute(name);
            if (now == given) return;
            _instead[(e, name)] = (_instead.TryGetValue((e, name), out var i) && i.Given == now ? i.Wanted : now, given);
            e.SetAttributeValue(name, given);
        }

        /// <summary>Tells what has become of a number. That is of no interest when the thing goes on to another one.</summary>
        public void TellNumber(XElement e, string text) => Tell(text, e);

        /// <summary>Whether something has a number only because this one was taken.</summary>
        private bool IsInstead(XElement e, XName name, string? wanted, string? now)
        {
            if (!_instead.TryGetValue((e, name), out var i) || i.Given != now || i.Wanted != wanted) return false;
            _news.RemoveAll(n => n.About == e);
            return true;
        }

        /// <summary>Products are only added to a project that several people work in. What one of them has brought in may be in use elsewhere.</summary>
        private bool Products(HistoryEdit edit, bool isUndo)
        {
            switch (edit)
            {
                case FileEdit f when KnxProject.IsOfProducts(f.Name):
                    if (!isUndo && f.To is { } data) _file.Bring(f.Name, data);
                    return true;
                case PartEdit p when ProjectParts.IsOfProducts(p.Around):
                    if (isUndo || p is not { HasCome: true, Part: XElement e } || At(p.Around) is not { } to) return true;
                    if (ProjectParts.Find(to, e) is { } same) KnxProject.Join(same, e); else Insert(to, e.Parent == null ? e : new(e), p.Next);
                    return true;
                case ValueEdit v when ProjectParts.IsOfProducts(v.Of):
                    if (!isUndo && v.To != null) At(v.Of)?.SetAttributeValue(v.Name, v.To);
                    return true;
                default: return false;
            }
        }

        /// <summary>
        /// Where something is taken from in a step, and where it comes to. The places between do not matter: it stays where it is
        /// until it goes to the last one. But what is done to it on the way does matter.
        /// </summary>
        private sealed class Way(XElement part, XElement? from, int first, bool isName)
        {
            public XElement Part = part;
            public XElement? From = from;
            /// <summary>Where it has come from nowhere.</summary>
            public XElement? Came;
            public XElement? To;
            public XNode? Next;
            public int First = first, Last;
            /// <summary>It is no thing itself, and only says that a device is in a room or in a trade.</summary>
            public readonly bool IsName = isName;
            public bool IsLeaving => From != null && To == null;
            /// <summary>It is left where it is.</summary>
            public bool Stays;
            /// <summary>Several steps are turned together, and somebody else has moved it between two of them. It goes no further than that.</summary>
            public bool IsBroken;
            /// <summary>It was taken from where it was, and it has come to where it goes.</summary>
            public bool HasLeft, IsOver;
            /// <summary>What has to wait for it, because it is not there now.</summary>
            public readonly List<int> Later = [];
            public bool? CanCome;
            public bool IsDecided;
            /// <summary>It goes away later in any case, so it does not matter that it has no place now.</summary>
            public bool IsPassing;
            /// <summary>What was in it and goes on from there. It comes by itself, for this one has no place.</summary>
            public readonly List<Way> Saved = [];
        }

        /// <summary>The links of a group object in older files, where each is an element. All of them are written anew when one changes.</summary>
        private sealed class OldLinks(XElement record)
        {
            public readonly XElement Record = record;
            public readonly List<XElement> From = [], To = [];
            public int Last;
        }

        private sealed class Turn(Meeting own, IReadOnlyList<HistoryEdit> wanted, bool isUndo, long since, bool isPart = false)
        {
            private readonly KnxProject _file = own._file;
            private readonly History _history = own._history;
            private readonly Dictionary<object, Way> _ways = [];
            private readonly Dictionary<XElement, OldLinks> _links = [];
            /// <summary>What comes back or is new, by the short identifier.</summary>
            private readonly HashSet<string> _coming = [];
            /// <summary>Devices that the step leaves alone, and those of which it leaves alone what belongs to their program.</summary>
            private readonly HashSet<XElement> _closed = [], _others = [];
            /// <summary>Devices whose parameters are put together from those of several people.</summary>
            private readonly HashSet<XElement> _mixed = [];
            /// <summary>What says nothing yet, and shall come with the first thing in it.</summary>
            private readonly HashSet<XElement> _empty = [];
            /// <summary>Devices that the step wants to change, and those that it has changed.</summary>
            private readonly HashSet<XElement> _tried = [], _done = [];
            /// <summary>What has another number or another place now. The devices in it, or linked with it, still have the old number.</summary>
            private readonly HashSet<XElement> _renumbered = [];
            private readonly List<ValueEdit> _marks = [];
            private readonly List<FileEdit> _files = [];
            /// <summary>Something was done, and there was something to do besides the marks.</summary>
            private bool _isAny, _isMore;
            private ILookup<(string, bool), XElement>? _names;

            /// <param name="most">So much of what follows may be done together with it.</param>
            /// <returns>So much of it has to be. Nothing is done then.</returns>
            public int Run(int most)
            {
                var start = _history.Recent.Count;
                Look();
                Place();
                if (Needed(most) is > 0 and var more) return more;
                Decide();
                if (own.IsRefused) return 0;
                for (var i = 0; i < wanted.Count; i++) Do(i);
                foreach (var edit in wanted) if (edit is PartEdit { HasCome: false, Was: not null } p) p.Return();
                // Two of them wait for each other: a house comes back with a floor in it, and shall be in that floor. Better nothing than a half.
                if (_ways.Values.FirstOrDefault(w => w.Later.Count > 0) is { } stuck) { own.Refuse(NoWay(stuck)); return 0; }
                foreach (var f in _files) { _history.Begin(f); var before = _history.Count; File(f); _isAny |= _history.Count > before; }
                foreach (var v in _marks) if (_isAny || !_isMore) Mark(v);
                if (own.IsRefused) return 0;
                _history.BeginRepairs();
                new Repairs(_file, own, isUndo).Do([.. _history.Recent.Skip(start)], _mixed);
                return 0;
            }

            private void Do(int i)
            {
                var edit = wanted[i];
                if (Awaited(i, edit) is { } first) { first.Later.Add(i); return; }
                var (before, way) = (_history.Count, WayOf(edit));
                // What is noted of a device has to be there before it goes.
                if (_isAny && way is { IsLeaving: true, Stays: false } && _marks.Count > 0)
                    foreach (var v in _marks.Where(v => v.Of.AncestorsAndSelf().Contains(way.Part)).ToList()) { Mark(v); _marks.Remove(v); }
                _history.Begin(edit);
                if (IsBook(edit)) { _marks.Add((ValueEdit)edit); return; }
                Do(i, edit);
                _isMore = true;
                var isDone = _history.Count > before;
                _isAny |= isDone;
                if (DeviceOf(edit) is { } device) { _tried.Add(device); if (isDone) _done.Add(device); }
                else if (isDone && edit is ValueEdit { Name.LocalName: "Address", Of: var of } && own.At(of) is { } other) _renumbered.Add(other);
                else if (isDone && edit is PartEdit { Part: XElement { Name.LocalName: "Line" or "Segment" } part }) _renumbered.Add(part);
                if (way?.Last != i) return;
                way.IsOver = true;
                var all = way.Later.ToList();
                way.Later.Clear();
                foreach (var later in all) Do(later);
            }

            /// <summary>What has to come first, when an edit is about something that is not there now, and that the step brings later.</summary>
            private Way? Awaited(int i, HistoryEdit edit)
            {
                if (WayOf(edit) is { } w)
                {
                    var first = i != w.Last || w.Stays ? null : (w.HasLeft ? null : On(w.IsName ? w.From : w.Part.Parent)) ?? On(w.To) ?? In(w);
                    // That comes together with it.
                    return first != null && w.Saved.Contains(first) ? null : first;
                }
                return IsBook(edit) ? null : On(edit switch { ValueEdit v => v.Of, TextEdit t => t.Of.Parent, PartEdit p => p.Around, _ => null });

                // The place is in what shall go there, and goes out of it later.
                Way? In(Way w)
                {
                    if (w.IsName || w.To?.Ancestors().Contains(w.Part) != true) return null;
                    return w.To.AncestorsAndSelf().TakeWhile(e => e != w.Part).Select(e => _ways.GetValueOrDefault(e)).FirstOrDefault(v => v is { IsOver: false, Stays: false, To: not null });
                }

                // Whether a place is on its way itself.
                Way? On(XElement? place)
                {
                    for (var e = place; e != null && !own.IsLive(e); e = ProjectParts.HomeOf(e)) if (_ways.TryGetValue(e, out var way) && way is { IsOver: false, Stays: false, To: not null }) return way;
                    return null;
                }
            }

            private string NoWay(Way w) => $"{own.NameOf(w.Part)} cannot be moved to its location.";

            private Way? WayOf(HistoryEdit edit) => edit is PartEdit { Part: XElement e } p && RecordOf(p, e) == null && KeyOf(e, p.Around) is { } key ? _ways.GetValueOrDefault(key) : null;

            /// <summary>Something stays that should have gone, or the other way round.</summary>
            private void Leave(bool isOnlyMissing)
            {
                // When what it was done to is not there any more, nothing is left of the step either.
                if (!isOnlyMissing || !isUndo) own.IsWhole = false;
            }

            /// <summary>Whether nobody has set or moved just this since the step that is taken back. When it is the same as then because somebody wants it so, it stays.</summary>
            private bool IsFree(object spot) => !isUndo || own.IsFree(spot, since);

            /// <summary>What only keeps book of a device: when it was changed, and what was loaded into it.</summary>
            public static bool IsBook(HistoryEdit e) => e is ValueEdit { Name.LocalName: var name } v && (name == "LastModified" || v.Of.Name.LocalName == Device && Marks.Contains(name));

            private void Do(int i, HistoryEdit edit)
            {
                if (own.Products(edit, isUndo)) return;
                switch (edit)
                {
                    case ForeignEdit: _history.Exactly(edit); break;
                    // What an app keeps with a device lies in a file that goes with its element.
                    case FileEdit f: _files.Add(f); break;
                    case ValueEdit v: Value(v); break;
                    case TextEdit t when t.Of.Parent is { } around && own.IsLive(around): if (!isUndo || t.Of.Value == t.From) t.Of.Value = t.To; break;
                    case PartEdit { Part: XText t } p: Text(p, t); break;
                    case PartEdit { Part: XElement e } p:
                        if (RecordOf(p, e) is { } record) { if (_links.TryGetValue(record, out var l) && l.Last == i) Link(l); }
                        else if (KeyOf(e, p.Around) is { } key) Go(_ways[key], i);
                        else Part(p, e);
                        break;
                }
            }

            public static object? KeyOf(XElement e, XElement around) => ProjectParts.IsThing(e) ? e : e.Name.LocalName == "DeviceInstanceRef" ? PlaceOf(e, around) : null;

            public static XElement? RecordOf(PartEdit p, XElement e) => e.Name.LocalName == "Connectors" ? p.Around.Name.LocalName == "ComObjectInstanceRef" ? p.Around : null
                : p.Around.Name.LocalName == "Connectors" && ProjectParts.HomeOf(p.Around) is { Name.LocalName: "ComObjectInstanceRef" } record ? record : null;

            private static XElement? DeviceOf(HistoryEdit edit)
            {
                for (var e = edit switch { ValueEdit v => v.Of, PartEdit { Part: XElement { Name.LocalName: Device } d } => d, PartEdit p => p.Around, _ => null }; e != null; e = ProjectParts.HomeOf(e)) if (e.Name.LocalName == Device) return e;
                return null;
            }

            private void Look()
            {
                for (var i = 0; i < wanted.Count; i++)
                {
                    if (wanted[i] is not PartEdit { Part: XElement e } p || ProjectParts.IsOfProducts(p.Around)) continue;
                    if (RecordOf(p, e) is { } record)
                    {
                        if (!_links.TryGetValue(record, out var l)) _links[record] = l = new(record);
                        l.Last = i;
                        // The element around them comes and goes empty, or with all of them.
                        var isAll = e.Name.LocalName == "Connectors";
                        foreach (var link in isAll ? (p.Copy ?? e).Elements() : [e])
                            if (!p.HasCome) { if (!l.To.Remove(link)) l.From.Add(link); }
                            else if (p.Next is XElement next && l.To.IndexOf(next) is var at and >= 0) l.To.Insert(at, link);
                            else if (link.Name.LocalName == "Send") l.To.Insert(0, link);
                            else l.To.Add(link);
                    }
                    else if (KeyOf(e, p.Around) is { } key)
                    {
                        if (!_ways.TryGetValue(key, out var w)) _ways[key] = w = new(e, p.HasCome ? null : p.Around, i, key != e) { Came = p.HasCome ? p.Around : null, HasLeft = p.HasCome };
                        else if (w.IsBroken |= !p.HasCome && w.To != p.Around) continue;
                        (w.To, w.Next, w.Last) = (p.HasCome ? p.Around : null, p.Next, i);
                        if (p.HasCome) w.Part = e;
                    }
                }
            }

            /// <summary>Finds the place that each thing comes to.</summary>
            private void Place()
            {
                // What goes into something that is there only for a moment goes with it.
                while (_ways.Values.Where(w => w.To != null && Within(w.To) is { From: null, To: null }).ToList() is { Count: > 0 } more) foreach (var w in more) w.To = null;
                foreach (var w in _ways.Values.Where(w => w.To != null).ToList()) if (!CanCome(w) && w is { From: null, IsName: false } && !own.IsLive(w.Part) && Save(w, w.Part)) CanCome(w);
            }

            /// <summary>How much of what follows has to be done together with this. Something has no place now, but goes on to one that is not there yet.</summary>
            private int Needed(int most)
            {
                var without = _ways.Where(w => w.Value is { To: not null, IsPassing: false, IsBroken: false } v && !CanCome(v)).ToDictionary(w => w.Key, w => w.Value.To!);
                if (most == 0 || without.Count == 0) return 0;
                var (count, needed, places) = (0, 0, new Dictionary<XElement, XElement?>());
                foreach (var edit in own._ahead)
                {
                    if (++count > most) break;
                    if (edit is not PartEdit { Part: XElement e } p || KeyOf(e, p.Around) is not { } key) continue;
                    if (key == e) places[e] = p.HasCome ? p.Around : null;
                    if (!p.HasCome) continue;
                    // It goes on to another place, or its place comes itself.
                    if (without.ContainsKey(key)) without[key] = p.Around;
                    foreach (var (k, to) in without) if (WillBe(to)) { without.Remove(k); needed = count; }
                }
                return needed;

                bool WillBe(XElement place)
                {
                    var e = place;
                    for (var n = 0; e != null; n++)
                    {
                        // Two of them are in each other.
                        if (n > 1000) return false;
                        if (ProjectParts.IsThing(e))
                        {
                            if (places.TryGetValue(e, out var around)) { if (around == null) return false; e = around; continue; }
                            if (own.IsLive(e)) return true;
                            if (_ways.TryGetValue(e, out var w)) return w.To != null && CanCome(w);
                            if (e.Parent == null) return false;
                        }
                        e = ProjectParts.HomeOf(e);
                    }
                    return true;
                }
            }

            private void Decide()
            {
                foreach (var edit in wanted) if (DeviceOf(edit) is { } device && own.IsLive(device)) Decide(device, edit);
                Leave();
                var things = _ways.Values.Where(w => w is { IsName: false, To: not null }).ToList();
                foreach (var w in things) Decide(w);
                foreach (var w in things.SelectMany(w => w.Saved).Where(w => !w.IsName).ToList()) Decide(w);
                // The place that it should have left has to stay with it.
                foreach (var w in things)
                    if (w is { Stays: true, From: not null } && own.IsLive(w.Part) && Keep(w.Part, false).FindLast(w.Part.Ancestors().Contains) is { } place)
                        own.Tell($"{own.NameOf(place)} is not deleted, it contains {own.NameOf(w.Part)}.");
                foreach (var w in things.Concat(things.SelectMany(w => w.Saved))) if (w is { Stays: false, From: null }) foreach (var d in w.Part.DescendantsAndSelf()) if (IdOf(d) is { } id) _coming.Add(ProjectParts.Short(id));
                foreach (var w in _ways.Values) if (w.IsName) DecideName(w);
            }

            /// <summary>With another program the parameters and the group objects of a device mean something else.</summary>
            private void Decide(XElement device, HistoryEdit edit)
            {
                if (edit is ValueEdit { Name.LocalName: "Hardware2ProgramRefId" or "ProductRefId" } v && v.Of == device && v.From != v.To && own.TouchedBy(device, since) is { } by)
                {
                    Leave(false);
                    if (_closed.Add(device)) own.Tell($"{own.NameOf(device)} keeps its application program. {Has(by)} edited it since.");
                }
                else if (own.TouchedBy(device, Program, since) is { } other)
                {
                    Leave(false);
                    if (_others.Add(device)) own.Tell($"{own.NameOf(device)} has a different application program. {Has(other)} changed it.");
                }
            }

            /// <summary>What others have worked on stays, with all that it needs.</summary>
            private void Leave()
            {
                var touched = new Dictionary<XElement, string>();
                foreach (var w in _ways.Values) if (w is { IsName: false, IsLeaving: true } && own.IsLive(w.Part) && own.TouchedBy(w.Part, since) is { } by) touched[w.Part] = by;
                // A line that stays for one of its devices need not be told.
                foreach (var (e, by) in touched) if (!touched.Keys.Any(o => o != e && o.Ancestors().Contains(e))) own.Tell($"{own.NameOf(e)} is not deleted. {Has(by)} edited it since.");
                foreach (var e in touched.Keys) Keep(e, true);
            }

            /// <summary>Keeps something that should go, or only that which something is in, with all that this needs.</summary>
            /// <returns>What stays because of it, from the inside out.</returns>
            private List<XElement> Keep(XElement what, bool isItself)
            {
                var (kept, queue) = (new List<XElement>(), new Queue<XElement>());
                void Stay(IEnumerable<XElement> those)
                {
                    foreach (var e in those)
                    {
                        if (!_ways.TryGetValue(e, out var w)) continue;
                        // It goes somewhere else itself, with all that is in it.
                        if (w is { To: not null, Stays: false }) return;
                        if (!w.IsLeaving || w.Stays) continue;
                        w.Stays = true;
                        Leave(false);
                        kept.Add(e);
                        queue.Enqueue(e);
                    }
                }
                Stay(isItself ? what.AncestorsAndSelf() : what.Ancestors());
                while (queue.TryDequeue(out var s)) foreach (var n in ProjectParts.AllNamed(s).Distinct()) if (_file.Find(n) is { } named) Stay(named.AncestorsAndSelf());
                return kept;
            }

            /// <summary>What something is in when the step is done, from the inside out, and itself first.</summary>
            private IEnumerable<XElement> Up(XElement? e)
            {
                // Two that shall be in each other would never end.
                for (var n = 0; e != null && n < 1000; n++)
                {
                    yield return e;
                    e = _ways.TryGetValue(e, out var w) && w is { To: { } to, Stays: false } ? to : ProjectParts.HomeOf(e);
                }
            }

            private void Decide(Way w)
            {
                if (w.IsDecided) return;
                w.IsDecided = true;
                // First of all what it is in, and what it comes to, for that may not come back.
                foreach (var place in new[] { w.Part.Parent, w.To })
                    for (var e = place; e != null; e = ProjectParts.HomeOf(e)) if (_ways.TryGetValue(e, out var around) && around is { IsName: false, To: not null }) Decide(around);
                if (IsLeft(w.To!)) w.CanCome = null;
                // What the step brings may have something in it that goes on from there.
                var (isHere, isIn) = (own.IsLive(w.Part), w.From != null && IsComing(w.Part.Parent));
                // Also when that has no place itself, or does not stay.
                if (w.From != null && !isHere && !isIn && IsWithout(w.Part.Parent)) (w.From, w.Came, w.HasLeft) = (null, w.To, true);
                if (w.From == null)
                {
                    // Somebody else has brought it already. When it is where it had come to first, it goes on from there.
                    if (isHere)
                    {
                        if (w.To == w.Came || w.Part.Parent is not { } first || own.At(w.Came!) != first || !CanCome(w) || Up(w.To).Contains(w.Part)) w.Stays = true;
                        else (w.From, w.HasLeft) = (first, false);
                    }
                    else if (isUndo && own.TakenOutBy(w.Part, since) is { } by) { w.Stays = true; own.Tell($"{own.NameOf(w.Part)} is not restored. {Has(by)} deleted it since."); }
                    else if (!CanCome(w) && !(Save(w, w.Part) && CanCome(w))) { w.Stays = true; if (!w.IsPassing) { Leave(false); TellPlace(w); } }
                    else
                        foreach (var d in w.Part.DescendantsAndSelf())
                        {
                            if (IdOf(d) is not { } id || _file.Find(id) is not { } other || other == d || _file.CameTwice(id)) continue;
                            if (_ways.TryGetValue(other, out var old) && old.IsLeaving) { w.Stays |= old.Stays; continue; }
                            own.Refuse($"The identifier {id} is already in use.");
                            return;
                        }
                }
                else if (!isHere && !isIn) { w.Stays = true; Leave(true); Miss(w.Part); }
                else if (isUndo && (isIn ? w.From : own.At(w.From)) != w.Part.Parent || !isIn && !IsFree(SpotOf(w.Part)))
                {
                    w.Stays = true;
                    // It may be where it should go. A place in between was not there any more, or somebody else has put it there.
                    if (own.At(w.To!) != w.Part.Parent) own.Tell($"{own.NameOf(w.Part)} is not moved.{(own.TouchedBy(w.Part, since) is { } by ? $" {Has(by)} moved it since." : "")}");
                }
                // Somebody has put the place into what should go there.
                else if (!CanCome(w) || Up(w.To).Contains(w.Part)) { w.Stays = true; if (!w.IsPassing) { Leave(false); TellPlace(w); } }
            }

            /// <summary>What has no place does not come, but what was in it may go on from there to a place that is there. It may even go into that itself then.</summary>
            /// <returns>Whether there was something.</returns>
            private bool Save(Way w, XElement from)
            {
                foreach (var e in from.Elements())
                {
                    var key = KeyOf(e, from);
                    if (key != null && _ways.ContainsKey(key)) continue;
                    if (key == null || Further(key, out _) is not { } to) { Save(w, e); continue; }
                    w.Saved.Add(_ways[key] = new(e, null, w.First, key != e) { Came = to, To = to, Last = w.Last, HasLeft = true });
                    w.CanCome = null;
                }
                return w.Saved.Count > 0;
            }

            private void DecideName(Way w)
            {
                var name = (string?)w.Part.Attribute("RefId") ?? "";
                // It was there only for a moment.
                if (w is { From: null, To: null }) return;
                if (w.IsLeaving) { w.Stays = Stays(name) || !IsFree(PlaceOf(w.Part, w.From!)); return; }
                if (IsLeft(w.To!)) w.CanCome = null;
                if (!WillBeThere(name) || !CanCome(w)) { w.Stays = true; if (!w.IsPassing) Leave(!WillBeThere(name)); return; }
                if (!isUndo) return;
                // It goes back only from where the step has put it. When that room is not there any more, the device may be in none.
                var now = NamesOf(w).ToList();
                w.Stays = w.From == null ? now.Count > 0 || own.TakenOutBy(PlaceOf(w.Part, w.Came!), since) != null
                    : !IsComing(w.From) && (own.At(w.From) is { } from ? !now.Exists(n => n.Parent == from) || !IsFree(PlaceOf(w.Part, w.From)) : now.Count > 0);
                if (w.Stays && _file.Find(name) is { } device && now is [{ Parent: { } room }, ..] && own.At(w.To!) != room) own.Tell($"{own.NameOf(device)} remains in {own.NameOf(room)}.");
            }

            /// <summary>The elements that name the same device in the rooms or in the trades.</summary>
            private IEnumerable<XElement> NamesOf(Way w)
            {
                _names ??= Places(_file).ToLookup(PlaceOf);
                return _names[PlaceOf(w.Part, w.To ?? w.From!)].Where(own.IsLive);
            }

            /// <summary>Whether something is not there now, and comes with something that the step brings.</summary>
            private bool IsComing(XElement? e) => e != null && !own.IsLive(e) && e.AncestorsAndSelf().Any(a => _ways.TryGetValue(a, out var w) && w is { From: null, To: not null, Stays: false });

            /// <summary>Whether a place will be there when something comes to it.</summary>
            private bool IsThere(XElement place)
            {
                for (var e = place; e != null; e = ProjectParts.HomeOf(e))
                {
                    if (!ProjectParts.IsThing(e)) continue;
                    if (own.IsLive(e)) return true;
                    if (_ways.TryGetValue(e, out var w)) return w is { To: not null, Stays: false } && CanCome(w);
                    if (e.Parent == null) return false;
                }
                return true;
            }

            /// <summary>Whether a place, or what it is in, does not come back though the step would bring it.</summary>
            private bool IsLeft(XElement place) => Up(place).Any(e => _ways.TryGetValue(e, out var w) && w is { Stays: true, To: not null } && !own.IsLive(e));

            private bool CanCome(Way w)
            {
                if (w.CanCome is { } known) return known;
                // Should they lie in each other, none of them can.
                w.CanCome = false;
                if (!w.IsName && w.From != null && !own.IsLive(w.Part) && !IsComing(w.Part.Parent) && !IsWithout(w.Part.Parent)) return false;
                // Its place is not there any more. But it goes on from there, and that is where it comes to now.
                if (!IsThere(w.To!) && Further(w.IsName ? PlaceOf(w.Part, w.To!) : w.Part, out w.IsPassing) is { } to) (w.To, w.Next) = (to, null);
                w.CanCome = IsThere(w.To!);
                return w.CanCome.Value;
            }

            /// <summary>The next place that something goes to later, of those that are there.</summary>
            /// <param name="isGone">There is none, and in the end it is gone.</param>
            private XElement? Further(object key, out bool isGone)
            {
                isGone = false;
                foreach (var edit in own._ahead)
                {
                    if (edit is not PartEdit { Part: XElement e } p || KeyOf(e, p.Around) is not { } other || !other.Equals(key)) continue;
                    isGone = !p.HasCome;
                    if (p.HasCome && !(key is XElement self && Up(p.Around).Contains(self)) && IsThere(p.Around)) return p.Around;
                }
                return null;
            }

            /// <summary>The next thing around a place that comes or goes itself.</summary>
            private Way? Within(XElement? place)
            {
                for (var e = place; e != null; e = ProjectParts.HomeOf(e)) if (_ways.TryGetValue(e, out var w)) return w;
                return null;
            }

            /// <summary>Whether something lies in what comes with this step, and that has no place or goes again at once.</summary>
            private bool IsWithout(XElement? e) => e != null && !own.IsLive(e) && e.AncestorsAndSelf().Any(a => _ways.TryGetValue(a, out var w) && w is { From: null } && (w.To == null || !CanCome(w)));

            /// <summary>Whether something that is named somewhere will be there in the end.</summary>
            private bool WillBeThere(string name) => _file.Find(name) is { } e ? !Up(e).Any(a => _ways.TryGetValue(a, out var w) && w is { IsLeaving: true, Stays: false }) : _coming.Contains(ProjectParts.Short(name));

            /// <summary>Whether something should have gone and stays.</summary>
            private bool Stays(string name) => _file.Find(name) is { } e && Up(e).Any(a => _ways.TryGetValue(a, out var w) && w is { IsLeaving: true, Stays: true });

            private void TellPlace(Way w)
            {
                for (var e = w.To; e != null; e = ProjectParts.HomeOf(e)) if (ProjectParts.IsThing(e) && !own.IsLive(e) && own.TellGone(IdOf(e))) break;
                own.Tell(w.From != null ? $"{own.NameOf(w.Part)} is not moved." : $"{own.NameOf(w.Part)} has no location.");
            }

            private void Miss(XElement e)
            {
                for (var t = e; t != null; t = ProjectParts.HomeOf(t)) if (ProjectParts.IsThing(t) && !own.IsLive(t) && own.TellGone(IdOf(t))) return;
            }

            /// <summary>Whether nothing is done in a place.</summary>
            private bool IsClosed(XElement place) =>
                Up(place).Any(e => _closed.Contains(e) || e != place && _others.Contains(e) || _ways.TryGetValue(e, out var w) && w is { IsLeaving: true, Stays: true });

            private void Go(Way w, int i)
            {
                if (i == w.Last)
                    foreach (var s in w.Saved)
                        if (!s.Stays && own.At(s.To!) is { } place && (!s.IsName || _file.Find((string?)s.Part.Attribute("RefId")) != null && !NamesOf(s).Any())) { Come(s, place, null); s.IsOver = true; }
                if (w.Stays) return;
                // It comes from nowhere, and goes on later. What is done to it on the way is done where it was then, if that is still there.
                if (i == w.First && i != w.Last && w is { From: null, To: not null, IsName: false } && w.Came != w.To && own.At(w.Came!) is { } first)
                {
                    Come(w, first, null);
                    (w.From, w.HasLeft) = (first, false);
                }
                if (i != w.Last) return;
                if (w.To == null) { Depart(w); return; }
                if (own.At(w.To, true) is not { } to) { own.Refuse($"The location of {own.NameOf(w.Part)} no longer exists."); return; }
                if (to.AncestorsAndSelf().Contains(w.Part)) { own.Refuse(NoWay(w)); return; }
                Depart(w);
                // Who comes last has put it there.
                if (w.IsName) foreach (var n in NamesOf(w).ToList()) n.Remove();
                Come(w, to, w.Next);
            }

            private void Come(Way w, XElement to, XNode? next)
            {
                // What has gone with something else has to be in there when that comes back.
                own.Insert(to, w.IsName && w.Part.Parent != null ? new(w.Part) : w.Part, next);
                // A room comes with the names of the devices in it.
                if (!w.IsName && w.Part.Descendants(_file.Ns + "DeviceInstanceRef").Any()) _names = null;
            }

            private void Depart(Way w)
            {
                if (w.HasLeft || w.From == null) return;
                w.HasLeft = true;
                if (w.IsName) { if (own.At(w.From) is { } from) NamesOf(w).FirstOrDefault(n => n.Parent == from)?.Remove(); }
                else if (!own.IsLive(w.Part)) Miss(w.Part);
                else
                {
                    // What is in it and goes somewhere else does not go with it.
                    if (w.To == null)
                        foreach (var o in _ways.Values)
                            if (o is { HasLeft: false, From: not null, To: not null, Stays: false } && (o.IsName ? o.From : o.Part).Ancestors().Prepend(o.IsName ? o.From : null).Contains(w.Part)) Depart(o);
                    w.Part.Remove();
                }
            }

            private void Value(ValueEdit v)
            {
                var name = v.Name.LocalName;
                if (IsClosed(v.Of)) return;
                if (name == "Links") { Link(v.Of, ObjectLinks.Split(v.From), ObjectLinks.Split(v.To), isUndo); return; }
                // It goes on with the numbers that were given.
                if (name == "LastUsedPuid" && (isUndo || (int?)v.Of.Attribute(v.Name) >= int.Parse(v.To ?? "0", CultureInfo.InvariantCulture))) return;
                if (name == "Address" && _ways.TryGetValue(v.Of, out var w) && w.Stays) return;
                if (IsMixed(v.Of, null, v.IsRest) && name == "IsActive") return;
                if (!ProjectParts.Named(name, v.To).All(WillBeThere)) { Leave(true); return; }
                // What the step brings back comes with its first value. When it is not there, it has none, and one that was another does not come again.
                var isNew = v.To != null && (!isUndo || v.From == null && (isPart || _empty.Contains(v.Of)) && IsFree(SpotOf(v.Of, name)));
                if (own.At(v.Of, isNew) is not { } e) { if (v.To != null) Leave(true); Miss(v.Of); return; }
                if (e != v.Of && ProjectParts.HomeOf(v.Of) is { } home && ProjectParts.IsKey(v.Of, home, v.Name)) return;
                var now = (string?)e.Attribute(v.Name);
                if (now == v.To || isUndo && now != v.From && !own.IsInstead(e, v.Name, v.From, now) || !IsFree(SpotOf(e, name))) return;
                if (isPart && ProjectParts.HomeOf(e) is { Name.LocalName: "ParameterInstanceRefs", Parent: { } device }) _mixed.Add(device);
                Set(e, v.Name, v.To, !isUndo && now != v.From, v.IsOver);
                // Without a value there is nothing to say of a parameter.
                if (v.To != null || e.Name.LocalName != Parameter || e.Parent is not { } all || !ProjectParts.IsEmpty(e, all)) return;
                e.Remove();
                if (!all.HasElements) all.Remove();
            }

            /// <param name="isMet">Somebody else has set another value at the same moment. The last one counts.</param>
            /// <param name="wasOver">That was so already when the others were faster the last time.</param>
            private void Set(XElement e, XName name, string? value, bool isMet, bool wasOver)
            {
                if (isMet) own.Over.Add((e, name));
                _history.SetOver(e, name, value, isMet || wasOver);
            }

            private void Text(PartEdit p, XText t)
            {
                if (IsClosed(p.Around) || own.At(p.Around, p.HasCome) is not { } e || e.HasElements) return;
                if (!p.HasCome) { if (!isUndo || e.Value == t.Value) e.RemoveNodes(); }
                else if (e.Value != t.Value && (!isUndo || e.Value.Length == 0)) e.Value = t.Value;
            }

            private void Mark(ValueEdit v)
            {
                if (IsClosed(v.Of) || own.At(v.Of) is not { } e) return;
                // What it was set for has not been done. But it may have gone off for something else in the step.
                if (_tried.Contains(v.Of) && !_done.Contains(v.Of) && !(v.To == null && v.Name.LocalName switch
                {
                    "IndividualAddressLoaded" => e.Ancestors().Any(_renumbered.Contains),
                    "CommunicationPartLoaded" => _renumbered.Any(r => r.Name.LocalName == "GroupAddress"),
                    _ => false,
                })) return;
                _history.Begin(v);
                var now = (string?)e.Attribute(v.Name);
                if (now == v.To || (isUndo ? now != v.From : v.Name.LocalName == "LastModified" && IsLater(now, v.To))) return;
                e.SetAttributeValue(v.Name, v.To);
            }

            private static bool IsLater(string? a, string? b) => DateTime.TryParse(a, CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind, out var x) && DateTime.TryParse(b, CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind, out var y) && x > y;

            private void File(FileEdit f)
            {
                if (_file.DataOf(f.Name) is { } id && _file.Find(id) != null != (f.To != null)) return;
                var now = _file.Archive.Read(f.Name);
                static bool Same(byte[]? a, byte[]? b) => a == null || b == null ? a == b : a.AsSpan().SequenceEqual(b);
                if (Same(now, f.To) || isUndo && !Same(now, f.From)) return;
                _file.SetFile(f.Name, f.To);
            }

            private void Link(OldLinks l)
            {
                static List<string> Of(List<XElement> links) => [.. links.Select(e => ObjectLinks.Of((string?)e.Attribute("GroupAddressRefId")))];
                // When a group address was deleted only its link was taken out, and the others are not in the lists.
                if (!IsClosed(l.Record)) Link(l.Record, Of(l.From), Of(l.To), isUndo && l.To.Exists(e => e.Name.LocalName == "Send"));
            }

            /// <param name="isFirst">The object shall send to the first one.</param>
            private void Link(XElement record, List<string> from, List<string> to, bool isFirst)
            {
                foreach (var id in to.Where(id => !from.Contains(id) && !WillBeThere(id)).ToList()) { to.Remove(id); Leave(true); own.TellGone(id); }
                foreach (var id in from.Except(to).Concat(to.Except(from)).Where(id => !IsFree(SpotOfLink(record, id))).ToList()) { from.Remove(id); to.Remove(id); }
                if (from.Exists(id => !to.Contains(id) && Stays(id))) to = [.. from.Where(id => to.Contains(id) || Stays(id)), .. to.Except(from)];
                if (to.SequenceEqual(from)) return;
                if (own.At(record, to.Except(from).Any()) is not { } e) { Leave(true); Miss(record); return; }
                var now = ObjectLinks.Of(e);
                var met = ObjectLinks.Meet(from, to, now, isFirst);
                if (!met.SequenceEqual(now)) ObjectLinks.Set(_file, e, met);
            }

            /// <summary>Whether something belongs to the parameters of a device that others have changed too. What follows from them is worked out anew then.</summary>
            /// <param name="isRest">Not all that was done with it is turned, so that what had followed from it does not fit either.</param>
            private bool IsMixed(XElement around, XElement? part, bool isRest)
            {
                for (var e = around; e != null; (part, e) = (e, ProjectParts.HomeOf(e)))
                {
                    if (e.Name.LocalName != Device) continue;
                    if (part?.Name.LocalName is not ("ParameterInstanceRefs" or "ModuleInstances" or "ComObjectInstanceRefs" or ProjectParts.Tree)) return false;
                    if (!isRest && !new[] { "ParameterInstanceRefs", "ModuleInstances", ProjectParts.Tree }.Any(p => own.TouchedBy(e, p, since) != null)) return false;
                    _mixed.Add(e);
                    return true;
                }
                return false;
            }

            private void Part(PartEdit p, XElement e)
            {
                if (IsClosed(p.Around)) return;
                if (IsMixed(p.Around, e, p.IsRest) && (e.Name.LocalName == ProjectParts.Tree || p.HasCome && e.Name.LocalName == "ModuleInstance")) return;
                // Two of these are never put together. When there is another one than there was, a step before has come out different.
                if (e.Name.LocalName == ProjectParts.Tree && own.At(p.Around) is { } device && ProjectParts.Find(device, e) is { } tree && (p.HasCome || tree != e)) { _mixed.Add(device); return; }
                if (ProjectParts.Named(e) is { } name && (p.HasCome ? !WillBeThere(name) : Stays(name))) { Leave(true); return; }
                if (p.HasCome) Put(p, e); else Take(p, e);
            }

            private void Put(PartEdit p, XElement e)
            {
                if (own.IsLive(e)) return;
                ProjectParts.Leave(e, p.Around);
                if (ProjectParts.IsEmpty(e, p.Around)) { _empty.Add(e); return; }
                if (!ProjectParts.IsHolder(e) && !IsFree(SpotOf(e, p.Around))) return;
                if (own.At(p.Around, true) is not { } to) { Leave(true); Miss(p.Around); return; }
                if (ProjectParts.Find(to, e) is { } there) Merge(there, e); else own.Insert(to, e, p.Next);
            }

            /// <summary>Two have made the same part. What was taken back comes only where there is nothing now.</summary>
            private void Merge(XElement to, XElement from)
            {
                foreach (var a in from.Attributes())
                {
                    if (a.IsNamespaceDeclaration || ProjectParts.IsKey(from, to.Parent!, a.Name)) continue;
                    if (a.Name.LocalName == "Links") Link(to, [], ObjectLinks.Split(a.Value), false);
                    else if ((string?)to.Attribute(a.Name) is var now && now != a.Value && (!isUndo || now == null && IsFree(SpotOf(to, a.Name.LocalName)))) Set(to, a.Name, a.Value, now != null, false);
                }
                foreach (var c in from.Elements().ToList())
                    if (ProjectParts.KeyOf(c, to) == null ? to.Elements().FirstOrDefault(o => ProjectParts.IsSame(o, c)) is not null : false) continue;
                    else if (ProjectParts.Find(to, c) is { } same) Merge(same, c);
                    else own.Insert(to, c, null);
                if (!from.HasElements && !to.HasElements && from.Value.Length > 0 && from.Value != to.Value && (!isUndo || to.Value.Length == 0)) to.Value = from.Value;
            }

            private void Take(PartEdit p, XElement e)
            {
                var now = own.IsLive(e) ? e : own.At(p.Around) is { } around ? ProjectParts.Find(around, e) : null;
                if (now?.Parent == null) return;
                // To take a parameter out is to give it its usual value, and somebody else has given it another one.
                if (!isUndo && e.Name.LocalName == Parameter && p.Copy?.Attribute("Value") is { } mine && now.Attribute("Value") is { } theirs && mine.Value != theirs.Value) Set(now, theirs.Name, null, true, false);
                if (!ProjectParts.IsHolder(e) && !IsFree(SpotOf(e, p.Around))) return;
                if (isUndo && p.Copy != null) Shrink(now, p.Copy);
                // Somebody has put something there since it was empty.
                else if (p.Copy == null || !ProjectParts.IsEmpty(p.Copy, p.Around) || ProjectParts.IsEmpty(now, now.Parent)) now.Remove();
            }

            /// <summary>Takes away what the step has brought, and leaves what others have done to it.</summary>
            private void Shrink(XElement now, XElement mine)
            {
                var around = now.Parent!;
                if (ProjectParts.IsSame(now, mine) && now.DescendantsAndSelf().All(e => e.Attributes().All(a => IsFree(SpotOf(e, a.Name.LocalName))))) { now.Remove(); return; }
                // One of its own has become that of somebody else.
                if (ProjectParts.KeyOf(now, around) == null) return;
                foreach (var a in mine.Attributes())
                {
                    if (a.IsNamespaceDeclaration || ProjectParts.IsKey(now, around, a.Name)) continue;
                    if (a.Name.LocalName == "Links") Link(now, ObjectLinks.Split(a.Value), [], false);
                    else if ((string?)now.Attribute(a.Name) == a.Value && IsFree(SpotOf(now, a.Name.LocalName))) now.SetAttributeValue(a.Name, null);
                }
                foreach (var c in mine.Elements())
                    if ((ProjectParts.KeyOf(c, now) != null ? ProjectParts.Find(now, c) : now.Elements().FirstOrDefault(o => ProjectParts.IsSame(o, c))) is { } same) Shrink(same, c);
                if (ProjectParts.IsEmpty(now, around)) now.Remove();
            }
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>The links of a group object to group addresses. Newer files have them in one attribute, and older ones in elements.</summary>
    internal static class ObjectLinks
    {
        /// <summary>The identifiers in an attribute, in the short form.</summary>
        public static List<string> Split(string? list) => [.. (list ?? "").Split(' ', StringSplitOptions.RemoveEmptyEntries).Select(ProjectParts.Short)];

        /// <summary>All links as short identifiers. The object sends to the first one.</summary>
        public static List<string> Of(XElement record) => [.. DeviceImage.Links(record).Select(ProjectParts.Short)];

        public static string Of(string? id) => ProjectParts.Short(id ?? "");

        /// <summary>The links that only one of two lists has.</summary>
        public static IEnumerable<string> Between(string? from, string? to)
        {
            var (a, b) = (Split(from), Split(to));
            return a.Except(b).Concat(b.Except(a));
        }

        public static void Set(KnxProject file, XElement record, IReadOnlyList<string> links)
        {
            if (record.Attribute("Links") != null || file.SchemaVersion >= 20 && record.Element(file.Ns + "Connectors") == null)
            {
                record.SetAttributeValue("Links", links.Count == 0 ? null : string.Join(' ', links));
                return;
            }
            // All of them are written anew, as everywhere in the program.
            var all = file.Container(record, "Connectors");
            var known = all.Elements().GroupBy(e => Of((string?)e.Attribute("GroupAddressRefId"))).ToDictionary(g => g.Key, g => g.First().Attributes().Select(a => new XAttribute(a)).ToArray());
            all.RemoveNodes();
            foreach (var (id, i) in links.Select((id, i) => (id, i)))
                all.Add(new XElement(file.Ns + (i == 0 ? "Send" : "Receive"), known.TryGetValue(id, out var said) ? said : [new XAttribute("GroupAddressRefId", (string?)file.Find(id)?.Attribute("Id") ?? id)]));
            if (links.Count == 0) all.Remove();
        }

        /// <summary>The links that an object has when somebody has changed them, and somebody else has changed them too.</summary>
        /// <param name="from">What the first one saw.</param>
        /// <param name="to">What they want.</param>
        /// <param name="now">What it is now.</param>
        /// <param name="isFirst">The object shall send to the first one that they want, also when it had no links before.</param>
        public static List<string> Meet(List<string> from, List<string> to, List<string> now, bool isFirst)
        {
            if (now.SequenceEqual(from)) return to;
            var all = now.Where(l => to.Contains(l) || !from.Contains(l)).ToList();
            for (var i = to.Count - 1; i >= 0; i--)
            {
                if (from.Contains(to[i]) || all.Contains(to[i])) continue;
                var next = to.Skip(i + 1).Select(l => all.IndexOf(l)).FirstOrDefault(n => n >= 0, -1);
                if (next < 0) all.Add(to[i]); else all.Insert(next, to[i]);
            }
            // They were put into another order.
            if (!from.Where(to.Contains).SequenceEqual(to.Where(from.Contains))) all = [.. to.Where(all.Contains), .. all.Except(to)];
            else if ((from.Count > 0 || isFirst) && to.Count > 0 && !from.Contains(to[0])) { all.Remove(to[0]); all.Insert(0, to[0]); }
            return all;
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>What a manufacturer says about the parameters of a program: a packed file with a text for each name that the program gives.</summary>
    public sealed class ParameterHelp
    {
        private readonly Dictionary<string, string> _texts = new(StringComparer.OrdinalIgnoreCase);

        public ParameterHelp(byte[] file)
        {
            // Names are written as DOS had them, where nothing says that they are in UTF-8.
            using var zip = new ZipArchive(new MemoryStream(file), ZipArchiveMode.Read, false, CodePagesEncodingProvider.Instance.GetEncoding(437));
            foreach (var e in zip.Entries.Where(e => e.Name.EndsWith(".txt", StringComparison.OrdinalIgnoreCase) && e.Length < 1 << 20))
            {
                using var content = new MemoryStream();
                using (var s = e.Open()) s.CopyTo(content);
                _texts.TryAdd(Path.GetFileNameWithoutExtension(e.Name).Normalize(), Read(content.ToArray()));
            }
        }

        private static string Read(byte[] text)
        {
            using var r = new StreamReader(new MemoryStream(text), new UTF8Encoding(false, true), true);
            try { return r.ReadToEnd().Trim(); }
            catch (DecoderFallbackException) { return (CodePagesEncodingProvider.Instance.GetEncoding(1252) ?? Encoding.Latin1).GetString(text).Trim(); }
        }

        public int Count => _texts.Count;

        /// <summary>The text for a name, if there is one.</summary>
        public string? Find(string? name) => name is { Length: > 0 } && _texts.TryGetValue(name.Normalize(), out var t) && t.Length > 0 ? t : null;
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>A page of the parameters of a device: a channel or a block, with further pages below it.</summary>
    public sealed record ParameterPage(string Id, string Title, bool IsChannel)
    {
        /// <summary>The name of the text that the manufacturer has for it, see <see cref="ParameterHelp"/>.</summary>
        public string? Help { get; init; }
        public List<ParameterPage> Pages { get; } = [];
        public List<PageItem> Items { get; } = [];
        public IEnumerable<ParameterPage> All => Pages.SelectMany(p => p.All).Prepend(this);
    }

    /// <summary>Something on a page.</summary>
    /// <param name="Row">Its place in a table, from 1 on.</param>
    public abstract record PageItem(int Indent, int Row, int Column)
    {
        /// <summary>The name of the text that the manufacturer has for it.</summary>
        public string? Help { get; init; }
    }
    /// <summary>A parameter with its value as the file has it.</summary>
    public sealed record ParameterItem(string Reference, string Label, string Unit, ValueFormat Format, string Value, bool IsReadOnly, bool IsDefault, int Indent, int Row, int Column) : PageItem(Indent, Row, Column);
    public enum TextKind { Plain, Headline, Information, Error, Ruler }
    public sealed record TextItem(string Text, TextKind Kind, int Indent, int Row, int Column) : PageItem(Indent, Row, Column);
    public sealed record ButtonItem(string Text, ViewNode Node, int Indent, int Row, int Column) : PageItem(Indent, Row, Column);
    /// <param name="File">The file of the archive with the picture.</param>
    public sealed record PictureItem(string File, int Indent, int Row, int Column) : PageItem(Indent, Row, Column);
    public sealed record TableItem(IReadOnlyList<string> Columns, IReadOnlyList<string> Rows, IReadOnlyList<PageItem> Items, int Indent, int Row, int Column) : PageItem(Indent, Row, Column)
    {
        /// <summary>The parts of the width that the columns have, in percent. Zero where the program does not say it.</summary>
        public IReadOnlyList<double> Widths { get; init; } = [];
    }

    /// <summary>Makes the pages that the user sees from what the dynamic part shows.</summary>
    public sealed partial class ParameterPages(KnxProject file, XElement device, ProgramPart program, DeviceValues values)
    {
        private readonly Dictionary<string, XElement> _modules = (device.Element(file.Ns + "ModuleInstances")?.Elements() ?? []).GroupBy(e => program.Full((string?)e.Attribute("Id") ?? "")).ToDictionary(g => g.Key, g => g.First());

        public IReadOnlyList<ParameterPage> Build(Shown shown)
        {
            var top = new ParameterPage("", "", false);
            if (shown.Root is { } root) Fill(top, root, 0);
            // Parameters that are in no block at all.
            if (top.Items.Count > 0)
            {
                var general = new ParameterPage("", "General", false);
                general.Items.AddRange(top.Items);
                top.Pages.Insert(0, general);
            }
            return top.Pages;
        }

        private string TitleOf(ViewNode n)
        {
            var text = file.Text(n.Renamed, "Text") ?? program.Texts.Read(n.Element, "Text");
            if (string.IsNullOrEmpty(text) && In(n, "ParamRefId") is { } p) text = Label(p);
            text = Expand(text ?? "", n.Scope, In(n, "TextParameterRefId"));
            return text.Length > 0 ? text : n.Read("Name") ?? "";
        }

        private static string? In(ViewNode n, string attribute) => n.Read(attribute) is { Length: > 0 } id ? n.Scope?.In(id) ?? id : null;
        private string Label(string reference) => program.Texts.Read(program.Dynamic.Reference(reference), "Text") ?? program.Texts.Read(program.Dynamic.Parameter(reference), "Text") ?? "";

        /// <summary>Fills the gaps of a text: {{0:Channel A}} with the value of a parameter, {{Number}} with an argument of the module.</summary>
        public string Expand(string text, ModuleScope? scope, string? parameter) => !text.Contains("{{", StringComparison.Ordinal) ? text : Gaps().Replace(text, m =>
        {
            var (name, otherwise) = (m.Groups[1].Value, m.Groups[2].Value.Trim());
            if (parameter != null && name == "0")
                return program.Dynamic.Knows(parameter) && program.Format(parameter).Show(program.Dynamic.Value(parameter, values)) is { Length: > 0 } v ? v : otherwise;
            for (var s = scope; s != null; s = s.Outer) if (Argument(s.Name, name) is { } a) return a;
            return otherwise;
        });

        internal static string WithoutGaps(string text) => text.Contains("{{", StringComparison.Ordinal) ? Gaps().Replace(text, m => m.Groups[2].Value.Trim()) : text;

        [GeneratedRegex(@"\{\{\s*(\w+)\s*(?::([^}]*))?\}\}")] private static partial Regex Gaps();

        /// <summary>The value of an argument of an instance of a module, by its name.</summary>
        public string? Argument(string module, string name)
        {
            if (!_modules.TryGetValue(module, out var instance)) return null;
            foreach (var a in instance.Descendants().Where(e => e.Name.LocalName == "Argument"))
                if (file.FindProduct(program.Full((string?)a.Attribute("RefId") ?? "")) is { } made && (string?)made.Attribute("Name") == name) return (string?)a.Attribute("Value");
            return null;
        }

        private void Fill(ParameterPage page, ViewNode at, int indent)
        {
            foreach (var n in at.Children)
            {
                if (n.Read("Access") == "None") continue;
                if (n.Kind == "Channel" || n.Kind == "ParameterBlock" && !n.Is("Inline"))
                {
                    var below = new ParameterPage(n.Id, TitleOf(n), n.Kind == "Channel") { Help = HelpOf(n) };
                    Fill(below, n, 0);
                    // A page without anything on it is not offered.
                    if (below.Pages.Count > 0 || below.Items.Count > 0) page.Pages.Add(below);
                }
                // What has no text and shows nothing itself, like the block of channels that are independent.
                else if (n.Kind is "ChannelIndependentBlock" or "Dynamic" or "Repeat" or "Module" or "SubModule") Fill(page, n, indent);
                else if (Item(page, n, indent) is { } item) page.Items.Add(item with { Help = HelpOf(n) });
            }
        }

        private static string? HelpOf(ViewNode n) => n.Read("HelpContext") is { Length: > 0 } h ? h : null;

        private PageItem? Item(ParameterPage page, ViewNode n, int outer)
        {
            var indent = outer + (int.TryParse(n.Read("IndentLevel"), CultureInfo.InvariantCulture, out var i) ? i : 0);
            var (row, column) = n.Read("Cell")?.Split(',') is [var r, var c] && int.TryParse(r, out var x) && int.TryParse(c, out var y) ? (x, y) : (0, 0);
            switch (n.Kind)
            {
                case "ParameterRefRef":
                    var access = program.Access(n.Id);
                    if (access == "None" || !program.Dynamic.Knows(n.Id)) return null;
                    var reference = program.Dynamic.Reference(n.Id);
                    var format = program.Format(n.Id);
                    if (format.Kind == ValueKind.Picture) return Picture(format.Picture) is { } f ? new PictureItem(f, indent, row, column) : null;
                    var label = Expand(Label(n.Id), n.Scope, (string?)reference?.Attribute("TextParameterRefId") is { } t ? n.Scope?.In(t) ?? t : null);
                    if (format.Kind is ValueKind.None) return label.Length == 0 ? null : new TextItem(label, TextKind.Plain, indent, row, column);
                    var value = program.Dynamic.Value(n.Id, values);
                    return new ParameterItem(n.Id, label, program.SuffixOf(n.Id), format, value,
                        access == "Read" || format.Kind == ValueKind.Unknown, program.IsSame(n.Id, value, program.Dynamic.Default(n.Id, values)), indent, row, column);
                case "ParameterSeparator":
                    var text = TitleOf(n);
                    var kind = n.Read("UIHint") switch { "Headline" => TextKind.Headline, "Information" => TextKind.Information, "Error" => TextKind.Error, "HorizontalRuler" => TextKind.Ruler, _ => text.Trim('-', '_', '=', ' ').Length == 0 && text.Length > 0 ? TextKind.Ruler : TextKind.Plain };
                    return new TextItem(kind == TextKind.Ruler ? "" : text, kind, indent, row, column);
                case "Button": return new ButtonItem(TitleOf(n), n, indent, row, column);
                case "ParameterBlock":
                    var inner = new ParameterPage(n.Id, "", false);
                    Fill(inner, n, 0);
                    page.Pages.AddRange(inner.Pages);
                    if (inner.Items.Count == 0) return null;
                    if (n.Read("Layout") is not ("Table" or "Grid"))
                    {
                        foreach (var e in inner.Items) page.Items.Add(e with { Indent = e.Indent + indent });
                        return null;
                    }
                    List<string> Heads(string name) => [.. n.Element.Elements().Where(e => e.Name.LocalName == name).Elements().Select(e => Expand(program.Texts.Read(e, "Text") ?? "", n.Scope, null))];
                    return new TableItem(Heads("Columns"), Heads("Rows"), inner.Items, indent, row, column)
                    {
                        Widths = [.. n.Element.Elements().Where(e => e.Name.LocalName == "Columns").Elements().Select(e => double.TryParse(((string?)e.Attribute("Width"))?.TrimEnd('%', ' '), NumberStyles.Float, CultureInfo.InvariantCulture, out var w) && w > 0 ? w : 0)],
                    };
                default: return null;
            }
        }

        private string? Picture(string? id) => file.FileOfBaggage(id);
    }
}

namespace AppHost.ProjectModel
{
    using Jint;
    using Jint.Native;

    /// <summary>A script of a program that could not be run.</summary>
    public sealed class ScriptException(string message, Exception inner) : Exception(message, inner);

    /// <summary>
    /// The scripts that a program brings: they work out parameters from others, judge values, and do what
    /// its buttons are for. They come with the products, so they get neither files nor time without end.
    /// </summary>
    internal sealed class ProgramScripts(XElement program, Func<string, ValueFormat> formats, Func<string, string> names)
    {
        private readonly string _script = string.Concat(program.Elements().Where(e => e.Name.LocalName == "Static").Elements().Where(e => e.Name.LocalName == "Script").Select(e => e.Value));
        private Prepared<Acornima.Ast.Script>? _prepared;

        private Engine Engine()
        {
            var engine = new Engine(o => o.TimeoutInterval(TimeSpan.FromSeconds(5)).LimitMemory(200_000_000).LimitRecursion(500).Culture(CultureInfo.InvariantCulture));
            if (_script.Length > 0) engine.Execute(_prepared ??= Jint.Engine.PrepareScript(_script));
            return engine;
        }

        private static T Run<T>(string what, Func<T> work)
        {
            try { return work(); }
            catch (Exception e) when (e is JintException or FormatException or TimeoutException or InvalidOperationException or ArgumentException or Acornima.ParseErrorException) { throw new ScriptException($"{what}: {e.Message}", e); }
        }

        /// <summary>Where a parameter has no other name for the script, its own is used.</summary>
        private List<(string Reference, string Alias)> References(XElement? e) =>
            [.. (e?.Descendants() ?? []).Where(r => r.Name.LocalName == "ParameterRefRef").Select(r => (Reference: (string?)r.Attribute("RefId") ?? "", Alias: (string?)r.Attribute("AliasName"))).Select(r => (r.Reference, r.Alias is { Length: > 0 } a ? a : names(r.Reference)))];

        /// <summary>The two sides of a ParameterCalculation.</summary>
        public (List<(string Reference, string Alias)> Left, List<(string Reference, string Alias)> Right) Sides(XElement calculation)
        {
            List<(string, string)> Side(string name) => References(calculation.Elements().FirstOrDefault(e => e.Name.LocalName == name));
            return (Side("LParameters"), Side("RParameters"));
        }

        private static JsValue Parameters(Engine engine, string? text) => string.IsNullOrWhiteSpace(text) ? new JsObject(engine) : engine.Evaluate($"({text})");

        private JsObject Input(Engine engine, IEnumerable<(string Reference, string Alias)> from, Func<string, string> value)
        {
            var input = new JsObject(engine);
            foreach (var (r, alias) in from) input.Set(alias, JsValue.FromObject(engine, formats(r).ToScript(value(r))));
            return input;
        }

        /// <summary>Works out one side of a calculation from the other.</summary>
        /// <param name="value">The value of a parameter, by the reference that the calculation names.</param>
        public List<(string Reference, string Value)> Calculate(XElement calculation, bool fromLeft, Func<string, string> value)
        {
            var (left, right) = Sides(calculation);
            var (from, to) = fromLeft ? (left, right) : (right, left);
            var kind = fromLeft ? "LRTransformation" : "RLTransformation";
            return Run($"Calculation {(string?)calculation.Attribute("Name")}", () =>
            {
                var engine = Engine();
                var results = new List<(string, string)>();
                if ((string?)calculation.Attribute(kind + "Func") is { Length: > 0 } function)
                {
                    var output = new JsObject(engine);
                    engine.Invoke(function, Input(engine, from, value), output, Parameters(engine, (string?)calculation.Attribute(kind + "Parameters")));
                    foreach (var (r, alias) in to) if (output.HasProperty(alias)) results.Add((r, formats(r).FromScript(output.Get(alias).ToObject())));
                    return results;
                }
                if (calculation.Elements().FirstOrDefault(e => e.Name.LocalName == kind)?.Value is not { } text || string.IsNullOrWhiteSpace(text)) return results;
                // Here all parameters are variables, those that are worked out too.
                var isBasic = (string?)calculation.Attribute("Language") == "VBScript";
                string Name(string alias) => isBasic ? alias.ToLowerInvariant() : alias;
                foreach (var (r, alias) in from.Concat(to)) engine.SetValue(Name(alias), formats(r).ToScript(value(r)));
                engine.Execute(isBasic ? BasicScript.Functions + BasicScript.ToJavaScript(text) : text);
                foreach (var (r, alias) in to) if (engine.GetValue(Name(alias)) is { } v && !v.IsUndefined()) results.Add((r, formats(r).FromScript(v.ToObject())));
                return results;
            });
        }

        /// <summary>Whether the values of some parameters go together.</summary>
        public bool IsValid(XElement validation, Func<string, string> value) => Run($"Check {(string?)validation.Attribute("Name")}", () =>
        {
            var engine = Engine();
            if ((string?)validation.Attribute("ValidationFunc") is not { Length: > 0 } function) return true;
            var answer = engine.Invoke(function, Input(engine, References(validation), value), JsValue.Undefined, JsValue.Undefined, Parameters(engine, (string?)validation.Attribute("ValidationParameters")));
            return !answer.IsBoolean() || answer.AsBoolean();
        });

        /// <summary>Does what a button is for, as far as it needs no device on the bus.</summary>
        /// <param name="find">The reference for the short identifier of one, or for the name of a parameter.</param>
        public List<(string Reference, string Value)> Press(XElement button, Func<string, string?> find, Func<string, string> value) => Run($"Button {(string?)button.Attribute("Text")}", () =>
        {
            var engine = Engine();
            var changes = new List<(string, string)>();
            if ((string?)button.Attribute("EventHandler") is not { Length: > 0 } handler) return changes;
            var device = new ScriptDevice(find, r => formats(r).ToScript(changes.FindLast(c => c.Item1 == r) is { Item2: { } now } ? now : value(r)), (r, v) => changes.Add((r, formats(r).FromScript(v))));
            engine.Invoke(handler, device, new ScriptProgress(), new ScriptProgress(), Parameters(engine, (string?)button.Attribute("EventHandlerParameters")));
            return changes;
        });
    }

    // The names are those that the scripts use.
    #pragma warning disable IDE1006

    /// <summary>The device as a script of a button sees it.</summary>
    internal sealed class ScriptDevice(Func<string, string?> find, Func<string, object> get, Action<string, object?> set)
    {
        private ScriptParameter? Of(string key) => find(key) is { } r ? new(() => get(r), v => set(r, v)) : null;
        public ScriptParameter? getParameterById(string id) => Of(id);
        public ScriptParameter? getParameterByName(string name) => Of(name);
    }

    internal sealed class ScriptParameter(Func<object> get, Action<object?> set)
    {
        public object? value { get => get(); set => set(value); }
        public bool isActive => true;
    }

    internal sealed class ScriptProgress
    {
        public void setText(string text) { }
        public void setProgress(double percent) { }
        public bool isCanceled => false;
    }
}

#pragma warning restore

namespace AppHost.ProjectModel
{
    /// <summary>
    /// What the parts of a project are among those around them. Most are things with an identifier, and two of them are two
    /// things. Of others there is only one in each place, such as what holds the parameters of a device, or what the project
    /// says of one of its group objects. When two people make one of these at the same moment, it is the same one.
    /// </summary>
    internal static class ProjectParts
    {
        /// <summary>The note of the group objects of a device. It follows from the parameters, so it is never put together from two.</summary>
        public const string Tree = "GroupObjectTree";

        /// <summary>What people make, name and look for.</summary>
        private static readonly HashSet<string> Things = ["Area", "Line", "Segment", "DeviceInstance", "GroupRange", "GroupAddress", "Space", "BuildingPart", "Function", "Trade"];

        /// <summary>They hold other parts, or say something of what they are in. Such a part is made when it is needed for the first time.</summary>
        private static readonly HashSet<string> Holders = ["Topology", "Locations", "Buildings", "GroupAddresses", "GroupRanges", "Trades", "BusAccess", "SplitInfos",
            "ParameterInstanceRefs", "ComObjectInstanceRefs", "AdditionalAddresses", "ChannelInstances", "ModuleInstances", "Arguments", Tree, "BusInterfaces", "Connectors", "IPConfig", "Security", "RfFastAckSlots",
            "UnassignedDevices", "AdditionalGroupAddresses", "ProjectTraces", "HistoryEntries", "ToDoItems", "UserFiles", "DeviceCertificates", "Tags"];

        private static readonly string[][] Orders =
        [
            ["Topology", "Locations", "Buildings", "GroupAddresses", "Trades", "BusAccess", "SplitInfos"],
            ["ParameterInstanceRefs", "ComObjectInstanceRefs", "AdditionalAddresses", "ChannelInstances", "ModuleInstances", Tree, "BinaryData", "IPConfig", "Security", "RfFastAckSlots"],
            ["Area", "UnassignedDevices"],
            ["DeviceInstance", "BusAccess", "AdditionalGroupAddresses"],
            ["ProjectTraces", "HistoryEntries", "ToDoItems", "UserFiles", "AddinData", "DeviceCertificates", "Tags"],
        ];

        public static bool IsThing(XElement e) => Things.Contains(e.Name.LocalName);

        /// <summary>Whether a part only holds others, or says something of what it is in. It comes when it is needed.</summary>
        public static bool IsHolder(XElement e) => Holders.Contains(e.Name.LocalName) || e.Name.LocalName switch
        {
            // What is in these has the same name.
            "AddinData" => e.Attribute("AddinId") == null,
            "BinaryData" => e.Attribute("Id") == null,
            _ => false,
        };

        /// <summary>The thing that something belongs to, or that it is itself.</summary>
        public static XElement? ThingOf(XElement e) => e.AncestorsAndSelf().FirstOrDefault(IsThing);

        /// <summary>Puts a new part in where the schema has it.</summary>
        public static void Place(XElement to, XElement part)
        {
            if (Follower(to, part) is { } next) next.AddBeforeSelf(part); else to.Add(part);
        }

        /// <summary>What a new part has to stand before; null for the end.</summary>
        public static XElement? Follower(XElement around, XElement part)
        {
            var order = Orders.FirstOrDefault(o => o.Contains(part.Name.LocalName));
            if (order?.Skip(Array.IndexOf(order, part.Name.LocalName) + 1).ToArray() is { Length: > 0 } after) return around.Elements().FirstOrDefault(e => after.Contains(e.Name.LocalName));
            // In the files of products the languages stand behind the rest.
            return part.Name.LocalName != "Languages" && IsOfProducts(around) ? around.Elements().FirstOrDefault(e => e.Name.LocalName == "Languages") : null;
        }

        private static readonly string[] ProductKeys = ["Id", "RefId", "Identifier", "AttributeName"];

        /// <summary>What an element is known by in the files of products.</summary>
        public static string? ProductKey(XElement e) => ProductKeys.Select(k => (string?)e.Attribute(k)).FirstOrDefault(v => v != null);

        /// <summary>Whether it lies in a file that a manufacturer has made.</summary>
        public static bool IsOfProducts(XElement e) => e.AncestorsAndSelf().Any(a => a.Name.LocalName == "ManufacturerData");

        /// <summary>The attributes that tell a part from the others in the same place. None when there is only one; null when each of them is a thing of its own.</summary>
        private static string[]? KeysOf(XElement e, XElement around) => e.Name.LocalName switch
        {
            "ParameterInstanceRef" or "ComObjectInstanceRef" or "ChannelInstance" or "BusInterface" or "Argument" or "DeviceInstanceRef" => ["RefId"],
            "Send" or "Receive" or "Connector" or "Slot" => ["GroupAddressRefId"],
            "ModuleInstance" => ["Id"],
            "DeviceCertificate" => ["SerialNumber"],
            "UserFile" => ["Filename"],
            // What holds them has the same name.
            "AddinData" => around.Name == e.Name ? ["AddinId", "Name"] : [],
            "BinaryData" => around.Name == e.Name ? ["Id"] : [],
            "ManufacturerData" => [],
            var name when Holders.Contains(name) => [],
            _ => IsOfProducts(around) ? ProductKeys.Where(k => e.Attribute(k) != null).Take(1).ToArray() : null,
        };

        /// <summary>What a part is known by among those around it, for there is only one with that. Null when each of them is a thing of its own.</summary>
        public static string? KeyOf(XElement e, XElement around)
        {
            if (KeysOf(e, around) is not { } keys) return null;
            // The one that a group object sends to has another name than the rest.
            var name = e.Name.LocalName is "Send" or "Receive" ? "Connector" : e.Name.LocalName;
            return keys.Length == 0 ? name : name + " " + string.Join('|', keys.Select(k => Short((string?)e.Attribute(k) ?? "")));
        }

        /// <summary>Whether an attribute only says which one it is.</summary>
        public static bool IsKey(XElement e, XElement around, XName attribute) => attribute.LocalName == "Id" && !IsThing(e) || KeysOf(e, around)?.Contains(attribute.LocalName) == true;

        /// <summary>Notes that are made for the first thing that there is to say of something.</summary>
        private static readonly HashSet<string> Records = ["ParameterInstanceRef", "ComObjectInstanceRef", "ChannelInstance", "BusInterface"];

        /// <summary>Whether a part says nothing yet, and is only there for what will come into it.</summary>
        public static bool IsEmpty(XElement e, XElement around) => !e.HasElements && e.Value.Length == 0 && KeysOf(e, around) is { } keys && (keys.Length == 0 || Records.Contains(e.Name.LocalName))
            && e.Attributes().All(a => a.IsNamespaceDeclaration || IsKey(e, around, a.Name));

        /// <summary>What is known by the same as this one, of all that is in a place.</summary>
        public static XElement? Find(XElement around, XElement like) => KeyOf(like, around) is { } key ? around.Elements().FirstOrDefault(e => KeyOf(e, around) == key) : null;

        /// <summary>Newer files leave out the project in an identifier, and the program where it is that of the device.</summary>
        public static string Short(string id)
        {
            if (id.StartsWith("P-", StringComparison.Ordinal) && id.IndexOf('_') is var i and > 0) return id[(i + 1)..];
            return id.IndexOf("_A-", StringComparison.Ordinal) is var a and > 0 && id.IndexOf('_', a + 1) is var end and > 0 ? id[(end + 1)..] : id;
        }

        /// <summary>Remembered at a part that was taken out, for what refers to it may still want to change it.</summary>
        private sealed record Home(XElement Around);

        public static void Leave(XElement part, XElement from)
        {
            if (KeysOf(part, from) == null) return;
            part.RemoveAnnotations<Home>();
            part.AddAnnotation(new Home(from));
        }

        /// <summary>What a part is in, or was in before it was taken out.</summary>
        public static XElement? HomeOf(XElement part) => part.Parent ?? part.Annotation<Home>()?.Around;

        /// <summary>The thing that a part is only a name of: a device in a room, a group address of a function.</summary>
        public static string? Named(XElement e) => e.Name.LocalName switch
        {
            "DeviceInstanceRef" or "GroupAddressRef" => (string?)e.Attribute("RefId"),
            _ => (string?)e.Attribute("GroupAddressRefId"),
        };

        /// <summary>The things that an attribute names.</summary>
        public static string[] Named(string attribute, string? value) => value is { Length: > 0 } && attribute is "Links" or "DefaultLine" or "DefaultGroupRange" ? value!.Split(' ', StringSplitOptions.RemoveEmptyEntries) : [];

        /// <summary>All things that an element names itself.</summary>
        public static IEnumerable<string> NamedBy(XElement e)
        {
            if (Named(e) is { } id) yield return id;
            for (var a = e.FirstAttribute; a != null; a = a.NextAttribute) foreach (var n in Named(a.Name.LocalName, a.Value)) yield return n;
        }

        /// <summary>All things that are named somewhere in a part.</summary>
        public static IEnumerable<string> AllNamed(XElement part) => part.DescendantsAndSelf().SelectMany(NamedBy);

        /// <summary>What a part is like now. There is no copy of the things: they may be big, and what others do to them is noted by their identifiers. The files of products are only added to.</summary>
        public static XElement? CopyOf(XNode part) => part is XElement e && !IsThing(e) && e.Name.LocalName != Tree && !IsOfProducts(e) ? new(e) : null;

        /// <summary>Whether two say the same. The order of attributes does not matter.</summary>
        public static bool IsSame(XElement a, XElement b) => a.Name == b.Name && a.Attributes().Count(IsSaid) == b.Attributes().Count(IsSaid) && a.Attributes().Where(IsSaid).All(x => (string?)b.Attribute(x.Name) == x.Value)
            && (a.HasElements || b.HasElements ? a.Elements().Count() == b.Elements().Count() && a.Elements().Zip(b.Elements()).All(p => IsSame(p.First, p.Second)) : a.Value == b.Value);

        private static bool IsSaid(XAttribute a) => !a.IsNamespaceDeclaration;
    }
}

namespace AppHost.ProjectModel
{
    using System.Text.Encodings.Web;

    /// <summary>A script that is kept in a project.</summary>
    /// <param name="Changed">When somebody has saved it.</param>
    public sealed record ProjectScript(string Name, string Code, DateTime Changed)
    {
        /// <summary>Where it stands in the project. That stays the same when it gets another name.</summary>
        [JsonIgnore] public XElement? Data { get; init; }
    }

    /// <summary>
    /// The scripts that are kept in a project and go with its file. Each of them is a piece of data of an app, so programs that
    /// do not know them leave them as they are.
    /// </summary>
    public static class ProjectScripts
    {
        /// <summary>The app that they are data of.</summary>
        public const string App = "LOCAL-ScriptStudio";
        private const string Prefix = "script.";
        /// <summary>The name of a piece of data has no more letters than this, and only the simple ones.</summary>
        private const int Most = 50;
        // Letters of other alphabets need less room like this.
        private static readonly JsonSerializerOptions Plain = new() { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

        /// <summary>All of them, in the order of their names.</summary>
        public static IReadOnlyList<ProjectScript> In(KnxProject file) =>
            [.. AppData.In(file).Select(Of).OfType<ProjectScript>().DistinctBy(s => s.Name, StringComparer.OrdinalIgnoreCase).OrderBy(s => s.Name, StringComparer.OrdinalIgnoreCase)];

        public static bool Is(XElement e) => AppData.Is(e) && AppData.AppOf(e) == App && AppData.NameOf(e).StartsWith(Prefix, StringComparison.Ordinal);

        /// <summary>The script that is in a piece of data. Null when that is something else, or cannot be read.</summary>
        public static ProjectScript? Of(XElement e) => Is(e) && Read(e.Value) is { } s ? s with { Data = e } : null;

        /// <summary>Whether a change may have to do with a script, see <see cref="History.Edited"/>.</summary>
        public static bool IsTouched(XObject x, XElement? around) => (x as XElement ?? around ?? x.Parent) is { } e && (Is(e) || AppData.IsHolder(e));

        /// <summary>The same for the text of such a piece.</summary>
        internal static ProjectScript? Read(string text)
        {
            try { return JsonSerializer.Deserialize<ProjectScript>(Convert.FromBase64String(text)) is { Name.Length: > 0, Code: not null } s ? s : null; }
            catch (Exception e) when (e is FormatException or JsonException) { return null; }
        }

        /// <summary>Puts a script in. When there is one with its name, that one gets the code.</summary>
        /// <param name="was">The name of the one that becomes this one, when that is another name.</param>
        public static void Put(KnxProject file, ProjectScript script, string? was = null)
        {
            var (key, text) = (KeyOf(script.Name), Convert.ToBase64String(JsonSerializer.SerializeToUtf8Bytes(script, Plain)));
            // One that cannot be read may have its place already.
            if ((Find(file, was ?? script.Name) ?? AppData.Find(file, App, key)) is not { } known) { AppData.Add(file, App, key, text); return; }
            // It is changed where it stands. So it is one change for the others too, and not one that goes and one that comes.
            if (known.Value != text) known.Value = text;
            if (AppData.NameOf(known) != key) known.SetAttributeValue("Name", key);
        }

        public static void Remove(KnxProject file, string name) { if (Find(file, name) is { } data) AppData.Remove(data); }

        private static XElement? Find(KnxProject file, string name) => AppData.In(file).FirstOrDefault(e => Of(e)?.Name.Equals(name, StringComparison.OrdinalIgnoreCase) == true);

        /// <summary>What the piece with a script is called. That follows from its name: two people who make a script with the same name have made the same one.</summary>
        private static string KeyOf(string name)
        {
            name = name.ToLowerInvariant();
            return name.Length <= Most - Prefix.Length && name.All(c => char.IsAsciiLetterOrDigit(c) || c is '-' or '_' or '.') ? Prefix + name
                // The name of a script never begins with a point, so no other script has this.
                : $"{Prefix}.{Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(name)).AsSpan(0, 16))}";
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>How much of what is done to a project is written into its log.</summary>
    public enum TraceLevel
    {
        None,
        /// <summary>What was done, and when.</summary>
        Operations,
        /// <summary>Also what it was done to, and the new values.</summary>
        Detailed,
    }

    /// <summary>An entry of the log of a project.</summary>
    /// <param name="IsForeign">The program that wrote it has made it unreadable for others. Only its time and user are known.</param>
    public sealed record TraceEntry(DateTime Time, string User, string Text, string Detail, bool IsForeign);

    /// <summary>
    /// Writes down in the project itself what is done to it: each edit, each time that one is taken back, and what is done
    /// to devices on the bus. The log is no part of what can be undone.
    /// </summary>
    public sealed class ProjectTracing
    {
        private const string LevelName = "ProjectTracingLevel";
        private const int MostOwners = 40, MostParts = 12;
        // What changes along with everything else, and tells nobody anything.
        internal static readonly HashSet<string> Silent = ["LastModified", "Puid", "LastUsedPuid", "Id", "IsActivityCalculated", "LastUsedAPDULength", "ReadMaxAPDULength", "ReadMaxRoutingAPDULength", "LoadedImage", "CheckSums", "ToolKey", "SequenceNumber", "LastDownload", LevelName,
            "ApplicationProgramLoaded", "CommunicationPartLoaded", "IndividualAddressLoaded", "MediumConfigLoaded", "ParametersLoaded"];
        // What lets somebody into a device or onto the line: the FDSK is the key that a device was made with, and a device
        // takes what is made of a password in place of the password itself.
        private static readonly string[] Secrets = ["Password", "Key", "AuthenticationCode", "FDSK", "Hash"];
        private static readonly HashSet<string> Owners = ["DeviceInstance", "GroupAddress", "GroupRange", "Segment", "Line", "Area", "Space", "BuildingPart", "Function", "Trade", "ToDoItem", "UserFile", "ProjectInformation", "Installation"];

        /// <summary>Whether something is a thing of its own for the user. What is in it is told as a part of it.</summary>
        internal static bool IsOwner(XElement e) => Owners.Contains(e.Name.LocalName) || AppData.Is(e) && !AppData.IsNote(e);

        private sealed class Touched { public bool IsNew, IsGone; public string? Name; public readonly HashSet<(XElement Part, string Attribute)> Parts = []; }

        private readonly KnxProject _file;
        private readonly Dictionary<XElement, Touched> _touched = [];
        private readonly List<XElement> _order = [];

        internal ProjectTracing(KnxProject file)
        {
            _file = file;
            file.History.Edited += Edited;
            file.History.Told += Told;
            file.History.Closed += Forget;
            file.History.Discarded += Forget;
        }

        /// <summary>Raised when there is another entry, or another level.</summary>
        public event Action? Changed;

        public TraceLevel Level
        {
            // The names are those that other KNX tools write.
            get => (string?)_file.Information.Attribute(LevelName) switch { "Detailed" => TraceLevel.Detailed, "OperationUsed" => TraceLevel.Operations, _ => TraceLevel.None };
            set
            {
                if (value == Level) return;
                if (value == TraceLevel.None) Note("Log turned off", "");
                _file.History.Quietly(() => _file.Information.SetAttributeValue(LevelName, value switch { TraceLevel.Detailed => "Detailed", TraceLevel.Operations => "OperationUsed", _ => null }));
                if (value != TraceLevel.None) Note(value == TraceLevel.Detailed ? "Log turned on, with details" : "Log turned on, without details", "");
                Changed?.Invoke();
            }
        }

        /// <summary>All entries, the oldest first.</summary>
        public IReadOnlyList<TraceEntry> Entries => EntriesFrom(0);
        /// <summary>The entries from one on, for those who have seen the ones before.</summary>
        public IReadOnlyList<TraceEntry> EntriesFrom(int first) => [.. (_file.Information.Element(_file.Information.Name.Namespace + "ProjectTraces")?.Elements() ?? []).Skip(first).Select(e => new TraceEntry(
            DateTime.TryParse((string?)e.Attribute("Date"), CultureInfo.InvariantCulture, DateTimeStyles.AdjustToUniversal | DateTimeStyles.AssumeUniversal, out var t) ? t.ToLocalTime() : default,
            (string?)e.Attribute("UserName") ?? "", (string?)e.Attribute("Comment") ?? "", e.Value, IsForeign((string?)e.Attribute("Comment") ?? "")))];

        // Some programs write their entries so that only they can read them. That is theirs to decide, so we only say that there is something.
        private static bool IsForeign(string text) => text.Contains("): ", StringComparison.Ordinal) && text[(text.LastIndexOf(' ') + 1)..] is { Length: >= 24 } last && last.Length % 4 == 0 && !text[..^last.Length].Any(char.IsAsciiLetter) && last.All(c => char.IsAsciiLetterOrDigit(c) || c is '+' or '/' or '=');

        /// <summary>Writes something down, when the project has a log.</summary>
        public void Note(string text, string detail)
        {
            if (Level == TraceLevel.None || text.Length == 0) return;
            _file.History.Quietly(() => _file.Container(_file.Information, "ProjectTraces").Add(new XElement(_file.Information.Name.Namespace + "ProjectTrace",
                new XAttribute("Date", KnxProject.Now), new XAttribute("UserName", Environment.UserName), new XAttribute("Comment", text), Level == TraceLevel.Detailed && detail.Length > 0 ? detail : null)));
            Changed?.Invoke();
        }

        /// <summary>Empties the log.</summary>
        public void Clear()
        {
            _file.History.Quietly(() => _file.Information.Element(_file.Information.Name.Namespace + "ProjectTraces")?.Remove());
            Note("Log cleared", "");
            Changed?.Invoke();
        }

        private void Told(string description)
        {
            if (Level == TraceLevel.None) { Forget(); return; }
            var detail = Level == TraceLevel.Detailed ? Detail() : "";
            var isAny = _order.Count > 0;
            Forget();
            if (description.Length == 0 && !isAny) return;
            Note(description.Length > 0 ? description : "Change", detail);
        }

        private void Forget() { _touched.Clear(); _order.Clear(); }

        private void Edited(XObject x, XElement? around, XObjectChange change)
        {
            if (!_file.History.IsRecording || Level != TraceLevel.Detailed) return;
            var e = x as XElement ?? around;
            if (e == null || x is XAttribute { IsNamespaceDeclaration: true }) return;
            // The tree of the group objects follows from the parameters.
            if (e.AncestorsAndSelf().Concat(around?.AncestorsAndSelf() ?? []).Any(a => a.Name.LocalName == "GroupObjectTree")) return;
            // What is taken away has nothing around it any more.
            var chain = e.AncestorsAndSelf().Concat(x == e && change == XObjectChange.Remove ? around?.AncestorsAndSelf() ?? [] : []);
            if (chain.FirstOrDefault(a => IsOwner(a) || AppData.IsNote(a)) is not { } owner || AppData.IsNote(owner)) return;
            if (!_touched.TryGetValue(owner, out var t)) { _touched[owner] = t = new(); _order.Add(owner); }
            if (owner == x)
            {
                if (change == XObjectChange.Remove) (t.IsGone, t.Name) = (true, NameOf(owner, around));
                else if (change == XObjectChange.Add) { if (t.IsGone) (t.IsGone, t.Name) = (false, null); else t.IsNew = true; }
            }
            else if (x is XAttribute a) { if (!Silent.Contains(a.Name.LocalName)) t.Parts.Add((e, a.Name.LocalName)); }
            else if (x is XText) t.Parts.Add((e, ""));
            else if (x is XElement part) foreach (var p in part.DescendantsAndSelf()) foreach (var pa in p.Attributes()) if (pa.Name.LocalName != "RefId" && !Silent.Contains(pa.Name.LocalName)) t.Parts.Add((p, pa.Name.LocalName));
        }

        private string Detail()
        {
            var lines = new List<string>();
            foreach (var owner in _order)
            {
                var t = _touched[owner];
                if (t.IsNew && t.IsGone || !t.IsNew && !t.IsGone && t.Parts.Count == 0) continue;
                // What is in a thing that is new or gone goes without saying.
                if (owner.Ancestors().Any(a => _touched.TryGetValue(a, out var above) && above.IsNew != above.IsGone)) continue;
                var name = t.Name ?? NameOf(owner, null);
                if (t.IsNew) lines.Add($"New: {name}");
                else if (t.IsGone) lines.Add($"Deleted: {name}");
                else
                {
                    var parts = t.Parts.Select(p => Said(owner, p.Part, p.Attribute)).Where(s => s.Length > 0).Distinct().ToList();
                    if (parts.Count == 0) continue;
                    lines.Add($"{name}: {string.Join("; ", parts.Take(MostParts))}{(parts.Count > MostParts ? $"; and {parts.Count - MostParts} more" : "")}");
                }
            }
            return string.Join("\n", lines.Take(MostOwners)) + (lines.Count > MostOwners ? $"\nand {lines.Count - MostOwners} more" : "");
        }

        /// <summary>A thing of the project for the user, such as Device 1.1.5 Lamp.</summary>
        public string NameOf(XElement e) => NameOf(e, null);

        /// <summary>Whether a value is one that nobody may read: a password, a key, or what is made of one. Its name ends with what it is.</summary>
        internal static bool IsSecret(string attribute) => Array.Exists(Secrets, s => attribute.EndsWith(s, StringComparison.Ordinal));

        /// <summary>The value that a part of a thing has now, in words. Passwords and keys are not told.</summary>
        /// <param name="attribute">Empty for the text in it.</param>
        public string Said(XElement owner, XElement part, string attribute)
        {
            if (Called(owner, part, attribute) is not { } called) return "";
            if (called.Show == null) return $"{called.What} changed";
            var value = called.Show(part != owner && part.Document == null ? null : (string?)part.Attribute(attribute));
            return attribute == "Links" ? value.Length > 0 ? $"{called.What} linked with {value}" : $"{called.What} not linked" : $"{called.What} = {(value.Length > 0 ? value : "none")}";
        }

        /// <summary>The thing that a part belongs to, also when it was taken out of it. Null for what only follows from something else.</summary>
        internal static XElement? OwnerOf(XElement part)
        {
            XElement? owner = null;
            for (var e = part; e != null; e = ProjectParts.HomeOf(e))
            {
                if (e.Name.LocalName == ProjectParts.Tree || AppData.IsNote(e)) return null;
                if (owner == null && IsOwner(e)) owner = e;
            }
            return owner;
        }

        /// <summary>What a value of a thing is called, and how it is shown; null when it tells nobody anything.</summary>
        /// <param name="find">Finds group addresses that are not there any more.</param>
        /// <returns>Without a way to show it when nobody may see it. Where there is no value nothing is shown.</returns>
        internal (string What, Func<string?, string>? Show)? Called(XElement owner, XElement part, string attribute, Func<string, XElement?>? find = null)
        {
            // Only the app knows what its data say.
            if (attribute.Length == 0) return (part != owner ? Words(part.Name.LocalName) : ProjectScripts.Is(owner) ? "Code" : "Data", null);
            // That follows from the name of the script.
            if (part == owner && ProjectScripts.Is(owner)) return null;
            if (IsSecret(attribute)) return (Words(attribute), null);
            if (owner.Name.LocalName == "DeviceInstance" && part != owner && (string?)part.Attribute("RefId") is { } reference)
                try
                {
                    var program = _file.ProgramOf(owner);
                    if (program != null && part.Name.LocalName == "ParameterInstanceRef")
                    {
                        if (attribute != "Value") return null;
                        var full = program.Full(program.Short(reference));
                        var (format, suffix) = (program.Format(full), program.SuffixOf(full));
                        return (program.PlainTextOf(full) ?? "Parameter", v => format.Show(v ?? program.Dynamic.Default(full, new([], program.ArgumentsOf(owner)))) is { Length: > 0 } text ? Brief(suffix.Length > 0 ? $"{text} {suffix}" : text) : "");
                    }
                    if (part.Name.LocalName == "ComObjectInstanceRef")
                    {
                        // The number of an object of a module is only known when the whole device is worked out.
                        var o = program == null || reference.Contains("MD-", StringComparison.Ordinal) ? null : _file.FindProduct((string?)_file.FindProduct(program.Full(program.Short(reference)))?.Attribute("RefId"));
                        var name = o == null ? "Object" : $"Object {(string?)o.Attribute("Number")}";
                        return attribute == "Links" ? (name, v => string.Join(", ", (v ?? "").Split(' ', StringSplitOptions.RemoveEmptyEntries).Select(id => (_file.Find(id) ?? find?.Invoke(id)) is { } g ? AddressOf(g) : "(deleted address)")))
                            : ($"{name} {Words(attribute)}", v => v ?? "default");
                    }
                    if (part.Name.LocalName is "Send" or "Receive") return ("Links", null);
                }
                catch (Exception e) when (e is InvalidDataException or KeyNotFoundException or ValueException or InvalidOperationException) { return null; }
            if (part != owner) return ($"{Words(part.Name.LocalName)} {Words(attribute)}", Plain);
            if (attribute == "Address" && owner.Name.LocalName == "GroupAddress") return (Words(attribute), v => int.TryParse(v, CultureInfo.InvariantCulture, out var a) ? AddressOf(a) : v ?? "");
            return (Words(attribute), Plain);

            static string Plain(string? value) => Brief(value ?? "");
        }

        /// <summary>A value for a line of a list.</summary>
        private static string Brief(string value)
        {
            const int Most = 80;
            // Other KNX tools write comments with fonts and colours.
            if (value.StartsWith(@"{\rtf", StringComparison.Ordinal)) return "formatted text";
            if (value.Contains('\n') || value.Contains('\r')) value = string.Join(" ", value.Split(['\r', '\n'], StringSplitOptions.RemoveEmptyEntries));
            return value.Length > Most ? value[..(Most - 1)] + "…" : value;
        }

        /// <summary>GroupAddressStyle as Group address style.</summary>
        private static string Words(string name) => string.Concat(name.Select((c, i) => i > 0 && char.IsUpper(c) && !char.IsUpper(name[i - 1]) ? $" {char.ToLowerInvariant(c)}" : $"{c}"));

        private string AddressOf(XElement group) => (int?)group.Attribute("Address") is not { } a ? "" : AddressOf(a);
        private string AddressOf(int a) => (string?)_file.Information.Attribute("GroupAddressStyle") switch { "Free" => $"{a}", "TwoLevel" => $"{a >> 11}/{a & 0x7FF}", _ => $"{a >> 11}/{a >> 8 & 7}/{a & 255}" };

        /// <param name="around">What it was in, when it was taken away.</param>
        internal string NameOf(XElement e, XElement? around)
        {
            var (kind, address, name) = PartsOf(e, around);
            return string.Join(" ", new[] { kind, address, name }.Where(t => t.Length > 0));
        }

        /// <summary>What a thing is, without the name that somebody has given it: Device 1.1.5, or a room.</summary>
        internal string KindOf(XElement e)
        {
            var (kind, address, _) = PartsOf(e, null);
            if (address.Length > 0) return $"{kind} {address}";
            kind = char.ToLowerInvariant(kind[0]) + kind[1..];
            return kind == "project" ? "the project" : $"{(kind[0] is 'a' or 'e' or 'i' or 'o' ? "an" : "a")} {kind}";
        }

        private (string Kind, string Address, string Name) PartsOf(XElement e, XElement? around)
        {
            var name = (string?)e.Attribute("Name") ?? "";
            if (AppData.Is(e)) return ProjectScripts.Of(e) is { } script ? ("Script", "", script.Name) : ("Data of app", AppData.AppOf(e), name);
            string? At(string level) => (string?)(around?.AncestorsAndSelf().Prepend(e) ?? e.AncestorsAndSelf()).FirstOrDefault(a => a.Name.LocalName == level)?.Attribute("Address");
            var address = e.Name.LocalName switch
            {
                "DeviceInstance" => At("Area") is { } area ? $"{area}.{At("Line")}.{(string?)e.Attribute("Address") ?? "-"}" : "",
                "Line" => $"{At("Area")}.{(string?)e.Attribute("Address")}",
                "Area" => (string?)e.Attribute("Address") ?? "",
                "GroupAddress" => AddressOf(e),
                _ => "",
            };
            if (e.Name.LocalName == "DeviceInstance" && name.Length == 0) name = (string?)_file.FindProduct((string?)e.Attribute("ProductRefId"))?.Attribute("Text") ?? "";
            var kind = e.Name.LocalName switch { "DeviceInstance" => "Device", "GroupAddress" => "Group address", "GroupRange" => "Group range", "Space" or "BuildingPart" => Words((string?)e.Attribute("Type") ?? "BuildingPart"), "ToDoItem" => "Todo item", "UserFile" => "File", "ProjectInformation" or "Installation" => "Project", var other => other };
            return (kind, address, e.Name.LocalName == "ProjectInformation" ? "" : name);
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>
    /// Puts right what comes out when a step meets the work of others, though nobody has done anything wrong: two things have
    /// got the same address, one person has linked what another has deleted, a device is in two rooms. Only what the step has
    /// brought or changed is looked at, for a file may have come with such things.
    /// </summary>
    internal sealed class Repairs(KnxProject file, Meeting own, bool isUndo)
    {
        private const string Addressed = "IndividualAddressLoaded", Linked = "CommunicationPartLoaded";

        /// <summary>What has come into the project, with all that is in it.</summary>
        private readonly List<XElement> _came = [];
        /// <summary>What was changed, with the value that it had before.</summary>
        private readonly Dictionary<(XElement Of, string Name), string?> _changed = [];
        /// <summary>The group ranges that are somewhere else now because there was no room.</summary>
        private readonly HashSet<XElement> _shifted = [];

        /// <param name="mixed">Devices with parameters of several people.</param>
        public void Do(IReadOnlyList<HistoryEdit> edits, IEnumerable<XElement> mixed)
        {
            var known = new HashSet<XElement>();
            foreach (var edit in edits)
                if (edit is PartEdit { HasCome: true, Part: XElement part } && IsHere(part)) _came.AddRange(part.DescendantsAndSelf().Where(known.Add));
                else if (edit is ValueEdit v && IsHere(v.Of)) _changed.TryAdd((v.Of, v.Name.LocalName), v.From);
            Names([.. edits.OfType<PartEdit>().Where(p => !p.HasCome && p.Part is XElement e && !IsHere(e)).SelectMany(p => ((XElement)p.Part).DescendantsAndSelf()).Where(ProjectParts.IsThing).Select(e => ProjectParts.Short((string?)e.Attribute("Id") ?? ""))]);
            Return();
            Rooms();
            Ranges();
            GroupAddresses();
            foreach (var name in new[] { "Area", "Line", "Segment" }) foreach (var (e, was) in Numbered(name, name == "Segment" ? "Number" : "Address")) Number(e, was);
            Devices();
            // To turn the parameters round once more has to turn that round as well.
            file.History.EndRepairs();
            foreach (var d in mixed)
            {
                if (!IsHere(d)) continue;
                try { file.Configuration(d)?.Follow(); }
                catch (ValueException e) { own.Refuse(e.Message); }
            }
        }

        private bool IsHere(XElement e) => e.Document == file.Data.Document;
        private string NameOf(XElement e) => file.Tracing.NameOf(e);
        private static int? Value(XElement e, string name) => (int?)e.Attribute(name);
        private void Give(XElement e, string name, int number) => own.Give(e, name, number.ToString(CultureInfo.InvariantCulture));

        /// <summary>The things of a kind that have come or have got another number, with the number that they had when they were here before.</summary>
        private List<(XElement Of, int? Was)> Numbered(string kind, string name) =>
            [.. _came.Where(e => e.Name.LocalName == kind && IsHere(e)).Select(e => (e, (int?)null)),
                .. _changed.Where(c => c.Key.Name == name && c.Key.Of.Name.LocalName == kind && IsHere(c.Key.Of) && !_came.Contains(c.Key.Of)).Select(c => (c.Key.Of, int.TryParse(c.Value, CultureInfo.InvariantCulture, out var n) ? n : (int?)null))];

        /// <summary>What names something that is not there any more.</summary>
        /// <param name="gone">What has gone. The step may not know of all that names it, for some of that was not there when it was made.</param>
        private void Names(HashSet<string> gone)
        {
            var naming = gone.Count == 0 ? [] : file.Data.Descendants().Where(e => ProjectParts.NamedBy(e).Any(n => gone.Contains(ProjectParts.Short(n))));
            foreach (var e in _came.Concat(_changed.Keys.Where(c => ProjectParts.Named(c.Name, "any").Length > 0).Select(c => c.Of)).Concat(naming).Distinct().ToList())
            {
                if (!IsHere(e)) continue;
                if (ProjectParts.Named(e) is { } one && file.Find(one) == null)
                {
                    own.TellGone(one);
                    var around = e.Parent!;
                    var isLink = around.Name.LocalName == "Connectors";
                    own.Partings.Add(isLink ? new(ProjectParts.Short(one), around.Parent!, null, ObjectLinks.Of(around.Parent!)) : new(ProjectParts.Short(one), e, around, []));
                    e.Remove();
                    if (isLink) { Unload(around, Linked); if (!around.HasElements) around.Remove(); }
                    continue;
                }
                foreach (var a in e.Attributes().ToList())
                {
                    var all = ProjectParts.Named(a.Name.LocalName, a.Value);
                    if (all.Where(id => file.Find(id) == null).ToList() is not { Count: > 0 } lost) continue;
                    foreach (var id in lost) own.TellGone(id);
                    if (a.Name.LocalName == "Links") foreach (var id in lost) own.Partings.Add(new(ProjectParts.Short(id), e, null, ObjectLinks.Of(e)));
                    e.SetAttributeValue(a.Name, all.Length == lost.Count ? null : string.Join(' ', all.Except(lost)));
                    if (a.Name.LocalName == "Links") Unload(e, Linked);
                }
            }
        }

        /// <summary>What was gone for a moment only, and is there again, is in its room and has its links as before.</summary>
        private void Return()
        {
            if (own.Partings is not { Count: > 0 } all) return;
            var back = _came.Where(e => ProjectParts.IsThing(e) && IsHere(e)).Select(e => ProjectParts.Short((string?)e.Attribute("Id") ?? "")).ToHashSet();
            foreach (var p in all.Where(p => back.Contains(p.Id)).ToList())
            {
                all.Remove(p);
                if (p.Around == null)
                {
                    if (own.At(p.Of) is not { } of || ObjectLinks.Of(of) is var now && now.Contains(p.Id)) continue;
                    ObjectLinks.Set(file, of, ObjectLinks.Meet([.. p.Links.Where(l => l != p.Id)], p.Links, now, p.Links[0] == p.Id));
                }
                else if (own.At(p.Around) is { } to && ProjectParts.Find(to, p.Of) == null && (p.Of.Name.LocalName != "DeviceInstanceRef" || !Meeting.Places(file).Any(o => Meeting.PlaceOf(o) == Meeting.PlaceOf(p.Of, to)))) own.Insert(to, p.Of, null);
            }
        }

        /// <summary>A device is in one room and in one trade. Who comes last has put it there, but what comes back does not.</summary>
        private void Rooms()
        {
            var came = _came.Where(e => e.Name.LocalName == "DeviceInstanceRef" && IsHere(e)).ToHashSet();
            if (came.Count == 0) return;
            var all = Meeting.Places(file).ToLookup(Meeting.PlaceOf);
            // Of several that have come, only one stays.
            foreach (var e in came.Where(IsHere))
                foreach (var other in all[Meeting.PlaceOf(e)])
                {
                    if (other == e || !IsHere(e) || !IsHere(other)) continue;
                    var (stays, goes) = isUndo && !came.Contains(other) ? (other, e) : (e, other);
                    if (isUndo && file.Find((string?)e.Attribute("RefId")) is { } device) own.Tell($"{NameOf(device)} remains in {NameOf(stays.Parent!)}.");
                    goes.Remove();
                }
        }

        /// <summary>What was loaded into the device that something is in is not true any more.</summary>
        private void Unload(XElement within, string mark)
        {
            if (within.AncestorsAndSelf().FirstOrDefault(d => d.Name.LocalName == "DeviceInstance") is { } device) KnxProject.Changed(device, mark);
        }

        private static (int First, int Last) Span(XElement? range) => range?.Name.LocalName == "GroupRange" ? (Value(range, "RangeStart") ?? 1, Value(range, "RangeEnd") ?? 65535) : (1, 65535);
        /// <summary>Nothing has the address 0, so the first range begins with 1.</summary>
        private static int Begin(int first) => first == 1 ? 0 : first;

        private bool IsFree(XElement range, int first, int last) => !range.Parent!.Elements(range.Name).Any(o => o != range && Span(o) is var s && s.First <= last && s.Last >= first);

        private void Ranges()
        {
            foreach (var (r, _) in Numbered("GroupRange", "RangeStart").Concat(Numbered("GroupRange", "RangeEnd")).Distinct().ToList())
            {
                var (first, last) = Span(r);
                var (from, to) = Span(r.Parent);
                var (isOutside, isNew) = (first < from || last > to, _came.Contains(r));
                // In a range that was moved it has the same place as before.
                var wanted = isOutside ? Begin(from) + Begin(first) % (to - Begin(from) + 1) : Begin(first);
                if ((isOutside || !IsFree(r, first, last)) && (isNew || isOutside && Fits(r, wanted) || !Keep(r))) Fit(r, wanted);
                if (own.IsRefused) return;
                if (isNew) continue;
                // What others have put into it has not moved along.
                (first, last) = Span(r);
                var by = Was(r, "RangeStart") is { } old ? Begin(first) - Begin(old) : 0;
                foreach (var inside in r.Elements(r.Name).Where(o => Span(o) is var s && (s.First < first || s.Last > last)).ToList()) Fit(inside, Begin(Span(inside).First) + by);
            }
        }

        /// <summary>The number that something had before the step has changed it.</summary>
        private int? Was(XElement e, string name) => _changed.TryGetValue((e, name), out var was) && int.TryParse(was, CultureInfo.InvariantCulture, out var n) ? n : null;

        /// <summary>Gives a range the numbers back that it had before the step, when these are still free, and so all that has moved along with it.</summary>
        private bool Keep(XElement range)
        {
            var ((now, end), (from, to)) = (Span(range), Span(range.Parent));
            var (first, last) = (Was(range, "RangeStart") ?? now, Was(range, "RangeEnd") ?? end);
            if (first < from || last > to || !IsFree(range, first, last)) return false;
            foreach (var e in range.DescendantsAndSelf())
                foreach (var name in e.Name == range.Name ? new[] { "RangeStart", "RangeEnd" } : e.Name.LocalName == "GroupAddress" ? ["Address"] : [])
                    if (Was(e, name) is { } was) Give(e, name, was);
            // What was loaded with the other number has come back with it, and is not true with this one.
            Moved([.. range.Descendants(file.Ns + "GroupAddress")], true);
            _shifted.Add(range);
            own.TellNumber(range, $"{NameOf(range)} keeps its number {Said(range)}. The other number is in use.");
            return true;
        }

        /// <summary>Moves a range with all that is in it, to a place or to the next free one after it.</summary>
        private void Fit(XElement range, int wanted)
        {
            var (first, before) = (Span(range).First, Said(range));
            var places = range.Parent!.Elements(range.Name).Where(o => o != range).Select(o => Span(o).Last + 1).Append(Begin(Span(range.Parent).First)).Order().ToList();
            foreach (var place in places.Where(p => p > wanted).Prepend(wanted).Concat(places.Where(p => p < wanted)))
            {
                if (!Fits(range, place)) continue;
                Shift(range, place - Begin(first));
                own.TellNumber(range, $"{NameOf(range)} is now {Said(range)}. {before} is already in use.");
                return;
            }
            own.Refuse($"No free number for {NameOf(range)}.");
        }

        /// <summary>Whether a range can begin there with as many addresses as it has.</summary>
        private bool Fits(XElement range, int place)
        {
            var ((first, last), (from, to)) = (Span(range), Span(range.Parent));
            var width = last - Begin(first) + 1;
            return place >= Begin(from) && place + width - 1 <= to && (width is not (256 or 2048) || place % width == 0) && IsFree(range, Math.Max(1, place), place + width - 1);
        }

        /// <summary>The numbers of a range as people know them.</summary>
        private string Said(XElement range)
        {
            var (first, last) = Span(range);
            return (string?)file.Information.Attribute("GroupAddressStyle") switch { "Free" => $"{first}-{last}", "TwoLevel" => $"{first >> 11}", _ => range.Parent!.Name.LocalName == "GroupRange" ? $"{first >> 11}/{first >> 8 & 7}" : $"{first >> 11}" };
        }

        private void Shift(XElement range, int by)
        {
            // What others have put into it may not have moved along yet, and gets its numbers later.
            var span = Span(range);
            var all = range.Descendants(file.Ns + "GroupAddress").Where(g => Value(g, "Address") is var n && n >= span.First && n <= span.Last).ToList();
            foreach (var r in range.DescendantsAndSelf(range.Name).Where(r => Span(r) is var s && s.First >= span.First && s.Last <= span.Last).ToList())
            {
                var (first, last) = Span(r);
                Give(r, "RangeStart", Math.Max(1, Begin(first) + by));
                Give(r, "RangeEnd", last + by);
                _shifted.Add(r);
            }
            foreach (var g in all) Give(g, "Address", (Value(g, "Address") ?? 0) + by);
            Moved(all);
        }

        /// <summary>The devices with these group addresses have to be loaded again.</summary>
        /// <param name="isKept">The addresses are as they were before the step. So it is only about those that count as loaded by the step.</param>
        private void Moved(IReadOnlyCollection<XElement> groups, bool isKept = false)
        {
            if (groups.Count == 0) return;
            var ids = groups.Select(g => ProjectParts.Short((string?)g.Attribute("Id") ?? "")).ToHashSet();
            foreach (var o in file.Data.Descendants(file.Ns + "ComObjectInstanceRef")) if (ObjectLinks.Of(o).Any(ids.Contains) && (!isKept || o.Ancestors(file.Ns + "DeviceInstance").FirstOrDefault() is { } d && _changed.TryGetValue((d, Linked), out var was) && was == null)) Unload(o, Linked);
        }

        private void GroupAddresses()
        {
            var mine = Numbered("GroupAddress", "Address");
            // Others may have put an address into a range that was moved, or into one that they have moved. And there is no address 0.
            foreach (var r in _changed.Keys.Where(c => c.Name is "RangeStart" or "RangeEnd").Select(c => c.Of).Concat(_shifted).Distinct())
                if (IsHere(r)) mine.AddRange(r.Elements(file.Ns + "GroupAddress").Where(g => Span(r) is var s && Value(g, "Address") is { } n && (n < s.First || n > s.Last) && !mine.Exists(m => m.Of == g)).Select(g => (g, (int?)null)));
            if (mine.Count == 0) return;
            var moved = new List<XElement>();
            foreach (var all in mine.GroupBy(m => m.Of.Ancestors(file.Ns + "Installation").First()))
            {
                var used = all.Key.Descendants(file.Ns + "GroupAddress").GroupBy(g => Value(g, "Address") ?? 0).ToDictionary(g => g.Key, g => g.Count());
                foreach (var (g, was) in all)
                {
                    var (now, (first, last)) = (Value(g, "Address") ?? 0, Span(g.Parent));
                    var isInside = now >= first && now <= last;
                    if (isInside && used[now] == 1) continue;
                    bool IsGood(int n) => n >= first && n <= last && !used.ContainsKey(n);
                    // In a range that was moved it has the same place as before.
                    var width = last - Begin(first) + 1;
                    var wanted = isInside ? now : width is 256 or 2048 ? Begin(first) + now % width : first;
                    var before = NameOf(g);
                    if ((was is { } old && IsGood(old) ? old : Enumerable.Range(wanted, Math.Max(0, last - wanted + 1)).Concat(Enumerable.Range(first, Math.Max(0, wanted - first))).Where(IsGood).Select(n => (int?)n).FirstOrDefault()) is not { } free)
                    {
                        own.Refuse($"No free address for {before}.");
                        return;
                    }
                    if (--used[now] == 0) used.Remove(now);
                    used[free] = 1;
                    Give(g, "Address", free);
                    moved.Add(g);
                    own.TellNumber(g, free == was ? $"{NameOf(g)} keeps its address. The other address is in use." : $"{before} is now {NameOf(g)}. The previous address is {(isInside ? "already in use" : "outside of the group range")}.");
                }
            }
            Moved(moved);
        }

        /// <summary>Gives an area, a line or a segment another number when there is one beside it with the same.</summary>
        private void Number(XElement e, int? was)
        {
            var name = e.Name.LocalName == "Segment" ? "Number" : "Address";
            var used = e.Parent!.Elements(e.Name).Where(o => o != e).Select(o => Value(o, name)).ToHashSet();
            if (Value(e, name) is not { } now || !used.Contains(now)) return;
            var before = NameOf(e);
            // The number 0 is for the backbone, so it is given last.
            var free = was != null && !used.Contains(was) ? was : Enumerable.Range(now + 1, Math.Max(0, 15 - now)).Concat(Enumerable.Range(1, Math.Max(0, now - 1))).Append(0).Select(n => (int?)n).FirstOrDefault(n => !used.Contains(n));
            if (free == null) { own.Refuse($"No free number for {before}."); return; }
            Give(e, name, free.Value);
            if (name == "Number") return;
            foreach (var d in e.Descendants(file.Ns + "DeviceInstance").ToList()) KnxProject.Changed(d, Addressed);
            own.TellNumber(e, free == was ? $"{NameOf(e)} keeps its number. The other number is in use." : $"{before} is now {NameOf(e)}. The previous number is already in use.");
        }

        /// <summary>A device and each of its tunnels have an address of their own in the line.</summary>
        private void Devices()
        {
            var mine = Numbered("DeviceInstance", "Address").Concat(Numbered("Address", "Address").Where(a => a.Of.Parent?.Name.LocalName == "AdditionalAddresses"));
            foreach (var line in mine.Select(m => (m.Of, m.Was, Line: m.Of.Ancestors(file.Ns + "Line").FirstOrDefault())).Where(m => m.Line != null).GroupBy(m => m.Line!).ToList())
            {
                var used = line.Key.Descendants(file.Ns + "DeviceInstance").SelectMany(d => d.Elements(file.Ns + "AdditionalAddresses").Elements().Prepend(d)).Select(a => Value(a, "Address") & 0xFF).OfType<int>().GroupBy(n => n).ToDictionary(g => g.Key, g => g.Count());
                foreach (var (e, was, _) in line)
                {
                    if (Value(e, "Address") is not { } whole || (whole & 0xFF) is var now && used[now] == 1) continue;
                    var device = e.Name.LocalName == "Address" ? e.Parent!.Parent! : e;
                    var before = NameOf(device);
                    var free = was is { } old && !used.ContainsKey(old & 0xFF) ? old & 0xFF : Enumerable.Range(now + 1, 255 - now).Concat(Enumerable.Range(1, Math.Max(0, now - 1))).Where(n => !used.ContainsKey(n)).Select(n => (int?)n).FirstOrDefault();
                    if (--used[now] == 0) used.Remove(now);
                    if (free is { } n) used[n] = 1;
                    if (device != e)
                    {
                        if (free == null) e.Remove(); else e.SetAttributeValue("Address", whole & ~0xFF | free);
                        KnxProject.Changed(device, "MediumConfigLoaded");
                        own.Tell(free == null ? $"A tunnel of {before} was removed. No free address." : $"A tunnel of {before} has a new address. The previous address is already in use.");
                        continue;
                    }
                    if (free is { } given) Give(e, "Address", given); else e.SetAttributeValue("Address", null);
                    KnxProject.Changed(e, Addressed);
                    own.TellNumber(e, free == null ? $"{before} has no address. No free address in its line." : free == (was & 0xFF) ? $"{NameOf(e)} keeps its address. The other address is in use." : $"{before} is now {NameOf(e)}. The previous address is already in use.");
                }
            }
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>
    /// Files that several programs have to do with at the same time. While one of them reads a file or puts another one in its
    /// place, Windows says no to the others, and a virus scanner has the same effect. It is over in a moment, so it is tried again.
    /// </summary>
    public static class SharedFile
    {
        /// <summary>What takes longer is something else, such as a folder where one may not write.</summary>
        private static readonly TimeSpan Most = TimeSpan.FromSeconds(1);

        /// <summary>Opens a file to read it. Others may write to it meanwhile, or put another one in its place.</summary>
        public static FileStream Open(string path) => Try(() => new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete));

        public static byte[] Read(string path)
        {
            using var f = Open(path);
            var all = new byte[f.Length];
            f.ReadExactly(all);
            return all;
        }

        public static string ReadText(string path)
        {
            using var r = new StreamReader(Open(path));
            return r.ReadToEnd();
        }

        /// <summary>Puts a file in the place of another one. Whoever reads finds the old one or the new one, and never a part.</summary>
        public static void Replace(string path, string with) => Try(() => { File.Move(with, path, true); return true; });

        public static void Delete(string path) => Try(() => { File.Delete(path); return true; });

        /// <summary>Gives a folder another name, with all that is in it. Windows does that when nobody has any of these files open.</summary>
        public static void MoveFolder(string from, string to) => Try(() => { Directory.Move(from, to); return true; });

        /// <summary>Does something with a file as soon as nobody else has it.</summary>
        public static T Try<T>(Func<T> what)
        {
            for (var time = Stopwatch.StartNew(); ; Thread.Sleep(5))
                try { return what(); }
                catch (Exception e) when (IsBusy(e) && time.Elapsed < Most) { }
        }

        /// <summary>Whether somebody else has the file just now.</summary>
        private static bool IsBusy(Exception e) => OperatingSystem.IsWindows()
            // While a file goes, Windows says that one may not. The numbers are ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION and, for folders, ERROR_ACCESS_DENIED.
            ? e is UnauthorizedAccessException || e is IOException && (e.HResult & 0xFFFF) is 32 or 33 or 5
            // EAGAIN: elsewhere only programs of .NET keep others out.
            : e is IOException && e.HResult == (OperatingSystem.IsMacOS() ? 35 : 11);
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>
    /// The standard input and output of a program when they lead to a file or to another program. On Windows .NET takes the code page
    /// of the console for them, which has only some letters, and which nobody at the other end knows.
    /// </summary>
    public static class StandardStreams
    {
        // Without a BOM, for readers of JSON do not expect one. A letter that was cut in two becomes a replacement, and is no error.
        private static readonly UTF8Encoding Utf8 = new(false);

        /// <summary>
        /// Makes those that are redirected UTF-8, and opens them for that. A console is left as it is: its code page belongs to all
        /// that run in it, and a change would outlast this program.
        /// </summary>
        public static void UseUtf8()
        {
            // A BOM at the beginning of the input is no part of the text, as in a file.
            if (Console.IsInputRedirected) Console.SetIn(new StreamReader(Console.OpenStandardInput(), Utf8));
            if (Console.IsOutputRedirected) Console.SetOut(Writer(Console.OpenStandardOutput()));
            if (Console.IsErrorRedirected) Console.SetError(Writer(Console.OpenStandardError()));

            // Whoever reads gets each line at once, as from .NET itself.
            static StreamWriter Writer(Stream to) => new(to, Utf8) { AutoFlush = true };
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>
    /// What a change is called that nobody has given a name. It is made of what was called: LineCollection.Add is Add line,
    /// and Device.Name is Change name of device. The user reads it in the list of steps, and so do others in a session.
    /// </summary>
    public static class StepNames
    {
        private static readonly ConcurrentDictionary<string, string> Known = new(new Dictionary<string, string>
        {
            ["Segment.Link"] = "Move devices to line",
            ["UnassignedDevices.Move"] = "Remove devices from lines",
            ["Area.Move"] = "Move lines",
            ["Line.Move"] = "Move segments",
            ["Line.AdditionalGroupAddresses"] = "Change filter of line",
            ["BuildingPart.Link"] = "Add devices to room",
            ["BuildingPart.Unlink"] = "Remove devices from room",
            ["BuildingPart.Move"] = "Move rooms",
            ["Trade.Link"] = "Add devices to trade",
            ["Trade.Unlink"] = "Remove devices from trade",
            ["Trade.Move"] = "Move trades",
            ["GroupRange.Move"] = "Move group addresses",
            ["Connector.Send"] = "Change sending address",
        });

        /// <summary>What the SDK calls something, where people have another word for it.</summary>
        private static readonly Dictionary<string, string> Things = new()
        {
            ["ComObjectInstanceRef"] = "group object", ["Connector"] = "link", ["BuildingPart"] = "room", ["BuildingFunction"] = "function", ["ToDoItem"] = "to-do item",
            ["ProjectHistory"] = "history entry", ["ProjectTrace"] = "log entry", ["AddinData"] = "data of app", ["DeviceBinaryData"] = "data of app", ["UserFile"] = "file",
            ["BusInterface"] = "tunnel", ["AdditionalDeviceAddressInfo"] = "tunnel addresses", ["UnassignedDevices"] = "device",
        };

        public static string Of(string name) => Known.GetOrAdd(name, static n =>
        {
            // Whoever has given it a name knows best.
            if (n.Split('.') is not [{ Length: > 0 } type, { Length: > 0 } what] || n.Contains(' ')) return n;
            if (type.EndsWith("Collection", StringComparison.Ordinal)) type = type[..^10];
            var thing = Things.GetValueOrDefault(type) ?? Words(type);
            return what is "Add" or "Copy" or "Delete" or "Link" or "Unlink" or "Move" ? $"{what} {thing}" : $"Change {Words(what[(what.LastIndexOf('/') + 1)..])} of {thing}";
        });

        /// <summary>IpConfig is IP config.</summary>
        private static string Words(string name) =>
            string.Concat(name.Select((c, i) => i > 0 && char.IsUpper(c) && !char.IsUpper(name[i - 1]) ? $" {char.ToLowerInvariant(c)}" : $"{(i == 0 || !char.IsUpper(name[i - 1]) ? char.ToLowerInvariant(c) : c)}")).Replace("ip ", "IP ", StringComparison.Ordinal);
    }
}

namespace AppHost.ProjectModel
{
    // Changes to group links can invalidate the filters of other loaded couplers.
    internal sealed class TableWatch
    {
        private const string Flag = "CommunicationPartLoaded";
        private readonly KnxProject _file;
        /// <summary>What the devices have that are loaded. Null when it has to be found out anew.</summary>
        private Dictionary<XElement, FilterTable>? _tables;
        /// <summary>What the others had when they were marked or taken out the last time, and when that was.</summary>
        private readonly Dictionary<XElement, (FilterTable Table, long When)> _before = [];
        private bool _isTouched, _hasNew, _isTurn;

        public static void Of(KnxProject file) => _ = new TableWatch(file);

        private TableWatch(KnxProject file)
        {
            _file = file;
            file.History.Beginning += Begin;
            file.History.Edited += Edited;
            file.History.Completing += () => Compare();
            // The marks come back with a step. They are right as long as nobody has loaded such a device or changed anything since.
            file.History.Turning += () =>
            {
                if (!(_isTurn = file.History.Clock > file.History.Since || file.History.IsTakingBack)) return;
                if (_isTouched) _tables = null;
                Begin();
            };
            file.History.Turned += () => { if (_isTurn) Compare(); _isTurn = false; };
            // A step that was given up has left everything as it was. It is simpler to look once more.
            file.History.Closed += () => { if (_isTouched) (_tables, _isTouched) = (null, false); };
        }

        private void Begin() => (_tables, _isTouched, _hasNew) = (_tables ?? Look(), false, false);

        private Dictionary<XElement, FilterTable> Look()
        {
            var loaded = _file.Data.Descendants(_file.Ns + "DeviceInstance").Where(d => (string?)d.Attribute(Flag) is "true" or "1").ToList();
            var couplers = loaded.Where(d => (string?)d.Attribute("Address") == "0" && FilterTable.IsCoupler(_file, d)).ToList();
            return couplers.Count == 0 ? [] : FilterTable.Of(_file, couplers);
        }

        private void Edited(XObject x, XElement? around, XObjectChange change)
        {
            var matters = x switch
            {
                XAttribute a => a.Name.LocalName is "Links" or "GroupAddressRefId" or "Address" or "Unfiltered" or Flag,
                XElement e => e.Name.LocalName is "DeviceInstance" or "Segment" or "Line" or "Area" or "Installation" or "GroupAddress" or "GroupRange"
                    or "ComObjectInstanceRefs" or "ComObjectInstanceRef" or "Connectors" or "Send" or "Receive" or "AdditionalGroupAddresses",
                _ => false,
            };
            if (!matters) return;
            // A device is new here also when its mark comes with a step, as by a merge.
            if (change != XObjectChange.Remove && x is XElement { Name.LocalName: "DeviceInstance" or "Segment" or "Line" or "Area" or "Installation" } or XAttribute { Name.LocalName: Flag }) _hasNew = true;
            // Outside of a step it was loaded, or somebody has taken a step back, or it came from another who works in the project.
            if (_file.History.Current == null && !_isTurn) _tables = null; else _isTouched = true;
        }

        private void Compare()
        {
            if (!_isTouched || _tables is not { } before) return;
            _isTouched = false;
            // While no such device is loaded there is nothing to do, and nothing to look for before one is.
            if (before.Count == 0 && !_isTurn) { if (_hasNew) _tables = null; return; }
            var (now, clock) = (Look(), _file.History.Clock);
            foreach (var (device, table) in now)
                if (LoadedInto(device) is { } old ? !old.Bits.AsSpan().SequenceEqual(table.Bits) : _isTurn) KnxProject.Changed(device, Flag);
            bool IsMarked(XElement device) => (string?)device.Attribute(Flag) != null;
            // One that is taken out of the project keeps its mark, and comes back with it.
            foreach (var (device, table) in before) if (!IsMarked(device) || !now.ContainsKey(device)) _before[device] = (table, clock);
            (_tables, _isTouched) = (now.Where(d => IsMarked(d.Key)).ToDictionary(), false);

            // A step that marks a device knows why. One that is taken back only knows what was true when it was made.
            FilterTable? LoadedInto(XElement device) => before.TryGetValue(device, out var table) ? table
                : _isTurn && _before.TryGetValue(device, out var last) && !_file.Marks.IsNoted(device, Flag, last.When) ? last.Table : null;
        }
    }
}

namespace AppHost.ProjectModel
{
    /// <summary>The texts of the data of a manufacturer in the language of the user, where the file has them.</summary>
    public sealed class Translations
    {
        private readonly Dictionary<(string, string), string> _texts = [];

        /// <param name="d">A file such as Hardware.xml, Catalog.xml or that of a program.</param>
        public Translations(XDocument d, CultureInfo wanted)
        {
            var all = d.Descendants().Where(e => e.Name.LocalName == "Language" && e.Parent?.Name.LocalName == "Languages")
                .Select(e => (Xml: e, Rank: Rank((string?)e.Attribute("Identifier"), wanted))).Where(l => l.Rank < None).OrderBy(l => l.Rank).ToList();
            if (all.Count == 0) return;
            // A file may have products from several sources, each written in a language of its own.
            var written = d.Descendants().Select(e => (string?)e.Attribute("DefaultLanguage")).OfType<string>().Distinct(StringComparer.OrdinalIgnoreCase).ToList();
            var ranks = written.Count > 1 ? new Dictionary<string, int>() : null;
            if (ranks != null) Note(d.Root!, None);
            var one = Rank(written.FirstOrDefault(), wanted);
            foreach (var (language, rank) in all)
            {
                if (ranks == null && rank >= one) break;
                foreach (var e in language.Descendants())
                    if (e.Name.LocalName == "Translation" && (string?)e.Parent!.Attribute("RefId") is { } id && (string?)e.Attribute("AttributeName") is { } name && (string?)e.Attribute("Text") is { Length: > 0 } text
                        && rank < (ranks?.GetValueOrDefault(id, None) ?? one))
                        _texts.TryAdd((id, name), text);
            }

            void Note(XElement e, int around)
            {
                if ((string?)e.Attribute("DefaultLanguage") is { } own) around = Rank(own, wanted);
                if ((string?)e.Attribute("Id") is { } id) ranks[id] = around;
                foreach (var c in e.Elements()) if (c.Name.LocalName != "Languages") Note(c, around);
            }
        }

        private const int None = 4;

        /// <summary>How good a language is for the user: the very same, another one of the same language, English, or none of these.</summary>
        private static int Rank(string? name, CultureInfo wanted) =>
            string.IsNullOrEmpty(name) ? None
            : string.Equals(name, wanted.Name, StringComparison.OrdinalIgnoreCase) ? 0
            : IsSame(name, wanted.Name) ? 1
            : string.Equals(name, "en-US", StringComparison.OrdinalIgnoreCase) ? 2
            : IsSame(name, "en") ? 3 : None;

        /// <summary>Whether two names are of one language, whatever the country.</summary>
        internal static bool IsSame(string a, string b) => string.Equals(a.Split('-')[0], b.Split('-')[0], StringComparison.OrdinalIgnoreCase);

        /// <summary>An attribute of an element, translated where there is a translation.</summary>
        public string? Read(XElement? e, string attribute) =>
            e == null ? null : _texts.Count > 0 && (string?)e.Attribute("Id") is { } id && _texts.TryGetValue((id, attribute), out var t) ? t : (string?)e.Attribute(attribute);
    }
}

namespace AppHost.ProjectModel
{
    public enum ValueKind { Unknown, None, Choice, Number, Float, Time, Text, Address, Color, Date, Picture, Raw }

    /// <summary>One of the values that a parameter can take.</summary>
    public sealed record Choice(string Value, string Text);

    /// <summary>A value that a parameter cannot take, or something else that is refused, with the reason for the user.</summary>
    public class ValueException(string message) : Exception(message);

    /// <summary>The type of a parameter: which values it takes, how the file writes them and how the user sees them.</summary>
    public sealed partial class ValueFormat
    {
        private readonly double? _min, _max;
        private readonly double _factor, _offset;
        private readonly string _unit = "";
        private readonly uint? _maxBytes;
        private readonly Encoding _encoding;
        private readonly string? _space;
        private readonly bool _isNewer;

        /// <param name="type">The element ParameterType of a program.</param>
        /// <param name="encoding">How the program writes its texts into the device. Without it they are counted as UTF-8.</param>
        public ValueFormat(XElement? type, Translations? texts = null, Encoding? encoding = null)
        {
            _encoding = encoding ?? Encoding.UTF8;
            var t = type?.Elements().FirstOrDefault();
            string? Read(string name) => (string?)t?.Attribute(name);
            double? Number(string name) => double.TryParse(Read(name), CultureInfo.InvariantCulture, out var n) ? n : null;
            Hint = Read("UIHint") ?? "";
            (_min, _max, _factor, _offset) = (Number("minInclusive"), Number("maxInclusive"), Number("DisplayFactor") ?? 1, Number("DisplayOffset") ?? 0);
            Step = Number("Increment") ?? 1;
            Bits = (int?)Number("SizeInBit") ?? 0;
            Kind = t?.Name.LocalName switch
            {
                "TypeRestriction" => ValueKind.Choice,
                "TypeNumber" when Read("Type") == "float" => ValueKind.Float,
                "TypeNumber" => ValueKind.Number,
                "TypeFloat" => ValueKind.Float,
                "TypeTime" => ValueKind.Time,
                "TypeText" => ValueKind.Text,
                "TypeIPAddress" => ValueKind.Address,
                "TypeColor" => ValueKind.Color,
                "TypeDate" => ValueKind.Date,
                "TypePicture" => ValueKind.Picture,
                "TypeRawData" or "TypeRaw" => ValueKind.Raw,
                "TypeNone" => ValueKind.None,
                _ => ValueKind.Unknown,
            };
            if (Kind == ValueKind.Choice) Choices = [.. t!.Elements().Where(e => e.Name.LocalName == "Enumeration").Select(e => new Choice((string?)e.Attribute("Value") ?? "", texts?.Read(e, "Text") ?? (string?)e.Attribute("Text") ?? ""))];
            if (Kind == ValueKind.Choice) IsNumeric = Read("Base") is null or "Value";
            if (Kind == ValueKind.Time) _unit = Read("Unit") ?? "Seconds";
            Pattern = Read("Pattern");
            Picture = Kind == ValueKind.Picture ? Read("RefId") : null;
            if (Kind == ValueKind.Raw) _maxBytes = (uint?)t!.Attribute("MaxSize");
            (_space, _isNewer) = (Read("Space"), Read("Version") == "IPv6");
        }

        public ValueKind Kind { get; }
        /// <summary>How the manufacturer wants the value to be edited: CheckBox, Slider, Buttons, Time_hhmmss.</summary>
        public string Hint { get; }
        public IReadOnlyList<Choice> Choices { get; } = [];
        public int Bits { get; }
        public double Step { get; }
        public string? Pattern { get; }
        /// <summary>The identifier of the file of a picture.</summary>
        public string? Picture { get; }
        /// <summary>Whether scripts see the choices as numbers.</summary>
        private bool IsNumeric { get; }
        /// <summary>A number that is only 0 or 1.</summary>
        public bool IsCheckBox => Kind == ValueKind.Number && Hint == "CheckBox";
        /// <summary>The limits as the user sees them.</summary>
        public string? Minimum => _min is { } m && Kind is not ValueKind.Text ? Show(Plain(m)) : null;
        public string? Maximum => _max is { } m && Kind is not ValueKind.Text ? Show(Plain(m)) : null;
        public double? Smallest => _min * _factor + _offset;
        public double? Largest => _max * _factor + _offset;

        private static string Plain(double d) => d.ToString("R", CultureInfo.InvariantCulture);
        private static double? Parse(string s) => double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out var n) ? n : null;

        /// <summary>A value of the file as the user sees it.</summary>
        public string Show(string value)
        {
            switch (Kind)
            {
                case ValueKind.Choice: return Choices.FirstOrDefault(c => c.Value == value)?.Text ?? value;
                case ValueKind.Number or ValueKind.Float: return Parse(value) is { } n ? Math.Round(n * _factor + _offset, 12).ToString(CultureInfo.CurrentCulture) : value;
                case ValueKind.Time: return Parse(value) is { } t ? ShowTime((decimal)t) : value;
                default: return value;
            }
        }

        /// <summary>What the user wrote, as the file has it.</summary>
        /// <exception cref="ValueException">It is no value of this type.</exception>
        public string Read(string text)
        {
            switch (Kind)
            {
                case ValueKind.Choice:
                    return Choices.FirstOrDefault(c => c.Text == text)?.Value ?? Choices.FirstOrDefault(c => c.Value == text)?.Value ?? throw new ValueException($"“{text}” is not a valid choice.");
                case ValueKind.Number or ValueKind.Float:
                    if (!double.TryParse(text, NumberStyles.Float, CultureInfo.CurrentCulture, out var n) && !double.TryParse(text, NumberStyles.Float, CultureInfo.InvariantCulture, out n)) throw new ValueException($"“{text}” is not a valid number.");
                    return Check(Plain(_factor == 1 && _offset == 0 ? n : Math.Round((n - _offset) / _factor, 12)));
                case ValueKind.Time: return Check(ReadTime(text).ToString(CultureInfo.InvariantCulture));
                default: return Check(text);
            }
        }

        /// <summary>Makes sure that a value of the file is one that the type allows.</summary>
        public string Check(string value)
        {
            switch (Kind)
            {
                case ValueKind.Choice when Choices.All(c => c.Value != value): return Choices.FirstOrDefault(c => c.Text == value)?.Value ?? throw new ValueException($"“{value}” is not a valid choice.");
                case ValueKind.Number or ValueKind.Float or ValueKind.Time:
                    if (Parse(value) is not { } n) throw new ValueException($"“{value}” is not a valid number.");
                    if (Kind != ValueKind.Float && n != Math.Truncate(n)) throw new ValueException($"“{Show(value)}” is not a valid whole number.");
                    if (n < _min || n > _max) throw new ValueException($"The value must be between {Minimum} and {Maximum}.");
                    break;
                case ValueKind.Text when Bits > 0 && _encoding.GetByteCount(value) > Bits / 8: throw new ValueException($"The text must not exceed {Bits / 8} bytes.");
                case ValueKind.Text when Pattern is { Length: > 0 } p && value.Length > 0 && !Fits(p, value): throw new ValueException($"The text must match the pattern {p}.");
                case ValueKind.Address when Address(value, _isNewer) == null: throw new ValueException(_isNewer ? $"“{value}” is not a valid IPv6 address, for example fe80::1." : $"“{value}” is not a valid IP address, for example 192.168.1.20.");
                case ValueKind.Color when Color(value, _space) == null: throw new ValueException($"“{value}” is not a valid colour, for example FF8000.");
                case ValueKind.Raw:
                    byte[] bytes;
                    try { bytes = Convert.FromBase64String(value); }
                    catch (FormatException) { throw new ValueException("Raw data must be encoded as base64."); }
                    if (bytes.Length > _maxBytes) throw new ValueException($"Raw data exceeds {_maxBytes} bytes.");
                    return Convert.ToBase64String(bytes);
                case ValueKind.None or ValueKind.Picture or ValueKind.Unknown: throw new ValueException("The value of this parameter cannot be set.");
            }
            return value;
        }

        /// <summary>The bytes of an address of the network as a device has them. Null when the text is none.</summary>
        /// <param name="isNewer">The type wants an address of IPv6. Else it has four numbers, and so four bytes.</param>
        internal static byte[]? Address(string value, bool isNewer = false)
        {
            if (!System.Net.IPAddress.TryParse(value, out var a)) return null;
            if (isNewer) return a.AddressFamily == System.Net.Sockets.AddressFamily.InterNetworkV6 ? a.GetAddressBytes() : null;
            // .NET makes four numbers of fewer in a way of its own, which nobody means here.
            return a.AddressFamily == System.Net.Sockets.AddressFamily.InterNetwork && value.Count(c => c == '.') == 3 ? a.GetAddressBytes() : null;
        }

        /// <summary>The bytes of a colour as the file has it: red, green and blue, with or without # before them. Null when the text is none.</summary>
        /// <param name="space">RGB or HSV, which have three bytes. Of another one it is not known how many it has, so it is taken as it comes.</param>
        internal static byte[]? Color(string value, string? space)
        {
            var digits = value.StartsWith('#') ? value[1..] : value;
            if (digits.Length == 0 || digits.Length % 2 != 0 || !digits.All(char.IsAsciiHexDigit)) return null;
            return space is null or "" or "RGB" or "HSV" && digits.Length != 6 ? null : Convert.FromHexString(digits);
        }

        private static bool Fits(string pattern, string value)
        {
            try { return Regex.IsMatch(value, $"^(?:{pattern})$", RegexOptions.None, TimeSpan.FromSeconds(1)); }
            // The patterns are written for another kind of expressions; what cannot be read forbids nothing.
            catch (Exception e) when (e is ArgumentException or RegexMatchTimeoutException) { return true; }
        }

        /// <summary>How many milliseconds one step of the value is.</summary>
        private decimal Unit => _unit switch
        {
            "Milliseconds" or "PackedSecondsAndMilliseconds" or "PackedMinutesSecondsAndMilliseconds" => 1,
            "TenMilliseconds" => 10,
            "HundredMilliseconds" => 100,
            "TenSeconds" => 10_000,
            "Minutes" => 60_000,
            "Hours" => 3_600_000,
            "Days" => 86_400_000,
            _ => 1000,
        };

        /// <summary>The parts of a time that are shown: h, m, s, f of hh:mm:ss.fff; nothing where a plain number is.</summary>
        private string TimeParts => Hint.Split('_') is [_, var p, ..] && Hint.StartsWith("Time", StringComparison.Ordinal) ? p : Hint.StartsWith("Duration:", StringComparison.Ordinal) ? Hint[9..] : _unit switch
        {
            "PackedSecondsAndMilliseconds" => "ssfff",
            "PackedMinutesSecondsAndMilliseconds" => "mmssfff",
            "PackedDaysHoursMinutesAndSeconds" => "ddhhmmss",
            _ => "",
        };

        private static readonly (char Letter, decimal Milliseconds)[] Parts = [('d', 86_400_000), ('h', 3_600_000), ('m', 60_000), ('s', 1000), ('f', 1)];

        private string ShowTime(decimal value)
        {
            var parts = Parts.Where(p => TimeParts.Contains(p.Letter)).ToArray();
            if (parts.Length == 0) return $"{value.ToString(CultureInfo.CurrentCulture)} {UnitName}";
            var rest = value * Unit;
            var b = new StringBuilder();
            for (var i = 0; i < parts.Length; i++)
            {
                var n = Math.Floor(rest / parts[i].Milliseconds);
                rest -= n * parts[i].Milliseconds;
                if (i > 0) b.Append(parts[i].Letter == 'f' ? '.' : parts[i - 1].Letter == 'd' ? ' ' : ':');
                b.Append(n.ToString(i == 0 ? "0" : parts[i].Letter == 'f' ? "000" : "00", CultureInfo.InvariantCulture));
            }
            return b.ToString();
        }

        /// <summary>What stands behind a time that is shown as a number.</summary>
        private string UnitName => _unit switch { "Milliseconds" => "ms", "TenMilliseconds" => "× 10 ms", "HundredMilliseconds" => "× 100 ms", "TenSeconds" => "× 10 s", "Minutes" => "min", "Hours" => "h", "Days" => "d", _ => "s" };

        private decimal ReadTime(string text)
        {
            text = text.Trim();
            var parts = Parts.Where(p => TimeParts.Contains(p.Letter)).ToArray();
            var numbers = Digits().Matches(text).Select(m => decimal.Parse(m.Value, CultureInfo.InvariantCulture)).ToArray();
            if (numbers.Length == 0 || numbers.Length > Math.Max(1, parts.Length)) throw new ValueException($"“{text}” is not a valid time.");
            if (parts.Length == 0) return numbers[0];
            // Parts that are left out are those at the beginning, or the milliseconds.
            var last = parts.Length;
            if (parts[^1].Letter == 'f' && !text.Contains('.') && numbers.Length < parts.Length) last--;
            else if (parts[^1].Letter == 'f' && text.Contains('.')) numbers[^1] = decimal.Parse("0." + Digits().Matches(text)[^1].Value, CultureInfo.InvariantCulture) * 1000;
            decimal sum = 0;
            for (var i = 0; i < numbers.Length; i++) sum += numbers[i] * parts[last - numbers.Length + i].Milliseconds;
            return Math.Truncate(sum / Unit);
        }

        [GeneratedRegex(@"\d+")] private static partial Regex Digits();

        /// <summary>A value as the script of a program sees it.</summary>
        internal object ToScript(string value) => Kind is ValueKind.Number or ValueKind.Float or ValueKind.Time || Kind == ValueKind.Choice && IsNumeric ? Parse(value) is { } n ? n : value : value;

        /// <summary>What a script has worked out, as the file has it.</summary>
        internal string FromScript(object? value) => value switch
        {
            bool b => b ? "1" : "0",
            double d when Kind is ValueKind.Number or ValueKind.Time or ValueKind.Choice && d != Math.Truncate(d) => Plain(Math.Round(d, MidpointRounding.AwayFromZero)),
            double d => Plain(d),
            IFormattable f => f.ToString(null, CultureInfo.InvariantCulture),
            _ => value?.ToString() ?? "",
        };
    }
}

namespace AppHost.ProjectModel
{
    using System.Buffers;

    /// <summary>
    /// XML cannot hold every character. Texts from other programs bring some that it cannot, like the line break inside a cell
    /// of a table. One of them would be enough to make a whole project impossible to save.
    /// </summary>
    public static class XmlText
    {
        private static readonly SearchValues<char> Bad = SearchValues.Create([.. Enumerable.Range(0, 32).Select(c => (char)c).Where(c => c is not ('\t' or '\n' or '\r')), '\uFFFE', '\uFFFF']);

        private static bool IsGood(ReadOnlySpan<char> text)
        {
            if (text.ContainsAny(Bad)) return false;
            // Two of these make one character; one alone is none.
            for (var i = text.IndexOfAnyInRange('\uD800', '\uDFFF'); i >= 0 && i < text.Length; i++)
                if (char.IsSurrogate(text[i]) && !(i + 1 < text.Length && char.IsSurrogatePair(text[i], text[++i]))) return false;
            return true;
        }

        /// <summary>The text without what XML cannot hold. The old signs for a new line and a new page become a space.</summary>
        public static string Clean(string text)
        {
            if (IsGood(text)) return text;
            var to = new StringBuilder(text.Length);
            for (var i = 0; i < text.Length; i++)
                if (i + 1 < text.Length && char.IsSurrogatePair(text[i], text[i + 1])) to.Append(text[i]).Append(text[++i]);
                else if (text[i] is '\v' or '\f') to.Append(' ');
                else if (XmlConvert.IsXmlChar(text[i])) to.Append(text[i]);
            return to.ToString();
        }

        /// <summary>The same document when all of it can be written, or else a copy that can.</summary>
        public static XDocument Clean(XDocument d)
        {
            if (d.Descendants().All(e => e.Attributes().All(a => IsGood(a.Value)) && e.Nodes().OfType<XText>().All(t => IsGood(t.Value)))) return d;
            d = new(d);
            foreach (var e in d.Descendants())
            {
                foreach (var a in e.Attributes()) a.Value = Clean(a.Value);
                foreach (var t in e.Nodes().OfType<XText>()) t.Value = Clean(t.Value);
            }
            return d;
        }
    }
}

namespace Portable.Windows.On
{
    using Avalonia;
    using Avalonia.Controls;
    using Avalonia.Input;
    using Avalonia.Input.Platform;
    using Avalonia.Media.Imaging;
    using Avalonia.Platform.Storage;
    using Avalonia.Threading;
    using SkiaSharp;
    using Native = Portable.Windows.Window;

    /// <summary>
    /// Gives our windows real ones of Avalonia. Avalonia has a thread of its own, the first one of the program, as macOS wants it; the
    /// windows above live on theirs. The two only leave each other work to do, and neither waits for the other.
    /// </summary>
    public sealed class AvaloniaHost : Host
    {
        private sealed class Nothing : Application;

        private static readonly Dispatcher Ui = Dispatcher.UIThread;
        private readonly List<AvaloniaWindow> _windows = [];
        /// <summary>Never shown: it knows the screens and the clipboard.</summary>
        private readonly global::Avalonia.Controls.Window _hidden = new();
        private volatile IReadOnlyList<Screen> _screens;

        internal static void Do(Action what) => Ui.Post(what, DispatcherPriority.Send);

        /// <summary>
        /// Pixels per unit of the screen of Avalonia. On macOS it places windows in points, and a window draws as many pixels as the best
        /// screen has per point; elsewhere it counts pixels.
        /// </summary>
        internal static double Points { get; private set; } = 1;
        internal static (int X, int Y) Pixels(PixelPoint p) => ((int)Math.Round(p.X * Points), (int)Math.Round(p.Y * Points));
        internal static PixelPoint Units(int x, int y) => new((int)Math.Round(x / Points), (int)Math.Round(y / Points));

        private AvaloniaHost()
        {
            _screens = Look();
            _hidden.Screens.Changed += (_, _) => _screens = Look();
            if (Application.Current?.PlatformSettings is { } settings)
            {
                void Read(global::Avalonia.Platform.PlatformColorValues all) => _isDark = all.ThemeVariant == global::Avalonia.Platform.PlatformThemeVariant.Dark;
                Read(settings.GetColorValues());
                settings.ColorValuesChanged += (_, all) => { var before = _isDark; Read(all); if (before != _isDark) TellLookChanged(); };
            }
            Clipboard.GetText = () => Wait(() => _hidden.Clipboard!.TryGetTextAsync());
            Clipboard.SetText = t => Wait(async () => { await _hidden.Clipboard!.SetTextAsync(OperatingSystem.IsWindows() ? t : t.Replace("\r\n", "\n")); return t; });
            Clipboard.GetFiles = () => Wait(async () => (await _hidden.Clipboard!.TryGetFilesAsync())?.Select(f => f.TryGetLocalPath()).OfType<string>().ToArray());
        }

        /// <summary>Shows the windows of the program, which runs on a thread of its own, until it is over.</summary>
        public static int Run(Func<int> program)
        {
            AppBuilder.Configure<Nothing>().UsePlatformDetect().SetupWithoutStarting();
            if (OperatingSystem.IsMacOS()) Points = MacScreens.MostPixelsPerPoint();
            Current = new AvaloniaHost();
            var code = 0;
            Exception? failed = null;
            using var over = new CancellationTokenSource();
            var thread = new Thread(() =>
            {
                try { code = program(); }
                catch (Exception e) { failed = e; }
                finally { Do(over.Cancel); }
            }) { Name = "Program" };
            if (OperatingSystem.IsWindows()) thread.SetApartmentState(ApartmentState.STA);
            thread.Start();
            Ui.MainLoop(over.Token);
            if (failed != null) System.Runtime.ExceptionServices.ExceptionDispatchInfo.Throw(failed);
            return code;
        }

        private Screen[] Look()
        {
            var n = 0;
            static int Px(int units) => (int)Math.Round(units * Points);
            static Box Of(PixelRect r) => Box.Of(Px(r.X), Px(r.Y), Px(r.Width), Px(r.Height));
            var all = _hidden.Screens.All.OrderByDescending(static s => s.IsPrimary).ToList();
            Screen[] screens = [.. all.Select(s => new Screen(++n, Of(s.Bounds), Of(s.WorkingArea), s.Scaling * Points))];
            AppHost.Runtime.Log.Write("Host", "INFO", $"Screens: {string.Join("; ", all.Select(s => $"{s.Bounds} at {s.Scaling}"))}, {Points} pixels per unit.");
            return screens;
        }

        /// <summary>Asks the thread of Avalonia for something that takes a while. The windows above may go on with their messages.</summary>
        private static T? Wait<T>(Func<Task<T?>> ask, bool goOn = false)
        {
            var done = new TaskCompletionSource<T?>(TaskCreationOptions.RunContinuationsAsynchronously);
            Do(async () =>
            {
                try { done.SetResult(await ask()); }
                catch (Exception e) { AppHost.Runtime.Log.Write("Host", "ERROR", e.ToString()); done.SetResult(default); }
            });
            if (!goOn) return done.Task.GetAwaiter().GetResult();
            MessageQueue.Current.WaitFor(done.Task);
            return done.Task.Result;
        }

        public override IReadOnlyList<Screen> Screens => _screens is { Count: > 0 } s ? s : base.Screens;

        public override HostWindow Create(Native window)
        {
            var w = new AvaloniaWindow(this, window);
            Do(() => _windows.Add(w));
            return w;
        }
        public override bool GivesHandles => OperatingSystem.IsWindows();
        public override bool ShowsOthers => OperatingSystem.IsWindows();
        internal void Forget(AvaloniaWindow w) => _windows.Remove(w);
        internal bool IsOneActive => _windows.Exists(static w => w.IsActive);

        private Box? _frame;
        public override Box FrameOf(int style, int exStyle) => _frame ?? base.FrameOf(style, exStyle);
        /// <summary>A window with a frame shows how large one is here.</summary>
        internal void KnowFrame(Box frame)
        {
            if (frame == _frame) return;
            _frame = frame;
            foreach (var w in _windows) w.Framed();
        }

        // The mouse.

        private global::Avalonia.Input.Cursor _cursor = global::Avalonia.Input.Cursor.Default;
        internal global::Avalonia.Input.Cursor CursorNow => _cursor;

        public override void ShowCursor(Portable.Windows.Cursor cursor) => Do(() =>
        {
            _cursor = cursor.Picture is { } p ? new(Of(p), new(cursor.HotX, cursor.HotY)) : new(cursor.Id switch
            {
                0 => StandardCursorType.None,
                32513 => StandardCursorType.Ibeam,
                32514 => StandardCursorType.Wait,
                32515 => StandardCursorType.Cross,
                32516 => StandardCursorType.UpArrow,
                32642 => StandardCursorType.TopLeftCorner,
                32643 => StandardCursorType.TopRightCorner,
                32644 => StandardCursorType.SizeWestEast,
                32645 => StandardCursorType.SizeNorthSouth,
                32646 => StandardCursorType.SizeAll,
                32648 => StandardCursorType.No,
                32649 => StandardCursorType.Hand,
                32650 => StandardCursorType.AppStarting,
                32651 => StandardCursorType.Help,
                _ => StandardCursorType.Arrow,
            });
            foreach (var w in _windows) w.ShowCursor(_cursor);
        });

        internal static Bitmap Of(SKImage image)
        {
            using var data = image.Encode(SKEncodedImageFormat.Png, 100);
            using var s = data.AsStream();
            return new(s);
        }

        // What the system has for the user.

        public override bool IsDark => _isDark;
        private volatile bool _isDark;

        public override string[]? Pick(Native? owner, Pick what)
        {
            // Nobody works with the owner meanwhile, but it is drawn.
            var off = owner?.Root is { IsEnabled: true } w ? w : null;
            off?.Enable(false);
            try { return Wait(() => PickThere(owner, what), true) ?? []; }
            finally
            {
                if (off is { IsDestroyed: false }) { off.Enable(true); off.Activate(); }
            }
        }

        private async Task<string[]?> PickThere(Native? owner, Pick what)
        {
            var top = (TopLevel?)_windows.Find(w => w.Window == owner?.Root)?.Real ?? _hidden;
            var storage = top.StorageProvider;
            var start = what.Start is { Length: > 0 } s ? await storage.TryGetFolderFromPathAsync(new Uri(Path.GetFullPath(s))) : null;
            FilePickerFileType[] types = [.. (what.Filters ?? []).Select(static f => new FilePickerFileType(f.Name) { Patterns = [.. f.Patterns.Select(static p => p == "*.*" ? "*" : p)] })];
            var first = what.Filter > 0 && what.Filter <= types.Length ? types[what.Filter - 1] : null;
            IEnumerable<IStorageItem> chosen;
            if (what.Folder) chosen = await storage.OpenFolderPickerAsync(new() { Title = what.Title, AllowMultiple = what.Many, SuggestedStartLocation = start });
            else if (what.Save)
                chosen = await storage.SaveFilePickerAsync(new() { Title = what.Title, SuggestedStartLocation = start, SuggestedFileName = what.Name, DefaultExtension = what.Extension, FileTypeChoices = types, SuggestedFileType = first, ShowOverwritePrompt = what.AskBeforeReplacing }) is { } f ? [f] : [];
            else chosen = await storage.OpenFilePickerAsync(new() { Title = what.Title, AllowMultiple = what.Many, SuggestedStartLocation = start, SuggestedFileName = what.Name, FileTypeFilter = types, SuggestedFileType = first });
            return [.. chosen.Select(static i => i.TryGetLocalPath()).OfType<string>()];
        }
    }
}

namespace Portable.Windows.On
{
    using Avalonia;
    using Avalonia.Controls;
    using Avalonia.Input;
    using Avalonia.Interactivity;
    using Avalonia.Media;
    using Avalonia.Rendering.SceneGraph;
    using Avalonia.Skia;
    using SkiaSharp;
    using Native = Portable.Windows.Window;

    /// <summary>One real window. What the windows above ask for comes from their thread and is done on the one of Avalonia; what the user does goes back the same way.</summary>
    internal sealed class AvaloniaWindow : HostWindow
    {
        private readonly AvaloniaHost _host;
        private Box _bounds;
        private int _waiting;
        private bool _closing, _opened;
        private PointerPressedEventArgs? _pressed;
        /// <summary>The mouse was pressed in this window, and the program moves the window since then: it goes with the mouse.</summary>
        private bool _isPressed, _isCarried;

        public Native Window { get; }
        public global::Avalonia.Controls.Window Real { get; private set; } = null!;
        public bool IsActive => Real.IsActive;

        /// <summary>A popup: without a frame, over its owner, and the keyboard stays where it is.</summary>
        private bool IsPopup => (Window.ExStyle & (WS.NoActivate | WS.ToolWindow)) != 0 && (Window.Style & WS.Caption) != WS.Caption;

        public AvaloniaWindow(AvaloniaHost host, Native window)
        {
            (_host, Window) = (host, window);
            AvaloniaHost.Do(() =>
            {
                try { Make(); }
                finally { _made.TrySetResult(Real?.TryGetPlatformHandle()?.Handle ?? 0); }
            });
        }

        private readonly TaskCompletionSource<nint> _made = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public override nint Handle => _made.Task.Result;

        /// <summary>Tells the window above, on its thread.</summary>
        private void Tell(Action what) => Window.Queue.Later(() => { if (!Window.IsDestroyed) what(); });

        private void Make()
        {
            var w = new global::Avalonia.Controls.Window
            {
                WindowStartupLocation = WindowStartupLocation.Manual,
                SizeToContent = SizeToContent.Manual,
                Content = new Canvas(),
                Background = Window.IsLayered ? Brushes.Transparent : Brushes.White,
                Title = Window.Text,
                Cursor = _host.CursorNow,
                MinWidth = 1, MinHeight = 1,
            };
            if (Window.IsLayered) w.TransparencyLevelHint = [WindowTransparencyLevel.Transparent];
            Real = w;
            Style();
            if (OperatingSystem.IsWindows() && IsPopup)
                Win32Properties.AddWindowStylesCallback(w, static (style, ex) => (style, ex | WS.NoActivate));

            if (OperatingSystem.IsWindows() && Window.IsLayered) Win32Properties.AddWndProcHookCallback(w, LetThrough);

            if (OperatingSystem.IsLinux() && IsPopup) X11.LeaveAlone(w.TryGetPlatformHandle());

            w.Opened += (_, _) => Opened();
            w.PositionChanged += (_, _) => Placed();
            w.Resized += (_, _) => { _isSizing = false; Placed(); };
            w.PropertyChanged += (_, e) => { if (e.Property == global::Avalonia.Controls.Window.WindowStateProperty) Placed(); };
            w.Activated += (_, _) =>
            {
                if ((Window.ExStyle & WS.NoActivate) == 0) Tell(Window.HostActivated);
            };
            // Another window of ours may take over in a moment, and a popup is none to take over. On Linux the focus may be taken from one
            // window some time before the other one gets it, and who has pressed the mouse on that one must not lose it.
            w.Deactivated += (_, _) => global::Avalonia.Threading.DispatcherTimer.RunOnce(() => { if (!_host.IsOneActive) Tell(() => { Keys.ReleaseAll(); Window.HostDeactivated(); }); },
                TimeSpan.FromMilliseconds(OperatingSystem.IsLinux() ? 120 : 1), global::Avalonia.Threading.DispatcherPriority.Background);
            w.Closing += (_, e) =>
            {
                // A window is asked too when its owner is to close, and its no would count for both. WPF decides that for the owner and takes the others along.
                if (_closing || e.CloseReason == WindowCloseReason.OwnerWindowClosing) return;
                e.Cancel = true;
                Tell(() => { if (Window.IsEnabled) Window.Post(WM.SysCommand, SC.Close, 0); });
            };
            w.Closed += (_, _) => _host.Forget(this);

            const RoutingStrategies way = RoutingStrategies.Tunnel;
            w.AddHandler(InputElement.PointerMovedEvent, (_, e) => { var (x, y) = At(e); Tell(() => Mouse.Move(Window, x, y)); }, way);
            void Press(PointerEventArgs e, bool isDown)
            {
                if (ButtonOf(e.GetCurrentPoint(w).Properties.PointerUpdateKind) is not { } b) return;
                var ((x, y), now) = (At(e), MessageQueue.Now);
                Tell(() => Mouse.Press(Window, b, isDown, x, y, now));
            }
            w.AddHandler(InputElement.PointerPressedEvent, (_, e) =>
            {
                (_pressed, _isPressed, _isCarried) = (e, true, false);
                Press(e, true);
            }, way);
            w.AddHandler(InputElement.PointerReleasedEvent, (_, e) =>
            {
                Press(e, false);
                (_isPressed, _isCarried) = (false, false);
            }, way);
            w.AddHandler(InputElement.PointerWheelChangedEvent, (_, e) =>
            {
                var (x, y) = At(e);
                if (e.Delta.Y != 0) Tell(() => Mouse.Wheel(Window, (int)Math.Round(e.Delta.Y * 120), false, x, y));
                if (e.Delta.X != 0) Tell(() => Mouse.Wheel(Window, -(int)Math.Round(e.Delta.X * 120), true, x, y));
            }, way);
            w.PointerExited += (_, _) => Tell(() => Mouse.Leave(Window));
            w.AddHandler(InputElement.KeyDownEvent, (_, e) => { if (VirtualKeys.Of(e.Key) is > 0 and var k) Tell(() => Native.Key(k, true)); }, way);
            w.AddHandler(InputElement.KeyUpEvent, (_, e) => { if (VirtualKeys.Of(e.Key) is > 0 and var k) Tell(() => Native.Key(k, false)); }, way);
            w.AddHandler(InputElement.TextInputEvent, (_, e) => { if (e.Text is { Length: > 0 } t) Tell(() => Native.Type(t)); }, way);
        }

        private static int? ButtonOf(PointerUpdateKind kind) => kind switch
        {
            PointerUpdateKind.LeftButtonPressed or PointerUpdateKind.LeftButtonReleased => 0,
            PointerUpdateKind.RightButtonPressed or PointerUpdateKind.RightButtonReleased => 1,
            PointerUpdateKind.MiddleButtonPressed or PointerUpdateKind.MiddleButtonReleased => 2,
            PointerUpdateKind.XButton1Pressed or PointerUpdateKind.XButton1Released => 3,
            PointerUpdateKind.XButton2Pressed or PointerUpdateKind.XButton2Released => 4,
            _ => null,
        };
        private (int, int) At(PointerEventArgs e)
        {
            if (_isCarried && Pointer.Now() is { } now) return now;
            var (p, corner) = (e.GetPosition(Real), AvaloniaHost.Pixels(Real.PointToScreen(default)));
            return (corner.X + (int)Math.Floor(p.X * Scale), corner.Y + (int)Math.Floor(p.Y * Scale));
        }

        // The place. Ours counts the frame in, the one of Avalonia has its size without it.

        private double Scale => OperatingSystem.IsMacOS() ? AvaloniaHost.Points : _opened ? Real.RenderScaling : Portable.Windows.Screen.Of(_bounds).Scale;

        public override void SetBounds(Box bounds)
        {
            Interlocked.Increment(ref _waiting);
            Interlocked.Increment(ref _asked);
            AvaloniaHost.Do(() =>
            {
                if (_isPressed && (bounds.Left, bounds.Top) != (_bounds.Left, _bounds.Top)) _isCarried = true;
                _bounds = bounds;
                if (Interlocked.Decrement(ref _waiting) == 0) Place();
            });
        }

        private void Place()
        {
            if (Real.WindowState is WindowState.Maximized or WindowState.FullScreen) return;
            var f = Window.HasFrame ? _host.FrameOf(Window.Style, Window.ExStyle) : default;
            var (width, height) = (Math.Max(1, _bounds.Width - f.Left - f.Right), Math.Max(1, _bounds.Height - f.Top - f.Bottom));
            var (left, top) = Window.HasOwnTitle ? _edge : default;
            Real.Position = AvaloniaHost.Units(_bounds.Left - left, _bounds.Top - top);
            (Real.Width, Real.Height) = (width / Scale, height / Scale);
            _isSizing = Math.Abs(Real.ClientSize.Width * Scale - width) > 1 || Math.Abs(Real.ClientSize.Height * Scale - height) > 1;
            if (!OperatingSystem.IsLinux() || !_opened || IsPopup) return;
            // The manager of the windows may keep a window where it was, so that it stays on the screen. Nothing changes then, and nothing is told.
            // Without a look at it the mouse would be taken for somewhere else in the window from now on.
            _look?.Dispose();
            _look = global::Avalonia.Threading.DispatcherTimer.RunOnce(Placed, TimeSpan.FromMilliseconds(250));
        }
        private IDisposable? _look;

        /// <summary>On Linux a new size comes some time after it was asked for. Until then the window tells the old one, which nobody wants to have.</summary>
        private bool _isSizing;

        /// <summary>
        /// From the corner of the real window to that of its inside, when the program draws the title. Windows keeps edges around such a
        /// window that nobody sees, and the user takes it by them. They are none of what the window above calls its place.
        /// </summary>
        private (int Left, int Top) _edge;

        private (int Left, int Top) EdgeNow()
        {
            var (corner, at) = (AvaloniaHost.Pixels(Real.PointToScreen(default)), AvaloniaHost.Pixels(Real.Position));
            return (corner.X - at.X, corner.Y - at.Y);
        }

        private Box Now()
        {
            var f = Window.HasFrame ? _host.FrameOf(Window.Style, Window.ExStyle) : default;
            var (width, height) = ((int)Math.Round(Real.ClientSize.Width * Scale), (int)Math.Round(Real.ClientSize.Height * Scale));
            var corner = AvaloniaHost.Pixels(Window.HasOwnTitle ? Real.PointToScreen(default) : Real.Position);
            return _isSizing ? Box.Of(corner.X, corner.Y, _bounds.Width, _bounds.Height) : Box.Of(corner.X, corner.Y, width + f.Left + f.Right, height + f.Top + f.Bottom);
        }

        private void Placed()
        {
            if (!_opened || _closing || Volatile.Read(ref _waiting) != 0) return;
            LookAtFrame();
            var now = Now();
            var state = Real.WindowState switch { WindowState.Minimized => 1, WindowState.Maximized or WindowState.FullScreen => 2, _ => 0 };
            if (state == 1) now = _bounds;
            if (now == _bounds && state == _state) return;
            // On Linux a window that is no longer as large as the screen tells so before it has its size again. Whoever hears of the old size
            // with that would ask for it, and the window would stay that large.
            if (OperatingSystem.IsLinux() && (_state, state) == (2, 0) && (now.Width, now.Height) == (_bounds.Width, _bounds.Height) && !_isLate)
            {
                _late?.Dispose();
                _late = global::Avalonia.Threading.DispatcherTimer.RunOnce(() => { _isLate = true; Placed(); _isLate = false; }, TimeSpan.FromMilliseconds(150));
                return;
            }
            (_bounds, _state) = (now, state);
            // What was asked for meanwhile counts more than what was there before.
            var asked = Volatile.Read(ref _asked);
            Tell(() => { if (asked == Volatile.Read(ref _asked)) Window.HostState(state, now); });
        }
        private int _state, _asked;
        private IDisposable? _late;
        private bool _isLate;

        private void Opened()
        {
            _opened = true;
            // Only a window that is seen has these edges, and it was put in its place without them.
            if (Window.HasOwnTitle && Real.WindowState == WindowState.Normal && EdgeNow() is var edge && edge != _edge)
            {
                _edge = edge;
                Place();
            }
            Placed();
        }

        public void Framed() { if (Window.HasFrame) Tell(Window.HostFramed); }

        /// <summary>On Linux the frame comes after the window, and with some window managers there is none.</summary>
        private void LookAtFrame()
        {
            if (!Window.HasFrame || Real.WindowState != WindowState.Normal) return;
            var (left, top) = EdgeNow();
            var (right, below) = (0, 0);
            if (Real.FrameSize is { } size)
            {
                var client = Real.ClientSize;
                (right, below) = ((int)Math.Round((size.Width - client.Width) * Scale) - left, (int)Math.Round((size.Height - client.Height) * Scale) - top);
            }
            else if (!OperatingSystem.IsLinux() || left != 0 || top != 0) return;
            if (left >= 0 && top >= 0 && right >= 0 && below >= 0) _host.KnowFrame(new(left, top, right, below));
        }

        // What the windows above ask for.

        public override void Show(bool activate) => AvaloniaHost.Do(() =>
        {
            Real.ShowActivated = activate;
            if (Real.IsVisible) { if (activate) Real.Activate(); return; }
            // A list beside the text that is written, for example. It is no popup for WPF, but the manager of the windows would put it anywhere.
            if (OperatingSystem.IsLinux() && !activate && !Window.HasFrame && Window.Owner != null) X11.LeaveAlone(Real.TryGetPlatformHandle());
            if (OwnerWindow is { IsVisible: true } o) Real.Show(o);
            else Real.Show();
        });
        private global::Avalonia.Controls.Window? OwnerWindow => (Window.Owner?.Host as AvaloniaWindow)?.Real;

        /// <summary>A window that belongs to another one now is shown again, for only then the system learns of it.</summary>
        public override void SetOwner(Native? owner) => AvaloniaHost.Do(() =>
        {
            if (_closing || IsPopup || !Real.IsVisible || Real.Owner == OwnerWindow) return;
            Real.Hide();
            Show(false);
        });

        public override void Hide() => AvaloniaHost.Do(() => { if (!_closing) Real.Hide(); });
        public override void Close() => AvaloniaHost.Do(() =>
        {
            _closing = true;
            Real.Close();
            _host.Forget(this);
        });
        public override void Activate() => AvaloniaHost.Do(() => { if (Real.IsVisible && !Real.IsActive) Real.Activate(); });
        public override void SetTopmost(bool on) => AvaloniaHost.Do(() => Real.Topmost = on || IsPopup);
        public override void ToFront() => AvaloniaHost.Do(() => { if (Real.IsVisible && !IsPopup && Window.Owner == null) Real.Activate(); });
        public override void SetState(int state) => AvaloniaHost.Do(() =>
        {
            _state = state;
            Real.WindowState = state switch { 1 => WindowState.Minimized, 2 => WindowState.Maximized, _ => WindowState.Normal };
        });
        public override void UpdateStyle() => AvaloniaHost.Do(Style);
        public override void UpdateText() => AvaloniaHost.Do(() => Real.Title = Window.Text);
        public override void SetIcon(SKImage? icon) => AvaloniaHost.Do(() => Real.Icon = icon == null ? null : new(AvaloniaHost.Of(icon)));
        public void ShowCursor(global::Avalonia.Input.Cursor c) => Real.Cursor = c;

        private void Style()
        {
            // A title that the program draws. Windows keeps its shadow, its round corners and what it does at the edges of the screen.
            // macOS keeps its three buttons, if the program has left room for them, or else only the edges. On Linux the program draws the edges as well.
            var isMac = OperatingSystem.IsMacOS() && Window.HasOwnTitle;
            var hasButtons = isMac && Window.HasGlassTitle;
            var isExtended = hasButtons || OperatingSystem.IsWindows() && Window.HasOwnTitle;
            Real.ExtendClientAreaToDecorationsHint = isExtended;
            Real.WindowDecorations = Window.HasFrame || hasButtons ? WindowDecorations.Full : isExtended || isMac ? WindowDecorations.BorderOnly : WindowDecorations.None;
            if (OperatingSystem.IsLinux() && Window.HasOwnTitle) X11.DrawsFrame(Real.TryGetPlatformHandle());
            Real.CanResize = (Window.Style & WS.SizeBox) != 0;
            Real.CanMinimize = (Window.Style & WS.MinimizeBox) != 0;
            Real.CanMaximize = (Window.Style & WS.MaximizeBox) != 0;
            Real.ShowInTaskbar = !IsPopup && ((Window.ExStyle & WS.AppWindow) != 0 || Window.Owner == null && (Window.ExStyle & WS.ToolWindow) == 0);
            Real.Topmost = (Window.ExStyle & WS.Topmost) != 0 || IsPopup;
        }

        public override void DragMove() => Drag(e => Real.BeginMoveDrag(e));
        public override void DragSize(int edge) => Drag(e => Real.BeginResizeDrag(edge switch
        {
            1 => WindowEdge.West, 2 => WindowEdge.East, 3 => WindowEdge.North, 4 => WindowEdge.NorthWest, 5 => WindowEdge.NorthEast, 6 => WindowEdge.South, 7 => WindowEdge.SouthWest, _ => WindowEdge.SouthEast,
        }, e));
        private void Drag(Action<PointerPressedEventArgs> begin) => AvaloniaHost.Do(() =>
        {
            if (_pressed is not { } e) return;
            _pressed = null;
            begin(e);
            // The system keeps the mouse until the button is up, and nobody hears of that.
            Tell(() => Keys.Release(1));
        });

        public override void Draw(SKPicture content) => AvaloniaHost.Do(() =>
        {
            ((Canvas)Real.Content!).Show(content);
            if (!Window.IsLayered || _closing) return;
            var solid = new Solid(content, _bounds.Width, _bounds.Height);
            if (solid.IsSameAs(_solid)) return;
            _solid = solid;
            if (OperatingSystem.IsLinux()) X11.Shape(Real.TryGetPlatformHandle(), solid);
        });

        // The mouse goes through where a window with transparent places has nothing.

        private Solid? _solid;

        private nint LetThrough(nint window, uint message, nint w, nint l, ref bool handled)
        {
            const uint hitTest = 0x84;
            if (message != hitTest || _solid is not { } solid) return 0;
            var (x, y) = ((short)(l & 0xFFFF), (short)(l >> 16 & 0xFFFF));
            if (solid.At(x - Real.Position.X, y - Real.Position.Y)) return 0;
            handled = true;
            return -1; // the next window below, of ours
        }

        /// <summary>Shows the picture that was drawn last, point by point.</summary>
        private sealed class Canvas : Control
        {
            private SKPicture? _picture;

            public void Show(SKPicture picture)
            {
                _picture = picture;
                InvalidateVisual();
            }
            public override void Render(DrawingContext context)
            {
                if (_picture != null) context.Custom(new Drawing(_picture, new(Bounds.Size), OperatingSystem.IsMacOS() ? AvaloniaHost.Points : TopLevel.GetTopLevel(this)?.RenderScaling ?? 1));
            }
        }

        private sealed class Drawing(SKPicture picture, Rect bounds, double scale) : ICustomDrawOperation
        {
            public Rect Bounds => bounds;
            public bool HitTest(Point p) => bounds.Contains(p);
            public bool Equals(ICustomDrawOperation? other) => false;
            public void Dispose() { }
            public void Render(ImmediateDrawingContext context)
            {
                if (context.TryGetFeature<ISkiaSharpApiLeaseFeature>() is not { } feature) return;
                using var lease = feature.Lease();
                var canvas = lease.SkCanvas;
                canvas.Save();
                canvas.Scale((float)(1 / scale));
                canvas.DrawPicture(picture);
                canvas.Restore();
            }
        }
    }
}

namespace Portable.Windows.On
{
    /// <summary>
    /// Where the mouse is on the screen right now, from the system itself. An event tells only where it was in its window, and that is of no
    /// use while the window goes with the mouse.
    /// </summary>
    internal static partial class Pointer
    {
        [StructLayout(LayoutKind.Sequential)] private struct Whole { public int X, Y; }
        [StructLayout(LayoutKind.Sequential)] private struct Real { public double X, Y; }

        [LibraryImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] private static partial bool GetCursorPos(out Whole to);

        private const string Graphics = "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices", Foundation = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation";
        [LibraryImport(Graphics)] private static partial nint CGEventCreate(nint source);
        [LibraryImport(Graphics)] private static partial Real CGEventGetLocation(nint of);
        [LibraryImport(Foundation)] private static partial void CFRelease(nint what);

        /// <returns>Null when the system does not tell.</returns>
        internal static (int X, int Y)? Now()
        {
            if (OperatingSystem.IsLinux()) return X11.Pointer();
            if (OperatingSystem.IsWindows()) return GetCursorPos(out var p) ? (p.X, p.Y) : null;
            if (!OperatingSystem.IsMacOS() || CGEventCreate(0) is not (not 0 and var e)) return null;
            var at = CGEventGetLocation(e);
            CFRelease(e);
            return ((int)Math.Floor(at.X * AvaloniaHost.Points), (int)Math.Floor(at.Y * AvaloniaHost.Points));
        }
    }

    internal static partial class MacScreens
    {
        private const string Objc = "/usr/lib/libobjc.A.dylib";
        [LibraryImport(Objc, StringMarshalling = StringMarshalling.Utf8)] private static partial nint objc_getClass(string name);
        [LibraryImport(Objc, StringMarshalling = StringMarshalling.Utf8)] private static partial nint sel_registerName(string name);
        [LibraryImport(Objc, EntryPoint = "objc_msgSend")] private static partial nint Send(nint to, nint what);
        [LibraryImport(Objc, EntryPoint = "objc_msgSend")] private static partial nint Send(nint to, nint what, nuint index);
        [LibraryImport(Objc, EntryPoint = "objc_msgSend")] private static partial double SendForNumber(nint to, nint what);

        /// <summary>The backing scale factor of the screen that has the most, 1 without any.</summary>
        internal static double MostPixelsPerPoint()
        {
            var screens = Send(objc_getClass("NSScreen"), sel_registerName("screens"));
            if (screens == 0) return 1;
            var (count, at, factor) = ((nuint)Send(screens, sel_registerName("count")), sel_registerName("objectAtIndex:"), sel_registerName("backingScaleFactor"));
            var most = 1.0;
            for (nuint i = 0; i < count; i++) most = Math.Max(most, SendForNumber(Send(screens, at, i), factor));
            return most;
        }
    }
}

namespace Portable.Windows.On
{
    using Avalonia.Input;

    /// <summary>The numbers Windows has for the keys.</summary>
    internal static class VirtualKeys
    {
        private static readonly bool Mac = OperatingSystem.IsMacOS();

        public static int Of(Key key) => key switch
        {
            >= Key.A and <= Key.Z => 0x41 + (key - Key.A),
            >= Key.D0 and <= Key.D9 => 0x30 + (key - Key.D0),
            >= Key.NumPad0 and <= Key.NumPad9 => 0x60 + (key - Key.NumPad0),
            >= Key.F1 and <= Key.F24 => 0x70 + (key - Key.F1),
            Key.Back => 0x08, Key.Tab => 0x09, Key.Clear => 0x0C, Key.Return => 0x0D, Key.Pause => 0x13, Key.CapsLock => 0x14, Key.Escape => 0x1B, Key.Space => 0x20,
            Key.PageUp => 0x21, Key.PageDown => 0x22, Key.End => 0x23, Key.Home => 0x24, Key.Left => 0x25, Key.Up => 0x26, Key.Right => 0x27, Key.Down => 0x28,
            Key.PrintScreen => 0x2C, Key.Insert => 0x2D, Key.Delete => 0x2E, Key.Help => 0x2F,
            // The programs know Ctrl where the Mac has Cmd.
            Key.LWin => Mac ? 0xA2 : 0x5B, Key.RWin => Mac ? 0xA3 : 0x5C, Key.Apps => 0x5D,
            Key.LeftShift => 0xA0, Key.RightShift => 0xA1, Key.LeftCtrl => 0xA2, Key.RightCtrl => 0xA3, Key.LeftAlt => 0xA4, Key.RightAlt => 0xA5,
            Key.Multiply => 0x6A, Key.Add => 0x6B, Key.Separator => 0x6C, Key.Subtract => 0x6D, Key.Decimal => 0x6E, Key.Divide => 0x6F, Key.NumLock => 0x90, Key.Scroll => 0x91,
            Key.OemSemicolon => 0xBA, Key.OemPlus => 0xBB, Key.OemComma => 0xBC, Key.OemMinus => 0xBD, Key.OemPeriod => 0xBE, Key.OemQuestion => 0xBF, Key.OemTilde => 0xC0,
            Key.OemOpenBrackets => 0xDB, Key.OemPipe => 0xDC, Key.OemCloseBrackets => 0xDD, Key.OemQuotes => 0xDE, Key.Oem8 => 0xDF, Key.OemBackslash => 0xE2,
            Key.BrowserBack => 0xA6, Key.BrowserForward => 0xA7,
            _ => 0,
        };
    }
}

namespace Portable.Windows.On
{
    /// <summary>What has to be said to an X server that Avalonia does not say for its windows.</summary>
    internal static unsafe partial class X11
    {
        [StructLayout(LayoutKind.Sequential)]
        private struct Attributes
        {
            public nuint BackgroundPixmap, BackgroundPixel, BorderPixmap, BorderPixel;
            public int BitGravity, WindowGravity, BackingStore;
            public nuint BackingPlanes, BackingPixel;
            public int SaveUnder;
            public nint EventMask, DoNotPropagate;
            public int OverrideRedirect;
            public nuint Colormap, Cursor;
        }

        [LibraryImport("libX11.so.6")] private static partial nint XOpenDisplay(nint name);
        [LibraryImport("libX11.so.6")] private static partial int XChangeWindowAttributes(nint display, nint window, nuint which, Attributes* to);
        [LibraryImport("libX11.so.6")] private static partial int XSync(nint display, int discard);
        [LibraryImport("libX11.so.6", StringMarshalling = StringMarshalling.Utf8)] private static partial nuint XInternAtom(nint display, string name, int onlyIfThere);
        [LibraryImport("libX11.so.6")] private static partial nuint XGetSelectionOwner(nint display, nuint selection);
        [LibraryImport("libX11.so.6")] private static partial int XDefaultScreen(nint display);
        [LibraryImport("libXext.so.6")] private static partial void XShapeCombineRectangles(nint display, nint window, int kind, int x, int y, Rectangle* rectangles, int count, int operation, int order);

        [StructLayout(LayoutKind.Sequential)]
        private struct Rectangle
        {
            public short X, Y;
            public ushort Width, Height;
        }

        /// <summary>Takes the mouse only where there is something. Without a program that mixes the windows nothing can be transparent: there the window itself is no bigger than that.</summary>
        public static void Shape(global::Avalonia.Platform.IPlatformHandle? window, Solid solid)
        {
            if (window is not { HandleDescriptor: "XID" } || Display.Value == 0) return;
            var all = solid.Rectangles().Select(r => new Rectangle { X = (short)r.X, Y = (short)r.Y, Width = (ushort)r.Width, Height = (ushort)r.Height }).ToArray();
            var isMixed = XGetSelectionOwner(Display.Value, XInternAtom(Display.Value, $"_NET_WM_CM_S{XDefaultScreen(Display.Value)}", 0)) != 0;
            const int bounding = 0, input = 2, set = 0, ordered = 3;
            fixed (Rectangle* first = all)
            {
                XShapeCombineRectangles(Display.Value, window.Handle, input, 0, 0, first, all.Length, set, ordered);
                if (!isMixed) XShapeCombineRectangles(Display.Value, window.Handle, bounding, 0, 0, first, all.Length, set, ordered);
            }
            XSync(Display.Value, 0);
        }

        [LibraryImport("libX11.so.6")] private static partial int XChangeProperty(nint display, nint window, nuint name, nuint type, int bits, int mode, nint* data, int count);

        /// <summary>
        /// The window draws its title and its edges itself, and no shadow around them. Some managers of windows take a window without a
        /// frame that is as large as the screen for one that wants to be over all else, with the panels of the desktop hidden. This tells them better.
        /// </summary>
        public static void DrawsFrame(global::Avalonia.Platform.IPlatformHandle? window)
        {
            if (window is not { HandleDescriptor: "XID" } || Display.Value == 0) return;
            const nuint cardinal = 6;
            var none = stackalloc nint[4];
            new Span<nint>(none, 4).Clear();
            XChangeProperty(Display.Value, window.Handle, XInternAtom(Display.Value, "_GTK_FRAME_EXTENTS", 0), cardinal, 32, 0, none, 4);
            XSync(Display.Value, 0);
        }

        [LibraryImport("libX11.so.6")] private static partial nint XDefaultRootWindow(nint display);
        [LibraryImport("libX11.so.6")] private static partial int XQueryPointer(nint display, nint window, out nint root, out nint child, out int rootX, out int rootY, out int x, out int y, out uint pressed);

        /// <summary>Where the mouse is on the screen. Null when it is on another screen.</summary>
        public static (int X, int Y)? Pointer() =>
            Display.Value != 0 && XQueryPointer(Display.Value, XDefaultRootWindow(Display.Value), out _, out _, out var x, out var y, out _, out _, out _) != 0 ? (x, y) : null;

        private const nuint OverrideRedirect = 1 << 9;
        private static readonly Lazy<nint> Display = new(static () => XOpenDisplay(0));

        /// <summary>A menu or a tip stays where it is put and takes no keyboard: the manager of the windows keeps its hands off. To be said before the window is shown.</summary>
        public static void LeaveAlone(global::Avalonia.Platform.IPlatformHandle? window)
        {
            if (window is not { HandleDescriptor: "XID" } || Display.Value == 0) return;
            var a = new Attributes { OverrideRedirect = 1 };
            XChangeWindowAttributes(Display.Value, window.Handle, OverrideRedirect, &a);
            XSync(Display.Value, 0);
        }
    }
}
