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
    bool untested;
    var rest = new string[args.Length - 2];
    Array.Copy(args, 2, rest, 0, rest.Length);
    var parsed = args[1] == "ets5"
      ? Ets5Arguments.ParseArgs(rest, out ets, out input, out output, out password, out untested, out error)
      : Ets6Arguments.ParseArgs(rest, out ets, out input, out output, out password, out untested, out error);
    var bytes = System.Text.Encoding.UTF8.GetBytes(parsed ? password ?? "NONE" : "ERROR");
    using (var stdout = Console.OpenStandardOutput()) stdout.Write(bytes, 0, bytes.Length);
    return 0;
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
