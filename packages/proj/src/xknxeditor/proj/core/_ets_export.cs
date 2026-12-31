using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Linq.Expressions;
using System.Reflection;
using System.Runtime.ExceptionServices;
using System.Security;
using System.Security.Permissions;
using System.Security.Policy;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Threading;
using System.Xml;
using Expression = System.Linq.Expressions.Expression;

namespace EtsSignExport
{
  internal static class Program
  {
    private static readonly SecretScanner DiagnosticIdentity = new SecretScanner(new[]
    {
      Environment.UserName, Environment.MachineName,
    });
    private static readonly string[] RequiredFiles =
    {
      "ETS6N.exe", "ETS6N.exe.config", "Autofac.dll", "Knx.Ets.Sdk.dll",
      "Knx.Ets.ObjectModel.dll", "Knx.Ets.Xml.ObjectModel.dll", "Knx.Ets.ViewModel.dll",
      "Knx.Ets.HawkNET.dll", "Knx.Ets.ObjectModelWindowsBase.dll",
    };

    [STAThread]
    private static int Main(string[] args)
    {
      var stdout = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true };
      Console.SetOut(stdout);
      int code;
      try
      {
        using (var exportLock = new Mutex(false, @"Global\XknxEditor.EtsExport"))
        {
          bool acquired;
          try { acquired = exportLock.WaitOne(0); }
          catch (AbandonedMutexException) { acquired = true; }
          if (!acquired)
          {
            throw new FailureException("Another export through ETS is running. Wait for it to finish and try again.");
          }
          try { code = Run(args); }
          finally { exportLock.ReleaseMutex(); }
        }
      }
      catch (Exception ex)
      {
        Error(Text.OneLine(ex.Message));
        code = ex is FailureException failure ? failure.ExitCode : 1;
      }
      Console.Out.Flush();
      Environment.Exit(code);
      return code;
    }

    private static void Error(string message)
    {
      Console.Out.WriteLine("ERROR=" + Text.OneLine(Text.Scrub(DiagnosticIdentity, message)));
    }

    // A diagnostic line for the editor's log; callers redact secrets first.
    internal static void Log(string message)
    {
      var line = Text.OneLine(Text.Scrub(DiagnosticIdentity, message));
      if (!string.IsNullOrEmpty(line))
      {
        Console.Out.WriteLine("LOG=" + line);
        Console.Out.Flush();
      }
    }

    private const string StoreChanged =
      "ETS data changed during the run; is ETS running? Close ETS and try again. Nothing was added to ETS.";

    internal static void EnsureEtsClosed()
    {
      foreach (var name in new[] { "ETS6N", "ETS6", "ets5n" })
      {
        var processes = Process.GetProcessesByName(name);
        foreach (var process in processes) process.Dispose();
        if (processes.Length > 0)
        {
          throw new FailureException("ETS is running. Close ETS and keep it closed until the export finishes.", 3);
        }
      }
    }

    private static int Run(string[] args)
    {
      string etsDir, input, output, password;
      bool acceptUntested, keepInEts, replaceInEts;
      string parseError;
      if (!ParseArgs(args, out etsDir, out input, out output, out password, out acceptUntested, out keepInEts,
        out replaceInEts, out parseError))
      {
        DiagnosticIdentity.AddRange(new[] { password });
        Error(parseError);
        return 2;
      }
      DiagnosticIdentity.AddRange(new[] { password });

      if (Environment.OSVersion.Platform != PlatformID.Win32NT)
      {
        Error("this tool runs only on Windows with a locally installed, licensed ETS 6");
        return 3;
      }
      Log(System.Runtime.InteropServices.RuntimeInformation.OSDescription.Trim() + ", "
        + System.Runtime.InteropServices.RuntimeInformation.ProcessArchitecture + " process, "
        + System.Runtime.InteropServices.RuntimeInformation.FrameworkDescription);
      Log("options: password " + (string.IsNullOrEmpty(password) ? "not given" : "given")
        + ", untested versions " + (acceptUntested ? "accepted" : "refused")
        + (replaceInEts ? ", into the ETS project store, replacing an earlier state" : keepInEts ? ", into the ETS project store" : ""));

      EnsureEtsClosed();

      etsDir = Path.GetFullPath(etsDir).TrimEnd(Path.DirectorySeparatorChar);
      if (!Directory.Exists(etsDir))
      {
        Error("the ETS directory '" + etsDir + "' does not exist");
        return 3;
      }
      foreach (var file in RequiredFiles)
      {
        if (!File.Exists(Path.Combine(etsDir, file)))
        {
          Error("the ETS directory is missing '" + file + "'");
          return 3;
        }
      }

      string versionError;
      bool tested;
      if (!VersionAllowed(Path.Combine(etsDir, "ETS6N.exe"), acceptUntested, out tested, out versionError))
      {
        Error(versionError);
        return 3;
      }

      string inputFull, outputFull = null;
      try
      {
        inputFull = Path.GetFullPath(input);
        if (!keepInEts)
        {
          outputFull = Path.GetFullPath(output);
        }
      }
      catch (Exception ex)
      {
        Error("a path is not valid: " + Text.OneLine(ex.Message));
        return 2;
      }

      if (!File.Exists(inputFull))
      {
        Error("the input file '" + inputFull + "' does not exist");
        return 2;
      }
      if (!keepInEts)
      {
        if (string.Equals(inputFull, outputFull, StringComparison.OrdinalIgnoreCase))
        {
          Error("the output file must differ from the input file; the input is never modified");
          return 2;
        }
        var outputParent = Path.GetDirectoryName(outputFull);
        if (string.IsNullOrEmpty(outputParent) || !Directory.Exists(outputParent))
        {
          Error("the output folder does not exist");
          return 2;
        }
      }

      ArchiveShape shape;
      try
      {
        shape = ArchiveShape.Inspect(inputFull);
      }
      catch (Exception)
      {
        Error("'" + inputFull + "' cannot be read as a project archive (.knxproj is a ZIP file)");
        return 2;
      }
      if (shape.ProjectCount != 1)
      {
        Error("the file contains " + shape.ProjectCount + " project(s); exactly one is required");
        return 2;
      }
      if (shape.IsProtected && string.IsNullOrEmpty(password))
      {
        Error("the project is password protected; pass --password-stdin");
        return 5;
      }
      Log("input project " + (shape.IsProtected ? "is" : "is not") + " password protected");

      var inputHashBefore = Digest.OfFile(inputFull);
      var fingerprintBefore = StoreFingerprint.Take();

      var workDir = Path.Combine(Path.GetTempPath(), "ets-sign-" + Guid.NewGuid().ToString("N"));
      Directory.CreateDirectory(workDir);
      var tempDir = Path.Combine(workDir, "Temp");
      Directory.CreateDirectory(tempDir);

      try
      {
      var previousTmp = Environment.GetEnvironmentVariable("TMP");
      var previousTemp = Environment.GetEnvironmentVariable("TEMP");
      Environment.SetEnvironmentVariable("TMP", tempDir);
      Environment.SetEnvironmentVariable("TEMP", tempDir);

      var request = new ExportRequest
      {
        EtsDirectory = etsDir,
        InputPath = inputFull,
        WorkDirectory = workDir,
        Password = password,
        CloudRestore = tested,
        KeepInEts = keepInEts,
        ReplaceInEts = replaceInEts,
        InputProjectId = shape.ProtectedProjectIds.Concat(shape.PlainProjectIds).Single(),
      };

      ExportResult result;
      var unloaded = true;
      var setup = new AppDomainSetup
      {
        ApplicationBase = etsDir,
        ConfigurationFile = Path.Combine(etsDir, "ETS6N.exe.config"),
        DisallowCodeDownload = true,
      };
      var domain = AppDomain.CreateDomain("ets-sign", null, setup,
        new PermissionSet(PermissionState.Unrestricted), new StrongName[0]);
      try
      {
        var worker = (ExportWorker)domain.CreateInstanceFromAndUnwrap(
          typeof(ExportWorker).Assembly.Location, typeof(ExportWorker).FullName);
        result = worker.Run(request, new Progress());
      }
      finally
      {
        Environment.SetEnvironmentVariable("TMP", previousTmp);
        Environment.SetEnvironmentVariable("TEMP", previousTemp);
        try { AppDomain.Unload(domain); }
        catch (CannotUnloadAppDomainException) { unloaded = false; }
      }

      if (!result.Success)
      {
        Error(Text.OneLine(result.Message) ?? "the export failed");
        return result.ExitCode != 0 ? result.ExitCode : 1;
      }

      var notes = new List<string>(result.Notes ?? new List<string>());
      if (!keepInEts)
      {
        string publishError;
        if (!Publish(workDir, outputFull, inputFull, inputHashBefore, result, password, out publishError))
        {
          Error(Text.OneLine(publishError));
          return 1;
        }
      }

      var fingerprintAfter = StoreFingerprint.Take();
      if (!StoreFingerprint.Same(fingerprintBefore, fingerprintAfter))
      {
        Log("ETS stores changed during the run: " + string.Join("; ", fingerprintAfter.Except(fingerprintBefore)));
        if (keepInEts)
        {
          Error(StoreChanged);
          return 3;
        }
        notes.Add("ETS data changed during the run; is ETS running? This tool writes nothing to the global ETS stores.");
      }

      string keptId = null;
      var replaced = false;
      if (keepInEts)
      {
        if (!result.Closed || !unloaded)
        {
          Error("ETS did not close the project cleanly; nothing was added to ETS.");
          return 1;
        }
        if (!File.Exists(inputFull) || !string.Equals(Digest.OfFile(inputFull), inputHashBefore, StringComparison.Ordinal))
        {
          Error("the input file changed during the run; nothing was added to ETS");
          return 1;
        }
        string leftover;
        keptId = ProjectStoreCopy.Put(Path.Combine(workDir, "ProjectStore"), result.ProjectStore, result.ProjectGuid, replaceInEts, () =>
        {
          var stores = StoreFingerprint.Take();
          var store = StoreFingerprint.Of(result.ProjectStore);
          if (!StoreFingerprint.Same(fingerprintBefore, stores) || store != result.StoreBefore
            || store.EndsWith(StoreFingerprint.Unreadable, StringComparison.Ordinal))
          {
            Log("ETS stores changed during the run: "
              + string.Join("; ", stores.Except(fingerprintBefore).Concat(new[] { store }.Except(new[] { result.StoreBefore }))));
            throw new FailureException(StoreChanged, 3);
          }
          EnsureEtsClosed();
        }, out replaced, out leftover);
        Log((replaced ? "replaced the project in" : "added the project to") + " the ETS project store as " + keptId);
        if (leftover != null)
        {
          notes.Add("a work folder is left in " + leftover + "; delete it");
        }
      }

      Console.Out.WriteLine("LICENSE_NAME=" + Text.OneLine(result.LicenseName));
      Console.Out.WriteLine("LICENSE_NUMBER=" + Text.OneLine(result.LicenseNumber));
      Console.Out.WriteLine("LICENSED_DEVICES=" + result.LicensedDevices.ToString(CultureInfo.InvariantCulture));
      if (keepInEts)
      {
        Console.Out.WriteLine("PROJECT_ID=" + keptId);
        Console.Out.WriteLine("PROJECT_PATH=" + Text.OneLine(Path.Combine(result.ProjectStore, keptId)));
        Console.Out.WriteLine("KEPT_IN_ETS=true");
        Console.Out.WriteLine("REPLACED=" + (replaced ? "true" : "false"));
      }
      else
      {
        Console.Out.WriteLine("CERT=" + (result.Certificate ? "true" : "false"));
        Console.Out.WriteLine("VALIDATION=" + (result.Validation ? "true" : "false"));
      }
      foreach (var note in notes)
      {
        var line = Text.OneLine(note);
        if (!string.IsNullOrEmpty(line))
        {
          Console.Out.WriteLine("NOTE=" + line);
        }
      }
      Console.Out.WriteLine("STATUS=ok");
      return 0;
      }
      finally
      {
        TryDeleteDirectory(workDir);
      }
    }

    private static bool ParseArgs(string[] args, out string etsDir, out string input,
      out string output, out string password, out bool acceptUntested, out bool keepInEts, out bool replaceInEts,
      out string error)
    {
      etsDir = input = output = password = null;
      acceptUntested = keepInEts = replaceInEts = false;
      error = null;
      var positional = new List<string>();
      for (var i = 0; i < args.Length; i++)
      {
        var arg = args[i];
        if (arg == "--password-stdin")
        {
          password = ReadPassword();
          if (string.IsNullOrEmpty(password)) { error = "--password-stdin needs a password on the standard input"; return false; }
        }
        else if (arg == "--accept-untested")
        {
          acceptUntested = true;
        }
        else if (arg == "--keep-in-ets")
        {
          keepInEts = true;
        }
        else if (arg == "--replace-in-ets")
        {
          keepInEts = replaceInEts = true;
        }
        else if (arg.StartsWith("--", StringComparison.Ordinal))
        {
          error = "unknown argument '" + arg + "'";
          return false;
        }
        else
        {
          positional.Add(arg);
        }
      }
      if (positional.Count != (keepInEts ? 2 : 3))
      {
        error = "usage: <exe> <ets-dir> <input.knxproj> (<output.knxproj> | --keep-in-ets | --replace-in-ets) [--password-stdin] [--accept-untested]";
        return false;
      }
      etsDir = positional[0];
      input = positional[1];
      output = keepInEts ? null : positional[2];
      return true;
    }

    // The project password as one line of UTF-8, whatever the console's code page.
    private static string ReadPassword()
    {
      using (var reader = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false)))
      {
        return reader.ReadLine();
      }
    }

    private static bool VersionAllowed(string executable, bool acceptUntested, out bool tested, out string error)
    {
      error = null;
      tested = false;
      var raw = FileVersionInfo.GetVersionInfo(executable).FileVersion ?? "";
      Log("ETS6N.exe version " + raw);
      var token = raw.Split(' ')[0];
      Version version;
      if (!Version.TryParse(token, out version))
      {
        error = "the ETS version could not be read from ETS6N.exe";
        return false;
      }
      if (version.Major != 6)
      {
        error = "ETS " + token + " is not supported; this tool works with ETS 6 only";
        return false;
      }
      if (version.Minor == 4)
      {
        tested = true;
        return true;
      }
      if (!acceptUntested)
      {
        error = "ETS " + token + " was not tested with this tool; pass --accept-untested to continue";
        return false;
      }
      return true;
    }

    private static bool Publish(string workDir, string target, string inputFull,
      string inputHashBefore, ExportResult result, string password, out string error)
    {
      error = null;
      if (!result.Certificate || !result.Validation)
      {
        error = "ETS did not produce a validated certificate; nothing was written. Use 'Export Without Certificate' to export without a certificate.";
        return false;
      }
      var source = Path.Combine(workDir, "out", "export.knxproj");
      if (!File.Exists(source))
      {
        error = "ETS produced no export file";
        return false;
      }
      if (!File.Exists(inputFull) || !string.Equals(Digest.OfFile(inputFull), inputHashBefore, StringComparison.Ordinal))
      {
        error = "the input file changed during the run; nothing was written";
        return false;
      }

      var content = File.ReadAllBytes(source);
      if (result.OutputSha256 != null && !string.Equals(Digest.OfBytes(content), result.OutputSha256, StringComparison.Ordinal))
      {
        error = "the copy of ETS's export differs from what ETS wrote";
        return false;
      }

      var secrets = new SecretScanner(new List<string> { password });
      if (result.Secrets != null)
      {
        secrets.AddRange(result.Secrets);
      }
      if (secrets.ContainsSecret(content))
      {
        error = "the export would contain the project password or a derived key; it was not written";
        return false;
      }

      var staging = target + ".tmp-" + Guid.NewGuid().ToString("N").Substring(0, 8);
      try
      {
        File.Copy(source, staging, false);
        // Replace (not delete-then-move): a failure here must not leave the previous export gone.
        if (File.Exists(target))
        {
          File.Replace(staging, target, null);
        }
        else
        {
          File.Move(staging, target);
        }
      }
      catch (Exception ex)
      {
        error = "the export could not be written: " + Text.OneLine(ex.Message);
        return false;
      }
      finally
      {
        try { if (File.Exists(staging)) File.Delete(staging); }
        catch (Exception) { }
      }
      if (result.Secrets != null)
      {
        Array.Clear(result.Secrets, 0, result.Secrets.Length);
      }
      return true;
    }

    private static void TryDeleteDirectory(string directory)
    {
      for (var attempt = 0; attempt < 6; attempt++)
      {
        try
        {
          if (Directory.Exists(directory))
          {
            Directory.Delete(directory, true);
          }
          return;
        }
        catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException)
        {
          Thread.Sleep(400);
        }
      }
    }
  }

  internal static class Text
  {
    private static readonly Regex MailAddress = new Regex("[^\\s@<>\"'()]+@[^\\s@<>\"'()]+\\.[A-Za-z]{2,}", RegexOptions.CultureInvariant);
    private static readonly Regex TokenLike = new Regex("[A-Za-z0-9+/_=-]{20,}", RegexOptions.CultureInvariant);
    private static readonly Regex ProfilePath = new Regex(@"(?i)([A-Z]:\\Users\\|/Users/|/home/)[^\\/\r\n]+", RegexOptions.CultureInvariant);
    private static readonly Regex PrivateField = new Regex(
      @"(?i)\b((?:license|licence)[ _-]?(?:number|no)|customer|company|user[ _-]?name|password|(?:access[ _-]?|refresh[ _-]?|one[ _-]?time[ _-]?)?token|session[ _-]?id)\s*[:=]\s*(?:""[^""]*""|'[^']*'|[^,;\r\n}]+)", RegexOptions.CultureInvariant);
    private static readonly Regex UrlData = new Regex(@"(https?://[^/\s{}]+)(/[^\s{}]*)?", RegexOptions.CultureInvariant);

    // Diagnostic redaction must not change the certificate or the published result.
    public static string Scrub(SecretScanner secrets, string text)
    {
      if (string.IsNullOrEmpty(text))
      {
        return text;
      }
      text = ProfilePath.Replace(text, "$1<user>");
      text = PrivateField.Replace(text, "$1=<redacted>");
      text = UrlData.Replace(text, "$1/<redacted>");
      text = MailAddress.Replace(secrets.Redact(text), "<e-mail>");
      return TokenLike.Replace(text, m => m.Value.Any(c => char.IsDigit(c) || "+/_=-".IndexOf(c) >= 0) ? "<redacted>" : m.Value);
    }

    public static string OneLine(string value)
    {
      if (value == null)
      {
        return null;
      }
      var builder = new StringBuilder(value.Length);
      foreach (var c in value)
      {
        builder.Append(c == '\r' || c == '\n' || c == '\t' ? ' ' : c);
      }
      return builder.ToString().Trim();
    }
  }

  internal sealed class LicenceStatus
  {
    public bool SignedIn;
    public bool CloudDongle;
    public bool? WorkflowRequired;
    public string StartupFailure;

    public string FailureMessage()
    {
      string cause;
      if (!string.IsNullOrEmpty(StartupFailure))
      {
        cause = "The startup licensing check failed: " + StartupFailure + ".";
      }
      else if (WorkflowRequired == true)
      {
        cause = SignedIn
          ? "ETS is signed in to MyKNX, but its startup licensing check requires licence selection or activation in ETS."
          : "ETS's startup licensing check requires sign-in. Start ETS, sign in to MyKNX and activate your licence, then close ETS.";
      }
      else if (SignedIn)
      {
        cause = "ETS is signed in to MyKNX" + (CloudDongle ? " and recognises a cloud dongle" : "")
          + ", but its export service found no licence it can sign this export with within 20 seconds.";
      }
      else
      {
        cause = "No signing licence is available, and no signed-in MyKNX session was restored."
          + " Start ETS, check its licence and sign-in state, then close ETS.";
      }
      return cause + " Connect a licensed dongle, or use 'Sign with MyKNX Login' to sign with your cloud licence."
        + " Nothing was exported.";
    }
  }

  internal sealed class Progress : MarshalByRefObject
  {
    public override object InitializeLifetimeService()
    {
      return null;
    }

    public void Report(string stage)
    {
      Console.Out.WriteLine("STAGE=" + stage);
      Console.Out.Flush();
    }

    public void Log(string message)
    {
      Program.Log(message);
    }
  }

  [Serializable]
  internal sealed class ExportRequest
  {
    public string EtsDirectory;
    public string InputPath;
    public string WorkDirectory;
    public string Password;
    // The cloud licence is restored only on the tested ETS version; elsewhere only a dongle is used.
    public bool CloudRestore;
    // The saved project goes into the user's project store instead of an exported file.
    public bool KeepInEts;
    public bool ReplaceInEts;
    public string InputProjectId;
  }

  [Serializable]
  internal sealed class ExportResult
  {
    public bool Success;
    public string Message;
    public int ExitCode;
    public string LicenseName = "";
    public string LicenseNumber = "";
    public int LicensedDevices;
    public bool Certificate;
    public bool Validation;
    public string ProjectStore = "";
    public string StoreBefore = "";
    public string ProjectGuid = "";
    public bool Closed = true;
    public int Devices;
    public int InputDevices = -1;
    public int GroupAddresses;
    public int InputGroupAddresses = -1;
    public bool OutputProtected;
    public string OutputSha256;
    public string[] Secrets;
    public List<string> Notes = new List<string>();
  }

  internal sealed class ExportWorker : MarshalByRefObject
  {
    public ExportWorker()
    {
      var self = typeof(ExportWorker).Assembly;
      var ownName = self.GetName().Name;
      var toolDirectory = Path.GetDirectoryName(self.Location);
      AppDomain.CurrentDomain.AssemblyResolve += (sender, resolveArgs) =>
      {
        var requested = new AssemblyName(resolveArgs.Name).Name ?? "";
        if (requested != ownName)
        {
          return null;
        }
        foreach (var extension in new[] { ".exe", ".dll" })
        {
          var candidate = Path.Combine(toolDirectory, ownName + extension);
          if (File.Exists(candidate))
          {
            return Assembly.UnsafeLoadFrom(candidate);
          }
        }
        return null;
      };
    }

    public override object InitializeLifetimeService()
    {
      return null;
    }

    public ExportResult Run(ExportRequest request, Progress progress)
    {
      var result = new ExportResult();
      var secrets = new SecretScanner(new List<string> { request.Password });
      Exception hostFailure = null;
      var completed = 0;

      var thread = new Thread(() =>
      {
        var dispatcher = Dispatcher.CurrentDispatcher;
        try
        {
          var application = new Application { ShutdownMode = ShutdownMode.OnExplicitShutdown };
          dispatcher.BeginInvoke((Action)(() =>
          {
            ExportSession session = null;
            try
            {
              session = new ExportSession(request, result, dispatcher, application, progress, secrets);
              if (!session.RunStartupPhase())
              {
                Close(session, dispatcher, () => Volatile.Write(ref completed, 1), result);
              }
              else
              {
                var running = session;
                Task.Run((Action)running.RunWorkPhase).ContinueWith(task =>
                {
                  if (task.Exception != null)
                  {
                    RecordHostFailure(result, task.Exception.GetBaseException(), secrets, progress);
                  }
                  dispatcher.BeginInvoke((Action)(() => Close(running, dispatcher, () => Volatile.Write(ref completed, 1), result)));
                }, TaskScheduler.Default);
              }
            }
            catch (Exception ex)
            {
              RecordHostFailure(result, ex, secrets, progress);
              if (session != null)
              {
                Close(session, dispatcher, () => Volatile.Write(ref completed, 1), result);
              }
              else
              {
                dispatcher.BeginInvokeShutdown(DispatcherPriority.Background);
              }
            }
          }));
          Dispatcher.Run();
        }
        catch (Exception ex)
        {
          if (Volatile.Read(ref completed) == 1)
          {
            lock (result.Notes)
            {
              result.Notes.Add("after the run the ETS dispatcher raised " + ex.GetType().Name);
            }
          }
          else
          {
            hostFailure = ex;
          }
        }
      });
      thread.IsBackground = true;
      thread.Name = "ets-sign dispatcher";
      thread.SetApartmentState(ApartmentState.STA);
      thread.Start();

      if (!thread.Join(TimeSpan.FromMinutes(30)))
      {
        return new ExportResult
        {
          Success = false,
          Message = "ETS did not finish within 30 minutes (possible deadlock inside ETS); nothing was written",
        };
      }
      if (hostFailure != null)
      {
        RecordHostFailure(result, hostFailure, secrets, progress);
      }
      result.Secrets = secrets.Snapshot();
      return result;
    }

    private static async void Close(ExportSession session, Dispatcher dispatcher, Action completed, ExportResult result)
    {
      try
      {
        await session.FinishAsync();
      }
      catch (Exception ex)
      {
        session.Log("closing failed: " + session.Scrub(ex.ToString()));
        result.Success = false;
        result.ExitCode = 1;
        result.Message = "Closing and saving the MyKNX session failed (" + ex.GetType().Name
          + "); nothing was written. " + ExportSession.CloudRecovery;
      }
      finally
      {
        completed();
        dispatcher.BeginInvokeShutdown(DispatcherPriority.Background);
      }
    }

    private static void RecordHostFailure(ExportResult result, Exception exception, SecretScanner secrets, Progress progress)
    {
      progress.Log("unexpected failure: " + Text.Scrub(secrets, exception.ToString()));
      result.Success = false;
      if (string.IsNullOrEmpty(result.Message))
      {
        result.Message = Text.OneLine(secrets.Redact(exception.Message));
      }
    }
  }

  internal sealed class FailureException : Exception
  {
    public int ExitCode { get; }

    public FailureException(string message, int exitCode = 1) : base(message)
    {
      ExitCode = exitCode;
    }
  }

  internal sealed class EtsInvocationException : Exception
  {
    public EtsInvocationException(Exception inner) : base(inner.Message, inner)
    {
    }
  }

  internal sealed class ExportSession
  {
    private enum PasswordShape { KeyProvider, String }

    private static readonly string[] EtsAssemblies =
    {
      "Knx.Ets.HawkNET", "Knx.Ets.Sdk", "Knx.Ets.ObjectModel", "Knx.Ets.Xml.ObjectModel",
      "Knx.Ets.ViewModel", "Knx.Ets.ObjectModelWindowsBase", "Knx.Ets.Common", "Knx.Ets.MyKnx", "Autofac", "ETS6N", "log4net",
    };

    // Loggers whose debug output shows the sign-in and licence steps.
    private static readonly string[] LicenceLoggers =
    {
      "Knx.Ets.ViewModel.Licensing", "Knx.Ets.ViewModel.Dialogs.PreNotification", "Knx.Ets.ViewModel.Interfaces",
      "Knx.Ets.MyKnx", "Knx.Ets.Common.Licensing",
    };

    private readonly ExportRequest _request;
    private readonly ExportResult _result;
    private readonly Dispatcher _dispatcher;
    private readonly Application _application;
    private readonly Progress _progress;
    private readonly SecretScanner _secrets;
    private readonly string _etsDirectory;
    private readonly string _workDirectory;
    private readonly string _storeDirectory;
    private readonly string _inputFull;

    private readonly Dictionary<string, Assembly> _assemblies = new Dictionary<string, Assembly>(StringComparer.Ordinal);
    private readonly List<IDisposable> _disposables = new List<IDisposable>();

    private ContainerBridge _autofac;
    private object _container;
    private Task _licensingTask;
    private bool _identityLoaded;
    private readonly LicenceStatus _licenceStatus = new LicenceStatus();
    private readonly SecretScanner _diagnosticSecrets = new SecretScanner(new[] { Environment.UserName, Environment.MachineName });
    private string _sessionFile;
    private object _etsLog;
    private object _etsLogRoot;
    private readonly List<KeyValuePair<object, object>> _etsLogLevels = new List<KeyValuePair<object, object>>();
    private CancellationTokenSource _licensingCancellation;
    private object _root;
    private bool _isolatedRootCreated;
    private object _project;
    private object _importSource;
    private object _inputInstallation;
    private object _accessKey;
    private object _keyProviders;
    private PasswordShape _passwordShape;
    private Type _keyType;
    private Type _accessType;
    private Type _providersType;
    private Type _licenceType;
    private MethodInfo _importMethod;
    private MethodInfo _exportMethod;
    private object _licence;
    private bool _inputProtected;
    private ArchiveShape _shape;
    private string _previousDirectory;
    private Assembly _signing;
    private IDisposable _extractionFolder;
    private string _extractionRoot;

    public ExportSession(ExportRequest request, ExportResult result, Dispatcher dispatcher,
      Application application, Progress progress, SecretScanner secrets)
    {
      _request = request;
      _result = result;
      _dispatcher = dispatcher;
      _application = application;
      _progress = progress;
      _secrets = secrets;
      _etsDirectory = Path.GetFullPath(request.EtsDirectory).TrimEnd(Path.DirectorySeparatorChar);
      _workDirectory = Path.GetFullPath(request.WorkDirectory).TrimEnd(Path.DirectorySeparatorChar);
      _storeDirectory = Path.Combine(_workDirectory, "ProjectStore");
      _inputFull = Path.GetFullPath(request.InputPath);
    }

    private Assembly A(string key)
    {
      return _assemblies[key];
    }

    internal void Log(string message)
    {
      _progress.Log(Scrub(message));
    }

    public bool RunStartupPhase()
    {
      try
      {
        _progress.Report("loading");
        LoadAssemblies();
        Program.EnsureEtsClosed();
        BuildContainer();
        StartupServices();
        CreateRoot();
        return true;
      }
      catch (Exception ex)
      {
        RecordFailure(ex);
        return false;
      }
    }

    public void RunWorkPhase()
    {
      try
      {
        try
        {
          DiscoverProjectApi();
          _progress.Report("licence");
          StartEtsLog();
          try
          {
            RestoreSavedSession();
            ReadLicence();
          }
          finally
          {
            FlushEtsLog();
          }

          if (_request.KeepInEts)
          {
            ReadProjectStore();
          }

          _progress.Report("importing");
          InspectArchive();
          if (_inputProtected)
          {
            UnlockProtectedProject();
          }
          CountInputElements();
          ImportProject();

          _progress.Report("licence");
          ReadLicence();

          _progress.Report(_request.KeepInEts ? "saving" : "exporting");
          ExportProject();

          if (!_request.KeepInEts)
          {
            _progress.Report("verifying");
            VerifyOutput();
          }

          _result.Success = true;
        }
        finally
        {
          ReleasePassword();
        }
      }
      catch (Exception ex)
      {
        RecordFailure(ex);
      }
    }

    public async Task FinishAsync()
    {
      try
      {
        if (_licensingTask != null && !_licensingTask.IsCompleted)
        {
          Log("cancelling the licence task that is still running");
          _licensingCancellation.Cancel();
          try { await _licensingTask; }
          catch (Exception ex) { Log("the cancelled licence task ended with " + ex.GetType().Name); }
        }
        Cleanup();
      }
      finally
      {
        try
        {
          if (_container != null)
          {
            var container = _container;
            _container = null;
            await Task.Run(async () =>
            {
              var asyncDisposable = container.GetType().GetInterfaces()
                .FirstOrDefault(t => t.FullName == "System.IAsyncDisposable");
              if (asyncDisposable != null)
              {
                var valueTask = Reflect.Call(Reflect.Method(asyncDisposable, "DisposeAsync", false), container);
                await (Task)Reflect.Call(Reflect.Method(valueTask.GetType(), "AsTask", false), valueTask);
              }
              else
              {
                ((IDisposable)container).Dispose();
              }
            });
          }
        }
        finally
        {
          FlushEtsLog();
          StopEtsLog();
          LogSessionFile("after the run");
          _licensingCancellation?.Dispose();
          ReleasePassword();
          DeleteExtractionFolder();
          if (_previousDirectory != null)
          {
            try { Directory.SetCurrentDirectory(_previousDirectory); }
            catch (Exception) { }
          }
        }
      }
    }

    private void RecordFailure(Exception ex)
    {
      // An expected failure is reported as the error already; anything else with its stack.
      if (!(ex is FailureException) && !(ex.InnerException is FailureException))
      {
        Log("failed: " + Scrub(ex.ToString()));
      }
      _result.Success = false;
      if (ex is FailureException failure)
      {
        _result.Message = Text.OneLine(Scrub(failure.Message));
        _result.ExitCode = failure.ExitCode;
      }
      else
      {
        var message = string.IsNullOrEmpty(ex.Message) ? ex.GetType().Name : ex.Message;
        _result.Message = Text.OneLine(Scrub(message));
        _result.ExitCode = 1;
      }
    }

    private void LoadAssemblies()
    {
      foreach (var name in EtsAssemblies)
      {
        var path = Path.Combine(_etsDirectory, name == "ETS6N" ? "ETS6N.exe" : name + ".dll");
        if (!File.Exists(path))
        {
          throw new FailureException("required ETS file '" + path + "' does not exist", 3);
        }
        var assembly = Assembly.Load(AssemblyName.GetAssemblyName(path));
        if (!IsInEtsDirectory(assembly.Location))
        {
          throw new FailureException(name + " was loaded from outside the ETS directory");
        }
        _assemblies[name] = assembly;
      }
      Log("ETS assemblies: " + string.Join(", ", _assemblies.Select(a => a.Key + " " + a.Value.GetName().Version)));
      foreach (var name in new[] { "ETS6N", "Knx.Ets.ViewModel", "Knx.Ets.Common" })
      {
        try
        {
          var digest = Digest.OfFile(A(name).Location);
          Log("assembly fingerprint: " + name + ", SHA256 "
            + string.Join(" ", Enumerable.Range(0, digest.Length / 8).Select(i => digest.Substring(i * 8, 8))));
        }
        catch (Exception ex) { Log("assembly fingerprint: " + name + " unavailable (" + ex.GetType().Name + ")"); }
      }
      _previousDirectory = Directory.GetCurrentDirectory();
      Directory.SetCurrentDirectory(_etsDirectory);
    }

    private void BuildContainer()
    {
      var ets6n = A("ETS6N");
      var viewModel = A("Knx.Ets.ViewModel");
      var objectModel = A("Knx.Ets.ObjectModel");
      _autofac = new ContainerBridge();

      var watcher = Reflect.New(Reflect.Ctor(Reflect.Type(ets6n, "ETS.SingleInstanceApplication.SingleInstanceApplicationWatcher")));
      var dispatcherService = Reflect.New(
        Reflect.Ctor(Reflect.Type(viewModel, "Knx.Ets.ViewModel.WpfDispatcherService"), "System.Windows.Threading.Dispatcher"),
        _dispatcher);
      var currentApplication = Reflect.New(
        Reflect.Ctor(Reflect.Type(viewModel, "Knx.Ets.ViewModel.WindowsCurrentApplication"), "System.Windows.Application"),
        _application);

      var rootType = Reflect.Type(objectModel, "Knx.Ets.ObjectModel.Root");
      var rootInterface = Reflect.Type(objectModel, "Knx.Ets.ObjectModel.IRoot");
      var registration = _autofac.RegistrationAction(rootType, new[] { rootType, rootInterface }, CreateIsolatedRoot);

      var build = Reflect.Method(Reflect.Type(ets6n, "ETS.Startup"), "Build", true,
        "*", "*", "*", "System.Action<Autofac.ContainerBuilder>");
      _container = Reflect.Call(build, null, watcher, dispatcherService, currentApplication, registration)
        ?? throw new FailureException("ETS.Startup.Build returned null");
    }

    private object CreateIsolatedRoot(object context)
    {
      Directory.CreateDirectory(_storeDirectory);
      var dataStore = _autofac.ResolveWith(context, Reflect.Type("Knx.Ets.ObjectModel.IDataStore"), typeof(string), _storeDirectory);
      var factory = _autofac.Resolve(context, Reflect.Type("Knx.Ets.ObjectModel.IFactory"));
      var dispatcher = _autofac.Resolve(context, Reflect.Type("Knx.Ets.Common.Wpf.Contracts.IDispatcher"));

      var usageDirectory = Path.Combine(_workDirectory, "Usage");
      Directory.CreateDirectory(usageDirectory);
      var guidWriter = _autofac.Resolve(context, Reflect.Type("Knx.Ets.ObjectModel.FileSystemStore.IInstallationGuidWriter"));
      var usage = Reflect.New(
        Reflect.Ctor(Reflect.Type("Knx.Ets.ObjectModel.Usages.UsageDataStore"),
          "System.String", "Knx.Ets.ObjectModel.FileSystemStore.IInstallationGuidWriter"),
        usageDirectory, guidWriter);

      var root = Reflect.New(
        Reflect.Ctor(Reflect.Type("Knx.Ets.ObjectModel.Root"),
          "Knx.Ets.ObjectModel.IDataStore", "Knx.Ets.ObjectModel.IFactory",
          "Knx.Ets.Common.Wpf.Contracts.IDispatcher", "Knx.Ets.ObjectModel.Usages.IUsageDataStore"),
        dataStore, factory, dispatcher, usage);
      _isolatedRootCreated = true;
      return root;
    }

    private void StartupServices()
    {
      LoadIdentity();
      var viewModel = A("Knx.Ets.ViewModel");
      Reflect.New(Reflect.Ctor(Reflect.Type(viewModel, "Knx.Ets.ViewModel.ContainerService"), "Autofac.IComponentContext"), _container);

      var dispatcher = _autofac.Resolve(_container, Reflect.Type("Knx.Ets.Common.Wpf.Contracts.IDispatcher"));
      Reflect.SetStatic(Reflect.Type(A("Knx.Ets.ObjectModelWindowsBase"), "Knx.Ets.ObjectModelWindowsBase.WeakEventListenerProxy"),
        "CurrentDispatcher", dispatcher);

      _autofac.Resolve(_container, Reflect.Type("Knx.Ets.ViewModel.Application.Monitor.GroupValueControl.IDatapointTypeService"));

      try
      {
        var telemetryType = Reflect.Type(viewModel, "Knx.Ets.ViewModel.Metrics.TelemetryConfiguration");
        var telemetry = _autofac.Resolve(_container, telemetryType);
        Reflect.Call(Reflect.Method(telemetryType, "DisableTelemetry", false), telemetry);
      }
      catch (Exception) { }
    }

    // The MyKNX sign-in keeps its renewal token encrypted with this computer's and user's IDs, which
    // the container only loads on request, in the background.
    private void LoadIdentity()
    {
      try
      {
        var providerType = Reflect.Type("Knx.Ets.Telemetry.Abstractions.Services.IGlobalTelemetryProvider");
        var provider = _autofac.Resolve(_container, providerType);
        // On the pool: the loading must not continue on the dispatcher thread this call blocks.
        var loading = Task.Run(async () =>
        {
          await (Task)Reflect.Call(Reflect.Method(providerType, "InitializeAsync", false), provider);
          var tasks = (IEnumerable<Task>)Reflect.Call(Reflect.Method(providerType, "get_LoadInfoTasks", false), provider);
          await Task.WhenAll(tasks.ToArray());
        });
        if (!loading.Wait(TimeSpan.FromSeconds(30)))
        {
          Log("ETS's computer and user IDs did not load within 30 seconds");
          return;
        }
        var machine = Reflect.Call(Reflect.Method(providerType, "get_Machine", false), provider);
        var user = Reflect.Call(Reflect.Method(providerType, "get_User", false), provider);
        var machineLoaded = Reflect.Get(machine, "Id") is Guid machineId && machineId != Guid.Empty;
        var userLoaded = Reflect.Get(user, "Id") is Guid userId && userId != Guid.Empty;
        _identityLoaded = machineLoaded && userLoaded;
        Log("ETS's computer ID " + (machineLoaded ? "loaded" : "missing") + ", user ID " + (userLoaded ? "loaded" : "missing"));
      }
      catch (Exception ex)
      {
        Log("ETS's computer and user IDs could not be loaded: "
          + Scrub((ex is AggregateException aggregate ? aggregate.GetBaseException() : ex).ToString()));
      }
    }

    private void CreateRoot()
    {
      var rootType = Reflect.Type(A("Knx.Ets.ObjectModel"), "Knx.Ets.ObjectModel.Root");
      _root = _autofac.Resolve(_container, rootType);
      if (!_isolatedRootCreated)
      {
        throw new FailureException("the ETS container did not use the isolated root; stopping to protect the user's project store");
      }
      var dataStore = Reflect.Get(_root, "DataStore") ?? throw new FailureException("Root.DataStore is null");
      object pathValue;
      if (!Reflect.TryGet(dataStore, "DataStorePath", out pathValue) || !(pathValue is string storePath))
      {
        throw new FailureException("the ETS root reports no DataStorePath; its isolation cannot be verified, stopping");
      }
      if (!PathEquals(storePath, _storeDirectory))
      {
        throw new FailureException("the ETS root uses the store '" + storePath + "' instead of the isolated one; stopping");
      }
    }

    // The project store the user's settings name, as the user's own root uses it.
    private void ReadProjectStore()
    {
      var settingsType = Reflect.Type(A("Knx.Ets.ViewModel"), "Knx.Ets.ViewModel.Interfaces.IEtsUserSettings");
      var settings = _autofac.Resolve(_container, settingsType);
      var dataStorage = Reflect.Get(settings, "DataStorage") ?? throw new FailureException("the ETS settings name no data storage");
      var store = Reflect.Get(dataStorage, "AbsoluteProjectStoreLocation") as string;
      if (string.IsNullOrEmpty(store))
      {
        throw new FailureException("the ETS settings name no project store");
      }
      _result.ProjectStore = Path.GetFullPath(store);
      Log("ETS project store: " + _result.ProjectStore);
      if (!_request.ReplaceInEts && ProjectStoreCopy.Has(_result.ProjectStore, _request.InputProjectId))
      {
        throw new FailureException(ProjectStoreCopy.Taken(_request.InputProjectId), 2);
      }
      _result.StoreBefore = StoreFingerprint.Of(_result.ProjectStore);
    }

    private void InspectArchive()
    {
      _shape = ArchiveShape.Inspect(_inputFull);
      if (_shape.ProjectCount != 1)
      {
        throw new FailureException("the file contains " + _shape.ProjectCount + " project(s); exactly one is required", 2);
      }
      var store = Reflect.New(
        Reflect.Ctor(Reflect.Type(A("Knx.Ets.ObjectModel"), "Knx.Ets.ObjectModel.ZipContainerStore.ZipContainerDataStore"),
          "System.IO.FileInfo", "System.Func<System.String>"),
        new FileInfo(_inputFull), null);
      if (store is IDisposable disposable)
      {
        _disposables.Add(disposable);
      }
      var protectedProjects = (IEnumerable)(Reflect.Get(store, "PasswordProtectedProjects")
        ?? throw new FailureException("ZipContainerDataStore.PasswordProtectedProjects is null"));
      var count = 0;
      foreach (var item in protectedProjects)
      {
        count++;
      }
      _inputProtected = count > 0;
      _result.OutputProtected = _inputProtected;
      if (!_inputProtected)
      {
        _importSource = store;
      }
      else if (string.IsNullOrEmpty(_request.Password))
      {
        throw new FailureException("the project is password protected; the project password is needed", 5);
      }
    }

    private void DiscoverProjectApi()
    {
      var exporterType = Reflect.Type(A("Knx.Ets.ObjectModel"), "Knx.Ets.ObjectModel.Import.IExporter");
      _exportMethod = Reflect.MethodWithArity(exporterType, "ExportZipped", 8);
      var exportParameters = _exportMethod.GetParameters();
      _licenceType = exportParameters[2].ParameterType;
      if (exportParameters.Skip(2).Count(p => p.ParameterType == _licenceType) != 1)
      {
        throw new FailureException("ExportZipped has ambiguous licence parameters");
      }

      var collectionType = Reflect.Type(A("Knx.Ets.ObjectModel"), "Knx.Ets.ObjectModel.Project.ProjectCollection");
      var dataStoreType = Reflect.Type(A("Knx.Ets.ObjectModel"), "Knx.Ets.ObjectModel.IDataStore");
      var imports = collectionType.GetMethods(BindingFlags.Instance | BindingFlags.Public)
        .Where(m => m.Name == "Import" && !m.IsGenericMethod && m.GetParameters().Length == 12
          && m.GetParameters()[0].ParameterType == dataStoreType).ToArray();
      if (imports.Length != 1)
      {
        throw new FailureException("a unique ProjectCollection.Import(IDataStore, ...) with 12 parameters was not found");
      }
      _importMethod = imports[0];
      var importParameters = _importMethod.GetParameters();
      var passwordType = importParameters[10].ParameterType;
      if (passwordType.IsInterface)
      {
        _passwordShape = PasswordShape.KeyProvider;
        _keyType = exportParameters[3].ParameterType;
        _accessType = passwordType;
        if (!_keyType.IsInterface || !_keyType.IsAssignableFrom(_accessType))
        {
          throw new FailureException("the project import and export key provider interfaces are incompatible");
        }
        _providersType = typeof(IEnumerable<>).MakeGenericType(_keyType);
        if (importParameters.Count(p => p.ParameterType == _accessType) != 1
          || exportParameters.Skip(2).Count(p => p.ParameterType == _keyType) != 1)
        {
          throw new FailureException("the project import or export has ambiguous key provider parameters");
        }
      }
      else if (passwordType == typeof(string))
      {
        _passwordShape = PasswordShape.String;
        if (exportParameters[3].ParameterType != typeof(string)
          || importParameters[10].Name != "password" || exportParameters[3].Name != "password"
          || importParameters.Count(p => p.Name == "password") != 1
          || exportParameters.Count(p => p.Name == "password") != 1)
        {
          throw new FailureException("the project import and export must each have one string parameter named password");
        }
      }
      else
      {
        throw new FailureException("unsupported ProjectCollection.Import password parameter type: " + Reflect.Format(passwordType));
      }
      Log("project API: password as " + (_passwordShape == PasswordShape.KeyProvider ? "key provider" : "string")
        + ", licence type " + Reflect.Format(_licenceType));
    }

    private object CreateExtractionFolder(MethodInfo extract)
    {
      var tempType = extract.GetParameters()[2].ParameterType;
      var tempFolderCtor = Reflect.Ctor(tempType, "System.String", "System.Boolean", "System.String");
      var tempFolderArgs = tempFolderCtor.GetParameters().Select(p => p.HasDefaultValue ? p.DefaultValue : null).ToArray();
      var tempFolder = Reflect.New(tempFolderCtor, tempFolderArgs);
      _extractionFolder = tempFolder as IDisposable;
      _extractionRoot = ((DirectoryInfo)(Reflect.Get(tempFolder, "Root") ?? throw new FailureException("TempFolder.Root is null"))).FullName;
      if (!IsInside(_extractionRoot, _workDirectory))
      {
        throw new FailureException("ETS created its temporary folder outside the isolated work directory; stopping");
      }
      return tempFolder;
    }

    private void UnlockProtectedProject()
    {
      if (_passwordShape == PasswordShape.String)
      {
        var store = Reflect.New(
          Reflect.Ctor(Reflect.Type(A("Knx.Ets.ObjectModel"), "Knx.Ets.ObjectModel.ZipContainerStore.ZipContainerDataStore"),
            "System.IO.FileInfo", "System.Func<System.String>"),
          new FileInfo(_inputFull), (Func<string>)(() => _request.Password));
        if (store is IDisposable disposableStore)
        {
          _disposables.Add(disposableStore);
        }
        var projects = ((IEnumerable)(Reflect.Get(store, "ProjectStores")
          ?? throw new FailureException("ZipContainerDataStore.ProjectStores is null"))).Cast<object>().ToArray();
        foreach (var projectStore in projects.OfType<IDisposable>())
        {
          _disposables.Add(projectStore);
        }
        if (projects.Length != 1)
        {
          throw new FailureException("the protected archive must contain exactly one project store");
        }
        _inputInstallation = Reflect.Get(projects[0], "Installation");
        if (_inputInstallation != null)
        {
          _importSource = store;
          return;
        }
      }
      else
      {
        CreateKeyProviders();
      }

      var conversionType = Reflect.Type(A("Knx.Ets.ViewModel"), "Knx.Ets.ViewModel.Application.Wizards.ImportWizard.IProjectConversionService");
      var conversion = _autofac.Resolve(_container, conversionType);
      var extractMethod = Reflect.MethodWithArity(conversionType, "ExtractProtectedProjectExportToTemporaryDirectory", 3);
      var tempFolder = ExtractProjectArchive(_inputFull, conversion, extractMethod);
      _importSource = Reflect.Call(
        Reflect.MethodWithArity(conversionType, "GetDataStoreForTempDirectory", 1),
        conversion, tempFolder) ?? throw new FailureException("GetDataStoreForTempDirectory returned null");
      if (_importSource is IDisposable disposable)
      {
        _disposables.Add(disposable);
      }
    }

    private void CreateKeyProviders()
    {
      Type[] securityTypes;
      try
      {
        securityTypes = _keyType.Assembly.GetTypes();
      }
      catch (ReflectionTypeLoadException ex)
      {
        securityTypes = ex.Types.Where(t => t != null).ToArray();
      }
      var factories = securityTypes
        .SelectMany(t => t.GetMethods(BindingFlags.Public | BindingFlags.Static | BindingFlags.DeclaredOnly))
        .Where(m => !m.IsGenericMethod && m.ReturnType == _providersType
          && m.GetParameters().Length == 1 && m.GetParameters()[0].ParameterType == typeof(string)).ToArray();
      if (factories.Length != 1)
      {
        throw new FailureException("a unique password key provider factory was not found");
      }
      var typedProviders = (IEnumerable)(Reflect.Call(factories[0], null, _request.Password)
        ?? throw new FailureException("the password key provider factory returned null"));
      _keyProviders = typedProviders;
      _secrets.AddRange(typedProviders.Cast<object>().Select(KeyOf));
      try
      {
        _accessKey = typedProviders.Cast<object>().Single(_accessType.IsInstanceOfType);
      }
      catch (InvalidOperationException)
      {
        throw new FailureException("the password key provider factory did not return exactly one access key provider");
      }
    }

    private void CountInputElements()
    {
      Stream stream = null;
      ZipArchive archive = null;
      try
      {
        if (_inputInstallation != null)
        {
          var streamStore = Reflect.Type(A("Knx.Ets.ObjectModel"), "Knx.Ets.ObjectModel.IStreamStore");
          stream = (Stream)(Reflect.Call(Reflect.Method(streamStore, "AsStream", false, "System.Boolean"),
            _inputInstallation, true) ?? throw new FailureException("the input installation returned no stream"));
        }
        else if (_extractionRoot != null && _shape.IsProtected)
        {
          var path = Path.Combine(_extractionRoot, _shape.ProtectedProjectIds[0], "0.xml");
          if (File.Exists(path))
          {
            stream = File.OpenRead(path);
          }
        }
        else
        {
          archive = ZipFile.OpenRead(_inputFull);
          var entry = archive.Entries
            .Where(e => e.FullName.Replace('\\', '/').EndsWith("/0.xml", StringComparison.OrdinalIgnoreCase)
              && e.FullName.StartsWith("P-", StringComparison.OrdinalIgnoreCase))
            .OrderBy(e => e.FullName, StringComparer.Ordinal)
            .FirstOrDefault();
          if (entry != null)
          {
            stream = entry.Open();
          }
        }
        if (stream == null)
        {
          return;
        }
        int devices, groups;
        CountElements(stream, out devices, out groups);
        _result.InputDevices = devices;
        _result.InputGroupAddresses = groups;
        Log("input file: " + devices + " devices, " + groups + " group addresses");
      }
      catch (Exception ex)
      {
        Log("the devices of the input file could not be counted: " + ex.GetType().Name + ": " + Scrub(ex.Message));
        _result.InputDevices = -1;
      }
      finally
      {
        stream?.Dispose();
        archive?.Dispose();
      }
    }

    private static void CountElements(Stream stream, out int devices, out int groups)
    {
      devices = 0;
      groups = 0;
      var settings = new XmlReaderSettings { DtdProcessing = DtdProcessing.Prohibit };
      using (var reader = XmlReader.Create(stream, settings))
      {
        while (reader.Read())
        {
          if (reader.NodeType != XmlNodeType.Element)
          {
            continue;
          }
          if (reader.LocalName == "DeviceInstance")
          {
            devices++;
          }
          else if (reader.LocalName == "GroupAddress")
          {
            groups++;
          }
        }
      }
    }

    private void ImportProject()
    {
      var source = _importSource ?? throw new FailureException("no ETS data store to import from");
      var projects = Reflect.Get(_root, "Projects") ?? throw new FailureException("Root.Projects is null");
      var parameters = _importMethod.GetParameters();
      var arguments = new object[parameters.Length];
      var boundPassword = false;
      for (var i = 0; i < parameters.Length; i++)
      {
        var type = parameters[i].ParameterType;
        if (i == 0)
        {
          arguments[i] = source;
        }
        else if (type == typeof(DateTime))
        {
          arguments[i] = File.GetLastWriteTimeUtc(_inputFull);
        }
        else if (typeof(Delegate).IsAssignableFrom(type))
        {
          arguments[i] = ImportCallback(parameters[i]);
        }
        else if (_passwordShape == PasswordShape.KeyProvider && type == _accessType)
        {
          arguments[i] = _accessKey;
          boundPassword = _accessKey != null;
        }
        else if (_passwordShape == PasswordShape.String && parameters[i].Name == "password")
        {
          arguments[i] = _request.Password;
          boundPassword = !string.IsNullOrEmpty(_request.Password);
        }
        else
        {
          arguments[i] = null;
        }
      }
      if (_inputProtected && !boundPassword)
      {
        throw new FailureException(_passwordShape == PasswordShape.KeyProvider
          ? "ProjectCollection.Import has no access key provider bound for the protected project"
          : "ProjectCollection.Import has no password bound for the protected project");
      }

      var imported = new List<object>();
      foreach (var item in (IEnumerable)(Reflect.Call(_importMethod, projects, arguments)
        ?? throw new FailureException("ProjectCollection.Import returned null")))
      {
        imported.Add(item);
      }
      if (imported.Count != 1)
      {
        throw new FailureException("ETS imported " + imported.Count + " projects from the file; exactly one is required");
      }
      _project = imported[0];
      Log("ETS imported the project");
      DeleteExtractionFolder();
    }

    private Delegate ImportCallback(ParameterInfo parameter)
    {
      var type = parameter.ParameterType;
      var invoke = type.GetMethod("Invoke");
      var name = parameter.Name ?? "callback";
      if (name == "progressCallback")
      {
        return Reflect.ConstantDelegate(type, null);
      }
      if (invoke.ReturnType == typeof(bool) && invoke.GetParameters().Length == 1
        && Reflect.Format(invoke.GetParameters()[0].ParameterType) == "Knx.Ets.ObjectModel.IProjectStore")
      {
        return Reflect.ConstantDelegate(type, true);
      }
      var result = invoke.ReturnType == typeof(bool) ? (object)false : null;
      return Reflect.ConstantDelegate(type, result);
    }

    internal const string CloudRecovery = "Start ETS, sign in to MyKNX, close ETS, then try again. "
      + "If the cloud licence is already locked, sign in at my.knx.org, open Account > Products > Cloud License, "
      + "deactivate the active session, then press Refresh in ETS's licence screen.";

    private bool HasSavedSession()
    {
      // Without a working read-only probe the cloud restore is skipped, so MyKNX is never contacted
      // and a licensed dongle can still be used.
      try
      {
        return ReadSavedSession();
      }
      catch (Exception ex)
      {
        Log("reading the saved MyKNX session failed: " + Scrub(ex.ToString()));
        _result.Notes.Add("The saved MyKNX session could not be read with this ETS version ("
          + (ex is FailureException ? _secrets.Redact(ex.Message) : ex.GetType().Name)
          + "); only a dongle licence can be used.");
        return false;
      }
    }

    private bool ReadSavedSession()
    {
      var optionsType = Reflect.Type("Knx.Ets.MyKnx.Session.IMyKnxSessionStorageOptions");
      var readerType = Reflect.Type("Knx.Ets.MyKnx.Session.MyKnxUserSessionSelfHydratingCacheDecorator");
      var constructor = Reflect.Ctor(readerType, "*", optionsType.FullName);
      var cacheType = constructor.GetParameters()[0].ParameterType;
      var memory = Reflect.New(Reflect.Ctor(Reflect.MemoryCacheType(cacheType)));
      var options = _autofac.Resolve(_container, optionsType);
      var fileOf = options.GetType().GetMethod("GetFileInfo", Type.EmptyTypes);
      if (fileOf != null && fileOf.Invoke(options, null) is FileInfo file)
      {
        _sessionFile = file.FullName;
        LogSessionFile("before the run");
      }
      // Hydrate only memory here; the shared cache would also schedule a file write.
      using (var reader = (IDisposable)Reflect.New(constructor, memory, options))
      {
        var saved = Reflect.Call(Reflect.Method(cacheType, "Get", false), reader);
        if (!(Reflect.Get(saved, "IsSuccess") is bool success && success))
        {
          Log("no saved MyKNX session (" + ErrorsOf(saved) + ")");
          return false;
        }
        var value = Reflect.Get(saved, "Value");
        var hasId = value != null && !string.IsNullOrWhiteSpace(Reflect.Get(value, "SessionId") as string);
        var hasToken = value != null && Reflect.Get(value, "NextOneTimeToken") is byte[] token && token.Length > 0;
        Log("saved MyKNX session: session id " + (hasId ? "present" : "missing")
          + ", one-time token " + (hasToken ? "present" : "missing"));
        return hasId && hasToken;
      }
    }

    private void StartDongleWait()
    {
      var managerType = Reflect.Type(A("Knx.Ets.ViewModel"), "Knx.Ets.ViewModel.Interfaces.ILicenseAndAppManager");
      var manager = _autofac.Resolve(_container, managerType);
      _licensingTask = (Task)Reflect.Call(Reflect.Method(managerType, "WaitForDongleManagerAsync", false,
        "System.Threading.CancellationToken"), manager, _licensingCancellation.Token);
    }

    private void RestoreSavedSession()
    {
      _licensingCancellation = new CancellationTokenSource(TimeSpan.FromSeconds(60));
      var restored = false;
      try
      {
        Program.EnsureEtsClosed();
        OnDispatcher(() =>
        {
          if (!_request.CloudRestore)
          {
            _result.Notes.Add("Using the MyKNX cloud licence here needs ETS 6.4. Update ETS or use 'Sign with MyKNX Login'; "
              + "only a dongle licence can be used.");
            StartDongleWait();
            return;
          }
          if (!HasSavedSession())
          {
            StartDongleWait();
            return;
          }

          var contextType = Reflect.Type("Knx.Ets.ViewModel.Licensing.WorkflowContext");
          var infoType = Reflect.Type("Knx.Ets.ViewModel.Licensing.LicensingWorkflowInfo");
          var categoryType = Reflect.Type("Knx.Ets.MyKnx.Licensing.MyKnxProductTypeCategory");
          var workflowType = Reflect.Type("Knx.Ets.ViewModel.Interfaces.ILicenseWorkflowManager");
          var factoryType = typeof(Func<,,>).MakeGenericType(contextType, infoType, workflowType);
          var factory = _autofac.Resolve(_container, factoryType);
          var info = Reflect.New(Reflect.Ctor(infoType, categoryType.FullName,
            "Knx.Ets.ViewModel.Application.Workspace.TreeView.IDongleViewModel", "System.Boolean"),
            Enum.Parse(categoryType, "Ets"), null, false);
          var workflow = Reflect.Call(Reflect.Method(factoryType, "Invoke", false, contextType.FullName, infoType.FullName),
            factory, Enum.Parse(contextType, "PreNotification"), info);
          _licensingTask = (Task)Reflect.Call(Reflect.Method(workflowType, "IsWorkflowRequiredAsync", false,
            "System.Threading.CancellationToken"), workflow, _licensingCancellation.Token);
          restored = true;
        });
        _licensingTask.Wait(_licensingCancellation.Token);
        if (restored)
        {
          var result = Reflect.Get(_licensingTask, "Result");
          OnDispatcher(StartDongleWait);
          _licensingTask.Wait(_licensingCancellation.Token);
          ReportRestore(result);
        }
        _licensingCancellation.CancelAfter(Timeout.Infinite);
        Program.EnsureEtsClosed();
      }
      catch (OperationCanceledException)
      {
        throw new FailureException("Restoring the licence timed out. Waiting for session cleanup before closing. " + CloudRecovery);
      }
      catch (FailureException) { throw; }
      catch (EtsInvocationException ex) when (ex.InnerException is FailureException)
      {
        ExceptionDispatchInfo.Capture(ex.InnerException).Throw();
        throw;
      }
      catch (Exception ex)
      {
        var failure = ex is AggregateException aggregate ? aggregate.GetBaseException() : ex;
        throw new FailureException("The startup licensing check failed: " + failure.GetType().Name + ": "
          + Scrub(failure.Message) + ". " + CloudRecovery);
      }
    }

    private void LogSessionFile(string when)
    {
      if (_sessionFile == null)
      {
        return;
      }
      try
      {
        var file = new FileInfo(_sessionFile);
        Log("saved MyKNX session file " + when + ": " + file.FullName + (file.Exists
          ? ", " + file.Length + " bytes, written " + file.LastWriteTimeUtc.ToString("o", CultureInfo.InvariantCulture)
          : " (missing)"));
      }
      catch (Exception ex)
      {
        Log("saved MyKNX session file " + when + ": " + ex.GetType().Name);
      }
    }

    private void LogDongles(Type managerType, object manager)
    {
      try
      {
        var dongles = Reflect.Call(Reflect.Method(managerType, "get_Dongles", false), manager) as IEnumerable;
        var scanComplete = Reflect.Call(Reflect.Method(managerType, "get_DongleScanComplete", false), manager);
        var count = 0;
        foreach (var viewModel in dongles ?? new object[0])
        {
          count++;
          var dongle = Reflect.Get(viewModel, "Dongle");
          if (dongle == null)
          {
            Log("dongle " + count + ": no details");
            continue;
          }
          var status = Reflect.Get(dongle, "Status");
          var cloud = Convert.ToString(Reflect.Get(dongle, "Type"), CultureInfo.InvariantCulture) == "SoftwareDongle";
          _licenceStatus.CloudDongle |= cloud;
          var licences = new List<string>();
          foreach (var licence in Reflect.Get(dongle, "Licenses") as IEnumerable ?? new object[0])
          {
            RememberDiagnosticIdentity(licence);
            if (licences.Count == 30)
            {
              licences.Add("...");
              break;
            }
            licences.Add((Reflect.Get(licence, "PackageName") as string ?? "?")
              + (Reflect.Get(licence, "IsExpired") is bool expired && expired ? " (expired)" : "")
              + (Reflect.Get(licence, "IsPackageMissing") is bool missing && missing ? " (package missing)" : ""));
          }
          Log("dongle " + count + ": " + Reflect.Get(dongle, "HardwareType") + " " + Reflect.Get(dongle, "ModuleType")
            + ", status " + (status == null ? "none" : IsFailed(status) ? "failed (" + ErrorsOf(status) + ")" : "ok")
            + (Reflect.Get(dongle, "IsLocked") is bool locked && locked ? ", locked" : "")
            + (Reflect.Get(dongle, "IsUpdateRequired") is bool update && update ? ", update required" : "")
            + (Reflect.Get(dongle, "IsOutdated") is bool outdated && outdated ? ", outdated" : "")
            + ", licences: " + (licences.Count == 0 ? "none" : string.Join(", ", licences)));
          var visible = (Reflect.Get(viewModel, "Licenses") as IEnumerable ?? new object[0]).Cast<object>().ToArray();
          Log("dongle " + count + ": " + (cloud ? "cloud" : "hardware")
            + ", export selector sees " + visible.Length + " licences");
          for (var i = 0; i < visible.Length && i < 30; i++)
          {
            LogLicence("dongle " + count + " export licence " + (i + 1), Reflect.Get(visible[i], "License"));
          }
        }
        Log(count + " dongles, scan " + (scanComplete is bool complete && complete ? "complete" : "not complete"));
      }
      catch (Exception ex)
      {
        Log("the dongles could not be listed: " + ex.GetType().Name + ": " + Scrub(ex.Message));
      }
    }

    private void RememberDiagnosticIdentity(object value)
    {
      if (value == null) return;
      foreach (var name in new[] { "Name", "Customer", "Number", "DongleID", "Id", "ID", "Label" })
      {
        try
        {
          if (Reflect.TryGet(value, name, out var text) && text is string identity && identity.Length != 0)
          {
            _diagnosticSecrets.AddRange(new[] { identity });
          }
        }
        catch (Exception) { }
      }
    }

    private void LogLicence(string label, object licence)
    {
      if (licence == null)
      {
        Log(label + ": none");
        return;
      }
      try
      {
        RememberDiagnosticIdentity(licence);
        Log(label + ": " + Reflect.Get(licence, "PackageName")
          + ", expired " + Reflect.Get(licence, "IsExpired")
          + ", package missing " + Reflect.Get(licence, "IsPackageMissing")
          + ", features " + Count(Reflect.Get(licence, "Features")));
      }
      catch (Exception ex)
      {
        Log(label + ": details unavailable (" + ex.GetType().Name + ")");
      }
    }

    private void LogLicenceManager(Type managerType, object manager)
    {
      try
      {
        Log("licence manager: " + manager.GetType().FullName
          + ", current " + Reflect.Call(Reflect.Method(managerType, "get_CurrentLicense", false), manager)
          + ", devices per project " + Reflect.Get(manager, "LicensedDevicesPerProject")
          + ", without a licence " + Reflect.Get(manager, "MaxDevicesWithoutLicense"));
        LogLicence("primary licence", Reflect.Call(Reflect.Method(managerType, "get_PrimaryLicense", false), manager));
        var rawType = Reflect.Type("Knx.Ets.Common.Licensing.DongleManager");
        var raw = _autofac.Resolve(_container, rawType);
        var rawDongles = ((IEnumerable)Reflect.Get(raw, "Dongles")).Cast<object>().ToArray();
        Log("raw licence manager: " + rawDongles.Length + " dongles, "
          + rawDongles.Sum(d => Count(Reflect.Get(d, "Licenses"))) + " licences");
        var featureType = Reflect.Type("Knx.Ets.ViewModel.Licensing.LicenseFeatures");
        foreach (var name in new[] { "EtsSix", "DevicesPerProject" })
        {
          var feature = Enum.Parse(featureType, name);
          Log("licence feature " + name + ": licensed "
            + Reflect.Call(Reflect.Method(managerType, "IsFeatureLicensed", false, featureType.FullName), manager, feature)
            + ", value " + Reflect.Call(Reflect.Method(managerType, "GetFeatureValue", false, featureType.FullName), manager, feature));
        }
      }
      catch (Exception ex)
      {
        Log("licence manager details could not be read: " + ex.GetType().Name + ": " + Scrub(ex.Message));
      }
    }

    private void StartEtsLog()
    {
      try
      {
        var log4net = A("log4net");
        var repository = Reflect.Call(Reflect.Method(log4net.GetType("log4net.LogManager", true), "GetRepository", true,
          "System.Reflection.Assembly"), null, A("Knx.Ets.ViewModel"));
        var levelType = log4net.GetType("log4net.Core.Level", true);
        var debug = levelType.GetField("Debug", BindingFlags.Public | BindingFlags.Static).GetValue(null);
        var appender = Activator.CreateInstance(log4net.GetType("log4net.Appender.MemoryAppender", true));
        appender.GetType().GetProperty("Fix").SetValue(appender, Enum.Parse(log4net.GetType("log4net.Core.FixFlags", true), "Partial"));
        Reflect.Call(Reflect.Method(appender.GetType(), "ActivateOptions", false), appender);
        var root = Reflect.Get(repository, "Root");
        Reflect.Call(Reflect.Method(root.GetType(), "AddAppender", false, "log4net.Appender.IAppender"), root, appender);
        _etsLog = appender;
        _etsLogRoot = root;
        foreach (var name in LicenceLoggers)
        {
          var logger = Reflect.Call(Reflect.Method(repository.GetType(), "GetLogger", false, "System.String"), repository, name);
          var level = logger.GetType().GetProperty("Level");
          _etsLogLevels.Add(new KeyValuePair<object, object>(logger, level.GetValue(logger)));
          level.SetValue(logger, debug);
        }
      }
      catch (Exception ex)
      {
        Log("ETS's log cannot be read: " + ex.GetType().Name + ": " + ex.Message);
      }
    }

    private void FlushEtsLog()
    {
      if (_etsLog == null)
      {
        return;
      }
      try
      {
        var events = (Array)Reflect.Call(Reflect.Method(_etsLog.GetType(), "GetEvents", false), _etsLog);
        Reflect.Call(Reflect.Method(_etsLog.GetType(), "Clear", false), _etsLog);
        var shown = 0;
        foreach (var item in events)
        {
          var level = Reflect.Get(item, "Level");
          var logger = Reflect.Get(item, "LoggerName") as string ?? "";
          var warning = Convert.ToInt32(Reflect.Get(level, "Value"), CultureInfo.InvariantCulture) >= 60000;
          if (!warning && !LicenceLoggers.Any(prefix => logger.StartsWith(prefix, StringComparison.Ordinal)))
          {
            continue;
          }
          if (++shown > 400)
          {
            continue;
          }
          var exception = Reflect.Call(Reflect.Method(item.GetType(), "GetExceptionString", false), item) as string;
          Log("ETS " + level + " " + logger.Substring(logger.LastIndexOf('.') + 1) + ": "
            + Scrub(Reflect.Get(item, "RenderedMessage") as string) + (string.IsNullOrEmpty(exception) ? "" : " | " + Scrub(exception)));
        }
        if (shown > 400)
        {
          Log("ETS log: " + (shown - 400) + " more lines not shown");
        }
      }
      catch (Exception ex)
      {
        Log("ETS's log could not be read: " + ex.GetType().Name + ": " + ex.Message);
      }
    }

    private void StopEtsLog()
    {
      if (_etsLog == null)
      {
        return;
      }
      try
      {
        foreach (var pair in _etsLogLevels)
        {
          pair.Key.GetType().GetProperty("Level").SetValue(pair.Key, pair.Value);
        }
        Reflect.Call(Reflect.Method(_etsLogRoot.GetType(), "RemoveAppender", false, "log4net.Appender.IAppender"), _etsLogRoot, _etsLog);
      }
      catch (Exception) { }
      _etsLog = null;
    }

    internal string Scrub(string text)
    {
      return Text.Scrub(_diagnosticSecrets, Text.Scrub(_secrets, text));
    }

    private void ReportRestore(object result)
    {
      if (IsFailed(result))
      {
        var errors = ErrorsOf(result);
        _licenceStatus.StartupFailure = errors;
        Log("restoring the saved MyKNX session failed: " + errors);
        _result.Notes.Add("ETS could not restore the saved MyKNX session (" + errors + "); only a dongle licence can be used.");
        return;
      }
      var required = Reflect.Get(result, "Value") is bool value && value;
      _licenceStatus.WorkflowRequired = required;
      Log("licence workflow check returned " + (required ? "true" : "false")
        + (Reflect.Get(result, "Reasons") is IEnumerable reasons && ErrorList(reasons, 0) is string list && list.Length != 0
          ? " with " + list : " without reasons"));
      try
      {
        var viewModel = A("Knx.Ets.ViewModel");
        var sessionType = Reflect.Type(viewModel, "Knx.Ets.ViewModel.Dialogs.PreNotification.Login.IUserSessionService");
        var managerType = Reflect.Type(viewModel, "Knx.Ets.ViewModel.Interfaces.ILicenseAndAppManager");
        var signedIn = false;
        OnDispatcher(() => signedIn = Reflect.Call(Reflect.Method(sessionType, "get_IsLoggedIn", false),
          _autofac.Resolve(_container, sessionType)) is bool loggedIn && loggedIn, DispatcherPriority.Background);
        _licenceStatus.SignedIn = signedIn;
        string user = null;
        OnDispatcher(() =>
        {
          var session = _autofac.Resolve(_container, sessionType);
          var current = Reflect.Call(Reflect.Method(sessionType, "get_CurrentUser", false), session);
          RememberDiagnosticIdentity(current);
          if (current != null && Reflect.TryGet(current, "Company", out var company)) RememberDiagnosticIdentity(company);
          user = (current == null ? "none" : current.GetType().Name) + ", two-factor authentication "
            + (Reflect.Call(Reflect.Method(sessionType, "get_IsTwoFactorAuthenticationActive", false), session) is bool twoFactor && twoFactor
              ? "on" : "off");
        }, DispatcherPriority.Background);
        Log("MyKNX session check: licence workflow " + (required ? "needed" : "not needed")
          + ", signed in " + (signedIn ? "yes" : "no") + ", user " + user);
        if (!signedIn)
        {
          _result.Notes.Add(required
            ? "ETS could not renew the saved MyKNX session without a new sign-in"
              + (_identityLoaded ? "" : " (ETS's computer and user IDs could not be loaded)") + "; only a dongle licence can be used."
            : "ETS did not check the saved MyKNX session (no internet connection, or a dongle needs an update or reports a "
              + "changed clock); only a dongle licence can be used.");
          return;
        }
        string licence = null;
        OnDispatcher(() => licence = Convert.ToString(Reflect.Call(Reflect.Method(managerType, "get_CurrentLicense", false),
          _autofac.Resolve(_container, managerType)), CultureInfo.InvariantCulture), DispatcherPriority.Background);
        Log("ETS licence after the MyKNX sign-in: " + licence);
      }
      catch (Exception ex)
      {
        Log("the MyKNX sign-in state could not be read: " + Scrub(ex.ToString()));
      }
      finally
      {
        FlushEtsLog();
      }
    }

    private void ReadLicence()
    {
      // Process asynchronous collection updates before giving up on the selection.
      var deadline = DateTime.UtcNow + (_licenceStatus.SignedIn ? TimeSpan.FromSeconds(20) : TimeSpan.Zero);
      var attempt = 0;
      while (true)
      {
        Program.EnsureEtsClosed();
        attempt++;
        var last = DateTime.UtcNow >= deadline;
        var found = false;
        // Process queued dongle updates before reading their licences.
        OnDispatcher(() => found = SelectLicence(attempt, last), DispatcherPriority.Background);
        if (found || last)
        {
          return;
        }
        Thread.Sleep(500);
      }
    }

    private bool SelectLicence(int attempt, bool last)
    {
      var viewModel = A("Knx.Ets.ViewModel");
      var managerType = Reflect.Type(viewModel, "Knx.Ets.ViewModel.Interfaces.ILicenseAndAppManager");
      var manager = _autofac.Resolve(_container, managerType);
      var withoutLicence = Convert.ToInt32(Reflect.Get(manager, "MaxDevicesWithoutLicense"), CultureInfo.InvariantCulture);
      var serviceType = Reflect.Type(viewModel, "Knx.Ets.ViewModel.Service.ProjectExportService");
      var select = Reflect.LicenceSelector(serviceType, _licenceType);
      var constructor = Reflect.Ctor(serviceType,
        "Knx.Ets.ViewModel.AuthenticatedProjectInfo", "System.String", "Knx.Ets.ObjectModel.IFactory",
        "Knx.Ets.ViewModel.Service.ITaskbarProgressManager", managerType.FullName,
        "Knx.Ets.ViewModel.IInstallerGuid", "Knx.Ets.ObjectModel.Import.IExporter",
        "Knx.Ets.ViewModel.Service.IProjectService");
      // The selector does not read the project; it can run before import.
      var arguments = constructor.GetParameters().Select((p, index) => index == 0 ? null
        : index == 1 ? Path.Combine(_workDirectory, "out", "export.knxproj")
        : p.ParameterType == managerType ? manager : _autofac.Resolve(_container, p.ParameterType)).ToArray();
      object chosen;
      long best;
      using (var service = (IDisposable)Reflect.New(constructor, arguments))
      {
        var selection = Reflect.Call(select, service);
        chosen = Reflect.Get(selection, "Item1");
        best = Convert.ToInt64(Reflect.Get(selection, "Item2"), CultureInfo.InvariantCulture);
      }
      var found = chosen != null && best > withoutLicence;
      if (attempt == 1 || found || last)
      {
        LogLicenceManager(managerType, manager);
        LogDongles(managerType, manager);
        LogLicence("selected export licence", chosen);
        Log("licence selection: " + (chosen == null ? "none" : Reflect.Get(chosen, "PackageName"))
          + ", " + best + " devices, " + withoutLicence + " without a licence, attempt " + attempt);
      }
      if (!found && !last)
      {
        return false;
      }
      if (!found)
      {
        var reason = _result.Notes.Count > 0 ? string.Join(" ", _result.Notes) + " " : "";
        throw new FailureException(_licenceStatus.FailureMessage() + " " + reason);
      }

      _licence = chosen;
      _result.LicensedDevices = (int)best;
      _result.LicenseName = Reflect.Get(chosen, "PackageName") as string ?? "";
      _result.LicenseNumber = Reflect.Get(chosen, "Number") as string ?? "";
      if (_project != null)
      {
        var perProject = Convert.ToInt32(Reflect.Get(manager, "LicensedDevicesPerProject"), CultureInfo.InvariantCulture);
        var projectDevices = Convert.ToInt32(Reflect.Get(_project, "DeviceCount"), CultureInfo.InvariantCulture);
        if (projectDevices > perProject || projectDevices > best)
        {
          throw new FailureException("The project has " + projectDevices + " devices, but ETS allows "
            + Math.Min(perProject, best) + " devices per export. A licence with more devices per project is needed.");
        }
      }
      return true;
    }

    private void ExportProject()
    {
      var project = _project;
      var protectedFlag = Reflect.Get(project, "IsPasswordProtected") is bool isProtected && isProtected;

      var keyedOpen = project.GetType().GetMethods(BindingFlags.Instance | BindingFlags.Public)
        .Where(m => _passwordShape == PasswordShape.KeyProvider && m.Name == "Open" && !m.IsGenericMethod
          && m.GetParameters().Length == 1 && m.GetParameters()[0].ParameterType == _keyType).ToArray();
      if (keyedOpen.Length > 1)
      {
        throw new FailureException("Project.Open has ambiguous key provider overloads");
      }
      var open = keyedOpen.Length == 1 ? keyedOpen[0] : Reflect.MethodWithArity(project.GetType(), "Open", 0);

      object openKey = null;
      if (protectedFlag && _passwordShape == PasswordShape.KeyProvider)
      {
        if (_accessKey == null)
        {
          throw new FailureException("ETS reports the imported project as password protected, but no project password was given", 5);
        }
        var checkAccess = project.GetType().GetMethods(BindingFlags.Instance | BindingFlags.Public)
          .Where(m => m.Name == "CheckAccess" && !m.IsGenericMethod && m.GetParameters().Select(p => p.ParameterType)
            .SequenceEqual(new[] { _keyType, typeof(bool) })).ToArray();
        if (checkAccess.Length != 1)
        {
          throw new FailureException("a unique Project.CheckAccess(IKeyProvider, bool) was not found");
        }
        var access = Reflect.Call(checkAccess[0], project, _accessKey, true)
          ?? throw new FailureException("Project.CheckAccess returned null");
        if (IsFailed(access))
        {
          throw new FailureException("ETS rejected the project password when opening the project (" + ErrorsOf(access) + ")", 5);
        }
        openKey = Reflect.Get(access, "ValueOrDefault") ?? throw new FailureException("Project.CheckAccess accepted no key");
      }

      Reflect.Call(open, project, keyedOpen.Length == 1 ? new[] { openKey } : new object[0]);
      if (Reflect.Get(project, "IsOpen") is bool opened && !opened)
      {
        throw new FailureException("Project.Open returned but the project is not open");
      }

      var installation = Reflect.Get(project, "DefaultInstallation") ?? throw new FailureException("Project.DefaultInstallation is null");
      _result.Devices = Count(Reflect.Get(installation, "AllDevices") ?? throw new FailureException("Installation.AllDevices is null"));
      _result.GroupAddresses = Count(Reflect.Get(installation, "AllGroupAddresses"));
      Log("opened project: " + _result.Devices + " devices, " + _result.GroupAddresses + " group addresses");

      if (_result.InputDevices >= 0 && _result.InputDevices != _result.Devices)
      {
        throw new FailureException("ETS imported " + _result.Devices + " of the " + _result.InputDevices
          + " devices of the file; the export would be incomplete. Nothing was written");
      }
      CheckTopology(installation);

      var outputPath = Path.Combine(_workDirectory, "out", "export.knxproj");
      Directory.CreateDirectory(Path.GetDirectoryName(outputPath));
      if (File.Exists(outputPath))
      {
        throw new FailureException("the work output file exists already");
      }

      var save = Reflect.Method(project.GetType(), "Save", false, "System.Boolean");
      OnDispatcher(() => Reflect.Call(save, project, true));
      if (_request.KeepInEts)
      {
        _result.ProjectGuid = Convert.ToString(Reflect.Get(project, "ProjectGuid"), CultureInfo.InvariantCulture) ?? "";
        return;
      }

      var exporterType = Reflect.Type(A("Knx.Ets.ObjectModel"), "Knx.Ets.ObjectModel.Import.IExporter");
      var exporter = _autofac.Resolve(_container, exporterType);
      var parameters = _exportMethod.GetParameters();
      var arguments = new object[parameters.Length];
      arguments[0] = project;
      arguments[1] = outputPath;
      object exportPassword = null;
      if (_inputProtected)
      {
        exportPassword = _passwordShape == PasswordShape.KeyProvider ? _accessKey : _request.Password;
        if (exportPassword == null || exportPassword is string password && password.Length == 0)
        {
          throw new FailureException("the input was protected, but its password or access key is no longer available", 5);
        }
      }
      var boundPassword = false;
      for (var i = 2; i < parameters.Length; i++)
      {
        var type = parameters[i].ParameterType;
        if (type == _licenceType)
        {
          arguments[i] = _licence;
        }
        else if (_passwordShape == PasswordShape.KeyProvider && type == _keyType
          || _passwordShape == PasswordShape.String && parameters[i].Name == "password")
        {
          arguments[i] = exportPassword;
          boundPassword = exportPassword != null;
        }
        else
        {
          arguments[i] = null;
        }
      }
      if (_inputProtected && !boundPassword)
      {
        throw new FailureException("ExportZipped has no password or access key bound for the protected project");
      }

      try
      {
        OnDispatcher(() => Reflect.Call(_exportMethod, exporter, arguments));
      }
      catch (EtsInvocationException ex)
      {
        Log("ETS's export failed: " + Scrub(ex.InnerException.ToString()));
        TryDelete(outputPath);
        throw new FailureException("ETS's export failed: " + ex.InnerException.Message);
      }
      Log("ETS wrote the export, licence " + (_licence == null ? "none" : Reflect.Get(_licence, "PackageName") as string ?? "?"));

      if (!File.Exists(outputPath))
      {
        throw new FailureException("ETS's export returned without writing the file");
      }
      _result.OutputProtected = ArchiveShape.Inspect(outputPath).IsProtected;
      if (_result.OutputProtected != _inputProtected)
      {
        throw new FailureException("ETS's export changed the project's password protection; nothing was written");
      }
      _result.OutputSha256 = Digest.OfFile(outputPath);
      ReadCertificate(outputPath);
    }

    private void ReadCertificate(string file)
    {
      using (var archive = ZipFile.OpenRead(file))
      {
        var hasCertificate = archive.Entries.Any(e => e.FullName.IndexOf('/') < 0
          && e.FullName.StartsWith("P-", StringComparison.OrdinalIgnoreCase)
          && e.FullName.EndsWith(".certificate", StringComparison.OrdinalIgnoreCase));
        if (!hasCertificate)
        {
          throw new FailureException("ETS wrote no certificate; nothing was written. Use 'Export Without Certificate' to export without a certificate.");
        }
        _result.Certificate = true;

        var validation = archive.GetEntry(".validation");
        if (validation != null)
        {
          using (var reader = new StreamReader(validation.Open()))
          {
            var text = reader.ReadToEnd();
            _result.Validation = text.IndexOf("certificate.IsValid:True", StringComparison.OrdinalIgnoreCase) >= 0
              && text.IndexOf("validation succeeded:True", StringComparison.OrdinalIgnoreCase) >= 0;
            if (!_result.Validation)
            {
              Log("validation entry: " + (text.Length > 2000 ? text.Substring(0, 2000) + "..." : text));
            }
          }
        }
        Log("certificate written, validation entry " + (validation == null ? "missing" : _result.Validation ? "valid" : "not valid"));
        if (!_result.Validation)
        {
          throw new FailureException("ETS wrote a certificate, but its validation entry does not report it as valid; nothing was written.");
        }
      }
    }

    private void VerifyOutput()
    {
      var file = Path.Combine(_workDirectory, "out", "export.knxproj");
      string directory;
      var states = CheckArchive(file, out directory);
      if (directory == null)
      {
        return;
      }
      if (states.Count == 0)
      {
        throw new FailureException("ETS's export contains no directory to check");
      }
      Log("signatures of the export: " + string.Join(", ", states.Select(s => s.Key + " " + s.Value)));
      var invalid = states.Where(s => s.Value != "SignatureFoundAndValid").Select(s => s.Key + ": " + s.Value).ToArray();
      if (invalid.Length != 0)
      {
        throw new FailureException("ETS's signature check does not accept its own export (" + string.Join(", ", invalid) + "); nothing was written");
      }

      var candidates = Directory.GetDirectories(directory).Select(Path.GetFileName)
        .Where(n => n.StartsWith("P-", StringComparison.OrdinalIgnoreCase)).ToList();
      var projectFolder = candidates.FirstOrDefault();
      if (projectFolder != null)
      {
        var installationFile = Path.Combine(directory, projectFolder, "0.xml");
        if (File.Exists(installationFile))
        {
          using (var stream = File.OpenRead(installationFile))
          {
            int devices, groups;
            CountElements(stream, out devices, out groups);
            if (devices != _result.Devices)
            {
              throw new FailureException("ETS's export contains " + devices + " device(s) instead of the "
                + _result.Devices + " it imported; nothing was written");
            }
          }
        }
      }
      DeleteExtractionFolder();
    }

    private List<KeyValuePair<string, string>> CheckArchive(string file, out string directory)
    {
      var conversionType = Reflect.Type(A("Knx.Ets.ViewModel"), "Knx.Ets.ViewModel.Application.Wizards.ImportWizard.IProjectConversionService");
      var extractMethod = Reflect.MethodWithArity(conversionType, "ExtractProtectedProjectExportToTemporaryDirectory", 3,
        optional: _passwordShape == PasswordShape.String);
      if (extractMethod == null)
      {
        if (!ArchiveShape.Inspect(file).IsProtected)
        {
          directory = Path.Combine(_workDirectory, "verify-" + Guid.NewGuid().ToString("N"));
          _extractionRoot = directory;
          ZipFile.ExtractToDirectory(file, directory);
        }
        else
        {
          directory = null;
          _result.Notes.Add("The string-password API has no archive extractor; the exported archive's signatures could not be re-checked.");
          return new List<KeyValuePair<string, string>>();
        }
      }
      else
      {
        var conversion = _autofac.Resolve(_container, conversionType);
        ExtractProjectArchive(file, conversion, extractMethod);
        directory = _extractionRoot;
      }

      var check = Reflect.Method(Reflect.Type(LoadSigningAssembly(), "Knx.Ets.XmlSigning.XmlSigning"),
        "CheckDirectorySignature", true, "System.String", "System.String[]");
      var states = new List<KeyValuePair<string, string>>();
      foreach (var sub in Directory.GetDirectories(directory).OrderBy(d => d, StringComparer.Ordinal))
      {
        var state = Reflect.Call(check, null, sub, null);
        states.Add(new KeyValuePair<string, string>(Path.GetFileName(sub), state?.ToString() ?? "null"));
      }
      return states;
    }

    private object ExtractProjectArchive(string file, object conversion, MethodInfo extractMethod)
    {
      var parameters = extractMethod.GetParameters();
      var stringPassword = _passwordShape == PasswordShape.String;
      if (parameters[0].ParameterType != typeof(string)
        || parameters[1].ParameterType != (stringPassword ? typeof(string) : _providersType)
        || stringPassword && extractMethod.ReturnType != typeof(bool))
      {
        throw new FailureException("the archive extractor has an incompatible password parameter or result type");
      }
      var tempFolder = CreateExtractionFolder(extractMethod);
      var shape = ArchiveShape.Inspect(file);
      object password = stringPassword ? null : Array.CreateInstance(_keyType, 0);
      if (shape.IsProtected)
      {
        password = stringPassword ? _request.Password : _keyProviders;
        if (password == null || password is string value && value.Length == 0)
        {
          throw new FailureException("the archive to extract is protected, but no password or key providers exist", 5);
        }
      }
      var extract = Reflect.Call(extractMethod, conversion, file, password, tempFolder)
        ?? throw new FailureException("ExtractProtectedProjectExportToTemporaryDirectory returned null");
      if (stringPassword ? !(bool)extract : IsFailed(extract))
      {
        throw new FailureException("ETS's extractor could not read the archive"
          + (stringPassword ? " with the supplied password" : " (" + ErrorsOf(extract) + ")"), shape.IsProtected ? 5 : 1);
      }
      foreach (var id in shape.ProtectedProjectIds.Concat(shape.PlainProjectIds))
      {
        if (!Directory.Exists(Path.Combine(_extractionRoot, id)))
        {
          throw new FailureException("ETS reported success but did not extract the project folder " + id);
        }
      }
      return tempFolder;
    }

    private Assembly LoadSigningAssembly()
    {
      if (_signing != null)
      {
        return _signing;
      }
      var path = Path.Combine(_etsDirectory, "Knx.Ets.XmlSigning.dll");
      if (!File.Exists(path))
      {
        throw new FailureException("required ETS file '" + path + "' does not exist");
      }
      var assembly = Assembly.Load(AssemblyName.GetAssemblyName(path));
      if (!IsInEtsDirectory(assembly.Location))
      {
        throw new FailureException("Knx.Ets.XmlSigning was loaded from outside the ETS directory");
      }
      _signing = assembly;
      return assembly;
    }

    private void CheckTopology(object installation)
    {
      var backbone = Reflect.Get(installation, "BackboneLine");
      if (backbone == null || !HasSegment(backbone))
      {
        throw new FailureException("the project has no backbone (area 0 with main line 0 and a segment); ETS could not open it. Nothing was written");
      }
      foreach (var area in (IEnumerable)(Reflect.Get(installation, "Areas") ?? throw new FailureException("Installation.Areas is null")))
      {
        var mainLine = Reflect.Get(area, "MainLine");
        if (mainLine == null || !HasSegment(mainLine))
        {
          throw new FailureException("area " + Reflect.Get(area, "Address") + " has no main line (line 0 with a segment); ETS needs it. Nothing was written");
        }
      }
    }

    private static bool HasSegment(object line)
    {
      return Count(Reflect.Get(line, "Segments")) > 0;
    }

    private void Cleanup()
    {
      try
      {
        if (_project != null && Reflect.Get(_project, "IsOpen") is bool open && open)
        {
          Reflect.Call(Reflect.Method(_project.GetType(), "Close", false), _project);
        }
      }
      catch (Exception ex)
      {
        Log("closing the ETS project failed: " + Scrub(ex.ToString()));
        _result.Notes.Add("closing the ETS project failed: " + ex.GetType().Name);
        _result.Closed = false;
      }
      try
      {
        if (_root != null)
        {
          Reflect.Call(Reflect.Method(_root.GetType(), "Shutdown", false), _root);
        }
      }
      catch (Exception ex)
      {
        Log("Root.Shutdown failed: " + Scrub(ex.ToString()));
        _result.Notes.Add("Root.Shutdown failed: " + ex.GetType().Name);
        _result.Closed = false;
      }
      for (var i = _disposables.Count - 1; i >= 0; i--)
      {
        try { _disposables[i].Dispose(); }
        catch (Exception) { }
      }
    }

    private void ReleasePassword()
    {
      _request.Password = null;
      _keyProviders = null;
      _accessKey = null;
    }

    private void DeleteExtractionFolder()
    {
      if (_extractionFolder == null && _extractionRoot == null)
      {
        return;
      }
      try { _extractionFolder?.Dispose(); }
      catch (Exception) { }
      _extractionFolder = null;
      if (_extractionRoot != null)
      {
        TryDeleteDirectory(_extractionRoot);
      }
      _extractionRoot = null;
    }

    private void OnDispatcher(Action change, DispatcherPriority priority = DispatcherPriority.Send)
    {
      Exception thrown = null;
      var completed = false;
      try
      {
        _dispatcher.Invoke((Action)(() =>
        {
          try
          {
            change();
            completed = true;
          }
          catch (TargetInvocationException ex) when (ex.InnerException != null)
          {
            thrown = ex.InnerException;
          }
          catch (Exception ex)
          {
            thrown = ex;
          }
        }), priority, CancellationToken.None, TimeSpan.FromMinutes(10));
      }
      catch (TimeoutException)
      {
        throw new FailureException("ETS did not finish within 10 minutes on its dispatcher thread");
      }
      if (thrown != null)
      {
        throw new EtsInvocationException(thrown);
      }
      if (!completed)
      {
        throw new FailureException("ETS's dispatcher did not run the call in time");
      }
    }

    private static int Count(object collection)
    {
      if (collection == null)
      {
        return 0;
      }
      var count = 0;
      foreach (var item in (IEnumerable)collection)
      {
        count++;
      }
      return count;
    }

    private static bool IsFailed(object result)
    {
      return Reflect.Get(result, "IsFailed") is bool failed && failed;
    }

    private string ErrorsOf(object result)
    {
      var text = ErrorList(Reflect.Get(result, "Errors") as IEnumerable, 0);
      return text.Length != 0 ? text : "no error reported";
    }

    private string ErrorList(IEnumerable errors, int depth)
    {
      var messages = new List<string>();
      if (errors == null || depth > 4)
      {
        return "";
      }
      foreach (var error in errors)
      {
        object value;
        var message = Reflect.TryGet(error, "Message", out value) ? Scrub(value as string) : null;
        var text = string.IsNullOrWhiteSpace(message) ? error.GetType().Name : error.GetType().Name + ": " + message;
        var causes = Reflect.TryGet(error, "Reasons", out value) ? ErrorList(value as IEnumerable, depth + 1) : "";
        messages.Add(causes.Length != 0 ? text + " (caused by " + causes + ")" : text);
      }
      return string.Join("; ", messages);
    }

    private string KeyOf(object provider)
    {
      if (_passwordShape != PasswordShape.KeyProvider)
      {
        return null;
      }
      try
      {
        return _keyType.GetProperty("Key").GetValue(provider, null) as string;
      }
      catch (Exception)
      {
        return null;
      }
    }

    private static void TryDelete(string file)
    {
      try { if (File.Exists(file)) File.Delete(file); }
      catch (Exception) { }
    }

    private static void TryDeleteDirectory(string directory)
    {
      try { if (Directory.Exists(directory)) Directory.Delete(directory, true); }
      catch (Exception) { }
    }

    private bool IsInEtsDirectory(string location)
    {
      return !string.IsNullOrEmpty(location) && IsInside(location, _etsDirectory, true);
    }

    private static bool IsInside(string path, string directory)
    {
      return IsInside(path, directory, false);
    }

    private static bool IsInside(string path, string directory, bool includeExact)
    {
      var full = Path.GetFullPath(path);
      var root = directory.TrimEnd(Path.DirectorySeparatorChar);
      if (includeExact && string.Equals(full.TrimEnd(Path.DirectorySeparatorChar), root, StringComparison.OrdinalIgnoreCase))
      {
        return true;
      }
      return full.StartsWith(root + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase);
    }

    private static bool PathEquals(string a, string b)
    {
      return string.Equals(
        Path.GetFullPath(a).TrimEnd(Path.DirectorySeparatorChar),
        Path.GetFullPath(b).TrimEnd(Path.DirectorySeparatorChar),
        StringComparison.OrdinalIgnoreCase);
    }
  }

  internal static class Reflect
  {
    private const BindingFlags AnyInstance = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
    private const BindingFlags AnyStatic = BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;

    public static T Unique<T>(IEnumerable<T> candidates, string description)
    {
      var matches = candidates.ToArray();
      if (matches.Length != 1)
      {
        throw new FailureException("expected one " + description + "; found " + matches.Length);
      }
      return matches[0];
    }

    public static Type MemoryCacheType(Type cacheType)
    {
      if (!cacheType.IsInterface || !cacheType.IsGenericType || cacheType.ContainsGenericParameters
        || cacheType.GetGenericArguments().Length != 1)
      {
        throw new FailureException("the session cache must be a closed interface with one type argument");
      }
      Type[] types;
      try { types = cacheType.Assembly.GetTypes(); }
      catch (ReflectionTypeLoadException)
      {
        throw new FailureException("could not inspect all session cache implementations in " + cacheType.Assembly.FullName);
      }
      var definition = cacheType.GetGenericTypeDefinition();
      var implementation = Unique(types.Where(t => t.IsClass && !t.IsAbstract && t.IsGenericTypeDefinition
        && t.GetGenericArguments().Length == 1 && t.GetConstructor(System.Type.EmptyTypes) != null
        && t.GetInterfaces().Any(i => i.IsGenericType && i.GetGenericTypeDefinition() == definition
          && i.GetGenericArguments().SequenceEqual(t.GetGenericArguments()))),
        "parameterless memory cache implementing " + Format(definition));
      try
      {
        return implementation.MakeGenericType(cacheType.GetGenericArguments());
      }
      catch (ArgumentException)
      {
        throw new FailureException("the memory cache cannot hold " + Format(cacheType.GetGenericArguments()[0]));
      }
    }

    public static MethodInfo LicenceSelector(Type serviceType, Type licenceType)
    {
      var resultType = typeof(ValueTuple<,>).MakeGenericType(licenceType, typeof(ushort));
      return Unique(serviceType.GetMethods(AnyInstance | BindingFlags.DeclaredOnly)
        .Where(m => !m.IsGenericMethod && m.GetParameters().Length == 0 && m.ReturnType == resultType),
        "parameterless licence selector returning " + Format(resultType) + " on " + serviceType.FullName);
    }

    public static Type Type(string fullName)
    {
      foreach (var assembly in AppDomain.CurrentDomain.GetAssemblies())
      {
        var type = assembly.GetType(fullName, false);
        if (type != null)
        {
          return type;
        }
      }
      throw new FailureException("ETS type " + fullName + " was not found");
    }

    public static Type Type(Assembly assembly, string fullName)
    {
      return assembly.GetType(fullName, false) ?? throw new FailureException("ETS type " + fullName + " was not found in " + assembly.GetName().Name);
    }

    public static MethodInfo MethodWithArity(Type type, string name, int arity, bool optional = false)
    {
      var methods = new[] { type }.Concat(type.IsInterface ? type.GetInterfaces() : new Type[0])
        .SelectMany(t => t.GetMethods(AnyInstance))
        .Where(m => m.Name == name && !m.IsGenericMethod && m.GetParameters().Length == arity)
        .Distinct().ToArray();
      if (optional && methods.Length == 0)
      {
        return null;
      }
      if (methods.Length != 1)
      {
        throw new FailureException("a unique method " + type.FullName + "." + name
          + " with " + arity + " parameters was not found");
      }
      return methods[0];
    }

    public static ConstructorInfo Ctor(Type type, params string[] parameterTypes)
    {
      return Unique(type.GetConstructors(AnyInstance).Where(c => Matches(c.GetParameters(), parameterTypes)),
        "constructor " + type.FullName + "(" + string.Join(", ", parameterTypes) + ")");
    }

    public static MethodInfo Method(Type type, string name, bool isStatic, params string[] parameterTypes)
    {
      var flags = (isStatic ? AnyStatic : AnyInstance) | BindingFlags.DeclaredOnly;
      for (var current = type; current != null; current = current.BaseType)
      {
        var method = current.GetMethods(flags).FirstOrDefault(m => m.Name == name
          && !m.IsGenericMethodDefinition && Matches(m.GetParameters(), parameterTypes));
        if (method != null)
        {
          return method;
        }
      }
      throw new FailureException("method " + type.FullName + "." + name + "(" + string.Join(", ", parameterTypes) + ") was not found");
    }

    public static object New(ConstructorInfo constructor, params object[] arguments)
    {
      try
      {
        return constructor.Invoke(arguments);
      }
      catch (TargetInvocationException ex) when (ex.InnerException != null)
      {
        ExceptionDispatchInfo.Capture(ex.InnerException).Throw();
        throw;
      }
    }

    public static object Call(MethodInfo method, object target, params object[] arguments)
    {
      try
      {
        return method.Invoke(target, arguments);
      }
      catch (TargetInvocationException ex) when (ex.InnerException != null)
      {
        ExceptionDispatchInfo.Capture(ex.InnerException).Throw();
        throw;
      }
    }

    public static object Get(object target, string name)
    {
      for (var type = target.GetType(); type != null; type = type.BaseType)
      {
        var property = type.GetProperty(name, BindingFlags.DeclaredOnly | AnyInstance);
        if (property != null && property.GetIndexParameters().Length == 0)
        {
          try
          {
            return property.GetValue(target, null);
          }
          catch (TargetInvocationException ex) when (ex.InnerException != null)
          {
            ExceptionDispatchInfo.Capture(ex.InnerException).Throw();
            throw;
          }
        }
        var field = type.GetField(name, BindingFlags.DeclaredOnly | AnyInstance);
        if (field != null)
        {
          return field.GetValue(target);
        }
      }
      throw new FailureException("member " + name + " was not found on " + target.GetType().FullName);
    }

    public static bool TryGet(object target, string name, out object value)
    {
      for (var type = target.GetType(); type != null; type = type.BaseType)
      {
        if (type.GetProperty(name, BindingFlags.DeclaredOnly | AnyInstance) != null
          || type.GetField(name, BindingFlags.DeclaredOnly | AnyInstance) != null)
        {
          value = Get(target, name);
          return true;
        }
      }
      value = null;
      return false;
    }

    public static void SetStatic(Type type, string name, object value)
    {
      var property = type.GetProperty(name, AnyStatic);
      if (property != null && property.CanWrite)
      {
        property.SetValue(null, value, null);
        return;
      }
      var field = type.GetField(name, AnyStatic) ?? throw new FailureException("static member " + type.FullName + "." + name + " was not found");
      field.SetValue(null, value);
    }

    public static Delegate ConstantDelegate(Type delegateType, object result)
    {
      var invoke = delegateType.GetMethod("Invoke") ?? throw new FailureException(delegateType + " is not a delegate type");
      var parameters = invoke.GetParameters().Select(p => Expression.Parameter(p.ParameterType, p.Name)).ToArray();
      Expression body = invoke.ReturnType == typeof(void)
        ? (Expression)Expression.Empty()
        : Expression.Constant(result, invoke.ReturnType);
      return Expression.Lambda(delegateType, body, parameters).Compile();
    }

    public static string Format(Type type)
    {
      if (type.IsByRef)
      {
        return Format(type.GetElementType()) + "&";
      }
      if (type.IsArray)
      {
        return Format(type.GetElementType()) + "[]";
      }
      if (!type.IsGenericType)
      {
        return type.FullName ?? type.Name;
      }
      var definition = type.GetGenericTypeDefinition();
      var name = definition.FullName ?? definition.Name;
      var tick = name.IndexOf('`');
      if (tick >= 0)
      {
        name = name.Substring(0, tick);
      }
      return name + "<" + string.Join(",", type.GetGenericArguments().Select(Format)) + ">";
    }

    private static bool Matches(ParameterInfo[] parameters, string[] expected)
    {
      if (parameters.Length != expected.Length)
      {
        return false;
      }
      for (var i = 0; i < parameters.Length; i++)
      {
        if (expected[i] != "*" && !string.Equals(Format(parameters[i].ParameterType), expected[i], StringComparison.Ordinal))
        {
          return false;
        }
      }
      return true;
    }
  }

  internal sealed class ContainerBridge
  {
    private readonly Type _componentContext;
    private readonly Type _parameter;
    private readonly ConstructorInfo _typedParameter;
    private readonly MethodInfo _resolve;
    private readonly Type _containerBuilder;
    private readonly MethodInfo _register;

    public ContainerBridge()
    {
      _componentContext = Reflect.Type("Autofac.IComponentContext");
      _parameter = Reflect.Type("Autofac.Core.Parameter");
      _typedParameter = Reflect.Ctor(Reflect.Type("Autofac.TypedParameter"), "System.Type", "System.Object");
      _resolve = Reflect.Method(Reflect.Type("Autofac.ResolutionExtensions"), "Resolve", true,
        "Autofac.IComponentContext", "System.Type", "Autofac.Core.Parameter[]");
      _containerBuilder = Reflect.Type("Autofac.ContainerBuilder");
      _register = Reflect.Type("Autofac.RegistrationExtensions")
        .GetMethods(BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic)
        .FirstOrDefault(m => m.Name == "Register" && m.IsGenericMethodDefinition
          && m.GetGenericArguments().Length == 1 && m.GetParameters().Length == 2
          && m.GetParameters()[1].ParameterType.IsGenericType
          && m.GetParameters()[1].ParameterType.GetGenericTypeDefinition() == typeof(Func<,>))
        ?? throw new FailureException("Autofac.RegistrationExtensions.Register<T>(ContainerBuilder, Func<IComponentContext, T>) was not found");
    }

    public object Resolve(object context, Type service)
    {
      var empty = Array.CreateInstance(_parameter, 0);
      return Reflect.Call(_resolve, null, context, service, empty)
        ?? throw new FailureException("the ETS container resolved " + service.FullName + " to null");
    }

    public object ResolveWith(object context, Type service, Type parameterType, object parameterValue)
    {
      var parameters = Array.CreateInstance(_parameter, 1);
      parameters.SetValue(Reflect.New(_typedParameter, parameterType, parameterValue), 0);
      return Reflect.Call(_resolve, null, context, service, parameters)
        ?? throw new FailureException("the ETS container resolved " + service.FullName + " to null");
    }

    public Delegate RegistrationAction(Type implementation, Type[] services, Func<object, object> factory)
    {
      var builder = Expression.Parameter(_containerBuilder, "builder");
      Action<object> body = target => RegisterSingleInstance(target, implementation, services, factory);
      var invoke = Expression.Invoke(Expression.Constant(body), Expression.Convert(builder, typeof(object)));
      var actionType = typeof(Action<>).MakeGenericType(_containerBuilder);
      return Expression.Lambda(actionType, invoke, builder).Compile();
    }

    private void RegisterSingleInstance(object builder, Type implementation, Type[] services, Func<object, object> factory)
    {
      var context = Expression.Parameter(_componentContext, "context");
      Expression body = Expression.Convert(
        Expression.Invoke(Expression.Constant(factory), Expression.Convert(context, typeof(object))),
        implementation);
      var funcType = typeof(Func<,>).MakeGenericType(_componentContext, implementation);
      var func = Expression.Lambda(funcType, body, context).Compile();

      var registration = _register.MakeGenericMethod(implementation).Invoke(null, new object[] { builder, func })
        ?? throw new FailureException("Autofac Register returned null");
      registration = FindBuilderMethod(registration, "As", typeof(Type[])).Invoke(registration, new object[] { services });
      FindBuilderMethod(registration, "SingleInstance").Invoke(registration, null);
    }

    private static MethodInfo FindBuilderMethod(object target, string name, params Type[] parameterTypes)
    {
      foreach (var type in new[] { target.GetType() }.Concat(target.GetType().GetInterfaces()))
      {
        var method = type.GetMethods(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic)
          .FirstOrDefault(m => m.Name == name && !m.IsGenericMethodDefinition
            && m.GetParameters().Select(p => p.ParameterType).SequenceEqual(parameterTypes));
        if (method != null)
        {
          return method;
        }
      }
      throw new FailureException("Autofac registration method " + name + " was not found on " + target.GetType().FullName);
    }
  }

  internal sealed class ArchiveShape
  {
    private static readonly Regex ProtectedStore = new Regex("^(P-[0-9A-Fa-f]{4})\\.zip$", RegexOptions.CultureInvariant);
    private static readonly Regex PlainStore = new Regex("^(P-[0-9A-Fa-f]{4})/", RegexOptions.CultureInvariant);

    public IReadOnlyList<string> ProtectedProjectIds { get; }
    public IReadOnlyList<string> PlainProjectIds { get; }

    public int ProjectCount => ProtectedProjectIds.Count + PlainProjectIds.Count;
    public bool IsProtected => ProtectedProjectIds.Count > 0;

    private ArchiveShape(IEnumerable<string> protectedIds, IEnumerable<string> plainIds)
    {
      ProtectedProjectIds = protectedIds.Distinct(StringComparer.OrdinalIgnoreCase).OrderBy(i => i, StringComparer.Ordinal).ToList();
      PlainProjectIds = plainIds.Distinct(StringComparer.OrdinalIgnoreCase).OrderBy(i => i, StringComparer.Ordinal).ToList();
    }

    public static ArchiveShape Inspect(string path)
    {
      using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
      using (var archive = new ZipArchive(stream, ZipArchiveMode.Read))
      {
        var protectedIds = new List<string>();
        var plainIds = new List<string>();
        foreach (var entry in archive.Entries)
        {
          var normalized = entry.FullName.Replace('\\', '/');
          var match = ProtectedStore.Match(normalized);
          if (match.Success)
          {
            protectedIds.Add(match.Groups[1].Value);
            continue;
          }
          var plain = PlainStore.Match(normalized);
          if (plain.Success)
          {
            plainIds.Add(plain.Groups[1].Value);
          }
        }
        return new ArchiveShape(protectedIds, plainIds);
      }
    }
  }

  internal sealed class SecretScanner
  {
    private readonly List<string> _secrets;

    public SecretScanner(IEnumerable<string> secrets)
    {
      _secrets = secrets.Where(s => !string.IsNullOrEmpty(s)).Distinct(StringComparer.Ordinal)
        .OrderByDescending(s => s.Length).ToList();
    }

    public void AddRange(IEnumerable<string> secrets)
    {
      foreach (var secret in secrets.Where(s => !string.IsNullOrEmpty(s)))
      {
        if (!_secrets.Contains(secret, StringComparer.Ordinal))
        {
          _secrets.Add(secret);
        }
      }
      _secrets.Sort((a, b) => b.Length.CompareTo(a.Length));
    }

    public string[] Snapshot()
    {
      return _secrets.ToArray();
    }

    public string Redact(string text)
    {
      if (text == null || _secrets.Count == 0)
      {
        return text;
      }
      foreach (var secret in _secrets)
      {
        if (text.IndexOf(secret, StringComparison.Ordinal) >= 0)
        {
          text = text.Replace(secret, "<redacted>");
        }
      }
      return text;
    }

    public bool ContainsSecret(byte[] content)
    {
      foreach (var secret in _secrets)
      {
        if (IndexOf(content, Encoding.UTF8.GetBytes(secret)) >= 0
          || IndexOf(content, Encoding.Unicode.GetBytes(secret)) >= 0)
        {
          return true;
        }
      }
      return false;
    }

    private static int IndexOf(byte[] haystack, byte[] needle)
    {
      if (needle.Length == 0 || needle.Length > haystack.Length)
      {
        return -1;
      }
      for (var i = 0; i <= haystack.Length - needle.Length; i++)
      {
        var j = 0;
        while (j < needle.Length && haystack[i + j] == needle[j])
        {
          j++;
        }
        if (j == needle.Length)
        {
          return i;
        }
      }
      return -1;
    }
  }

  internal static class Digest
  {
    public static string OfFile(string path)
    {
      using (var sha = System.Security.Cryptography.SHA256.Create())
      using (var stream = File.OpenRead(path))
      {
        return Hex(sha.ComputeHash(stream));
      }
    }

    public static string OfBytes(byte[] content)
    {
      using (var sha = System.Security.Cryptography.SHA256.Create())
      {
        return Hex(sha.ComputeHash(content));
      }
    }

    private static string Hex(byte[] value)
    {
      var builder = new StringBuilder(value.Length * 2);
      foreach (var b in value)
      {
        builder.Append(b.ToString("x2", CultureInfo.InvariantCulture));
      }
      return builder.ToString();
    }
  }

  // Puts the one project a run saved into the user's project store. It is put together in the work
  // folder ".P-XXXX.xknxtmp" beside the projects: the new state in "new", and a project it replaces
  // in "old" until "new" has taken its place. A project is replaced only when asked and only by the
  // same project (the same GUID). Otherwise a project or restore points with the same ID, the same
  // project under another ID, a project whose GUID cannot be read, or an interrupted exchange of
  // any project of the store stop it.
  internal static class ProjectStoreCopy
  {
    private const string ExportInstead =
      " Export a .knxproj instead: when you import it, ETS offers to replace that project or to add a copy.";
    // Windows does not tell upper from lower case in names.
    private static readonly Regex ProjectFolder =
      new Regex("^P-[0-9A-F]{4}$", RegexOptions.CultureInvariant | RegexOptions.IgnoreCase);
    private static readonly Regex WorkFolder =
      new Regex("^\\.(P-[0-9A-F]+)\\.xknxtmp$", RegexOptions.CultureInvariant | RegexOptions.IgnoreCase);

    public static bool IsWorkFolder(string name)
    {
      return WorkFolder.IsMatch(name);
    }

    public static bool Has(string store, string projectId)
    {
      if (!Directory.Exists(store))
      {
        return false;
      }
      return Directory.Exists(Path.Combine(store, projectId)) || File.Exists(Path.Combine(store, projectId))
        || Directory.EnumerateFileSystemEntries(store, projectId + "_*").Any();
    }

    public static string Taken(string projectId)
    {
      return "ETS already has a project or restore points with the ID " + projectId + "; nothing was added." + ExportInstead;
    }

    public static string Put(string savedStore, string store, string projectGuid, bool replace, Action beforeMove,
      out bool replaced, out string leftover)
    {
      replaced = false;
      leftover = null;
      var saved = Directory.GetDirectories(savedStore).Where(d => ProjectFolder.IsMatch(Path.GetFileName(d))).ToArray();
      if (saved.Length != 1)
      {
        throw new FailureException("ETS saved " + saved.Length + " projects instead of one; nothing was added to ETS");
      }
      Guid guid;
      if (!Guid.TryParse(projectGuid ?? "", out guid))
      {
        throw new FailureException("ETS reported no project GUID; nothing was added to ETS");
      }
      var projectId = Path.GetFileName(saved[0]);
      var target = Path.Combine(store, projectId);
      var work = Path.Combine(store, "." + projectId + ".xknxtmp");
      var fresh = Path.Combine(work, "new");
      var old = Path.Combine(work, "old");
      Refuse(store, projectId, guid, replace);
      Directory.CreateDirectory(store);
      if (!Remove(work))
      {
        throw new FailureException("the work folder " + work + " could not be deleted; nothing was added to ETS");
      }
      // Whether the project of before is in "old" and not back in its place.
      var aside = false;
      try
      {
        Copy(saved[0], fresh);
        var exchange = Refuse(store, projectId, guid, replace);
        beforeMove();
        Guid copied;
        if (!TryReadGuid(Path.Combine(fresh, "P"), out copied) || copied != guid)
        {
          throw new FailureException("the copy of the project changed during the run; nothing was changed in ETS");
        }
        if (exchange)
        {
          Rename(target, old);
          aside = true;
          Guid moved;
          if (!TryReadGuid(Path.Combine(old, "P"), out moved) || moved != guid)
          {
            Rename(old, target);
            aside = false;
            throw new FailureException("the project in place of " + projectId + " changed during the run; nothing was replaced");
          }
          try
          {
            Rename(fresh, target);
          }
          catch (Exception)
          {
            Rename(old, target);
            aside = false;
            throw;
          }
          aside = false;
          replaced = true;
        }
        else
        {
          Rename(fresh, target);
        }
      }
      catch (Exception ex)
      {
        if (aside)
        {
          throw new FailureException("the project could not be put back into its place; it is complete in " + old);
        }
        var left = Remove(work) ? "" : " A partial copy is left in " + work + "; delete it.";
        var failure = ex as FailureException;
        if (failure != null)
        {
          throw new FailureException(failure.Message + left, failure.ExitCode);
        }
        throw new FailureException(
          (Has(store, projectId) && !replace ? Taken(projectId) : "the project could not be put into ETS: " + ex.Message) + left);
      }
      if (!Remove(work))
      {
        leftover = work;
      }
      return projectId;
    }

    // Whether the project in the place of the ID is to be replaced; throws when nothing may be put there.
    private static bool Refuse(string store, string projectId, Guid guid, bool replace)
    {
      if (!Directory.Exists(store))
      {
        return false;
      }
      // "old" is the only copy of a project beside "new", or when the place of the project is empty.
      foreach (var work in Directory.GetDirectories(store).Where(d => IsWorkFolder(Path.GetFileName(d))))
      {
        var id = WorkFolder.Match(Path.GetFileName(work)).Groups[1].Value;
        if (Directory.Exists(Path.Combine(work, "old"))
          && (Directory.Exists(Path.Combine(work, "new")) || !Directory.Exists(Path.Combine(store, id))))
        {
          throw new FailureException("an earlier export of " + id + " was interrupted, and the project of before is in "
            + Path.Combine(work, "old") + ". Nothing was changed. Move it back in place of " + id
            + ", or elsewhere if that place is taken, then try again.");
        }
      }
      var target = Path.Combine(store, projectId);
      var exchange = replace && Directory.Exists(target);
      if (exchange)
      {
        if ((File.GetAttributes(target) & FileAttributes.ReparsePoint) != 0)
        {
          throw new FailureException("the project folder " + target + " is a link; nothing was replaced");
        }
        Guid there;
        if (!TryReadGuid(Path.Combine(target, "P"), out there))
        {
          throw new FailureException(Unreadable(projectId));
        }
        if (there != guid)
        {
          throw new FailureException("ETS has another project with the ID " + projectId + "; nothing was replaced." + ExportInstead);
        }
      }
      else if (Has(store, projectId))
      {
        throw new FailureException(Taken(projectId));
      }
      foreach (var folder in Directory.GetDirectories(store).Where(d => ProjectFolder.IsMatch(Path.GetFileName(d))))
      {
        var name = Path.GetFileName(folder);
        if (string.Equals(name, projectId, StringComparison.OrdinalIgnoreCase))
        {
          if (exchange)
          {
            continue;
          }
          throw new FailureException(Taken(projectId));
        }
        Guid other;
        if (!TryReadGuid(Path.Combine(folder, "P"), out other))
        {
          throw new FailureException(Unreadable(name));
        }
        if (other == guid)
        {
          throw new FailureException("ETS already has this project as " + name + "; nothing was added." + ExportInstead);
        }
      }
      return exchange;
    }

    private static string Unreadable(string projectId)
    {
      return "the GUID of the project " + projectId
        + " in ETS could not be read; nothing was changed. Export a .knxproj instead and import it in ETS.";
    }

    // The GUID in the ProjInfo of a project's P file.
    private static bool TryReadGuid(string info, out Guid guid)
    {
      guid = Guid.Empty;
      var settings = new XmlReaderSettings { DtdProcessing = DtdProcessing.Prohibit, XmlResolver = null };
      try
      {
        using (var reader = XmlReader.Create(info, settings))
        {
          return reader.ReadToFollowing("ProjInfo") && Guid.TryParse(reader.GetAttribute("Guid") ?? "", out guid);
        }
      }
      catch (Exception ex) when (ex is XmlException || ex is IOException || ex is UnauthorizedAccessException)
      {
        return false;
      }
    }

    private static void Copy(string source, string target)
    {
      Directory.CreateDirectory(target);
      foreach (var file in Directory.GetFiles(source))
      {
        File.Copy(file, Path.Combine(target, Path.GetFileName(file)));
      }
      foreach (var directory in Directory.GetDirectories(source))
      {
        Copy(directory, Path.Combine(target, Path.GetFileName(directory)));
      }
    }

    // A virus scanner or an indexer can hold a file for a moment, which makes a rename fail.
    private static void Rename(string source, string target)
    {
      for (var attempt = 0; ; attempt++)
      {
        try
        {
          Directory.Move(source, target);
          return;
        }
        catch (Exception ex) when ((ex is IOException || ex is UnauthorizedAccessException) && attempt < 24
          && !Directory.Exists(target) && !File.Exists(target))
        {
          Thread.Sleep(50);
        }
      }
    }

    private static bool Remove(string directory)
    {
      for (var attempt = 0; attempt < 6; attempt++)
      {
        try
        {
          if (Directory.Exists(directory))
          {
            Directory.Delete(directory, true);
          }
          return true;
        }
        catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException)
        {
          Thread.Sleep(400);
        }
      }
      return false;
    }
  }

  internal static class StoreFingerprint
  {
    public static string[] Take()
    {
      var programData = Environment.GetEnvironmentVariable("ProgramData") ?? "C:\\ProgramData";
      var localAppData = Environment.GetEnvironmentVariable("LOCALAPPDATA") ?? "";
      var locations = new List<string>
      {
        Path.Combine(programData, "KNX", "ETS6", "ProductStore"),
        Path.Combine(programData, "KNX", "ETS6", "ProjectStore"),
      };
      if (localAppData.Length > 0)
      {
        locations.Add(Path.Combine(localAppData, "KNX", "ETS6", "Cache"));
        locations.Add(Path.Combine(localAppData, "KNX", "ETS6", "My Products"));
      }

      return locations.Select(Of).ToArray();
    }

    // The file count, size and newest write in a folder. A missing folder counts as an empty one,
    // and the work folders a project is put together in are left out.
    public static string Of(string location)
    {
      long files = 0;
      long bytes = 0;
      var newest = DateTime.MinValue;
      if (Directory.Exists(location))
      {
        try
        {
          Count(location, ref files, ref bytes, ref newest);
        }
        catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException)
        {
          return location + Unreadable;
        }
      }
      return location + " files=" + files + " bytes=" + bytes + " newest="
        + (files == 0 ? "none" : newest.ToString("o", CultureInfo.InvariantCulture));
    }

    public const string Unreadable = " unreadable";

    private static void Count(string folder, ref long files, ref long bytes, ref DateTime newest)
    {
      foreach (var file in Directory.EnumerateFiles(folder))
      {
        try
        {
          var info = new FileInfo(file);
          files++;
          bytes += info.Length;
          if (info.LastWriteTimeUtc > newest)
          {
            newest = info.LastWriteTimeUtc;
          }
        }
        catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException) { }
      }
      foreach (var directory in Directory.EnumerateDirectories(folder))
      {
        if (!ProjectStoreCopy.IsWorkFolder(Path.GetFileName(directory)))
        {
          Count(directory, ref files, ref bytes, ref newest);
        }
      }
    }

    public static bool Same(string[] before, string[] after)
    {
      return before.SequenceEqual(after, StringComparer.Ordinal);
    }
  }
}
