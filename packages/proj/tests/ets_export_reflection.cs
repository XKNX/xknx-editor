using System;
using EtsSignExport;

internal static class ReflectionChecks
{
  private static int Main(string[] args)
  {
    switch (args[0])
    {
      case "cache":
        var type = Reflect.MemoryCacheType(typeof(ICache<Session>));
        Require(type == typeof(abc<Session>));
        var cache = (ICache<Session>)Reflect.New(Reflect.Ctor(type));
        var session = new Session();
        cache.Set(session);
        Require(ReferenceEquals(session, cache.Get()));
        break;
      case "cache_missing":
        Fails(() => Reflect.MemoryCacheType(typeof(IMissing<Session>)), "found 0");
        break;
      case "cache_ambiguous":
        Fails(() => Reflect.MemoryCacheType(typeof(IAmbiguous<Session>)), "found 2");
        break;
      case "cache_open":
        Fails(() => Reflect.MemoryCacheType(typeof(ICache<>)), "closed interface");
        break;
      case "cache_class":
        Fails(() => Reflect.MemoryCacheType(typeof(abc<Session>)), "closed interface");
        break;
      case "cache_constraints":
        Fails(() => Reflect.MemoryCacheType(typeof(IConstrained<Session>)), "cannot hold");
        break;
      case "selector":
        var method = Reflect.LicenceSelector(typeof(Selector), typeof(Licence));
        var selected = ((Licence, ushort))Reflect.Call(method, new Selector());
        Require(selected.Item1 != null && selected.Item2 == 123);
        break;
      case "selector_missing":
        Fails(() => Reflect.LicenceSelector(typeof(MissingSelector), typeof(Licence)), "found 0");
        break;
      case "selector_ambiguous":
        Fails(() => Reflect.LicenceSelector(typeof(AmbiguousSelector), typeof(Licence)), "found 2");
        break;
      case "constructor":
        var ctor = Reflect.Ctor(typeof(Constructors), "System.Boolean", "System.String");
        Require(((Constructors)Reflect.New(ctor, true, "test")).Flag);
        break;
      case "constructor_missing":
        Fails(() => Reflect.Ctor(typeof(Constructors), "System.Int32"), "found 0");
        break;
      case "constructor_ambiguous":
        Fails(() => Reflect.Ctor(typeof(Constructors), "*", "System.String"), "found 2");
        break;
      case "arguments":
        return PrintPassword(args);
      case "store":
        AddsToStore();
        break;
      case "store_replace":
        ReplacesInStore();
        break;
      case "scrub":
        var scrubbed = Text.Scrub(new SecretScanner(new[] { "hunter2-password", "Jane Doe", "Example Company" }),
          "login of jane.doe@example.org with hunter2-password, session 3f2b8c1e-9d4a-4c55-b1e2-7a6f0e9d1c3b, "
          + "token eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0, one-time q8Wd/3kLzP+0aVbN9mR2tY7uI1oE5sXc=, "
          + "MyKnxOAuthFacadeLoggingDecorator returned LogInRequiredError for C:\\Users\\Tom\\AppData\\Local\\KNX\\ETS6\\user.myknx; "
          + "Jane Doe at Example Company; licence number=1234567; company='Private Firm'; session id=short-id; token=brief-token; "
          + "https://openapi.knx.org/v1/entity/123/product/456?token=short-token");
        foreach (var secret in new[] { "jane.doe", "example.org", "hunter2", "3f2b8c1e", "eyJ", "q8Wd", "Tom", "Jane", "Example", "1234567", "Private", "short-id", "brief-token", "123/product", "short-token" })
        {
          Require(!scrubbed.Contains(secret));
        }
        Require(scrubbed.Contains("MyKnxOAuthFacadeLoggingDecorator returned LogInRequiredError"));
        Require(scrubbed.Contains("C:\\Users\\<user>\\AppData\\Local\\KNX\\ETS6\\user.myknx"));
        Require(scrubbed.Contains("https://openapi.knx.org/<redacted>"));
        break;
      case "licence_status":
        var status = new LicenceStatus { SignedIn = true, CloudDongle = true, WorkflowRequired = false };
        Require(status.FailureMessage().Contains("recognises a cloud dongle"));
        Require(status.FailureMessage().Contains("export service found no licence"));
        Require(!status.FailureMessage().Contains("requires sign-in"));
        Require(!status.FailureMessage().Contains("locked"));
        status.WorkflowRequired = true;
        Require(status.FailureMessage().Contains("selection or activation"));
        status.SignedIn = false;
        Require(status.FailureMessage().Contains("requires sign-in"));
        status.StartupFailure = "CloudKitNoInternetError";
        Require(status.FailureMessage().Contains("check failed: CloudKitNoInternetError"));
        Require(!status.FailureMessage().Contains("requires sign-in"));
        Require(status.FailureMessage().Contains("Sign with MyKNX Login"));
        Require(new LicenceStatus().FailureMessage().Contains("no signed-in MyKNX session was restored"));
        break;
      default:
        throw new Exception("Unknown check: " + args[0]);
    }
    Console.WriteLine("PASS " + args[0]);
    return 0;
  }

  // The password as UTF-8 bytes: the console's code page would lose characters.
  private static int PrintPassword(string[] args)
  {
    string ets, input, output, password, error;
    bool untested, keep, replace;
    var rest = new string[args.Length - 2];
    Array.Copy(args, 2, rest, 0, rest.Length);
    var parsed = args[1] == "ets5"
      ? Ets5Arguments.ParseArgs(rest, out ets, out input, out output, out password, out untested, out error)
      : Ets6Arguments.ParseArgs(rest, out ets, out input, out output, out password, out untested, out keep, out replace, out error);
    var bytes = System.Text.Encoding.UTF8.GetBytes(parsed ? password ?? "NONE" : "ERROR");
    using (var stdout = Console.OpenStandardOutput()) stdout.Write(bytes, 0, bytes.Length);
    return 0;
  }

  private static void AddsToStore()
  {
    var root = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "xknx-store-" + Guid.NewGuid().ToString("N"));
    const string guid = "17727eba-16e9-4445-a058-4b22c580963f";
    Action ready = () => { };
    try
    {
      var saved = System.IO.Path.Combine(root, "saved");
      var store = System.IO.Path.Combine(root, "store");
      var project = System.IO.Path.Combine(saved, "P-02DF");
      System.IO.Directory.CreateDirectory(System.IO.Path.Combine(project, "data"));
      System.IO.Directory.CreateDirectory(System.IO.Path.Combine(saved, "Usage"));
      System.IO.File.WriteAllText(System.IO.Path.Combine(project, "P"),
        "<?xml version=\"1.0\" encoding=\"utf-8\"?><Project><ProjInfo Name=\"House\" Guid=\"" + guid + "\" /></Project>");
      System.IO.File.WriteAllText(System.IO.Path.Combine(project, "data", "I"), "installation");

      Require(Add(saved, store, guid, ready) == "P-02DF");
      Require(System.IO.File.ReadAllText(System.IO.Path.Combine(store, "P-02DF", "data", "I")) == "installation");
      Require(System.IO.Directory.GetFileSystemEntries(store).Length == 1);

      // The same ID, or the same project under another ID, is never replaced.
      Fails(() => Add(saved, store, guid, ready), "with the ID P-02DF");
      var other = System.IO.Path.Combine(root, "other");
      System.IO.Directory.CreateDirectory(other);
      System.IO.Directory.Move(System.IO.Path.Combine(store, "P-02DF"), System.IO.Path.Combine(other, "P-0441"));
      Fails(() => Add(saved, other, guid, ready), "this project as P-0441");
      Require(System.IO.Directory.GetFileSystemEntries(other).Length == 1);

      // A restore point of the ID counts as taken.
      var restored = System.IO.Path.Combine(root, "restored");
      System.IO.Directory.CreateDirectory(restored);
      System.IO.File.WriteAllText(System.IO.Path.Combine(restored, "P-02DF_2026-09-05-13-46-18-862.restorepoint"), "");
      Fails(() => Add(saved, restored, guid, ready), "restore points with the ID P-02DF");

      // An interrupted exchange holds the project of before, also when only "old" is left and the
      // place of the project is empty; a work folder without it is waste.
      var aside = System.IO.Path.Combine(root, "aside");
      System.IO.Directory.CreateDirectory(System.IO.Path.Combine(aside, ".P-02DF.xknxtmp", "old"));
      System.IO.Directory.CreateDirectory(System.IO.Path.Combine(aside, ".P-02DF.xknxtmp", "new"));
      Fails(() => Add(saved, aside, guid, ready), "export of P-02DF was interrupted");
      Require(System.IO.Directory.Exists(System.IO.Path.Combine(aside, ".P-02DF.xknxtmp", "old")));
      System.IO.Directory.Delete(System.IO.Path.Combine(aside, ".P-02DF.xknxtmp", "new"));
      Fails(() => Add(saved, aside, guid, ready), "export of P-02DF was interrupted");
      System.IO.Directory.Delete(System.IO.Path.Combine(aside, ".P-02DF.xknxtmp", "old"));
      System.IO.Directory.CreateDirectory(System.IO.Path.Combine(aside, ".P-02DF.xknxtmp", "new"));
      Require(Add(saved, aside, guid, ready) == "P-02DF");
      Require(System.IO.Directory.GetFileSystemEntries(aside).Length == 1);

      // A check right before the move stops it and leaves nothing behind.
      var stopped = System.IO.Path.Combine(root, "stopped");
      Fails(() => Add(saved, stopped, guid,
        () => { throw new FailureException("ETS is running"); }), "ETS is running");
      Require(System.IO.Directory.GetFileSystemEntries(stopped).Length == 0);

      // The same GUID in another spelling is the same project; a GUID that cannot be read stops it too.
      System.IO.File.WriteAllText(System.IO.Path.Combine(other, "P-0441", "P"),
        "<Project><ProjInfo Guid=\"{" + guid.ToUpperInvariant() + "}\" /></Project>");
      Fails(() => Add(saved, other, guid, ready), "this project as P-0441");
      System.IO.File.WriteAllText(System.IO.Path.Combine(other, "P-0441", "P"), "not xml");
      Fails(() => Add(saved, other, guid, ready), "P-0441 in ETS could not be read");
      System.IO.File.Delete(System.IO.Path.Combine(other, "P-0441", "P"));
      Fails(() => Add(saved, other, guid, ready), "P-0441 in ETS could not be read");

      // A store that is not there yet is created; its fingerprint stays that of an empty one, and the
      // copy in the work folder is not counted.
      var created = System.IO.Path.Combine(root, "created");
      var before = StoreFingerprint.Of(created);
      Require(Add(saved, created, guid,
        () => Require(StoreFingerprint.Of(created) == before)) == "P-02DF");
      Require(StoreFingerprint.Of(created) != before);

      Fails(() => Add(saved, System.IO.Path.Combine(root, "empty"), "", ready), "no project GUID");
      Fails(() => Add(saved, System.IO.Path.Combine(root, "empty"), "not a guid", ready), "no project GUID");
      System.IO.Directory.CreateDirectory(System.IO.Path.Combine(saved, "P-0001"));
      Fails(() => Add(saved, System.IO.Path.Combine(root, "empty"), guid, ready), "saved 2 projects");
    }
    finally
    {
      System.IO.Directory.Delete(root, true);
    }
  }

  private static void ReplacesInStore()
  {
    var root = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "xknx-store-" + Guid.NewGuid().ToString("N"));
    const string guid = "17727eba-16e9-4445-a058-4b22c580963f";
    Action ready = () => { };
    try
    {
      var saved = System.IO.Path.Combine(root, "saved");
      var store = System.IO.Path.Combine(root, "store");
      WriteProject(System.IO.Path.Combine(saved, "P-02DF"), guid, "new state");
      var there = System.IO.Path.Combine(store, "P-02DF");
      WriteProject(there, guid, "old state");
      System.IO.File.WriteAllText(System.IO.Path.Combine(there, "data", "only-old"), "");

      // The whole folder of the same project is replaced, and the work folder goes.
      Require(Replace(saved, store, guid, ready));
      Require(System.IO.File.ReadAllText(System.IO.Path.Combine(there, "data", "I")) == "new state");
      Require(!System.IO.File.Exists(System.IO.Path.Combine(there, "data", "only-old")));
      Require(System.IO.Directory.GetFileSystemEntries(store).Length == 1);

      // Its restore points do not stop it; without the project there it is added.
      System.IO.File.WriteAllText(System.IO.Path.Combine(store, "P-02DF_2026-09-05-13-46-18-862.restorepoint"), "");
      Require(Replace(saved, store, guid, ready));
      Require(!Replace(saved, System.IO.Path.Combine(root, "new"), guid, ready));

      // A check right before the exchange stops it, and the project stays as it was.
      WriteProject(there, guid, "old state");
      Fails(() => Replace(saved, store, guid, () => { throw new FailureException("ETS is running"); }), "ETS is running");
      Require(System.IO.File.ReadAllText(System.IO.Path.Combine(there, "data", "I")) == "old state");
      Require(!System.IO.Directory.Exists(System.IO.Path.Combine(store, ".P-02DF.xknxtmp")));

      // Another project with the ID, or this one under another ID, is never replaced.
      WriteProject(there, "61718e5e-f947-4c82-bb1b-d157a2f7ee21", "other project");
      Fails(() => Replace(saved, store, guid, ready), "another project with the ID P-02DF");
      Require(System.IO.File.ReadAllText(System.IO.Path.Combine(there, "data", "I")) == "other project");
      WriteProject(System.IO.Path.Combine(store, "P-0441"), guid, "copy");
      WriteProject(there, guid, "old state");
      Fails(() => Replace(saved, store, guid, ready), "this project as P-0441");
      System.IO.Directory.Delete(System.IO.Path.Combine(store, "P-0441"), true);

      // A project that takes the place during the run is put back and not replaced.
      Fails(() => Replace(saved, store, guid,
        () => WriteProject(there, "61718e5e-f947-4c82-bb1b-d157a2f7ee21", "other project")), "changed during the run");
      Require(System.IO.File.ReadAllText(System.IO.Path.Combine(there, "data", "I")) == "other project");
      Require(!System.IO.Directory.Exists(System.IO.Path.Combine(store, ".P-02DF.xknxtmp")));

      // A copy that changes before the exchange is not put there.
      WriteProject(there, guid, "old state");
      Fails(() => Replace(saved, store, guid,
        () => WriteProject(System.IO.Path.Combine(store, ".P-02DF.xknxtmp", "new"), "61718e5e-f947-4c82-bb1b-d157a2f7ee21", "")),
        "copy of the project changed");
      Fails(() => Replace(saved, store, guid,
        () => System.IO.Directory.Delete(System.IO.Path.Combine(store, ".P-02DF.xknxtmp", "new"), true)),
        "copy of the project changed");
      Require(System.IO.File.ReadAllText(System.IO.Path.Combine(there, "data", "I")) == "old state");
      Require(!System.IO.Directory.Exists(System.IO.Path.Combine(store, ".P-02DF.xknxtmp")));

      // An interrupted exchange of any project of the store stops it.
      var interrupted = System.IO.Path.Combine(store, ".P-0441.xknxtmp");
      System.IO.Directory.CreateDirectory(System.IO.Path.Combine(interrupted, "old"));
      System.IO.Directory.CreateDirectory(System.IO.Path.Combine(interrupted, "new"));
      Fails(() => Replace(saved, store, guid, ready), "export of P-0441 was interrupted");
      Fails(() => Add(saved, System.IO.Path.Combine(root, "store"), guid, ready), "export of P-0441 was interrupted");
      System.IO.Directory.Delete(interrupted, true);

      // A project of the store left as only "old" stops it; beside the project it is waste.
      System.IO.Directory.CreateDirectory(System.IO.Path.Combine(interrupted, "old"));
      Fails(() => Replace(saved, store, guid, ready), "export of P-0441 was interrupted");
      System.IO.Directory.Delete(interrupted, true);
      System.IO.Directory.CreateDirectory(System.IO.Path.Combine(store, ".P-02DF.xknxtmp", "old"));
      Require(Replace(saved, store, guid, ready));
      Require(!System.IO.Directory.Exists(System.IO.Path.Combine(store, ".P-02DF.xknxtmp")));

      // The ID in another spelling is the same ID.
      var lower = System.IO.Path.Combine(root, "lower");
      WriteProject(System.IO.Path.Combine(lower, "p-02df"), "61718e5e-f947-4c82-bb1b-d157a2f7ee21", "other project");
      Fails(() => Replace(saved, lower, guid, ready), "with the ID P-02DF");
      Fails(() => Add(saved, lower, guid, ready), "with the ID P-02DF");

      // Only a work folder in the store is left out of its fingerprint, not a folder it is in.
      var inside = System.IO.Path.Combine(root, "Migration.xknxtmp", "store");
      var empty = StoreFingerprint.Of(inside);
      WriteProject(System.IO.Path.Combine(inside, ".P-02DF.xknxtmp", "new"), guid, "new state");
      Require(StoreFingerprint.Of(inside) == empty);
      WriteProject(System.IO.Path.Combine(inside, "P-02DF"), guid, "old state");
      Require(StoreFingerprint.Of(inside).Contains(" files=2 "));
      // Also in a store inside it.
      WriteProject(System.IO.Path.Combine(inside, "Archive", ".P-0441.xknxtmp", "new"), guid, "new state");
      Require(StoreFingerprint.Of(inside).Contains(" files=2 "));

      // The two options differ in what they ask for.
      string ets, input, output, password, error;
      bool untested, keep, replace;
      Require(Ets6Arguments.ParseArgs(new[] { "ETS", "in.knxproj", "--keep-in-ets" },
        out ets, out input, out output, out password, out untested, out keep, out replace, out error) && keep && !replace);
      Require(Ets6Arguments.ParseArgs(new[] { "ETS", "in.knxproj", "--replace-in-ets" },
        out ets, out input, out output, out password, out untested, out keep, out replace, out error) && keep && replace);
    }
    finally
    {
      System.IO.Directory.Delete(root, true);
    }
  }

  private static void WriteProject(string folder, string guid, string state)
  {
    System.IO.Directory.CreateDirectory(System.IO.Path.Combine(folder, "data"));
    System.IO.File.WriteAllText(System.IO.Path.Combine(folder, "P"),
      "<?xml version=\"1.0\" encoding=\"utf-8\"?><Project><ProjInfo Name=\"House\" Guid=\"" + guid + "\" /></Project>");
    System.IO.File.WriteAllText(System.IO.Path.Combine(folder, "data", "I"), state);
  }

  private static string Add(string saved, string store, string guid, Action beforeMove)
  {
    bool replaced;
    string leftover;
    var id = ProjectStoreCopy.Put(saved, store, guid, false, beforeMove, out replaced, out leftover);
    Require(!replaced && leftover == null);
    return id;
  }

  private static bool Replace(string saved, string store, string guid, Action beforeMove)
  {
    bool replaced;
    string leftover;
    Require(ProjectStoreCopy.Put(saved, store, guid, true, beforeMove, out replaced, out leftover) == "P-02DF");
    Require(leftover == null);
    return replaced;
  }

  private static void Require(bool condition)
  {
    if (!condition) throw new Exception("Unexpected reflection result");
  }

  private static void Fails(Action action, string diagnostic)
  {
    try { action(); }
    catch (FailureException ex)
    {
      Require(ex.Message.Contains(diagnostic));
      return;
    }
    throw new Exception("Expected a discovery failure");
  }

  public sealed class Session { }
  public sealed class Licence { }
  public interface ICache<T>
  {
    T Get();
    void Set(T value);
  }
  public class abc<T> : ICache<T>
  {
    private T _value;
    public T Get() => _value;
    public void Set(T value) { _value = value; }
  }
  public abstract class AbstractCache<T> : abc<T> { }
  public class PrivateCache<T> : abc<T> { private PrivateCache() { } }
  public class DependencyCache<T> : abc<T> { public DependencyCache(object dependency) { } }
  public class WrongArgumentCache<T> : abc<string> { }
  public class TwoArgumentCache<T, U> : abc<T> { }
  public interface IMissing<T> { }
  public interface IAmbiguous<T> { }
  public class FirstCache<T> : IAmbiguous<T> { }
  public class SecondCache<T> : IAmbiguous<T> { }
  public interface IConstrained<T> { }
  public class ConstrainedCache<T> : IConstrained<T> where T : struct { }

  public class Selector
  {
    private (Licence, ushort) xyz() => (new Licence(), 123);
    private (Licence, uint) GetLicenseWithMaxDevice() => throw new Exception("Wrong return type");
    private (Licence, ushort) WithArgument(int value) => throw new Exception("Wrong arity");
    private static (Licence, ushort) Static() => throw new Exception("Static method");
    private (Licence, ushort) Generic<T>() => throw new Exception("Generic method");
  }
  public class MissingSelector
  {
    private (Licence, uint) GetLicenseWithMaxDevice() => throw new Exception("Wrong return type");
  }
  public class AmbiguousSelector
  {
    private (Licence, ushort) First() => default;
    private (Licence, ushort) Second() => default;
  }
  public class Constructors
  {
    public bool Flag { get; }
    public Constructors(bool flag, string value) { Flag = flag; }
    public Constructors(int number, string value) { }
  }
}
