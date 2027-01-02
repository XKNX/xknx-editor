using AppHost.ProjectModel;
using Knx.Ets.Common.Resources.Enumerations;
using Knx.Ets.Common.Resources;
using Knx.Ets.Common.Types.Enumerations;
using Knx.Ets.Common.Types.Exceptions;
using Knx.Ets.Common.Types.Interfaces;
using Knx.Ets.Common.Types.Strategies;
using Knx.Ets.Common.Types;
using Knx.Ets.Sdk.External;
using Knx.Ets.Sdk.MasterData;
using Knx.Ets.Sdk.Network;
using Knx.Ets.Sdk.PlugIn;
using Knx.Ets.Sdk.Reconstruction;
using Knx.Ets.Sdk.Templates;
using Knx.Ets.Sdk.UndoRedo;
using Knx.Ets.Sdk.UnifiedCatalog;
using Knx.Ets.Sdk.Usage;
using Microsoft.Win32;
using System.Collections.ObjectModel;
using System.Collections.Specialized;
using System.Collections;
using System.Globalization;
using System.Net;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.Serialization;
using System.Text.RegularExpressions;
using System.Windows.Documents;
using System.Windows.Markup;
using System.Windows;
using System.Xml.Linq;
using System.Xml;

namespace System.AddIn
{
    /// <summary>Marks the class of an app; the attribute is all that apps use of System.AddIn.</summary>
    [AttributeUsage(AttributeTargets.Class)]
    public sealed class AddInAttribute(string name) : Attribute
    {
        public string Name { get; } = name ?? throw new ArgumentNullException(nameof(name));
        public string? Description { get; set; }
        public string? Publisher { get; set; }
        public string? Version { get; set; }
    }
}

#nullable disable
#pragma warning disable CS0067, CS0108, CS0114, CS0169, CS0612, CS0618, CS0649, CS0660, CS0661, CS8632, SYSLIB0051
namespace Knx.Ets.Common.Resources.Enumerations
{
    public enum EtsBrushResource
    {
        Toolbar = 0,
        DataGridHeader = 1,
        DashboardNavigation = 2,
        TreeToolbar = 3,
        QuickActionsBackground = 4,
        SelectionBorder = 5,
        SelectionBackground = 6,
        SidebarTabBackground = 7,
    }

    public enum EtsImageResource
    {
        ProjectView = 0,
        TopologyView = 1,
        DeviceView = 2,
        GroupAddressView = 3,
        BuildingView = 4,
        Device = 5,
        DeviceBroken = 6,
        DeviceObject = 7,
        Building = 8,
        BuildingPart = 9,
        Floor = 10,
        Stairway = 11,
        Room = 12,
        Corridor = 13,
        Cabinet = 14,
        Trade = 15,
        GroupRangeMain = 16,
        GroupRangeMiddle = 17,
        GroupAddress = 18,
        Area = 19,
        Line = 20,
        LinePowerline = 21,
        LineIp = 22,
        New = 23,
        Print = 24,
        Undo = 25,
        Redo = 26,
        View = 27,
        Diagnostics = 28,
        Help = 29,
        Add = 30,
        Delete = 31,
        Download = 32,
        Import = 33,
        Export = 34,
        Cut = 35,
        Copy = 36,
        Paste = 37,
        SidebarSettings = 38,
        SidebarComments = 39,
        SidebarInformation = 40,
        SidebarIp = 41,
        BackboneTp = 42,
        BackboneIp = 43,
        AreaTp = 44,
        AreaIp = 45,
        AreaPl = 46,
        AreaRf = 47,
        LineTp = 48,
        LineRf = 49,
        Segment = 50,
        SegmentRf = 51,
        SegmentTp = 52,
        BusInterfaceUsb = 53,
        BusInterfaceIpRouting = 54,
        BusInterfaceTunneling = 55,
        Channel = 56,
        Folder = 57,
        Refresh = 58,
        BuildingFunction = 59,
        GroupRange = 60,
        DeviceParameter = 61,
        AreaIoT = 62,
        LineIoT = 63,
        SegmentIoT = 64,
    }
}

namespace Knx.Ets.Common.Resources
{
    using System.Windows.Media;
    using Brush = global::System.Windows.Media.Brush;

    public partial interface IEtsResources
    {
        Brush GetBrush(EtsBrushResource brushResource);
        string GetIconUriForBuildPart(string buildingPartType);
        string GetIconUriForSpaceByUsageId(string usageId);
        ImageSource GetImage(EtsImageResource imageResource);
    }
}

#nullable restore

#pragma warning restore

namespace Knx.Ets.Common.Types.Enumerations
{
    /// <summary>The kinds of functions of a building. The numbers are those of the master data, FT-0 and so on.</summary>
    public enum FunctionTypes
    {
        Custom = 0,
        SwitchableLight = 1,
        DimmableLight = 2,
        SunProtection = 3,
        HeatingRadiator = 4,
        HeatingFloor = 5,
    }
}

namespace Knx.Ets.Common.Types
{
    /// <summary>The numbers of properties of interface objects.</summary>
    public static class InterfaceObjectPropertyIds
    {
        public static byte PID_OBJECT_TYPE => 1;
        public static byte PID_MANUFACTURER_ID => 12;
        public static byte PID_PROGRAM_VERSION => 13;
        public static byte PID_HARDWARE_TYPE => 78;
    }
}

namespace Knx.Ets.Common.Types.Exceptions
{
    using System.Resources;

    /// <summary>
    /// The texts of exceptions. An app does not give the text itself, but a class with resources and the name of one of them.
    /// </summary>
    internal static class ExceptionText
    {
        public static string Of(Type? resources, string? name, object?[]? arguments = null) => Format(Find(resources, name ?? "") ?? name ?? "", arguments);
        public static string Of(System.Linq.Expressions.Expression<Func<string>>? text, object?[]? arguments = null) => Format(text?.Compile()() ?? "", arguments);

        private static string Format(string text, object?[]? arguments)
        {
            // A mistake in a text must not hide what it is about.
            try { return arguments is { Length: > 0 } ? string.Format(CultureInfo.CurrentCulture, text, arguments) : text; }
            catch (FormatException) { return text; }
        }

        private static string? Find(Type? resources, string name)
        {
            const BindingFlags Any = BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;
            if (resources == null || name.Length == 0) return null;
            try { if (resources.GetProperty(name, Any)?.GetValue(null) is string text) return text; }
            catch (TargetInvocationException) { }
            // Such a class knows where its texts are. One without this has them under its own name.
            var manager = resources.GetProperty("ResourceManager", Any)?.GetValue(null) as ResourceManager ?? new ResourceManager(resources);
            try { return manager.GetString(name, CultureInfo.CurrentUICulture); }
            catch (MissingManifestResourceException) { return null; }
        }
    }

    public abstract partial class ObjectModelException
    {
        internal ObjectModelException() { }
        internal ObjectModelException(string? text, Exception? innerException) : base(text, innerException) => Text = text;
        // An app makes exceptions of its own from it.
        protected ObjectModelException(Type resourceType, string messageResourceName) : this(ExceptionText.Of(resourceType, messageResourceName), (Exception?)null) { }
        protected ObjectModelException(Type resourceType, string messageResourceName, Exception innerException) : this(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        protected ObjectModelException(Type resourceType, string formatResourceName, params object[] arguments) : this(ExceptionText.Of(resourceType, formatResourceName, arguments), (Exception?)null) { }
        protected ObjectModelException(Exception innerException, Type resourceType, string formatResourceName, params object[] arguments) : this(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        /// <summary>What went wrong.</summary>
        internal string? Text { get; init; }
        public override string Message => string.IsNullOrEmpty(Text) ? GetType().Name : Text;
        public string LocalizedMessage => Message;
    }

    public sealed partial class CannotBuildUniqueNameException
    {
        public override string Message => base.Message;
    }

    public partial class SecurityValidationException
    {
        public override string ToString() => base.ToString();
    }

    public partial class SplitAndMergeValidationException
    {
        public override string ToString() => base.ToString();
    }

    public partial class ValidationResultException
    {
        public Enum? Result { get; internal init; }
    }

    public partial class UndoRedoMarkerException
    {
        public Reason ErrorReason { get; internal init; }
        public string LocalizedErrorReasonDescription => Message;
    }

    public sealed partial class ValueOutOfRangeException
    {
        public object? MinValue { get; internal init; }
        public object? MaxValue { get; internal init; }
        public IEnumerable<object> ValidValues { get; internal init; } = [];
    }
}

#nullable disable
#pragma warning disable CS0067, CS0108, CS0114, CS0169, CS0612, CS0618, CS0649, CS0660, CS0661, CS8632, SYSLIB0051
namespace Knx.Ets.Common.Types.Enumerations
{
    public enum Access
    {
        None = 0,
        Read = 1,
        ReadWrite = 2,
    }

    public enum AccessType
    {
        USB = 0,
        Tunneling = 1,
        Routing = 2,
        Internal = 3,
    }

    public enum AddressSpace
    {
        None = 0,
        Memory = 1,
        Property = 2,
    }

    public enum AddressTableFlavours
    {
        Undefined = 0,
        Bcu1 = 1,
        Bcu1PL = 2,
        SystemB = 3,
    }

    public enum ApplicationProgramIpConfig
    {
        Tool = 0,
        Custom = 1,
    }

    public enum ApplicationProgramType
    {
        ApplicationProgram = 0,
        PeiProgram = 1,
    }

    public enum BaseTypes
    {
        Value = 0,
        BinaryValue = 1,
    }

    public enum BuildingPartType
    {
        Building = 0,
        BuildingPart = 1,
        Floor = 2,
        Stairway = 3,
        Room = 4,
        Corridor = 5,
        DistributionBoard = 6,
    }

    public enum BusAccessType
    {
        Undefined = 0,
        Usb = 1,
        SerialPei16 = 2,
        SerialPei10 = 3,
        EiblibIp = 4,
        KnxIpTunneling = 5,
        KnxIpRouting = 6,
        KnxIpcEmiTl = 7,
        Management = 8,
    }

    public enum ColorSpace
    {
        RGB = 0,
        HSV = 1,
    }

    [global::System.SerializableAttribute] public enum ComObjectSecurityRequirements
    {
        None = 0,
        Auth = 1,
        AuthAndConf = 2,
    }

    public enum CompletionStatus : byte
    {
        Undefined = 0,
        Editing = 1,
        FinishedDesign = 2,
        FinishedCommissioning = 3,
        Tested = 4,
        Accepted = 5,
        Locked = 6,
    }

    public enum DeprecationStatus
    {
        Active = 0,
        Deprecated = 1,
        Removed = 2,
    }

    public enum Enable
    {
        Enabled = 0,
        Disabled = 1,
    }

    [global::System.FlagsAttribute] public enum EtsDataHandlerCapabilities
    {
        None = 0,
        AddDeleteDevice = 1,
        GroupCommunicationEvents = 2,
        GroupCommunicationLimits = 4,
        TransferParameters = 8,
        ProjectCheck = 16,
        Printing = 32,
    }

    public enum GroupAddressBehavior
    {
        DontCopy = 0,
        Keep = 1,
        CreateNewThisRange = 2,
        CreateNewInThisBuildingPart = 3,
    }

    [global::System.FlagsAttribute] public enum GroupAddressStyle : byte
    {
        TwoLevel = 0,
        ThreeLevel = 1,
        Free = 2,
    }

    public enum HorizontalAlignment
    {
        Left = 0,
        Middle = 1,
        Right = 2,
        Stretch = 3,
        Repeat = 4,
    }

    public enum IPAddressTypes
    {
        HostAddress = 0,
        GatewayAddress = 1,
        UnicastAddress = 2,
        BroadcastAddress = 3,
        MulticastAddress = 4,
        SubnetMask = 5,
    }

    public enum IPAddressVersions
    {
        IPv4 = 0,
        IPv6 = 1,
    }

    public enum ImportRestrictions
    {
        Own = 0,
        Any = 1,
        Group = 2,
    }

    public enum IpConfigAssignments
    {
        Auto = 0,
        Fixed = 1,
    }

    [global::System.SerializableAttribute] public enum IpRoutingBackboneSecurity
    {
        Auto = 0,
        On = 1,
        Off = 2,
    }

    public enum KnxCommunicationErrors
    {
        Ok = 0,
        DriverNotOpen = 1,
        WriteError = 2,
        InvalidMessage = 3,
        QueueOverflow = 4,
        UnexpectedError = 5,
    }

    public enum LdCtrlControlVariable
    {
        EnableSegmentWrite = 0,
        EnableVerifyOnWriteDirect = 1,
        EnableOptimisticWrite = 2,
        EnableMemoryAutoVerify = 3,
    }

    public enum LdCtrlMemAddrSpace
    {
        Standard = 0,
        User = 1,
        LCSlave = 2,
        LCFilter = 3,
    }

    public enum LoadProcedureStyle
    {
        DefaultProcedure = 0,
        ProductProcedure = 1,
        MergedProcedure = 2,
    }

    public enum ManagementModels
    {
        None = 0,
        Bcu1 = 1,
        Bcu2 = 2,
        BimM112 = 3,
        PropertyBased = 4,
        SystemB = 5,
    }

    public enum MemoryType
    {
        RAM = 0,
        EEPROM = 1,
        FLASH = 2,
        None = 3,
    }

    public enum NumberTypes
    {
        SignedInt = 0,
        UnsignedInt = 1,
    }

    public enum ObjectSize
    {
        Size1Bit = 0,
        Size2Bit = 1,
        Size3Bit = 2,
        Size4Bit = 3,
        Size5Bit = 4,
        Size6Bit = 5,
        Size7Bit = 6,
        Size1Byte = 7,
        Size2Bytes = 8,
        Size3Bytes = 9,
        Size4Bytes = 10,
        Size5Bytes = 11,
        Size6Bytes = 12,
        Size7Bytes = 13,
        Size8Bytes = 14,
        Size9Bytes = 15,
        Size10Bytes = 16,
        Size11Bytes = 17,
        Size12Bytes = 18,
        Size14Bytes = 19,
        LegacyVarData = 20,
        Size13Bytes = 21,
        Size15Bytes = 22,
        Size16Bytes = 23,
        Size17Bytes = 24,
        Size18Bytes = 25,
        Size19Bytes = 26,
        Size20Bytes = 27,
        Size21Bytes = 28,
        Size22Bytes = 29,
        Size23Bytes = 30,
        Size24Bytes = 31,
        Size25Bytes = 32,
        Size26Bytes = 33,
        Size27Bytes = 34,
        Size28Bytes = 35,
        Size29Bytes = 36,
        Size30Bytes = 37,
        Size31Bytes = 38,
        Size32Bytes = 39,
        Size33Bytes = 40,
        Size34Bytes = 41,
        Size35Bytes = 42,
        Size36Bytes = 43,
        Size37Bytes = 44,
        Size38Bytes = 45,
        Size39Bytes = 46,
        Size40Bytes = 47,
        Size41Bytes = 48,
        Size42Bytes = 49,
        Size43Bytes = 50,
        Size44Bytes = 51,
        Size45Bytes = 52,
        Size46Bytes = 53,
        Size47Bytes = 54,
        Size48Bytes = 55,
        Size49Bytes = 56,
        Size50Bytes = 57,
    }

    public enum ParameterTypeDateEncoding
    {
        DPT_11 = 0,
    }

    public enum ParameterTypeFloatEncoding
    {
        DPT_9 = 0,
        IEEE_754_Single = 1,
        IEEE_754_Double = 2,
    }

    public enum Priority
    {
        Low = 0,
        High = 1,
        Alert = 2,
    }

    public enum ProcedureType
    {
        Load = 0,
        Unload = 1,
    }

    public enum ProgramType
    {
        ApplicationProgram = 0,
        PeiProgram = 1,
    }

    public enum ProjectCheckSeverity
    {
        Error = 0,
        Warning = 1,
        Info = 2,
    }

    public enum ProjectEncoding
    {
        Us_Ascii = 0,
        Iso_8859_1 = 1,
        Iso_8859_2 = 2,
        Iso_8859_3 = 3,
        Iso_8859_4 = 4,
        Iso_8859_5 = 5,
        Iso_8859_6 = 6,
        Iso_8859_7 = 7,
        Iso_8859_8 = 8,
        Iso_8859_9 = 9,
        Iso_8859_10 = 10,
        Iso_8859_13 = 11,
        Iso_8859_15 = 12,
        Utf_8 = 13,
        SystemLanguage = 14,
    }

    public enum ProjectTracingLevels
    {
        Detailed = 1,
        None = 0,
        OperationUsed = 2,
    }

    public enum ProjectType
    {
        Apartment = 0,
        FamilyHouse = 1,
        Villa = 2,
        OtherResidential = 3,
        Hotel = 4,
        Airport = 5,
        OfficeBuilding = 6,
        Educational = 7,
        Leisure = 8,
        Entertainment = 9,
        PublicBuilding = 10,
        HealthCare = 11,
        OtherCommercial = 12,
        Manufacturer = 13,
        CityProject = 14,
        Transportation = 15,
        OtherOther = 16,
    }

    public enum PropType
    {
        PDT_CONTROL = 0,
        PDT_CHAR = 1,
        PDT_UNSIGNED_CHAR = 2,
        PDT_INT = 3,
        PDT_UNSIGNED_INT = 4,
        PDT_KNX_FLOAT = 5,
        PDT_DATE = 6,
        PDT_TIME = 7,
        PDT_LONG = 8,
        PDT_UNSIGNED_LONG = 9,
        PDT_FLOAT = 10,
        PDT_DOUBLE = 11,
        PDT_CHAR_BLOCK = 12,
        PDT_POLL_GROUP_SETTINGS = 13,
        PDT_SHORT_CHAR_BLOCK = 14,
        PDT_DATE_TIME = 15,
        PDT_VARIABLE_LENGTH = 16,
        PDT_GENERIC_01 = 17,
        PDT_GENERIC_02 = 18,
        PDT_GENERIC_03 = 19,
        PDT_GENERIC_04 = 20,
        PDT_GENERIC_05 = 21,
        PDT_GENERIC_06 = 22,
        PDT_GENERIC_07 = 23,
        PDT_GENERIC_08 = 24,
        PDT_GENERIC_09 = 25,
        PDT_GENERIC_10 = 26,
        PDT_GENERIC_11 = 27,
        PDT_GENERIC_12 = 28,
        PDT_GENERIC_13 = 29,
        PDT_GENERIC_14 = 30,
        PDT_GENERIC_15 = 31,
        PDT_GENERIC_16 = 32,
        PDT_GENERIC_17 = 33,
        PDT_GENERIC_18 = 34,
        PDT_GENERIC_19 = 35,
        PDT_GENERIC_20 = 36,
        PDT_UTF8 = 47,
        PDT_VERSION = 48,
        PDT_ALARM_INFO = 49,
        PDT_BINARY_INFORMATION = 50,
        PDT_BITSET8 = 51,
        PDT_BITSET16 = 52,
        PDT_ENUM8 = 53,
        PDT_SCALING = 54,
        PDT_NE_VL = 60,
        PDT_NE_FL = 61,
        PDT_FUNCTION = 62,
    }

    public enum RFDeviceMode
    {
        Ready = 0,
        Multi = 1,
    }

    public enum RFRxCapabilities
    {
        Ready = 0,
        ReadyFast = 1,
        Slow = 2,
    }

    public enum RFTxCapabilities
    {
        Ready = 0,
        ReadyFast = 1,
        ReadyFastSlow = 2,
    }

    public enum RegistrationStatus
    {
        Unregistered = 0,
        Registered = 1,
        Certified = 2,
        FutureUseNotRecommended = 3,
        FutureUseNotAllowed = 4,
    }

    [global::System.SerializableAttribute] public enum SecurityMode
    {
        Auto = 0,
        On = 1,
        Off = 2,
    }

    public enum SplitAndMergeEditRuleResults
    {
        NotLockedAsPartOfSplit = 0,
        LockedAsPartOfSplit = 1,
        LockedAsPartOfMaster = 2,
        NotLockedAsPartOfMaster = 3,
        NotLocked = 4,
    }

    public enum SplitObjectTypes
    {
        None = 0,
        Building = 1,
        Trade = 2,
        Topology = 3,
    }

    public enum SplitTypes
    {
        None = 0,
        Master = 1,
        Split = 2,
    }

    public enum TextParameterEncodingSelector
    {
        UseWindowsAnsiCodePage = 0,
        UseProjectCodePage = 1,
        UseTextParameterEncodingCodePage = 2,
    }

    public enum TimeUnits
    {
        Hours = 0,
        Minutes = 1,
        Seconds = 2,
        HundredMilliseconds = 3,
        TenMilliseconds = 4,
        Milliseconds = 5,
        PackedSecondsAndMilliseconds = 6,
        PackedDaysHoursMinutesAndSeconds = 7,
        PackedMinutesSecondsAndMilliseconds = 8,
    }

    public enum ToDoItemStatus
    {
        Open = 0,
        Accomplished = 1,
    }

    public enum TypeFloatUiHint
    {
        Slider = 0,
    }

    public enum TypeNumberUiHint
    {
        Slider = 0,
        CheckBox = 1,
        ProgressBar = 2,
    }

    public enum TypeRestrictionUiHint
    {
        Text = 0,
        DropDown = 1,
        Buttons = 2,
        Segmented = 3,
    }

    public enum UiHint
    {
        None = 0,
        Time_ss = 1,
        Time_ssf = 2,
        Time_ssff = 3,
        Time_ssfff = 4,
        Time_dhh = 5,
        Time_dhhmm = 6,
        Time_dhhmmss = 7,
        Time_hhmm = 8,
        Time_hhmmss = 9,
        Time_hhmmssf = 10,
        Time_hhmmssff = 11,
        Time_hhmmssfff = 12,
        Duration_hhmm = 13,
        Duration_hhmmss = 14,
        Duration_hhmmssf = 15,
        Duration_hhmmssff = 16,
        Duration_hhmmssfff = 17,
        Slider = 18,
        CheckBox = 19,
        Time_mmss = 20,
        Time_mmssf = 21,
        Time_mmssff = 22,
        Time_mmssfff = 23,
        Duration_mmss = 24,
        Duration_mmssf = 25,
        Duration_mmssff = 26,
        Duration_mmssfff = 27,
    }
}

namespace Knx.Ets.Common.Types.Exceptions
{
    public partial class BadPluginException : ObjectModelException
    {
        public BadPluginException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public BadPluginException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public BadPluginException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public BadPluginException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal BadPluginException() { }
    }

    public sealed partial class CannotBuildUniqueNameException : ObjectModelException
    {
        public CannotBuildUniqueNameException(Type resourceType, Exception innerException, string format, params Object[] arguments) : base(ExceptionText.Of(resourceType, format, arguments), innerException) { }
        public CannotBuildUniqueNameException(Type resourceType, string message) : base(ExceptionText.Of(resourceType, message), null) { }
        public CannotBuildUniqueNameException(Type resourceType, string message, Exception innerException) : base(ExceptionText.Of(resourceType, message), innerException) { }
        public CannotBuildUniqueNameException(Type resourceType, string format, params Object[] arguments) : base(ExceptionText.Of(resourceType, format, arguments), null) { }
        internal CannotBuildUniqueNameException() { }
    }

    public partial class CompatibilityNotEnabledException : ObjectModelException
    {
        public CompatibilityNotEnabledException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public CompatibilityNotEnabledException(global::System.Linq.Expressions.Expression<Func<string>> generatedResourceGetter) : base(ExceptionText.Of(generatedResourceGetter), null) { }
        public CompatibilityNotEnabledException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public CompatibilityNotEnabledException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public CompatibilityNotEnabledException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal CompatibilityNotEnabledException() { }
    }

    public partial class ContainerInvalidException : ObjectModelException
    {
        public ContainerInvalidException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public ContainerInvalidException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public ContainerInvalidException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public ContainerInvalidException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal ContainerInvalidException() { }
    }

    public partial class DeniedByPluginException : ObjectModelException
    {
        public DeniedByPluginException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public DeniedByPluginException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public DeniedByPluginException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public DeniedByPluginException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal DeniedByPluginException() { }
    }

    public partial class DeviceBrokenException : ObjectModelException
    {
        public DeviceBrokenException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public DeviceBrokenException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public DeviceBrokenException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public DeviceBrokenException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal DeviceBrokenException() { }
    }

    public partial class DeviceLockedForEditingException : ObjectModelException
    {
        public DeviceLockedForEditingException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public DeviceLockedForEditingException(global::System.Linq.Expressions.Expression<Func<string>> generatedResourceGetter, params Object[] args) : base(ExceptionText.Of(generatedResourceGetter, args), null) { }
        public DeviceLockedForEditingException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public DeviceLockedForEditingException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public DeviceLockedForEditingException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal DeviceLockedForEditingException() { }
    }

    public partial class DeviceNotAddedPluginHandlerFailedException : ObjectModelException
    {
        public DeviceNotAddedPluginHandlerFailedException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public DeviceNotAddedPluginHandlerFailedException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public DeviceNotAddedPluginHandlerFailedException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public DeviceNotAddedPluginHandlerFailedException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal DeviceNotAddedPluginHandlerFailedException() { }
    }

    public partial class DevicePluginAlreadyInUseException : ObjectModelException
    {
        public DevicePluginAlreadyInUseException(Exception innerException, Type resourceType, string formatResourceName, string deviceInfo, string productInfo, string manufacturerInfo, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) {  DeviceInfo = deviceInfo;  ProductInfo = productInfo;  ManufacturerInfo = manufacturerInfo; }
        public DevicePluginAlreadyInUseException(Type resourceType, string messageResourceName, Exception innerException, string deviceInfo, string productInfo, string manufacturerInfo) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) {  DeviceInfo = deviceInfo;  ProductInfo = productInfo;  ManufacturerInfo = manufacturerInfo; }
        public DevicePluginAlreadyInUseException(Type resourceType, string formatResourceName, Object[] arguments, string deviceInfo, string productInfo, string manufacturerInfo) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) {  DeviceInfo = deviceInfo;  ProductInfo = productInfo;  ManufacturerInfo = manufacturerInfo; }
        public DevicePluginAlreadyInUseException(Type resourceType, string messageResourceName, string deviceInfo, string productInfo, string manufacturerInfo) : base(ExceptionText.Of(resourceType, messageResourceName), null) {  DeviceInfo = deviceInfo;  ProductInfo = productInfo;  ManufacturerInfo = manufacturerInfo; }
        public string DeviceInfo { get; internal init; }
        public string ManufacturerInfo { get; internal init; }
        public string ProductInfo { get; internal init; }
        internal DevicePluginAlreadyInUseException() { }
    }

    public partial class DifferentHashException : ObjectModelException
    {
        public DifferentHashException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public DifferentHashException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public DifferentHashException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public DifferentHashException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal DifferentHashException() { }
    }

    public partial class DifferentMediumTypesException : ObjectModelException
    {
        public DifferentMediumTypesException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public DifferentMediumTypesException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public DifferentMediumTypesException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public DifferentMediumTypesException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal DifferentMediumTypesException() { }
    }

    public partial class ErrorMessageNotFoundException : Exception
    {
        public ErrorMessageNotFoundException(string formatString, params Object[] arguments) : base(ExceptionText.Of(null, formatString, arguments), null) { }
        internal ErrorMessageNotFoundException() { }
    }

    public partial class Ets4MyProductsNotSupportedYetException : Exception
    {
        public Ets4MyProductsNotSupportedYetException(string message) : base(ExceptionText.Of(null, message), null) { }
        internal Ets4MyProductsNotSupportedYetException() { }
    }

    public partial class FeatureNotSupportedException : ObjectModelException
    {
        public FeatureNotSupportedException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public FeatureNotSupportedException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public FeatureNotSupportedException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public FeatureNotSupportedException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal FeatureNotSupportedException() { }
    }

    public partial class GroupAddressWithAdressZeroException : ObjectModelException
    {
        public GroupAddressWithAdressZeroException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public GroupAddressWithAdressZeroException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public GroupAddressWithAdressZeroException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public GroupAddressWithAdressZeroException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal GroupAddressWithAdressZeroException() { }
    }

    public partial class GroupAddressWithSet16BitIsCreatedAndHide16BitGroupsFromLegacyPluginsException : ObjectModelException
    {
        public GroupAddressWithSet16BitIsCreatedAndHide16BitGroupsFromLegacyPluginsException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public GroupAddressWithSet16BitIsCreatedAndHide16BitGroupsFromLegacyPluginsException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public GroupAddressWithSet16BitIsCreatedAndHide16BitGroupsFromLegacyPluginsException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public GroupAddressWithSet16BitIsCreatedAndHide16BitGroupsFromLegacyPluginsException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal GroupAddressWithSet16BitIsCreatedAndHide16BitGroupsFromLegacyPluginsException() { }
    }

    public partial class GroupAddressWithSet16BitOnPowerlineDeviceException : ObjectModelException
    {
        public GroupAddressWithSet16BitOnPowerlineDeviceException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public GroupAddressWithSet16BitOnPowerlineDeviceException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public GroupAddressWithSet16BitOnPowerlineDeviceException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public GroupAddressWithSet16BitOnPowerlineDeviceException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal GroupAddressWithSet16BitOnPowerlineDeviceException() { }
    }

    public partial class IdenticalPathForProjectAndProductStoreException : Exception
    {
        public IdenticalPathForProjectAndProductStoreException(string message) : base(ExceptionText.Of(null, message), null) { }
        internal IdenticalPathForProjectAndProductStoreException() { }
    }

    public partial class InvalidArgumentException : ObjectModelException
    {
        public InvalidArgumentException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public InvalidArgumentException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public InvalidArgumentException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public InvalidArgumentException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal InvalidArgumentException() { }
    }

    [global::System.SerializableAttribute] public partial class InvalidExportCertificateException : Exception
    {
        public InvalidExportCertificateException() : base(null, null) { }
    }

    public sealed partial class InvalidGroupAddressImportDataException : ObjectModelException
    {
        public InvalidGroupAddressImportDataException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public InvalidGroupAddressImportDataException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public InvalidGroupAddressImportDataException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public InvalidGroupAddressImportDataException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal InvalidGroupAddressImportDataException() { }
    }

    public sealed partial class InvalidPasswordException : ObjectModelException
    {
        public InvalidPasswordException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public InvalidPasswordException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public InvalidPasswordException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public InvalidPasswordException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal InvalidPasswordException() { }
    }

    public partial class IpConstraintViolationException : ObjectModelException
    {
        public IpConstraintViolationException(IpConstraintResult result) : base(ExceptionText.Of(null, result.ToString()), null) {  Reason = result; }
        public IpConstraintViolationException(IpConstraintResult result, params Object[] arguments) : base(ExceptionText.Of(null, result.ToString(), arguments), null) {  Reason = result; }
        public IpConstraintResult Reason { get; internal init; }
        internal IpConstraintViolationException() { }
    }

    public partial class KnxCommunicationException : ObjectModelException
    {
        public KnxCommunicationException(KnxCommunicationErrors knxCommunicationError, Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, knxCommunicationError.ToString(), arguments), innerException) {  ErrorReason = knxCommunicationError; }
        public KnxCommunicationException(KnxCommunicationErrors knxCommunicationError, Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, knxCommunicationError.ToString()), null) {  ErrorReason = knxCommunicationError; }
        public KnxCommunicationException(KnxCommunicationErrors knxCommunicationError, Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, knxCommunicationError.ToString()), innerException) {  ErrorReason = knxCommunicationError; }
        public KnxCommunicationException(KnxCommunicationErrors knxCommunicationError, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, knxCommunicationError.ToString(), arguments), null) {  ErrorReason = knxCommunicationError; }
        public KnxCommunicationErrors ErrorReason { get; internal init; }
        internal KnxCommunicationException() { }
    }

    public partial class MaxNestingLevelReachedException : ObjectModelException
    {
        public MaxNestingLevelReachedException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public MaxNestingLevelReachedException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public MaxNestingLevelReachedException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public MaxNestingLevelReachedException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal MaxNestingLevelReachedException() { }
    }

    public sealed partial class MissingRequiredValueException : ObjectModelException
    {
        public MissingRequiredValueException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public MissingRequiredValueException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public MissingRequiredValueException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public MissingRequiredValueException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal MissingRequiredValueException() { }
    }

    public sealed partial class NotAllowedByLicensingException : ObjectModelException
    {
        public NotAllowedByLicensingException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public NotAllowedByLicensingException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public NotAllowedByLicensingException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public NotAllowedByLicensingException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal NotAllowedByLicensingException() { }
    }

    public partial class NotSupportedByDeviceException : ObjectModelException
    {
        public NotSupportedByDeviceException(Exception innerException, Type resourceType, string formatResourceName, Object[] arguments, NotSupportedByDeviceException.ErrorReason reason) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) {  Reason = reason; }
        public NotSupportedByDeviceException(Type resourceType, string messageResourceName, NotSupportedByDeviceException.ErrorReason reason) : base(ExceptionText.Of(resourceType, messageResourceName), null) {  Reason = reason; }
        public NotSupportedByDeviceException(Type resourceType, string messageResourceName, Exception innerException, NotSupportedByDeviceException.ErrorReason reason) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) {  Reason = reason; }
        public NotSupportedByDeviceException(Type resourceType, string formatResourceName, Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        public NotSupportedByDeviceException(Type resourceType, string formatResourceName, Object[] arguments, NotSupportedByDeviceException.ErrorReason reason) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) {  Reason = reason; }
        public NotSupportedByDeviceException.ErrorReason Reason { get; internal init; }
        internal NotSupportedByDeviceException() { }
        public enum ErrorReason
        {
            OnlyCouplersSupportAddressZero = 0,
            DeviceDoesNotSupportAdditionalDeviceAddresses = 1,
            CouplerAddressZeroHarmIpRestrictions = 2,
            NotEnoughFreeAddressesForNecessaryAdditionalAddresses = 3,
            CannotParkInternalAdditionalAddress = 4,
        }
    }

    public abstract partial class ObjectModelException : Exception
    {
    }

    public partial class ObjectSizeMismatchException : ObjectModelException
    {
        public ObjectSizeMismatchException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public ObjectSizeMismatchException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public ObjectSizeMismatchException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public ObjectSizeMismatchException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal ObjectSizeMismatchException() { }
    }

    public sealed partial class OperationValidationResultException : ObjectModelException
    {
        public OperationValidationResultException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public OperationValidationResultException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public OperationValidationResultException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public OperationValidationResultException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal OperationValidationResultException() { }
    }

    public partial class ParameterValidationException : Exception
    {
        public ParameterValidationException(string message) : base(ExceptionText.Of(null, message), null) { }
        internal ParameterValidationException() { }
    }

    public partial class PluginErrorException : ObjectModelException
    {
        public PluginErrorException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public PluginErrorException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public PluginErrorException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public PluginErrorException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal PluginErrorException() { }
    }

    public partial class PluginInstallationException : ObjectModelException
    {
        public PluginInstallationException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public PluginInstallationException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public PluginInstallationException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public PluginInstallationException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal PluginInstallationException() { }
    }

    public partial class ProjectIntegrityInvalidException : ObjectModelException
    {
        public ProjectIntegrityInvalidException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public ProjectIntegrityInvalidException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public ProjectIntegrityInvalidException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public ProjectIntegrityInvalidException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal ProjectIntegrityInvalidException() { }
    }

    public sealed partial class ReferencedElementMissingException : ObjectModelException
    {
        public ReferencedElementMissingException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public ReferencedElementMissingException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public ReferencedElementMissingException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public ReferencedElementMissingException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal ReferencedElementMissingException() { }
    }

    public partial class RestorePointCannotBeRestoredException : ObjectModelException
    {
        public RestorePointCannotBeRestoredException(global::System.Linq.Expressions.Expression<Func<string>> generatedResourceGetter) : base(ExceptionText.Of(generatedResourceGetter), null) { }
        internal RestorePointCannotBeRestoredException() { }
    }

    public partial class RestoreProjectBackupFailedException : ObjectModelException
    {
        public RestoreProjectBackupFailedException(global::System.Linq.Expressions.Expression<Func<string>> generatedResourceGetter) : base(ExceptionText.Of(generatedResourceGetter), null) { }
        internal RestoreProjectBackupFailedException() { }
    }

    public partial class RfConstraintViolationException : ObjectModelException
    {
        public RfConstraintViolationException(RfConstraintResult result) : base(ExceptionText.Of(null, result.ToString()), null) { }
        public RfConstraintViolationException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        internal RfConstraintViolationException() { }
    }

    public partial class SecurityValidationException : ObjectModelException
    {
        internal SecurityValidationException() { }
    }

    public partial class SegmentCouplerConstraintViolationException : ObjectModelException
    {
        public SegmentCouplerConstraintViolationException(SegmentCouplerConstraintResult result) : base(ExceptionText.Of(null, result.ToString()), null) {  Reason = result; }
        public SegmentCouplerConstraintViolationException(SegmentCouplerConstraintResult result, params Object[] arguments) : base(ExceptionText.Of(null, result.ToString(), arguments), null) {  Reason = result; }
        public SegmentCouplerConstraintResult Reason { get; internal init; }
        internal SegmentCouplerConstraintViolationException() { }
    }

    public partial class SplitAndMergeValidationException : ObjectModelException
    {
        public SplitAndMergeValidationException(SplitAndMergeValidationException.SplitAndMergeReason reason, Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, reason.ToString(), arguments), innerException) { }
        public SplitAndMergeValidationException(SplitAndMergeValidationException.SplitAndMergeReason reason, Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, reason.ToString()), null) { }
        public SplitAndMergeValidationException(SplitAndMergeValidationException.SplitAndMergeReason reason, Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, reason.ToString()), innerException) { }
        public SplitAndMergeValidationException(SplitAndMergeValidationException.SplitAndMergeReason reason, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, reason.ToString(), arguments), null) { }
        internal SplitAndMergeValidationException() { }
        public enum SplitAndMergeReason
        {
            NotAllowedBySplitAndMerge = 0,
        }
    }

    public partial class UndoRedoMarkerException : ObjectModelException
    {
        public UndoRedoMarkerException(UndoRedoMarkerException.Reason reason, Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, reason.ToString(), arguments), innerException) {  ErrorReason = reason; }
        public UndoRedoMarkerException(UndoRedoMarkerException.Reason reason, Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, reason.ToString()), null) {  ErrorReason = reason; }
        public UndoRedoMarkerException(UndoRedoMarkerException.Reason reason, Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, reason.ToString()), innerException) {  ErrorReason = reason; }
        public UndoRedoMarkerException(UndoRedoMarkerException.Reason reason, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, reason.ToString(), arguments), null) {  ErrorReason = reason; }
        internal UndoRedoMarkerException() { }
        public enum Reason
        {
            MarkerClosed = 0,
            UnknownMarker = 1,
            DescendantMarkerPending = 2,
            UndoManagerDisabled = 3,
        }
    }

    public partial class UnsupportedFormatException : ObjectModelException
    {
        public UnsupportedFormatException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public UnsupportedFormatException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public UnsupportedFormatException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public UnsupportedFormatException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal UnsupportedFormatException() { }
    }

    public partial class ValidationResultException : ObjectModelException
    {
        public ValidationResultException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public ValidationResultException(global::System.Linq.Expressions.Expression<Func<string>> generatedResourceGetter, params Object[] args) : base(ExceptionText.Of(generatedResourceGetter, args), null) { }
        public ValidationResultException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public ValidationResultException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public ValidationResultException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal ValidationResultException() { }
    }

    public sealed partial class ValueNotUniqueException : ObjectModelException
    {
        public ValueNotUniqueException(Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) { }
        public ValueNotUniqueException(Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) { }
        public ValueNotUniqueException(Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) { }
        public ValueNotUniqueException(Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) { }
        internal ValueNotUniqueException() { }
    }

    public sealed partial class ValueOutOfRangeException : ObjectModelException
    {
        public ValueOutOfRangeException(IEnumerable<Object> validValues, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) {  ValidValues = validValues; }
        public ValueOutOfRangeException(Object minValue, Object maxValue, Exception innerException, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), innerException) {  MinValue = minValue;  MaxValue = maxValue; }
        public ValueOutOfRangeException(Object minValue, Object maxValue, Type resourceType, string messageResourceName) : base(ExceptionText.Of(resourceType, messageResourceName), null) {  MinValue = minValue;  MaxValue = maxValue; }
        public ValueOutOfRangeException(Object minValue, Object maxValue, Type resourceType, string messageResourceName, Exception innerException) : base(ExceptionText.Of(resourceType, messageResourceName), innerException) {  MinValue = minValue;  MaxValue = maxValue; }
        public ValueOutOfRangeException(Object minValue, Object maxValue, Type resourceType, string formatResourceName, params Object[] arguments) : base(ExceptionText.Of(resourceType, formatResourceName, arguments), null) {  MinValue = minValue;  MaxValue = maxValue; }
        internal ValueOutOfRangeException() { }
    }

    public partial class ZombieException : ObjectModelException
    {
        public ZombieException(string objectDescription) : base(ExceptionText.Of(null, objectDescription), null) { }
        internal ZombieException() { }
    }
}

namespace Knx.Ets.Common.Types.Interfaces
{
    public partial interface IProjectTag : IEquatable<IProjectTag>
    {
        string Color { get; set; }
        string Label { get; set; }
    }

    public partial interface IRedoMarker
    {
        string Description { get; }
        DateTime Timestamp { get; }
    }

    public partial interface IUndoMarker
    {
        string Description { get; }
        DateTime Timestamp { get; }
    }
}

namespace Knx.Ets.Common.Types.Strategies
{
    public enum AddressAllocations
    {
        FirstFree = 0,
        Append = 1,
        StartWith = 2,
        WithOffset = 3,
        LastFree = 4,
    }
}

namespace Knx.Ets.Common.Types
{
    [global::System.ObsoleteAttribute("Creating new Plugins is deprecated")] public partial class CheckProjectReportEntry
    {
        internal CheckProjectReportEntry() { }
    }

    [global::System.ObsoleteAttribute("Creating new Plugins is deprecated")] public partial class ContextMenuItemInfo
    {
        internal ContextMenuItemInfo() { }
    }

    [global::System.ObsoleteAttribute("Creating new Plugins is deprecated")] public partial class CustomDeviceReportParameterInfo
    {
        internal CustomDeviceReportParameterInfo() { }
        public enum InfoTypes
        {
            LabelValue = 0,
            ChannelHeader = 1,
            PageHeader = 2,
        }
    }

    public partial struct GroupAddressValue : IEquatable<GroupAddressValue>, IFormattable
    {
    }

    public partial struct IPConfig
    {
    }

    public partial interface IUndoableOperation
    {
        void Redo();
        void Undo();
        string LocalizedDescription { get; }
    }

    public partial struct IndividualAddressValue
    {
    }

    public enum IpConstraintResult
    {
        Ok = 0,
        DeviceIsNotACoupler = 1,
        NoCouplersRoutersAllowedInIpLines = 2,
        IpRouterRequiresIpBackboneLine = 3,
        IpRouterRequiresIpMainLine = 4,
        AreaCouplerIsPresent = 5,
        NoAreaCouplerAllowedIfIpRouterExistInArea = 6,
        NoIpRouterAllowedIfNonIpLineCouplerExistsInArea = 7,
        NoLineCouplerAllowedIfIpLineCouplerExistsInArea = 8,
        AddressZeroInUse = 9,
        DeviceIsNotInLine = 10,
        OnlyRouterAreAllowedInBackboneOrMainLine = 11,
        WorldCouplerOnlyWhenBackboneIsTp = 12,
        SubSegmentCannotContainCouplerWithAddress0 = 13,
    }

    public partial struct LabelValuePair
    {
    }

    public partial struct MacAddress
    {
    }

    public enum OnlineOperationLoadUnloadType
    {
        None = 0,
        All = 1,
        PhysicalAddress = 2,
        PhysicalAddressOverwrite = 3,
        Application = 4,
        Partial = 5,
        ParameterAndGroupAddresses = 6,
        Parameters = 7,
        GroupAddresses = 8,
    }

    public enum OnlineOperationState
    {
        Waiting = 0,
        Running = 1,
        Finished = 2,
        Canceled = 3,
        Failed = 4,
        Canceling = 5,
    }

    public enum OnlineOperationType
    {
        LoadDevice = 0,
        UnloadDevice = 1,
        DeviceInfo = 2,
        ResetDevice = 3,
        CompareDevice = 4,
        ReadDevice = 5,
        Scripted = 6,
        ReadGroupAddressValues = 7,
        WriteGroupAddressValues = 8,
        FirmwareUpdate = 9,
    }

    public delegate void ProjectClosingHandler(bool modifiedSinceOpened);

    public delegate void ProjectOpenedHandler();

    public enum ProjectTracingMode
    {
        Professional = 0,
        Inside = 1,
        Tablet = 2,
    }

    public static partial class PropTypeExtension
    {
    }

    public partial struct Range : IEquatable<Range>, IFormattable
    {
    }

    public enum RfConstraintResult
    {
        Ok = 0,
        DeviceIsNotACoupler = 1,
        AddressZeroInUse = 2,
        CouplerOnlyAllowedInMainLine = 3,
    }

    public enum SegmentCouplerConstraintResult
    {
        CouplerAddressZeroOnlyInMainSegmentAllowed = 0,
        CouplerAddressNonZeroOnlyInSubSegmentAllowed = 1,
        OnlyOneUnparkedCouplerInSegmentAllowed = 2,
    }

    public abstract partial class UndoableOperation : IRedoMarker, IUndoMarker, IUndoableOperation
    {
        public abstract void Redo();
        public abstract void Undo();
        public abstract string Description { get; set; }
        public abstract string LocalizedDescription { get; set; }
    }
}

#nullable restore

#pragma warning restore

namespace Knx.Ets.Common.Types
{
    public partial class CheckProjectReportEntry
    {
        public CheckProjectReportEntry(object? causingObject, ProjectCheckSeverity severity, string text) => (CausingObject, Severity, Text) = (causingObject, severity, text);
        public CheckProjectReportEntry(object? causingObject, ProjectCheckSeverity severity, string format, params object?[] args) : this(causingObject, severity, string.Format(CultureInfo.CurrentCulture, format, args)) { }
        public object? CausingObject { get; }
        public ProjectCheckSeverity Severity { get; }
        public string Text { get; } = "";
    }

    public partial class ContextMenuItemInfo
    {
        public ContextMenuItemInfo(string label, string uniqueIdentifier, string? toolTipText = null, Uri? menuIconUri = null) =>
            (Label, UniqueIdentifier, ToolTipText, MenuIconUri) = (label, uniqueIdentifier, toolTipText, menuIconUri);
        public string Label { get; } = "";
        public string UniqueIdentifier { get; } = "";
        public string? ToolTipText { get; }
        public Uri? MenuIconUri { get; }
    }

    public partial class CustomDeviceReportParameterInfo
    {
        public CustomDeviceReportParameterInfo(InfoTypes infoType, string label, object? value) : this(infoType, label, value, "") { }
        public CustomDeviceReportParameterInfo(InfoTypes infoType, string label, object? value, string suffixText) => (InfoType, Label, Value, SuffixText) = (infoType, label, value, suffixText);
        public static CustomDeviceReportParameterInfo CreateChannelHeader(string label) => new(InfoTypes.ChannelHeader, label, null);
        public static CustomDeviceReportParameterInfo CreatePageHeader(string label) => new(InfoTypes.PageHeader, label, null);
        public static CustomDeviceReportParameterInfo CreateLabelValue(string label, object? value) => new(InfoTypes.LabelValue, label, value);
        public static CustomDeviceReportParameterInfo CreateLabelValue(string label, object? value, string suffixText) => new(InfoTypes.LabelValue, label, value, suffixText);
        public InfoTypes InfoType { get; }
        public bool IsChannelHeader => InfoType == InfoTypes.ChannelHeader;
        public bool IsPageHeader => InfoType == InfoTypes.PageHeader;
        public string Label { get; } = "";
        public string SuffixText { get; } = "";
        public object? Value { get; }
        public string ValueAsString => Convert.ToString(Value, CultureInfo.CurrentCulture) ?? "";
    }
}

namespace Knx.Ets.Common.Types
{
    using System.ComponentModel;

    /// <summary>What the generated types throw where nothing has been written yet. No part of the SDK.</summary>
    [EditorBrowsable(EditorBrowsableState.Never)]
    public static class SdkGap
    {
        private static readonly HashSet<string> Seen = [];

        /// <summary>Raised once for each member that an app has missed.</summary>
        public static event Action<string>? Missed;

        public static Exception Missing(string member)
        {
            bool isNew;
            lock (Seen) isNew = Seen.Add(member);
            if (isNew) Missed?.Invoke(member);
            return new NotImplementedException($"{member} is not implemented.");
        }
    }
}

// Addresses and other small values of KNX.

namespace Knx.Ets.Common.Types
{
    internal static partial class AddressText
    {
        /// <summary>A number, plain or with one of the prefixes of hexadecimal ones.</summary>
        public static bool Number(string s, out ushort n)
        {
            s = s.Trim();
            var hex = s.StartsWith("0x", StringComparison.OrdinalIgnoreCase) ? s[2..] : s.StartsWith('$') ? s[1..] : null;
            return hex != null ? ushort.TryParse(hex, NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out n) : ushort.TryParse(s, NumberStyles.None, CultureInfo.InvariantCulture, out n);
        }

        /// <summary>The numbers between the delimiters of 1/2/3.</summary>
        public static int[]? Parts(string? s, int count)
        {
            var m = Split().Split(s?.Trim() ?? "");
            return m.Length == count && m.All(p => p.Length is > 0 and < 6 && p.All(char.IsAsciiDigit)) ? [.. m.Select(p => int.Parse(p, CultureInfo.InvariantCulture))] : null;
        }

        [GeneratedRegex(@"\s*[/.,;:\-\\ ]\s*")] private static partial Regex Split();

        public static string Hex(ushort n, string prefix, bool upper) => prefix + n.ToString(upper ? "X4" : "x4", CultureInfo.InvariantCulture);
    }

    public partial struct GroupAddressValue
    {
        private readonly ushort _address;

        public GroupAddressValue(ushort address) => _address = address;
        public GroupAddressValue(ushort mainPart, ushort subPart)
        {
            ArgumentOutOfRangeException.ThrowIfGreaterThan(mainPart, (ushort)31);
            ArgumentOutOfRangeException.ThrowIfGreaterThan(subPart, (ushort)2047);
            _address = (ushort)(mainPart << 11 | subPart);
        }
        public GroupAddressValue(ushort mainPart, ushort middlePart, ushort subPart)
        {
            ArgumentOutOfRangeException.ThrowIfGreaterThan(mainPart, (ushort)31);
            ArgumentOutOfRangeException.ThrowIfGreaterThan(middlePart, (ushort)7);
            ArgumentOutOfRangeException.ThrowIfGreaterThan(subPart, (ushort)255);
            _address = (ushort)(mainPart << 11 | middlePart << 8 | subPart);
        }
        public GroupAddressValue(string addressString) => _address = Parse(addressString)._address;

        public static string DefaultFormatProvider { get; set; } = "G3";
        private static char _prefix = '$';
        public static char DefaultHexPrefix { get => _prefix; set => _prefix = value is '$' or 'x' or 'X' ? value : throw new ArgumentException("The prefix is not valid.", nameof(value)); }
        public static GroupAddressValue Empty => default;

        public ushort Address => _address;
        public ushort MainGroupAddress => (ushort)(_address >> 11);
        public ushort MiddleGroupAddress => (ushort)(_address >> 8 & 7);
        public ushort ThreeLevelSubGroupAddress => (ushort)(_address & 255);
        public ushort TwoLevelSubGroupAddress => (ushort)(_address & 2047);
        public string ThreeLevelString => $"{MainGroupAddress}/{MiddleGroupAddress}/{ThreeLevelSubGroupAddress}";
        public string TwoLevelString => $"{MainGroupAddress}/{TwoLevelSubGroupAddress}";
        public string NumericString => _address.ToString(CultureInfo.InvariantCulture);
        public string UpperCaseHexString => AddressText.Hex(_address, "", true);
        public string LowerCaseHexString => AddressText.Hex(_address, "", false);

        /// <summary>The last part of the address in that style.</summary>
        public ushort AddressValue(GroupAddressStyle style) => style switch
        {
            GroupAddressStyle.ThreeLevel => ThreeLevelSubGroupAddress,
            GroupAddressStyle.TwoLevel => TwoLevelSubGroupAddress,
            _ => _address,
        };

        internal string ToString(GroupAddressStyle style) => ToString(style switch { GroupAddressStyle.ThreeLevel => "G3", GroupAddressStyle.TwoLevel => "G2", _ => "G1" });
        public override string ToString() => ToString(DefaultFormatProvider);
        public string ToString(string? format) => format switch
        {
            null or "" or "G1" or "G" => NumericString,
            "G2" => TwoLevelString,
            "G3" => ThreeLevelString,
            "X" => UpperCaseHexString,
            "x" => LowerCaseHexString,
            _ => throw new FormatException($"“{format}” is not a valid group address format."),
        };
        public string ToString(string? format, IFormatProvider? formatProvider) => ToString(format);

        public static bool TryParse(string? addressString, out GroupAddressValue result)
        {
            result = default;
            if (addressString == null) return false;
            if (AddressText.Number(addressString, out var n)) result = new(n);
            else if (AddressText.Parts(addressString, 3) is [var a and < 32, var b and < 8, var c and < 256]) result = new((ushort)a, (ushort)b, (ushort)c);
            else if (AddressText.Parts(addressString, 2) is [var m and < 32, var s and < 2048]) result = new((ushort)m, (ushort)s);
            // 0 is no group address, it means everybody.
            return result._address != 0;
        }

        public static GroupAddressValue Parse(string addressString) => TryParse(addressString, out var r) ? r : throw new ArgumentOutOfRangeException(nameof(addressString), addressString, $"“{addressString}” is not a valid group address.");
        public bool IsThreeLevelGroupAddressString(string addressString) => AddressText.Parts(addressString, 3) is [< 32, < 8, < 256];
        public bool IsTwoLevelGroupAddressString(string addressString) => AddressText.Parts(addressString, 2) is [< 32, < 2048];
        public bool IsInRange(ushort start, ushort end) => _address >= start && _address <= end;
        public bool Equals(GroupAddressValue other) => _address == other._address;
        public override bool Equals(object? obj) => obj is GroupAddressValue g && Equals(g);
        public override int GetHashCode() => _address;
        public static bool operator ==(GroupAddressValue left, GroupAddressValue right) => left._address == right._address;
        public static bool operator !=(GroupAddressValue left, GroupAddressValue right) => left._address != right._address;
        public static bool operator <(GroupAddressValue left, GroupAddressValue right) => left._address < right._address;
        public static bool operator >(GroupAddressValue left, GroupAddressValue right) => left._address > right._address;
        public static bool operator <=(GroupAddressValue left, GroupAddressValue right) => left._address <= right._address;
        public static bool operator >=(GroupAddressValue left, GroupAddressValue right) => left._address >= right._address;
    }

    public partial struct IndividualAddressValue
    {
        private readonly ushort? _address;
        public IndividualAddressValue(ushort? individualAddress) => _address = individualAddress;
        public IndividualAddressValue(ushort areaAddress, ushort lineAddress, ushort deviceAddress) => _address = (ushort)(areaAddress << 12 | lineAddress << 8 | deviceAddress);
        public IndividualAddressValue(ushort? areaAddress, ushort? lineAddress, ushort? deviceAddress) =>
            _address = areaAddress is { } a && lineAddress is { } l && deviceAddress is { } d ? (ushort)(a << 12 | l << 8 | d) : null;

        public bool HasAddress => _address != null;
        public ushort Address => _address ?? throw new NotSupportedException("No individual address is assigned.");
        public ushort AreaAddress => (ushort)(Address >> 12);
        public ushort LineAddress => (ushort)(Address >> 8 & 15);
        public ushort AreaAndLineAddress => (ushort)(Address >> 8);
        public ushort DeviceAddress => (ushort)(Address & 255);
        public override string ToString() => HasAddress ? $"{AreaAddress}.{LineAddress}.{DeviceAddress}" : "-.-.-";
    }

    public partial struct Range
    {
        private readonly ushort _start, _end;

        public Range(ushort start, ushort end)
        {
            if (end < start) throw new ArgumentOutOfRangeException(nameof(end), "The end of the range is lower than the start.");
            (_start, _end) = (start, end);
        }
        public Range(byte mainAddress)
        {
            ArgumentOutOfRangeException.ThrowIfGreaterThan(mainAddress, (byte)31);
            (_start, _end) = ((ushort)(mainAddress << 11), (ushort)(mainAddress << 11 | 2047));
        }
        public Range(byte mainAddress, byte middleAddress)
        {
            ArgumentOutOfRangeException.ThrowIfGreaterThan(mainAddress, (byte)31);
            ArgumentOutOfRangeException.ThrowIfGreaterThan(middleAddress, (byte)7);
            var start = mainAddress << 11 | middleAddress << 8;
            (_start, _end) = ((ushort)start, (ushort)(start | 255));
        }
        public Range(string rangeString) => this = Parse(rangeString);

        public static string DefaultFormatProvider { get; set; } = "[D...D]";
        public static string DefaultHexPrefix { get; set; } = "$";
        public static Range Empty => default;

        public ushort Start => _start;
        public ushort End => _end;
        public bool IsEmpty => _start == 0 && _end == 0;
        public ushort Width => IsEmpty ? (ushort)0 : (ushort)Math.Min(ushort.MaxValue, _end - _start + 1);
        // Nothing has the address 0, so the first range may begin with 1.
        private int First => _start == 1 ? 0 : _start;
        public bool IsMainGroupCompliant => First % 2048 == 0 && _end == First + 2047;
        public bool IsMiddleGroupCompliant => First % 256 == 0 && _end == First + 255;
        public ushort MainGroupAddress => (ushort)(_start >> 11);
        public ushort MiddleGroupAddress => (ushort)(_start >> 8 & 7);

        public bool IsInRange(ushort address) => !IsEmpty && address >= _start && address <= _end;
        public bool IsAddressInRange(ushort address) => IsInRange(address);
        public bool Includes(Range thisRange) => _start <= thisRange._start && _end >= thisRange._end;
        public bool OverlapsWith(Range other) => _start <= other._end && other._start <= _end;
        public bool IsNextToLeft(Range range) => _end + 1 == range._start;
        public bool IsNextToRight(Range range) => range._end + 1 == _start;
        public Range Combine(Range other) => IsEmpty ? other : other.IsEmpty ? this : new(Math.Min(_start, other._start), Math.Max(_end, other._end));
        public Range NextToRight(ushort width, out bool overflow) => FromStartAndWidth((ushort)Math.Min(ushort.MaxValue, _end + 1), width, out overflow);
        public static Range FromStartAndWidth(ushort start, ushort width, out bool overflow)
        {
            var end = start + Math.Max((ushort)1, width) - 1;
            overflow = end > ushort.MaxValue;
            return new(start, (ushort)Math.Min(end, ushort.MaxValue));
        }

        public static bool TryParse(string? rangeString, out Range result)
        {
            result = default;
            var s = rangeString?.Trim().Trim('[', ']', '<', '>', '(', ')') ?? "";
            if (AddressText.Parts(s, 2) is [var main and < 32, var middle and < 8] && s.Contains('/')) result = new((byte)main, (byte)middle);
            else if (Regex.Match(s, @"^(\S+?)\s*(?:\.\.\.|-)\s*(\S+)$") is { Success: true } m && AddressText.Number(m.Groups[1].Value, out var a) && AddressText.Number(m.Groups[2].Value, out var b) && a <= b) result = new(a, b);
            else if (AddressText.Number(s, out var only) && only < 32) result = new((byte)only);
            else return false;
            return true;
        }
        public static Range Parse(string rangeString) => TryParse(rangeString, out var r) ? r : throw new ArgumentOutOfRangeException(nameof(rangeString), rangeString, $"“{rangeString}” is not a valid range.");

        public override string ToString() => $"{_start}-{_end}";
        public string ToString(string? format, IFormatProvider? formatProvider) => ToString(format);
        public string ToString(string? format)
        {
            if (string.IsNullOrEmpty(format)) format = DefaultFormatProvider;
            if (format is "E3" or "B")
            {
                if (IsMainGroupCompliant) return $"{MainGroupAddress}";
                if (IsMiddleGroupCompliant) return $"{MainGroupAddress}/{MiddleGroupAddress}";
                format = DefaultFormatProvider;
            }
            var prefix = format.StartsWith('$') ? "$" : format.StartsWith("0x", StringComparison.Ordinal) ? "0x" : DefaultHexPrefix;
            if (format.StartsWith(prefix, StringComparison.Ordinal)) format = format[prefix.Length..];
            var values = new Queue<ushort>([_start, _end]);
            return Regex.Replace(format, "[DXx]", m => !values.TryDequeue(out var v) ? m.Value : m.Value == "D" ? v.ToString(CultureInfo.InvariantCulture) : AddressText.Hex(v, prefix, m.Value == "X"));
        }

        public bool Equals(Range other) => _start == other._start && _end == other._end;
        public override bool Equals(object? obj) => obj is Range r && Equals(r);
        public override int GetHashCode() => _start << 16 | _end;
        public static bool operator ==(Range left, Range right) => left.Equals(right);
        public static bool operator !=(Range left, Range right) => !left.Equals(right);
        public static bool operator <(Range left, Range right) => left._end < right._start;
        public static bool operator >(Range left, Range right) => left._start > right._end;
    }

    public partial struct MacAddress
    {
        private readonly long _value;
        public MacAddress(byte[] macAddressBytes)
        {
            if (macAddressBytes.Length != 6) throw new ArgumentException("A MAC address must have 6 bytes.", nameof(macAddressBytes));
            foreach (var b in macAddressBytes) _value = _value << 8 | b;
        }
        public MacAddress(string macAddressString) => _value = Parse(macAddressString)._value;
        public static MacAddress None => default;
        public long AddressValue => _value;
        public byte[] AddressBytes { get { var v = _value; return [.. Enumerable.Range(0, 6).Select(i => (byte)(v >> (40 - 8 * i)))]; } }
        public static bool TryParse(string? macAddressString, out MacAddress macAddress)
        {
            macAddress = default;
            var parts = (macAddressString ?? "").Split(':', '-');
            if (parts.Length != 6 || parts.Any(p => p.Length != 2 || !p.All(char.IsAsciiHexDigit))) return false;
            macAddress = new([.. parts.Select(p => Convert.ToByte(p, 16))]);
            return true;
        }
        public static MacAddress Parse(string macAddressString) => TryParse(macAddressString, out var m) ? m : throw new FormatException($"“{macAddressString}” is not a valid MAC address.");
        public override string ToString() => string.Join(':', AddressBytes.Select(b => b.ToString("X2", CultureInfo.InvariantCulture)));
        public bool Equals(MacAddress other) => _value == other._value;
        public override bool Equals(object? obj) => obj is MacAddress m && Equals(m);
        public override int GetHashCode() => _value.GetHashCode();
        public static bool operator ==(MacAddress lhs, MacAddress rhs) => lhs._value == rhs._value;
        public static bool operator !=(MacAddress lhs, MacAddress rhs) => lhs._value != rhs._value;
    }

    public partial struct IPConfig
    {
        public IPConfig(IpConfigAssignments assign, IPAddress ipAddress, IPAddress subnetMask, IPAddress defaultGateway, MacAddress macAddress) =>
            (Assign, IpAddress, SubnetMask, DefaultGateway, MacAddress) = (assign, ipAddress, subnetMask, defaultGateway, macAddress);
        public static IPConfig None { get; } = new(default, IPAddress.None, IPAddress.None, IPAddress.None, MacAddress.None);
        public IpConfigAssignments Assign { get; }
        public IPAddress IpAddress { get; }
        public IPAddress SubnetMask { get; }
        public IPAddress DefaultGateway { get; }
        public MacAddress MacAddress { get; }
        private (IpConfigAssignments, IPAddress, IPAddress, IPAddress, MacAddress) All => (Assign, IpAddress, SubnetMask, DefaultGateway, MacAddress);
        public bool Equals(IPConfig other) => All.Equals(other.All);
        public override bool Equals(object? obj) => obj is IPConfig c && Equals(c);
        public override int GetHashCode() => All.GetHashCode();
        public static bool operator ==(IPConfig lhs, IPConfig rhs) => lhs.Equals(rhs);
        public static bool operator !=(IPConfig lhs, IPConfig rhs) => !lhs.Equals(rhs);
    }

    public partial struct LabelValuePair
    {
        public LabelValuePair(string label, object value) => (Label, Value) = (label, value);
        public string Label { get; }
        public object Value { get; }
        public string ValueAsString => Convert.ToString(Value, CultureInfo.CurrentUICulture) ?? "";
        public bool Equals(LabelValuePair other) => Label == other.Label && Equals(Value, other.Value);
        public override bool Equals(object? obj) => obj is LabelValuePair p && Equals(p);
        public override int GetHashCode() => HashCode.Combine(Label, Value);
        public static bool operator ==(LabelValuePair one, LabelValuePair other) => one.Equals(other);
        public static bool operator !=(LabelValuePair one, LabelValuePair other) => !one.Equals(other);
    }

    public static partial class PropTypeExtension
    {
        private static int Bytes(PropType t, bool write) => t switch
        {
            PropType.PDT_CONTROL => write ? 10 : 1,
            PropType.PDT_CHAR or PropType.PDT_UNSIGNED_CHAR or PropType.PDT_BINARY_INFORMATION or PropType.PDT_BITSET8 or PropType.PDT_ENUM8 or PropType.PDT_SCALING => 1,
            PropType.PDT_INT or PropType.PDT_UNSIGNED_INT or PropType.PDT_KNX_FLOAT or PropType.PDT_VERSION or PropType.PDT_BITSET16 => 2,
            PropType.PDT_DATE or PropType.PDT_TIME => 3,
            PropType.PDT_LONG or PropType.PDT_UNSIGNED_LONG or PropType.PDT_FLOAT => 4,
            PropType.PDT_DOUBLE or PropType.PDT_DATE_TIME => 8,
            PropType.PDT_CHAR_BLOCK => 10,
            PropType.PDT_POLL_GROUP_SETTINGS or PropType.PDT_SHORT_CHAR_BLOCK => 5,
            PropType.PDT_ALARM_INFO => 6,
            >= PropType.PDT_GENERIC_01 and <= PropType.PDT_GENERIC_20 => t - PropType.PDT_GENERIC_01 + 1,
            _ => 0,
        };
        public static bool HasByteCount(this PropType propertyType) => Bytes(propertyType, false) > 0;
        public static byte GetByteCount(this PropType propertyType, bool forWriteAccess) =>
            Bytes(propertyType, forWriteAccess) is > 0 and var n ? (byte)n : throw new Exceptions.InvalidArgumentException { Text = $"{propertyType} has no fixed length." };
        public static byte GetByteCountForReadAccess(this PropType propertyType) => propertyType.GetByteCount(false);
        public static byte GetByteCountForWriteAccess(this PropType propertyType) => propertyType.GetByteCount(true);
    }

    public abstract partial class UndoableOperation
    {
        /// <summary>An app makes operations of its own from it.</summary>
        protected UndoableOperation() { }
        public virtual DateTime Timestamp { get; set; } = DateTime.Now;
    }
}

namespace Knx.Ets.Sdk.Dialogs
{
    using System.Windows.Controls;

    public partial class BcuKeyDialog
    {
        private TextBox? _text;

        public BcuKeyDialog() => InitializeComponent();

        public void InitializeComponent()
        {
            if (_text != null) return;
            var labels = AppHost.Launcher.Program.Labels;
            (Title, Width, SizeToContent, ResizeMode, ShowInTaskbar, WindowStartupLocation) = (labels["bcu"], 340, SizeToContent.Height, ResizeMode.NoResize, false, WindowStartupLocation.CenterOwner);
            _text = new TextBox { MaxLength = 8, Margin = new Thickness(0, 4, 0, 8) };
            var ok = new Button { Content = labels["ok"], IsDefault = true, IsEnabled = false, MinWidth = 80 };
            _text.TextChanged += (_, _) => ok.IsEnabled = IsKey(_text.Text);
            ok.Click += (_, _) => DialogResult = true;
            var buttons = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = System.Windows.HorizontalAlignment.Right };
            buttons.Children.Add(ok);
            buttons.Children.Add(new Button { Content = labels["cancel"], IsCancel = true, MinWidth = 80, Margin = new Thickness(8, 0, 0, 0) });
            var all = new StackPanel { Margin = new Thickness(10) };
            all.Children.Add(new TextBlock { Text = labels["bcu_prompt"], TextWrapping = TextWrapping.Wrap });
            all.Children.Add(_text);
            all.Children.Add(buttons);
            Content = all;
            Loaded += (_, _) => _text.Focus();
        }

        private static bool IsKey(string text) => text.Length == 8 && uint.TryParse(text, NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out _);
        /// <summary>That of devices without a lock, if nothing else was entered.</summary>
        public uint BcuKey => _text != null && IsKey(_text.Text) ? uint.Parse(_text.Text, NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture) : uint.MaxValue;

        void System.Windows.Markup.IComponentConnector.Connect(int connectionId, object target) { }
    }
}

namespace Knx.Ets.Sdk
{
    using Knx.Ets.Sdk.Project;

    internal static class Offline
    {
        internal static NotSupportedException Bus() => new("Bus access is not available in the offline host.");
    }

    public sealed partial class Root
    {
        public bool IsConnectionAvailable(Device device) => false;
        public KnxCommunicationSync CreateSyncKnxGroupCommunication() => throw Offline.Bus();
        public KnxCommunicationSync CreateSyncKnxGroupCommunication(Line line) => throw Offline.Bus();
        public KnxCommunicationAsync CreateAsyncKnxGroupCommunication() => throw Offline.Bus();
        public KnxCommunicationAsync CreateAsyncKnxGroupCommunication(Line line) => throw Offline.Bus();
        public Task<KnxCommunicationSync> CreateGroupCommunicationAsync(Segment segment) => throw Offline.Bus();
        public NetworkManagement CreateNetworkManagement(Line line) => throw Offline.Bus();
        public Task<NetworkManagement> CreateNetworkManagementAsync(Segment segment) => throw Offline.Bus();
        public DeviceManagement CreateDeviceManagement(Device device, bool connectionless) => throw Offline.Bus();
        public DeviceManagement CreateDeviceManagement(ushort individualAddress, uint accessKey, bool connectionless) => throw Offline.Bus();
        public Task<DeviceManagement> CreateDeviceManagementAsync(Device device, bool connectionless) => throw Offline.Bus();
        public Task<DeviceManagement> CreateDeviceManagementAsync(ushort individualAddress, uint accessKey, bool connectionless) => throw Offline.Bus();
        public Task<DeviceManagement> CreateDeviceManagementAsync(ushort individualAddress, byte[] toolKey, uint accessKey, bool connectionless) => throw Offline.Bus();
        public Task<DeviceManagement> CreateDeviceManagementAsync(ushort individualAddress, byte[] toolKey, uint accessKey, bool connectionless, KnxRFMode? rfMode) => throw Offline.Bus();
        public bool ReadDeviceInfo(Device device, bool includeGroupCommunication) => throw Offline.Bus();
        public void ResetDevice(Device device) => throw Offline.Bus();
        public bool StartDownload(Device device, LoadDeviceOptions downloadType) => throw Offline.Bus();
        public bool StartUnload(Device device, bool fullUnload) => throw Offline.Bus();
        public bool StartOverwritingIndividualAddress(Device device, ushort currentAddress) => throw Offline.Bus();
        public void CancelPendingOperations() => throw Offline.Bus();
        public Task DisplayMonitorFileAsync(string fileName, bool reusePanel, bool replace) => throw Offline.Bus();
    }
}

namespace Knx.Ets.Sdk.Project
{
    public abstract partial class OnlineOperationEventArgs
    {
        private protected string About => $"{OperationType}{(LoadUnloadType == OnlineOperationLoadUnloadType.None ? "" : $" ({LoadUnloadType})")} {(Device?.IndividualAddress != null ? Device.IndividualAddressString : "")} {Device?.Name}".TrimEnd();
        public override string ToString() => About;
    }

    public sealed partial class OnlineOperationProgModeEventArgs
    {
        public override string ToString() => $"{About}: waiting for the programming button";
    }

    public sealed partial class OnlineOperationProgressChangedEventArgs
    {
        public override string ToString() => $"{About}: {ProgressInPercent} %";
    }

    public sealed partial class OnlineOperationStateChangedEventArgs
    {
        public override string ToString() => $"{About}: {State}{(string.IsNullOrEmpty(ErrorMessage) ? "" : $", {ErrorMessage}")}";
    }
}

namespace Knx.Ets.Sdk.Network
{
    using Knx.Ets.Sdk.Project;
    using Priority = Knx.Ets.Common.Types.Enumerations.Priority;

    public partial class OnlineManagementException
    {
        public bool IsBusAccessException { get; }
    }

    public sealed partial class BusConnectionInfo
    {
        public string ConnectionType { get; } = "";
        public ushort IndividualAddress { get; }
        public uint MediumTypeNumber { get; }
        public ulong DomainAddress => 0;
        public ulong SerialNumber => 0;
        public override string ToString() => "Offline";
    }

    public partial class GroupMessageEventArgs
    {
        public ushort GroupAddress { get; }
        public ushort SourceAddress { get; }
        public byte HopCount { get; }
        public bool Less7Bits { get; }
        public Priority Priority { get; }
        public GroupMessageService Service { get; }
        public byte[] Value { get; } = null!;
    }

    public partial class KnxCommunicationSync
    {
        public virtual void Dispose() { }
        public virtual ValueTask DisposeAsync() => default;
        public Task<byte[]> ReadGroupValueAsync(ushort groupAddress) => throw Offline.Bus();
        public Task<bool> RequestGroupValueAsync(ushort groupAddress) => throw Offline.Bus();
        public Task<bool> WriteGroupValueAsync(ushort groupAddress, bool less7Bits, byte[] data) => throw Offline.Bus();
        public Task<bool> RespondGroupValueAsync(ushort groupAddress, bool less7Bits, byte[] data) => throw Offline.Bus();
        public object GroupCommunicationReadSync(object groupAddress, int routingCounter) => throw Offline.Bus();
        public void GroupCommunicationWrite(object groupAddress, int routingCounter, bool less7Bits, object data) => throw Offline.Bus();
        public override string ToString() => "Offline";
    }

    public partial class KnxCommunicationAsync
    {
        public void GroupCommunicationRead(object groupAddress, int routingCounter) => throw Offline.Bus();
        public void GroupCommunicationSendReadResponse(object groupAddress, int routingCounter, bool less7Bits, object data) => throw Offline.Bus();
        public override void Dispose() { }
        public override ValueTask DisposeAsync() => default;
    }

    public sealed partial class LocalGatewayConfiguration
    {
        public int ApduLength { get; }
        public ushort IndividualAddress { get; }
        public MediumType MediumType { get; } = null!;
        // An interface does not tell it in the connections that there are.
        public MaskVersion MaskVersion => null!;
        public int DomainAddress { get; } = -1;
        public byte[] DomainAddressAsByteArray { get; } = [];
        public int RepeaterFlag => -1;
        public bool IsRFMulti => false;
    }

    public partial class NetworkParameterEventArguments
    {
        public bool IsSystem { get; }
        public ushort ObjectType { get; }
        public ushort PropertyId { get; }
        public ushort SourceAddress { get; }
        public ushort TargetAddress { get; }
        public byte[] TestInfo { get; } = [];
        public byte[] TestResult { get; } = [];
    }

    public sealed partial class NetworkManagement
    {
        public void Dispose() { }
        public ValueTask DisposeAsync() => default;
        public BusConnectionInfo BusConnectionInfo => throw Offline.Bus();
        public LocalGatewayConfiguration LocalGatewayConfiguration => throw Offline.Bus();
        public KnxRFMode? RFMode { get => throw Offline.Bus(); set => throw Offline.Bus(); }
        public Task<bool> PingAsync(ushort individualAddress) => throw Offline.Bus();
        public Task<bool> PingAsync(ushort individualAddress, CancellationToken cancellationToken) => throw Offline.Bus();
        public uint? Ping(ushort individualAddress) => throw Offline.Bus();
        public Task<ushort[]> IndividualAddressScanRangeAsync(ushort startAddress, ushort endAddress, IProgress<int> progress, CancellationToken cancel) => throw Offline.Bus();
        public Task<ushort[]> IndividualAddressScanRangeFastAsync(ushort startAddress, ushort endAddress, MediumType mediumType, ulong domainAddress, IProgress<int> progress, CancellationToken cancel) => throw Offline.Bus();
        public IEnumerable<uint> IndividualAddressScan(string addressFilter, Func<bool> cancelCallback) => throw Offline.Bus();
        public IEnumerable<uint> IndividualAddressScan(string addressFilter, Func<bool> cancelCallback, Line line) => throw Offline.Bus();
        public IEnumerable<uint> IndividualAddressScan(string addressFilter, Func<uint, bool> progressAndCancelCallback, Line line = null!) => throw Offline.Bus();
        public IEnumerable<uint> DomainAddressScan(ulong domainAddress, Func<bool> cancelCallback) => throw Offline.Bus();
        public IEnumerable<uint> DomainAddressScan(ulong domainAddress, Func<bool> cancelCallback, Line line) => throw Offline.Bus();
        public IEnumerable<uint> DomainAddressScan(ulong domainAddress, Func<uint, bool> progressAndCancelCallback, Line line = null!) => throw Offline.Bus();
        public IAsyncEnumerable<ushort> DomainAddressScanAsync(MediumType mediumType, ulong domainAddress, ushort startAddress, ushort endAddress, IProgress<int> progress, CancellationToken cancel) => throw Offline.Bus();
        public Task<(ushort, byte[])[]> RawNetworkParameterReadAsync(int hopCount, TimeSpan timeout, ushort objectType, byte propertyId, byte[] testInfo) => throw Offline.Bus();
        public Task<(ushort, byte[])[]> RawSystemNetworkParameterReadAsync(int hopCount, TimeSpan timeout, ushort objectType, byte propertyId, byte[] testInfo) => throw Offline.Bus();
        public Tuple<ushort, byte[]>[] RawNetworkParameterRead(int hopCount, TimeSpan timeout, ushort objectType, byte propertyId, byte[] testInfo) => throw Offline.Bus();
        public Tuple<ushort, byte[]>[] RawSystemNetworkParameterRead(int hopCount, TimeSpan timeout, ushort objectType, byte propertyId, byte[] testInfo) => throw Offline.Bus();
        public Task RawNetworkParameterWriteAsync(int hopCount, ushort objectType, byte propertyId, byte[] value) => throw Offline.Bus();
        public Task RawSystemNetworkParameterWriteAsync(int hopCount, ushort objectType, byte propertyId, byte[] value) => throw Offline.Bus();
        public void RawNetworkParameterWrite(int hopCount, ushort objectType, byte propertyId, byte[] value) => throw Offline.Bus();
        public void RawSystemNetworkParameterWrite(int hopCount, ushort objectType, byte propertyId, byte[] value) => throw Offline.Bus();
    }

    public partial class DeviceDescriptor
    {
        public MaskVersion MaskVersion { get; } = null!;
        public string MaskVersionId { get; } = "";
        public bool BigAssociationTableFormat { get; set; }
    }

    public partial class PropertyDescriptor
    {
        public PropertyDescriptor(byte propertyId, PropType propertyType, ushort maxElements, byte access, bool writable) =>
            (PropertyId, PropertyType, MaxElements, Access, Writable) = (propertyId, propertyType, maxElements, access, writable);
        public byte PropertyId { get; }
        public PropType PropertyType { get; }
        public ushort MaxElements { get; }
        /// <summary>The level that is needed for reading in the upper half, that for writing in the lower.</summary>
        public byte Access { get; }
        public bool Writable { get; }
    }

    public partial struct ResourceLocation : IEquatable<ResourceLocation>
    {
        public ResourceAddressSpace AddressSpace { get; set; }
        public ushort InterfaceObjectRef { get; set; }
        public byte Occurrence { get; set; }
        public ushort PropertyId { get; set; }
        public uint StartAddressOrOffset { get; set; }

        private readonly (ResourceAddressSpace, ushort, byte, ushort, uint) All => (AddressSpace, InterfaceObjectRef, Occurrence, PropertyId, StartAddressOrOffset);
        public bool Equals(ResourceLocation other) => All.Equals(other.All);
        public override bool Equals(object? obj) => obj is ResourceLocation other && Equals(other);
        public override int GetHashCode() => All.GetHashCode();
        public static bool operator ==(ResourceLocation leftSide, ResourceLocation rightSide) => leftSide.Equals(rightSide);
        public static bool operator !=(ResourceLocation leftSide, ResourceLocation rightSide) => !leftSide.Equals(rightSide);
    }

    public partial class ImageSegment
    {
        public ImageSegment(ResourceLocation resourceLocation, byte[] data) : this(resourceLocation, data, null!) { }
        public ImageSegment(ResourceLocation resourceLocation, uint size) : this(resourceLocation, new byte[size], null!) { }
        public ImageSegment(ResourceLocation resourceLocation, byte[] data, byte[] mask) => (ResourceLocation, Data, Mask) = (resourceLocation, data ?? throw new ArgumentNullException(nameof(data)), mask);

        public ResourceLocation ResourceLocation { get; }
        public byte[] Data { get; } = [];
        public byte[] Mask { get; private set; } = null!;
        public uint DataSize => (uint)Data.Length;
        public void FillMask(byte fillByte) => Array.Fill(Mask ??= new byte[Data.Length], fillByte);
        public void WriteAsInfoLog(Logger logger)
        {
            if (!logger.IsInfoEnabled) return;
            logger.Info(ToString());
            for (var at = 0; at < Data.Length; at += 16) logger.Info($"{ResourceLocation.StartAddressOrOffset + at:X6}  {string.Join(' ', Data.Skip(at).Take(16).Select(b => $"{b:X2}"))}");
        }
        public override string ToString()
        {
            var l = ResourceLocation;
            return $"{l.AddressSpace} {(l.PropertyId != 0 ? $"object {l.InterfaceObjectRef}/{l.Occurrence} property {l.PropertyId} " : "")}{l.StartAddressOrOffset:X4}, {Data.Length} bytes";
        }
    }

    public partial class ImageSegments
    {
        private readonly List<ImageSegment> _all = [];
        public ImageSegments() { }
        public ImageSegments(IEnumerable<ImageSegment> imageSegments) => AddRange(imageSegments);
        public int Count => _all.Count;
        public ImageSegment this[int index] => _all[index];
        public void Add(ImageSegment imageSegment) => _all.Add(imageSegment ?? throw new ArgumentNullException(nameof(imageSegment)));
        public void AddRange(IEnumerable<ImageSegment> imageSegments) => _all.AddRange(imageSegments);
        public IEnumerator<ImageSegment> GetEnumerator() => _all.GetEnumerator();
    }

    public sealed partial class DeviceManagement
    {
        public Task ConnectAsync(CancellationToken cancellationToken) => throw Offline.Bus();
        public Task ConnectAsync() => throw Offline.Bus();
        public void Connect() => throw Offline.Bus();
        public Task DisconnectAsync() => throw Offline.Bus();
        public void Disconnect() => throw Offline.Bus();
        public void Dispose() { }
        public ValueTask DisposeAsync() => default;
        public bool IsConnected => false;
        public bool IsDirectConnection => false;
        public BusConnectionInfo BusConnectionInfo => throw Offline.Bus();
        public ReadOnlyMemory<byte>? LastReceivedMessage => throw Offline.Bus();
        public int MaxApduLength => throw Offline.Bus();
        public int MaxUsedApduLength { get => throw Offline.Bus(); set => throw Offline.Bus(); }
        public override string ToString() => "Offline";
        public byte AccessLevel => throw Offline.Bus();
        public Task TryChangeAuthorizationAsync(uint newBcuKey, byte maxAccessLevel) => throw Offline.Bus();
        public void TryChangeAuthorization(uint newBcuKey, byte maxAccessLevel) => throw Offline.Bus();
        public Task<bool> UseToolKeyAsync(byte[]? toolKey) => throw Offline.Bus();
        public Task<DeviceDescriptor> GetDeviceDescriptorAsync() => throw Offline.Bus();
        public DeviceDescriptor GetDeviceDescriptor() => throw Offline.Bus();
        public Task<byte> LocateObjectAsync(ushort objectType, byte occurrence, IProgress<int> progress, CancellationToken cancel) => throw Offline.Bus();
        public byte LocateObject(ushort objectType, byte occurrence) => throw Offline.Bus();
        public Task<PropertyDescriptor> ReadPropertyDescriptorByIdAsync(byte objectIndex, byte propertyId) => throw Offline.Bus();
        public Task<PropertyDescriptor> ReadPropertyDescriptorByIndexAsync(byte objectIndex, byte propertyIndex) => throw Offline.Bus();
        public PropertyDescriptor ReadPropertyDescriptorById(byte objectIndex, byte propertyId) => throw Offline.Bus();
        public PropertyDescriptor ReadPropertyDescriptorByIndex(byte objectIndex, byte propertyIndex) => throw Offline.Bus();
        public Task<byte[]> ReadMemoryAsync(ResourceAddressSpace addressSpace, uint startAddress, uint size, IProgress<int> progress, CancellationToken cancel) => throw Offline.Bus();
        public byte[] ReadMemory(ResourceAddressSpace addressSpace, uint startAddress, uint size) => throw Offline.Bus();
        public Task<byte[]> ReadPropertyAsync(byte objectIndex, byte propertyId, PropType propertyType, ushort startElement, ushort count, IProgress<int> progress, CancellationToken cancel) => throw Offline.Bus();
        public Task<byte[]> ReadPropertyAsync(ushort objectType, byte occurrence, ushort propertyId, PropType propertyType, ushort startElement, ushort count, IProgress<int> progress, CancellationToken cancel) => throw Offline.Bus();
        public byte[] ReadProperty(byte objectIndex, byte propertyId, PropType propertyType, ushort startElement, ushort count, uint size) => throw Offline.Bus();
        public Task<byte[]> ReadResourceAsync(ResourceLocation resourceLocation, uint count, IProgress<int> progress, CancellationToken cancel) => throw Offline.Bus();
        public byte[] ReadResource(ResourceLocation resourceLocation, uint count) => throw Offline.Bus();
        public Task<(byte RetCode, byte[] Data)> ReadFunctionPropertyAsync(byte objectIndex, byte propertyId, byte[] data) => throw Offline.Bus();
        public Task<(byte RetCode, byte[] Data)> ReadFunctionPropertyExtAsync(ushort objectType, byte occurrence, ushort propertyId, byte[] data) => throw Offline.Bus();
        public byte ReadFunctionProperty(byte objectIndex, byte propertyId, byte[] data, ref byte[] returnedBytes) => throw Offline.Bus();
        public Task<bool> CompareMemoryAsync(ResourceAddressSpace addressSpace, uint startAddress, byte[] data, byte[] mask, IProgress<int> progress, CancellationToken cancel) => throw Offline.Bus();
        public Task<bool> ComparePropertyAsync(byte objectIndex, byte propertyId, PropType propertyType, ushort startElement, byte[] data, byte[] mask, IProgress<int> progress, CancellationToken cancel) => throw Offline.Bus();
        public Task<bool> ComparePropertyAsync(ushort objectType, byte occurrence, ushort propertyId, PropType propertyType, ushort startElement, ushort count, byte[] data, byte[] mask, IProgress<int> progress, CancellationToken cancel) => throw Offline.Bus();
        public void CompareMemory(ResourceAddressSpace addressSpace, uint startAddress, byte[] data, byte[] mask) => throw Offline.Bus();
        public void CompareProperty(byte objectIndex, byte propertyId, PropType propertyType, ushort startElement, ushort count, byte[] data, byte[] mask) => throw Offline.Bus();
        public Task WriteMemoryAsync(ResourceAddressSpace addressSpace, uint startAddress, byte[] data, byte[] mask, WriteOptions writeOptions, IProgress<int> progress, CancellationToken cancel) => throw Offline.Bus();
        public void WriteMemory(ResourceAddressSpace addressSpace, uint startAddress, byte[] data, byte[] mask, WriteOptions writeOptions) => throw Offline.Bus();
        public Task WritePropertyAsync(byte objectIndex, byte propertyId, PropType propertyType, ushort startElement, ushort count, byte[] data, byte[] mask, WriteOptions writeOptions, IProgress<int> progress, CancellationToken cancel) => throw Offline.Bus();
        public void WriteProperty(byte objectIndex, byte propertyId, PropType propertyType, ushort startElement, ushort count, byte[] data, byte[] mask, WriteOptions writeOptions) => throw Offline.Bus();
        public Task WritePropertyAsync(ushort objectType, byte occurrence, ushort propertyId, PropType propertyType, ushort startElement, ushort count, byte[] data, byte[] mask, WriteOptions writeOptions, IProgress<int> progress, CancellationToken cancel) => throw Offline.Bus();
        public Task WriteResourceAsync(ResourceLocation resourceLocation, byte[] data, byte[] mask, WriteOptions writeOptions, IProgress<int> progress, CancellationToken cancel) => throw Offline.Bus();
        public void WriteResource(ResourceLocation resourceLocation, byte[] data, byte[] mask, WriteOptions writeOptions) => throw Offline.Bus();
        public Task<byte> WriteControlPropertyAsync(byte objectIndex, byte propertyId, byte[] data) => throw Offline.Bus();
        public byte WriteControlProperty(byte objectIndex, byte propertyId, byte[] data) => throw Offline.Bus();
        public Task<(byte RetCode, byte[] Data)> InvokeFunctionPropertyAsync(byte objectIndex, byte propertyId, byte[] data) => throw Offline.Bus();
        public Task<(byte RetCode, byte[] Data)> InvokeFunctionPropertyExtAsync(ushort objectType, byte occurrence, ushort propertyId, byte[] data) => throw Offline.Bus();
        public byte InvokeFunctionProperty(byte objectIndex, byte propertyId, byte[] data, ref byte[] returnedBytes) => throw Offline.Bus();
        public Task RestartAsync() => throw Offline.Bus();
        public void Restart() => throw Offline.Bus();
        public Task<TimeSpan> MasterResetAsync(byte eraseCode, byte channelNumber) => throw Offline.Bus();
    }
}

// The interfaces that a device offers to others, such as the tunnels of an IP interface.

namespace Knx.Ets.Sdk.Project
{
    public sealed partial class Device
    {
        private readonly Dictionary<string, BusInterface> _busInterfaces = [];

        // The program says which there are; the file has only those that something was written to.
        public BusInterfaceCollection BusInterfaces => Make<BusInterfaceCollection>("All", () =>
        {
            var stored = Stored("BusInterfaces/BusInterface");
            var ids = Program is { } p ? XmlNames.Select(p.Xml, "Static/BusInterfaces/BusInterface").Select(b => (string?)b.Attribute("Id")).OfType<string>() : [];
            return ids.Concat(stored.Keys).Distinct().Select(id =>
            {
                if (!_busInterfaces.TryGetValue(id, out var b)) _busInterfaces[id] = b = Model.Create<BusInterface>(new XElement(Model.Ns + "BusInterface", new XAttribute("RefId", id)), this);
                if (stored.GetValueOrDefault(id) is { } e) b.Xml = e;
                return b;
            });
        });
        public BusInterface BusInterface => BusInterfaces.Of<BusInterface>().FirstOrDefault()!;
    }

    public sealed partial class BusInterface
    {
        private Device Device => (Device)Owner!;
        private XElement? Definition => Device.Program is { } p ? XmlNames.Select(p.Xml, "Static/BusInterfaces/BusInterface").FirstOrDefault(b => (string?)b.Attribute("Id") == RefId) : null;
        internal override void Attach() { if (Xml.Parent == null) Model.Container(Device.Xml, "BusInterfaces").Add(Xml); }
        internal override string? Key(string name) => name == "addressIndex" ? XmlValue.Format(AddressIndex) : base.Key(name);

        public Device Parent => Device;
        public string RefId => Device.FullId(Read("RefId") ?? "");
        public byte AddressIndex => (byte?)(int?)Definition?.Attribute("AddressIndex") ?? 0;
        // The first one has the address of the device, the others have the additional ones.
        public ushort? IndividualAddress => AddressIndex == 0 ? Device.Line != null ? Device.IndividualAddress : null
            : Device.AdditionalAddresses.Select(a => (ushort?)a).ElementAtOrDefault(AddressIndex - 1);

        public BusInterfaceConnectorCollection Connectors => Items<BusInterfaceConnectorCollection>("Connectors/Connector");
        internal override IEnumerable<string> Dependents(string attribute) => [];

        public IEnumerable<BusInterfaceConnector> Link(IEnumerable<GroupRange> groupRanges) => Link(groupRanges.SelectMany(g => g.Xml.Descendants()).Select(e => Model.Wrap(e)).OfType<GroupAddress>().ToList());
        public IEnumerable<BusInterfaceConnector> Link(IEnumerable<GroupAddress> groupAddresses) => Edit("BusInterface.Link", () =>
        {
            Attach();
            var to = Model.Container(Xml, "Connectors");
            var known = Connectors.Of<BusInterfaceConnector>().Select(c => c.GroupAddress).ToHashSet();
            return groupAddresses.Where(known.Add).Select(g =>
            {
                var e = new XElement(Model.Ns + "Connector", new XAttribute("GroupAddressRefId", Model.File.SchemaVersion >= 20 ? g.Id[(g.Id.IndexOf('_') + 1)..] : g.Id));
                to.Add(e);
                return (BusInterfaceConnector)Model.Wrap(e)!;
            }).ToList();
        });
        public void Unlink(IEnumerable<BusInterfaceConnector> connectors) => Edit("BusInterface.Unlink", () => { foreach (var c in connectors.ToList()) c.Xml.Remove(); });
    }

    public sealed partial class BusInterfaceConnector
    {
        public GroupAddress GroupAddress => Ref<GroupAddress>("GroupAddressRefId");
    }

    public sealed partial class GroupAddress
    {
        public RefBusInterfaceCollection BusInterfaces => Make<RefBusInterfaceCollection>("All", () =>
            XmlNames.Select(Model.File.Data, "/BusInterface").Where(b => XmlNames.Select(b, "Connectors/Connector").Any(c => Model.Find((string?)c.Attribute("GroupAddressRefId")) == this))
                .SelectMany(b => Model.Wrap(b.Ancestors().First(d => d.Name.LocalName == "DeviceInstance")) is Device d ? d.BusInterfaces.List.Where(i => i.Xml == b) : []));
    }
}

namespace Knx.Ets.Sdk.Project
{
    public sealed partial class Certificate
    {
        // The file has only what is in the code, and nobody could scan it again from there.
        private static readonly ConditionalWeakTable<XElement, string> Codes = [];
        internal void Came(string code) => Codes.AddOrUpdate(Xml, code);
        internal override string? Key(string name) => name == "serialNumber" ? Read("SerialNumber") : base.Key(name);

        /// <summary>The code as it was read from the device, for as long as the project stays open; then it is not known any more.</summary>
        public string? RawData => Codes.TryGetValue(Xml, out var code) ? code : null;
        public string? Password => Read("Password");
        public Device? Device => Parent.Installations.Of<Installation>().SelectMany(i => i.AllDevices.Of<Device>()).FirstOrDefault(d => Read("SerialNumber") is { Length: > 0 } s && d.Read("SerialNumber") == s);
        public override string ToString() => Convert.ToHexString(SerialNumber ?? []);
    }

    public sealed partial class CertificateCollection
    {
        /// <param name="key">The code of the device as it is printed on it: the serial number and the key in 36 letters and digits, in groups or without.</param>
        public Certificate Add(string key)
        {
            ArgumentNullException.ThrowIfNull(key);
            var (serial, secret) = Parse(key);
            return Edit("CertificateCollection.Add", () =>
            {
                var (number, value) = (Convert.ToBase64String(serial), Convert.ToBase64String(secret));
                var certificate = this.Of<Certificate>().FirstOrDefault(c => c.Read("SerialNumber") == number)
                    ?? Append<Certificate>(new XElement(Xml.Name.Namespace + "DeviceCertificate", new XAttribute("SerialNumber", number), new XAttribute("FDSK", value)));
                // The same device with another key: the last one counts.
                if (certificate.Read("FDSK") != value) certificate.Xml.SetAttributeValue("FDSK", value);
                certificate.Came(key);
                return certificate;
            });
        }

        /// <summary>Six bytes of the serial number, sixteen of the key and four bits to check them, in base 32. What the four bits are made with is not known here, so they are not looked at.</summary>
        internal static (byte[] Serial, byte[] Key) Parse(string code)
        {
            const string Digits = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
            var letters = code.Where(c => !char.IsWhiteSpace(c) && c is not '-').Select(char.ToUpperInvariant).ToList();
            if (letters.Count != 36 || letters.Exists(c => !Digits.Contains(c))) throw new FormatException("The code is not a valid device certificate (36 characters, A to Z and 2 to 7).");
            var bytes = new byte[22];
            for (var bit = 0; bit < bytes.Length * 8; bit++)
                if ((Digits.IndexOf(letters[bit / 5]) >> 4 - bit % 5 & 1) != 0) bytes[bit / 8] |= (byte)(0x80 >> bit % 8);
            return (bytes[..6], bytes[6..]);
        }
    }
}

namespace Knx.Ets.Sdk
{
    using System.ComponentModel;

    public abstract partial class DomObject
    {
        internal XElement Xml { get; set; } = null!;
        internal Model Model { get; set; } = null!;
        /// <summary>What it belongs to, where the element does not tell.</summary>
        internal DomObject? Owner { get; set; }
        /// <summary>Where the values come from that it does not have itself.</summary>
        internal virtual DomObject? Defaults => null;

        public string Id => (string?)Xml.Attribute("Id") ?? MadeId;
        /// <summary>For what the file tells by its place only, though apps sort it by its identifier.</summary>
        internal virtual string MadeId => "";
        public Root Root => Model.Root;
        public override string ToString() => new[] { "Name", "Text" }.Select(n => Read(n)).FirstOrDefault(s => !string.IsNullOrEmpty(s)) ?? Id;

        /// <summary>An attribute of the element, or of another one: ../Memory/Offset.</summary>
        internal static string? Read(XElement? e, string path)
        {
            var steps = path.Split('/');
            for (var i = 0; i < steps.Length - 1 && e != null; i++)
                e = steps[i] == ".." ? e.Parent : e.Elements().FirstOrDefault(c => c.Name.LocalName == steps[i]);
            return (string?)e?.Attribute(steps[^1]);
        }

        /// <summary>An attribute as the file has it. Texts of products are in the language of the user.</summary>
        internal string? Read(string path) => path is "Text" or "FunctionText" or "VisibleDescription" or "Name" or "SuffixText" ? Model.File.Text(Xml, path) : Read(Xml, path);

        internal T Get<T>(string path, T absent = default!)
        {
            for (var d = this; d != null; d = d.Defaults) if (d.Read(path) is { } text) return XmlValue.Parse(text, absent);
            return absent is null && typeof(T) == typeof(string) ? (T)(object)"" : absent;
        }

        internal void Set(string path, object? value) => Model.Edit(GetType().Name + "." + path, () =>
        {
            Attach();
            var slash = path.LastIndexOf('/');
            var e = slash < 0 ? Xml : Model.Container(Xml, path[..slash]);
            var name = path[(slash + 1)..];
            var text = XmlValue.Format(value, name);
            if ((string?)e.Attribute(name) == text) return;
            e.SetAttributeValue(name, text);
            Touched(name);
        });

        /// <summary>A device has to be loaded anew after some changes.</summary>
        internal virtual void Touched(string attribute) { }

        /// <summary>Gives the element its place in the file, when it was only thought of before.</summary>
        internal virtual void Attach() { }

        internal T Ref<T>(string path) where T : DomObject
        {
            for (var d = this; d != null; d = d.Defaults) if (d.Read(path) is { } id) return (T)Model.Find(id)!;
            return null!;
        }

        internal void SetRef(string path, DomObject? value) => Set(path, value?.Id);

        internal void Edit(string description, Action work) => Model.Edit(description, work);
        internal T Edit<T>(string description, Func<T> work) => Model.Edit(description, work);

        internal T Up<T>() where T : class
        {
            if (Owner != null) return Owner as T ?? Owner.Up<T>();
            if (typeof(T) == typeof(Root)) return (T)(object)Root;
            // The segment of a line of an older file is the line itself.
            for (var e = XmlNames.TypeOf(Xml) == GetType() ? Xml.Parent : Xml; e != null; e = e.Parent)
                if (XmlNames.TypeOf(e) is { } t && typeof(T).IsAssignableFrom(t)) return (T)(object)Model.Wrap(e)!;
            return null!;
        }

        internal T Within<T>() where T : DomCollectionBase
        {
            // Where the kind of the collection is not told, it is one of things like this.
            var things = typeof(IEnumerable<>).MakeGenericType(GetType());
            bool Fits(Type t) => typeof(T).IsAssignableFrom(t) && (t == typeof(T) || things.IsAssignableFrom(t));
            for (var owner = Up<DomObject>(); owner != null; owner = owner.Up<DomObject>())
            {
                if (XmlNames.PlaceOf(owner.GetType(), Fits) is { } place) return (T)owner.Items(place.Collection, place.Path);
                if (owner.GetType().GetProperties().FirstOrDefault(p => Fits(p.PropertyType) && p.GetIndexParameters().Length == 0 && !p.Name.StartsWith("Parent", StringComparison.Ordinal)) is { } property) return (T)property.GetValue(owner)!;
            }
            return null!;
        }

        /// <summary>The element of the installation that this is a part of.</summary>
        internal XElement InstallationXml => Xml.AncestorsAndSelf().FirstOrDefault(e => e.Name.LocalName == "Installation") ?? (Owner ?? Model.Project.DefaultInstallation).InstallationXml;

        private Dictionary<(Type, string), DomCollectionBase>? _collections;

        internal T Items<T>(string path) where T : DomCollectionBase => (T)Items(typeof(T), path);

        private DomCollectionBase Items(Type type, string path)
        {
            var made = Make(type, path, () => XmlNames.Select(Xml, path).Select(e => Model.Wrap(e)!));
            made.Path = path;
            return made;
        }

        internal T Make<T>(string key, Func<IEnumerable<DomObject>> source) where T : DomCollectionBase => (T)Make(typeof(T), key, source);

        private DomCollectionBase Make(Type type, string key, Func<IEnumerable<DomObject>> source)
        {
            lock (this)
            {
                _collections ??= [];
                if (_collections.TryGetValue((type, key), out var known)) return known;
                var made = (DomCollectionBase)Model.Create(type, Xml, this);
                made.Source = source;
                _collections[(type, key)] = made;
                return made;
            }
        }

        internal void Raise(string property) => PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(property));

        internal void RaiseFor(string attribute)
        {
            foreach (var p in XmlNames.PropertiesOf(GetType(), attribute)) Raise(p);
            foreach (var p in Dependents(attribute)) Raise(p);
        }

        /// <summary>Further properties that change with an attribute.</summary>
        internal virtual IEnumerable<string> Dependents(string attribute) => [];

        /// <summary>What an indexer of a collection compares with.</summary>
        internal virtual string? Key(string name) => Read(name switch
        {
            "version" => "MaskVersion",
            "applicationProgramChannelId" => "RefId",
            "datapointRoleId" => "Role",
            _ => char.ToUpperInvariant(name[0]) + name[1..],
        });
    }

    public abstract partial class DomCollectionBase
    {
        internal Func<IEnumerable<DomObject>> Source { get; set; } = () => [];
        /// <summary>Where its elements are, when it stands for some place in the file.</summary>
        internal string? Path { get; set; }

        private List<DomObject>? _items, _seen;
        private int _version;
        private NotifyCollectionChangedEventHandler? _changed;

        internal List<DomObject> List
        {
            get
            {
                lock (Model.CollectionGate)
                {
                    // What belongs to KNX itself stays as it is, but an import brings products.
                    if (_items == null || _version != Model.Version && (Model.IsLive(Xml) || Owner is Knx.Ets.Sdk.Root or Product.Manufacturer)) (_version, _items) = (Model.Version, Source().ToList());
                    return _items;
                }
            }
        }

        public int Count => List.Count;
        public IEnumerator<DomObject> GetEnumerator() => List.GetEnumerator();
        IEnumerator IEnumerable.GetEnumerator() => List.GetEnumerator();
        public override string ToString() => $"{GetType().Name} ({Count})";

        internal IEnumerator<T> Each<T>() => List.Cast<T>().GetEnumerator();
        internal T At<T>(int index) => List is var list && index >= 0 && index < list.Count ? (T)(object)list[index]
            : throw new ArgumentOutOfRangeException(nameof(index), index, $"Index out of range. Number of {typeof(T).Name} objects: {list.Count}.");
        internal IEnumerable<T> Of<T>() => List.OfType<T>();

        /// <summary>What an indexer finds by a name or a number: the first that has it.</summary>
        internal T Keyed<T>(string key, object value) where T : class
        {
            ArgumentNullException.ThrowIfNull(value);
            var text = XmlValue.Format(value);
            return List.Find(d => d.Key(key) == text) as T
                ?? (IsLenient ? null! : throw new ArgumentOutOfRangeException(key, value, $"{typeof(T).Name} with this {key} is not in the collection."));
        }

        /// <summary>The few collections that answer with nothing instead of an error.</summary>
        private bool IsLenient => this is Project.ParameterInstanceRefCollection or Project.RefParameterInstanceRefCollection or Product.ProductAttributeCollection
            or Usage.UsageCollection or Usage.UsageChannelCollection or Usage.UsageComObjectReferenceCollection;

        /// <summary>A name that nothing in the collection has yet: the numbers follow the name.</summary>
        internal string Unique(string name, bool numbered = false)
        {
            var all = List.Select(d => d.Read("Name")).ToHashSet();
            if (!numbered && !all.Contains(name)) return name;
            for (var i = 1; ; i++) if (!all.Contains($"{name} {i}")) return $"{name} {i}";
        }

        /// <summary>The name of a copy: Kitchen - copy (2).</summary>
        internal string UniqueCopy(string name)
        {
            var all = List.Select(d => d.Read("Name")).ToHashSet();
            if (!all.Contains(name += " - copy")) return name;
            for (var i = 2; ; i++) if (!all.Contains($"{name} ({i})")) return $"{name} ({i})";
        }

        internal void Remove(DomObject? item) => Remove([item ?? throw new ArgumentNullException(nameof(item))]);
        internal void Remove(IEnumerable<DomObject> items) { Edit(GetType().Name + ".Delete", () => Model.Remove(items.Select(i => i.Xml).ToList())); Model.Renew(); }

        /// <summary>The element that holds the elements of the collection.</summary>
        internal XElement Container()
        {
            // A path may name the places of several versions; a project keeps to the one that it has.
            var paths = (Path ?? "").Split('|').Select(p => p.LastIndexOf('/') is var i and >= 0 ? p[..i] : "").ToList();
            var path = paths.Find(p => p.Length == 0 || XmlNames.Select(Xml, p).Any()) ?? paths[0];
            return Model.Container(Xml, path);
        }

        /// <summary>The name of the elements of the collection.</summary>
        internal string ElementName
        {
            get
            {
                var names = Path!.Split('|').Select(p => p[(p.LastIndexOf('/') + 1)..]).Distinct().ToList();
                return names.Find(n => Container().Elements().Any(e => e.Name.LocalName == n)) ?? names[0];
            }
        }

        internal T Append<T>(XElement e) where T : DomObject
        {
            Model.File.Place(Container(), e);
            return Model.Wrap<T>(e);
        }

        internal event NotifyCollectionChangedEventHandler? Differs
        {
            add
            {
                if (_changed == null && value != null) { _seen = List; Model.Watch(this, true); }
                _changed += value;
            }
            remove
            {
                _changed -= value;
                if (_changed == null) Model.Watch(this, false);
            }
        }

        internal void Compare()
        {
            List<DomObject> old = _seen!, now = List;
            if (old.SequenceEqual(now)) return;
            _seen = now;
            var i = 0;
            while (i < old.Count && i < now.Count && old[i] == now[i]) i++;
            var e = new NotifyCollectionChangedEventArgs(NotifyCollectionChangedAction.Reset);
            if (now.Count == old.Count + 1 && now.Skip(i + 1).SequenceEqual(old.Skip(i))) e = new(NotifyCollectionChangedAction.Add, now[i], i);
            else if (now.Count == old.Count - 1 && old.Skip(i + 1).SequenceEqual(now.Skip(i))) e = new(NotifyCollectionChangedAction.Remove, old[i], i);
            _changed?.Invoke(this, e);
            Raise(nameof(Count));
        }
    }

    public abstract partial class DomCollection
    {
        public event NotifyCollectionChangedEventHandler? CollectionChanged { add => Differs += value; remove => Differs -= value; }
    }

    public abstract partial class RefCollection
    {
        public event NotifyCollectionChangedEventHandler? CollectionChanged { add => Differs += value; remove => Differs -= value; }
    }

    public abstract partial class ProjectRelatedObject
    {
        public Project.Project ParentProject => Model.Project;
        // Rules for projects that several people work on at once; nothing is locked here.
        public SplitAndMergeEditRuleResults? SplitAndMergeDeleteRuleResult => null;
        public SplitAndMergeEditRuleResults? SplitAndMergeEditRuleResult => null;
    }

    public abstract partial class ProjectRelatedObjectWithPuid
    {
        public virtual int Puid => Get<int>("Puid");
    }
}

namespace Knx.Ets.Sdk
{
    using Knx.Ets.Sdk.Product;

    public sealed partial class Root
    {
        public IEnumerable<UnifiedManufacturer> UnifiedManufacturers => Manufacturers.Of<Manufacturer>().Select(m => new UnifiedManufacturer { Of = m }).ToList();
        public IEnumerable<ExternalManufacturer> GlobalProductStoreManufacturers => [];
        public IEnumerable<ExternalOpenedProject> OtherOpenedProjects => [];
        public bool ImportProductData(string fileName) => false;
        public bool ImportProductData(IEnumerable<string> fileNames) => false;

        public void InternalizeProductData(UnifiedCatalogItem unifiedCatalogItem) => ArgumentNullException.ThrowIfNull(unifiedCatalogItem);

        public void InternalizeProductData(string hardwareId)
        {
            if (Model.Find(hardwareId) is not Hardware) throw new ArgumentException($"Hardware {hardwareId} is missing in the catalog.", nameof(hardwareId));
        }

        public void InternalizeProductData(string sourceProjectId, string hardwareId) =>
            throw new ArgumentException($"Project {sourceProjectId} is not open.", nameof(sourceProjectId));
    }
}

namespace Knx.Ets.Sdk.External
{
    using Knx.Ets.Sdk.Product;

    public partial class ExternalOpenedProject
    {
        internal Project.Project Of { get; init; } = null!;
        internal Model For { get; init; } = null!;
        public string Id => Of.Id;
        public string Name => Of.Name;
        public IEnumerable<ExternalManufacturer> Manufacturers => Of.Root.Manufacturers.Of<Manufacturer>()
            .Select(m => new ExternalManufacturer { Name = m.Name, KnxManufacturerId = (ushort)m.KnxManufacturerId, All = () => ExternalManufacturer.HardwareOf(Of.Model, m.Id), For = For }).ToList();
        public override bool Equals(object? obj) => obj is ExternalOpenedProject p && p.Of == Of;
        public override int GetHashCode() => Of.GetHashCode();
    }

    public partial class ExternalManufacturer
    {
        internal Func<IEnumerable<Hardware>> All { get; init; } = () => [];
        internal Model For { get; init; } = null!;
        public string Name { get; internal init; } = "";
        public ushort KnxManufacturerId { get; internal init; }
        public IEnumerable<ExternalHardware> HardwareCollection => All().Select(h => new ExternalHardware { Of = h, For = For }).ToList();
        internal static IEnumerable<Hardware> HardwareOf(Model m, string manufacturer) => (m.Find(manufacturer) as Manufacturer)?.Hardware.Of<Hardware>() ?? [];
    }

    public partial class ExternalHardware
    {
        internal Hardware Of { get; init; } = null!;
        internal Model For { get; init; } = null!;
        public string Id => Of.Id;
        public string Name => Of.Name;
        public ushort Version => Of.Get<ushort>("VersionNumber");
        public bool HasIndividualAddress => Of.Get<bool>("HasIndividualAddress");
        public bool HasApplicationProgram => Of.Get<bool>("HasApplicationProgram");
        public bool HasApplicationProgram2 => Of.Get<bool>("HasApplicationProgram2");
        public bool IsAccessory => Of.Get<bool>("IsAccessory");
        public bool IsChoke => Of.Get<bool>("IsChoke");
        public bool IsCoupler => Of.Get<bool>("IsCoupler");
        public bool IsPowerSupply => Of.Get<bool>("IsPowerSupply");
        public IEnumerable<ExternalProduct> Products => Of.Products.Of<global::Knx.Ets.Sdk.Product.Product>().Select(p => new ExternalProduct { Of = p }).ToList();
        public IEnumerable<ExternalHardware2Program> Hardware2Programs => Of.Hardware2Programs.Of<Hardware2Program>().Select(p => new ExternalHardware2Program { Of = p, For = For }).ToList();
    }

    public partial class ExternalProduct
    {
        internal global::Knx.Ets.Sdk.Product.Product Of { get; init; } = null!;
        public string Id => Of.Id;
        public string OrderNumber => Of.OrderNumber;
        public string Text => Of.Text;
    }

    public partial class ExternalHardware2Program
    {
        internal Hardware2Program Of { get; init; } = null!;
        internal Model For { get; init; } = null!;
        // The identifiers have all that is asked for, and the programs themselves may be large: M-00FA_A-0001-10-ABCD.
        private string[] Programs => [.. XmlNames.Select(Of.Xml, "ApplicationProgramRef").Select(e => (string?)e.Attribute("RefId")).OfType<string>()];
        private uint Part(int program, int part) => uint.TryParse(Programs.ElementAtOrDefault(program)?.Split('_')[^1].Split('-').ElementAtOrDefault(part), System.Globalization.NumberStyles.HexNumber, null, out var n) ? n : 0;

        public string Id => Of.Id;
        public string ApplicationProgramId => Programs.ElementAtOrDefault(0)!;
        public ushort ApplicationProgramNumber => (ushort)Part(0, 1);
        public byte ApplicationProgramVersion => (byte)Part(0, 2);
        public string ApplicationProgram2Id => Programs.ElementAtOrDefault(1)!;
        public ushort ApplicationProgram2Number => (ushort)Part(1, 1);
        public byte ApplicationProgram2Version => (byte)Part(1, 2);
        // Those of the project that asks, as apps compare them with its own.
        public IEnumerable<MediumType> MediumTypes => Of.MediumTypes.Select(m => For.Find(m.Id)).OfType<MediumType>().ToList();
        public string OriginalManufacturerId => Of.Read("OriginalManufacturer")!;
    }
}

namespace Knx.Ets.Sdk.Project
{
    using Tree = AppHost.ProjectModel.GroupObjectTree;

    public sealed partial class Folder
    {
        internal Device Of { get; init; } = null!;
        internal IGroupObjectTreeElement? Within { get; init; }
        public Device Parent => Of;
        public IGroupObjectTreeElement ParentTreeElement => Within!;
        public string ParameterBlockId { get; internal init; } = "";
        public string Text { get; internal init; } = "";
        public string Icon => (string?)(Of.Program is { } p ? XmlNames.Select(p.Xml, "Dynamic//ParameterBlock").FirstOrDefault(b => (string?)b.Attribute("Id") == ParameterBlockId) : null)?.Attribute("Icon") ?? "";
        public ObservableCollection<IGroupObjectTreeElement> ChildGroupTreeElements { get; } = [];
        public override string ToString() => Text;
        // The tree is made anew when something in the device changes, and the folders in it are still the same ones.
        public override bool Equals(object? obj) => obj is Folder f && f.Of == Of && f.ParameterBlockId == ParameterBlockId;
        public override int GetHashCode() => ParameterBlockId.GetHashCode(StringComparison.Ordinal);
    }

    public partial class GroupObjectTree
    {
        internal Device Of { get; init; } = null!;
        public Device Parent => Of;

        private object? _for;
        private List<IGroupObjectTreeElement> _top = [];
        private readonly Dictionary<IGroupObjectTreeElement, List<IGroupObjectTreeElement>> _children = [];
        private readonly Dictionary<IGroupObjectTreeElement, IGroupObjectTreeElement> _parents = [];

        /// <summary>What is in no channel and no folder stands at the end.</summary>
        public ObservableCollection<IGroupObjectTreeElement> TreeElements { get { Build(); return [.. _top]; } }
        internal IGroupObjectTreeElement? ParentOf(IGroupObjectTreeElement o) { Build(); return _parents.GetValueOrDefault(o); }
        internal IEnumerable<IGroupObjectTreeElement> ChildrenOf(IGroupObjectTreeElement o) { Build(); return _children.GetValueOrDefault(o) ?? []; }

        private void Build()
        {
            var shown = Of.Shown;
            if (ReferenceEquals(_for, shown)) return;
            _for = shown;
            _children.Clear();
            _parents.Clear();
            // With no program, keep the channel layout saved in the project.
            var tree = Of.Program is { } p ? Tree.Build(shown, p.Id, Of.Model.Ns, true) : Of.Xml.Element(Of.Model.Ns + "GroupObjectTree");
            _top = tree == null ? [.. Of.ActiveComObjectInstanceRefs.Of<ComObjectInstanceRef>()] : Fill(tree, null);

            List<IGroupObjectTreeElement> Fill(XElement at, IGroupObjectTreeElement? parent)
            {
                var all = new List<IGroupObjectTreeElement>();
                foreach (var node in at.Element(at.Name.Namespace + "Nodes")?.Elements() ?? [])
                {
                    var id = Of.FullId((string?)node.Attribute("RefId") ?? "");
                    IGroupObjectTreeElement? made = (string?)node.Attribute("Type") == "Channel" ? Of.ChannelInstances.Of<ChannelInstance>().FirstOrDefault(c => c.RefId == id)
                        : new Folder { Of = Of, Within = parent, ParameterBlockId = id, Text = (string?)node.Attribute("Text") ?? "" };
                    // A channel that nothing is known of does not hide what is in it.
                    if (made == null) { all.AddRange(Fill(node, parent)); continue; }
                    Put(made);
                    _children[made] = Fill(node, made);
                    if (made is Folder f) foreach (var c in _children[made]) f.ChildGroupTreeElements.Add(c);
                }
                foreach (var o in ((string?)at.Attribute("GroupObjectInstances") ?? "").Split(' ', StringSplitOptions.RemoveEmptyEntries).Select(Of.Object).OrderBy(o => o.Number)) Put(o);
                return all;

                void Put(IGroupObjectTreeElement e) { all.Add(e); if (parent != null) _parents[e] = parent; }
            }
        }
    }
}

// Group addresses and their ranges.

namespace Knx.Ets.Sdk.Project
{
    /// <summary>Picks free addresses.</summary>
    internal static class Free
    {
        /// <param name="start">Where to begin with StartWith, and how far to go from the source with WithOffset.</param>
        public static int Next(ICollection<int> used, int min, int max, AddressAllocations how, int start = 0, int? source = null)
        {
            var all = Enumerable.Range(min, Math.Max(0, max - min + 1));
            IEnumerable<int> wanted = how switch
            {
                AddressAllocations.Append => Enumerable.Range(Math.Max(min, used.DefaultIfEmpty(min - 1).Max() + 1), 1),
                AddressAllocations.StartWith => all.Where(n => n >= start),
                AddressAllocations.WithOffset when source is { } s => [s + start],
                AddressAllocations.LastFree => all.Reverse(),
                _ => all,
            };
            var found = wanted.Where(n => n >= min && n <= max && !used.Contains(n)).Select(n => (int?)n).FirstOrDefault();
            if (found == null && how == AddressAllocations.Append) return Next(used, min, max, AddressAllocations.FirstFree);
            return found ?? throw new ValidationResultException { Text = $"No free address between {min} and {max}." };
        }
    }

    public sealed partial class GroupAddress
    {
        private GroupAddressStyle Style => Model.Project.GroupAddressStyle;
        internal override IEnumerable<string> Dependents(string attribute) => attribute switch
        {
            "Address" => ["AddressValue", "AddressString", "SubGroupAddress"],
            "DatapointType" => ["DatapointTypeObject", "ObjectSize"],
            _ => [],
        };
        public override string ToString() => $"{AddressString} {Name}";

        public ushort Address
        {
            get => Get<ushort>("Address");
            set
            {
                if (value == Address) return;
                if (value == 0 || Parent is { } range && (value < range.RangeStart || value > range.RangeEnd))
                    throw new ValueOutOfRangeException { Text = $"Group address {new GroupAddressValue(value).ToString(Style)} is outside of its group range.", MinValue = (ushort)Math.Max(1, (int)(Parent?.RangeStart ?? 1)), MaxValue = (ushort)(Parent?.RangeEnd ?? 65535) };
                if (ParentInstallation.ByAddress.ContainsKey(value)) throw new ValueNotUniqueException { Text = $"Group address {new GroupAddressValue(value).ToString(Style)} is already in use." };
                Edit("GroupAddress.Address", () =>
                {
                    Set("Address", value);
                    Renumbered([this]);
                });
            }
        }

        /// <summary>The devices that are linked with some group addresses have their numbers in the memory, and have to be loaded anew.</summary>
        internal static void Renumbered(IEnumerable<GroupAddress> all)
        {
            foreach (var o in all.SelectMany(g => g.Model.LinksTo(g.Id)).DistinctBy(o => o.Parent).ToList()) o.Touched("Links");
        }

        public GroupAddressValue AddressValue { get => new(Address); set => Address = value.Address; }
        public string AddressString => AddressValue.ToString(Style);
        public ushort SubGroupAddress => Style == GroupAddressStyle.ThreeLevel ? AddressValue.ThreeLevelSubGroupAddress : Style == GroupAddressStyle.TwoLevel ? AddressValue.TwoLevelSubGroupAddress : Address;
        public GroupRange GroupRange => Parent;

        /// <summary>A datapoint type, a subtype, or nothing.</summary>
        public DomObject DatapointTypeObject { get => Read("DatapointType")?.Split(' ')[0] is { Length: > 0 } id ? Model.Find(id)! : null!; set => Set("DatapointType", value?.Id); }
        public RefDatapointTypeCollection DatapointType => Make<RefGroupAddressDatapointTypeCollection>("DatapointType", () => Product.ComObjectBase.Datapoints(this));
        public ObjectSize? ObjectSize => DatapointTypeObject switch
        {
            DatapointType t => t.ObjectSize,
            DatapointSubtype s => s.Parent.ObjectSize,
            _ => Connectors.Of<Connector>().FirstOrDefault()?.Parent.ObjectSize,
        };

        public RefConnectorCollection Connectors => Make<RefConnectorCollection>("All", () => Model.LinksTo(Id).Select(o => o.To(Id)));
        public bool IsConnected => Model.IsLinked(Id);
        public bool Unfiltered { get => Get<bool>("Unfiltered"); set => Set("Unfiltered", value); }

        public Connector Link(ComObjectInstanceRef comObjectInstanceRef) => comObjectInstanceRef.Link(this);
        public IEnumerable<Connector> Link(IEnumerable<ComObjectInstanceRef> comObjectInstanceRefs) => Edit("GroupAddress.Link", () => comObjectInstanceRefs.Select(o => o.Link(this)).ToList());
        public void Unlink(ComObjectInstanceRef comObjectInstanceRef) => comObjectInstanceRef.Unlink(this);
        public void Unlink(IEnumerable<ComObjectInstanceRef> comObjectInstanceRefs) => Edit("GroupAddress.Unlink", () => { foreach (var o in comObjectInstanceRefs.ToList()) o.Unlink(this); });
    }

    public sealed partial class GroupRange
    {
        public static int MaxMainGroups => 32;
        public static int MaxMiddleGroupsInMainGroup => 8;
        internal override IEnumerable<string> Dependents(string attribute) => attribute == "RangeStart" ? ["Address"] : [];
        public override string ToString() => $"{Address} {Name}".Trim();
        public bool Unfiltered { get => Get<bool>("Unfiltered"); set => Set("Unfiltered", value); }

        public GroupRangeType Type => Model.Project.GroupAddressStyle switch
        {
            GroupAddressStyle.ThreeLevel => ParentRange == null ? GroupRangeType.ThreeLevelMainGroup : GroupRangeType.ThreeLevelMiddleGroup,
            GroupAddressStyle.TwoLevel => GroupRangeType.TwoLevelMainGroup,
            _ => GroupRangeType.Free,
        };

        /// <summary>The number of a main or middle group.</summary>
        public ushort? Address
        {
            get => Type switch
            {
                GroupRangeType.ThreeLevelMainGroup or GroupRangeType.TwoLevelMainGroup => (ushort)(RangeStart >> 11),
                GroupRangeType.ThreeLevelMiddleGroup => (ushort)(RangeStart >> 8 & 7),
                _ => null,
            };
            set
            {
                if (value is not { } number || Address is not { } old || old == number) return;
                if (number >= (Type == GroupRangeType.ThreeLevelMiddleGroup ? MaxMiddleGroupsInMainGroup : MaxMainGroups)) throw new ValueOutOfRangeException { Text = $"The group number must be between 0 and {(Type == GroupRangeType.ThreeLevelMiddleGroup ? MaxMiddleGroupsInMainGroup : MaxMainGroups) - 1}, not {number}.", MinValue = (ushort)0, MaxValue = (ushort)((Type == GroupRangeType.ThreeLevelMiddleGroup ? MaxMiddleGroupsInMainGroup : MaxMainGroups) - 1) };
                var siblings = ((DomCollectionBase)ParentCollection).Of<GroupRange>();
                if (siblings.Any(r => r != this && r.Address == number)) throw new ValueNotUniqueException { Text = $"Group number {number} is already in use." };
                Edit("GroupRange.Address", () => Shift((number - old) * (Type == GroupRangeType.ThreeLevelMiddleGroup ? 256 : 2048)));
            }
        }

        /// <summary>Moves the range with all that is in it.</summary>
        internal void Shift(int by)
        {
            // A free range begins where it likes. A main or a middle group begins with a whole number of them.
            var isFree = Type == GroupRangeType.Free;
            foreach (var r in Xml.DescendantsAndSelf().Where(e => e.Name.LocalName == "GroupRange"))
            {
                // Nothing has the address 0, so the first range begins with 1.
                r.SetAttributeValue("RangeStart", isFree ? (int)r.Attribute("RangeStart")! + by : Math.Max(1, (int)r.Attribute("RangeStart")! / 256 * 256 + by));
                r.SetAttributeValue("RangeEnd", (int)r.Attribute("RangeEnd")! + by);
            }
            var all = Xml.Descendants().Where(e => e.Name.LocalName == "GroupAddress").Select(a => (Of: a, Now: (int)a.Attribute("Address")! + by)).ToList();
            foreach (var (a, now) in all) a.SetAttributeValue("Address", now != 0 ? now : Free.Next([.. all.Select(o => o.Now)], 1, (int)a.Parent!.Attribute("RangeEnd")!, AddressAllocations.FirstFree));
            if (by != 0) GroupAddress.Renumbered(AllGroupAddressesInRange.Of<GroupAddress>());
        }

        public RefGroupAddressCollection AllGroupAddressesInRange => Make<RefGroupAddressCollection>("All", () => XmlNames.Select(Xml, "/GroupAddress").Select(Model.Wrap<GroupAddress>));

        public void Move(GroupAddress sourceGroupAddress, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Move([sourceGroupAddress], addressAllocations, startAddressOrOffset);
        public void Move(IEnumerable<GroupAddress> sourceGroupAddresses, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Edit("GroupRange.Move", () =>
        {
            var (all, renumbered) = (sourceGroupAddresses.ToList(), new List<GroupAddress>());
            foreach (var g in all)
            {
                var address = GroupAddresses.Next(addressAllocations, startAddressOrOffset, g.Address);
                if (address != g.Address) renumbered.Add(g);
                g.Xml.Remove();
                Xml.Add(g.Xml);
                // Not before: the history does not see what happens to an element that is nowhere.
                g.Xml.SetAttributeValue("Address", address);
            }
            GroupAddress.Renumbered(renumbered);
        });
        public void Move(GroupRange sourceGroupRange, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Move([sourceGroupRange], addressAllocations, startAddressOrOffset);
        public void Move(IEnumerable<GroupRange> sourceGroupRanges, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => GroupRanges.Take(sourceGroupRanges, addressAllocations, startAddressOrOffset);
    }

    public sealed partial class GroupAddressCollection
    {
        private GroupRange Range => (GroupRange)Owner!;

        /// <param name="start">An address, or one counted from the beginning of the range.</param>
        internal int Next(AddressAllocations how, int start, int? source = null)
        {
            int min = Range.RangeStart, max = Range.RangeEnd, first = min / 256 * 256;
            return Free.Next(Range.ParentInstallation.Addresses, min, max, how, how == AddressAllocations.StartWith && start < first ? first + start : start, source);
        }

        public IEnumerable<GroupAddress> Add(ushort count) => Add("", count);
        public IEnumerable<GroupAddress> Add(string name, ushort count) => Add(name, count, AddressAllocations.FirstFree);
        public IEnumerable<GroupAddress> Add(string name, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Edit("GroupAddressCollection.Add", () =>
            Enumerable.Range(0, count).Select(_ => Append<GroupAddress>(Model.New("GroupAddress", "GA", InstallationXml,
                new XAttribute("Address", Next(addressAllocations, startAddressOrOffset)), new XAttribute("Name", Unique(string.IsNullOrEmpty(name) ? "New group address" : name, count > 1))))).ToList());

        /// <summary>Adds one at an address that is known to be free. Looking for a free one takes the longer the more there are.</summary>
        internal GroupAddress AddAt(string name, ushort address) => Edit("GroupAddressCollection.Add", () => Append<GroupAddress>(Model.New("GroupAddress", "GA", InstallationXml, new XAttribute("Address", address), new XAttribute("Name", name))));

        public IEnumerable<GroupAddress> Copy(IEnumerable<GroupAddress> sourceGroupAddresses, ushort copyCount) => Copy(sourceGroupAddresses, copyCount, AddressAllocations.FirstFree);
        public IEnumerable<GroupAddress> Copy(IEnumerable<GroupAddress> sourceGroupAddresses, ushort copyCount, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Edit("GroupAddressCollection.Copy", () =>
            Enumerable.Range(1, copyCount).SelectMany(i => sourceGroupAddresses.ToList().Select(g =>
            {
                var address = Next(addressAllocations, addressAllocations == AddressAllocations.WithOffset ? startAddressOrOffset * i : startAddressOrOffset, g.Address);
                var copy = Model.Copy(g.Xml, InstallationXml);
                copy.SetAttributeValue("Address", address);
                return Append<GroupAddress>(copy);
            })).ToList());
    }

    public sealed partial class ReadOnlyGroupAddressCollection
    {
        public GroupAddress this[ushort address] => ((Installation)Owner!).ByAddress.TryGetValue(address, out var g) ? g : throw new ArgumentOutOfRangeException(nameof(address), address, "The group address does not exist.");
    }

    public sealed partial class GroupRangeCollection
    {
        // A main group holds 2048 addresses, a middle group 256.
        private int Width => Model.Project.GroupAddressStyle == GroupAddressStyle.Free ? 0 : Owner is GroupRange ? 256 : 2048;
        private int First => Owner is GroupRange r ? r.RangeStart / 256 * 256 : 0;

        private int Next(AddressAllocations how, int start, int? source = null) =>
            Free.Next([.. this.Of<GroupRange>().Select(r => (int)(r.Address ?? 0))], 0, (Owner is GroupRange ? GroupRange.MaxMiddleGroupsInMainGroup : GroupRange.MaxMainGroups) - 1, how, start, source);

        public IEnumerable<GroupRange> Add(ushort count) => Add("", count);
        public IEnumerable<GroupRange> Add(string name, ushort count) => Add(name, count, AddressAllocations.FirstFree, 0);
        public IEnumerable<GroupRange> Add(string name, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Add(name, count, addressAllocations, startAddressOrOffset, 500);

        public IEnumerable<GroupRange> Add(string name, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0, ushort rangeWidth = 500) => Edit("GroupRangeCollection.Add", () =>
        {
            if (Width == 256 && ((GroupRange)Owner!).ParentRange != null || Width == 256 && Model.Project.GroupAddressStyle == GroupAddressStyle.TwoLevel) throw new ValidationResultException { Text = "This group cannot contain other groups." };
            return Enumerable.Range(0, count).Select(_ =>
            {
                int start, end;
                if (Width > 0)
                {
                    start = First + Next(addressAllocations, startAddressOrOffset) * Width;
                    end = start + Width - 1;
                }
                else
                {
                    // Free ranges may be anywhere, as long as they do not overlap.
                    var last = Owner is GroupRange o ? o.RangeEnd : ushort.MaxValue;
                    start = Owner is GroupRange p ? p.RangeStart : 1;
                    if (addressAllocations == AddressAllocations.StartWith) start = startAddressOrOffset;
                    foreach (var r in this.Of<GroupRange>().OrderBy(r => r.RangeStart)) if (start <= r.RangeEnd && start + rangeWidth > r.RangeStart) start = r.RangeEnd + 1;
                    end = start + rangeWidth - 1;
                    if (end > last) throw new ValidationResultException { Text = $"No free group address range of width {rangeWidth}." };
                }
                return Append<GroupRange>(Model.New("GroupRange", "GR", InstallationXml, new XAttribute("RangeStart", Math.Max(1, start)), new XAttribute("RangeEnd", end),
                    new XAttribute("Name", Unique(!string.IsNullOrEmpty(name) ? name : Width == 256 ? "New middle group" : Width == 2048 ? "New main group" : "New group range", count > 1))));
            }).ToList();
        });

        public IEnumerable<GroupRange> Copy(IEnumerable<GroupRange> sourceGroupRanges, ushort copyCount) => Copy(sourceGroupRanges, copyCount, AddressAllocations.FirstFree);
        public IEnumerable<GroupRange> Copy(IEnumerable<GroupRange> sourceGroupRanges, ushort copyCount, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Edit("GroupRangeCollection.Copy", () =>
            Enumerable.Range(1, copyCount).SelectMany(i => sourceGroupRanges.ToList().Select(r =>
                Place(Model.Copy(r.Xml, InstallationXml), r.Address, addressAllocations, addressAllocations == AddressAllocations.WithOffset ? startAddressOrOffset * i : startAddressOrOffset))).ToList());

        internal void Take(IEnumerable<GroupRange> ranges, AddressAllocations how, int start) => Edit("GroupRange.Move", () =>
        {
            foreach (var r in ranges.ToList())
            {
                // A main group stays one, and a middle group too: they are of another size.
                if (Owner is GroupRange o && o.Xml.AncestorsAndSelf().Contains(r.Xml) || Width > 0 && r.ParentRange == null != Owner is not GroupRange) throw new InvalidOperationException($"{r} cannot be moved there.");
                // Alone it would be a main group.
                var number = r.Address;
                r.Xml.Remove();
                Place(r.Xml, number, how, start);
            }
        });

        private GroupRange Place(XElement e, int? source, AddressAllocations how, int start)
        {
            int from, to;
            if (Width == 0)
            {
                // Free ranges may be anywhere, as long as they do not overlap. What is in one stays where it is in it.
                from = (int)e.Attribute("RangeStart")!;
                to = Room(e, (int)e.Attribute("RangeEnd")! - from, how, start, from);
            }
            else
            {
                from = (int)e.Attribute("RangeStart")! / Width * Width;
                to = First + Next(how, start, source) * Width;
            }
            var r = Append<GroupRange>(e);
            r.Shift(to - from);
            return r;
        }

        /// <summary>Where a free range finds room among the others here. It is chosen as a single address is, for as many addresses as the range has.</summary>
        /// <param name="but">The range itself, when it is here already.</param>
        /// <param name="width">How many addresses it has, less one.</param>
        /// <param name="start">Where to begin with StartWith, and how far to go from the source with WithOffset.</param>
        private int Room(XElement but, int width, AddressAllocations how, int start, int source)
        {
            var (least, most) = Owner is GroupRange o ? ((int)o.RangeStart, (int)o.RangeEnd) : (1, ushort.MaxValue);
            var taken = this.Of<GroupRange>().Where(r => r.Xml != but).Select(r => (First: (int)r.RangeStart, Last: (int)r.RangeEnd)).ToList();
            // A free range may hold addresses beside its ranges. An address is in the way as a range is, wherever it hangs.
            taken.AddRange(XmlNames.Select(InstallationXml, "GroupAddresses//GroupAddress").Select(a => (int)a.Attribute("Address")!)
                .Where(a => a >= least && a <= most && !taken.Exists(t => t.First <= a && a <= t.Last)).Select(a => (a, a)).ToList());
            bool Fits(int first) => first >= least && first + width <= most && !taken.Exists(t => t.First <= first + width && first <= t.Last);
            // The first room is at the very beginning, or behind one of the others.
            var behind = taken.Select(t => t.Last + 1).Prepend(least).Order().ToList();
            IEnumerable<int> wanted = how switch
            {
                AddressAllocations.Append => behind.TakeLast(1),
                AddressAllocations.StartWith => behind.Where(n => n > start).Prepend(start),
                AddressAllocations.WithOffset => [source + start],
                AddressAllocations.LastFree => taken.Select(t => t.First - 1 - width).Append(most - width).OrderDescending(),
                _ => behind,
            };
            var found = wanted.Where(Fits).Select(n => (int?)n).FirstOrDefault();
            if (found == null && how == AddressAllocations.Append) found = behind.Where(Fits).Select(n => (int?)n).FirstOrDefault();
            return found ?? throw new ValidationResultException { Text = $"No free group address range of width {width + 1}." };
        }
    }

    /// <summary>What copies of devices do with the group addresses of the originals.</summary>
    public partial class GroupAddressStrategy
    {
        internal bool KeepsLinks { get; private init; }
        internal GroupRange? Range { get; private init; }
        internal AddressAllocations Allocations { get; private init; }
        internal int Start { get; private init; }

        public static GroupAddressStrategy Keep() => new() { KeepsLinks = true };
        public static GroupAddressStrategy DontCopy() => new();
        public static GroupAddressStrategy CreateNewThisRange(GroupRange targetRange, AddressAllocations addressAllocations) => new() { Range = targetRange, Allocations = addressAllocations };
        public static GroupAddressStrategy CreateNewThisRange(GroupRange targetRange, AddressAllocations addressAllocations, int offset) => new() { Range = targetRange, Allocations = addressAllocations, Start = offset };
        public static GroupAddressStrategy CreateNewThisRange(GroupRange targetRange, AddressAllocations addressAllocations, ushort startValue) => new() { Range = targetRange, Allocations = addressAllocations, Start = startValue };

        /// <summary>Gives the devices in a copy their links: the same, none, or to copies of the group addresses.</summary>
        internal void Apply(Model model, XElement copy, Dictionary<string, GroupAddress> made)
        {
            if (KeepsLinks) return;
            foreach (var e in copy.DescendantsAndSelf().Where(e => e.Name.LocalName == "DeviceInstance").ToList())
                foreach (var o in XmlNames.Select(e, "ComObjectInstanceRefs/ComObjectInstanceRef").ToList())
                {
                    var links = model.Wrap<Device>(e).Object((string)o.Attribute("RefId")!);
                    var old = links.Links.Select(model.Find).OfType<GroupAddress>().ToList();
                    if (old.Count == 0) continue;
                    links.Unlink(old);
                    if (Range != null) links.Link(old.Select(g => made.TryGetValue(g.Id, out var copied) ? copied : made[g.Id] = Range.GroupAddresses.Copy([g], 1, Allocations, (ushort)Start).First()));
                }
        }
    }
}

// The steps of a download, as an app puts them together for a device.
namespace Knx.Ets.Sdk.LoadControls
{
    public abstract partial class LoadControl
    {
        internal LoadControl() { }
        public override string ToString() => $"{GetType().Name} {string.Join(", ", GetType().GetProperties().Where(p => !p.Name.StartsWith("InitializedBy", StringComparison.Ordinal))
            .Select(p => (p.Name, Value: p.GetValue(this))).Select(p => $"{p.Name}={(p.Value is byte[] b ? Convert.ToHexString(b) : p.Value)}"))}".TrimEnd();

        private protected static LdCtrlMemAddrSpace Space(ResourceAddressSpace of) => of switch
        {
            ResourceAddressSpace.StandardMemory => LdCtrlMemAddrSpace.Standard,
            ResourceAddressSpace.UserMemory => LdCtrlMemAddrSpace.User,
            ResourceAddressSpace.LCSlaveMemory => LdCtrlMemAddrSpace.LCSlave,
            ResourceAddressSpace.LCFilterMemory => LdCtrlMemAddrSpace.LCFilter,
            _ => throw new ArgumentOutOfRangeException(nameof(of), of, $"Address space {of} is not supported by load controls."),
        };
    }

    public partial class LoadControls
    {
        private readonly List<LoadControl> _all = [];
        private List<LoadControl> Changeable => IsReadOnly ? throw new NotSupportedException("The load controls are read-only.") : _all;

        public int Count => _all.Count;
        public bool IsReadOnly { get; private init; }
        public LoadControl this[int index] { get => _all[index]; set => Changeable[index] = value; }
        public void Add(LoadControl loadControl) => Changeable.Add(loadControl ?? throw new ArgumentNullException(nameof(loadControl)));
        public void Clear() => Changeable.Clear();
        public bool Contains(LoadControl loadControl) => _all.Contains(loadControl);
        public void CopyTo(LoadControl[] array, int arrayIndex) => _all.CopyTo(array, arrayIndex);
        public IEnumerator<LoadControl> GetEnumerator() => _all.GetEnumerator();
        public int IndexOf(LoadControl item) => _all.IndexOf(item);
        public void Insert(int index, LoadControl item) => Changeable.Insert(index, item ?? throw new ArgumentNullException(nameof(item)));
        public bool Remove(LoadControl loadControl) => Changeable.Remove(loadControl);
        public void RemoveAt(int index) => Changeable.RemoveAt(index);

        /// <summary>The same steps, which the one who gets them cannot change.</summary>
        public static LoadControls ReadOnly(LoadControls loadControls)
        {
            var to = new LoadControls { IsReadOnly = true };
            to._all.AddRange(loadControls._all);
            return to;
        }

        public override string ToString() => string.Join(Environment.NewLine, _all);
        public void WriteAsInfoLog(Logger logger) { foreach (var c in _all) logger.Info(c); }
    }

    public sealed partial class AbsSegment
    {
        public AbsSegment(byte lsmIndex, ushort startAddress, ushort size, byte access, byte memoryType, byte segmentType, byte segmentFlags) => (LsmIndex, Address, Size, Access, MemoryType, SegmentType, SegmentFlags, InitializedByLsmIndex) = (lsmIndex, startAddress, size, access, memoryType, segmentType, segmentFlags, true);
        public AbsSegment(ushort objectType, byte occurrence, ushort startAddress, ushort size, byte access, byte memoryType, byte segmentType, byte segmentFlags) => (ObjectType, OccurrenceIndex, Address, Size, Access, MemoryType, SegmentType, SegmentFlags, InitializedByObjectType) = (objectType, occurrence, startAddress, size, access, memoryType, segmentType, segmentFlags, true);
        public byte Access { get; }
        public ushort Address { get; }
        public bool InitializedByLsmIndex { get; }
        public bool InitializedByObjectType { get; }
        public byte LsmIndex { get; }
        public byte MemoryType { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
        public byte SegmentFlags { get; }
        public byte SegmentType { get; }
        public ushort Size { get; }
    }

    public sealed partial class CompareMem
    {
        public CompareMem(ResourceAddressSpace addressSpace, uint address, uint size, byte[] inlineData) => (AddressSpace, Address, Size, InlineData) = (Space(addressSpace), address, size, inlineData ?? throw new ArgumentNullException(nameof(inlineData)));
        public CompareMem(uint address, uint size, byte[] inlineData) => (Address, Size, InlineData) = (address, size, inlineData ?? throw new ArgumentNullException(nameof(inlineData)));
        public uint Address { get; }
        public LdCtrlMemAddrSpace AddressSpace { get; }
        public byte[] InlineData { get; } = [];
        public uint Size { get; }
    }

    public sealed partial class CompareProp
    {
        public CompareProp(byte objectIndex, byte propId, byte[] inlineData) => (ObjectIndex, PropertyIdentifier, InlineData, InitializedByObjectIndex, StartElement, Count) = (objectIndex, propId, inlineData ?? throw new ArgumentNullException(nameof(inlineData)), true, 1, 1);
        public CompareProp(byte objectIndex, byte propId, ushort startElement, ushort count, byte[] inlineData) => (ObjectIndex, PropertyIdentifier, StartElement, Count, InlineData, InitializedByObjectIndex) = (objectIndex, propId, startElement, count, inlineData ?? throw new ArgumentNullException(nameof(inlineData)), true);
        public CompareProp(ushort objectType, byte occurrence, byte propId, byte[] inlineData) => (ObjectType, OccurrenceIndex, PropertyIdentifier, InlineData, InitializedByObjectType, StartElement, Count) = (objectType, occurrence, propId, inlineData ?? throw new ArgumentNullException(nameof(inlineData)), true, 1, 1);
        public CompareProp(ushort objectType, byte occurrence, byte propId, ushort startElement, ushort count, byte[] inlineData) => (ObjectType, OccurrenceIndex, PropertyIdentifier, StartElement, Count, InlineData, InitializedByObjectType) = (objectType, occurrence, propId, startElement, count, inlineData ?? throw new ArgumentNullException(nameof(inlineData)), true);
        public ushort Count { get; }
        public bool InitializedByObjectIndex { get; }
        public bool InitializedByObjectType { get; }
        public byte[] InlineData { get; } = [];
        public byte ObjectIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
        public ushort PropertyIdentifier { get; }
        public ushort StartElement { get; }
    }

    public sealed partial class CompareRelMem
    {
        public CompareRelMem(byte objectIndex, uint offset, uint size, byte[] inlineData) => (ObjectIndex, Offset, Size, InlineData) = (objectIndex, offset, size, inlineData ?? throw new ArgumentNullException(nameof(inlineData)));
        public CompareRelMem(ushort objectType, byte occurrence, uint offset, uint size, byte[] inlineData) => (ObjectType, OccurrenceIndex, Offset, Size, InlineData) = (objectType, occurrence, offset, size, inlineData ?? throw new ArgumentNullException(nameof(inlineData)));
        public byte[] InlineData { get; } = [];
        public byte ObjectIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
        public uint Offset { get; }
        public uint Size { get; }
    }

    public sealed partial class DeclarePropDesc
    {
        public DeclarePropDesc(byte objectIndex, byte propId, PropType propType, ushort maxElements, byte readAccess, byte writeAccess, bool writable) => (ObjectIndex, PropertyIdentifier, PropertyType, MaxElements, ReadAccess, WriteAccess, Writable, InitializedByObjectIndex) = (objectIndex, propId, propType, maxElements, readAccess, writeAccess, writable, true);
        public DeclarePropDesc(ushort objectType, byte occurrence, byte propId, PropType propType, ushort maxElements, byte readAccess, byte writeAccess, bool writable) => (ObjectType, OccurrenceIndex, PropertyIdentifier, PropertyType, MaxElements, ReadAccess, WriteAccess, Writable, InitializedByObjectType) = (objectType, occurrence, propId, propType, maxElements, readAccess, writeAccess, writable, true);
        public bool InitializedByObjectIndex { get; }
        public bool InitializedByObjectType { get; }
        public ushort MaxElements { get; }
        public byte ObjectIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
        public ushort PropertyIdentifier { get; }
        public PropType PropertyType { get; }
        public byte ReadAccess { get; }
        public bool Writable { get; }
        public byte WriteAccess { get; }
    }

    public sealed partial class Delay
    {
        public Delay(TimeSpan time) => MilliSeconds = checked((ushort)time.TotalMilliseconds);
        public Delay(ushort milliSeconds) => MilliSeconds = milliSeconds;
        public ushort MilliSeconds { get; }
    }

    public sealed partial class InvokeFunctionProp
    {
        public InvokeFunctionProp(byte objIndex, byte propId) => (ObjectIndex, PropertyIdentifier, InitializedByObjectIndex) = (objIndex, propId, true);
        public InvokeFunctionProp(byte objIndex, byte propId, byte[] inlineData) => (ObjectIndex, PropertyIdentifier, InlineData, InitializedByObjectIndex) = (objIndex, propId, inlineData ?? throw new ArgumentNullException(nameof(inlineData)), true);
        public InvokeFunctionProp(ushort objectType, byte occurrence, byte propId) => (ObjectType, OccurrenceIndex, PropertyIdentifier, InitializedByObjectType) = (objectType, occurrence, propId, true);
        public InvokeFunctionProp(ushort objectType, byte occurrence, byte propId, byte[] inlineData) => (ObjectType, OccurrenceIndex, PropertyIdentifier, InlineData, InitializedByObjectType) = (objectType, occurrence, propId, inlineData ?? throw new ArgumentNullException(nameof(inlineData)), true);
        public bool InitializedByObjectIndex { get; }
        public bool InitializedByObjectType { get; }
        public byte[] InlineData { get; } = [];
        public byte ObjectIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
        public ushort PropertyIdentifier { get; }
    }

    public sealed partial class Load
    {
        public Load(byte lsmIndex) => (LsmIndex, InitializedByLsmIndex) = (lsmIndex, true);
        public Load(ushort objectType, byte occurrence) => (ObjectType, OccurrenceIndex, InitializedByObjectType) = (objectType, occurrence, true);
        public bool InitializedByLsmIndex { get; }
        public bool InitializedByObjectType { get; }
        public byte LsmIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
    }

    public sealed partial class LoadCompleted
    {
        public LoadCompleted(byte lsmIndex) => (LsmIndex, InitializedByLsmIndex) = (lsmIndex, true);
        public LoadCompleted(ushort objectType, byte occurrence) => (ObjectType, OccurrenceIndex, InitializedByObjectType) = (objectType, occurrence, true);
        public bool InitializedByLsmIndex { get; }
        public bool InitializedByObjectType { get; }
        public byte LsmIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
    }

    public sealed partial class LoadImageMem
    {
        public LoadImageMem(ResourceAddressSpace addressSpace, uint address, uint size) => (AddressSpace, Address, Size) = (Space(addressSpace), address, size);
        public LoadImageMem(uint address, uint size) => (Address, Size) = (address, size);
        public uint Address { get; }
        public LdCtrlMemAddrSpace AddressSpace { get; }
        public uint Size { get; }
    }

    public sealed partial class LoadImageProp
    {
        public LoadImageProp(byte objectIndex, byte propId) => (ObjectIndex, PropertyIdentifier, InitializedByObjectIndex, StartElement, Count) = (objectIndex, propId, true, 1, 1);
        public LoadImageProp(byte objectIndex, byte propId, ushort startElement, ushort count) => (ObjectIndex, PropertyIdentifier, StartElement, Count, InitializedByObjectIndex) = (objectIndex, propId, startElement, count, true);
        public LoadImageProp(ushort objectType, byte occurrence, byte propId) => (ObjectType, OccurrenceIndex, PropertyIdentifier, InitializedByObjectType, StartElement, Count) = (objectType, occurrence, propId, true, 1, 1);
        public LoadImageProp(ushort objectType, byte occurrence, byte propId, ushort startElement, ushort count) => (ObjectType, OccurrenceIndex, PropertyIdentifier, StartElement, Count, InitializedByObjectType) = (objectType, occurrence, propId, startElement, count, true);
        public ushort Count { get; }
        public bool InitializedByObjectIndex { get; }
        public bool InitializedByObjectType { get; }
        public byte ObjectIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
        public ushort PropertyIdentifier { get; }
        public ushort StartElement { get; }
    }

    public sealed partial class LoadImageRelMem
    {
        public LoadImageRelMem(byte objectIndex, uint offset, uint size) => (ObjectIndex, Offset, Size) = (objectIndex, offset, size);
        public LoadImageRelMem(ushort objectType, byte occurrence, uint offset, uint size) => (ObjectType, OccurrenceIndex, Offset, Size) = (objectType, occurrence, offset, size);
        public byte ObjectIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
        public uint Offset { get; }
        public uint Size { get; }
    }

    public sealed partial class MapError
    {
        public MapError(byte ldCtrlFilter, uint originalError, uint mappedError) => (LdCtrlFilter, OriginalError, MappedError) = (ldCtrlFilter, originalError, mappedError);
        public MapError(uint originalError, uint mappedError) => (OriginalError, MappedError) = (originalError, mappedError);
        public byte LdCtrlFilter { get; }
        public uint MappedError { get; }
        public uint OriginalError { get; }
    }

    public sealed partial class MaxLength
    {
        public MaxLength(byte lsmIndex, uint size) => (LsmIndex, Size, InitializedByLsmIndex) = (lsmIndex, size, true);
        public MaxLength(ushort objectType, byte occurrence, uint size) => (ObjectType, OccurrenceIndex, Size, InitializedByObjectType) = (objectType, occurrence, size, true);
        public bool InitializedByLsmIndex { get; }
        public bool InitializedByObjectType { get; }
        public byte LsmIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
        public uint Size { get; }
    }

    public sealed partial class ProgressText
    {
        public ProgressText(uint textId) => TextId = textId;
        public uint TextId { get; }
    }

    public partial class ReadFunctionProp
    {
        public ReadFunctionProp(byte objIndex, byte propId) => (ObjectIndex, PropertyIdentifier, InitializedByObjectIndex) = (objIndex, propId, true);
        public ReadFunctionProp(ushort objectType, byte occurrence, byte propId) => (ObjectType, OccurrenceIndex, PropertyIdentifier, InitializedByObjectType) = (objectType, occurrence, propId, true);
        public bool InitializedByObjectIndex { get; }
        public bool InitializedByObjectType { get; }
        public byte ObjectIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
        public ushort PropertyIdentifier { get; }
    }

    public sealed partial class RelSegment
    {
        public RelSegment(byte lsmIndex, uint size, byte mode, byte fill) => (LsmIndex, Size, Mode, Fill, InitializedByLsmIndex) = (lsmIndex, size, mode, fill, true);
        public RelSegment(ushort objectType, byte occurrence, uint size, byte mode, byte fill) => (ObjectType, OccurrenceIndex, Size, Mode, Fill, InitializedByObjectType) = (objectType, occurrence, size, mode, fill, true);
        public byte Fill { get; }
        public bool InitializedByLsmIndex { get; }
        public bool InitializedByObjectType { get; }
        public byte LsmIndex { get; }
        public byte Mode { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
        public uint Size { get; }
    }

    public sealed partial class SetControlVariable
    {
        public SetControlVariable(LdCtrlControlVariable name, bool value) => (Name, Value) = (name, value);
        public LdCtrlControlVariable Name { get; }
        public bool Value { get; }
    }

    public sealed partial class TaskCtrl1
    {
        public TaskCtrl1(byte lsmIndex, ushort address, byte count) => (LsmIndex, Address, Count, InitializedByLsmIndex) = (lsmIndex, address, count, true);
        public TaskCtrl1(ushort objectType, byte occurrence, ushort address, byte count) => (ObjectType, OccurrenceIndex, Address, Count, InitializedByObjectType) = (objectType, occurrence, address, count, true);
        public ushort Address { get; }
        public byte Count { get; }
        public bool InitializedByLsmIndex { get; }
        public bool InitializedByObjectType { get; }
        public byte LsmIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
    }

    public sealed partial class TaskCtrl2
    {
        public TaskCtrl2(byte lsmIndex, ushort callback, ushort address, ushort seg0, ushort seg1) => (LsmIndex, Callback, Address, Seg0, Seg1, InitializedByLsmIndex) = (lsmIndex, callback, address, seg0, seg1, true);
        public TaskCtrl2(ushort objectType, byte occurrence, ushort callback, ushort address, ushort seg0, ushort seg1) => (ObjectType, OccurrenceIndex, Callback, Address, Seg0, Seg1, InitializedByObjectType) = (objectType, occurrence, callback, address, seg0, seg1, true);
        public ushort Address { get; }
        public ushort Callback { get; }
        public bool InitializedByLsmIndex { get; }
        public bool InitializedByObjectType { get; }
        public byte LsmIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
        public ushort Seg0 { get; }
        public ushort Seg1 { get; }
    }

    public sealed partial class TaskPtr
    {
        public TaskPtr(byte lsmIndex, ushort initPtr, ushort savePtr, ushort serialPtr) => (LsmIndex, InitPtr, SavePtr, SerialPtr, InitializedByLsmIndex) = (lsmIndex, initPtr, savePtr, serialPtr, true);
        public TaskPtr(ushort objectType, byte occurrence, ushort initPtr, ushort savePtr, ushort serialPtr) => (ObjectType, OccurrenceIndex, InitPtr, SavePtr, SerialPtr, InitializedByObjectType) = (objectType, occurrence, initPtr, savePtr, serialPtr, true);
        public ushort InitPtr { get; }
        public bool InitializedByLsmIndex { get; }
        public bool InitializedByObjectType { get; }
        public byte LsmIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
        public ushort SavePtr { get; }
        public ushort SerialPtr { get; }
    }

    public sealed partial class TaskSegment
    {
        public TaskSegment(byte lsmIndex, ushort entry, byte peiType, ushort knxManufacturerId, ushort applicationNumber, byte applicationVersion) => (LsmIndex, Entry, PeiType, KnxManufacturerId, ApplicationNumber, ApplicationVersion, InitializedByLsmIndex) = (lsmIndex, entry, peiType, knxManufacturerId, applicationNumber, applicationVersion, true);
        public TaskSegment(ushort objectType, byte occurrence, ushort entry, byte peiType, ushort knxManufacturerId, ushort applicationNumber, byte applicationVersion) => (ObjectType, OccurrenceIndex, Entry, PeiType, KnxManufacturerId, ApplicationNumber, ApplicationVersion, InitializedByObjectType) = (objectType, occurrence, entry, peiType, knxManufacturerId, applicationNumber, applicationVersion, true);
        public ushort ApplicationNumber { get; }
        public byte ApplicationVersion { get; }
        public ushort Entry { get; }
        public bool InitializedByLsmIndex { get; }
        public bool InitializedByObjectType { get; }
        public ushort KnxManufacturerId { get; }
        public byte LsmIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
        public byte PeiType { get; }
    }

    public sealed partial class Unload
    {
        public Unload(byte lsmIndex) => (LsmIndex, InitializedByLsmIndex) = (lsmIndex, true);
        public Unload(ushort objectType, byte occurrence) => (ObjectType, OccurrenceIndex, InitializedByObjectType) = (objectType, occurrence, true);
        public bool InitializedByLsmIndex { get; }
        public bool InitializedByObjectType { get; }
        public byte LsmIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
    }

    public sealed partial class WriteMem
    {
        public WriteMem(ResourceAddressSpace addressSpace, uint address, uint size, bool verify, byte[] inlineData) => (AddressSpace, Address, Size, Verify, InlineData) = (Space(addressSpace), address, size, verify, inlineData ?? throw new ArgumentNullException(nameof(inlineData)));
        public uint Address { get; }
        public LdCtrlMemAddrSpace AddressSpace { get; }
        public byte[] InlineData { get; } = [];
        public uint Size { get; }
        public bool Verify { get; }
    }

    public sealed partial class WriteProp
    {
        public WriteProp(byte objIndex, byte propId, bool verify, byte[] inlineData) => (ObjectIndex, PropertyIdentifier, Verify, InlineData, InitializedByObjectIndex, StartElement, Count) = (objIndex, propId, verify, inlineData ?? throw new ArgumentNullException(nameof(inlineData)), true, 1, 1);
        public WriteProp(byte objIndex, byte propId, ushort startElement, ushort count, bool verify, byte[] inlineData) => (ObjectIndex, PropertyIdentifier, StartElement, Count, Verify, InlineData, InitializedByObjectIndex) = (objIndex, propId, startElement, count, verify, inlineData ?? throw new ArgumentNullException(nameof(inlineData)), true);
        public WriteProp(ushort objectType, byte occurrence, byte propId, bool verify, byte[] inlineData) => (ObjectType, OccurrenceIndex, PropertyIdentifier, Verify, InlineData, InitializedByObjectType, StartElement, Count) = (objectType, occurrence, propId, verify, inlineData ?? throw new ArgumentNullException(nameof(inlineData)), true, 1, 1);
        public WriteProp(ushort objectType, byte occurrence, byte propId, ushort startElement, ushort count, bool verify, byte[] inlineData) => (ObjectType, OccurrenceIndex, PropertyIdentifier, StartElement, Count, Verify, InlineData, InitializedByObjectType) = (objectType, occurrence, propId, startElement, count, verify, inlineData ?? throw new ArgumentNullException(nameof(inlineData)), true);
        public ushort Count { get; }
        public bool InitializedByObjectIndex { get; }
        public bool InitializedByObjectType { get; }
        public byte[] InlineData { get; } = [];
        public byte ObjectIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
        public ushort PropertyIdentifier { get; }
        public ushort StartElement { get; }
        public bool Verify { get; }
    }

    public sealed partial class WriteRelMem
    {
        public WriteRelMem(byte objectIndex, uint offset, uint size, bool verify, byte[] inlineData) => (ObjectIndex, Offset, Size, Verify, InlineData) = (objectIndex, offset, size, verify, inlineData ?? throw new ArgumentNullException(nameof(inlineData)));
        public WriteRelMem(ushort objectType, byte occurrence, uint offset, uint size, bool verify, byte[] inlineData) => (ObjectType, OccurrenceIndex, Offset, Size, Verify, InlineData) = (objectType, occurrence, offset, size, verify, inlineData ?? throw new ArgumentNullException(nameof(inlineData)));
        public byte[] InlineData { get; } = [];
        public byte ObjectIndex { get; }
        public ushort ObjectType { get; }
        public ushort OccurrenceIndex { get; }
        public uint Offset { get; }
        public uint Size { get; }
        public bool Verify { get; }
    }
}

namespace Knx.Ets.Sdk
{
    using System.Collections.Concurrent;
    using Knx.Ets.Sdk.Project;

    /// <summary>Ties the objects of the SDK to the elements of an opened project: one object for each element.</summary>
    internal sealed class Model
    {
        private sealed class Faces : List<DomObject>;

        private static readonly ConcurrentDictionary<Type, ConstructorInfo> Constructors = [];
        private readonly List<DomCollectionBase> _watched = [];
        // Different views can build the same device references on worker threads.
        // Use one reentrant lock for nested materialization within a project.
        internal Lock CollectionGate { get; } = new();

        public Model(KnxProject file)
        {
            File = file;
            Root = Wrap<Root>(file.Master.Document!.Root!);
            Project = Wrap<Project.Project>(file.Data);
            file.History.Edited += Edited;
            // The files of products are exchanged as a whole, which is no edit of an element.
            file.History.Changed += Renew;
        }

        public KnxProject File { get; }
        public Root Root { get; }
        public Project.Project Project { get; }
        /// <summary>Grows with every change; what was worked out for an older one has to be worked out anew.</summary>
        public int Version { get; private set; }
        /// <summary>Something has changed that is no part of the project.</summary>
        internal void Renew() => Version++;

        /// <summary>The language of the texts of products and of KNX itself.</summary>
        public CultureInfo Language { get => File.Language; set => File.Language = value; }
        /// <summary>The identifier of the app that works with the project now.</summary>
        public string CurrentApp { get; set; } = "";

        private ILookup<string, XElement>? _links;
        private readonly Dictionary<string, IReadOnlyList<ComObjectInstanceRef>> _linked = [];
        private ILookup<string, DomObject>? _holders;

        /// <summary>The group objects that are linked to a group address.</summary>
        public IReadOnlyList<ComObjectInstanceRef> LinksTo(string groupAddressId)
        {
            var all = Links[groupAddressId];
            if (_linked.TryGetValue(groupAddressId, out var known)) return known;
            return _linked[groupAddressId] = [.. all.Select(e => Wrap(e.Ancestors().First(d => d.Name.LocalName == "DeviceInstance")) is Device d ? d.Object((string)e.Attribute("RefId")!) : null).OfType<ComObjectInstanceRef>()];
        }

        public bool IsLinked(string groupAddressId) => Links.Contains(groupAddressId);

        /// <summary>The elements that name each group address. The objects for them are made when someone asks, as each needs the program of its device.</summary>
        private ILookup<string, XElement> Links
        {
            get
            {
                if (_links != null) return _links;
                _linked.Clear();
                return _links = XmlNames.Select(File.Data, "/ComObjectInstanceRef").Where(e => e.Attribute("Links") != null || e.HasElements)
                    .SelectMany(e => ComObjectInstanceRef.LinksOf(e).Select(FindElement).OfType<XElement>().Select(g => (string)g.Attribute("Id")!).Distinct().Select(id => (id, e))).ToLookup(l => l.id, l => l.e);
            }
        }

        /// <summary>The building part and the trade that name a device.</summary>
        public IEnumerable<DomObject> HolderOf(string deviceId) =>
            (_holders ??= XmlNames.Select(File.Data, "/DeviceInstanceRef").ToLookup(e => (string?)e.Attribute("RefId") ?? "", e => Wrap(e.Parent)!))[deviceId];

        public bool IsLive(XElement e) => e.Document is not { } d || d == File.Data.Document || d == File.Information.Document;

        public T Wrap<T>(XElement e) where T : DomObject => (T)Wrap(e, typeof(T));
        public DomObject? Wrap(XElement? e) => e == null || XmlNames.TypeOf(e) is not { } t ? null : Wrap(e, t);

        private DomObject Wrap(XElement e, Type type)
        {
            // project.xml has an element Project too.
            if (type == typeof(Project.Project)) e = File.Data;
            // In the files of products the manufacturer is only named.
            if (type == typeof(Product.Manufacturer) && (string?)e.Attribute("RefId") is { } id && File.FindProduct(id) is { } real) e = real;
            lock (_watched)
            {
                var faces = e.Annotation<Faces>();
                if (faces?.Find(f => f.GetType() == type) is { } known) return known;
                if (faces == null) e.AddAnnotation(faces = []);
                var made = Create(type, e, null);
                faces.Add(made);
                return made;
            }
        }

        /// <summary>An object for something that has no element, or that needs to know who made it.</summary>
        public T Create<T>(XElement e, DomObject? owner) where T : DomObject => (T)Create(typeof(T), e, owner);

        public DomObject Create(Type type, XElement e, DomObject? owner)
        {
            var made = (DomObject)Constructors.GetOrAdd(type, t => t.GetConstructor(BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public, []) ?? throw new MissingMethodException(t.Name, ".ctor")).Invoke(null);
            (made.Xml, made.Model, made.Owner) = (e, this, owner);
            return made;
        }

        /// <summary>Ties an object that was made with Create to its element, so that it hears of changes.</summary>
        public static void Tie(XElement e, DomObject o)
        {
            var faces = e.Annotation<Faces>();
            if (faces == null) e.AddAnnotation(faces = []);
            if (!faces.Contains(o)) faces.Add(o);
        }

        public XElement? FindElement(string? id) => string.IsNullOrEmpty(id) ? null : id.StartsWith("M-", StringComparison.Ordinal) ? File.FindProduct(id) : File.Find(id) ?? File.FindMaster(id);
        public DomObject? Find(string? id) => Wrap(FindElement(id));

        private void Edited(XObject x, XElement? around, XObjectChange change)
        {
            Version++;
            if (x is not XAttribute { Name.LocalName: not "Links" and not "GroupAddressRefId" and not "Id" }) (_links, _holders) = (null, null);
            if (x is XAttribute a && around != null)
            {
                if (around == File.Information) Project.RaiseFor(a.Name.LocalName);
                foreach (var f in around.Annotation<Faces>()?.ToArray() ?? []) f.RaiseFor(a.Name.LocalName);
            }
            else if (x is XElement { Name.LocalName: "ParameterInstanceRef" or "ComObjectInstanceRef" } part)
                foreach (var d in around?.Parent?.Annotation<Faces>()?.OfType<Device>().ToArray() ?? []) d.PartChanged(part);
            foreach (var c in _watched.ToArray()) c.Compare();
        }

        /// <summary>All objects that stand for elements below this one and have been asked for.</summary>
        public static IEnumerable<T> Below<T>(XElement e) => e.Descendants().SelectMany(d => (IEnumerable<DomObject>?)d.Annotation<Faces>() ?? []).OfType<T>();

        public void Watch(DomCollectionBase c, bool on) { if (on) _watched.Add(c); else _watched.Remove(c); }

        public T Edit<T>(string description, Func<T> work) => File.History.Do(StepNames.Of(description), work);
        public void Edit(string description, Action work) => File.History.Do(StepNames.Of(description), work);

        public XNamespace Ns => File.Ns;

        /// <summary>A new element with an identifier and a number of its own.</summary>
        public XElement New(string name, string kind, XElement installation, params object?[] content) =>
            new(Ns + name, new XAttribute("Id", File.NewId(installation, kind)), content, File.NumberOfNew());

        /// <summary>A copy of an element in which everything has identifiers of its own.</summary>
        /// <param name="renamed">The identifier of what the source is a part of, and that of what the copy is for, when they are not the same.</param>
        public XElement Copy(XElement source, XElement installation, (string Old, string New)? renamed = null)
        {
            var copy = new XElement(source);
            foreach (var d in copy.DescendantsAndSelf().Where(e => e.Name.LocalName == "DeviceInstance")) Forget(d);
            var around = new List<(string Old, string New)>();
            if (renamed is { } r) around.Add(r);
            foreach (var e in copy.DescendantsAndSelf().ToList())
            {
                if ((string?)e.Attribute("Id") is { } id && (id.StartsWith(File.Id, StringComparison.Ordinal) || e.Name.LocalName == "BinaryData"))
                {
                    var last = id[(id.LastIndexOf('_') + 1)..];
                    string now;
                    var of = around.Find(a => id.StartsWith(a.Old + "_", StringComparison.Ordinal));
                    if (e.Name.LocalName != "BinaryData") now = of.Old != null ? KnxProject.NameInCopy(id, of.Old, of.New)! : File.NewId(installation, last[..last.IndexOf('-')]);
                    else
                    {
                        // What an app keeps with a device is named after it, and lies in a file of that name.
                        if ((string?)e.Attribute("DoNotCopy") is "true" or "1") { e.Remove(); continue; }
                        now = KnxProject.NameInCopy(id, of.Old ?? id, of.New ?? "") ?? throw new InvalidOperationException($"{id} cannot be copied without its device.");
                        if (File.Archive.Read(File.BinaryFile(id)) is { } data) File.SetFile(File.BinaryFile(now), data);
                    }
                    around.Add((id, now));
                    e.SetAttributeValue("Id", now);
                }
                if (e.Attribute("Puid") != null) e.SetAttributeValue("Puid", File.NewPuid());
            }
            return copy;
        }

        /// <summary>Takes out of a copied device what belongs to the one that it was copied from: what was loaded into it, and its key.</summary>
        public static void Forget(XElement device)
        {
            foreach (var name in new[] { "SerialNumber", "LoadedImage", "CheckSums", "LastDownload", "ApplicationProgramLoaded", "CommunicationPartLoaded", "IndividualAddressLoaded", "MediumConfigLoaded", "ParametersLoaded" }) device.SetAttributeValue(name, null);
            if (device.Elements().FirstOrDefault(e => e.Name.LocalName == "Security") is not { } security) return;
            foreach (var a in security.Attributes().Where(a => a.Name.LocalName is "SequenceNumber" || a.Name.LocalName.StartsWith("Loaded", StringComparison.Ordinal)).ToList()) a.Remove();
            // Two devices never share a key.
            if ((string?)security.Attribute("ToolKey") is { Length: > 0 }) security.SetAttributeValue("ToolKey", Convert.ToBase64String(System.Security.Cryptography.RandomNumberGenerator.GetBytes(16)));
        }

        /// <summary>The binary data that others use as well as those that are removed. Files that we have made before may have two devices with the same.</summary>
        private HashSet<string> Kept(List<XElement> removed)
        {
            if (!removed.SelectMany(e => e.DescendantsAndSelf()).Any(e => e.Name.LocalName == "BinaryData")) return [];
            var gone = removed.SelectMany(e => e.DescendantsAndSelf()).ToHashSet();
            return [.. File.Data.Descendants().Where(e => e.Name.LocalName == "BinaryData" && !gone.Contains(e)).Select(e => (string?)e.Attribute("Id")).OfType<string>()];
        }

        /// <summary>Removes elements with all that refers to them.</summary>
        public void Remove(IEnumerable<XElement> elements)
        {
            var all = elements.Where(e => e.Parent != null).ToList();
            var ids = new HashSet<string>(all.SelectMany(e => e.DescendantsAndSelf()).Select(e => (string?)e.Attribute("Id")).OfType<string>());
            var data = all.SelectMany(e => e.DescendantsAndSelf()).Where(e => e.Name.LocalName == "BinaryData").Select(e => (string?)e.Attribute("Id")).OfType<string>().ToList();
            // What others have still is looked for in the whole project, so only when there is something to look for.
            if (data.Count > 0) foreach (var file in data.Except(Kept(all)).Select(File.BinaryFile).Where(File.Archive.Has).ToList()) File.SetFile(file, null);
            foreach (var id in ids.ToArray()) if (id.IndexOf('_') is var i and > 0) ids.Add(id[(i + 1)..]);
            foreach (var e in all) e.Remove();
            if (ids.Count == 0) return;
            // Nothing is changed before all is found: a list of all elements of a big project is long, and what refers to a few of them is not.
            var known = ids.GetAlternateLookup<ReadOnlySpan<char>>();
            bool IsNamed(ReadOnlySpan<char> list) { foreach (var part in list.Split(' ')) if (known.Contains(list[part])) return true; return false; }
            var found = new List<(XElement, XAttribute)>();
            foreach (var e in File.Data.Descendants())
                for (var a = e.FirstAttribute; a != null; a = a.NextAttribute)
                {
                    var name = a.Name.LocalName;
                    // Only the links are a list, and most of the attributes are none of these.
                    if (name.Length is not (5 or 11 or 17) || name is not ("RefId" or "Links" or "DefaultLine" or "GroupAddressRefId" or "DefaultGroupRange")) continue;
                    if (name != "Links" ? ids.Contains(a.Value) : IsNamed(a.Value)) found.Add((e, a));
                }
            foreach (var (e, a) in found)
                switch (a.Name.LocalName)
                {
                    case "RefId" when e.Name.LocalName is "DeviceInstanceRef" or "GroupAddressRef" && ids.Contains(a.Value):
                        if (e.Parent != null) e.Remove();
                        break;
                    // The links of older projects.
                    case "GroupAddressRefId" when ids.Contains(a.Value) && e.Parent != null:
                        var of = e.Ancestors().FirstOrDefault(d => d.Name.LocalName == "DeviceInstance");
                        e.Remove();
                        if (of != null) KnxProject.Changed(of, "CommunicationPartLoaded");
                        break;
                    case "Links" when a.Value.Split(' ') is var links && links.Any(ids.Contains):
                        a.Value = string.Join(' ', links.Where(l => !ids.Contains(l)));
                        if (a.Value.Length == 0) a.Remove();
                        if (e.Ancestors().FirstOrDefault(d => d.Name.LocalName == "DeviceInstance") is { } device) KnxProject.Changed(device, "CommunicationPartLoaded");
                        break;
                    case "DefaultLine" or "DefaultGroupRange" when ids.Contains(a.Value):
                        a.Remove();
                        break;
                }
        }

        /// <summary>The element at a path, made where it is missing, at the place that the schema has for it.</summary>
        public XElement Container(XElement from, string path) => File.Container(from, path);
    }
}

// What a device is made of: group objects with their links, parameters, channels, modules.

namespace Knx.Ets.Sdk.Project
{
    using Knx.Ets.Sdk.Product;

    public sealed partial class Device
    {
        private readonly Dictionary<string, ComObjectInstanceRef> _objects = [];
        private readonly Dictionary<string, ParameterInstanceRef> _parameters = [];
        private DeviceValues _shownFor = [];
        private Shown? _shown;
        private string? _shownBy;

        internal ApplicationProgram? Program => Hardware2Program?.ApplicationProgram;

        /// <summary>The identifier of something in this device that stands for a part of its program.</summary>
        internal string IdOf(string fullId) => Id + "_" + (Program is { } p && fullId.StartsWith(p.Id + "_", StringComparison.Ordinal) ? fullId[(p.Id.Length + 1)..] : fullId);

        /// <summary>The full identifier of a part of the program: newer files leave out the program in O-1_R-1.</summary>
        internal string FullId(string refId) => refId.StartsWith("M-", StringComparison.Ordinal) && refId.Contains("_A-") || Program is not { } p ? refId : p.Id + "_" + refId;

        /// <summary>The elements that the file has for a kind of part, by full identifier.</summary>
        private Dictionary<string, XElement> Stored(string path)
        {
            var found = new Dictionary<string, XElement>();
            foreach (var e in XmlNames.Select(Xml, path)) if ((string?)e.Attribute("RefId") is { } id) found[FullId(id)] = e;
            return found;
        }

        public void CheckObjectReferences()
        {
            var seen = new HashSet<string>();
            foreach (var item in XmlNames.Select(Xml, "ComObjectInstanceRefs/ComObjectInstanceRef"))
                if (item.Attribute("RefId") is { } id && !seen.Add(FullId(id.Value)))
                    throw new InvalidDataException("Ambiguous group object.");
        }

        private Dictionary<string, XElement> _storedObjects = [], _storedParameters = [];
        private int _storedVersion = -1;

        private void Refresh()
        {
            if (_storedVersion == Model.Version) return;
            _storedObjects = Stored("ComObjectInstanceRefs/ComObjectInstanceRef");
            _storedParameters = Stored("ParameterInstanceRefs/ParameterInstanceRef");
            foreach (var (id, e) in _storedObjects) if (_objects.TryGetValue(id, out var o)) Model.Tie(o.Xml = e, o);
            foreach (var (id, e) in _storedParameters) if (_parameters.TryGetValue(id, out var p)) Model.Tie(p.Xml = e, p);
            _values = null;
            _storedVersion = Model.Version;
        }

        /// <summary>Tells the objects of a part whose element has come or gone.</summary>
        internal void PartChanged(XElement e)
        {
            if (FullId((string?)e.Attribute("RefId") ?? "") is not { Length: > 0 } id) return;
            foreach (var o in new DomObject?[] { _objects.GetValueOrDefault(id), _parameters.GetValueOrDefault(id) })
            {
                if (o == null) continue;
                // Somebody else may have made another element for it, and what was made here is thrown away.
                if (e.Document != null && o.Xml.Document == null) Model.Tie(o.Xml = e, o);
                foreach (var a in e.Attributes().Select(a => a.Name.LocalName).Where(a => a != "RefId").ToArray()) o.RaiseFor(a);
            }
        }

        internal override void Touched(string attribute) => KnxProject.Changed(Xml, attribute == "Address" ? "IndividualAddressLoaded" : null);

        /// <summary>Sets parameters with all that follows from it.</summary>
        internal void Configure(IEnumerable<KeyValuePair<string, string>> values) => After(() => Model.File.Configuration(Xml)!.Set(values, true));
        /// <summary>Gives a new device the values that its program assigns.</summary>
        internal void Begin() => After(() => Model.File.Configuration(Xml)?.Open());

        private void After(Action change)
        {
            var before = Shown;
            change();
            var after = Shown;
            // Each change of a value makes a new one, and most of these say the same.
            if (before == after || before.ObjectSet.SetEquals(after.ObjectSet) && before.ParameterSet.SetEquals(after.ParameterSet) && before.Given.SetEquals(after.Given)) return;
            IsActivityChanged = true;
            foreach (var (id, o) in _objects) if (before.ObjectSet.Contains(id) != after.ObjectSet.Contains(id)) o.Raise("IsActive");
            foreach (var (id, p) in _parameters) if (IsInUse(before, id) != IsInUse(after, id)) p.Raise("IsActive");
        }

        /// <summary>An app may ask for a parameter that nobody sees, because the program has just given it a value.</summary>
        internal static bool IsInUse(Shown shown, string parameter) => shown.ParameterSet.Contains(parameter) || shown.Given.Contains(parameter);

        private bool IsActivityChanged { get; set; }
        public bool HasAnyActivityChangedSinceLastCall { get { var was = IsActivityChanged; IsActivityChanged = false; return was; } }

        private T Of<T>(Dictionary<string, T> known, Dictionary<string, XElement> stored, string element, string fullId) where T : DomObject
        {
            if (known.TryGetValue(fullId, out var o)) return o;
            var e = stored.GetValueOrDefault(fullId) ?? new XElement(Model.Ns + element, new XAttribute("RefId", Model.File.SchemaVersion >= 20 && element[0] == 'C' && Program is { } p ? fullId[(p.Id.Length + 1)..] : fullId));
            var made = known[fullId] = Model.Create<T>(e, this);
            Model.Tie(e, made);
            return made;
        }

        internal ComObjectInstanceRef Object(string refId)
        {
            lock (Model.CollectionGate) { Refresh(); return Of(_objects, _storedObjects, "ComObjectInstanceRef", FullId(refId)); }
        }

        internal ParameterInstanceRef Parameter(string refId)
        {
            lock (Model.CollectionGate) { Refresh(); return Of(_parameters, _storedParameters, "ParameterInstanceRef", FullId(refId)); }
        }

        /// <summary>The instance of a module that a part belongs to, if it belongs to one.</summary>
        internal ModuleInstance? Module(string id) => ModuleOf(id) is { Length: > 0 } name ? ModuleInstances.Of<ModuleInstance>().FirstOrDefault(m => ModuleOf(m.Id) == name) : null;

        /// <summary>The values that the file has, by the full identifiers of the references.</summary>
        internal DeviceValues StoredValues
        {
            get
            {
                lock (Model.CollectionGate)
                {
                    Refresh();
                    return _values ??= Model.File.Configuration(Xml)?.Values()
                        ?? new(_storedParameters.Where(p => p.Value.Attribute("Value") != null).Select(p => KeyValuePair.Create(p.Key, (string)p.Value.Attribute("Value")!)));
                }
            }
        }
        private DeviceValues? _values;

        /// <summary>Which parameters and group objects the values of the parameters bring up.</summary>
        internal Shown Shown
        {
            get
            {
                var values = StoredValues;
                if (_shown is { } known && _shownBy == Program?.Id && values.IsSame(_shownFor)) return known;
                (_shownFor, _shownBy) = (values, Program?.Id);
                if (Program is { } p) return _shown = p.DynamicPart.Evaluate(values);
                // Prefer saved visibility over the full list of object references.
                var noted = (Read("GroupObjectTree/GroupObjectInstances") ?? "").Split(' ', StringSplitOptions.RemoveEmptyEntries).Select(FullId).ToList();
                return _shown = new Shown(_storedParameters.Keys, noted.Count > 0 ? noted : _storedObjects.Keys);
            }
        }

        internal IEnumerable<ComObjectInstanceRef> Objects(string module = "")
        {
            Refresh();
            var ids = module.Length > 0 ? [] : Program is { } p ? p.ComObjectRefs.List.Select(r => r.Id) : _storedObjects.Keys;
            return ids.Concat(_storedObjects.Keys).Concat(Shown.Objects).Distinct().Where(id => ModuleOf(id) == module).Select(Object).ToList();
        }

        internal IEnumerable<ParameterInstanceRef> AllParameters(string module = "")
        {
            Refresh();
            // An instance also owns the references hidden by the current dynamic choices.
            IEnumerable<string> ids = [];
            if (module.Length == 0 && Program is { } p) ids = p.ParameterRefs.List.Select(r => r.Id);
            else if (module.Length > 0)
            {
                var instance = FullId(module);
                var definition = DynamicPart.Definition(instance);
                if (Model.Find(definition) is ModuleDef m)
                    ids = m.ParameterRefs.List.Where(r => r.Id.StartsWith(definition + "_", StringComparison.Ordinal))
                        .Select(r => instance + r.Id[definition.Length..]);
            }
            return ids.Concat(_storedParameters.Keys.Concat(Shown.Parameters).Where(id => ModuleOf(id) == module)).Distinct().Select(Parameter).ToList();
        }

        /// <summary>MD-1_M-2_MI-1 for a part of an instance of a module, and nothing for others.</summary>
        internal static string ModuleOf(string id) => ModuleName().Match(id) is { Success: true } m ? m.Value : "";
        [GeneratedRegex(@"MD-\d+_M-\d+_MI-\d+(_SM-\d+_M-\d+_MI-\d+)*")] private static partial Regex ModuleName();

        public ComObjectInstanceRefCollection ComObjectInstanceRefs => Make<ComObjectInstanceRefCollection>("All", () => Objects());
        public ParameterInstanceRefCollection ParameterInstanceRefs => Make<ParameterInstanceRefCollection>("All", () => AllParameters());
        public RefComObjectInstanceRefCollection ActiveComObjectInstanceRefs => Make<RefComObjectInstanceRefCollection>("Active", () => Shown.ObjectSet.Select(Object).OrderBy(o => o.Number));
        public RefParameterInstanceRefCollection ActiveParameterInstanceRefs => Make<RefParameterInstanceRefCollection>("Active", () => Shown.Parameters.Concat(Shown.Given).Distinct().Where(id => ModuleOf(id).Length == 0).Select(Parameter));
        public bool HasActiveCommunicationObjects => Shown.Objects.Count > 0;

        public ChannelInstanceCollection ChannelInstances => Make<ChannelInstanceCollection>("All", () =>
        {
            var stored = Stored("ChannelInstances/ChannelInstance");
            return stored.Values.Select(e => (DomObject)Model.Wrap<ChannelInstance>(e)).Concat(
                Program is { } p ? XmlNames.Select(p.Xml, "Dynamic//Channel").Where(c => (string?)c.Attribute("Id") is { } id && !stored.ContainsKey(id)).Select(Thought) : []);
        });

        private readonly Dictionary<string, ChannelInstance> _channels = [];

        private ChannelInstance Thought(XElement channel)
        {
            var id = (string)channel.Attribute("Id")!;
            return _channels.TryGetValue(id, out var c) ? c : _channels[id] = Model.Create<ChannelInstance>(new XElement(Model.Ns + "ChannelInstance", new XAttribute("RefId", id)), this);
        }

        public RefChannelInstanceCollection ActiveChannelInstances => Make<RefChannelInstanceCollection>("Active", () => ChannelInstances.List.Where(c => ((ChannelInstance)c).IsActive));
        public RefChannelIndependentComObjectInstanceRefCollection ActiveChannelIndependentComObjectInstances =>
            Make<RefChannelIndependentComObjectInstanceRefCollection>("Active", () => ActiveComObjectInstanceRefs.List.Where(o => o is ComObjectInstanceRef { ChannelId: "" } c && ModuleOf(c.RefId).Length == 0));
        public ModuleInstanceCollection ModuleInstances => Items<ModuleInstanceCollection>("ModuleInstances/ModuleInstance");
        public GroupObjectTree GroupObjectTree => _tree ??= new GroupObjectTree { Of = this };
        private GroupObjectTree? _tree;

        public global::Knx.Ets.Sdk.Product.Product Product => Ref<global::Knx.Ets.Sdk.Product.Product>("ProductRefId");
        public Hardware2Program Hardware2Program => Ref<Hardware2Program>("Hardware2ProgramRefId");
        private Hardware? Hardware => Product?.Parent;
        public CatalogItem CatalogItem => (Product?.Parent?.Parent?.AllCatalogItems ?? []).FirstOrDefault(c => c.Read("ProductRefId") == Read("ProductRefId") && c.Read("Hardware2ProgramRefId") == Read("Hardware2ProgramRefId"))!;
        public bool IsCoupler => Hardware?.IsCoupler == true;
        public bool IsPlRepeater => Hardware?.IsPowerLineRepeater == true;
        public bool IsRfRuntimeUnidirectional => Hardware2Program?.RuntimeUnidirectional == true;
        public bool HasIndividualAddress => Hardware?.HasIndividualAddress ?? true;
        public bool HasEtsLegacyPlugins => Program?.Extension is { } x && (x.Ets3UiPlugin != default || x.Ets3DataPlugin != default || x.Ets3HawkPlugin != default);
        public bool HasParameterDialog => Program is { } p && (p.ParameterRefs.Count > 0 || p.Extension.EtsUiPlugin.Length > 0);
        public bool HasPropertyPages => false;
        public bool HasContextMenuItems => false;
        public bool HasTransferParametersImplementation => false;
        public uint MaxAddresses => Program?.AddressTable.MaxEntries ?? 0;
        public uint MaxAssociations => Program?.AssociationTable.MaxEntries ?? 0;
        public bool IsBrokenForEditing => Program is null;
        public bool IsLockedForEditing { get; set; }
        public bool LockedForEditing => IsLockedForEditing;
        public bool IsSecureEnabled => Program?.IsSecureEnabled == true;
        public RFRxCapabilities? RfRxCapabilities => Hardware2Program?.RfRxCapabilities;
        public RFTxCapabilities? RfTxCapabilities => Hardware2Program?.RfTxCapabilities;
        // A number that stays the same for as long as the device is in the project.
        public Guid PersistedUniqueIdentifier => new(Puid, 0, 0, [.. Model.Project.ProjectGuid.ToByteArray()[..8]]);

        public IPConfig IpConfig
        {
            get
            {
                if (!XmlNames.Select(Xml, "IPConfig").Any()) return IPConfig.None;
                static IPAddress Ip(string? s) => IPAddress.TryParse(s, out var a) ? a : IPAddress.None;
                return new IPConfig(Get<IpConfigAssignments>("IPConfig/Assign"), Ip(Read("IPConfig/IPAddress")), Ip(Read("IPConfig/SubnetMask")), Ip(Read("IPConfig/DefaultGateway")),
                    MacAddress.TryParse(Read("IPConfig/MACAddress") ?? "", out var mac) ? mac : MacAddress.None);
            }
            set => Edit("Device.IpConfig", () =>
            {
                Set("IPConfig/Assign", value.Assign);
                foreach (var (name, ip) in new[] { ("IPAddress", value.IpAddress), ("SubnetMask", value.SubnetMask), ("DefaultGateway", value.DefaultGateway) }) Set("IPConfig/" + name, ip is null || ip.Equals(IPAddress.None) ? null : ip.ToString());
            });
        }

        public bool DeviceSecurityMode
        {
            get => Read("IsSecureMode") is "true" or "1" || Read("Security/ToolKey") is { Length: > 0 };
            set => Set("IsSecureMode", value);
        }
        public bool IsToolKeyLoaded => Read("Security/LoadedToolKey") is { Length: > 0 };
        public ulong? SequenceNumber => Get<ulong?>("Security/SequenceNumber");
    }

    public sealed partial class ComObjectInstanceRef
    {
        private Device Device => Up<Device>();
        internal string RefId => Device.FullId(Read("RefId") ?? "");
        internal override string MadeId => Device.IdOf(RefId);
        internal override DomObject? Defaults => ComObjectRef;
        internal override void Attach()
        {
            if (Xml.Parent != null) return;
            Model.Container(Device.Xml, "ComObjectInstanceRefs").Add(Xml);
            Model.File.Configuration(Device.Xml)?.NoteActive();
        }
        internal override string? Key(string name) => name == "name" ? Name : base.Key(name);
        internal override IEnumerable<string> Dependents(string attribute) => attribute == "Links" ? ["Connectors", "SendingConnector"] : [];
        internal override void Touched(string attribute) => KnxProject.Changed(Device.Xml, attribute is "Text" or "FunctionText" or "Description" or "Context" ? null : "CommunicationPartLoaded");

        private ComObjectRef? _ref;
        public ComObjectRef ComObjectRef => _ref ??= (Model.Find(DynamicPart.Definition(RefId)) as ComObjectRef)!;
        public uint Number
        {
            get
            {
                var o = ComObjectRef?.ComObject;
                if (o == null) return uint.TryParse(Regex.Match(RefId, @"O-(\d+)").Groups[1].Value, out var n) ? n : 0;
                // In a module the numbers are counted from the value of an argument.
                return (uint)(o.Number + (o.Read("BaseNumber") is { } argument ? ParentModuleInstance?.Argument(argument) ?? 0 : 0));
            }
        }
        public string Name => ComObjectRef?.ComObject?.Name ?? "";
        public ModuleInstance ParentModuleInstance => Device.Module(RefId)!;
        public string Text { get => Expand(Read("Text") ?? ComObjectRef?.Text ?? ""); set => Set("Text", value); }
        public string FunctionText { get => Expand(Read("FunctionText") ?? ComObjectRef?.FunctionText ?? ""); set => Set("FunctionText", value); }
        public string Description { get => Read("Description") ?? ""; set => Set("Description", value); }
        public string Context { get => Read("Context") ?? ""; set => Set("Context", value); }
        public ObjectSize ObjectSize => Get<ObjectSize>("ObjectSize");
        public Priority Priority { get => Get<Priority>("Priority"); set => Set("Priority", value); }
        public ComObjectSecurityRequirements ComObjectSecurity => Get<ComObjectSecurityRequirements>("SecurityRequired");
        public bool CommunicationFlag { get => Get("CommunicationFlag", true); set => Set("CommunicationFlag", value); }
        public bool ReadFlag { get => Get<bool>("ReadFlag"); set => Set("ReadFlag", value); }
        public bool WriteFlag { get => Get<bool>("WriteFlag"); set => Set("WriteFlag", value); }
        public bool TransmitFlag { get => Get<bool>("TransmitFlag"); set => Set("TransmitFlag", value); }
        public bool UpdateFlag { get => Get<bool>("UpdateFlag"); set => Set("UpdateFlag", value); }
        public bool ReadOnInitFlag { get => Get<bool>("ReadOnInitFlag"); set => Set("ReadOnInitFlag", value); }
        public RefDatapointTypeCollection DatapointTypes => Make<MasterData.RefComObjectInstanceRefDatapointTypeCollection>("DatapointTypes", () => ComObjectBase.Datapoints(this));
        public bool IsActive => Device.Shown.ObjectSet.Contains(RefId);
        public string ChannelId => Device.Shown.Channels.GetValueOrDefault(RefId) ?? Read("ChannelId") ?? "";

        /// <summary>
        /// Puts the value of a parameter into a text: {{0:Channel A}} has its text for an empty value. In a module
        /// {{Number}} stands for an argument.
        /// </summary>
        private string Expand(string text) => !text.Contains("{{") ? text : Placeholder().Replace(text, m =>
        {
            var by = ComObjectRef?.Read("TextParameterRefId");
            if (m.Groups[1].Value != "0" && ParentModuleInstance?.ArgumentByName(m.Groups[1].Value) is { } argument) return argument;
            if (by == null) return m.Groups[2].Value.Trim();
            var module = Device.ModuleOf(RefId);
            if (module.Length > 0 && by.IndexOf("_MD-", StringComparison.Ordinal) is >= 0 and var at) by = RefId[..(RefId.IndexOf(module, StringComparison.Ordinal) + module.Length)] + by[(by.IndexOf('_', at + 1))..];
            var value = Device.Parameter(by).DisplayText;
            return value.Length > 0 ? value : m.Groups[2].Value.Trim();
        });

        [GeneratedRegex(@"\{\{\s*(\w+)\s*(?::([^}]*))?\}\}")] private static partial Regex Placeholder();

        private readonly Dictionary<string, Connector> _connectors = [];

        /// <summary>The elements that older files have for links: Connectors with Send and Receive.</summary>
        internal IEnumerable<XElement> OldLinks => XmlNames.Select(Xml, "Connectors/Send|Connectors/Receive");

        /// <summary>The group addresses as the element names them: newer files in one attribute, and older ones in elements.</summary>
        internal static IEnumerable<string> LinksOf(XElement e) => (string?)e.Attribute("Links") is { } links ? links.Split(' ', StringSplitOptions.RemoveEmptyEntries)
            : XmlNames.Select(e, "Connectors/Send|Connectors/Receive").Select(c => (string?)c.Attribute("GroupAddressRefId")).OfType<string>();

        /// <summary>The identifiers of the group addresses, the sending one first.</summary>
        internal IReadOnlyList<string> Links
        {
            get => LinksOf(Xml).Select(id => Model.FindElement(id)).OfType<XElement>().Select(e => (string)e.Attribute("Id")!).Distinct().ToList();
            private set
            {
                if (Read("Links") == null && (Model.File.SchemaVersion < 20 || OldLinks.Any()))
                {
                    Attach();
                    var c = Model.Container(Xml, "Connectors");
                    var kept = c.Elements().ToDictionary(e => (string?)e.Attribute("GroupAddressRefId") ?? "");
                    c.RemoveNodes();
                    foreach (var (id, i) in value.Select((id, i) => (id, i)))
                        c.Add(new XElement(Model.Ns + (i == 0 ? "Send" : "Receive"), kept.TryGetValue(id, out var old) ? old.Attributes() : new XAttribute("GroupAddressRefId", id)));
                    if (value.Count == 0) c.Remove();
                    Touched("Links");
                }
                else Set("Links", value.Count == 0 ? null : string.Join(' ', value.Select(id => id[(id.IndexOf('_') + 1)..])));
            }
        }

        internal Connector To(string groupAddressId) => _connectors.TryGetValue(groupAddressId, out var c) ? c
            : _connectors[groupAddressId] = Model.Create<Connector>(new XElement(Model.Ns + "Connector", new XAttribute("GroupAddressRefId", groupAddressId)), this);

        internal void SetSending(string id, bool send) => Edit("Connector.Send", () =>
        {
            var rest = Links.Where(l => l != id).ToList();
            if (send) Links = [id, .. rest];
            else if (rest.Count > 0 && Links[0] == id) Links = [rest[0], id, .. rest.Skip(1)];
        });

        public ConnectorCollection Connectors => Make<ConnectorCollection>("All", () => Links.Select(To));
        public Connector SendingConnector => Links is [var first, ..] ? To(first) : null!;

        public Connector Link(GroupAddress groupAddress) => Link([groupAddress]).First();
        public IEnumerable<Connector> Link(IEnumerable<GroupAddress> groupAddresses) => Edit("ComObjectInstanceRef.Link", () =>
        {
            var all = groupAddresses.Select(g => g.Id).ToList();
            Links = [.. Links, .. all.Except(Links)];
            return all.Select(To).ToList();
        });
        public void Unlink(GroupAddress groupAddress) => Unlink([groupAddress]);
        public void Unlink(IEnumerable<GroupAddress> groupAddresses) => Edit("ComObjectInstanceRef.Unlink", () => Links = Links.Except(groupAddresses.Select(g => g.Id)).ToList());
        /// <summary>Puts the links into another order. The first one is the one that the object sends to.</summary>
        internal void Arrange(IReadOnlyList<GroupAddress> order) => Edit("Order of links", () =>
        {
            var now = Links;
            // Somebody else may have linked or unlinked something in the meantime: that stays.
            var wanted = order.Select(g => g.Id).Where(now.Contains).Distinct().ToList();
            wanted.AddRange(now.Except(wanted));
            if (!wanted.SequenceEqual(now)) Links = wanted;
        });

        public IGroupObjectTreeElement ParentTreeElement => Device.GroupObjectTree.ParentOf(this)!;
        public ObservableCollection<IGroupObjectTreeElement> ChildGroupTreeElements { get; } = [];
    }

    public sealed partial class Connector
    {
        private ComObjectInstanceRef Object => (ComObjectInstanceRef)Owner!;
        public GroupAddress GroupAddress => Ref<GroupAddress>("GroupAddressRefId");
        public bool Send { get => Object.Links is [var first, ..] && first == Read("GroupAddressRefId"); set => Object.SetSending(Read("GroupAddressRefId")!, value); }
        private XElement? Old => Object.OldLinks.FirstOrDefault(e => (string?)e.Attribute("GroupAddressRefId") == Read("GroupAddressRefId"));
        public bool Acknowledge { get => (string?)Old?.Attribute("Acknowledge") is "true" or "1"; set => Old?.SetAttributeValue("Acknowledge", value ? "true" : "false"); }
        public override string ToString() => GroupAddress?.AddressString ?? Read("GroupAddressRefId")!;
    }

    public sealed partial class ParameterInstanceRef
    {
        private Device Device => Up<Device>();
        internal string RefId => Device.FullId(Read("RefId") ?? "");
        internal override string MadeId => Device.IdOf(RefId);
        private string? Stored => Device.StoredValues.GetValueOrDefault(RefId);
        internal string RawValue => Stored ?? InstanceDefault;
        // A module can give a parameter another number in each of its instances.
        private string InstanceDefault => ParameterRef?.Parameter?.Read("BaseValue") != null && Device.Program is { } p ? p.DynamicPart.Default(RefId, Device.StoredValues) : ParameterRef?.RawValue ?? "";
        internal override void Attach() { if (Xml.Parent == null) Model.Container(Device.Xml, "ParameterInstanceRefs").Add(Xml); }
        internal override string? Key(string name) => name == "name" ? Name : base.Key(name);
        private ParameterRef? _ref;
        public ParameterRef ParameterRef => _ref ??= (Model.Find(DynamicPart.Definition(RefId)) as ParameterRef)!;
        public string Name => ParameterRef?.Text ?? "";
        public ModuleInstance ParentModuleInstance => Device.Module(RefId)!;
        public string InternalName => ParameterRef?.Name ?? "";
        public string UniqueId => RefId;
        public bool IsActive => Device.IsInUse(Device.Shown, RefId);
        internal bool IsShown => Device.Shown.ParameterSet.Contains(RefId);
        /// <summary>The value as the user knows it: the text of a choice, a number with its unit.</summary>
        internal string DisplayValue
        {
            get
            {
                var text = DisplayText;
                return (ParameterRef?.Read("SuffixText") ?? ParameterRef?.Parameter?.Read("SuffixText")) is { Length: > 0 } unit && Device.Model.File.Program(Device.Program?.Id)?.Format(RefId).Kind != ValueKind.Choice ? $"{text} {unit}" : text;
            }
        }
        internal string DisplayText => Device.Program is { } p && Model.File.Program(p.Id) is { } part && part.Dynamic.Knows(RefId) ? part.Format(RefId).Show(RawValue) : RawValue;
        public bool IsDefault => Stored is not { } v || v == InstanceDefault;
        public object? Value
        {
            get => global::Knx.Ets.Sdk.Product.Parameter.ParseValue(RawValue, ParameterRef?.Parameter?.ParameterType);
            set
            {
                var text = XmlValue.Format(value is Enum e ? Convert.ToInt64(e, System.Globalization.CultureInfo.InvariantCulture) : value) ?? "";
                if (Device.Program is null) { Set("Value", text); return; }
                try { Device.Configure([new(RefId, text)]); }
                catch (ValueException x) { throw new ArgumentException(x.Message, nameof(value), x); }
            }
        }
    }

    public sealed partial class ParameterInstanceRefCollection
    {
        public ParameterInstanceRef FindByName(string name) => this.Of<ParameterInstanceRef>().FirstOrDefault(p => p.InternalName == name)!;
        public ParameterInstanceRef this[ushort index] => At<ParameterInstanceRef>(index);
    }

    public sealed partial class ChannelInstance
    {
        private Device Device => Up<Device>();
        internal string RefId => Device.FullId(Read("RefId") ?? "");
        private XElement? Channel => Device.Program is { } p ? XmlNames.Select(p.Xml, "Dynamic//Channel").FirstOrDefault(c => (string?)c.Attribute("Id") == RefId) : null;
        internal override void Attach() { if (Xml.Parent == null) Model.Container(Device.Xml, "ChannelInstances").Add(Xml); }
        public string Text => (string?)Channel?.Attribute("Text") ?? "";
        public bool IsActive => Device.Shown.ActiveChannels.Contains(RefId);
        public ObservableCollection<ComObjectInstanceRef> ActiveComObjectInstances => [.. Device.ActiveComObjectInstanceRefs.Of<ComObjectInstanceRef>().Where(o => o.ChannelId == RefId)];
        public ObservableCollection<IGroupObjectTreeElement> ChildGroupTreeElements => [.. Device.GroupObjectTree.ChildrenOf(this)];
        public IGroupObjectTreeElement ParentTreeElement => Device.GroupObjectTree.ParentOf(this)!;
    }

    public sealed partial class ModuleInstance
    {
        private Device Device => Up<Device>();
        private string Name => Device.ModuleOf(Id.Length > 0 ? Id : Read("RefId") ?? "");
        public ModuleDef ModuleDef => (Model.Find(Device.FullId(Regex.Replace(Name, @"_M-\d+_MI-\d+", ""))) as ModuleDef)!;
        public string ModuleDefId => ModuleDef?.Id ?? "";
        public string ModuleId => Read("RefId") ?? "";
        public string SubModuleDefId => "";
        public string SubModuleId => "";
        public ModuleArgumentCollection ModuleArguments => Items<ModuleArgumentCollection>("Arguments/Argument");
        internal string? ArgumentByName(string name) =>
            (string?)XmlNames.Select(Xml, "Arguments/Argument").FirstOrDefault(a => (string?)Model.FindElement(Device.FullId((string?)a.Attribute("RefId") ?? ""))?.Attribute("Name") == name)?.Attribute("Value");
        internal long Argument(string refId) => XmlNames.Select(Xml, "Arguments/Argument").Where(a => Device.FullId((string?)a.Attribute("RefId") ?? "") == refId).Select(a => (long?)a.Attribute("Value")).FirstOrDefault() ?? 0;
        public ComObjectInstanceRefCollection ComObjectInstanceRefs => Make<ComObjectInstanceRefCollection>("All", () => Device.Objects(Name));
        public ParameterInstanceRefCollection ParameterInstanceRefs => Make<ParameterInstanceRefCollection>("All", () => Device.AllParameters(Name));
        public RefComObjectInstanceRefCollection ActiveComObjectInstanceRefs => Make<RefComObjectInstanceRefCollection>("Active", () => ComObjectInstanceRefs.List.Where(o => ((ComObjectInstanceRef)o).IsActive));
        public RefParameterInstanceRefCollection ActiveParameterInstanceRefs => Make<RefParameterInstanceRefCollection>("Active", () => ParameterInstanceRefs.List.Where(o => ((ParameterInstanceRef)o).IsActive));
        public RefChannelIndependentComObjectInstanceRefCollection ActiveChannelIndependentComObjectInstances =>
            Make<RefChannelIndependentComObjectInstanceRefCollection>("Active", () => ActiveComObjectInstanceRefs.List.Where(o => ((ComObjectInstanceRef)o).ChannelId.Length == 0));
        public ChannelInstanceCollection ChannelInstances => Items<ChannelInstanceCollection>("ChannelInstances/ChannelInstance");
        public RefChannelInstanceCollection ActiveChannelInstances => Make<RefChannelInstanceCollection>("Active", () => ChannelInstances.List.Where(c => ((ChannelInstance)c).IsActive));
    }
}

namespace Knx.Ets.Sdk.MasterData
{
    public abstract partial class RefDatapointTypeCollection
    {
        private void Change(Func<List<string>, IEnumerable<string>> change) => Owner!.Set("DatapointType", string.Join(' ', change([.. List.Select(d => d.Id)]).Distinct()));
        public void AddDatapointType(DatapointType datapointType) => AddDatapointTypes([datapointType]);
        public void AddDatapointTypes(IEnumerable<DatapointType> datapointTypes) => Change(l => l.Concat(datapointTypes.Select(d => d.Id)));
        public void AddDatapointSubType(DatapointSubtype datapointSubType) => AddDatapointSubTypes([datapointSubType]);
        public void AddDatapointSubTypes(IEnumerable<DatapointSubtype> datapointSubTypes) => Change(l => l.Concat(datapointSubTypes.Select(d => d.Id)));
        public void RemoveDatapointTypes(IEnumerable<DatapointType> datapointTypes) => Change(l => l.Except(datapointTypes.Select(d => d.Id)));
        public void RemoveDatapointSubtypes(IEnumerable<DatapointSubtype> datapointSubtypes) => Change(l => l.Except(datapointSubtypes.Select(d => d.Id)));
        public void Clear() => Change(_ => []);
    }
}

// Types of the SDK that are no objects of the tree, but show an element all the same.

namespace Knx.Ets.Sdk
{
    /// <summary>The element behind such an object.</summary>
    internal sealed class Part : DomObject
    {
        public static Part Of(DomObject owner, XElement? e) => owner.Model.Create<Part>(e ?? new XElement("None"), owner);
        public static IEnumerable<Part> Of(DomObject owner, string path) => XmlNames.Select(owner.Xml, path).Select(e => Of(owner, e));
        /// <summary>The only element at the path, or an empty one.</summary>
        public static Part One(DomObject owner, string path) => Of(owner, XmlNames.Select(owner.Xml, path).FirstOrDefault());
    }
}

namespace Knx.Ets.Sdk.Product
{
    public sealed partial class RegistrationInfo
    {
        internal Part Part { get; init; } = null!;
        private T Get<T>(string path, T absent = default!) => Part.Get(path, absent);
    }

    public sealed partial class AddressTable
    {
        internal Part Part { get; init; } = null!;
        private T Get<T>(string path, T absent = default!) => Part.Get(path, absent);
        private T Ref<T>(string path) where T : DomObject => Part.Ref<T>(path);
    }

    public sealed partial class AssociationTable
    {
        internal Part Part { get; init; } = null!;
        private T Get<T>(string path, T absent = default!) => Part.Get(path, absent);
        private T Ref<T>(string path) where T : DomObject => Part.Ref<T>(path);
    }

    public sealed partial class ApplicationOptions
    {
        internal Part Part { get; init; } = null!;
        private T Get<T>(string path, T absent = default!) => Part.Get(path, absent);
    }

    public sealed partial class ApplicationExtension
    {
        internal Part Part { get; init; } = null!;
        private T Get<T>(string path, T absent = default!) => Part.Get(path, absent);
        public BaggageCollection Baggages => Part.Make<BaggageCollection>("Baggages", () => XmlNames.Select(Part.Xml, "Baggage").Select(e => Part.Model.Find((string?)e.Attribute("RefId"))).OfType<DomObject>());
    }

    public sealed partial class ApplicationMessage
    {
        internal Part Part { get; init; } = null!;
        private T Get<T>(string path, T absent = default!) => Part.Get(path, absent);
    }

    public sealed partial class ApplicationProgramSecurityRole
    {
        internal Part Part { get; init; } = null!;
        private T Get<T>(string path, T absent = default!) => Part.Get(path, absent);
        public ApplicationProgram ApplicationProgram => Part.Up<ApplicationProgram>();
    }

    public sealed partial class ApplicationProgramBusInterface
    {
        internal Part Part { get; init; } = null!;
        private T Get<T>(string path, T absent = default!) => Part.Get(path, absent);
        public ApplicationProgram ApplicationProgram => Part.Up<ApplicationProgram>();
    }

    public sealed partial class Argument
    {
        internal Part Part { get; init; } = null!;
        private T Get<T>(string path, T absent = default!) => Part.Get(path, absent);
        public ModuleDef Parent => Part.Up<ModuleDef>();
    }

    public sealed partial class Allocator
    {
        internal Part Part { get; init; } = null!;
        private T Get<T>(string path, T absent = default!) => Part.Get(path, absent);
        public ApplicationProgram Parent => Part.Up<ApplicationProgram>();
        public ModuleDef ParentModuleDef => Part.Up<ModuleDef>();
    }

    public sealed partial class CalculationParameter
    {
        internal Part Part { get; init; } = null!;
        private T Get<T>(string path, T absent = default!) => Part.Get(path, absent);
        private T Ref<T>(string path) where T : DomObject => Part.Ref<T>(path);
        public ParameterCalculation ParameterCalculation => Part.Up<ParameterCalculation>();
    }

    public sealed partial class ValidationParameter
    {
        internal Part Part { get; init; } = null!;
        private T Get<T>(string path, T absent = default!) => Part.Get(path, absent);
        private T Ref<T>(string path) where T : DomObject => Part.Ref<T>(path);
        public ParameterValidation ParameterValidation => Part.Up<ParameterValidation>();
    }

    public sealed partial class ApplicationFixUp
    {
        internal Part Part { get; init; } = null!;
        public ApplicationAbsoluteSegment CodeSegment => Part.Ref<ApplicationAbsoluteSegment>("CodeSegment");
        public MasterData.MaskEntry FunctionReference => Part.Ref<MasterData.MaskEntry>("FunctionRef");
        public IEnumerable<uint> Offsets => XmlNames.Select(Part.Xml, "Offset").Select(e => uint.Parse(e.Value, CultureInfo.InvariantCulture)).ToList();
    }

    public sealed partial class ApplicationParameter
    {
        internal DomObject Of { get; init; } = null!;
        public ParameterCollection Parameters => Of.Items<ParameterCollection>("Static/Parameters/Parameter");
        public ParameterUnionCollection Unions => Of.Items<ParameterUnionCollection>("Static/Parameters/Union");
    }
}

namespace Knx.Ets.Sdk.Product
{
    public sealed partial class Manufacturer
    {
        /// <summary>The element Manufacturer in one of the files of this manufacturer, which holds the things themselves.</summary>
        private XElement? In(string file) => Model.File.Archive.Document($"{Id}/{file}") is { Root: { } r } ? XmlNames.Select(r, "ManufacturerData/Manufacturer").FirstOrDefault() : null;

        private T Of<T>(string file, string path) where T : DomCollectionBase => Make<T>(path, () => In(file) is { } m ? XmlNames.Select(m, path).Select(e => Model.Wrap(e)!) : []);

        public HardwareCollection Hardware => Of<HardwareCollection>("Hardware.xml", "Hardware/Hardware");
        public CatalogSectionCollection CatalogSections => Of<CatalogSectionCollection>("Catalog.xml", "Catalog/CatalogSection");
        public BaggageCollection Baggages => Of<BaggageCollection>("Baggages.xml", "Baggages/Baggage");
        public IEnumerable<CatalogItem> AllCatalogItems => In("Catalog.xml") is { } m ? XmlNames.Select(m, "Catalog//CatalogItem").Select(Model.Wrap<CatalogItem>) : [];
        public ApplicationProgramCollection ApplicationPrograms => Make<ApplicationProgramCollection>("ApplicationPrograms", () => Model.File.Archive.Names
            .Where(n => n.StartsWith($"{Id}/{Id}_A-", StringComparison.OrdinalIgnoreCase)).Order().Select(n => Model.Find(n[(Id.Length + 1)..^4])).OfType<ApplicationProgram>());
        public ManufacturerCollection CompatibilityGroup => Make<ManufacturerCollection>("CompatibilityGroup", () =>
            Read("CompatibilityGroup") is { } g ? Xml.Parent!.Elements().Where(m => (string?)m.Attribute("CompatibilityGroup") == g).Select(e => Model.Wrap(e)!) : [this]);
    }

    public sealed partial class Hardware2Program
    {
        private IEnumerable<ApplicationProgram> Programs => XmlNames.Select(Xml, "ApplicationProgramRef").Select(e => Model.Find((string?)e.Attribute("RefId"))).OfType<ApplicationProgram>();
        internal bool ProgramsResolved => XmlNames.Select(Xml, "ApplicationProgramRef").All(e => Model.Find((string?)e.Attribute("RefId")) is ApplicationProgram);
        public ApplicationProgram ApplicationProgram => Programs.FirstOrDefault()!;
        public ApplicationProgram ApplicationProgram2 => Programs.ElementAtOrDefault(1)!;
        public IEnumerable<MediumType> MediumTypes => (Read("MediumTypes") ?? "").Split(' ', StringSplitOptions.RemoveEmptyEntries).Select(Model.Find).OfType<MediumType>().ToList();
        public RegistrationInfo RegistrationInfo => new() { Part = Part.One(this, "RegistrationInfo") };
        public bool IsBrokenForEditing => ApplicationProgram is null;
    }

    public sealed partial class Product
    {
        public RegistrationInfo RegistrationInfo => new() { Part = Part.One(this, "RegistrationInfo") };
    }

    public sealed partial class ProductBaggage
    {
        public Baggage Baggage => Ref<Baggage>("RefId");
    }

    public sealed partial class ProductAttributeCollection
    {
        public bool HasName(string name) => this[name] != null;
    }

    public sealed partial class CatalogItem
    {
        public IEnumerable<MediumType> MediumTypes => Hardware2Program?.MediumTypes ?? [];
    }

    public partial class Baggage
    {
        public bool Hidden => Read("FileInfo/Hidden") is "true" or "1";
        public bool ReadOnly => Read("FileInfo/ReadOnly") is "true" or "1";
        public DateTime TimeInfo => Get<DateTime>("FileInfo/TimeInfo");
    }

    public sealed partial class ApplicationProgram
    {
        internal DynamicPart DynamicPart => Model.File.Program(Id)!.Dynamic;

        internal static XmlDocument ToDocument(DomObject of, string path)
        {
            var d = new XmlDocument();
            if (XmlNames.Select(of.Xml, path).FirstOrDefault() is not { } e) return d;
            if (path == "Dynamic")
            {
                e = new XElement(e);
                foreach (var node in e.DescendantsAndSelf())
                {
                    node.Name = node.Name.LocalName;
                    node.Attributes().Where(a => a.IsNamespaceDeclaration).Remove();
                }
            }
            using var r = e.CreateReader();
            d.Load(r);
            return d;
        }

        public Manufacturer Manufacturer => Up<Manufacturer>();
        public AddressTable AddressTable => new() { Part = Part.One(this, "Static/AddressTable") };
        public AssociationTable AssociationTable => new() { Part = Part.One(this, "Static/AssociationTable") };
        public ApplicationOptions ApplicationProgramOptions => new() { Part = Part.One(this, "Static/Options") };
        public ApplicationExtension Extension => new() { Part = Part.One(this, "Static/Extension") };
        public ApplicationParameter Parameters => new() { Of = this };
        public IList<Allocator> Allocators => Part.Of(this, "Static/Allocators/Allocator").Select(p => new Allocator { Part = p }).ToList();
        public IEnumerable<ApplicationProgramBusInterface> BusInterfaces => Part.Of(this, "Static/BusInterfaces/BusInterface").Select(p => new ApplicationProgramBusInterface { Part = p }).ToList();
        public IEnumerable<ApplicationProgramSecurityRole> SecurityRoles => Part.Of(this, "Static/SecurityRoles/SecurityRole").Select(p => new ApplicationProgramSecurityRole { Part = p }).ToList();
        public IEnumerable<ApplicationMessage> Messages => Part.Of(this, "Static/Messages/Message").Select(p => new ApplicationMessage { Part = p }).ToList();
        public IEnumerable<ApplicationFixUp> FixUpList => Part.Of(this, "Static/FixupList/Fixup").Select(p => new ApplicationFixUp { Part = p }).ToList();
        public uint ComObjectTableOffset => Get<uint>("Static/ComObjectTable/Offset");
        public ApplicationAbsoluteSegment CommunicationObjectTableSegment => Ref<ApplicationAbsoluteSegment>("Static/ComObjectTable/CodeSegment");
        public XmlDocument Dynamic => ToDocument(this, "Dynamic");
        public string DynamicAsString => Dynamic.OuterXml;
        public XmlDocument LoadProcedures => ToDocument(this, "Static/LoadProcedures");
        public XmlDocument DeviceCompare => ToDocument(this, "Static/DeviceCompare");
        public string DeviceCompareAsString => DeviceCompare.OuterXml;
        public string Script => XmlNames.Select(Xml, "Static/Script").FirstOrDefault()?.Value ?? "";
        // The last part of M-00FA_A-0001-10-ABCD.
        public string Fingerprint => Id.Split('_')[^1].Split('-').ElementAtOrDefault(3) ?? "";
        public byte[] HardwareType => XmlNames.Select(Xml, "Static/LoadProcedures//LdCtrlCompareProp").Where(e => (string?)e.Attribute("PropId") == "78")
            .Select(e => Convert.FromHexString((string?)e.Attribute("InlineData") ?? "")).FirstOrDefault() ?? [];
        public IEnumerable<byte> ReplacesVersions => Bytes("ReplacesVersions");
        public IEnumerable<byte> TunnelingAddressIndices => Bytes("TunnelingAddressIndices");
        private List<byte> Bytes(string name) => (Read(name) ?? "").Split(' ', StringSplitOptions.RemoveEmptyEntries).Select(t => byte.Parse(t, CultureInfo.InvariantCulture)).ToList();
        public bool RequiresExternalSoftware => Extension is var x && (x.EtsUiPlugin.Length > 0 || x.EtsDownloadPlugin.Length > 0 || x.EtsDataHandlerPlugin.Length > 0
            || x.Ets3UiPlugin != default || x.Ets3DataPlugin != default || x.Ets3HawkPlugin != default);
        public bool IsRegistered => Manufacturer?.Hardware.Of<Hardware>().SelectMany(h => h.Hardware2Programs.Of<Hardware2Program>()).FirstOrDefault(p => p.ApplicationProgram == this)?.RegistrationInfo.RegistrationStatus
            is RegistrationStatus.Registered or RegistrationStatus.Certified;
        public string CustomerAdjustableParameters => string.Join(" ", ParameterRefs.Of<ParameterRef>().Where(r => r.CustomerAdjustable).Select(r => r.Id));
    }

    public partial class ModuleDef
    {
        public IEnumerable<Allocator> Allocators => Part.Of(this, "Static/Allocators/Allocator").Select(p => new Allocator { Part = p }).ToList();
        public IEnumerable<Argument> Arguments => Part.Of(this, "Arguments/Argument").Select(p => new Argument { Part = p }).ToList();
        public ApplicationParameter Parameters => new() { Of = this };
        public XmlDocument Dynamic => ApplicationProgram.ToDocument(this, "Dynamic");
        public XmlDocument LoadProcedures => ApplicationProgram.ToDocument(this, "Static/LoadProcedures");
    }

    public sealed partial class ApplicationBinaryData
    {
        public string Name => Get<string>("Name");
        public byte[] Data => Convert.FromBase64String(XmlNames.Select(Xml, "Data").FirstOrDefault()?.Value ?? "");
    }

    public abstract partial class ApplicationSegment
    {
        public byte[] Data => Convert.FromBase64String(XmlNames.Select(Xml, "Data").FirstOrDefault()?.Value ?? "");
        public byte[] Mask => Convert.FromBase64String(XmlNames.Select(Xml, "Mask").FirstOrDefault()?.Value ?? "");
    }

    public abstract partial class ComObjectBase
    {
        public virtual IEnumerable<DomObject> DatapointType => Datapoints(this);

        internal static List<DomObject> Datapoints(DomObject of)
        {
            for (var d = of; d != null; d = d.Defaults)
                if (d.Read("DatapointType") is { } text) return text.Split(' ', StringSplitOptions.RemoveEmptyEntries).Select(of.Model.Find).OfType<DomObject>().ToList();
            return [];
        }
    }

    public sealed partial class ComObjectRef
    {
        internal override DomObject? Defaults => ComObject;
        public IEnumerable<DomObject> DatapointType => ComObjectBase.Datapoints(this);
        public List<string> Roles => [.. (Read("Roles") ?? "").Split(' ', StringSplitOptions.RemoveEmptyEntries)];
    }

    public partial class Parameter
    {
        public ApplicationProgram ApplicationProgram => Up<ApplicationProgram>();
        public virtual object? Value => ParseValue(Read("Value") ?? "", Ref<ParameterType>("ParameterType"));

        /// <summary>The value of a parameter as the type of the parameter means it.</summary>
        internal static object? ParseValue(string text, ParameterType? type) => type switch
        {
            ParameterTypeNumber or ParameterTypeTime => XmlValue.Parse(text, typeof(long)),
            ParameterTypeFloat => XmlValue.Parse(text, typeof(double)),
            ParameterTypeRaw => XmlValue.Parse(text, typeof(byte[])),
            // The base only tells what goes into the device. What is chosen is a number in any case.
            ParameterTypeRestriction => XmlValue.Parse(text, typeof(uint)) ?? text,
            ParameterTypeColor => XmlValue.Parse(text, typeof(System.Drawing.Color)) ?? text,
            ParameterTypeNone => null,
            _ => text,
        };
    }

    public partial class IoTPointParameter
    {
        public string PointReference => Read("IoT/PointReference") ?? "";
    }

    public sealed partial class ParameterRef
    {
        internal override DomObject? Defaults => Parameter;
        internal string RawValue => Read("Value") ?? Parameter?.Read("Value") ?? "";
        public object? DefaultValue => Value;
        public object? Value => global::Knx.Ets.Sdk.Product.Parameter.ParseValue(RawValue, Parameter?.ParameterType);
    }

    public sealed partial class ParameterTypeRaw
    {
        public uint MaxSize => Get("TypeRawData/MaxSize", Get<uint>("TypeRaw/MaxSize"));
    }

    public sealed partial class ParameterTypeDate
    {
        public ParameterTypeDateEncoding Encoding => ParameterTypeDateEncoding.DPT_11;
    }

    public sealed partial class ParameterTypeFloat
    {
        public ParameterTypeFloatEncoding Encoding => Enum.TryParse<ParameterTypeFloatEncoding>(Regex.Replace(Read("TypeFloat/Encoding") ?? "", "[ -]", "_"), true, out var e) ? e : default;
    }

    public sealed partial class ParameterCalculation
    {
        public ICollection<CalculationParameter> LParameters => Part.Of(this, "LParameters/ParameterRefRef").Select(p => new CalculationParameter { Part = p }).ToList();
        public ICollection<CalculationParameter> RParameters => Part.Of(this, "RParameters/ParameterRefRef").Select(p => new CalculationParameter { Part = p }).ToList();
    }

    public sealed partial class ParameterValidation
    {
        public ICollection<ValidationParameter> Parameters => Part.Of(this, "ParameterRefRef").Select(p => new ValidationParameter { Part = p }).ToList();
    }
}

namespace Knx.Ets.Sdk.MasterData
{
    public sealed partial class KnxMasterData
    {
        public RefFunctionTypeCollection FunctionTypes => Make<RefFunctionTypeCollection>("FunctionTypes", () => AllFunctionTypes.List.Where(f => f.Xml.Parent?.Name.LocalName == "FunctionTypes"));
        public RefFunctionGroupCollection FunctionGroups => Make<RefFunctionGroupCollection>("FunctionGroups", () => AllFunctionGroups.List.Where(f => f.Xml.Parent?.Name.LocalName != "FunctionGroup"));
    }

    public sealed partial class DatapointType
    {
        // 1 bit is the first of the sizes, 8 bits the eighth.
        public ObjectSize ObjectSize => SizeInBit < 8 ? (ObjectSize)(SizeInBit - 1) : (ObjectSize)(6 + SizeInBit / 8);
    }

    public sealed partial class MediumType
    {
        public bool SupportsDomainAddress => DomainAddressLength > 0;
    }

    public sealed partial class FunctionPoint
    {
        public IEnumerable<string> Characteristics => (Read("Characteristics") ?? "").Split(' ', StringSplitOptions.RemoveEmptyEntries);
    }

    public sealed partial class FunctionType
    {
        public Uri? IconUri => null;
    }

    public sealed partial class SpaceUsage
    {
        public Uri? IconUri => null;
        public IEnumerable<string> Relations => (Read("Relations") ?? "").Split(' ', StringSplitOptions.RemoveEmptyEntries);
    }

    public sealed partial class InterfaceObjectProperty
    {
        public IReadOnlyList<PropertyDataType> PropertyDataTypes => (Read("PDT") ?? "").Split(' ', StringSplitOptions.RemoveEmptyEntries).Select(Model.Find).OfType<PropertyDataType>().ToList();
        public PropertyDataType? PropertyDataType => PropertyDataTypes.FirstOrDefault();
    }

    public sealed partial class HawkConfigurationData
    {
        public uint LegacyVersion => Get<uint>("LegacyVersion");
        public string ConfigurationData => Xml.ToString(SaveOptions.DisableFormatting);
        public XmlDocument ConfigurationDataXml { get { var d = new XmlDocument(); d.LoadXml(ConfigurationData); return d; } }
    }

    public sealed partial class MaskVersion
    {
        public ReadOnlyCollection<HawkConfigurationData> HawkConfigurationData => XmlNames.Select(Xml, "HawkConfigurationData").Select(Model.Wrap<HawkConfigurationData>).ToList().AsReadOnly();
        public RefMaskVersionCollection DownwardCompatibleMasks => Make<RefMaskVersionCollection>("DownwardCompatibleMasks", () =>
            XmlNames.Select(Xml, "DownwardCompatibleMasks/DownwardCompatibleMask").Select(e => Model.Find((string?)e.Attribute("RefId"))).OfType<DomObject>());
    }
}

// The project itself, its installations, buildings and trades, and the roll of changes.

namespace Knx.Ets.Sdk.Project
{
    public sealed partial class Project
    {
        private XElement Info => Model.File.Information;
        private T Of<T>(string attribute, T absent = default!) => (string?)Info.Attribute(attribute) is { } s ? XmlValue.Parse(s, absent) : absent is null && typeof(T) == typeof(string) ? (T)(object)"" : absent;
        private void SetInfo(string attribute, object? value) => Edit("Project." + attribute, () => Info.SetAttributeValue(attribute, XmlValue.Format(value)));
        private T InfoItems<T>(string path) where T : DomCollectionBase
        {
            var c = Make<T>(path, () => XmlNames.Select(Info, path).Select(e => Model.Wrap(e)!));
            (c.Xml, c.Path) = (Info, path);
            return c;
        }
        public override string ToString() => Name;

        public string Name { get => Of<string>("Name"); set => SetInfo("Name", value); }
        public string Comment { get => Of<string>("Comment"); set => SetInfo("Comment", value); }
        public string ProjectNumber { get => Of<string>("ProjectNumber"); set => SetInfo("ProjectNumber", value); }
        public string ContractNumber { get => Of<string>("ContractNumber"); set => SetInfo("ContractNumber", value); }
        public CompletionStatus CompletionStatus { get => Of<CompletionStatus>("CompletionStatus"); set => SetInfo("CompletionStatus", value); }
        public ProjectType ProjectType { get => Of<ProjectType>("ProjectType"); set => SetInfo("ProjectType", value); }
        public DateTime ProjectStart { get => Of<DateTime>("ProjectStart"); set => SetInfo("ProjectStart", value); }
        public DateTime ProjectEnd { get => Of<DateTime>("ProjectEnd"); set => SetInfo("ProjectEnd", value); }
        public DateTime LastModified => Of<DateTime>("LastModified");
        public DateTime ImportDate => Of<DateTime>("ImportDate");
        public Guid ProjectGuid => Of<Guid>("Guid");
        public GroupAddressStyle GroupAddressStyle => Of("GroupAddressStyle", GroupAddressStyle.ThreeLevel);
        public ProjectTracingLevels ProjectTracingLevel => Of<ProjectTracingLevels>("ProjectTracingLevel");
        public ProjectEncoding CodePage => Enum.TryParse<ProjectEncoding>(Of<string>("CodePage").Replace('-', '_'), true, out var e) ? e : ProjectEncoding.Iso_8859_1;
        public bool Hide16BitGroupsFromLegacyPlugins { get => Of<bool>("Hide16BitGroupsFromLegacyPlugins"); set => SetInfo("Hide16BitGroupsFromLegacyPlugins", value); }
        public bool IsPasswordProtected => ProjectPassword != null;
        public string? ProjectPassword => null;
        /// <summary>The number in P-04B9, unless another one was given.</summary>
        public ushort ProjectId
        {
            get => Of("ProjectId", ushort.TryParse(Id.AsSpan(2), NumberStyles.HexNumber, CultureInfo.InvariantCulture, out var n) ? n : (ushort)0);
            set => SetInfo("ProjectId", value);
        }

        public InstallationCollection Installations => Items<InstallationCollection>("Installations/Installation");
        public Installation DefaultInstallation => Installations.At<Installation>(0);
        public ProjectHistoryCollection ProjectHistories => InfoItems<ProjectHistoryCollection>("HistoryEntries/HistoryEntry");
        public ProjectTraceCollection ProjectTraces => InfoItems<ProjectTraceCollection>("ProjectTraces/ProjectTrace");
        public ToDoItemCollection ToDoItems => InfoItems<ToDoItemCollection>("ToDoItems/ToDoItem");
        public UserFileCollection UserFiles => InfoItems<UserFileCollection>("UserFiles/UserFile");
        public AddinDataCollection AddinData => InfoItems<AddinDataCollection>("AddinData/AddinData");
        public CertificateCollection DeviceCertifcates => InfoItems<CertificateCollection>("DeviceCertificates/DeviceCertificate");
        public TagCollection Tags => InfoItems<TagCollection>("Tags/Tag");
        public UndoManager UndoManager => _undo ??= new UndoManager { History = Model.File.History };
        private UndoManager? _undo;
    }

    public sealed partial class Installation
    {
        public override string ToString() => Name.Length > 0 ? Name : Model.Project.Name;
        internal override string? Key(string name) => name == "installationId" ? XmlValue.Format(InstallationId) : base.Key(name);

        public DeviceCollection AllDevices => Make<DeviceCollection>("All", () => XmlNames.Select(Xml, "Topology//DeviceInstance").Select(Model.Wrap<Device>));
        public ReadOnlyGroupAddressCollection AllGroupAddresses => Make<ReadOnlyGroupAddressCollection>("All", () => XmlNames.Select(Xml, "GroupAddresses//GroupAddress").Select(Model.Wrap<GroupAddress>));
        public ReadOnlyGroupRangeCollection AllGroupRanges => Make<ReadOnlyGroupRangeCollection>("All", () => XmlNames.Select(Xml, "GroupAddresses//GroupRange").Select(Model.Wrap<GroupRange>));
        public RefUnassignedDeviceCollection UnassignedDevices => Make<RefUnassignedDeviceCollection>("All", () => XmlNames.Select(Xml, "Topology/UnassignedDevices/DeviceInstance").Select(Model.Wrap<Device>));
        public Line CurrentLine { get => AllLines.FirstOrDefault()!; set => throw SdkGap.Missing("Installation.CurrentLine = "); }
        private IEnumerable<Line> AllLines => XmlNames.Select(Xml, "Topology/Area/Line").Select(Model.Wrap<Line>);

        private Dictionary<ushort, GroupAddress> _byAddress = [];
        private int _version = -1;
        internal Dictionary<ushort, GroupAddress> ByAddress
        {
            get
            {
                if (_version == Model.Version) return _byAddress;
                var all = new Dictionary<ushort, GroupAddress>();
                foreach (var g in AllGroupAddresses.Of<GroupAddress>()) all.TryAdd(g.Address, g);
                _version = Model.Version;
                return _byAddress = all;
            }
        }
        /// <summary>The group addresses in use.</summary>
        internal ICollection<int> Addresses => [.. ByAddress.Keys.Select(a => (int)a)];

        public IPAddress RoutingMulticastAddress
        {
            get => IPAddress.TryParse(Read("IPRoutingMulticastAddress"), out var a) ? a : KnxMulticastAddress.DefaultMulticastAddress;
            set => Set("IPRoutingMulticastAddress", value?.ToString());
        }

        public void Move(GroupRange sourceGroupRange, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Move([sourceGroupRange], addressAllocations, startAddressOrOffset);
        public void Move(IEnumerable<GroupRange> sourceGroupRanges, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => GroupRanges.Take(sourceGroupRanges, addressAllocations, startAddressOrOffset);
    }

    public sealed partial class SplitInfo
    {
        public ProjectRelatedObject SplitRootObject => (Model.Find(Read("ObjectPath")) as ProjectRelatedObject)!;
    }

    public sealed partial class BuildingPart
    {
        public BuildingPartType Type => Get<BuildingPartType>("Type");
        public RefDeviceCollection Devices => Make<RefDeviceCollection>("All", () => Holder.Devices(this));
        public void Link(Device device) => Link([device]);
        public void Link(IEnumerable<Device> devices) => Holder.Link(this, devices);
        public void Unlink(Device device) => Unlink([device]);
        public void Unlink(IEnumerable<Device> devices) => Holder.Unlink(this, devices);
        public void Move(BuildingPart sourceBuildingPart) => Move([sourceBuildingPart]);
        public void Move(IEnumerable<BuildingPart> sourceBuildingParts) => Holder.Move(this, sourceBuildingParts);
        public void Move(IEnumerable<BuildingFunction> sourceBuildingFunctions) => Holder.Move(this, sourceBuildingFunctions);
    }

    /// <summary>What buildings and trades have in common: they name devices that are elsewhere.</summary>
    internal static class Holder
    {
        public static IEnumerable<Device> Devices(DomObject of) => XmlNames.Select(of.Xml, "DeviceInstanceRef").Select(r => of.Model.Find((string?)r.Attribute("RefId"))).OfType<Device>();

        /// <summary>A device is in one building only, and in one trade.</summary>
        public static void Link(DomObject to, IEnumerable<Device> devices) => to.Edit(to.GetType().Name + ".Link", () =>
        {
            foreach (var d in devices.ToList())
            {
                foreach (var other in to.Model.HolderOf(d.Id).Where(h => h.GetType() == to.GetType()).ToList()) Unlink(other, [d]);
                to.Xml.Add(new XElement(to.Model.Ns + "DeviceInstanceRef", new XAttribute("RefId", d.Id)));
            }
        });

        public static void Unlink(DomObject from, IEnumerable<Device> devices) => from.Edit(from.GetType().Name + ".Unlink", () =>
        {
            var ids = devices.Select(d => d.Id).ToHashSet();
            XmlNames.Select(from.Xml, "DeviceInstanceRef").Where(r => ids.Contains((string?)r.Attribute("RefId") ?? "")).ToList().ForEach(r => r.Remove());
        });

        public static void Move(DomObject to, IEnumerable<DomObject> parts) => to.Edit(to.GetType().Name + ".Move", () =>
        {
            foreach (var p in parts.ToList())
            {
                if (to.Xml.AncestorsAndSelf().Contains(p.Xml)) throw new InvalidOperationException($"{p} cannot be moved into itself.");
                p.Xml.Remove();
                to.Xml.Add(p.Xml);
            }
        });

        public static List<T> Copy<T>(DomCollectionBase to, IEnumerable<T> sources, int count, GroupAddressStrategy? strategy) where T : DomObject => to.Edit(typeof(T).Name + ".Copy", () =>
        {
            var all = sources.ToList();
            return Enumerable.Range(0, count).SelectMany(_ => all.Select(s =>
            {
                var e = to.Model.Copy(s.Xml, to.InstallationXml);
                e.SetAttributeValue("Name", to.UniqueCopy(s.Read("Name") ?? ""));
                // A device is in one place only, so the copy gets copies of the devices.
                var refs = e.Descendants().Where(r => r.Name.LocalName == "DeviceInstanceRef").ToList();
                var devices = refs.Select(r => (Place: r.Parent!, Device: to.Model.Find((string?)r.Attribute("RefId")) as Device)).ToList();
                refs.ForEach(r => r.Remove());
                var copy = to.Append<T>(e);
                foreach (var (place, d) in devices)
                    if (d != null && to.Model.Wrap(place) is { } h) d.Installation.AllDevices.CopyInto(d, h, strategy ?? GroupAddressStrategy.DontCopy());
                return copy;
            }).ToList()).ToList();
        });
    }

    public sealed partial class DeviceCollection
    {
        internal void CopyInto(Device d, DomObject holder, GroupAddressStrategy strategy) => Copies([d], s => s.Segment, holder, 1, strategy, AddressAllocations.FirstFree, 0);
    }

    public sealed partial class BuildingPartCollection
    {
        public IEnumerable<BuildingPart> Add(BuildingPartType buildingPartType) => Add("", buildingPartType);
        public IEnumerable<BuildingPart> Add(string name, BuildingPartType buildingPartType) => Add(name, 1, buildingPartType);
        public IEnumerable<BuildingPart> Add(string name, ushort count, BuildingPartType buildingPartType) => Add(name, count, null, buildingPartType);
        public IEnumerable<BuildingPart> Add(string name, ushort count, SpaceUsage? spaceUsage, BuildingPartType buildingPartType = BuildingPartType.Room) => Edit("BuildingPartCollection.Add", () =>
            Enumerable.Range(0, count).Select(_ => Append<BuildingPart>(Model.New(Model.File.SchemaVersion >= 20 || InstallationXml.Elements().Any(e => e.Name.LocalName == "Locations") ? "Space" : "BuildingPart", "BP", InstallationXml,
                new XAttribute("Type", buildingPartType), spaceUsage is null ? null : new XAttribute("Usage", spaceUsage.Id), new XAttribute("Name", Unique(string.IsNullOrEmpty(name) ? "New " + buildingPartType switch
                {
                    BuildingPartType.BuildingPart => "building part",
                    BuildingPartType.DistributionBoard => "cabinet",
                    var t => t.ToString().ToLowerInvariant(),
                } : name, count > 1))))).ToList());
        public IEnumerable<BuildingPart> Copy(IEnumerable<BuildingPart> sourceBuildingParts, ushort copyCount) => Copy(sourceBuildingParts, copyCount, GroupAddressStrategy.DontCopy());
        public IEnumerable<BuildingPart> Copy(IEnumerable<BuildingPart> sourceBuildingParts, ushort copyCount, GroupAddressStrategy groupAddressStrategy) => Holder.Copy(this, sourceBuildingParts, copyCount, groupAddressStrategy);
    }

    public sealed partial class BuildingFunction
    {
        public FunctionTypes? Type => Enum.TryParse<FunctionTypes>(Read("Type"), out var t) ? t : null;
        public IEnumerable<GroupAddressRef> Link(IEnumerable<GroupAddress> groupAddresses) => Edit("BuildingFunction.Link", () => groupAddresses.ToList().Select(g =>
            GroupAddressRefs.Append<GroupAddressRef>(Model.New("GroupAddressRef", "GF", InstallationXml, new XAttribute("RefId", g.Id), new XAttribute("Name", "")))).ToList());
        public void Unlink(IEnumerable<GroupAddressRef> groupAddressRefs) => Edit("BuildingFunction.Unlink", () => Model.Remove(groupAddressRefs.Select(r => r.Xml).ToList()));
    }

    public sealed partial class GroupAddressRef
    {
        public int MaxNameLength => 255;
        public int MaxRoleLength => 255;
    }

    public sealed partial class BuildingFunctionCollection
    {
        public IEnumerable<BuildingFunction> Add(IEnumerable<string> names, ushort count = 1) => Edit("BuildingFunctionCollection.Add", () =>
            Enumerable.Range(0, count).SelectMany(_ => names.Select(n => Append<BuildingFunction>(Model.New("Function", "F", InstallationXml, new XAttribute("Type", "FT-0"), new XAttribute("Name", n))))).ToList());
        public IEnumerable<BuildingFunction> Copy(IEnumerable<BuildingFunction> sourceBuildingFunction, ushort copyCount, GroupAddressStrategy? strategy = null) => Holder.Copy(this, sourceBuildingFunction, copyCount, strategy);
    }

    public sealed partial class Trade
    {
        public Installation Installation => ParentInstallation;
        public RefDeviceCollection Devices => Make<RefDeviceCollection>("All", () => Holder.Devices(this));
        public void Link(Device device) => Link([device]);
        public void Link(IEnumerable<Device> devices) => Holder.Link(this, devices);
        public void Unlink(Device device) => Unlink([device]);
        public void Unlink(IEnumerable<Device> devices) => Holder.Unlink(this, devices);
        public void Move(Trade sourceTrade) => Move([sourceTrade]);
        public void Move(IEnumerable<Trade> sourceTrades) => Holder.Move(this, sourceTrades);
    }

    public sealed partial class TradeCollection
    {
        public IEnumerable<Trade> Add() => Add("");
        public IEnumerable<Trade> Add(string name) => Add(name, 1);
        public IEnumerable<Trade> Add(string name, ushort count) => Edit("TradeCollection.Add", () =>
            Enumerable.Range(0, count).Select(_ => Append<Trade>(Model.New("Trade", "T", InstallationXml, new XAttribute("Name", Unique(string.IsNullOrEmpty(name) ? "New trade" : name, count > 1))))).ToList());
        public IEnumerable<Trade> Copy(IEnumerable<Trade> sourceTrades, ushort copyCount) => Copy(sourceTrades, copyCount, GroupAddressStrategy.DontCopy());
        public IEnumerable<Trade> Copy(IEnumerable<Trade> sourceTrades, ushort copyCount, GroupAddressStrategy groupAddressStrategy) => Holder.Copy(this, sourceTrades, copyCount, groupAddressStrategy);
    }

    public sealed partial class ProjectHistoryCollection
    {
        public ProjectHistory Add(string text) => Edit("ProjectHistoryCollection.Add", () => Append<ProjectHistory>(new XElement(Model.Ns + "HistoryEntry",
            new XAttribute("Date", XmlValue.Format(DateTime.UtcNow)!), new XAttribute("User", Environment.UserName), new XAttribute("Text", text))));
    }

    public sealed partial class ProjectTrace
    {
        public string Detail => Xml.Value;
    }

    public sealed partial class ProjectTraceCollection
    {
        public ProjectTrace Add(string description, string details) => Edit("ProjectTraceCollection.Add", () => Append<ProjectTrace>(new XElement(Model.Ns + "ProjectTrace",
            new XAttribute("Date", XmlValue.Format(DateTime.UtcNow)!), new XAttribute("UserName", Environment.UserName), new XAttribute("Comment", description), details)));
    }

    public sealed partial class ToDoItemCollection
    {
        public ToDoItem Add(string description, string objectPath, ToDoItemStatus status) => Edit("ToDoItemCollection.Add", () => Append<ToDoItem>(new XElement(Model.Ns + "ToDoItem",
            new XAttribute("Description", description), new XAttribute("ObjectPath", objectPath ?? ""), new XAttribute("Status", status))));
    }

    public sealed partial class AddinData
    {
        public byte[] Data
        {
            get => Convert.FromBase64String(Xml.Value);
            // Meant so by the SDK: undoing does not bring back older data of an app.
            set => Model.File.History.Quietly(() => Xml.Value = Convert.ToBase64String(value));
        }
    }

    public sealed partial class AddinDataCollection
    {
        public AddinData Add(string name, byte[] data) => string.IsNullOrEmpty(name) ? throw new MissingRequiredValueException { Text = "A name is required." }
            : name.Length > 50 ? throw new ValueOutOfRangeException { Text = "The name must not exceed 50 characters." }
            : !name.All(c => char.IsAsciiLetterOrDigit(c) || "-_.".Contains(c)) ? throw new ArgumentException("The name may only contain the letters A to Z, digits and - _ .", nameof(name))
            : Edit("AddinDataCollection.Add", () => Append<AddinData>(new XElement(Model.Ns + "AddinData", new XAttribute("AddinId", Model.CurrentApp), new XAttribute("Name", name), Convert.ToBase64String(data))));
    }

    public sealed partial class UserFile
    {
        internal override string? Key(string name) => name == "name" ? Filename : base.Key(name);
        private string Path => $"{Model.File.Id}/UserFiles/{Filename}";
        public ulong DataLength => (ulong)(Model.File.Archive.Read(Path)?.LongLength ?? 0);
    }

    public sealed partial class UserFileCollection
    {
        public UserFile Add(string filename) => Add(filename, "");
        public UserFile Add(string filename, string comment) => Edit("UserFileCollection.Add", () =>
        {
            var name = System.IO.Path.GetFileName(filename);
            Model.File.Archive.Write($"{Model.File.Id}/UserFiles/{name}", File.ReadAllBytes(filename));
            return Append<UserFile>(new XElement(Model.Ns + "UserFile", new XAttribute("Filename", name), new XAttribute("Comment", comment ?? "")));
        });
    }

    public sealed partial class Tag
    {
        public bool Equals(IProjectTag? other) => other != null && other.Label == Label && other.Color == Color;
        public override bool Equals(object? obj) => obj is IProjectTag t && Equals(t);
        public override int GetHashCode() => HashCode.Combine(Label, Color);
    }

    public sealed partial class TagCollection
    {
        public Tag Add(string label, System.Drawing.Color color) => Edit("TagCollection.Add", () => Append<Tag>(new XElement(Model.Ns + "Tag", new XAttribute("Text", label), new XAttribute("Color", $"#{color.R:X2}{color.G:X2}{color.B:X2}"))));
    }
}

namespace Knx.Ets.Sdk.UndoRedo
{
    public sealed partial class UndoManager
    {
        internal History History { get; init; } = null!;
        private Marker Wrap(HistoryStep s) => new() { History = History, Step = s };

        // The newest one is the first.
        public IEnumerable<IUndoMarker> UndoMarkers => History.Undoable.Reverse().Select(Wrap).ToList();
        public IEnumerable<IRedoMarker> RedoMarkers => History.Redoable.Reverse().Select(Wrap).ToList();
        public Marker OpenMarker(string description) => Wrap(History.Begin(description));
        /// <summary>For a script, which need not change anything. Where nothing may be changed its first change is refused.</summary>
        internal Marker OpenScript(string description) => Wrap(History.Begin(description, asksLater: true));
        /// <summary>For what is taken back at its end in any case.</summary>
        internal Marker OpenTrial(string description) => Wrap(History.Begin(description, true));
        public void Undo() { Marker.NothingOpen(History.Current, null); History.Undo(); }
        public void Redo() { Marker.NothingOpen(History.Current, null); History.Redo(); }
        public void UndoTo(IUndoMarker marker) { Marker.NothingOpen(History.Current, null); History.UndoTo(Marker.Known(marker, History.Undoable)); }
        public void RedoTo(IRedoMarker marker) { Marker.NothingOpen(History.Current, null); History.RedoTo(Marker.Known(marker, History.Redoable)); }
        /// <summary>An operation of the app, done already, that goes back and forth with the changes of the project.</summary>
        public void Add(UndoableOperation operation) => History.Add(operation.Description, operation.Undo, operation.Redo);
        public void Dispose() { }
    }

    public sealed partial class Marker
    {
        internal History History { get; init; } = null!;
        internal HistoryStep Step { get; init; } = null!;

        private static UndoRedoMarkerException Error(UndoRedoMarkerException.Reason reason, string text) => new() { Text = text, ErrorReason = reason };
        internal static void NothingOpen(HistoryStep? current, HistoryStep? own)
        {
            if (current != own) throw Error(UndoRedoMarkerException.Reason.DescendantMarkerPending, "A marker is still open.");
        }
        internal static HistoryStep Known(object marker, IReadOnlyList<HistoryStep> steps) => marker is Marker m && steps.Contains(m.Step) ? m.Step : throw Error(UndoRedoMarkerException.Reason.UnknownMarker, "The marker is not in the list.");
        private void Check()
        {
            if (!History.IsOpen(Step)) throw Error(UndoRedoMarkerException.Reason.MarkerClosed, "The marker is already committed or discarded.");
            NothingOpen(History.Current, Step);
        }

        public string Description => Step.Description;
        public DateTime Timestamp => Step.Time;
        public Marker Open(string description) { Check(); return new() { History = History, Step = History.Begin(description) }; }
        public void Commit() { Check(); History.Commit(Step); }
        public void Discard() { Check(); History.Discard(Step); }
        /// <summary>What was not committed is taken back.</summary>
        public void Dispose() { if (History.IsOpen(Step)) History.Discard(Step); }

        // Inside of an open marker there is nothing to go back to yet: its steps are parts of it.
        public void Undo() => Check();
        public void Redo() => Check();
        public void UndoTo(IUndoMarker marker) { Check(); Known(marker, []); }
        public void RedoTo(IRedoMarker marker) { Check(); Known(marker, []); }
        public override bool Equals(object? obj) => obj is Marker m && m.Step == Step;
        public override int GetHashCode() => Step.GetHashCode();
    }
}

namespace Knx.Ets.Sdk
{
    public sealed partial class Root
    {
        public IReconstructionSupport ReconstructionSupport => field ??= new Reconstructor();
    }
}

namespace Knx.Ets.Sdk.Reconstruction
{
    using Knx.Ets.Sdk.Product;
    using Knx.Ets.Sdk.Project;

    public partial class ReconstructionException
    {
        public ReconstructionException(ReconstructionExceptionReason reason) => Reason = reason;
        public ReconstructionException(ReconstructionExceptionReason reason, string message) : base(message) => Reason = reason;
        public ReconstructionException(ReconstructionExceptionReason reason, string message, Exception innerException) : base(message, innerException) => Reason = reason;
        public ReconstructionExceptionReason Reason { get; }
#pragma warning disable SYSLIB0051 // It is part of the SDK.
        public override void GetObjectData(SerializationInfo info, StreamingContext impl)
        {
            base.GetObjectData(info, impl);
            info.AddValue("Reason", (int)Reason);
        }
#pragma warning restore SYSLIB0051
    }

    // The project supplies the image. Reconstruction plug-ins are unavailable.
    internal sealed class Reconstructor : IReconstructionSupport
    {
        private static ReconstructionException NoPlugin(ApplicationProgram? program) =>
            new(ReconstructionExceptionReason.PluginDoesNotSupportReconstruction, $"No reconstruction plug-in available for {program?.Name ?? "this application program"}.");

        public ImageSegments ConstructDeviceImage(Device device, MaskVersion targetDeviceDescriptor, IAdditionalDeviceProperties additionalProperties, DeviceAccessType deviceAccessType, IReconstructionImpl impl)
        {
            ArgumentNullException.ThrowIfNull(device);
            DeviceImage image;
            try { image = new DeviceImage(device.Model.File, device.Xml); }
            catch (DownloadException e) { throw new ReconstructionException(ReconstructionExceptionReason.Generic, e.Message, e); }
            if (image.Model is not ("SystemB" or "BimM112" or "Bcu1" or "Bcu2")) throw new ReconstructionException(ReconstructionExceptionReason.Generic, $"Reconstruction of devices with mask version {image.Mask:X4} is not supported yet.");
            var all = new ImageSegments();
            static ImageSegment Relative(ushort at, byte[] data, byte[]? mask = null) => new(new() { AddressSpace = ResourceAddressSpace.RelativeMemory, InterfaceObjectRef = at }, data, mask!);
            if (image.Model == "SystemB")
                for (ushort i = 1; i <= 3; i++)
                {
                    var table = image.Table(i);
                    // Newer devices have four bytes for each end of a link.
                    if (i == 2 && additionalProperties?.BigAssociationTableFormat == true) table = [.. table[..2], .. table[2..].Chunk(2).SelectMany(w => (byte[])[0, 0, .. w])];
                    all.Add(Relative(i, table));
                }
            foreach (var p in image.Parts.Where(p => !p.IsEmpty))
            {
                byte[] mask = [.. p.Known.Select(k => k ? byte.MaxValue : (byte)0)];
                all.Add(p.IsRelative ? Relative(p.Machine, [.. p.Data], mask) : new(new() { AddressSpace = ResourceAddressSpace.StandardMemory, StartAddressOrOffset = p.Address }, [.. p.Data], mask));
            }
            return all;
        }

        public ImageSegments ReadDeviceImageByPlugin(ApplicationProgram applicationProgram, MaskVersion targetDeviceDescriptor, IAdditionalDeviceProperties additionalProperties, DeviceAccessType deviceAccessType,
            DeviceManagement deviceManagement, IReconstructionImpl impl) => throw NoPlugin(applicationProgram);

        public void ReconstructDeviceByPlugin(Device device, MaskVersion targetDeviceDescriptor, IAdditionalDeviceProperties additionalProperties, DeviceAccessType deviceAccessType, ImageSegments imageRead,
            ReconstructDeviceOperation operation, IReconstructionImpl impl) => throw NoPlugin(device?.Hardware2Program?.ApplicationProgram);
    }
}

#pragma warning restore

namespace Knx.Ets.Sdk
{
    using Knx.Ets.Sdk.Product;
    using Knx.Ets.Sdk.Project;

    public sealed partial class Root
    {
        public KnxMasterData KnxMasterData => Model.Wrap<KnxMasterData>(Model.File.Master);
        public ProjectCollection Projects => Make<ProjectCollection>("All", () => [Model.Project]);
        public ManufacturerCollection Manufacturers => Make<ManufacturerCollection>("All", () => Model.File.ManufacturerIds.Select(Model.Find).OfType<Manufacturer>().OrderBy(m => m.KnxManufacturerId));
        public CultureInfo PresentationLanguage => Model.Language;
        public CultureInfo ProductLanguage => Model.Language;
        public uint LicenseDeviceLimit => uint.MaxValue;
        public IXmlNamespaceResolver NamespaceResolver
        {
            get
            {
                var m = new XmlNamespaceManager(new NameTable());
                m.AddNamespace("knx", Model.Ns.NamespaceName);
                return m;
            }
        }

        public bool ExportProject(FileInfo file, bool includeCatalog = true) => ExportProject(file.FullName, includeCatalog);
        public bool ExportProject(string filename, bool includeCatalog = true)
        {
            Model.File.Archive.Save(filename, false);
            return true;
        }

        /// <summary>That is for devices of KNX IoT, which are not loaded here yet.</summary>
        public bool StartFirmwareUpdate(Device device, string updatePackage) => throw Offline.Bus();

        public bool NavigateToArea(Area area) => Navigate(area);
        public bool NavigateToLine(Line line) => Navigate(line);
        public bool NavigateToSegment(Segment segment) => Navigate(segment);
        public bool NavigateToDevice(Device device) => Navigate(device);
        public bool NavigateToParameterDialog(Device device) => Navigate(device);
        public bool NavigateToAdditionalAddress(AdditionalDeviceAddressInfo additionalAddress) => Navigate(additionalAddress);
        public bool NavigateToComObjectInstanceRef(ComObjectInstanceRef comObjectInstanceRef) => Navigate(comObjectInstanceRef);
        public bool NavigateToGroupAddress(GroupAddress groupAddress) => Navigate(groupAddress);
        public bool NavigateToGroupRange(GroupRange groupRange) => Navigate(groupRange);
        public bool NavigateToBuildingPart(BuildingPart buildingPart) => Navigate(buildingPart);
        public bool NavigateToBuildingFunction(BuildingFunction buildingFunction) => Navigate(buildingFunction);
        public bool NavigateToTrade(Trade trade) => Navigate(trade);
        private static bool Navigate(DomObject to) => false;
    }

    public partial class KnxMulticastAddress
    {
        public static IPAddress DefaultMulticastAddress { get; } = IPAddress.Parse("224.0.23.12");
        public static IPAddress MinValue => DefaultMulticastAddress;
        public static IPAddress MaxValue { get; } = IPAddress.Parse("239.255.255.255");
        public IPAddress MulticastAddress { get; } = DefaultMulticastAddress;
        public KnxMulticastAddress() { }
        public KnxMulticastAddress(string multicastAddressString) : this(IPAddress.Parse(multicastAddressString)) { }
        public KnxMulticastAddress(IPAddress multicastAddress)
        {
            static uint Number(IPAddress a) => BitConverter.ToUInt32([.. a.GetAddressBytes().Reverse()]);
            if (multicastAddress.GetAddressBytes().Length != 4 || Number(multicastAddress) < Number(MinValue) || Number(multicastAddress) > Number(MaxValue))
                throw new ArgumentOutOfRangeException(nameof(multicastAddress), $"The address must be between {MinValue} and {MaxValue}.");
            MulticastAddress = multicastAddress;
        }
        public override string ToString() => MulticastAddress.ToString();
        public override bool Equals(object? obj) => obj is KnxMulticastAddress a && a.MulticastAddress.Equals(MulticastAddress);
        public override int GetHashCode() => MulticastAddress.GetHashCode();
    }

    /// <summary>Writes into the log of the program; nothing is kept unless somebody listens.</summary>
    public partial class Logger
    {
        internal static event Action<string, string, string, Exception?>? Written;
        private readonly string _name;
        public Logger(string name) => _name = name;
        public Logger(Type type) : this(type.FullName ?? type.Name) { }

        private void Write(string level, object? message, Exception? e = null) => Written?.Invoke(_name, level, message?.ToString() ?? "", e);
        private void Write(string level, IFormatProvider? provider, string format, object?[]? args)
        {
            if (Written == null) return;
            string text;
            // A mistake in the text of a message is no reason to stop an app.
            try { text = args is { Length: > 0 } ? string.Format(provider, format, args) : format; } catch (FormatException) { text = format; }
            Write(level, text);
        }

        public bool IsDebugEnabled => Written != null;
        public bool IsInfoEnabled => Written != null;
        public bool IsWarnEnabled => Written != null;
        public bool IsErrorEnabled => Written != null;
        public bool IsFatalEnabled => Written != null;
        public void Debug(object message) => Write("DEBUG", message);
        public void Debug(object message, Exception exception) => Write("DEBUG", message, exception);
        public void DebugFormat(string format, params object[] args) => Write("DEBUG", CultureInfo.CurrentCulture, format, args);
        public void DebugFormat(IFormatProvider provider, string format, params object[] args) => Write("DEBUG", provider, format, args);
        public void Info(object message) => Write("INFO", message);
        public void Info(object message, Exception exception) => Write("INFO", message, exception);
        public void InfoFormat(string format, params object[] args) => Write("INFO", CultureInfo.CurrentCulture, format, args);
        public void InfoFormat(IFormatProvider provider, string format, params object[] args) => Write("INFO", provider, format, args);
        public void Warn(object message) => Write("WARN", message);
        public void Warn(object message, Exception exception) => Write("WARN", message, exception);
        public void WarnFormat(string format, params object[] args) => Write("WARN", CultureInfo.CurrentCulture, format, args);
        public void WarnFormat(IFormatProvider provider, string format, params object[] args) => Write("WARN", provider, format, args);
        public void Error(object message) => Write("ERROR", message);
        public void Error(object message, Exception exception) => Write("ERROR", message, exception);
        public void ErrorFormat(string format, params object[] args) => Write("ERROR", CultureInfo.CurrentCulture, format, args);
        public void ErrorFormat(IFormatProvider provider, string format, params object[] args) => Write("ERROR", provider, format, args);
        public void Fatal(object message) => Write("FATAL", message);
        public void Fatal(object message, Exception exception) => Write("FATAL", message, exception);
        public void FatalFormat(string format, params object[] args) => Write("FATAL", CultureInfo.CurrentCulture, format, args);
        public void FatalFormat(IFormatProvider provider, string format, params object[] args) => Write("FATAL", provider, format, args);
    }
}

namespace Knx.Ets.Sdk.UnifiedCatalog
{
    using Knx.Ets.Sdk.Product;

    public partial class UnifiedManufacturer
    {
        internal Manufacturer Of { get; init; } = null!;
        public string Name => Of.Name;
        public ushort KnxManufacturerId => (ushort)Of.KnxManufacturerId;
        public ushort? CompatibilityGroup => Of.Get<ushort?>("CompatibilityGroup");
        public Root Root => Of.Root;
        public IEnumerable<UnifiedCatalogItem> AllCatalogItems => Of.AllCatalogItems.Select(c => new UnifiedCatalogItem { Of = c, ParentManufacturer = this }).ToList();
        public override bool Equals(object? obj) => obj is UnifiedManufacturer m && m.Of == Of;
        public override int GetHashCode() => Of.GetHashCode();
    }

    public partial class UnifiedCatalogItem
    {
        internal CatalogItem Of { get; init; } = null!;
        public UnifiedManufacturer ParentManufacturer { get; internal init; } = null!;
        private global::Knx.Ets.Sdk.Product.Product? Product => Of.Product;
        private Hardware? Hardware => Product?.Parent;
        private ApplicationProgram? Program => Of.Hardware2Program?.ApplicationProgram;
        public string Id => Of.Id;
        public string Name => Of.Name;
        public int Number => int.TryParse(Of.Read("Number"), out var n) ? n : 0;
        public string Description => Of.VisibleDescription;
        public string Path => string.Join(" > ", Of.Xml.Ancestors().Where(e => e.Name.LocalName == "CatalogSection").Reverse().Select(e => (string?)e.Attribute("Name")));
        public string ProductName => Product?.Text ?? "";
        public string OrderNumber => Product?.OrderNumber ?? "";
        public bool IsRailMounted => Product?.IsRailMounted == true;
        public float? WidthInMillimeter => Product?.Get<float?>("WidthInMillimeter");
        public float? BusCurrent => Hardware?.Get<float?>("BusCurrent");
        public bool IsCoupler => Hardware?.IsCoupler == true;
        public ushort NonRegRelevantDataVersion => Of.NonRegRelevantDataVersion;
        public IEnumerable<MediumType> MediumTypes => Of.MediumTypes.Select(m => ParentManufacturer.Root.Model.Find(m.Id)).OfType<MediumType>().ToList();
        public string ApplicationProgramName => Program?.Name ?? "";
        public ushort? ApplicationProgramNumber => Program?.ApplicationNumber;
        public byte? ApplicationProgramVersion => Program?.ApplicationVersion;
        public ushort? Fingerprint => ushort.TryParse(Program?.Fingerprint, NumberStyles.HexNumber, CultureInfo.InvariantCulture, out var f) ? f : null;
        public bool IsSecureEnabled => Program?.IsSecureEnabled == true;
        public bool RequiresExternalSoftware => Program?.RequiresExternalSoftware == true;
        public bool IsAvailableLocally => true;
        public bool Broken => Program is null;
        public bool ReImportRequired => false;
        private string Attribute(string name) => Product?.ProductAttributes[name]?.Value ?? "";
        public string Color => Attribute("Color");
        public string Series => Attribute("Series");
        public override bool Equals(object? obj) => obj is UnifiedCatalogItem c && c.Id == Id;
        public override int GetHashCode() => Id.GetHashCode(StringComparison.Ordinal);
    }
}

namespace Knx.Ets.Sdk.Project
{
    using Knx.Ets.Sdk.Product;

    public sealed partial class ModuleArgument
    {
        // The instance carries the value. The module definition supplies the name, type and allocation.
        internal override DomObject? Defaults => Read("RefId") is { } id && Up<Device>() is { } device
            ? Model.Find(device.FullId(id)) : null;
        public ModuleArgumentType Type => Get("Type", ModuleArgumentType.Numeric);
        public object Value => Type == ModuleArgumentType.Numeric ? Get<long>("Value") : Get<string>("Value");
    }

    public sealed partial class Device
    {
        public IoTOscoreInformation? IoTOscoreInformation => null;
    }

    public sealed partial class GroupAddress
    {
        public IoTOscoreInformation? IoTOscoreInformation => null;
    }
}

// Areas, lines, segments and the devices on them.

namespace Knx.Ets.Sdk.Project
{
    using Knx.Ets.Sdk.Product;

    public sealed partial class Area
    {
        internal override IEnumerable<string> Dependents(string attribute) => Addresses.Below(this, attribute);
        internal override void Touched(string attribute) { if (attribute == "Address") Addresses.Renumbered(Xml, Model); }
        public override string ToString() => $"{Address} {Name}".Trim();
        public RefDeviceCollection AllDevicesInArea => Make<RefDeviceCollection>("All", () => XmlNames.Select(Xml, "/DeviceInstance").Select(Model.Wrap<Device>));
        public void Move(Line sourceLine, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Move([sourceLine], addressAllocations, startAddressOrOffset);
        public void Move(IEnumerable<Line> sourceLines, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Edit("Area.Move", () =>
        {
            foreach (var l in sourceLines.ToList())
            {
                var (address, isOther) = (Lines.Next(addressAllocations, startAddressOrOffset, l.Address), l.Area != this);
                isOther |= address != l.Address;
                l.Xml.Remove();
                Xml.Add(l.Xml);
                // Not before: the history does not see what happens to an element that is nowhere.
                l.Xml.SetAttributeValue("Address", address);
                if (isOther) Addresses.Renumbered(l.Xml, Model);
            }
        });
    }

    internal static class Addresses
    {
        /// <summary>The devices in an area, a line or a segment have another address now than the one that was loaded.</summary>
        public static void Renumbered(XElement around, Model model)
        {
            foreach (var d in XmlNames.Select(around, "/DeviceInstance").ToList()) model.Wrap<Device>(d).Touched("Address");
        }

        /// <summary>The address of an area or a line is a part of those of all devices in it.</summary>
        public static IEnumerable<string> Below(DomObject of, string attribute)
        {
            if (attribute != "Address") return [];
            foreach (var d in Model.Below<Device>(of.Xml)) foreach (var p in new[] { "IndividualAddress", "IndividualAddressString" }) d.Raise(p);
            foreach (var l in Model.Below<Line>(of.Xml)) l.Raise("AddressString");
            return ["AddressString"];
        }

        /// <summary>Repeats the sources and gives each copy an address.</summary>
        public static List<T> Copies<T>(DomCollectionBase to, IEnumerable<T> sources, int count, AddressAllocations how, int start, GroupAddressStrategy? strategy, Func<T, int?> addressOf, Func<AddressAllocations, int, int?, int> next) where T : DomObject =>
            to.Edit(typeof(T).Name + ".Copy", () =>
            {
                var all = sources.ToList();
                var result = new List<T>();
                for (var i = 1; i <= count; i++)
                {
                    var made = new Dictionary<string, GroupAddress>();
                    foreach (var s in all)
                    {
                        var copy = to.Model.Copy(s.Xml, to.InstallationXml);
                        copy.SetAttributeValue("Address", next(how, how == AddressAllocations.WithOffset ? start * i : start, addressOf(s)));
                        result.Add(to.Append<T>(copy));
                        strategy?.Apply(to.Model, copy, made);
                    }
                }
                return result;
            });
    }

    public sealed partial class AreaCollection
    {
        public static ushort MaximumAreas => 16;
        private int Next(AddressAllocations how, int start, int? source = null) => Free.Next([.. this.Of<Area>().Select(a => (int)a.Address)], how == AddressAllocations.FirstFree ? 1 : 0, MaximumAreas - 1, how, start, source);

        public IEnumerable<Area> Add() => Add("");
        public IEnumerable<Area> Add(string name) => Add(name, 1);
        public IEnumerable<Area> Add(string name, ushort count) => Add(name, count, AddressAllocations.FirstFree);
        public IEnumerable<Area> Add(string name, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Edit("AreaCollection.Add", () =>
            Enumerable.Range(0, count).Select(_ => Append<Area>(Model.New("Area", "A", InstallationXml,
                new XAttribute("Address", Next(addressAllocations, startAddressOrOffset)), new XAttribute("Name", Unique(string.IsNullOrEmpty(name) ? "New area" : name, count > 1))))).ToList());

        public IEnumerable<Area> Copy(IEnumerable<Area> sourceAreas, ushort copyCount) => Copy(sourceAreas, copyCount, AddressAllocations.FirstFree);
        public IEnumerable<Area> Copy(IEnumerable<Area> sourceAreas, ushort copyCount, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Copy(sourceAreas, copyCount, GroupAddressStrategy.DontCopy(), addressAllocations, startAddressOrOffset);
        public IEnumerable<Area> Copy(IEnumerable<Area> sourceAreas, ushort copyCount, GroupAddressStrategy groupAddressStrategy, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) =>
            Addresses.Copies(this, sourceAreas, copyCount, addressAllocations, startAddressOrOffset, groupAddressStrategy, a => a.Address, Next);
    }

    public sealed partial class Line
    {
        private AdditionalGroupAddressCollection? _additional;
        public AdditionalGroupAddressCollection AdditionalGroupAddresses => _additional ??= Model.Create<AdditionalGroupAddressCollection>(Xml, this);

        internal override IEnumerable<string> Dependents(string attribute) => Addresses.Below(this, attribute);
        internal override void Touched(string attribute) { if (attribute == "Address") Addresses.Renumbered(Xml, Model); }
        public override string ToString() => $"{AddressString} {Name}".Trim();
        public Area Area => Parent;
        public string AddressString => $"{Parent?.Address}.{Address}";
        /// <summary>The segments; a line of an older file is its own only segment.</summary>
        public SegmentCollection Segments => Make<SegmentCollection>("Segments", () =>
            XmlNames.Select(Xml, "Segment").Any() ? XmlNames.Select(Xml, "Segment").Select(Model.Wrap<Segment>) : [Model.Wrap<Segment>(Xml)]);
        internal Segment MainSegment => Segments.At<Segment>(0);
        public RefDeviceCollection AllDevicesInLine => Make<RefDeviceCollection>("All", () => XmlNames.Select(Xml, "/DeviceInstance").Select(Model.Wrap<Device>));
        public RefDeviceCollection Devices => Make<RefDeviceCollection>("Main", () => MainSegment.Devices.List);
        public MediumType MediumType => MainSegment.MediumType;
        public ulong DomainAddress { get => MainSegment.DomainAddress; set => MainSegment.DomainAddress = value; }
        public KnxMulticastAddress RoutingMulticastAddress
        {
            get => Read("IPRoutingMulticastAddress") is { Length: > 0 } a ? new KnxMulticastAddress(a) : new KnxMulticastAddress();
            set => Set("IPRoutingMulticastAddress", value?.MulticastAddress?.ToString());
        }
        public void ChangeMediumType(MediumType newMediumType) => MainSegment.ChangeMediumType(newMediumType);
        public void Link(IEnumerable<Device> devices) => MainSegment.Link(devices);
        public void Link(IEnumerable<Device> devices, AddressAllocations addressAllocationsFallback, ushort startAddressOrOffset = 0) => MainSegment.Link(devices, addressAllocationsFallback, startAddressOrOffset);
        public void Move(IEnumerable<Segment> sourceSegments) => Edit("Line.Move", () =>
        {
            foreach (var s in sourceSegments.ToList())
            {
                if (s.Xml.Name.LocalName != "Segment") throw new InvalidOperationException("The only segment of a line cannot be moved.");
                var (number, isOther) = (XmlNames.Select(Xml, "Segment").Select(e => (int?)e.Attribute("Number") ?? 0).DefaultIfEmpty(-1).Max() + 1, s.Parent != this);
                s.Xml.Remove();
                Xml.Add(s.Xml);
                s.Xml.SetAttributeValue("Number", number);
                if (isOther) Addresses.Renumbered(s.Xml, Model);
            }
        });
    }

    public sealed partial class LineCollection
    {
        public static ushort MaximumLines => 16;
        public ushort MaximumAllowedLines => MaximumLines;
        internal int Next(AddressAllocations how, int start, int? source = null) => Free.Next([.. this.Of<Line>().Select(a => (int)a.Address)], how == AddressAllocations.FirstFree && Count > 0 ? 1 : 0, MaximumLines - 1, how, start, source);

        public IEnumerable<Line> Add(MediumType? mediumType = null) => Add("", mediumType);
        public IEnumerable<Line> Add(string name, MediumType? mediumType = null) => Add(name, 1, mediumType);
        public IEnumerable<Line> Add(string name, ushort count, MediumType? mediumType = null) => Add(name, count, AddressAllocations.FirstFree, 0, mediumType);
        public IEnumerable<Line> Add(string name, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0, MediumType? mediumType = null) => Edit("LineCollection.Add", () =>
            Enumerable.Range(0, count).Select(_ =>
            {
                var e = Model.New("Line", "L", InstallationXml, new XAttribute("Address", Next(addressAllocations, startAddressOrOffset)), new XAttribute("Name", Unique(string.IsNullOrEmpty(name) ? "New line" : name, count > 1)));
                var medium = new XAttribute("MediumTypeRefId", mediumType?.Id ?? "MT-0");
                if (Model.File.SchemaVersion >= 21) e.Add(Model.New("Segment", "S", InstallationXml, new XAttribute("Number", 0), medium)); else e.Add(medium);
                return Append<Line>(e);
            }).ToList());

        public IEnumerable<Line> Copy(IEnumerable<Line> sourceLines, ushort copyCount) => Copy(sourceLines, copyCount, AddressAllocations.FirstFree);
        public IEnumerable<Line> Copy(IEnumerable<Line> sourceLines, ushort copyCount, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Copy(sourceLines, copyCount, GroupAddressStrategy.DontCopy(), addressAllocations, startAddressOrOffset);
        public IEnumerable<Line> Copy(IEnumerable<Line> sourceLines, ushort copyCount, GroupAddressStrategy groupAddressStrategy, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) =>
            Addresses.Copies(this, sourceLines, copyCount, addressAllocations, startAddressOrOffset, groupAddressStrategy, l => l.Address, Next);
    }

    public sealed partial class Segment
    {
        public override string ToString() => $"{Parent?.AddressString}:{Number} {Name}".Trim();
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        public int Number => Get<int>("Number");
        public MediumType MediumType => Ref<MediumType>("MediumTypeRefId");
        public ulong DomainAddress { get => Get<ulong>("DomainAddress"); set => Set("DomainAddress", value); }
        public RefDeviceCollection Devices => Make<RefDeviceCollection>("All", () => XmlNames.Select(Xml, "DeviceInstance").Select(Model.Wrap<Device>));
        public void ChangeMediumType(MediumType newMediumType) => SetRef("MediumTypeRefId", newMediumType);

        /// <summary>The addresses that the devices of the line and their tunnels have. Of a tunnel the file has only the last part.</summary>
        /// <param name="but">A tunnel that gets another address now.</param>
        private HashSet<int> Used(XElement? but = null) => [.. Parent.AllDevicesInLine.Of<Device>().SelectMany(d =>
            XmlNames.Select(d.Xml, "AdditionalAddresses/Address").Where(t => t != but).Select(t => (int?)t.Attribute("Address") & 0xFF).Append(d.Address)).OfType<int>()];

        // 0 is for the coupler of the line.
        internal int Next(AddressAllocations how, int start, int? source = null) => Free.Next(Used(), how == AddressAllocations.FirstFree ? 1 : 0, 255, how, start, source);

        /// <summary>
        /// Gives a tunnel of a device that is new in the line an address of its own: the one that it has where that is free,
        /// or else the first free one.
        /// </summary>
        /// <param name="far">How far the copy is from its source, when the copies are counted on from it.</param>
        internal void Renumber(XElement tunnel, int far)
        {
            if ((int?)tunnel.Attribute("Address") is not { } old) return;
            var (used, wanted) = (Used(tunnel), (old & 0xFF) + far);
            var now = wanted is > 0 and <= 255 && !used.Contains(wanted) ? wanted : Free.Next(used, 1, 255, AddressAllocations.FirstFree);
            if (now != old) tunnel.SetAttributeValue("Address", now);
        }

        public void Link(IEnumerable<Device> devices) => Link(devices, AddressAllocations.FirstFree);
        /// <summary>Brings devices here; they keep their addresses where these are free, and so do their tunnels.</summary>
        public void Link(IEnumerable<Device> devices, AddressAllocations addressAllocationsFallback, ushort startAddressOrOffset = 0) => Edit("Segment.Link", () =>
        {
            foreach (var d in devices.ToList())
            {
                // The tunnels of a router have addresses in the line too.
                var taken = Parent.AllDevicesInLine.Of<Device>().Any(o => o != d && (o.Address == d.Address || o.AdditionalAddresses.Any(a => (a & 0xFF) == d.Address)));
                d.Xml.Remove();
                Model.File.Place(Xml, d.Xml);
                // Not before: now its own tunnels are in the line, and it does not take the address of one of them.
                var address = d.Address is { } own && !taken ? own : Next(addressAllocationsFallback, startAddressOrOffset, d.Address);
                d.Xml.SetAttributeValue("Address", address);
                foreach (var t in XmlNames.Select(d.Xml, "AdditionalAddresses/Address").ToList()) Renumber(t, 0);
                d.Touched("Address");
            }
        });

        public IReadOnlyDictionary<byte, Device> GetFastAckSlots(GroupAddress groupAddress, RFRxCapabilities mode) =>
            Devices.Of<Device>().SelectMany(d => d.RfFastAckSlots.Of<RfFastAckSlot>().Where(s => s.GroupAddress == groupAddress).Select(s => (Slot: (byte)s.Slot, Device: d))).GroupBy(s => s.Slot).ToDictionary(g => g.Key, g => g.First().Device);
    }

    public sealed partial class SegmentCollection
    {
        public ushort MaximumAllowedSegments => 16;
        public IEnumerable<Segment> Add(IEnumerable<string> names, ushort count, ulong domainAddress = 0, MediumType? mediumType = null) => Edit("SegmentCollection.Add", () =>
        {
            if (Model.File.SchemaVersion < 21) throw new NotSupportedException("This project version has no segments.");
            return Enumerable.Range(0, count).SelectMany(_ => names.Select(n => Append<Segment>(Model.New("Segment", "S", InstallationXml, new XAttribute("Number", this.Of<Segment>().Max(s => s.Number) + 1), new XAttribute("Name", n),
                new XAttribute("MediumTypeRefId", mediumType?.Id ?? "MT-0"), domainAddress == 0 ? null : new XAttribute("DomainAddress", domainAddress))))).ToList();
        });

        public IEnumerable<Segment> Copy(IEnumerable<Segment> sourceSegments, ushort copyCount, GroupAddressStrategy groupAddressStrategy) => Edit("SegmentCollection.Copy", () =>
        {
            var all = sourceSegments.ToList();
            var result = new List<Segment>();
            for (var i = 0; i < copyCount; i++)
                foreach (var s in all)
                {
                    var to = Add([UniqueCopy(s.Name)], 1, s.DomainAddress, s.MediumType).First();
                    // A line has every address only once, also in its other segments.
                    if (s.Devices.Count > 0) AllDevices.Copy(s.Devices.Of<Device>().ToList(), to, 1, groupAddressStrategy ?? GroupAddressStrategy.DontCopy(), AddressAllocations.FirstFree);
                    result.Add(to);
                }
            return result;
        });
        private DeviceCollection AllDevices => Parent.Parent.Parent.AllDevices;
    }

    public sealed partial class Device
    {
        internal override IEnumerable<string> Dependents(string attribute) => attribute switch
        {
            "Address" => ["IndividualAddress", "IndividualAddressString"],
            "Hardware2ProgramRefId" => ["Hardware2Program"],
            "ProductRefId" => ["Product"],
            _ => [],
        };
        internal override string? Key(string name) => name == "individualAddress" ? XmlValue.Format(IndividualAddress) : base.Key(name);
        public override string ToString() => $"{IndividualAddressString} {(Name.Length > 0 ? Name : Product?.Text)}".Trim();

        public Installation Installation => Parent;
        public Line Line => Up<Line>();
        public Segment Segment => Up<Segment>() ?? Line?.MainSegment!;
        public ushort? IndividualAddress => Line is { } l && Address is { } a ? (ushort)(l.Parent.Address << 12 | l.Address << 8 | a) : null;
        public string IndividualAddressString => Line is not { } l ? "-.-.-" : $"{l.Parent.Address}.{l.Address}.{Address?.ToString() ?? "-"}";
        public BuildingPart Building => Model.HolderOf(Id).OfType<BuildingPart>().FirstOrDefault()!;
        public Trade Trade => Model.HolderOf(Id).OfType<Trade>().FirstOrDefault()!;
        public AdditionalDeviceAddressCollection AdditionalAddresses => _additional ??= Model.Create<AdditionalDeviceAddressCollection>(Xml, this);
        private AdditionalDeviceAddressCollection? _additional;
    }

    public sealed partial class AdditionalDeviceAddressCollection
    {
        private AdditionalDeviceAddressInfoCollection Infos => ((Device)Owner!).AdditionalAddressInfos;
        private List<ushort> All => [.. Infos.Of<AdditionalDeviceAddressInfo>().Select(i => (ushort)i.Address)];
        public void Add(ushort additionalAddress) => Add([additionalAddress]);
        public void Add(IEnumerable<ushort> additionalAddresses) => Infos.Add(additionalAddresses);
        public IEnumerator<ushort> GetEnumerator() => All.GetEnumerator();
        public int Count => Infos.Count;
        public ushort this[int index] => All[index];
    }

    public sealed partial class AdditionalDeviceAddressInfo
    {
        public byte Index => (byte)Xml.ElementsBeforeSelf().Count();
    }

    public sealed partial class AdditionalDeviceAddressInfoCollection
    {
        public void Add(IEnumerable<ushort> additionalAddresses) => Edit("AdditionalDeviceAddressInfoCollection.Add", () =>
        {
            foreach (var a in additionalAddresses) Append<AdditionalDeviceAddressInfo>(new XElement(Model.Ns + "Address", new XAttribute("Address", a)));
        });
    }

    public sealed partial class DeviceBinaryData
    {
        public global::Knx.Ets.Sdk.Product.ApplicationBinaryData ApplicationBinaryData => Ref<global::Knx.Ets.Sdk.Product.ApplicationBinaryData>("RefId");

        public byte[] Data
        {
            // An uninitialized entry has no stream. An explicitly saved empty stream has zero bytes.
            get => XmlNames.Select(Xml, "Data").FirstOrDefault() is { } within ? Convert.FromBase64String(within.Value) : Model.File.Archive.Read(Model.File.BinaryFile(Id))!;
            set => Edit("DeviceBinaryData.Data", () =>
            {
                XmlNames.Select(Xml, "Data").FirstOrDefault()?.Remove();
                Model.File.SetFile(Model.File.BinaryFile(Id), value);
            });
        }
    }

    public sealed partial class DeviceBinaryDataCollection
    {
        public DeviceBinaryData Add(string name) => Edit("DeviceBinaryDataCollection.Add", () => Append<DeviceBinaryData>(new XElement(Model.Ns + "BinaryData", new XAttribute("Id", FreeId(name)), new XAttribute("Name", name), new XAttribute("DoNotCopy", "false"))));

        /// <summary>The identifier is that of the device and the name, with all but letters and digits written as numbers.</summary>
        private string FreeId(string name)
        {
            var id = $"{Up<Device>().Id}_{string.Concat(System.Text.Encoding.UTF8.GetBytes(name).Select(b => char.IsAsciiLetterOrDigit((char)b) ? $"{(char)b}" : $".{b:X2}"))}";
            var n = 1;
            var free = id;
            while (Model.File.Find(free) != null) free = $"{id}.2E{++n}";
            return free;
        }
    }

    public sealed partial class RefUnassignedDeviceCollection
    {
        public void Move(Device sourceDevice) => Move([sourceDevice]);
        public void Move(IEnumerable<Device> sourceDevices) => Edit("UnassignedDevices.Move", () =>
        {
            var to = Model.Container(InstallationXml, "Topology/UnassignedDevices");
            foreach (var d in sourceDevices.ToList())
            {
                d.Xml.Remove();
                to.Add(d.Xml);
            }
        });
    }

    public sealed partial class DeviceCollection
    {
        private List<Device> Make(Segment? segment, DomObject? holder, global::Knx.Ets.Sdk.Product.Product product, Hardware2Program program, int count, AddressAllocations how, int start) => Edit("DeviceCollection.Add", () =>
        {
            ArgumentNullException.ThrowIfNull(product);
            return Enumerable.Range(0, count).Select(_ =>
            {
                var e = Model.New("DeviceInstance", "DI", InstallationXml, segment == null ? null : new XAttribute("Address", segment.Next(how, start)),
                    new XAttribute("ProductRefId", product.Id), program is null ? null : new XAttribute("Hardware2ProgramRefId", program.Id),
                    Model.File.NewDevice());
                Model.File.Place(segment?.Xml ?? Model.Container(InstallationXml, "Topology/UnassignedDevices"), e);
                var d = Model.Wrap<Device>(e);
                d.Begin();
                (holder as BuildingPart)?.Link(d);
                (holder as Trade)?.Link(d);
                return d;
            }).ToList();
        });

        private static (global::Knx.Ets.Sdk.Product.Product, Hardware2Program) Of(CatalogItem c) => (c.Product, c.Hardware2Program);
        private (global::Knx.Ets.Sdk.Product.Product, Hardware2Program) Of(UnifiedCatalogItem c)
        {
            // One of a product database comes into the project with its first device.
            Model.Root.InternalizeProductData(c);
            return Of(Model.Find(c.Id) as CatalogItem ?? throw new InvalidOperationException($"Product {c.Name} is missing in the project."));
        }
        private List<Device> Make(Segment? s, DomObject? holder, (global::Knx.Ets.Sdk.Product.Product Product, Hardware2Program Program) what, int count, AddressAllocations how, int start) => Make(s, holder, what.Product, what.Program, count, how, start);

        public IEnumerable<Device> Add(CatalogItem catalogItem, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Make(null, null, Of(catalogItem), count, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Add(UnifiedCatalogItem catalogItem, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Make(null, null, Of(catalogItem), count, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Add(BuildingPart buildingPart, CatalogItem catalogItem, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Make(Line(buildingPart), buildingPart, Of(catalogItem), count, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Add(BuildingPart buildingPart, UnifiedCatalogItem catalogItem, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Make(Line(buildingPart), buildingPart, Of(catalogItem), count, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Add(Line line, CatalogItem catalogItem, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Make(line.MainSegment, null, Of(catalogItem), count, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Add(Line line, global::Knx.Ets.Sdk.Product.Product product, Hardware2Program hardware2Program, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Make(line.MainSegment, null, product, hardware2Program, count, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Add(Line line, UnifiedCatalogItem catalogItem, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Make(line.MainSegment, null, Of(catalogItem), count, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Add(Segment segment, CatalogItem catalogItem, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Make(segment, null, Of(catalogItem), count, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Add(Segment segment, global::Knx.Ets.Sdk.Product.Product product, Hardware2Program hardware2Program, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Make(segment, null, product, hardware2Program, count, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Add(Segment segment, UnifiedCatalogItem catalogItem, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Make(segment, null, Of(catalogItem), count, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Add(Trade trade, CatalogItem catalogItem, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Make(null, trade, Of(catalogItem), count, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Add(Trade trade, UnifiedCatalogItem catalogItem, ushort count, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Make(null, trade, Of(catalogItem), count, addressAllocations, startAddressOrOffset);

        /// <summary>The line that a building, or the one around it, names for new devices.</summary>
        private static Segment? Line(BuildingPart? b) => b == null ? null : b.CurrentLine?.MainSegment ?? Line(b.ParentBuildingPart);

        private List<Device> Copies(IEnumerable<Device> sources, Func<Device, Segment?> target, DomObject? holder, int count, GroupAddressStrategy? strategy, AddressAllocations how, int start) => Edit("DeviceCollection.Copy", () =>
        {
            var all = sources.ToList();
            var result = new List<Device>();
            var tunnels = new List<(XElement Tunnel, Segment In, int Far)>();
            for (var i = 1; i <= count; i++)
            {
                var made = new Dictionary<string, GroupAddress>();
                foreach (var s in all)
                {
                    var copy = Model.Copy(s.Xml, InstallationXml);
                    var segment = target(s);
                    if (segment != null)
                    {
                        copy.SetAttributeValue("Address", segment.Next(how, how == AddressAllocations.WithOffset ? start * i : start, s.Address));
                        tunnels.AddRange(XmlNames.Select(copy, "AdditionalAddresses/Address").Select(t => (t, segment, how == AddressAllocations.WithOffset ? start * i : 0)));
                    }
                    Model.File.Place(segment?.Xml ?? Model.Container(InstallationXml, "Topology/UnassignedDevices"), copy);
                    strategy?.Apply(Model, copy, made);
                    var d = Model.Wrap<Device>(copy);
                    ((holder ?? s.Building) as BuildingPart)?.Link(d);
                    (holder as Trade ?? s.Trade)?.Link(d);
                    result.Add(d);
                }
            }
            // A device and each of its tunnels have an address of their own in the line, so those of a copy cannot be those
            // of its source. They come last, so that no tunnel takes what a device wants.
            foreach (var (tunnel, segment, far) in tunnels) segment.Renumber(tunnel, far);
            return result;
        });

        // A copy has no links, unless the app asks for them.
        private static readonly GroupAddressStrategy Plain = GroupAddressStrategy.DontCopy();
        public IEnumerable<Device> Copy(IEnumerable<Device> sourceDevices, ushort copyCount) => Copy(sourceDevices, copyCount, AddressAllocations.FirstFree);
        public IEnumerable<Device> Copy(IEnumerable<Device> sourceDevices, ushort copyCount, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Copy(sourceDevices, copyCount, Plain, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Copy(IEnumerable<Device> sourceDevices, ushort copyCount, GroupAddressStrategy groupAddressStrategy, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Copies(sourceDevices, d => d.Segment, null, copyCount, groupAddressStrategy, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Copy(IEnumerable<Device> sourceDevices, BuildingPart targetBuildingPart, ushort copyCount) => Copy(sourceDevices, targetBuildingPart, copyCount, AddressAllocations.FirstFree);
        public IEnumerable<Device> Copy(IEnumerable<Device> sourceDevices, BuildingPart targetBuildingPart, ushort copyCount, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Copy(sourceDevices, targetBuildingPart, copyCount, Plain, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Copy(IEnumerable<Device> sourceDevices, BuildingPart targetBuildingPart, ushort copyCount, GroupAddressStrategy groupAddressStrategy, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Copies(sourceDevices, d => d.Segment, targetBuildingPart, copyCount, groupAddressStrategy, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Copy(IEnumerable<Device> sourceDevices, Line targetLine, ushort copyCount) => Copy(sourceDevices, targetLine, copyCount, AddressAllocations.FirstFree);
        public IEnumerable<Device> Copy(IEnumerable<Device> sourceDevices, Line targetLine, ushort copyCount, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Copy(sourceDevices, targetLine, copyCount, Plain, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Copy(IEnumerable<Device> sourceDevices, Line targetLine, ushort copyCount, GroupAddressStrategy groupAddressStrategy, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Copy(sourceDevices, targetLine.MainSegment, copyCount, groupAddressStrategy, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Copy(IEnumerable<Device> sourceDevices, Segment targetSegment, ushort copyCount) => Copy(sourceDevices, targetSegment, copyCount, AddressAllocations.FirstFree);
        public IEnumerable<Device> Copy(IEnumerable<Device> sourceDevices, Segment targetSegment, ushort copyCount, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Copy(sourceDevices, targetSegment, copyCount, Plain, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Copy(IEnumerable<Device> sourceDevices, Segment targetSegment, ushort copyCount, GroupAddressStrategy groupAddressStrategy, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Copies(sourceDevices, _ => targetSegment, null, copyCount, groupAddressStrategy, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Copy(IEnumerable<Device> sourceDevices, Trade targetTrade, ushort copyCount) => Copy(sourceDevices, targetTrade, copyCount, AddressAllocations.FirstFree);
        public IEnumerable<Device> Copy(IEnumerable<Device> sourceDevices, Trade targetTrade, ushort copyCount, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Copy(sourceDevices, targetTrade, copyCount, Plain, addressAllocations, startAddressOrOffset);
        public IEnumerable<Device> Copy(IEnumerable<Device> sourceDevices, Trade targetTrade, ushort copyCount, GroupAddressStrategy groupAddressStrategy, AddressAllocations addressAllocations, ushort startAddressOrOffset = 0) => Copies(sourceDevices, d => d.Segment, targetTrade, copyCount, groupAddressStrategy, addressAllocations, startAddressOrOffset);
    }
}

// How the user wants to see the group objects of all devices with the same program. It is no part of a project, and
// is known for as long as the project is open.
namespace Knx.Ets.Sdk
{
    public sealed partial class Root
    {
        private readonly XElement _usages = new("Usages");
        public UsageCollection Usages => Make<UsageCollection>("All", () => _usages.Elements().Select(Model.Wrap<Usage.Usage>));
        internal void Add(XElement usage) { _usages.Add(usage); Model.Renew(); }
        // The private copy has no user-defined device templates.
        public DeviceTemplateCollection DeviceTemplates { get; } = [];
    }
}

namespace Knx.Ets.Sdk.Usage
{
    using Knx.Ets.Sdk.Project;

    public sealed partial class Usage
    {
        internal override string? Key(string name) => name == "applicationProgramId" ? ApplicationProgramId : base.Key(name);
        public string ApplicationProgramId => Read("ApplicationProgramId") ?? "";
        public string Name => Read("Name") ?? "";
        public UsageChannelCollection Channels => Items<UsageChannelCollection>("UsageChannel");
        public UsageComObjectReferenceCollection ChannelIndependentComObjectRefs => Items<UsageComObjectReferenceCollection>("UsageComObjectReference");
        public void Link(IEnumerable<ComObjectInstanceRef> comObjectInstanceRefs) => Link(Xml, Model, comObjectInstanceRefs.Select(o => o.ComObjectRef.Id));
        public void Unlink(IEnumerable<ComObjectInstanceRef> comObjectInstanceRefs) => Unlink(Xml, Model, comObjectInstanceRefs);

        internal static void Link(XElement to, Model model, IEnumerable<string> ids)
        {
            foreach (var id in ids.Except(to.Elements("UsageComObjectReference").Select(e => (string)e.Attribute("ComObjectRefId")!)).ToList()) to.Add(new XElement("UsageComObjectReference", new XAttribute("ComObjectRefId", id)));
            model.Renew();
        }

        internal static void Unlink(XElement from, Model model, IEnumerable<ComObjectInstanceRef> objects)
        {
            var ids = objects.Select(o => o.ComObjectRef.Id).ToHashSet();
            from.Elements("UsageComObjectReference").Where(e => ids.Contains((string)e.Attribute("ComObjectRefId")!)).Remove();
            model.Renew();
        }
    }

    public sealed partial class UsageCollection
    {
        /// <summary>Begins with the channels that the program has itself.</summary>
        public Usage Add(Device device)
        {
            var program = device?.Program ?? throw new ArgumentException("The device has no application program.", nameof(device));
            if (this.Of<Usage>().FirstOrDefault(u => u.ApplicationProgramId == program.Id) is { } known) return known;
            var e = new XElement("Usage", new XAttribute("ApplicationProgramId", program.Id), new XAttribute("Name", program.Name));
            static IEnumerable<string> Objects(IEnumerable<XElement> all) => all.Where(o => o.Name.LocalName == "ComObjectRefRef").Select(o => (string?)o.Attribute("RefId")).OfType<string>().Distinct();
            var dynamic = XmlNames.Select(program.Xml, "Dynamic").FirstOrDefault();
            var channels = dynamic?.Descendants().Where(c => c.Name.LocalName == "Channel").ToList() ?? [];
            foreach (var (c, i) in channels.Select((c, i) => (c, i)))
            {
                var channel = new XElement("UsageChannel", new XAttribute("Name", Model.File.Text(c, "Text") ?? Model.File.Text(c, "Name") ?? ""), new XAttribute("Index", i), new XAttribute("DisplayEmpty", false));
                Usage.Link(channel, Model, Objects(c.Descendants()));
                e.Add(channel);
            }
            Usage.Link(e, Model, Objects(dynamic?.Descendants().Where(o => !o.Ancestors().Any(a => a.Name.LocalName == "Channel")) ?? []));
            Model.Root.Add(e);
            return Model.Wrap<Usage>(e);
        }
    }

    public sealed partial class UsageChannel
    {
        public string Name { get => Read("Name") ?? ""; set => Put("Name", value); }
        public int Index { get => Get<int>("Index"); set => Put("Index", value); }
        public bool DisplayEmpty { get => Get<bool>("DisplayEmpty"); set => Put("DisplayEmpty", value); }
        public UsageComObjectReferenceCollection ComObjectsRefs => Items<UsageComObjectReferenceCollection>("UsageComObjectReference");
        public void Link(IEnumerable<ComObjectInstanceRef> comObjectInstanceRefs) => Usage.Link(Xml, Model, comObjectInstanceRefs.Select(o => o.ComObjectRef.Id));
        public void Unlink(IEnumerable<ComObjectInstanceRef> comObjectInstanceRefs) => Usage.Unlink(Xml, Model, comObjectInstanceRefs);
        // It is not in the project, so it is not in its history either.
        private void Put(string name, object value) { Xml.SetAttributeValue(name, value); Model.Renew(); Raise(name); }
    }

    public sealed partial class UsageChannelCollection
    {
        public UsageChannel Add(string name, bool displayEmpty = true, int? index = null) => Add([name], displayEmpty, index);
        public UsageChannel Add(IEnumerable<string> names, bool displayEmpty = true, int? index = null, ushort count = 1)
        {
            XElement? last = null;
            for (var i = 0; i < count; i++)
                foreach (var n in names)
                {
                    last = new XElement("UsageChannel", new XAttribute("Name", Unique(n)), new XAttribute("Index", index ?? this.Of<UsageChannel>().Select(c => c.Index).DefaultIfEmpty(-1).Max() + 1), new XAttribute("DisplayEmpty", displayEmpty));
                    Xml.Add(last);
                    Model.Renew();
                }
            return last == null ? throw new ArgumentException("A name is required.", nameof(names)) : Model.Wrap<UsageChannel>(last);
        }
    }

    public sealed partial class UsageComObjectReference
    {
        public string ComObjectRefId => Read("ComObjectRefId") ?? "";
    }
}

namespace Knx.Ets.Sdk.Templates
{
    public partial class DeviceTemplate
    {
        public string ApplicationProgramName { get; internal init; } = "";
        public string ApplicationProgramVersion { get; internal init; } = "";
        public string BusCurrent { get; internal init; } = "";
        public string Comment { get; internal init; } = "";
        public string DefaultGateway { get; internal init; } = "";
        public string DeviceDescription { get; internal init; } = "";
        public string Hardware2ProgramId { get; internal init; } = "";
        public string HardwareId { get; internal init; } = "";
        public string InstallationHints { get; internal init; } = "";
        public string IpAddress { get; internal init; } = "";
        public ApplicationProgramIpConfig IpConfig { get; internal init; }
        public string IpConfigAssign { get; internal init; } = "";
        public bool IsCommunicationObjectVisibilityCalculated { get; internal init; }
        public bool IsCoupler { get; internal init; }
        public bool IsRailMounted { get; internal init; }
        public bool IsRfRetransmitter { get; internal init; }
        public bool IsSecureEnabled { get; internal init; }
        public bool LegacyProxyCommunicationObjects { get; internal init; }
        public string MacAddress { get; internal init; } = "";
        public string ManufacturerId { get; internal init; } = "";
        public string ManufacturerName { get; internal init; } = "";
        public ushort MaskVersion { get; internal init; }
        public List<string> MediumTypes { get; internal init; } = [];
        public string PeiProgramName { get; internal init; } = "";
        public string ProductId { get; internal init; } = "";
        public string ProductOrderNumber { get; internal init; } = "";
        public string ProductText { get; internal init; } = "";
        public bool RequiresExternalSoftware { get; internal init; }
        public string SubnetMask { get; internal init; } = "";
    }

    public partial class DeviceTemplateCollection
    {
        public new DeviceTemplate this[int index] => base[index];
        public new IEnumerator<DeviceTemplate> GetEnumerator() => base.GetEnumerator();
        public void Initialize() { }
    }
}

namespace Knx.Ets.Sdk
{
    using System.Drawing;
    using Knx.Ets.Sdk.Product;
    using Knx.Ets.Sdk.Project;

    /// <summary>Which class stands for which element, and where the collections have their elements (from xml-map.txt).</summary>
    internal static partial class XmlNames
    {
        private static readonly Dictionary<string, Type> Types, ParameterTypes;
        private static readonly ILookup<(Type, string), string> Properties;

        // Not at the fields: the tables are in another file, and their fields may be set later than the ones here.
        static XmlNames()
        {
            Types = All.ToDictionary(a => a.Element, a => a.Type);
            Properties = Renamed.ToLookup(r => (r.Owner, r.Attribute[(r.Attribute.LastIndexOf('/') + 1)..]), r => r.Property);
            ParameterTypes = typeof(ParameterType).Assembly.GetTypes().Where(t => t.BaseType == typeof(ParameterType)).ToDictionary(t => t.Name["Parameter".Length..]);
            ParameterTypes["TypeRawData"] = typeof(ParameterTypeRaw);
        }

        public static Type? TypeOf(XElement e)
        {
            var name = e.Name.LocalName;
            bool Has(XElement? x, string child) => x?.Elements().Any(c => c.Name.LocalName == child) == true;
            switch (name)
            {
                case "Parameter":
                    if (e.Parent?.Name.LocalName == "Union") return Has(e.Parent, "Property") ? typeof(UnionPropertyParameter) : typeof(UnionMemoryParameter);
                    return Has(e, "Memory") ? typeof(MemoryParameter) : Has(e, "Property") ? typeof(PropertyParameter) : typeof(Parameter);
                case "ParameterType": return e.Elements().Select(c => ParameterTypes.GetValueOrDefault(c.Name.LocalName)).FirstOrDefault(t => t != null) ?? typeof(ParameterTypeNone);
                case "Baggage": return e.Parent?.Parent?.Name.LocalName == "Product" ? typeof(ProductBaggage) : typeof(Baggage);
                case "BinaryData": return e.Parent?.Parent?.Name.LocalName == "Static" ? typeof(ApplicationBinaryData) : typeof(DeviceBinaryData);
                case "Address": return typeof(AdditionalDeviceAddressInfo);
                case "Connector" when e.Parent?.Parent?.Name.LocalName == "BusInterface": return typeof(BusInterfaceConnector);
                case "BusInterface" when e.Parent?.Parent?.Name.LocalName == "DeviceInstance": return typeof(BusInterface);
                case "Slot": return typeof(RfFastAckSlot);
                case "Project": return typeof(Project.Project);
                default: return Types.GetValueOrDefault(name);
            }
        }

        /// <summary>The property of a class that shows an attribute.</summary>
        public static IEnumerable<string> PropertiesOf(Type type, string attribute)
        {
            var found = Properties[(type, attribute)];
            return found.Any() ? found : [attribute];
        }

        /// <summary>The first collection of a class that is wanted, and where it has its elements.</summary>
        public static (Type Collection, string Path)? PlaceOf(Type owner, Func<Type, bool> wanted)
        {
            foreach (var p in Places) if (p.Owner == owner && wanted(p.Collection)) return (p.Collection, p.Path);
            return null;
        }

        /// <summary>The elements at A/B//C, or at one of several such paths with | between them.</summary>
        public static IEnumerable<XElement> Select(XElement from, string path) => path.Split('|').SelectMany(p =>
        {
            IEnumerable<XElement> here = [from];
            var deep = false;
            foreach (var step in p.Split('/'))
            {
                if (step.Length == 0) { deep = true; continue; }
                var all = deep;
                here = here.SelectMany(e => (all ? e.Descendants() : e.Elements()).Where(c => c.Name.LocalName == step));
                deep = false;
            }
            return here;
        });
    }

    internal static class XmlValue
    {
        private static readonly CultureInfo Inv = CultureInfo.InvariantCulture;

        public static T Parse<T>(string text, T absent) => Parse(text, typeof(T)) is { } v ? (T)v : absent;

        public static object? Parse(string text, Type type)
        {
            type = Nullable.GetUnderlyingType(type) ?? type;
            if (type == typeof(string)) return text;
            if (type == typeof(bool)) return text is "true" or "1" or "Enabled";
            if (type.IsEnum) return ParseEnum(text, type);
            if (text.Length == 0) return type == typeof(byte[]) ? Array.Empty<byte>() : null;
            try
            {
                return type.Name switch
                {
                    nameof(DateTime) => DateTime.Parse(text, Inv, DateTimeStyles.RoundtripKind),
                    nameof(Guid) => Guid.Parse(text),
                    "Byte[]" => Convert.FromBase64String(text),
                    nameof(CultureInfo) => CultureInfo.GetCultureInfo(text),
                    nameof(IPAddress) => IPAddress.Parse(text),
                    nameof(Version) => Version.Parse(text),
                    nameof(Color) => text is ['#', _, _, _, _, _, _] ? Color.FromArgb(0xFF, Color.FromArgb(int.Parse(text.AsSpan(1), NumberStyles.AllowHexSpecifier, Inv))) : null,
                    _ => Convert.ChangeType(text, type, Inv),
                };
            }
            catch (Exception e) when (e is FormatException or OverflowException or CultureNotFoundException) { return null; }
        }

        // "14 Bytes" is Size14Bytes, and "DPT 11" is DPT11.
        private static object? ParseEnum(string text, Type type) =>
            Enum.TryParse(type, text.Replace(" ", "").Replace('-', '_'), true, out var v) && (Enum.IsDefined(type, v) || type.IsDefined(typeof(FlagsAttribute), false)) ? v
            : Enum.TryParse(type, "Size" + text.Replace(" ", ""), true, out v) ? v : null;

        public static string? Format(object? value, string name = "") => value switch
        {
            null => null,
            string s => AppHost.ProjectModel.XmlText.Clean(s),
            bool b when name.EndsWith("Flag", StringComparison.Ordinal) => b ? "Enabled" : "Disabled",
            bool b => b ? "true" : "false",
            DateTime t => t.ToString("o", Inv),
            byte[] b => Convert.ToBase64String(b),
            CultureInfo c => c.Name,
            Color c => $"#{c.R:X2}{c.G:X2}{c.B:X2}",
            IFormattable f when !value.GetType().IsEnum => f.ToString(null, Inv),
            _ => value.ToString(),
        };
    }
}

namespace Knx.Ets.Sdk.Project
{
    /// <summary>Group addresses that the coupler of a line lets through although no device of the line has them.</summary>
    public sealed partial class AdditionalGroupAddressCollection : DomObject, IEnumerable<ushort>
    {
        internal AdditionalGroupAddressCollection() { }
        private List<(System.Xml.Linq.XElement Element, ushort Address)> All =>
            [.. XmlNames.Select(Xml, "AdditionalGroupAddresses/GroupAddress").Select(e => (e, (ushort?)(int?)e.Attribute("Address") ?? 0))];
        public int Count => All.Count;
        public ushort this[int index] => All[index].Address;
        public Line Parent => (Line)Owner!;
        public void Add(ushort address) => Add([address]);
        public void Add(IEnumerable<ushort> addresses) => Edit("Line.AdditionalGroupAddresses", () =>
        {
            var to = Model.Container(Xml, "AdditionalGroupAddresses");
            foreach (var a in addresses.Except(this).ToList()) to.Add(new System.Xml.Linq.XElement(Model.Ns + "GroupAddress", new System.Xml.Linq.XAttribute("Address", a)));
        });
        public void Delete(ushort address) => Delete([address]);
        public void Delete(IEnumerable<ushort> addresses) => Edit("Line.AdditionalGroupAddresses", () =>
        {
            foreach (var a in All.Where(a => addresses.Contains(a.Address))) a.Element.Remove();
        });
        public IEnumerator<ushort> GetEnumerator() => All.Select(a => a.Address).GetEnumerator();
        IEnumerator IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class Line
    {
        public bool DomainAddressIsChecked { get => Get<bool>("DomainAddressIsChecked"); set => Set("DomainAddressIsChecked", value); }
    }

    // What these mean is known from their names only. An app loads that has them somewhere, and hears which one is missing when it asks.
    public sealed partial class Device
    {
        public bool IsSecurityUsed => throw SdkGap.Missing("Device.IsSecurityUsed");
        public string LoadedDeviceAuthenticationCode => throw SdkGap.Missing("Device.LoadedDeviceAuthenticationCode");
        public string LoadedDeviceManagementPassword => throw SdkGap.Missing("Device.LoadedDeviceManagementPassword");
        public byte? RoleAddress => throw SdkGap.Missing("Device.RoleAddress");
        public string RoleRefId => throw SdkGap.Missing("Device.RoleRefId");
    }
}

namespace Knx.Ets.Sdk
{
    public sealed partial class Root
    {
        // Here is no database that could be copied.
        public bool BackupDatabase() => throw SdkGap.Missing("Root.BackupDatabase");
        public bool BackupDatabase(string file) => throw SdkGap.Missing("Root.BackupDatabase");
        public bool BackupDatabase(FileInfo file) => throw SdkGap.Missing("Root.BackupDatabase");
    }
}

namespace Knx.Ets.Sdk.UndoRedo
{
    public sealed partial class UndoManager
    {
        /// <summary>Changes can always be undone here. It is not known what an app has to expect that turns this off.</summary>
        public bool Enabled { get => true; set { if (!value) throw SdkGap.Missing("UndoManager.Enabled = false"); } }
    }
}

namespace Knx.Ets.Sdk.Network
{
    public partial class DeviceDescriptor
    {
        public bool Has4ByteAssociationTableEntries => throw SdkGap.Missing("DeviceDescriptor.Has4ByteAssociationTableEntries");
    }
}

namespace Knx.Ets.Sdk.PlugIn
{
    // Plug-ins that take part in a download. No download asks them here, so only the names are there.
    public abstract class DownloadPluginBase
    {
        private protected DownloadPluginBase(Product.ApplicationProgram program, Project.Device? device) => (ApplicationProgram, Device, Logger) = (program, device!, new(GetType()));
        public Product.ApplicationProgram ApplicationProgram { get; }
        public Project.Device Device { get; }
        public Logger Logger { get; }
        public DownloadProcedure CreateStandardImage(Network.DeviceAccessType access, LoadDeviceOptions options) => throw SdkGap.Missing("DownloadPluginBase.CreateStandardImage");
    }

    public abstract class SinglePassDownloadPluginBase : DownloadPluginBase
    {
        protected SinglePassDownloadPluginBase(Project.Device device, object context) : base(device.Hardware2Program.ApplicationProgram, device) { }
        protected SinglePassDownloadPluginBase(Product.ApplicationProgram applicationProgram, object context) : base(applicationProgram, null) { }
    }

    /// <summary>Its values are not known.</summary>
    [Flags]
    public enum UiPlugInCapabilities { None = 0 }

    [AttributeUsage(AttributeTargets.Class)]
    public sealed class UiPlugInInfoAttribute(UiPlugInCapabilities capabilities) : Attribute
    {
        public UiPlugInCapabilities Capabilities { get; } = capabilities;
    }
}

namespace Knx.Ets.Sdk.Product
{
    public abstract partial class ParameterType
    {
        public string Plugin => Get<string>("Plugin");
    }

    public sealed partial class ComObjectRef
    {
        public string VisibleDescription => Get<string>("VisibleDescription");
    }

    public sealed partial class Baggage
    {
        public bool InstallOnImport => Get<bool>("InstallOnImport");
        public bool GroupAddress16BitEnabled => throw SdkGap.Missing("Baggage.GroupAddress16BitEnabled");
    }

    public sealed partial class Hardware
    {
        public bool RuntimeUnidirectional => Hardware2Programs.Of<Hardware2Program>().Any(p => p.RuntimeUnidirectional);
    }
}

namespace Knx.Ets.Sdk.LoadControls
{
    public sealed partial class LoadImageProp
    {
        public byte PropId => (byte)PropertyIdentifier;
    }
}

namespace Knx.Ets.Sdk.Properties
{
    // Notes for an analyzer of code, which ended up in the references of an app.
    [AttributeUsage(AttributeTargets.All)]
    public sealed class NotNullAttribute : Attribute;

    [AttributeUsage(AttributeTargets.All)]
    public sealed class StringFormatMethodAttribute(string formatParameterName) : Attribute
    {
        public string FormatParameterName { get; } = formatParameterName;
    }
}

#nullable disable
#pragma warning disable CS0067, CS0108, CS0114, CS0169, CS0612, CS0618, CS0649, CS0660, CS0661, CS8632, SYSLIB0051
namespace Knx.Ets.Sdk.Dialogs
{
    [global::System.ObsoleteAttribute("Modal dialogs are deprecated since version 6")] public partial class BcuKeyDialog : Window, IComponentConnector
    {
    }
}

namespace Knx.Ets.Sdk.DragDrop
{
    using System.Windows.Media;

    public partial interface IDragDataBase
    {
        Adorner GetDragAdorner(UIElement element, ImageSource icon = null, string text = null);
        Type DataType { get; }
        IList<Object> DragObjects { get; }
    }
}

namespace Knx.Ets.Sdk.External
{
    public partial class ExternalHardware
    {
        internal ExternalHardware() { }
    }

    public partial class ExternalHardware2Program
    {
        internal ExternalHardware2Program() { }
    }

    public partial class ExternalManufacturer
    {
        internal ExternalManufacturer() { }
    }

    public partial class ExternalOpenedProject
    {
        internal ExternalOpenedProject() { }
    }

    public partial class ExternalProduct
    {
        internal ExternalProduct() { }
    }
}

namespace Knx.Ets.Sdk.LoadControls
{
    public sealed partial class AbsSegment : LoadControl
    {
        internal AbsSegment() { }
    }

    public sealed partial class ClearCachedObjectTypes : LoadControl
    {
        public ClearCachedObjectTypes() { }
    }

    public sealed partial class ClearLCFilterTable : LoadControl
    {
        public ClearLCFilterTable() { }
    }

    public sealed partial class CompareMem : LoadControl
    {
        internal CompareMem() { }
    }

    public sealed partial class CompareProp : LoadControl
    {
        internal CompareProp() { }
    }

    public sealed partial class CompareRelMem : LoadControl
    {
        internal CompareRelMem() { }
    }

    public sealed partial class Connect : LoadControl
    {
        public Connect() { }
    }

    public sealed partial class DeclarePropDesc : LoadControl
    {
        internal DeclarePropDesc() { }
    }

    public sealed partial class Delay : LoadControl
    {
        internal Delay() { }
    }

    public sealed partial class Disconnect : LoadControl
    {
        public Disconnect() { }
    }

    public sealed partial class InvokeFunctionProp : LoadControl
    {
        internal InvokeFunctionProp() { }
    }

    public sealed partial class Load : LoadControl
    {
        internal Load() { }
    }

    public sealed partial class LoadCompleted : LoadControl
    {
        internal LoadCompleted() { }
    }

    public abstract partial class LoadControl
    {
    }

    public partial class LoadControls : IList<LoadControl>, ICollection<LoadControl>, IEnumerable<LoadControl>, IEnumerable
    {
        internal LoadControls() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class LoadImageMem : LoadControl
    {
        internal LoadImageMem() { }
    }

    public sealed partial class LoadImageProp : LoadControl
    {
        internal LoadImageProp() { }
    }

    public sealed partial class LoadImageRelMem : LoadControl
    {
        internal LoadImageRelMem() { }
    }

    public sealed partial class MapError : LoadControl
    {
        internal MapError() { }
    }

    public sealed partial class MasterReset : LoadControl
    {
        public MasterReset() { }
    }

    public sealed partial class MaxLength : LoadControl
    {
        internal MaxLength() { }
    }

    public sealed partial class ProgressText : LoadControl
    {
        internal ProgressText() { }
    }

    public partial class ReadFunctionProp : LoadControl
    {
        internal ReadFunctionProp() { }
    }

    public sealed partial class RelSegment : LoadControl
    {
        internal RelSegment() { }
    }

    public sealed partial class Restart : LoadControl
    {
        public Restart() { }
    }

    public sealed partial class SetControlVariable : LoadControl
    {
        internal SetControlVariable() { }
    }

    public sealed partial class TaskCtrl1 : LoadControl
    {
        internal TaskCtrl1() { }
    }

    public sealed partial class TaskCtrl2 : LoadControl
    {
        internal TaskCtrl2() { }
    }

    public sealed partial class TaskPtr : LoadControl
    {
        internal TaskPtr() { }
    }

    public sealed partial class TaskSegment : LoadControl
    {
        internal TaskSegment() { }
    }

    public sealed partial class Unload : LoadControl
    {
        internal Unload() { }
    }

    public sealed partial class WriteMem : LoadControl
    {
        internal WriteMem() { }
    }

    public sealed partial class WriteProp : LoadControl
    {
        internal WriteProp() { }
    }

    public sealed partial class WriteRelMem : LoadControl
    {
        internal WriteRelMem() { }
    }
}

namespace Knx.Ets.Sdk.MasterData
{
    public sealed partial class DatapointRole : DomObject
    {
        public string Description { get => Get<string>("Description"); }
        public string Name { get => Get<string>("Name"); }
        public uint Number { get => Get<uint>("Number"); }
        public KnxMasterData Parent { get => Up<KnxMasterData>(); }
        public DatapointRoleCollection ParentCollection { get => Within<DatapointRoleCollection>(); }
        public string Semantics { get => Get<string>("Semantics"); }
        public DeprecationStatus Status { get => Get<DeprecationStatus>("Status"); }
        internal DatapointRole() { }
    }

    public sealed partial class DatapointRoleCollection : DomCollection, IEnumerable<DatapointRole>, IEnumerable
    {
        public IEnumerator<DatapointRole> GetEnumerator() => Each<DatapointRole>();
        public DatapointRole this[int index] { get => At<DatapointRole>(index); }
        public DatapointRole this[string name] { get => Keyed<DatapointRole>("name", name); }
        public DatapointRole this[uint number] { get => Keyed<DatapointRole>("number", number); }
        public KnxMasterData Parent { get => Up<KnxMasterData>(); }
        internal DatapointRoleCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class DatapointSubtype : DomObject
    {
        public bool Default { get => Get<bool>("Default"); }
        public string Name { get => Get<string>("Name"); }
        public uint Number { get => Get<uint>("Number"); }
        public DatapointType Parent { get => Up<DatapointType>(); }
        public DatapointSubtypeCollection ParentCollection { get => Within<DatapointSubtypeCollection>(); }
        public string Text { get => Get<string>("Text"); }
        internal DatapointSubtype() { }
    }

    public sealed partial class DatapointSubtypeCollection : DomCollection, IEnumerable<DatapointSubtype>, IEnumerable
    {
        public IEnumerator<DatapointSubtype> GetEnumerator() => Each<DatapointSubtype>();
        public DatapointSubtype this[int index] { get => At<DatapointSubtype>(index); }
        public DatapointSubtype this[string name] { get => Keyed<DatapointSubtype>("name", name); }
        public DatapointSubtype this[uint number] { get => Keyed<DatapointSubtype>("number", number); }
        public DatapointType Parent { get => Up<DatapointType>(); }
        internal DatapointSubtypeCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class DatapointType : DomObject
    {
        public DatapointSubtypeCollection DatapointSubtypes { get => Items<DatapointSubtypeCollection>("DatapointSubtypes/DatapointSubtype"); }
        public bool Default { get => Get<bool>("Default"); }
        public string Name { get => Get<string>("Name"); }
        public uint Number { get => Get<uint>("Number"); }
        public KnxMasterData Parent { get => Up<KnxMasterData>(); }
        public DatapointTypeCollection ParentCollection { get => Within<DatapointTypeCollection>(); }
        public uint SizeInBit { get => Get<uint>("SizeInBit"); }
        public string Text { get => Get<string>("Text"); }
        internal DatapointType() { }
    }

    public sealed partial class DatapointTypeCollection : DomCollection, IEnumerable<DatapointType>, IEnumerable
    {
        public IEnumerator<DatapointType> GetEnumerator() => Each<DatapointType>();
        public DatapointType this[int index] { get => At<DatapointType>(index); }
        public DatapointType this[string name] { get => Keyed<DatapointType>("name", name); }
        public DatapointType this[uint number] { get => Keyed<DatapointType>("number", number); }
        public KnxMasterData Parent { get => Up<KnxMasterData>(); }
        internal DatapointTypeCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class FunctionGroup : DomObject
    {
        public string Description { get => Get<string>("Description"); }
        public RefFunctionGroupCollection FunctionGroups { get => Items<RefFunctionGroupCollection>("FunctionGroup"); }
        public RefFunctionTypeCollection FunctionTypes { get => Items<RefFunctionTypeCollection>("FunctionType"); }
        public uint Number { get => Get<uint>("Number"); }
        public DomObject Parent { get => Up<DomObject>(); }
        public FunctionGroupCollection ParentCollection { get => Within<FunctionGroupCollection>(); }
        public FunctionGroup ParentFunctionGroup { get => Up<FunctionGroup>(); }
        public string Semantics { get => Get<string>("Semantics"); }
        public DeprecationStatus Status { get => Get<DeprecationStatus>("Status"); }
        public string Text { get => Get<string>("Text"); }
        internal FunctionGroup() { }
    }

    public sealed partial class FunctionGroupCollection : DomCollection, IEnumerable<FunctionGroup>, IEnumerable
    {
        public IEnumerator<FunctionGroup> GetEnumerator() => Each<FunctionGroup>();
        public FunctionGroup this[int index] { get => At<FunctionGroup>(index); }
        public FunctionGroup this[uint number] { get => Keyed<FunctionGroup>("number", number); }
        public DomObject Parent { get => Up<DomObject>(); }
        internal FunctionGroupCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class FunctionPoint : DomObject
    {
        public DomObject DatapointType { get => Ref<DomObject>("DatapointType"); }
        public string DatapointTypeId { get => Get<string>("DatapointType"); }
        public FunctionType Parent { get => Up<FunctionType>(); }
        public FunctionPointCollection ParentCollection { get => Within<FunctionPointCollection>(); }
        public DatapointRole Role { get => Ref<DatapointRole>("Role"); }
        public string RoleId { get => Get<string>("Role"); }
        public string Semantics { get => Get<string>("Semantics"); }
        public string Text { get => Get<string>("Text"); }
        internal FunctionPoint() { }
    }

    public sealed partial class FunctionPointCollection : DomCollection, IEnumerable<FunctionPoint>, IEnumerable
    {
        public IEnumerator<FunctionPoint> GetEnumerator() => Each<FunctionPoint>();
        public FunctionPoint this[int index] { get => At<FunctionPoint>(index); }
        public FunctionPoint this[string datapointRoleId] { get => Keyed<FunctionPoint>("datapointRoleId", datapointRoleId); }
        public FunctionType Parent { get => Up<FunctionType>(); }
        internal FunctionPointCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class FunctionType : DomObject
    {
        public string Description { get => Get<string>("Description"); }
        public FunctionPointCollection FunctionPoints { get => Items<FunctionPointCollection>("FunctionPoint"); }
        public uint Number { get => Get<uint>("Number"); }
        public DomObject Parent { get => Up<DomObject>(); }
        public FunctionTypeCollection ParentCollection { get => Within<FunctionTypeCollection>(); }
        public FunctionGroup ParentFunctionGroup { get => Up<FunctionGroup>(); }
        public string Semantics { get => Get<string>("Semantics"); }
        public DeprecationStatus Status { get => Get<DeprecationStatus>("Status"); }
        public string Text { get => Get<string>("Text"); }
        internal FunctionType() { }
    }

    public sealed partial class FunctionTypeCollection : DomCollection, IEnumerable<FunctionType>, IEnumerable
    {
        public IEnumerator<FunctionType> GetEnumerator() => Each<FunctionType>();
        public FunctionType this[int index] { get => At<FunctionType>(index); }
        public FunctionType this[string text] { get => Keyed<FunctionType>("text", text); }
        public FunctionType this[uint number] { get => Keyed<FunctionType>("number", number); }
        public DomObject Parent { get => Up<DomObject>(); }
        internal FunctionTypeCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class HawkConfigurationData : DomObject
    {
        public MaskVersion Parent { get => Up<MaskVersion>(); }
        internal HawkConfigurationData() { }
    }

    public sealed partial class InterfaceObjectProperty : DomObject
    {
        public bool Array { get => Get<bool>("Array"); }
        public InterfaceObjectType InterfaceObjectType { get => Ref<InterfaceObjectType>("ObjectType"); }
        public string Name { get => Get<string>("Name"); }
        public uint Number { get => Get<uint>("Number"); }
        public KnxMasterData Parent { get => Up<KnxMasterData>(); }
        public InterfaceObjectPropertyCollection ParentCollection { get => Within<InterfaceObjectPropertyCollection>(); }
        public string Text { get => Get<string>("Text"); }
        internal InterfaceObjectProperty() { }
    }

    public sealed partial class InterfaceObjectPropertyCollection : DomCollection, IEnumerable<InterfaceObjectProperty>, IEnumerable
    {
        public IEnumerator<InterfaceObjectProperty> GetEnumerator() => Each<InterfaceObjectProperty>();
        public InterfaceObjectProperty this[int index] { get => At<InterfaceObjectProperty>(index); }
        public InterfaceObjectProperty this[string name] { get => Keyed<InterfaceObjectProperty>("name", name); }
        public InterfaceObjectProperty this[uint number] { get => Keyed<InterfaceObjectProperty>("number", number); }
        internal InterfaceObjectPropertyCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class InterfaceObjectType : DomObject
    {
        public string Name { get => Get<string>("Name"); }
        public uint Number { get => Get<uint>("Number"); }
        public KnxMasterData Parent { get => Up<KnxMasterData>(); }
        public InterfaceObjectTypeCollection ParentCollection { get => Within<InterfaceObjectTypeCollection>(); }
        public string Text { get => Get<string>("Text"); }
        internal InterfaceObjectType() { }
    }

    public partial class InterfaceObjectTypeCollection : DomCollection, IEnumerable<InterfaceObjectType>, IEnumerable
    {
        public IEnumerator<InterfaceObjectType> GetEnumerator() => Each<InterfaceObjectType>();
        public InterfaceObjectType this[int index] { get => At<InterfaceObjectType>(index); }
        public InterfaceObjectType this[string name] { get => Keyed<InterfaceObjectType>("name", name); }
        public InterfaceObjectType this[uint number] { get => Keyed<InterfaceObjectType>("number", number); }
        public KnxMasterData Parent { get => Up<KnxMasterData>(); }
        internal InterfaceObjectTypeCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class KnxMasterData : DomObject
    {
        public FunctionGroupCollection AllFunctionGroups { get => Items<FunctionGroupCollection>("FunctionTypes//FunctionGroup|FunctionGroups//FunctionGroup"); }
        public FunctionTypeCollection AllFunctionTypes { get => Items<FunctionTypeCollection>("FunctionTypes/FunctionType|FunctionTypes/FunctionGroup//FunctionType"); }
        public uint CurrentVersion { get => Get<uint>("Version"); }
        public DatapointRoleCollection DatapointRoles { get => Items<DatapointRoleCollection>("DatapointRoles/DatapointRole"); }
        public DatapointTypeCollection DatapointTypes { get => Items<DatapointTypeCollection>("DatapointTypes/DatapointType"); }
        public InterfaceObjectPropertyCollection InterfaceObjectProperties { get => Items<InterfaceObjectPropertyCollection>("InterfaceObjectProperties/InterfaceObjectProperty"); }
        public InterfaceObjectTypeCollection InterfaceObjectTypes { get => Items<InterfaceObjectTypeCollection>("InterfaceObjectTypes/InterfaceObjectType"); }
        public MaskVersionCollection MaskVersions { get => Items<MaskVersionCollection>("MaskVersions/MaskVersion"); }
        public MediumTypeCollection MediumTypes { get => Items<MediumTypeCollection>("MediumTypes/MediumType"); }
        public Root Parent { get => Up<Root>(); }
        public PropertyDataTypeCollection PropertyDataTypes { get => Items<PropertyDataTypeCollection>("PropertyDataTypes/PropertyDataType"); }
        public SpaceUsageCollection SpaceUsages { get => Items<SpaceUsageCollection>("SpaceUsages/SpaceUsage"); }
        internal KnxMasterData() { }
    }

    public sealed partial class MaskEntry : DomObject
    {
        public ushort Address { get => Get<ushort>("Address"); }
        public string Name { get => Get<string>("Name"); }
        public MaskVersion Parent { get => Up<MaskVersion>(); }
        public MaskEntryCollection ParentCollection { get => Within<MaskEntryCollection>(); }
        internal MaskEntry() { }
    }

    public sealed partial class MaskEntryCollection : DomCollection, IEnumerable<MaskEntry>, IEnumerable
    {
        public IEnumerator<MaskEntry> GetEnumerator() => Each<MaskEntry>();
        public MaskEntry this[int index] { get => At<MaskEntry>(index); }
        public MaskEntry this[string name] { get => Keyed<MaskEntry>("name", name); }
        public MaskEntry this[ushort address] { get => Keyed<MaskEntry>("address", address); }
        public MaskVersion Parent { get => Up<MaskVersion>(); }
        internal MaskEntryCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class MaskVersion : DomObject
    {
        public ManagementModels ManagementModel { get => Get<ManagementModels>("ManagementModel"); }
        public MaskEntryCollection MaskEntries { get => Items<MaskEntryCollection>("MaskEntries/MaskEntry"); }
        public MediumType MediumType { get => Ref<MediumType>("MediumTypeRefId"); }
        public byte[] MgmtDescriptor01 { get => Get<byte[]>("MgmtDescriptor01"); }
        public string Name { get => Get<string>("Name"); }
        public MediumType OtherMediumType { get => Ref<MediumType>("OtherMediumTypeRefId"); }
        public KnxMasterData Parent { get => Up<KnxMasterData>(); }
        public MaskVersionCollection ParentCollection { get => Within<MaskVersionCollection>(); }
        public ushort Version { get => Get<ushort>("MaskVersion"); }
        internal MaskVersion() { }
    }

    public sealed partial class MaskVersionCollection : DomCollection, IEnumerable<MaskVersion>, IEnumerable
    {
        public IEnumerator<MaskVersion> GetEnumerator() => Each<MaskVersion>();
        public MaskVersion this[int index] { get => At<MaskVersion>(index); }
        public MaskVersion this[string id] { get => Keyed<MaskVersion>("id", id); }
        public MaskVersion this[ushort version] { get => Keyed<MaskVersion>("version", version); }
        public KnxMasterData Parent { get => Up<KnxMasterData>(); }
        internal MaskVersionCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class MediumType : DomObject
    {
        public short DomainAddressLength { get => Get<short>("DomainAddressLength"); }
        public string Name { get => Get<string>("Name"); }
        public uint Number { get => Get<uint>("Number"); }
        public KnxMasterData Parent { get => Up<KnxMasterData>(); }
        public MediumTypeCollection ParentCollection { get => Within<MediumTypeCollection>(); }
        public string Text { get => Get<string>("Text"); }
        internal MediumType() { }
    }

    public sealed partial class MediumTypeCollection : DomCollection, IEnumerable<MediumType>, IEnumerable
    {
        public IEnumerator<MediumType> GetEnumerator() => Each<MediumType>();
        public MediumType this[int index] { get => At<MediumType>(index); }
        public MediumType this[string name] { get => Keyed<MediumType>("name", name); }
        public MediumType this[uint number] { get => Keyed<MediumType>("number", number); }
        public KnxMasterData Parent { get => Up<KnxMasterData>(); }
        internal MediumTypeCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class PropertyDataType : DomObject
    {
        public string Name { get => Get<string>("Name"); }
        public uint Number { get => Get<uint>("Number"); }
        public KnxMasterData Parent { get => Up<KnxMasterData>(); }
        public PropertyDataTypeCollection ParentCollection { get => Within<PropertyDataTypeCollection>(); }
        public uint ReadSize { get => Get<uint>("ReadSize"); }
        public uint Size { get => Get<uint>("Size"); }
        internal PropertyDataType() { }
    }

    public sealed partial class PropertyDataTypeCollection : DomCollection, IEnumerable<PropertyDataType>, IEnumerable
    {
        public IEnumerator<PropertyDataType> GetEnumerator() => Each<PropertyDataType>();
        public PropertyDataType this[int index] { get => At<PropertyDataType>(index); }
        public PropertyDataType this[string name] { get => Keyed<PropertyDataType>("name", name); }
        public PropertyDataType this[uint number] { get => Keyed<PropertyDataType>("number", number); }
        internal PropertyDataTypeCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public partial class RefComObjectInstanceRefDatapointTypeCollection : RefDatapointTypeCollection
    {
        internal RefComObjectInstanceRefDatapointTypeCollection() { }
    }

    public abstract partial class RefDatapointTypeCollection : RefCollection, IEnumerable<DomObject>, IEnumerable
    {
        public IEnumerator<DomObject> GetEnumerator() => Each<DomObject>();
        public DomObject this[int index] { get => At<DomObject>(index); }
        internal RefDatapointTypeCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class RefFunctionGroupCollection : RefCollection, IEnumerable<FunctionGroup>, IEnumerable
    {
        public IEnumerator<FunctionGroup> GetEnumerator() => Each<FunctionGroup>();
        public FunctionGroup this[int index] { get => At<FunctionGroup>(index); }
        internal RefFunctionGroupCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class RefFunctionTypeCollection : RefCollection, IEnumerable<FunctionType>, IEnumerable
    {
        public IEnumerator<FunctionType> GetEnumerator() => Each<FunctionType>();
        public FunctionType this[int index] { get => At<FunctionType>(index); }
        internal RefFunctionTypeCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public partial class RefGroupAddressDatapointTypeCollection : RefDatapointTypeCollection
    {
        internal RefGroupAddressDatapointTypeCollection() { }
    }

    public sealed partial class RefMaskVersionCollection : RefCollection, IEnumerable<MaskVersion>, IEnumerable
    {
        public IEnumerator<MaskVersion> GetEnumerator() => Each<MaskVersion>();
        public MaskVersion this[int index] { get => At<MaskVersion>(index); }
        internal RefMaskVersionCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class SpaceUsage : DomObject
    {
        public string Description { get => Get<string>("Description"); }
        public uint Number { get => Get<uint>("Number"); }
        public KnxMasterData Parent { get => Up<KnxMasterData>(); }
        public SpaceUsageCollection ParentCollection { get => Within<SpaceUsageCollection>(); }
        public string Semantics { get => Get<string>("Semantics"); }
        public DeprecationStatus Status { get => Get<DeprecationStatus>("Status"); }
        public string Text { get => Get<string>("Text"); }
        internal SpaceUsage() { }
    }

    public sealed partial class SpaceUsageCollection : DomCollection, IEnumerable<SpaceUsage>, IEnumerable
    {
        public IEnumerator<SpaceUsage> GetEnumerator() => Each<SpaceUsage>();
        public SpaceUsage this[int index] { get => At<SpaceUsage>(index); }
        public SpaceUsage this[string text] { get => Keyed<SpaceUsage>("text", text); }
        public SpaceUsage this[uint number] { get => Keyed<SpaceUsage>("number", number); }
        public KnxMasterData Parent { get => Up<KnxMasterData>(); }
        internal SpaceUsageCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }
}

namespace Knx.Ets.Sdk.Network
{
    public sealed partial class BusConnectionInfo
    {
        internal BusConnectionInfo() { }
    }

    public enum DeviceAccessType
    {
        Remote = 0,
        LocalEmi1 = 1,
        LocalEmi2 = 2,
        LocalGeneric = 3,
    }

    public partial class DeviceDescriptor : IAdditionalDeviceProperties
    {
        internal DeviceDescriptor() { }
    }

    public sealed partial class DeviceManagement : IDisposable, IAsyncDisposable
    {
        internal DeviceManagement() { }
    }

    public partial class GroupMessageEventArgs : EventArgs
    {
        internal GroupMessageEventArgs() { }
    }

    public enum GroupMessageService
    {
        ValueRead = 0,
        ValueWrite = 1,
        ValueResponse = 2,
    }

    public partial class ImageSegment
    {
        internal ImageSegment() { }
    }

    public partial class ImageSegments : IEnumerable<ImageSegment>, IEnumerable
    {
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public partial class KnxCommunicationAsync : KnxCommunicationSync
    {
        public event KnxCommunicationAsync.GroupDataHandler GroupDataConfirmationReadEvent;
        public event KnxCommunicationAsync.GroupDataHandler GroupDataConfirmationResponseEvent;
        public event KnxCommunicationAsync.GroupDataHandler GroupDataConfirmationWriteEvent;
        public event KnxCommunicationAsync.GroupDataHandler GroupDataIndicationReadEvent;
        public event KnxCommunicationAsync.GroupDataHandler GroupDataIndicationResponseEvent;
        public event KnxCommunicationAsync.GroupDataHandler GroupDataIndicationWriteEvent;
        internal KnxCommunicationAsync() { }
        public delegate void GroupDataHandler(int groupAddress, int routingCnt, bool error, Object data);
    }

    public partial class KnxCommunicationSync : IDisposable, IAsyncDisposable
    {
        public event EventHandler<GroupMessageEventArgs> GroupMessageReceived;
        internal KnxCommunicationSync() { }
    }

    public enum KnxRFMode
    {
        Ready = 0,
        MultiFast = 1,
        MultiSlow = 2,
    }

    public sealed partial class LocalGatewayConfiguration
    {
        internal LocalGatewayConfiguration() { }
    }

    public sealed partial class NetworkManagement : IDisposable, IAsyncDisposable
    {
        public event Action<NetworkParameterEventArguments> NetworkParameterReceived;
        internal NetworkManagement() { }
    }

    public partial class NetworkParameterEventArguments : EventArgs
    {
        internal NetworkParameterEventArguments() { }
    }

    public partial class OnlineManagementException : ObjectModelException
    {
        internal OnlineManagementException() { }
    }

    public partial class PropertyDescriptor
    {
        internal PropertyDescriptor() { }
    }

    public enum ResourceAddressSpace
    {
        None = 0,
        StandardMemory = 1,
        UserMemory = 2,
        SystemProperty = 3,
        AppProperty = 4,
        LCSlaveMemory = 5,
        LCFilterMemory = 6,
        ADC = 7,
        Constant = 8,
        Pointer = 9,
        Property = 10,
        RelativeMemory = 11,
        RelativeMemoryByObjectType = 12,
    }

    public partial struct ResourceLocation
    {
    }

    public enum ResourceNames
    {
        ManagementStyle = 0,
        DeviceManufacturerId = 1,
        DeviceBusVoltage = 2,
        DevicePeiType = 3,
        GroupAddressTableLoadControl = 4,
        GroupAddressTableLoadStatus = 5,
        GroupAddressTablePtr = 6,
        GroupAddressTable = 7,
        GroupAssociationTableLoadControl = 8,
        GroupAssociationTableLoadStatus = 9,
        GroupAssociationTablePtr = 10,
        GroupAssociationTable = 11,
        GroupObjectTablePtr = 12,
        GroupObjectTable = 13,
        GroupFilterTablePtr = 14,
        GroupFilterTable = 15,
        ApplicationId = 16,
        ApplicationLoadControl = 17,
        ApplicationLoadStatus = 18,
        ApplicationRunControl = 19,
        ApplicationRunStatus = 20,
        PeiprogId = 21,
        PeiprogLoadControl = 22,
        PeiprogLoadStatus = 23,
        PeiprogRunControl = 24,
        PeiprogRunStatus = 25,
        ApplicationPeiType = 26,
        ReConfig = 27,
        IndividualAddress = 28,
        DomainAddress = 29,
        FrequencyChannel = 30,
        Sensitivity = 31,
        HardwareConfig1 = 32,
        HardwareConfig2 = 33,
        HardwareConfig3 = 34,
        HardwareConfig4 = 35,
        DeviceOrderId = 36,
        DeviceSerialNumber = 37,
        ProgrammingMode = 38,
        PollingGroupSettings = 39,
        ManagementDescriptor01 = 40,
        RunError = 41,
        LcConfig = 42,
        LcGrpConfig = 43,
        LcError = 44,
        LcMode = 45,
        GroupObjectTableLoadControl = 46,
        GroupObjectTableLoadStatus = 47,
        GroupAcknowledgeTable = 48,
        HardwareType = 49,
        FirmwareVersion = 50,
        ManufacturerData = 51,
        ApplicationDataPtr = 52,
        PeiprogDataPtr = 53,
        GroupAddressTableStamp = 54,
        GroupAssociationTableStamp = 55,
        GroupObjectTableStamp = 56,
        GroupFilterTableStamp = 57,
        ApplicationStamp = 58,
        PeiprogStamp = 59,
    }

    public enum WriteOptions
    {
        NoVerify = 0,
        AutoVerify = 1,
        Optimistic = 2,
        Verify = 3,
    }
}

namespace Knx.Ets.Sdk.PlugIn
{
    [global::System.FlagsAttribute] public enum LoadDeviceOptions
    {
        PartialLoadParameters = 1,
        PartialLoadGroupCommunication = 2,
        LoadApplicationProgram = 255,
        LockDevice = 256,
        PartialLoadMediumConfiguration = 786440,
        LoadNetworkConfiguration = 16711680,
        ExpectDeviceInProgrammingMode = 33554432,
        ProgramNetworkConfigurationBySerialNumber = 67108864,
        All = 50266367,
        Partial = 16711691,
    }
}

namespace Knx.Ets.Sdk.Product
{
    using HorizontalAlignment = global::Knx.Ets.Common.Types.Enumerations.HorizontalAlignment;

    public sealed partial class AddressTable
    {
        public uint MaxEntries { get => Get<uint>("MaxEntries"); }
        public uint Offset { get => Get<uint>("Offset"); }
        public ApplicationAbsoluteSegment Segment { get => Ref<ApplicationAbsoluteSegment>("CodeSegment"); }
        internal AddressTable() { }
    }

    public sealed partial class Allocator
    {
        public string ErrorMessageRef { get => Get<string>("ErrorMessageRef"); }
        public string Id { get => Get<string>("Id"); }
        public long MaxInclusive { get => Get<long>("maxInclusive"); }
        public string Name { get => Get<string>("Name"); }
        public long Start { get => Get<long>("Start"); }
        internal Allocator() { }
    }

    public sealed partial class ApplicationAbsoluteSegment : ApplicationSegment
    {
        public uint Address { get => Get<uint>("Address"); }
        public MemoryType MemoryType { get => Get<MemoryType>("MemoryType"); }
        public bool UserMemory { get => Get<bool>("UserMemory"); }
        internal ApplicationAbsoluteSegment() { }
    }

    public sealed partial class ApplicationBinaryData : DomObject
    {
        public override string ToString() => base.ToString();
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ApplicationBinaryDataCollection ParentCollection { get => Within<ApplicationBinaryDataCollection>(); }
        internal ApplicationBinaryData() { }
    }

    public sealed partial class ApplicationBinaryDataCollection : DomCollection, IEnumerable<ApplicationBinaryData>, IEnumerable
    {
        public IEnumerator<ApplicationBinaryData> GetEnumerator() => Each<ApplicationBinaryData>();
        public ApplicationBinaryData this[int index] { get => At<ApplicationBinaryData>(index); }
        public ApplicationBinaryData this[string name] { get => Keyed<ApplicationBinaryData>("name", name); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        internal ApplicationBinaryDataCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ApplicationExtension
    {
        public EtsDataHandlerCapabilities? DataHandlerCapabilities { get => Get<EtsDataHandlerCapabilities?>("EtsDataHandlerCapabilities"); }
        public Guid Ets3DataPlugin { get => Get<Guid>("Ets3DataPlugin"); }
        public Guid Ets3HawkPlugin { get => Get<Guid>("Ets3HawkPlugin"); }
        public Guid Ets3UiPlugin { get => Get<Guid>("Ets3UiPlugin"); }
        public string EtsDataHandlerPlugin { get => Get<string>("EtsDataHandler"); }
        public string EtsDownloadPlugin { get => Get<string>("EtsDownloadPlugin"); }
        public string EtsUiPlugin { get => Get<string>("EtsUiPlugin"); }
        internal ApplicationExtension() { }
    }

    public sealed partial class ApplicationFixUp
    {
        internal ApplicationFixUp() { }
    }

    public sealed partial class ApplicationMessage
    {
        public string Id { get => Get<string>("Id"); }
        public uint Number { get => Get<uint>("Number"); }
        public string Text { get => Get<string>("Text"); }
        internal ApplicationMessage() { }
    }

    public sealed partial class ApplicationOptions
    {
        public bool? Comparable { get => Get<bool?>("Comparable"); }
        public bool DeviceCompareAllowCompatibleManufacturerId { get => Get<bool>("DeviceCompareAllowCompatibleManufacturerId"); }
        public bool DeviceInfoIgnoreLoadedState { get => Get<bool>("DeviceInfoIgnoreLoadedState"); }
        public bool DeviceInfoIgnoreRunState { get => Get<bool>("DeviceInfoIgnoreRunState"); }
        public string DownloadInactiveParameters { get => Get<string>("DownloadInvisibleParameters"); }
        public bool EasyControlModeStyle { get => Get<bool>("EasyControlModeStyle"); }
        public bool HasCustomerAdjustableParameters { get => Get<bool>("HasCustomerAdjustableParameters"); }
        public bool LegacyAllowPartialDownloadOnAp2Mismatch { get => Get<bool>("LegacyAllowPartialDownloadOnAp2Mismatch"); }
        public bool LegacyAlwaysReloadOnCoVisibilityChange { get => Get<bool>("LegacyAlwaysReloadOnCoVisibilityChange"); }
        public bool LegacyDoNotCheckManufacturer { get => Get<bool>("LegacyDoNotCheckManufacturer"); }
        public bool LegacyKeepObjectTableGaps { get => Get<bool>("LegacyKeepObjectTableGaps"); }
        public bool LegacyNeverReloadOnCoVisibilityChange { get => Get<bool>("LegacyNeverReloadOnCoVisibilityChange"); }
        public bool LegacyNoBackgroundDownload { get => Get<bool>("LegacyNoBackgroundDownload"); }
        public bool LegacyNoMemoryWriteVerify { get => Get<bool>("LegacyNoMemoryWriteVerify"); }
        public bool LegacyNoOptimisticWrite { get => Get<bool>("LegacyNoOptimisticWrite"); }
        public bool LegacyNoPartialDownload { get => Get<bool>("LegacyNoPartialDownload"); }
        public bool LegacyNoPropertyWriteErrors { get => Get<bool>("LegacyNoPropertyWriteErrors"); }
        public bool LegacyNoSupportOfUndoDelete { get => Get<bool>("LegacyNoSupportOfUndoDelete"); }
        public bool LegacyPatchManufacturerIdInTaskSegment { get => Get<bool>("LegacyPatchManufacturerIdInTaskSegment"); }
        public bool LegacyProxyCommunicationObjects { get => Get<bool>("LegacyProxyCommunicationObjects"); }
        public bool LineCoupler0912NewProgrammingStyle { get => Get<bool>("LineCoupler0912NewProgrammingStyle"); }
        public bool MasterResetOnCRCMismatch { get => Get<bool>("MasterResetOnCRCMismatch"); }
        public uint MaxRoutingApduLength { get => Get<uint>("MaxRoutingApduLength"); }
        public bool NotLoadable { get => Get<bool>("NotLoadable"); }
        public bool ObjectTableLengthAlwaysOne { get => Get<bool>("ObjectTableLengthAlwaysOne"); }
        public string ParameterByteOrder { get => Get<string>("ParameterByteOrder"); }
        public bool PartialDownloadOnlyVisibleParameters { get => Get<bool>("PartialDownloadOnlyVisibleParameters"); }
        public bool PreferPartialDownload { get => Get<bool>("PreferPartialDownloadIfApplicationLoaded"); }
        public bool PromptBeforeFullDownload { get => Get<bool>("PromptBeforeFullDownload"); }
        public bool? Reconstructable { get => Get<bool?>("Reconstructable"); }
        public bool SupportsExtendedMemoryServices { get => Get<bool>("SupportsExtendedMemoryServices"); }
        public bool SupportsExtendedPropertyServices { get => Get<bool>("SupportsExtendedPropertyServices"); }
        public bool SupportsIpSystemBroadcast { get => Get<bool>("SupportsIpSystemBroadcast"); }
        public string TextParameterEncoding { get => Get<string>("TextParameterEncoding"); }
        public TextParameterEncodingSelector TextParameterEncodingSelector { get => Get<TextParameterEncodingSelector>("TextParameterEncodingSelector"); }
        public bool TextParameterZeroTerminate { get => Get<bool>("TextParameterZeroTerminate"); }
        internal ApplicationOptions() { }
    }

    public sealed partial class ApplicationParameter
    {
        internal ApplicationParameter() { }
    }

    public sealed partial class ApplicationProgram : DomObject
    {
        public override string ToString() => base.ToString();
        public ApplicationSegmentCollection AbsoluteSegments { get => Items<ApplicationSegmentCollection>("Static/Code/AbsoluteSegment"); }
        public int AdditionalAddressesCount { get => Get<int>("AdditionalAddressesCount"); }
        public ApplicationBinaryDataCollection ApplicationBinaryDatas { get => Items<ApplicationBinaryDataCollection>("Static/BinaryData/BinaryData"); }
        public ushort ApplicationNumber { get => Get<ushort>("ApplicationNumber"); }
        public byte ApplicationVersion { get => Get<byte>("ApplicationVersion"); }
        public bool Broken { get => Get<bool>("Broken"); }
        public ComObjectRefCollection ComObjectRefs { get => Items<ComObjectRefCollection>("Static/ComObjectRefs/ComObjectRef"); }
        public ComObjectCollection ComObjects { get => Items<ComObjectCollection>("Static/ComObjectTable/ComObject|Static/ComObjects/ComObject"); }
        public CultureInfo DefaultLanguage { get => Get<CultureInfo>("DefaultLanguage"); }
        public bool DownloadInfoIncomplete { get => Get<bool>("DownloadInfoIncomplete"); }
        public bool DynamicTableManagement { get => Get<bool>("DynamicTableManagement"); }
        public string Hash { get => Get<string>("Hash"); }
        public string HelpFile { get => Get<string>("HelpFile"); }
        public uint HelpTopic { get => Get<uint>("HelpTopic"); }
        public ApplicationProgramIpConfig IpConfig { get => Get<ApplicationProgramIpConfig>("IPConfig"); }
        public bool IsSecureEnabled { get => Get<bool>("IsSecureEnabled"); }
        public bool Linkable { get => Get<bool>("Linkable"); }
        public LoadProcedureStyle LoadProcedureStyle { get => Get<LoadProcedureStyle>("LoadProcedureStyle"); }
        public MaskVersion MaskVersion { get => Ref<MaskVersion>("MaskVersion"); }
        public ushort MaxSecurityGroupKeyTableEntries { get => Get<ushort>("MaxSecurityGroupKeyTableEntries"); }
        public ushort MaxSecurityIndividualAddressEntries { get => Get<ushort>("MaxSecurityIndividualAddressEntries"); }
        public ushort MaxSecurityP2PKeyTableEntries { get => Get<ushort>("MaxSecurityP2PKeyTableEntries"); }
        public ushort MaxSecurityProxyGroupKeyTableEntries { get => Get<ushort>("MaxSecurityProxyGroupKeyTableEntries"); }
        public ushort MaxTunnelingUserEntries { get => Get<ushort>("MaxTunnelingUserEntries"); }
        public ushort MaxUserEntries { get => Get<ushort>("MaxUserEntries"); }
        public string MinEtsVersion { get => Get<string>("MinEtsVersion"); }
        public ModuleDefCollection ModuleDefs { get => Items<ModuleDefCollection>("ModuleDefs/ModuleDef"); }
        public string Name { get => Get<string>("Name"); }
        public ushort NonRegRelevantDataVersion { get => Get<ushort>("NonRegRelevantDataVersion"); }
        public Manufacturer OriginalManufacturer { get => Ref<Manufacturer>("OriginalManufacturer"); }
        public ParameterCalculationCollection ParameterCalculations { get => Items<ParameterCalculationCollection>("Static/ParameterCalculations/ParameterCalculation"); }
        public ParameterRefCollection ParameterRefs { get => Items<ParameterRefCollection>("Static/ParameterRefs/ParameterRef"); }
        public ParameterTypeCollection ParameterTypes { get => Items<ParameterTypeCollection>("Static/ParameterTypes/ParameterType"); }
        public ParameterValidationCollection ParameterValidations { get => Items<ParameterValidationCollection>("Static/ParameterValidations/ParameterValidation"); }
        public Manufacturer Parent { get => Up<Manufacturer>(); }
        public ApplicationProgramCollection ParentCollection { get => Within<ApplicationProgramCollection>(); }
        public byte PeiType { get => Get<byte>("PeiType"); }
        public bool PreEts4Style { get => Get<bool>("PreEts4Style"); }
        public ApplicationProgramType ProgramType { get => Get<ApplicationProgramType>("ProgramType"); }
        public ApplicationSegmentCollection RelativeSegments { get => Items<ApplicationSegmentCollection>("Static/Code/RelativeSegment"); }
        public string Semantics { get => Get<string>("Semantics"); }
        public string VisibleDescription { get => Get<string>("VisibleDescription"); }
        internal ApplicationProgram() { }
    }

    public sealed partial class ApplicationProgramBusInterface
    {
        public AccessType AccessType { get => Get<AccessType>("AccessType"); }
        public byte AddressIndex { get => Get<byte>("AddressIndex"); }
        public string Id { get => Get<string>("Id"); }
        public string Text { get => Get<string>("Text"); }
        internal ApplicationProgramBusInterface() { }
    }

    public sealed partial class ApplicationProgramCollection : DomCollection, IEnumerable<ApplicationProgram>, IEnumerable
    {
        public IEnumerator<ApplicationProgram> GetEnumerator() => Each<ApplicationProgram>();
        public ApplicationProgram this[int index] { get => At<ApplicationProgram>(index); }
        public ApplicationProgram this[string name] { get => Keyed<ApplicationProgram>("name", name); }
        public Manufacturer Parent { get => Up<Manufacturer>(); }
        internal ApplicationProgramCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ApplicationProgramSecurityRole
    {
        public string Id { get => Get<string>("Id"); }
        public ushort Mask { get => Get<ushort>("Mask"); }
        public string Text { get => Get<string>("Text"); }
        internal ApplicationProgramSecurityRole() { }
    }

    public sealed partial class ApplicationRelativeSegment : ApplicationSegment
    {
        public ushort LoadStateMachine { get => Get<ushort>("LoadStateMachine"); }
        public uint Offset { get => Get<uint>("Offset"); }
        internal ApplicationRelativeSegment() { }
    }

    public abstract partial class ApplicationSegment : DomObject
    {
        public override string ToString() => base.ToString();
        public string Name { get => Get<string>("Name"); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ApplicationSegmentCollection ParentCollection { get => Within<ApplicationSegmentCollection>(); }
        public uint Size { get => Get<uint>("Size"); }
        internal ApplicationSegment() { }
    }

    public sealed partial class ApplicationSegmentCollection : DomCollection, IEnumerable<ApplicationSegment>, IEnumerable
    {
        public IEnumerator<ApplicationSegment> GetEnumerator() => Each<ApplicationSegment>();
        public ApplicationSegment this[int index] { get => At<ApplicationSegment>(index); }
        internal ApplicationSegmentCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class Argument
    {
        public ushort Alignment { get => Get<ushort>("Alignment", (ushort)1); }
        public ulong? Allocates { get => Get<ulong?>("Allocates"); }
        public string Id { get => Get<string>("Id"); }
        public string Name { get => Get<string>("Name"); }
        public ModuleArgumentType Type { get => Get<ModuleArgumentType>("Type"); }
        internal Argument() { }
    }

    public sealed partial class AssociationTable
    {
        public uint MaxEntries { get => Get<uint>("MaxEntries"); }
        public uint Offset { get => Get<uint>("Offset"); }
        public ApplicationAbsoluteSegment Segment { get => Ref<ApplicationAbsoluteSegment>("CodeSegment"); }
        internal AssociationTable() { }
    }

    public sealed partial class Baggage : DomObject
    {
        public override string ToString() => base.ToString();
        public string Name { get => Get<string>("Name"); }
        public Manufacturer Parent { get => Up<Manufacturer>(); }
        public BaggageCollection ParentCollection { get => Within<BaggageCollection>(); }
        public string TargetPath { get => Get<string>("TargetPath"); }
        public string Version { get => Get<string>("Version"); }
        internal Baggage() { }
    }

    public sealed partial class BaggageCollection : DomCollection, IEnumerable<Baggage>, IEnumerable
    {
        public IEnumerator<Baggage> GetEnumerator() => Each<Baggage>();
        public Baggage this[int index] { get => At<Baggage>(index); }
        public Baggage this[string name] { get => Keyed<Baggage>("name", name); }
        internal BaggageCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class CalculationParameter
    {
        public string AliasName { get => Get<string>("AliasName"); }
        public ParameterRef ParameterRef { get => Ref<ParameterRef>("RefId"); }
        internal CalculationParameter() { }
    }

    public sealed partial class CatalogItem : DomObject
    {
        public override string ToString() => base.ToString();
        public CultureInfo DefaultLanguage { get => Get<CultureInfo>("DefaultLanguage"); }
        public Hardware2Program Hardware2Program { get => Ref<Hardware2Program>("Hardware2ProgramRefId"); }
        public string Name { get => Get<string>("Name"); }
        public ushort NonRegRelevantDataVersion { get => Get<ushort>("NonRegRelevantDataVersion"); }
        public int Number { get => Get<int>("Number"); }
        public CatalogSection Parent { get => Up<CatalogSection>(); }
        public CatalogItemCollection ParentCollection { get => Within<CatalogItemCollection>(); }
        public Manufacturer ParentManufacturer { get => Up<Manufacturer>(); }
        public Product Product { get => Ref<Product>("ProductRefId"); }
        public string VisibleDescription { get => Get<string>("VisibleDescription"); }
        internal CatalogItem() { }
    }

    public sealed partial class CatalogItemCollection : DomCollection, IEnumerable<CatalogItem>, IEnumerable
    {
        public IEnumerator<CatalogItem> GetEnumerator() => Each<CatalogItem>();
        public CatalogItem this[int index] { get => At<CatalogItem>(index); }
        public CatalogItem this[string name] { get => Keyed<CatalogItem>("name", name); }
        public CatalogSection Parent { get => Up<CatalogSection>(); }
        internal CatalogItemCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class CatalogSection : DomObject
    {
        public override string ToString() => base.ToString();
        public CatalogItemCollection CatalogItems { get => Items<CatalogItemCollection>("CatalogItem"); }
        public CatalogSectionCollection CatalogSections { get => Items<CatalogSectionCollection>("CatalogSection"); }
        public CultureInfo DefaultLanguage { get => Get<CultureInfo>("DefaultLanguage"); }
        public string Name { get => Get<string>("Name"); }
        public ushort NonRegRelevantDataVersion { get => Get<ushort>("NonRegRelevantDataVersion"); }
        public string Number { get => Get<string>("Number"); }
        public DomObject Parent { get => Up<DomObject>(); }
        public CatalogSection ParentCatalogSection { get => Up<CatalogSection>(); }
        public CatalogSectionCollection ParentCollection { get => Within<CatalogSectionCollection>(); }
        public string VisibleDescription { get => Get<string>("VisibleDescription"); }
        internal CatalogSection() { }
    }

    public sealed partial class CatalogSectionCollection : DomCollection, IEnumerable<CatalogSection>, IEnumerable
    {
        public IEnumerator<CatalogSection> GetEnumerator() => Each<CatalogSection>();
        public CatalogSection this[int index] { get => At<CatalogSection>(index); }
        public CatalogSection this[string name] { get => Keyed<CatalogSection>("name", name); }
        public DomObject Parent { get => Up<DomObject>(); }
        internal CatalogSectionCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ComObject : ComObjectBase
    {
        public override string ToString() => base.ToString();
        public string BaseNumber { get => Get<string>("BaseNumber"); }
        public string IoTPointReference { get => Get<string>("IoTPointReference"); }
        public uint Number { get => Get<uint>("Number"); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ComObjectCollection ParentCollection { get => Within<ComObjectCollection>(); }
        public ModuleDef ParentModuleDef { get => Up<ModuleDef>(); }
        internal ComObject() { }
    }

    public abstract partial class ComObjectBase : DomObject
    {
        public virtual ComObjectSecurityRequirements ComObjectSecurity { get => Get<ComObjectSecurityRequirements>("SecurityRequired"); }
        public virtual bool CommunicationFlag { get => Get<bool>("CommunicationFlag", true); }
        public virtual string FunctionText { get => Get<string>("FunctionText"); }
        public virtual bool? MayRead { get => Get<bool?>("MayRead"); }
        public virtual string Name { get => Get<string>("Name"); }
        public virtual ObjectSize ObjectSize { get => Get<ObjectSize>("ObjectSize"); }
        public virtual Priority Priority { get => Get<Priority>("Priority"); }
        public virtual bool ReadFlag { get => Get<bool>("ReadFlag"); }
        public virtual bool ReadFlagLocked { get => Get<bool>("ReadFlagLocked"); }
        public virtual bool ReadOnInitFlag { get => Get<bool>("ReadOnInitFlag"); }
        public virtual bool ReadOnInitFlagLocked { get => Get<bool>("ReadOnInitFlagLocked"); }
        public virtual string Text { get => Get<string>("Text"); }
        public virtual bool TransmitFlag { get => Get<bool>("TransmitFlag"); }
        public virtual bool TransmitFlagLocked { get => Get<bool>("TransmitFlagLocked"); }
        public virtual bool UpdateFlag { get => Get<bool>("UpdateFlag"); }
        public virtual bool UpdateFlagLocked { get => Get<bool>("UpdateFlagLocked"); }
        public virtual bool WriteFlag { get => Get<bool>("WriteFlag"); }
        public virtual bool WriteFlagLocked { get => Get<bool>("WriteFlagLocked"); }
        internal ComObjectBase() { }
    }

    public sealed partial class ComObjectCollection : DomCollection, IEnumerable<ComObject>, IEnumerable
    {
        public IEnumerator<ComObject> GetEnumerator() => Each<ComObject>();
        public ComObject this[int index] { get => At<ComObject>(index); }
        public ComObject this[string name] { get => Keyed<ComObject>("name", name); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ModuleDef ParentModuleDef { get => Up<ModuleDef>(); }
        internal ComObjectCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ComObjectRef : DomObject
    {
        public ComObject ComObject { get => Ref<ComObject>("RefId"); }
        public ComObjectSecurityRequirements ComObjectSecurity { get => Get<ComObjectSecurityRequirements>("SecurityRequired"); }
        public bool CommunicationFlag { get => Get<bool>("CommunicationFlag", true); }
        public string FunctionText { get => Get<string>("FunctionText"); }
        public bool? MayRead { get => Get<bool?>("MayRead"); }
        public string Name { get => Get<string>("Name"); }
        public ObjectSize ObjectSize { get => Get<ObjectSize>("ObjectSize"); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ComObjectRefCollection ParentCollection { get => Within<ComObjectRefCollection>(); }
        public ModuleDef ParentModuleDef { get => Up<ModuleDef>(); }
        public Priority Priority { get => Get<Priority>("Priority"); }
        public bool ReadFlag { get => Get<bool>("ReadFlag"); }
        public bool ReadFlagLocked { get => Get<bool>("ReadFlagLocked"); }
        public bool ReadOnInitFlag { get => Get<bool>("ReadOnInitFlag"); }
        public bool ReadOnInitFlagLocked { get => Get<bool>("ReadOnInitFlagLocked"); }
        public string Semantics { get => Get<string>("Semantics"); }
        public string Tag { get => Get<string>("Tag"); }
        public string Text { get => Get<string>("Text"); }
        public bool TransmitFlag { get => Get<bool>("TransmitFlag"); }
        public bool TransmitFlagLocked { get => Get<bool>("TransmitFlagLocked"); }
        public bool UpdateFlag { get => Get<bool>("UpdateFlag"); }
        public bool UpdateFlagLocked { get => Get<bool>("UpdateFlagLocked"); }
        public bool WriteFlag { get => Get<bool>("WriteFlag"); }
        public bool WriteFlagLocked { get => Get<bool>("WriteFlagLocked"); }
        internal ComObjectRef() { }
    }

    public sealed partial class ComObjectRefCollection : DomCollection, IEnumerable<ComObjectRef>, IEnumerable
    {
        public IEnumerator<ComObjectRef> GetEnumerator() => Each<ComObjectRef>();
        public ComObjectRef this[int index] { get => At<ComObjectRef>(index); }
        public ComObjectRef this[string name] { get => Keyed<ComObjectRef>("name", name); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ModuleDef ParentModuleDef { get => Up<ModuleDef>(); }
        internal ComObjectRefCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class Hardware : DomObject
    {
        public override string ToString() => base.ToString();
        public float BusCurrent { get => Get<float>("BusCurrent"); }
        public Hardware2ProgramCollection Hardware2Programs { get => Items<Hardware2ProgramCollection>("Hardware2Programs/Hardware2Program"); }
        public bool HasApplicationProgram { get => Get<bool>("HasApplicationProgram"); }
        public bool HasApplicationProgram2 { get => Get<bool>("HasApplicationProgram2"); }
        public bool HasIndividualAddress { get => Get<bool>("HasIndividualAddress"); }
        public bool IsAccessory { get => Get<bool>("IsAccessory"); }
        public bool IsCable { get => Get<bool>("IsCable"); }
        public bool IsChoke { get => Get<bool>("IsChoke"); }
        public bool IsCoupler { get => Get<bool>("IsCoupler"); }
        public bool IsIpEnabled { get => Get<bool>("IsIPEnabled"); }
        public bool IsPowerLineRepeater { get => Get<bool>("IsPowerLineRepeater"); }
        public bool IsPowerLineSignalFilter { get => Get<bool>("IsPowerLineSignalFilter"); }
        public bool IsPowerSupply { get => Get<bool>("IsPowerSupply"); }
        public bool IsRFRetransmitter { get => Get<bool>("IsRFRetransmitter"); }
        public string Name { get => Get<string>("Name"); }
        public bool NoDownloadWithoutPlugIn { get => Get<bool>("NoDownloadWithoutPlugin"); }
        public ushort NonRegRelevantDataVersion { get => Get<ushort>("NonRegRelevantDataVersion"); }
        public Manufacturer OriginalManufacturer { get => Ref<Manufacturer>("OriginalManufacturer"); }
        public Manufacturer Parent { get => Up<Manufacturer>(); }
        public HardwareCollection ParentCollection { get => Within<HardwareCollection>(); }
        public ProductCollection Products { get => Items<ProductCollection>("Products/Product"); }
        public string SerialNumber { get => Get<string>("SerialNumber"); }
        public ushort VersionNumber { get => Get<ushort>("VersionNumber"); }
        internal Hardware() { }
    }

    public sealed partial class Hardware2Program : DomObject
    {
        public override string ToString() => base.ToString();
        public byte[] CheckSums { get => Get<byte[]>("CheckSums"); }
        public bool IsSecurityProxy { get => Get<bool>("IsSecurityProxy"); }
        public bool IsSegmentCoupler { get => Get<bool>("IsSegmentCoupler"); }
        public byte[] LoadedImage { get => Get<byte[]>("LoadedImage"); }
        public bool NoDownloadWithoutPlugin { get => Get<bool>("NoDownloadWithoutPlugin"); }
        public Hardware Parent { get => Up<Hardware>(); }
        public Hardware2ProgramCollection ParentCollection { get => Within<Hardware2ProgramCollection>(); }
        public bool RequiresReImport { get => Get<bool>("RequiresReImport"); }
        public RFRxCapabilities? RfRxCapabilities { get => Get<RFRxCapabilities?>("RfRxCapabilities"); }
        public RFTxCapabilities? RfTxCapabilities { get => Get<RFTxCapabilities?>("RfTxCapabilities"); }
        public bool RuntimeUnidirectional { get => Get<bool>("RuntimeUnidirectional"); }
        internal Hardware2Program() { }
    }

    public sealed partial class Hardware2ProgramCollection : DomCollection, IEnumerable<Hardware2Program>, IEnumerable
    {
        public IEnumerator<Hardware2Program> GetEnumerator() => Each<Hardware2Program>();
        public Hardware2Program this[int index] { get => At<Hardware2Program>(index); }
        public Hardware Parent { get => Up<Hardware>(); }
        internal Hardware2ProgramCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class HardwareCollection : DomCollection, IEnumerable<Hardware>, IEnumerable
    {
        public IEnumerator<Hardware> GetEnumerator() => Each<Hardware>();
        public Hardware this[int index] { get => At<Hardware>(index); }
        public Hardware this[string name] { get => Keyed<Hardware>("name", name); }
        public Manufacturer Parent { get => Up<Manufacturer>(); }
        internal HardwareCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public partial class IoTPointParameter : Parameter
    {
        internal IoTPointParameter() { }
    }

    public sealed partial class Manufacturer : DomObject
    {
        public CultureInfo DefaultLanguage { get => Get<CultureInfo>("DefaultLanguage"); }
        public ushort KnxManufacturerId { get => Get<ushort>("KnxManufacturerId"); }
        public string Name { get => Get<string>("Name"); }
        public string OrderNumberFormattingScript { get => Get<string>("OrderNumberFormattingScript"); }
        public Root Parent { get => Up<Root>(); }
        public ManufacturerCollection ParentCollection { get => Within<ManufacturerCollection>(); }
        internal Manufacturer() { }
    }

    public sealed partial class ManufacturerCollection : DomCollection, IEnumerable<Manufacturer>, IEnumerable
    {
        public IEnumerator<Manufacturer> GetEnumerator() => Each<Manufacturer>();
        public Manufacturer this[int index] { get => At<Manufacturer>(index); }
        public Manufacturer this[string name] { get => Keyed<Manufacturer>("name", name); }
        public Manufacturer this[uint knxManufacturerId] { get => Keyed<Manufacturer>("knxManufacturerId", knxManufacturerId); }
        public Root Parent { get => Up<Root>(); }
        internal ManufacturerCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public partial class MemoryParameter : Parameter
    {
        public string BaseOffset { get => Get<string>("Memory/BaseOffset"); }
        public byte BitOffset { get => Get<byte>("Memory/BitOffset"); }
        public ApplicationSegment CodeSegment { get => Ref<ApplicationSegment>("Memory/CodeSegment"); }
        public uint Offset { get => Get<uint>("Memory/Offset"); }
        internal MemoryParameter() { }
    }

    public enum ModuleArgumentType
    {
        Numeric = 0,
        Text = 1,
    }

    public partial class ModuleDef : DomObject
    {
        public override string ToString() => base.ToString();
        public ComObjectRefCollection ComObjectRefs { get => Items<ComObjectRefCollection>("Static/ComObjectRefs/ComObjectRef"); }
        public ComObjectCollection ComObjects { get => Items<ComObjectCollection>("Static/ComObjects/ComObject"); }
        public virtual string Name { get => Get<string>("Name"); }
        public ParameterCalculationCollection ParameterCalculations { get => Items<ParameterCalculationCollection>("Static/ParameterCalculations/ParameterCalculation"); }
        public ParameterRefCollection ParameterRefs { get => Items<ParameterRefCollection>("Static/ParameterRefs/ParameterRef"); }
        public ParameterValidationCollection ParameterValidations { get => Items<ParameterValidationCollection>("Static/ParameterValidations/ParameterValidation"); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ModuleDefCollection ParentCollection { get => Within<ModuleDefCollection>(); }
        public ModuleDef ParentModuleDefinition { get => Up<ModuleDef>(); }
        public ModuleDefCollection SubModuleDefs { get => Items<ModuleDefCollection>("SubModuleDefs/ModuleDef"); }
        internal ModuleDef() { }
    }

    public partial class ModuleDefCollection : DomCollection, IEnumerable<ModuleDef>, IEnumerable
    {
        public IEnumerator<ModuleDef> GetEnumerator() => Each<ModuleDef>();
        public ModuleDef this[int index] { get => At<ModuleDef>(index); }
        public ModuleDef this[string name] { get => Keyed<ModuleDef>("name", name); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ModuleDef ParentModuleDef { get => Up<ModuleDef>(); }
        internal ModuleDefCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public partial class Parameter : DomObject
    {
        public override string ToString() => base.ToString();
        public virtual Access Access { get => Get<Access>("Access", Access.ReadWrite); }
        public string BaseValue { get => Get<string>("BaseValue"); }
        public virtual bool LegacyPatchAlways { get => Get<bool>("LegacyPatchAlways"); }
        public string Name { get => Get<string>("Name"); }
        public virtual ParameterType ParameterType { get => Ref<ParameterType>("ParameterType"); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ParameterCollection ParentCollection { get => Within<ParameterCollection>(); }
        public ModuleDef ParentModuleDef { get => Up<ModuleDef>(); }
        public virtual string SuffixText { get => Get<string>("SuffixText"); }
        public virtual string Text { get => Get<string>("Text"); }
        internal Parameter() { }
    }

    public sealed partial class ParameterCalculation : DomObject
    {
        public override string ToString() => base.ToString();
        public string LRTransformation { get => Get<string>("LRTransformation"); }
        public string LRTransformationFunc { get => Get<string>("LRTransformationFunc"); }
        public string LRTransformationParameters { get => Get<string>("LRTransformationParameters"); }
        public string Language { get => Get<string>("Language"); }
        public string Name { get => Get<string>("Name"); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ParameterCalculationCollection ParentCollection { get => Within<ParameterCalculationCollection>(); }
        public ModuleDef ParentModuleDef { get => Up<ModuleDef>(); }
        public string RLTransformation { get => Get<string>("RLTransformation"); }
        public string RLTransformationFunc { get => Get<string>("RLTransformationFunc"); }
        public string RLTransformationParameters { get => Get<string>("RLTransformationParameters"); }
        internal ParameterCalculation() { }
    }

    public sealed partial class ParameterCalculationCollection : DomCollection, IEnumerable<ParameterCalculation>, IEnumerable
    {
        public IEnumerator<ParameterCalculation> GetEnumerator() => Each<ParameterCalculation>();
        public ParameterCalculation this[int index] { get => At<ParameterCalculation>(index); }
        public ParameterCalculation this[string name] { get => Keyed<ParameterCalculation>("name", name); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ModuleDef ParentModuleDef { get => Up<ModuleDef>(); }
        internal ParameterCalculationCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ParameterCollection : DomCollection, IEnumerable<Parameter>, IEnumerable
    {
        public IEnumerator<Parameter> GetEnumerator() => Each<Parameter>();
        public Parameter this[int index] { get => At<Parameter>(index); }
        public Parameter this[string name] { get => Keyed<Parameter>("name", name); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ModuleDef ParentModuleDef { get => Up<ModuleDef>(); }
        internal ParameterCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ParameterRef : DomObject
    {
        public Access Access { get => Get<Access>("Access", Access.ReadWrite); }
        public bool CustomerAdjustable { get => Get<bool>("CustomerAdjustable"); }
        public int DisplayOrder { get => Get<int>("DisplayOrder"); }
        public string Name { get => Get<string>("Name"); }
        public Parameter Parameter { get => Ref<Parameter>("RefId"); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ParameterRefCollection ParentCollection { get => Within<ParameterRefCollection>(); }
        public ModuleDef ParentModuleDef { get => Up<ModuleDef>(); }
        public string Semantics { get => Get<string>("Semantics"); }
        public string SuffixText { get => Get<string>("SuffixText"); }
        public string Tag { get => Get<string>("Tag"); }
        public string Text { get => Get<string>("Text"); }
        internal ParameterRef() { }
    }

    public sealed partial class ParameterRefCollection : DomCollection, IEnumerable<ParameterRef>, IEnumerable
    {
        public IEnumerator<ParameterRef> GetEnumerator() => Each<ParameterRef>();
        public ParameterRef this[int index] { get => At<ParameterRef>(index); }
        public ParameterRef this[string name] { get => Keyed<ParameterRef>("name", name); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ModuleDef ParentModuleDef { get => Up<ModuleDef>(); }
        internal ParameterRefCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public abstract partial class ParameterType : DomObject
    {
        public string InternalDescription { get => Get<string>("InternalDescription"); }
        public string Name { get => Get<string>("Name"); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ParameterTypeCollection ParentCollection { get => Within<ParameterTypeCollection>(); }
        internal ParameterType() { }
    }

    public sealed partial class ParameterTypeCollection : DomCollection, IEnumerable<ParameterType>, IEnumerable
    {
        public IEnumerator<ParameterType> GetEnumerator() => Each<ParameterType>();
        public ParameterType this[int index] { get => At<ParameterType>(index); }
        public ParameterType this[string name] { get => Keyed<ParameterType>("name", name); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        internal ParameterTypeCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ParameterTypeColor : ParameterType
    {
        public ColorSpace Space { get => Get<ColorSpace>("TypeColor/Space"); }
        internal ParameterTypeColor() { }
    }

    public sealed partial class ParameterTypeDate : ParameterType
    {
        public bool DisplayTheYear { get => Get<bool>("TypeDate/DisplayTheYear", true); }
        internal ParameterTypeDate() { }
    }

    public sealed partial class ParameterTypeFloat : ParameterType
    {
        public string DisplayFormat { get => Get<string>("TypeFloat/DisplayFormat"); }
        public double? Increment { get => Get<double?>("TypeFloat/Increment"); }
        public double MaxInclusive { get => Get<double>("TypeFloat/maxInclusive"); }
        public double MinInclusive { get => Get<double>("TypeFloat/minInclusive"); }
        public UiHint UiHint { get => Get<UiHint>("TypeFloat/UIHint"); }
        internal ParameterTypeFloat() { }
    }

    public sealed partial class ParameterTypeIPAddress : ParameterType
    {
        public IPAddressTypes AddressType { get => Get<IPAddressTypes>("TypeIPAddress/AddressType"); }
        public IPAddressVersions Version { get => Get<IPAddressVersions>("TypeIPAddress/Version"); }
        internal ParameterTypeIPAddress() { }
    }

    public sealed partial class ParameterTypeNone : ParameterType
    {
        internal ParameterTypeNone() { }
    }

    public sealed partial class ParameterTypeNumber : ParameterType
    {
        public long Increment { get => Get<long>("TypeNumber/Increment", 1L); }
        public long MaxInclusive { get => Get<long>("TypeNumber/maxInclusive"); }
        public long MinInclusive { get => Get<long>("TypeNumber/minInclusive"); }
        public NumberTypes NumberType { get => Get<NumberTypes>("TypeNumber/Type"); }
        public uint SizeInBit { get => Get<uint>("TypeNumber/SizeInBit"); }
        public UiHint UiHint { get => Get<UiHint>("TypeNumber/UIHint"); }
        internal ParameterTypeNumber() { }
    }

    public partial class ParameterTypePicture : ParameterType
    {
        public Baggage Baggage { get => Ref<Baggage>("TypePicture/RefId"); }
        public HorizontalAlignment HorizontalAlignment { get => Get<HorizontalAlignment>("TypePicture/HorizontalAlignment"); }
        internal ParameterTypePicture() { }
    }

    public sealed partial class ParameterTypeRaw : ParameterType
    {
        internal ParameterTypeRaw() { }
    }

    public sealed partial class ParameterTypeRestriction : ParameterType
    {
        public BaseTypes BaseType { get => Get<BaseTypes>("TypeRestriction/Base"); }
        public TypeRestrictionEnumerationCollection Enumerations { get => Items<TypeRestrictionEnumerationCollection>("TypeRestriction/Enumeration"); }
        public long SizeInBit { get => Get<long>("TypeRestriction/SizeInBit"); }
        internal ParameterTypeRestriction() { }
    }

    public sealed partial class ParameterTypeText : ParameterType
    {
        public string Pattern { get => Get<string>("TypeText/Pattern"); }
        public long SizeInBit { get => Get<long>("TypeText/SizeInBit"); }
        internal ParameterTypeText() { }
    }

    public sealed partial class ParameterTypeTime : ParameterType
    {
        public long MaxInclusive { get => Get<long>("TypeTime/maxInclusive"); }
        public long MinInclusive { get => Get<long>("TypeTime/minInclusive"); }
        public uint SizeInBit { get => Get<uint>("TypeTime/SizeInBit"); }
        public TimeUnits TimeUnit { get => Get<TimeUnits>("TypeTime/Unit"); }
        public UiHint UiHint { get => Get<UiHint>("TypeTime/UIHint"); }
        internal ParameterTypeTime() { }
    }

    public sealed partial class ParameterUnionCollection : DomCollection, IEnumerable<Union>, IEnumerable
    {
        public IEnumerator<Union> GetEnumerator() => Each<Union>();
        public Union this[int index] { get => At<Union>(index); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ModuleDef ParentModuleDef { get => Up<ModuleDef>(); }
        internal ParameterUnionCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ParameterValidation : DomObject
    {
        public override string ToString() => base.ToString();
        public string Name { get => Get<string>("Name"); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ParameterValidationCollection ParentCollection { get => Within<ParameterValidationCollection>(); }
        public ModuleDef ParentModuleDef { get => Up<ModuleDef>(); }
        public string ValidationFunc { get => Get<string>("ValidationFunc"); }
        public string ValidationParameters { get => Get<string>("ValidationParameters"); }
        internal ParameterValidation() { }
    }

    public sealed partial class ParameterValidationCollection : DomCollection, IEnumerable<ParameterValidation>, IEnumerable
    {
        public IEnumerator<ParameterValidation> GetEnumerator() => Each<ParameterValidation>();
        public ParameterValidation this[int index] { get => At<ParameterValidation>(index); }
        public ParameterValidation this[string name] { get => Keyed<ParameterValidation>("name", name); }
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ModuleDef ParentModuleDef { get => Up<ModuleDef>(); }
        internal ParameterValidationCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class Product : DomObject
    {
        public override string ToString() => base.ToString();
        public CultureInfo DefaultLanguage { get => Get<CultureInfo>("DefaultLanguage"); }
        public bool IsRailMounted { get => Get<bool>("IsRailMounted"); }
        public ushort NonRegRelevantDataVersion { get => Get<ushort>("NonRegRelevantDataVersion"); }
        public string OrderNumber { get => Get<string>("OrderNumber"); }
        public Hardware Parent { get => Up<Hardware>(); }
        public ProductCollection ParentCollection { get => Within<ProductCollection>(); }
        public ProductAttributeCollection ProductAttributes { get => Items<ProductAttributeCollection>("Attributes/Attribute"); }
        public ProductBaggageCollection ProductBaggages { get => Items<ProductBaggageCollection>("Baggages/Baggage"); }
        public string Text { get => Get<string>("Text"); }
        public string VisibleDescription { get => Get<string>("VisibleDescription"); }
        public float WidthInMillimeter { get => Get<float>("WidthInMillimeter"); }
        internal Product() { }
    }

    public sealed partial class ProductAttribute : DomObject
    {
        public override string ToString() => base.ToString();
        public string Name { get => Get<string>("Name"); }
        public Product Parent { get => Up<Product>(); }
        public ProductAttributeCollection ParentCollection { get => Within<ProductAttributeCollection>(); }
        public string Value { get => Get<string>("Value"); }
        internal ProductAttribute() { }
    }

    public sealed partial class ProductAttributeCollection : DomCollection, IEnumerable<ProductAttribute>, IEnumerable
    {
        public IEnumerator<ProductAttribute> GetEnumerator() => Each<ProductAttribute>();
        public ProductAttribute this[int index] { get => At<ProductAttribute>(index); }
        public ProductAttribute this[string name] { get => Keyed<ProductAttribute>("name", name); }
        public Product Parent { get => Up<Product>(); }
        internal ProductAttributeCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ProductBaggage : DomObject
    {
        public override string ToString() => base.ToString();
        public Product Parent { get => Up<Product>(); }
        public ProductBaggageCollection ParentCollection { get => Within<ProductBaggageCollection>(); }
        internal ProductBaggage() { }
    }

    public sealed partial class ProductBaggageCollection : DomCollection, IEnumerable<ProductBaggage>, IEnumerable
    {
        public IEnumerator<ProductBaggage> GetEnumerator() => Each<ProductBaggage>();
        public ProductBaggage this[int index] { get => At<ProductBaggage>(index); }
        internal ProductBaggageCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ProductCollection : DomCollection, IEnumerable<Product>, IEnumerable
    {
        public IEnumerator<Product> GetEnumerator() => Each<Product>();
        public Product this[int index] { get => At<Product>(index); }
        public Product this[string orderNumber] { get => Keyed<Product>("orderNumber", orderNumber); }
        public Hardware Parent { get => Up<Hardware>(); }
        internal ProductCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class PropertyParameter : Parameter
    {
        public string BaseIndex { get => Get<string>("Property/BaseIndex"); }
        public string BaseOccurrence { get => Get<string>("Property/BaseOccurrence"); }
        public string BaseOffset { get => Get<string>("Property/BaseOffset"); }
        public byte? ObjectIndex { get => Get<byte?>("Property/ObjectIndex"); }
        public ushort? ObjectType { get => Get<ushort?>("Property/ObjectType"); }
        public byte Occurrence { get => Get<byte>("Property/Occurrence"); }
        public byte PropertyBitOffset { get => Get<byte>("Property/BitOffset"); }
        public byte PropertyId { get => Get<byte>("Property/PropertyId"); }
        public uint PropertyOffset { get => Get<uint>("Property/Offset"); }
        internal PropertyParameter() { }
    }

    public sealed partial class RegistrationInfo
    {
        public string OriginalRegistrationNumber { get => Get<string>("OriginalRegistrationNumber"); }
        public DateTime? RegistrationDate { get => Get<DateTime?>("RegistrationDate"); }
        public string RegistrationKey { get => Get<string>("RegistrationKey"); }
        public string RegistrationNumber { get => Get<string>("RegistrationNumber"); }
        public byte[] RegistrationSignature { get => Get<byte[]>("RegistrationSignature"); }
        public RegistrationStatus RegistrationStatus { get => Get<RegistrationStatus>("RegistrationStatus"); }
        internal RegistrationInfo() { }
    }

    public sealed partial class TypeRestrictionEnumeration : DomObject
    {
        public override string ToString() => base.ToString();
        public byte[] BinaryValue { get => Get<byte[]>("BinaryValue"); }
        public int DisplayOrder { get => Get<int>("DisplayOrder"); }
        public ParameterTypeRestriction Parent { get => Up<ParameterTypeRestriction>(); }
        public string Text { get => Get<string>("Text"); }
        public uint Value { get => Get<uint>("Value"); }
        internal TypeRestrictionEnumeration() { }
    }

    public sealed partial class TypeRestrictionEnumerationCollection : DomCollection, IEnumerable<TypeRestrictionEnumeration>, IEnumerable
    {
        public IEnumerator<TypeRestrictionEnumeration> GetEnumerator() => Each<TypeRestrictionEnumeration>();
        public TypeRestrictionEnumeration this[int index] { get => At<TypeRestrictionEnumeration>(index); }
        public ParameterTypeRestriction Parent { get => Up<ParameterTypeRestriction>(); }
        internal TypeRestrictionEnumerationCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class Union : DomObject
    {
        public ApplicationProgram Parent { get => Up<ApplicationProgram>(); }
        public ParameterUnionCollection ParentCollection { get => Within<ParameterUnionCollection>(); }
        public uint SizeInBit { get => Get<uint>("SizeInBit"); }
        public ParameterCollection UnionParameters { get => Items<ParameterCollection>("Parameter"); }
        internal Union() { }
    }

    public sealed partial class UnionMemoryParameter : Parameter
    {
        public string BaseOffset { get => Get<string>("../Memory/BaseOffset"); }
        public byte BitOffset { get => Get<byte>("../Memory/BitOffset"); }
        public ApplicationSegment CodeSegment { get => Ref<ApplicationSegment>("../Memory/CodeSegment"); }
        public bool DefaultUnionParameter { get => Get<bool>("DefaultUnionParameter"); }
        public uint Offset { get => Get<uint>("../Memory/Offset"); }
        public Union Parent { get => Up<Union>(); }
        public ParameterUnionCollection ParentCollection { get => Within<ParameterUnionCollection>(); }
        public byte UnionBitOffset { get => Get<byte>("BitOffset"); }
        public uint UnionOffset { get => Get<uint>("Offset"); }
        internal UnionMemoryParameter() { }
    }

    public sealed partial class UnionPropertyParameter : Parameter
    {
        public string BaseIndex { get => Get<string>("../Property/BaseIndex"); }
        public string BaseOccurrence { get => Get<string>("../Property/BaseOccurrence"); }
        public string BaseOffset { get => Get<string>("../Property/BaseOffset"); }
        public bool DefaultUnionParameter { get => Get<bool>("DefaultUnionParameter"); }
        public byte? ObjectIndex { get => Get<byte?>("../Property/ObjectIndex"); }
        public ushort? ObjectType { get => Get<ushort?>("../Property/ObjectType"); }
        public byte Occurrence { get => Get<byte>("../Property/Occurrence"); }
        public ParameterType ParameterType { get => Ref<ParameterType>("ParameterType"); }
        public Union Parent { get => Up<Union>(); }
        public ParameterUnionCollection ParentCollection { get => Within<ParameterUnionCollection>(); }
        public byte PropertyBitOffset { get => Get<byte>("../Property/BitOffset"); }
        public byte PropertyId { get => Get<byte>("../Property/PropertyId"); }
        public uint PropertyOffset { get => Get<uint>("../Property/Offset"); }
        public byte UnionBitOffset { get => Get<byte>("BitOffset"); }
        public uint UnionOffset { get => Get<uint>("Offset"); }
        internal UnionPropertyParameter() { }
    }

    public sealed partial class ValidationParameter
    {
        public string AliasName { get => Get<string>("AliasName"); }
        public ParameterRef ParameterRef { get => Ref<ParameterRef>("RefId"); }
        internal ValidationParameter() { }
    }
}

namespace Knx.Ets.Sdk.Project
{
    public sealed partial class AddinData : ProjectRelatedObject
    {
        public string AddinId { get => Get<string>("AddinId"); }
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        internal AddinData() { }
    }

    public sealed partial class AddinDataCollection : DomCollection, IEnumerable<AddinData>, IEnumerable
    {
        public void Delete(AddinData addinData) => Remove(addinData);
        public IEnumerator<AddinData> GetEnumerator() => Each<AddinData>();
        public AddinData this[int index] { get => At<AddinData>(index); }
        public AddinData this[string name] { get => Keyed<AddinData>("name", name); }
        public Project Parent { get => Up<Project>(); }
        internal AddinDataCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class AdditionalDeviceAddressCollection : DomObject, IEnumerable<ushort>, IEnumerable
    {
        public Device Parent { get => Up<Device>(); }
        internal AdditionalDeviceAddressCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class AdditionalDeviceAddressInfo : ProjectRelatedObject
    {
        public ushort Address { get => Get<ushort>("Address"); set => Set("Address", value); }
        public string Comment { get => Get<string>("Comment"); set => Set("Comment", value); }
        public string Description { get => Get<string>("Description"); set => Set("Description", value); }
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        public AdditionalDeviceAddressInfoCollection ParentCollection { get => Within<AdditionalDeviceAddressInfoCollection>(); }
        internal AdditionalDeviceAddressInfo() { }
    }

    public sealed partial class AdditionalDeviceAddressInfoCollection : DomCollection, IEnumerable<AdditionalDeviceAddressInfo>, IEnumerable
    {
        public IEnumerator<AdditionalDeviceAddressInfo> GetEnumerator() => Each<AdditionalDeviceAddressInfo>();
        public AdditionalDeviceAddressInfo this[int index] { get => At<AdditionalDeviceAddressInfo>(index); }
        public Device Parent { get => Up<Device>(); }
        internal AdditionalDeviceAddressInfoCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class Area : ProjectRelatedObjectWithPuid
    {
        public ushort Address { get => Get<ushort>("Address"); set => Set("Address", value); }
        public string Comment { get => Get<string>("Comment"); set => Set("Comment", value); }
        public CompletionStatus CompletionStatus { get => Get<CompletionStatus>("CompletionStatus"); set => Set("CompletionStatus", value); }
        public string Description { get => Get<string>("Description"); set => Set("Description", value); }
        public LineCollection Lines { get => Items<LineCollection>("Line"); }
        public static ushort MaxNameLength { get => 255; }
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        public Installation Parent { get => Up<Installation>(); }
        public AreaCollection ParentCollection { get => Within<AreaCollection>(); }
        internal Area() { }
    }

    public sealed partial class AreaCollection : DomCollection, IEnumerable<Area>, IEnumerable
    {
        public void Delete(Area area) => Remove(area);
        public void Delete(IEnumerable<Area> areas) => Remove(areas);
        public IEnumerator<Area> GetEnumerator() => Each<Area>();
        public Area this[int index] { get => At<Area>(index); }
        public Area this[ushort address] { get => Keyed<Area>("address", address); }
        public Installation Parent { get => Up<Installation>(); }
        internal AreaCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class BuildingFunction : ProjectRelatedObjectWithPuid
    {
        public string Comment { get => Get<string>("Comment"); set => Set("Comment", value); }
        public CompletionStatus CompletionStatus { get => Get<CompletionStatus>("CompletionStatus"); set => Set("CompletionStatus", value); }
        public string Context { get => Get<string>("Context"); set => Set("Context", value); }
        public GroupRange DefaultGroupRange { get => Ref<GroupRange>("DefaultGroupRange"); set => SetRef("DefaultGroupRange", value); }
        public string Description { get => Get<string>("Description"); set => Set("Description", value); }
        public FunctionType FunctionType { get => Ref<FunctionType>("Type"); set => SetRef("Type", value); }
        public GroupAddressRefCollection GroupAddressRefs { get => Items<GroupAddressRefCollection>("GroupAddressRef"); }
        public static int MaxNameLength { get => 255; }
        public static int MaxNumberLength { get => 20; }
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        public string Number { get => Get<string>("Number"); set => Set("Number", value); }
        public DomObject Parent { get => Up<DomObject>(); }
        public BuildingPart ParentBuildingPart { get => Up<BuildingPart>(); }
        public DomCollection ParentCollection { get => Within<DomCollection>(); }
        internal BuildingFunction() { }
    }

    public sealed partial class BuildingFunctionCollection : DomCollection, IEnumerable<BuildingFunction>, IEnumerable
    {
        public void Delete(IEnumerable<BuildingFunction> buildingFunctions) => Remove(buildingFunctions);
        public IEnumerator<BuildingFunction> GetEnumerator() => Each<BuildingFunction>();
        public BuildingFunction this[int index] { get => At<BuildingFunction>(index); }
        public BuildingFunction this[string name] { get => Keyed<BuildingFunction>("name", name); }
        public BuildingPart Parent { get => Up<BuildingPart>(); }
        internal BuildingFunctionCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class BuildingPart : ProjectRelatedObjectWithPuid
    {
        public BuildingFunctionCollection BuildingFunctions { get => Items<BuildingFunctionCollection>("Function"); }
        public BuildingPartCollection BuildingParts { get => Items<BuildingPartCollection>("Space|BuildingPart"); }
        public string Comment { get => Get<string>("Comment"); set => Set("Comment", value); }
        public CompletionStatus CompletionStatus { get => Get<CompletionStatus>("CompletionStatus"); set => Set("CompletionStatus", value); }
        public string Context { get => Get<string>("Context"); set => Set("Context", value); }
        public Line CurrentLine { get => Ref<Line>("DefaultLine"); set => SetRef("DefaultLine", value); }
        public string Description { get => Get<string>("Description"); set => Set("Description", value); }
        public static uint MaxNameLength { get => 255; }
        public static uint MaxNumberLength { get => 20; }
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        public string Number { get => Get<string>("Number"); set => Set("Number", value); }
        public DomObject Parent { get => Up<DomObject>(); }
        public BuildingPart ParentBuildingPart { get => Up<BuildingPart>(); }
        public DomCollection ParentCollection { get => Within<DomCollection>(); }
        public SpaceUsage Usage { get => Ref<SpaceUsage>("Usage"); set => SetRef("Usage", value); }
        internal BuildingPart() { }
    }

    public sealed partial class BuildingPartCollection : DomCollection, IEnumerable<BuildingPart>, IEnumerable
    {
        public void Delete(BuildingPart buildingPart) => Remove(buildingPart);
        public void Delete(IEnumerable<BuildingPart> buildingParts) => Remove(buildingParts);
        public IEnumerator<BuildingPart> GetEnumerator() => Each<BuildingPart>();
        public BuildingPart this[int index] { get => At<BuildingPart>(index); }
        public BuildingPart this[string name] { get => Keyed<BuildingPart>("name", name); }
        public DomObject Parent { get => Up<DomObject>(); }
        public BuildingPart ParentBuildingPart { get => Up<BuildingPart>(); }
        public Installation ParentInstallation { get => Up<Installation>(); }
        internal BuildingPartCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class BusInterface : ProjectRelatedObject
    {
        public string Comment { get => Get<string>("Comment"); set => Set("Comment", value); }
        public string Description { get => Get<string>("Description"); set => Set("Description", value); }
        public bool IsSecureEnabled { get => Get<bool>("IsSecureEnabled"); set => Set("IsSecureEnabled", value); }
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        public string Password { get => Get<string>("Password"); set => Set("Password", value); }
        public byte[] PasswordHash { get => Get<byte[]>("PasswordHash"); }
        internal BusInterface() { }
    }

    public sealed partial class BusInterfaceCollection : DomCollection, IEnumerable<BusInterface>, IEnumerable
    {
        public IEnumerator<BusInterface> GetEnumerator() => Each<BusInterface>();
        public BusInterface this[byte addressIndex] { get => Keyed<BusInterface>("addressIndex", addressIndex); }
        public BusInterface this[int index] { get => At<BusInterface>(index); }
        public Device Parent { get => Up<Device>(); }
        internal BusInterfaceCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class BusInterfaceConnector : ProjectRelatedObject
    {
        public string GroupAddressRefId { get => Get<string>("GroupAddressRefId"); }
        internal BusInterfaceConnector() { }
    }

    public sealed partial class BusInterfaceConnectorCollection : DomCollection, IEnumerable<BusInterfaceConnector>, IEnumerable
    {
        public IEnumerator<BusInterfaceConnector> GetEnumerator() => Each<BusInterfaceConnector>();
        public BusInterface Parent { get => Up<BusInterface>(); }
        internal BusInterfaceConnectorCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class Certificate : ProjectRelatedObject
    {
        public byte[] FDSK { get => Get<byte[]>("FDSK"); }
        public Project Parent { get => Up<Project>(); }
        public CertificateCollection ParentCollection { get => Within<CertificateCollection>(); }
        public byte[] SerialNumber { get => Get<byte[]>("SerialNumber"); }
        internal Certificate() { }
    }

    public sealed partial class CertificateCollection : DomCollection, IEnumerable<Certificate>, IEnumerable
    {
        public void Delete(Certificate certificate) => Remove(certificate);
        public IEnumerator<Certificate> GetEnumerator() => Each<Certificate>();
        public Certificate this[byte[] serialNumber] { get => Keyed<Certificate>("serialNumber", serialNumber); }
        public Certificate this[int index] { get => At<Certificate>(index); }
        public Project Parent { get => Up<Project>(); }
        internal CertificateCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ChannelInstance : ProjectRelatedObject, IGroupObjectTreeElement
    {
        public string ApplicationProgramChannelId { get => Get<string>("RefId"); }
        public string Context { get => Get<string>("Context"); set => Set("Context", value); }
        public string Description { get => Get<string>("Description"); set => Set("Description", value); }
        public static ushort MaxNameLength { get => 255; }
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        public Device Parent { get => Up<Device>(); }
        public ChannelInstanceCollection ParentCollection { get => Within<ChannelInstanceCollection>(); }
        public ModuleInstance ParentModuleInstance { get => Up<ModuleInstance>(); }
        internal ChannelInstance() { }
    }

    public sealed partial class ChannelInstanceCollection : DomCollection, IEnumerable<ChannelInstance>, IEnumerable
    {
        public IEnumerator<ChannelInstance> GetEnumerator() => Each<ChannelInstance>();
        public ChannelInstance this[int index] { get => At<ChannelInstance>(index); }
        public ChannelInstance this[string applicationProgramChannelId] { get => Keyed<ChannelInstance>("applicationProgramChannelId", applicationProgramChannelId); }
        public Device Parent { get => Up<Device>(); }
        public ModuleInstance ParentModuleInstance { get => Up<ModuleInstance>(); }
        internal ChannelInstanceCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ComObjectInstanceRef : ProjectRelatedObjectWithPuid, IGroupObjectTreeElement
    {
        public Device Parent { get => Up<Device>(); }
        internal ComObjectInstanceRef() { }
    }

    public sealed partial class ComObjectInstanceRefCollection : DomCollection, IEnumerable<ComObjectInstanceRef>, IEnumerable
    {
        public IEnumerator<ComObjectInstanceRef> GetEnumerator() => Each<ComObjectInstanceRef>();
        public ComObjectInstanceRef this[int index] { get => At<ComObjectInstanceRef>(index); }
        public ComObjectInstanceRef this[string name] { get => Keyed<ComObjectInstanceRef>("name", name); }
        public Device Parent { get => Up<Device>(); }
        public ModuleInstance ParentModuleInstance { get => Up<ModuleInstance>(); }
        internal ComObjectInstanceRefCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class Connector : ProjectRelatedObject
    {
        public ComObjectInstanceRef Parent { get => Up<ComObjectInstanceRef>(); }
        public ConnectorCollection ParentCollection { get => Within<ConnectorCollection>(); }
        internal Connector() { }
    }

    public sealed partial class ConnectorCollection : DomCollection, IEnumerable<Connector>, IEnumerable
    {
        public IEnumerator<Connector> GetEnumerator() => Each<Connector>();
        public Connector this[int index] { get => At<Connector>(index); }
        public ComObjectInstanceRef Parent { get => Up<ComObjectInstanceRef>(); }
        public Device ParentDevice { get => Up<Device>(); }
        internal ConnectorCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class Device : ProjectRelatedObjectWithPuid
    {
        public AdditionalDeviceAddressInfoCollection AdditionalAddressInfos { get => Items<AdditionalDeviceAddressInfoCollection>("AdditionalAddresses/Address"); }
        public ushort? Address { get => Get<ushort?>("Address"); set => Set("Address", value); }
        public bool ApplicationProgramLoaded { get => Get<bool>("ApplicationProgramLoaded"); set => Set("ApplicationProgramLoaded", value); }
        public DeviceBinaryDataCollection BinaryDatas { get => Items<DeviceBinaryDataCollection>("BinaryData/BinaryData"); }
        public bool Broken { get => Get<bool>("Broken"); }
        public string Comment { get => Get<string>("Comment"); set => Set("Comment", value); }
        public bool CommunicationPartLoaded { get => Get<bool>("CommunicationPartLoaded"); set => Set("CommunicationPartLoaded", value); }
        public CompletionStatus CompletionStatus { get => Get<CompletionStatus>("CompletionStatus"); set => Set("CompletionStatus", value); }
        public string Context { get => Get<string>("Context"); set => Set("Context", value); }
        public string Description { get => Get<string>("Description"); set => Set("Description", value); }
        public string DeviceAuthenticationCode { get => Get<string>("Security/DeviceAuthenticationCode"); }
        public byte[] DeviceAuthenticationCodeHash { get => Get<byte[]>("Security/DeviceAuthenticationCodeHash"); }
        public string DeviceManagementPassword { get => Get<string>("Security/DeviceManagementPassword"); set => Set("Security/DeviceManagementPassword", value); }
        public byte[] DeviceManagementPasswordHash { get => Get<byte[]>("Security/DeviceManagementPasswordHash"); }
        public uint DownloadCounter { get => Get<uint>("DownloadCounter"); set => Set("DownloadCounter", value); }
        public bool IndividualAddressLoaded { get => Get<bool>("IndividualAddressLoaded"); set => Set("IndividualAddressLoaded", value); }
        public string InstallationHints { get => Get<string>("InstallationHints"); set => Set("InstallationHints", value); }
        public bool IsRFRetransmitter { get => Get<bool>("IsRFRetransmitter"); set => Set("IsRFRetransmitter", value); }
        public bool IsReadySlowResender { get => Get<bool>("IsReadySlowResender"); set => Set("IsReadySlowResender", value); }
        public DateTime LastDownload { get => Get<DateTime>("LastDownload"); }
        public DateTime LastModified { get => Get<DateTime>("LastModified"); }
        public ushort LastUsedApduLength { get => Get<ushort>("LastUsedAPDULength"); }
        public byte[] LoadedDeviceAuthenticationCodeHash { get => Get<byte[]>("Security/LoadedDeviceAuthenticationCodeHash"); }
        public byte[] LoadedDeviceManagementPasswordHash { get => Get<byte[]>("Security/LoadedDeviceManagementPasswordHash"); }
        public ushort MaxRoutingApduLength { get => Get<ushort>("ReadMaxRoutingAPDULength"); }
        public bool MediumConfigLoaded { get => Get<bool>("MediumConfigLoaded"); set => Set("MediumConfigLoaded", value); }
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        public bool ParametersLoaded { get => Get<bool>("ParametersLoaded"); set => Set("ParametersLoaded", value); }
        public Installation Parent { get => Up<Installation>(); }
        public DeviceCollection ParentCollection { get => Within<DeviceCollection>(); }
        public ushort ReadMaxApduLength { get => Get<ushort>("ReadMaxAPDULength"); }
        public RfFastAckSlotCollection RfFastAckSlots { get => Items<RfFastAckSlotCollection>("RfFastAckSlots/Slot"); }
        public DateTime? SequenceNumberTimestamp { get => Get<DateTime?>("Security/SequenceNumberTimestamp"); }
        public byte[] SerialNumber { get => Get<byte[]>("SerialNumber"); set => Set("SerialNumber", value); }
        public byte[] ToolKey { get => Get<byte[]>("Security/ToolKey"); }
        public SecurityMode? UnicastBroadcastBlocking { get => Get<SecurityMode?>("UnicastBroadcastBlocking"); set => Set("UnicastBroadcastBlocking", value); }
        internal Device() { }
    }

    public sealed partial class DeviceBinaryData : ProjectRelatedObjectWithPuid
    {
        public bool DoNotCopy { get => Get<bool>("DoNotCopy"); set => Set("DoNotCopy", value); }
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        public Device Parent { get => Up<Device>(); }
        public DeviceBinaryDataCollection ParentCollection { get => Within<DeviceBinaryDataCollection>(); }
        internal DeviceBinaryData() { }
    }

    public sealed partial class DeviceBinaryDataCollection : DomCollection, IEnumerable<DeviceBinaryData>, IEnumerable
    {
        public void Delete(DeviceBinaryData deviceBinaryData) => Remove(deviceBinaryData);
        public IEnumerator<DeviceBinaryData> GetEnumerator() => Each<DeviceBinaryData>();
        public DeviceBinaryData this[int index] { get => At<DeviceBinaryData>(index); }
        public DeviceBinaryData this[string name] { get => Keyed<DeviceBinaryData>("name", name); }
        public Device Parent { get => Up<Device>(); }
        internal DeviceBinaryDataCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class DeviceCollection : DomCollection, IEnumerable<Device>, IEnumerable
    {
        public void Delete(Device device) => Remove(device);
        public void Delete(IEnumerable<Device> devices) => Remove(devices);
        public IEnumerator<Device> GetEnumerator() => Each<Device>();
        public Device this[int index] { get => At<Device>(index); }
        public Device this[ushort individualAddress] { get => Keyed<Device>("individualAddress", individualAddress); }
        public Installation Parent { get => Up<Installation>(); }
        internal DeviceCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class Folder : IGroupObjectTreeElement
    {
        internal Folder() { }
    }

    public sealed partial class GroupAddress : ProjectRelatedObjectWithPuid
    {
        public bool Central { get => Get<bool>("Central"); set => Set("Central", value); }
        public string Comment { get => Get<string>("Comment"); set => Set("Comment", value); }
        public string Context { get => Get<string>("Context"); set => Set("Context", value); }
        public string Description { get => Get<string>("Description"); set => Set("Description", value); }
        public bool Global { get => Get<bool>("Global"); set => Set("Global", value); }
        public byte[] Key { get => Get<byte[]>("Key"); }
        public static uint MaxNameLength { get => 255; }
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        public GroupRange Parent { get => Up<GroupRange>(); }
        public GroupAddressCollection ParentCollection { get => Within<GroupAddressCollection>(); }
        public SecurityMode SecurityMode { get => Get<SecurityMode>("Security"); set => Set("Security", value); }
        internal GroupAddress() { }
    }

    public sealed partial class GroupAddressCollection : DomCollection, IEnumerable<GroupAddress>, IEnumerable
    {
        public void Delete(GroupAddress groupAddress) => Remove(groupAddress);
        public void Delete(IEnumerable<GroupAddress> groupAddresses) => Remove(groupAddresses);
        public IEnumerator<GroupAddress> GetEnumerator() => Each<GroupAddress>();
        public GroupAddress this[int index] { get => At<GroupAddress>(index); }
        public GroupAddress this[ushort address] { get => Keyed<GroupAddress>("address", address); }
        public GroupRange Parent { get => Up<GroupRange>(); }
        internal GroupAddressCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class GroupAddressRef : ProjectRelatedObjectWithPuid
    {
        public string Context { get => Get<string>("Context"); set => Set("Context", value); }
        public GroupAddress GroupAddress { get => Ref<GroupAddress>("RefId"); set => SetRef("RefId", value); }
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        public DomObject Parent { get => Up<DomObject>(); }
        public BuildingFunction ParentBuildingFunction { get => Up<BuildingFunction>(); }
        public DomCollection ParentCollection { get => Within<DomCollection>(); }
        public string Role { get => Get<string>("Role"); set => Set("Role", value); }
        internal GroupAddressRef() { }
    }

    public sealed partial class GroupAddressRefCollection : DomCollection, IEnumerable<GroupAddressRef>, IEnumerable
    {
        public IEnumerator<GroupAddressRef> GetEnumerator() => Each<GroupAddressRef>();
        public GroupAddressRef this[int index] { get => At<GroupAddressRef>(index); }
        public DomObject Parent { get => Up<DomObject>(); }
        public BuildingFunction ParentBuildingFunction { get => Up<BuildingFunction>(); }
        public Installation ParentInstallation { get => Up<Installation>(); }
        internal GroupAddressRefCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class GroupAddressStrategy
    {
        internal GroupAddressStrategy() { }
    }

    public partial class GroupObjectTree
    {
        internal GroupObjectTree() { }
    }

    public sealed partial class GroupRange : ProjectRelatedObjectWithPuid
    {
        public string Comment { get => Get<string>("Comment"); set => Set("Comment", value); }
        public string Description { get => Get<string>("Description"); set => Set("Description", value); }
        public GroupAddressCollection GroupAddresses { get => Items<GroupAddressCollection>("GroupAddress"); }
        public GroupRangeCollection GroupRanges { get => Items<GroupRangeCollection>("GroupRange"); }
        public static uint MaxNameLength { get => 255; }
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        public DomObject Parent { get => Up<DomObject>(); }
        public DomCollection ParentCollection { get => Within<DomCollection>(); }
        public GroupRange ParentRange { get => Up<GroupRange>(); }
        public ushort RangeEnd { get => Get<ushort>("RangeEnd"); }
        public ushort RangeStart { get => Get<ushort>("RangeStart"); }
        public SecurityMode SecurityMode { get => Get<SecurityMode>("Security"); set => Set("Security", value); }
        internal GroupRange() { }
        public enum GroupRangeType
        {
            None = 0,
            Free = 1,
            ThreeLevelMainGroup = 2,
            ThreeLevelMiddleGroup = 3,
            TwoLevelMainGroup = 4,
        }
    }

    public sealed partial class GroupRangeCollection : DomCollection, IEnumerable<GroupRange>, IEnumerable
    {
        public void Delete(GroupRange groupRange) => Remove(groupRange);
        public void Delete(IEnumerable<GroupRange> groupRanges) => Remove(groupRanges);
        public IEnumerator<GroupRange> GetEnumerator() => Each<GroupRange>();
        public GroupRange this[int index] { get => At<GroupRange>(index); }
        public GroupRange this[string name] { get => Keyed<GroupRange>("name", name); }
        public DomObject Parent { get => Up<DomObject>(); }
        internal GroupRangeCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public partial interface IGroupObjectTreeElement
    {
        ObservableCollection<IGroupObjectTreeElement> ChildGroupTreeElements { get; }
        IGroupObjectTreeElement ParentTreeElement { get; }
        string Text { get; }
    }

    public sealed partial class Installation : ProjectRelatedObject
    {
        public AreaCollection Areas { get => Items<AreaCollection>("Topology/Area"); }
        public uint BcuKey { get => Get<uint>("BCUKey", uint.MaxValue); }
        public BuildingPartCollection Buildings { get => Items<BuildingPartCollection>("Locations/Space|Buildings/BuildingPart"); }
        public CompletionStatus CompletionStatus { get => Get<CompletionStatus>("CompletionStatus"); set => Set("CompletionStatus", value); }
        public string Context { get => Get<string>("Context"); set => Set("Context", value); }
        public string FallbackConnection { get => Get<string>("FallbackConnection"); set => Set("FallbackConnection", value); }
        public GroupRangeCollection GroupRanges { get => Items<GroupRangeCollection>("GroupAddresses/GroupRanges/GroupRange"); }
        public ushort InstallationId { get => Get<ushort>("InstallationId"); }
        public ulong IoTInstallationId { get => Get<ulong>("IoTInstallationId"); }
        public byte[] IpRoutingBackboneKey { get => Get<byte[]>("IPRoutingBackboneKey"); set => Set("IPRoutingBackboneKey", value); }
        public IpRoutingBackboneSecurity IpRoutingBackboneSecurity { get => Get<IpRoutingBackboneSecurity>("IPRoutingBackboneSecurity"); set => Set("IPRoutingBackboneSecurity", value); }
        public ushort IpRoutingLatencyTolerance { get => Get<ushort>("IPRoutingLatencyTolerance", 2000); set => Set("IPRoutingLatencyTolerance", value); }
        public ushort MulticastTtl { get => Get<ushort>("MulticastTTL", 16); set => Set("MulticastTTL", value); }
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        public Project Parent { get => Up<Project>(); }
        public InstallationCollection ParentCollection { get => Within<InstallationCollection>(); }
        public SplitInfoCollection SplitInfos { get => Items<SplitInfoCollection>("SplitInfos/SplitInfo"); }
        public TradeCollection Trades { get => Items<TradeCollection>("Trades/Trade"); }
        internal Installation() { }
    }

    public sealed partial class InstallationCollection : DomCollection, IEnumerable<Installation>, IEnumerable
    {
        public IEnumerator<Installation> GetEnumerator() => Each<Installation>();
        public Installation this[int index] { get => At<Installation>(index); }
        public Installation this[string name] { get => Keyed<Installation>("name", name); }
        public Installation this[ushort installationId] { get => Keyed<Installation>("installationId", installationId); }
        public Project Parent { get => Up<Project>(); }
        internal InstallationCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public partial class IoTOscoreInformation
    {
        public int AeadAlgorithm { get => throw global::Knx.Ets.Common.Types.SdkGap.Missing("IoTOscoreInformation.AeadAlgorithm"); }
        public string AeadAlgorithmName { get => throw global::Knx.Ets.Common.Types.SdkGap.Missing("IoTOscoreInformation.AeadAlgorithmName"); }
        public byte[] ContextId { get => throw global::Knx.Ets.Common.Types.SdkGap.Missing("IoTOscoreInformation.ContextId"); }
        public IDictionary<ushort, byte[]> ContextIds { get => throw global::Knx.Ets.Common.Types.SdkGap.Missing("IoTOscoreInformation.ContextIds"); }
        public int KeyDerivationFunction { get => throw global::Knx.Ets.Common.Types.SdkGap.Missing("IoTOscoreInformation.KeyDerivationFunction"); }
        public string KeyDerivationFunctionName { get => throw global::Knx.Ets.Common.Types.SdkGap.Missing("IoTOscoreInformation.KeyDerivationFunctionName"); }
        public byte[] KeyIdentifier { get => throw global::Knx.Ets.Common.Types.SdkGap.Missing("IoTOscoreInformation.KeyIdentifier"); }
        public byte[] MasterSalt { get => throw global::Knx.Ets.Common.Types.SdkGap.Missing("IoTOscoreInformation.MasterSalt"); }
        internal IoTOscoreInformation() { }
    }

    public sealed partial class Line : ProjectRelatedObjectWithPuid
    {
        public ushort Address { get => Get<ushort>("Address"); set => Set("Address", value); }
        public string Comment { get => Get<string>("Comment"); set => Set("Comment", value); }
        public CompletionStatus CompletionStatus { get => Get<CompletionStatus>("CompletionStatus"); set => Set("CompletionStatus", value); }
        public string Description { get => Get<string>("Description"); set => Set("Description", value); }
        public static int MaxNameLength { get => 255; }
        public ushort MulticastTtl { get => Get<ushort>("MulticastTTL", 16); set => Set("MulticastTTL", value); }
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        public Area Parent { get => Up<Area>(); }
        public LineCollection ParentCollection { get => Within<LineCollection>(); }
        internal Line() { }
    }

    public sealed partial class LineCollection : DomCollection, IEnumerable<Line>, IEnumerable
    {
        public void Delete(Line line) => Remove(line);
        public void Delete(IEnumerable<Line> lines) => Remove(lines);
        public IEnumerator<Line> GetEnumerator() => Each<Line>();
        public Line this[int index] { get => At<Line>(index); }
        public Line this[string name] { get => Keyed<Line>("name", name); }
        public Line this[ushort address] { get => Keyed<Line>("address", address); }
        public Area Parent { get => Up<Area>(); }
        internal LineCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ModuleArgument : ProjectRelatedObjectWithPuid
    {
        public ushort? Alignment { get => Get<ushort?>("Alignment"); }
        public long? Allocates { get => Get<long?>("Allocates"); }
        public string AllocatorRefId { get => Get<string>("AllocatorRefId"); }
        public string Name { get => Get<string>("Name"); }
        public ModuleInstance Parent { get => Up<ModuleInstance>(); }
        public ModuleInstanceCollection ParentCollection { get => Within<ModuleInstanceCollection>(); }
        public string RefId { get => Get<string>("RefId"); }
        internal ModuleArgument() { }
    }

    public sealed partial class ModuleArgumentCollection : DomCollection, IEnumerable<ModuleArgument>, IEnumerable
    {
        public IEnumerator<ModuleArgument> GetEnumerator() => Each<ModuleArgument>();
        public ModuleArgument this[int index] { get => At<ModuleArgument>(index); }
        public ModuleArgument this[string name] { get => Keyed<ModuleArgument>("name", name); }
        public ModuleInstance Parent { get => Up<ModuleInstance>(); }
        internal ModuleArgumentCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ModuleInstance : ProjectRelatedObjectWithPuid
    {
        public Device Parent { get => Up<Device>(); }
        public ModuleInstanceCollection ParentCollection { get => Within<ModuleInstanceCollection>(); }
        internal ModuleInstance() { }
    }

    public sealed partial class ModuleInstanceCollection : DomCollection, IEnumerable<ModuleInstance>, IEnumerable
    {
        public IEnumerator<ModuleInstance> GetEnumerator() => Each<ModuleInstance>();
        public ModuleInstance this[int index] { get => At<ModuleInstance>(index); }
        public Device Parent { get => Up<Device>(); }
        internal ModuleInstanceCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public abstract partial class OnlineOperationEventArgs : EventArgs
    {
        public string BusConnectionInfo;
        public Device Device;
        public OnlineOperationLoadUnloadType LoadUnloadType;
        public OnlineOperationType OperationType;
        internal OnlineOperationEventArgs() { }
    }

    public sealed partial class OnlineOperationProgModeEventArgs : OnlineOperationEventArgs
    {
        public OnlineOperationProgModeEventArgs() { }
    }

    public sealed partial class OnlineOperationProgressChangedEventArgs : OnlineOperationEventArgs
    {
        public uint ProgressInPercent;
        public OnlineOperationProgressChangedEventArgs() { }
    }

    public sealed partial class OnlineOperationStateChangedEventArgs : OnlineOperationEventArgs
    {
        public string ErrorMessage;
        public OnlineOperationState State;
        public OnlineOperationStateChangedEventArgs() { }
    }

    public sealed partial class ParameterInstanceRef : ProjectRelatedObjectWithPuid
    {
        public Device Parent { get => Up<Device>(); }
        internal ParameterInstanceRef() { }
    }

    public sealed partial class ParameterInstanceRefCollection : DomCollection, IEnumerable<ParameterInstanceRef>, IEnumerable
    {
        public IEnumerator<ParameterInstanceRef> GetEnumerator() => Each<ParameterInstanceRef>();
        public ParameterInstanceRef this[string name] { get => Keyed<ParameterInstanceRef>("name", name); }
        public Device Parent { get => Up<Device>(); }
        public ModuleInstance ParentModuleInstance { get => Up<ModuleInstance>(); }
        internal ParameterInstanceRefCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class Project : ProjectRelatedObject
    {
        public event Project.OnlineOperationsEvents OnOnlineOperationsEvent;
        public static uint MaxNameLength { get => 255; }
        public Root Parent { get => Up<Root>(); }
        public ProjectCollection ParentCollection { get => Within<ProjectCollection>(); }
        internal Project() { }
        public delegate void OnlineOperationsEvents(Object sender, OnlineOperationEventArgs e);
    }

    public sealed partial class ProjectCollection : DomCollection, IEnumerable<Project>, IEnumerable
    {
        public IEnumerator<Project> GetEnumerator() => Each<Project>();
        public Project this[int index] { get => At<Project>(index); }
        public Project this[string name] { get => Keyed<Project>("name", name); }
        public Root Parent { get => Up<Root>(); }
        internal ProjectCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ProjectHistory : ProjectRelatedObject
    {
        public DateTime Date { get => Get<DateTime>("Date"); set => Set("Date", value); }
        public string Detail { get => Get<string>("Detail"); set => Set("Detail", value); }
        public Project Parent { get => Up<Project>(); }
        public ProjectHistoryCollection ParentCollection { get => Within<ProjectHistoryCollection>(); }
        public string Text { get => Get<string>("Text"); set => Set("Text", value); }
        public string User { get => Get<string>("User"); set => Set("User", value); }
        internal ProjectHistory() { }
    }

    public sealed partial class ProjectHistoryCollection : DomCollection, IEnumerable<ProjectHistory>, IEnumerable
    {
        public void Delete(ProjectHistory history) => Remove(history);
        public IEnumerator<ProjectHistory> GetEnumerator() => Each<ProjectHistory>();
        public ProjectHistory this[int index] { get => At<ProjectHistory>(index); }
        public Project Parent { get => Up<Project>(); }
        internal ProjectHistoryCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ProjectTrace : ProjectRelatedObject
    {
        public DateTime Date { get => Get<DateTime>("Date"); }
        public string Description { get => Get<string>("Comment"); }
        public Project Parent { get => Up<Project>(); }
        public ProjectTraceCollection ParentCollection { get => Within<ProjectTraceCollection>(); }
        public string User { get => Get<string>("UserName"); }
        internal ProjectTrace() { }
    }

    public sealed partial class ProjectTraceCollection : DomCollection, IEnumerable<ProjectTrace>, IEnumerable
    {
        public IEnumerator<ProjectTrace> GetEnumerator() => Each<ProjectTrace>();
        public ProjectTrace this[int index] { get => At<ProjectTrace>(index); }
        public Project Parent { get => Up<Project>(); }
        internal ProjectTraceCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public partial class ReadOnlyBuildingPartCollection : DomCollection, IEnumerable<BuildingPart>, IEnumerable
    {
        public IEnumerator<BuildingPart> GetEnumerator() => Each<BuildingPart>();
        public BuildingPart this[string name] { get => Keyed<BuildingPart>("name", name); }
        internal ReadOnlyBuildingPartCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public partial class ReadOnlyGroupAddressCollection : DomCollection, IEnumerable<GroupAddress>, IEnumerable
    {
        public IEnumerator<GroupAddress> GetEnumerator() => Each<GroupAddress>();
        public GroupAddress this[int index] { get => At<GroupAddress>(index); }
        public Installation Parent { get => Up<Installation>(); }
        internal ReadOnlyGroupAddressCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public partial class ReadOnlyGroupRangeCollection : DomCollection, IEnumerable<GroupRange>, IEnumerable
    {
        public IEnumerator<GroupRange> GetEnumerator() => Each<GroupRange>();
        public GroupRange this[int index] { get => At<GroupRange>(index); }
        public GroupRange this[string name] { get => Keyed<GroupRange>("name", name); }
        public Installation Parent { get => Up<Installation>(); }
        internal ReadOnlyGroupRangeCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class RefBusInterfaceCollection : RefCollection, IEnumerable<BusInterface>, IEnumerable
    {
        public IEnumerator<BusInterface> GetEnumerator() => Each<BusInterface>();
        public BusInterface this[int index] { get => At<BusInterface>(index); }
        internal RefBusInterfaceCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class RefChannelIndependentComObjectInstanceRefCollection : RefCollection, IEnumerable<ComObjectInstanceRef>, IEnumerable
    {
        public IEnumerator<ComObjectInstanceRef> GetEnumerator() => Each<ComObjectInstanceRef>();
        public ComObjectInstanceRef this[int index] { get => At<ComObjectInstanceRef>(index); }
        public Device Parent { get => Up<Device>(); }
        public ModuleInstance ParentModuleInstance { get => Up<ModuleInstance>(); }
        internal RefChannelIndependentComObjectInstanceRefCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class RefChannelInstanceCollection : RefCollection, IEnumerable<ChannelInstance>, IEnumerable
    {
        public IEnumerator<ChannelInstance> GetEnumerator() => Each<ChannelInstance>();
        public ChannelInstance this[int index] { get => At<ChannelInstance>(index); }
        public ChannelInstance this[string applicationProgramChannelId] { get => Keyed<ChannelInstance>("applicationProgramChannelId", applicationProgramChannelId); }
        public Device Parent { get => Up<Device>(); }
        public ModuleInstance ParentModuleInstance { get => Up<ModuleInstance>(); }
        internal RefChannelInstanceCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class RefComObjectInstanceRefCollection : RefCollection, IEnumerable<ComObjectInstanceRef>, IEnumerable
    {
        public IEnumerator<ComObjectInstanceRef> GetEnumerator() => Each<ComObjectInstanceRef>();
        public ComObjectInstanceRef this[int index] { get => At<ComObjectInstanceRef>(index); }
        public ComObjectInstanceRef this[string name] { get => Keyed<ComObjectInstanceRef>("name", name); }
        public Device Parent { get => Up<Device>(); }
        public ModuleInstance ParentModuleInstance { get => Up<ModuleInstance>(); }
        internal RefComObjectInstanceRefCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class RefConnectorCollection : RefCollection, IEnumerable<Connector>, IEnumerable
    {
        public IEnumerator<Connector> GetEnumerator() => Each<Connector>();
        public Connector this[int index] { get => At<Connector>(index); }
        internal RefConnectorCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class RefDeviceCollection : RefCollection, IEnumerable<Device>, IEnumerable
    {
        public IEnumerator<Device> GetEnumerator() => Each<Device>();
        public Device this[int index] { get => At<Device>(index); }
        public Device this[ushort individualAddress] { get => Keyed<Device>("individualAddress", individualAddress); }
        internal RefDeviceCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class RefGroupAddressCollection : RefCollection, IEnumerable<GroupAddress>, IEnumerable
    {
        public IEnumerator<GroupAddress> GetEnumerator() => Each<GroupAddress>();
        public GroupAddress this[int index] { get => At<GroupAddress>(index); }
        internal RefGroupAddressCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class RefParameterInstanceRefCollection : RefCollection, IEnumerable<ParameterInstanceRef>, IEnumerable
    {
        public IEnumerator<ParameterInstanceRef> GetEnumerator() => Each<ParameterInstanceRef>();
        public ParameterInstanceRef this[int index] { get => At<ParameterInstanceRef>(index); }
        public ParameterInstanceRef this[string name] { get => Keyed<ParameterInstanceRef>("name", name); }
        public Device Parent { get => Up<Device>(); }
        public ModuleInstance ParentModuleInstance { get => Up<ModuleInstance>(); }
        internal RefParameterInstanceRefCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class RefUnassignedDeviceCollection : RefCollection, IEnumerable<Device>, IEnumerable
    {
        public IEnumerator<Device> GetEnumerator() => Each<Device>();
        internal RefUnassignedDeviceCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class RfFastAckSlot : ProjectRelatedObjectWithPuid
    {
        public GroupAddress GroupAddress { get => Ref<GroupAddress>("GroupAddressRefId"); }
        public Device Parent { get => Up<Device>(); }
        public RfFastAckSlotCollection ParentCollection { get => Within<RfFastAckSlotCollection>(); }
        public RFRxCapabilities RfMode { get => Get<RFRxCapabilities>("Mode"); }
        public byte Slot { get => Get<byte>("Number"); }
        internal RfFastAckSlot() { }
    }

    public sealed partial class RfFastAckSlotCollection : DomCollection, IEnumerable<RfFastAckSlot>, IEnumerable
    {
        public IEnumerator<RfFastAckSlot> GetEnumerator() => Each<RfFastAckSlot>();
        public RfFastAckSlot this[int index] { get => At<RfFastAckSlot>(index); }
        public Device Parent { get => Up<Device>(); }
        internal RfFastAckSlotCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class Segment : ProjectRelatedObjectWithPuid
    {
        public string Comment { get => Get<string>("Comment"); set => Set("Comment", value); }
        public CompletionStatus CompletionStatus { get => Get<CompletionStatus>("CompletionStatus"); set => Set("CompletionStatus", value); }
        public string Description { get => Get<string>("Description"); set => Set("Description", value); }
        public static int MaxNameLength { get => 255; }
        public Line Parent { get => Up<Line>(); }
        public SegmentCollection ParentCollection { get => Within<SegmentCollection>(); }
        internal Segment() { }
    }

    public sealed partial class SegmentCollection : DomCollection, IEnumerable<Segment>, IEnumerable
    {
        public void Delete(IEnumerable<Segment> segments) => Remove(segments);
        public IEnumerator<Segment> GetEnumerator() => Each<Segment>();
        public Segment this[int number] { get => Keyed<Segment>("number", number); }
        public Segment this[string name] { get => Keyed<Segment>("name", name); }
        public Line Parent { get => Up<Line>(); }
        internal SegmentCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class SplitInfo : ProjectRelatedObject
    {
        public Guid Cookie { get => Get<Guid>("Cookie"); }
        public Installation Parent { get => Up<Installation>(); }
        public SplitInfoCollection ParentCollection { get => Within<SplitInfoCollection>(); }
        public SplitObjectTypes SplitObjectType { get => Get<SplitObjectTypes>("SplitObjectType"); }
        internal SplitInfo() { }
    }

    public partial class SplitInfoCollection : DomCollection, IEnumerable<SplitInfo>, IEnumerable
    {
        public IEnumerator<SplitInfo> GetEnumerator() => Each<SplitInfo>();
        public SplitInfo this[Guid cookie] { get => Keyed<SplitInfo>("cookie", cookie); }
        public SplitInfo this[int index] { get => At<SplitInfo>(index); }
        internal SplitInfoCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class Tag : ProjectRelatedObject, IProjectTag, IEquatable<IProjectTag>
    {
        public string Color { get => Get<string>("Color"); set => Set("Color", value); }
        public string Label { get => Get<string>("Text"); set => Set("Text", value); }
        public Project Parent { get => Up<Project>(); }
        public TagCollection ParentCollection { get => Within<TagCollection>(); }
        internal Tag() { }
    }

    public sealed partial class TagCollection : DomCollection, IEnumerable<Tag>, IEnumerable
    {
        public void Delete(Tag tag) => Remove(tag);
        public IEnumerator<Tag> GetEnumerator() => Each<Tag>();
        public Tag this[int index] { get => At<Tag>(index); }
        public Project Parent { get => Up<Project>(); }
        internal TagCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class ToDoItem : ProjectRelatedObject
    {
        public ToDoItemStatus CurrentStatus { get => Get<ToDoItemStatus>("Status"); set => Set("Status", value); }
        public string Description { get => Get<string>("Description"); set => Set("Description", value); }
        public string ObjectPath { get => Get<string>("ObjectPath"); set => Set("ObjectPath", value); }
        public Project Parent { get => Up<Project>(); }
        public ToDoItemCollection ParentCollection { get => Within<ToDoItemCollection>(); }
        internal ToDoItem() { }
    }

    public sealed partial class ToDoItemCollection : DomCollection, IEnumerable<ToDoItem>, IEnumerable
    {
        public void Delete(ToDoItem toDoItem) => Remove(toDoItem);
        public IEnumerator<ToDoItem> GetEnumerator() => Each<ToDoItem>();
        public ToDoItem this[int index] { get => At<ToDoItem>(index); }
        public Project Parent { get => Up<Project>(); }
        internal ToDoItemCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class Trade : ProjectRelatedObjectWithPuid
    {
        public string Comment { get => Get<string>("Comment"); set => Set("Comment", value); }
        public CompletionStatus CompletionStatus { get => Get<CompletionStatus>("CompletionStatus"); set => Set("CompletionStatus", value); }
        public string Context { get => Get<string>("Context"); set => Set("Context", value); }
        public string Description { get => Get<string>("Description"); set => Set("Description", value); }
        public static uint MaxNameLength { get => 255; }
        public static uint MaxNumberLength { get => 20; }
        public string Name { get => Get<string>("Name"); set => Set("Name", value); }
        public string Number { get => Get<string>("Number"); set => Set("Number", value); }
        public DomObject Parent { get => Up<DomObject>(); }
        public TradeCollection ParentCollection { get => Within<TradeCollection>(); }
        public Trade ParentTrade { get => Up<Trade>(); }
        public TradeCollection Trades { get => Items<TradeCollection>("Trade"); }
        internal Trade() { }
    }

    public sealed partial class TradeCollection : DomCollection, IEnumerable<Trade>, IEnumerable
    {
        public void Delete(Trade trade) => Remove(trade);
        public void Delete(IEnumerable<Trade> trades) => Remove(trades);
        public IEnumerator<Trade> GetEnumerator() => Each<Trade>();
        public Trade this[int index] { get => At<Trade>(index); }
        public Trade this[string name] { get => Keyed<Trade>("name", name); }
        public DomObject Parent { get => Up<DomObject>(); }
        internal TradeCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class UserFile : ProjectRelatedObject
    {
        public string Comment { get => Get<string>("Comment"); set => Set("Comment", value); }
        public string Filename { get => Get<string>("Filename"); }
        public Project Parent { get => Up<Project>(); }
        internal UserFile() { }
    }

    public sealed partial class UserFileCollection : DomCollection, IEnumerable<UserFile>, IEnumerable
    {
        public void Delete(UserFile userFile) => Remove(userFile);
        public IEnumerator<UserFile> GetEnumerator() => Each<UserFile>();
        public UserFile this[int index] { get => At<UserFile>(index); }
        public UserFile this[string name] { get => Keyed<UserFile>("name", name); }
        public Project Parent { get => Up<Project>(); }
        internal UserFileCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }
}

namespace Knx.Ets.Sdk.Reconstruction
{
    using Knx.Ets.Sdk.Product;
    using Knx.Ets.Sdk.Project;

    public partial interface IAdditionalDeviceProperties
    {
        bool BigAssociationTableFormat { get; set; }
    }

    public partial interface IReconstructionHelper
    {
        void ReportDifference(string text);
        void SetProgressPercent(double percent);
        void SetProgressText(string text);
        void StdReconstructDevice(Device device, DeviceDescriptor targetDeviceDescriptor, DeviceAccessType deviceAccessType, ImageSegments imageRead, ReconstructDeviceOperation operation);
        MultiPassResult StdSpecifyNextImageRead(ApplicationProgram applicationProgram, DeviceDescriptor targetDeviceDescriptor, DeviceAccessType deviceAccessType, ImageSegments imageReadSoFar);
    }

    public partial interface IReconstructionImpl
    {
        ImageSegments HandleMultiPassProcedure(DownloadProcedure procedure);
        ImageSegments HandlePreDownloadProcedure(DownloadProcedure procedure);
        IReconstructionHelper ReconstructionHelper { get; }
    }

    public partial interface IReconstructionSupport
    {
        ImageSegments ConstructDeviceImage(Device device, MaskVersion targetDeviceDescriptor, IAdditionalDeviceProperties additionalProperties, DeviceAccessType deviceAccessType, IReconstructionImpl impl);
        ImageSegments ReadDeviceImageByPlugin(ApplicationProgram applicationProgram, MaskVersion targetDeviceDescriptor, IAdditionalDeviceProperties additionalProperties, DeviceAccessType deviceAccessType, DeviceManagement deviceManagement, IReconstructionImpl impl);
        void ReconstructDeviceByPlugin(Device device, MaskVersion targetDeviceDescriptor, IAdditionalDeviceProperties additionalProperties, DeviceAccessType deviceAccessType, ImageSegments imageRead, ReconstructDeviceOperation operation, IReconstructionImpl impl);
    }

    public enum ReconstructDeviceOperation
    {
        Reconstruct = 0,
        Update = 1,
        Compare = 2,
    }

    [global::System.SerializableAttribute] public partial class ReconstructionException : Exception
    {
        internal ReconstructionException() { }
    }

    public enum ReconstructionExceptionReason
    {
        Generic = 0,
        PluginDoesNotSupportReconstruction = 1,
    }
}

namespace Knx.Ets.Sdk.Templates
{
    public partial class DeviceTemplate
    {
        internal DeviceTemplate() { }
    }

    public partial class DeviceTemplateCollection : Collection<DeviceTemplate>, IEnumerable<DeviceTemplate>, IEnumerable
    {
        internal DeviceTemplateCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }
}

namespace Knx.Ets.Sdk.UndoRedo
{
    public sealed partial class Marker : IDisposable, IUndoMarker, IRedoMarker
    {
        internal Marker() { }
    }

    public sealed partial class UndoManager : IDisposable
    {
        internal UndoManager() { }
    }
}

namespace Knx.Ets.Sdk.UnifiedCatalog
{
    public partial class UnifiedCatalogItem
    {
        internal UnifiedCatalogItem() { }
    }

    public partial class UnifiedManufacturer
    {
        internal UnifiedManufacturer() { }
    }
}

namespace Knx.Ets.Sdk.Usage
{
    public sealed partial class Usage : DomObject
    {
        public Root Parent { get => Up<Root>(); }
        public UsageCollection ParentCollection { get => Within<UsageCollection>(); }
        internal Usage() { }
    }

    public sealed partial class UsageChannel : DomObject
    {
        public Usage Parent { get => Up<Usage>(); }
        public UsageChannelCollection ParentCollection { get => Within<UsageChannelCollection>(); }
        internal UsageChannel() { }
    }

    public sealed partial class UsageChannelCollection : DomCollection, IEnumerable<UsageChannel>, IEnumerable
    {
        public void Delete(IEnumerable<UsageChannel> usageChannels) => Remove(usageChannels);
        public IEnumerator<UsageChannel> GetEnumerator() => Each<UsageChannel>();
        public UsageChannel this[int index] { get => At<UsageChannel>(index); }
        public UsageChannel this[string name] { get => Keyed<UsageChannel>("name", name); }
        public Usage Parent { get => Up<Usage>(); }
        internal UsageChannelCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class UsageCollection : DomCollection, IEnumerable<Usage>, IEnumerable
    {
        public void Delete(IEnumerable<Usage> usages) => Remove(usages);
        public IEnumerator<Usage> GetEnumerator() => Each<Usage>();
        public Usage this[int index] { get => At<Usage>(index); }
        public Usage this[string applicationProgramId] { get => Keyed<Usage>("applicationProgramId", applicationProgramId); }
        public Root Parent { get => Up<Root>(); }
        internal UsageCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    public sealed partial class UsageComObjectReference : DomObject
    {
        public DomObject Parent { get => Up<DomObject>(); }
        public UsageComObjectReferenceCollection ParentCollection { get => Within<UsageComObjectReferenceCollection>(); }
        internal UsageComObjectReference() { }
    }

    public sealed partial class UsageComObjectReferenceCollection : DomCollection, IEnumerable<UsageComObjectReference>, IEnumerable
    {
        public IEnumerator<UsageComObjectReference> GetEnumerator() => Each<UsageComObjectReference>();
        public UsageComObjectReference this[int index] { get => At<UsageComObjectReference>(index); }
        public UsageComObjectReference this[string comObjectRefId] { get => Keyed<UsageComObjectReference>("comObjectRefId", comObjectRefId); }
        public DomObject Parent { get => Up<DomObject>(); }
        internal UsageComObjectReferenceCollection() { }
        global::System.Collections.IEnumerator global::System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }
}

namespace Knx.Ets.Sdk
{
    using System.ComponentModel;
    using Knx.Ets.Sdk.Project;

    public enum DcaLifeCycleEventReasons
    {
        PanelClose = 0,
        DeleteDevice = 1,
        SelectionChanged = 2,
        TabChanged = 3,
        DownloadDevice = 4,
    }

    public abstract partial class DomCollection : DomCollectionBase, INotifyCollectionChanged
    {
        internal DomCollection() { }
    }

    public abstract partial class DomCollectionBase : DomObject, IEnumerable<DomObject>, IEnumerable
    {
        internal DomCollectionBase() { }
    }

    public abstract partial class DomObject : INotifyPropertyChanged
    {
        public event PropertyChangedEventHandler PropertyChanged;
        internal DomObject() { }
    }

    public partial interface IModalDialog
    {
        event EventHandler EndDialog;
        bool? Result { get; }
    }

    public partial class KnxMulticastAddress
    {
    }

    public partial class Logger
    {
        internal Logger() { }
    }

    public enum ModalScope
    {
        Application = 0,
        Window = 1,
        Tab = 2,
        Panel = 3,
    }

    public abstract partial class ProjectRelatedObject : DomObject
    {
        public Installation ParentInstallation { get => Up<Installation>(); }
        internal ProjectRelatedObject() { }
    }

    public abstract partial class ProjectRelatedObjectWithPuid : ProjectRelatedObject
    {
        internal ProjectRelatedObjectWithPuid() { }
    }

    public abstract partial class RefCollection : DomCollectionBase, INotifyCollectionChanged
    {
        internal RefCollection() { }
    }

    public sealed partial class Root : DomObject
    {
        public Task ExportSemanticDataAsync(string fileName, IProgress<int> progress, CancellationToken cancellationToken) => throw global::Knx.Ets.Common.Types.SdkGap.Missing("Root.ExportSemanticDataAsync");
        internal Root() { }
    }
}

namespace Knx.Ets.Sdk
{
    internal static partial class XmlNames
    {
        private static readonly (string Element, global::System.Type Type)[] All =
        [
            ("Installation", typeof(global::Knx.Ets.Sdk.Project.Installation)),
            ("SplitInfo", typeof(global::Knx.Ets.Sdk.Project.SplitInfo)),
            ("Area", typeof(global::Knx.Ets.Sdk.Project.Area)),
            ("Line", typeof(global::Knx.Ets.Sdk.Project.Line)),
            ("Segment", typeof(global::Knx.Ets.Sdk.Project.Segment)),
            ("DeviceInstance", typeof(global::Knx.Ets.Sdk.Project.Device)),
            ("Space", typeof(global::Knx.Ets.Sdk.Project.BuildingPart)),
            ("BuildingPart", typeof(global::Knx.Ets.Sdk.Project.BuildingPart)),
            ("Function", typeof(global::Knx.Ets.Sdk.Project.BuildingFunction)),
            ("GroupAddressRef", typeof(global::Knx.Ets.Sdk.Project.GroupAddressRef)),
            ("Trade", typeof(global::Knx.Ets.Sdk.Project.Trade)),
            ("GroupRange", typeof(global::Knx.Ets.Sdk.Project.GroupRange)),
            ("GroupAddress", typeof(global::Knx.Ets.Sdk.Project.GroupAddress)),
            ("ChannelInstance", typeof(global::Knx.Ets.Sdk.Project.ChannelInstance)),
            ("HistoryEntry", typeof(global::Knx.Ets.Sdk.Project.ProjectHistory)),
            ("ProjectTrace", typeof(global::Knx.Ets.Sdk.Project.ProjectTrace)),
            ("ToDoItem", typeof(global::Knx.Ets.Sdk.Project.ToDoItem)),
            ("UserFile", typeof(global::Knx.Ets.Sdk.Project.UserFile)),
            ("DeviceCertificate", typeof(global::Knx.Ets.Sdk.Project.Certificate)),
            ("AddinData", typeof(global::Knx.Ets.Sdk.Project.AddinData)),
            ("Tag", typeof(global::Knx.Ets.Sdk.Project.Tag)),
            ("MasterData", typeof(global::Knx.Ets.Sdk.MasterData.KnxMasterData)),
            ("DatapointType", typeof(global::Knx.Ets.Sdk.MasterData.DatapointType)),
            ("DatapointSubtype", typeof(global::Knx.Ets.Sdk.MasterData.DatapointSubtype)),
            ("DatapointRole", typeof(global::Knx.Ets.Sdk.MasterData.DatapointRole)),
            ("FunctionType", typeof(global::Knx.Ets.Sdk.MasterData.FunctionType)),
            ("FunctionPoint", typeof(global::Knx.Ets.Sdk.MasterData.FunctionPoint)),
            ("FunctionGroup", typeof(global::Knx.Ets.Sdk.MasterData.FunctionGroup)),
            ("InterfaceObjectType", typeof(global::Knx.Ets.Sdk.MasterData.InterfaceObjectType)),
            ("InterfaceObjectProperty", typeof(global::Knx.Ets.Sdk.MasterData.InterfaceObjectProperty)),
            ("PropertyDataType", typeof(global::Knx.Ets.Sdk.MasterData.PropertyDataType)),
            ("MediumType", typeof(global::Knx.Ets.Sdk.MasterData.MediumType)),
            ("SpaceUsage", typeof(global::Knx.Ets.Sdk.MasterData.SpaceUsage)),
            ("MaskVersion", typeof(global::Knx.Ets.Sdk.MasterData.MaskVersion)),
            ("MaskEntry", typeof(global::Knx.Ets.Sdk.MasterData.MaskEntry)),
            ("Manufacturer", typeof(global::Knx.Ets.Sdk.Product.Manufacturer)),
            ("Hardware", typeof(global::Knx.Ets.Sdk.Product.Hardware)),
            ("Product", typeof(global::Knx.Ets.Sdk.Product.Product)),
            ("Attribute", typeof(global::Knx.Ets.Sdk.Product.ProductAttribute)),
            ("Hardware2Program", typeof(global::Knx.Ets.Sdk.Product.Hardware2Program)),
            ("CatalogSection", typeof(global::Knx.Ets.Sdk.Product.CatalogSection)),
            ("CatalogItem", typeof(global::Knx.Ets.Sdk.Product.CatalogItem)),
            ("ApplicationProgram", typeof(global::Knx.Ets.Sdk.Product.ApplicationProgram)),
            ("ModuleDef", typeof(global::Knx.Ets.Sdk.Product.ModuleDef)),
            ("AbsoluteSegment", typeof(global::Knx.Ets.Sdk.Product.ApplicationAbsoluteSegment)),
            ("RelativeSegment", typeof(global::Knx.Ets.Sdk.Product.ApplicationRelativeSegment)),
            ("ComObject", typeof(global::Knx.Ets.Sdk.Product.ComObject)),
            ("ComObjectRef", typeof(global::Knx.Ets.Sdk.Product.ComObjectRef)),
            ("Union", typeof(global::Knx.Ets.Sdk.Product.Union)),
            ("ParameterRef", typeof(global::Knx.Ets.Sdk.Product.ParameterRef)),
            ("ParameterCalculation", typeof(global::Knx.Ets.Sdk.Product.ParameterCalculation)),
            ("ParameterValidation", typeof(global::Knx.Ets.Sdk.Product.ParameterValidation)),
            ("Enumeration", typeof(global::Knx.Ets.Sdk.Product.TypeRestrictionEnumeration)),
            ("ModuleInstance", typeof(global::Knx.Ets.Sdk.Project.ModuleInstance)),
            ("Argument", typeof(global::Knx.Ets.Sdk.Project.ModuleArgument)),
            ("Usage", typeof(global::Knx.Ets.Sdk.Usage.Usage)),
            ("UsageChannel", typeof(global::Knx.Ets.Sdk.Usage.UsageChannel)),
            ("UsageComObjectReference", typeof(global::Knx.Ets.Sdk.Usage.UsageComObjectReference)),
        ];

        private static readonly (global::System.Type Owner, string Property, string Attribute)[] Renamed =
        [
            (typeof(global::Knx.Ets.Sdk.Project.Installation), "BcuKey", "BCUKey"),
            (typeof(global::Knx.Ets.Sdk.Project.Installation), "IpRoutingBackboneKey", "IPRoutingBackboneKey"),
            (typeof(global::Knx.Ets.Sdk.Project.Installation), "IpRoutingBackboneSecurity", "IPRoutingBackboneSecurity"),
            (typeof(global::Knx.Ets.Sdk.Project.Installation), "IpRoutingLatencyTolerance", "IPRoutingLatencyTolerance"),
            (typeof(global::Knx.Ets.Sdk.Project.Installation), "MulticastTtl", "MulticastTTL"),
            (typeof(global::Knx.Ets.Sdk.Project.Line), "MulticastTtl", "MulticastTTL"),
            (typeof(global::Knx.Ets.Sdk.Project.Device), "LastUsedApduLength", "LastUsedAPDULength"),
            (typeof(global::Knx.Ets.Sdk.Project.Device), "ReadMaxApduLength", "ReadMaxAPDULength"),
            (typeof(global::Knx.Ets.Sdk.Project.Device), "MaxRoutingApduLength", "ReadMaxRoutingAPDULength"),
            (typeof(global::Knx.Ets.Sdk.Project.Device), "ToolKey", "Security/ToolKey"),
            (typeof(global::Knx.Ets.Sdk.Project.Device), "SequenceNumberTimestamp", "Security/SequenceNumberTimestamp"),
            (typeof(global::Knx.Ets.Sdk.Project.Device), "DeviceAuthenticationCode", "Security/DeviceAuthenticationCode"),
            (typeof(global::Knx.Ets.Sdk.Project.Device), "DeviceAuthenticationCodeHash", "Security/DeviceAuthenticationCodeHash"),
            (typeof(global::Knx.Ets.Sdk.Project.Device), "DeviceManagementPassword", "Security/DeviceManagementPassword"),
            (typeof(global::Knx.Ets.Sdk.Project.Device), "DeviceManagementPasswordHash", "Security/DeviceManagementPasswordHash"),
            (typeof(global::Knx.Ets.Sdk.Project.Device), "LoadedDeviceAuthenticationCodeHash", "Security/LoadedDeviceAuthenticationCodeHash"),
            (typeof(global::Knx.Ets.Sdk.Project.Device), "LoadedDeviceManagementPasswordHash", "Security/LoadedDeviceManagementPasswordHash"),
            (typeof(global::Knx.Ets.Sdk.Project.RfFastAckSlot), "Slot", "Number"),
            (typeof(global::Knx.Ets.Sdk.Project.RfFastAckSlot), "RfMode", "Mode"),
            (typeof(global::Knx.Ets.Sdk.Project.GroupRange), "SecurityMode", "Security"),
            (typeof(global::Knx.Ets.Sdk.Project.GroupAddress), "SecurityMode", "Security"),
            (typeof(global::Knx.Ets.Sdk.Project.ChannelInstance), "ApplicationProgramChannelId", "RefId"),
            (typeof(global::Knx.Ets.Sdk.Project.ProjectTrace), "User", "UserName"),
            (typeof(global::Knx.Ets.Sdk.Project.ProjectTrace), "Description", "Comment"),
            (typeof(global::Knx.Ets.Sdk.Project.ToDoItem), "CurrentStatus", "Status"),
            (typeof(global::Knx.Ets.Sdk.Project.Tag), "Label", "Text"),
            (typeof(global::Knx.Ets.Sdk.MasterData.KnxMasterData), "CurrentVersion", "Version"),
            (typeof(global::Knx.Ets.Sdk.MasterData.FunctionPoint), "DatapointTypeId", "DatapointType"),
            (typeof(global::Knx.Ets.Sdk.MasterData.FunctionPoint), "RoleId", "Role"),
            (typeof(global::Knx.Ets.Sdk.MasterData.MaskVersion), "Version", "MaskVersion"),
            (typeof(global::Knx.Ets.Sdk.Product.Hardware), "IsIpEnabled", "IsIPEnabled"),
            (typeof(global::Knx.Ets.Sdk.Product.Hardware), "NoDownloadWithoutPlugIn", "NoDownloadWithoutPlugin"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationProgram), "IpConfig", "IPConfig"),
            (typeof(global::Knx.Ets.Sdk.Product.Allocator), "MaxInclusive", "maxInclusive"),
            (typeof(global::Knx.Ets.Sdk.Product.ComObjectBase), "ComObjectSecurity", "SecurityRequired"),
            (typeof(global::Knx.Ets.Sdk.Product.ComObjectRef), "ComObjectSecurity", "SecurityRequired"),
            (typeof(global::Knx.Ets.Sdk.Product.MemoryParameter), "BaseOffset", "Memory/BaseOffset"),
            (typeof(global::Knx.Ets.Sdk.Product.MemoryParameter), "BitOffset", "Memory/BitOffset"),
            (typeof(global::Knx.Ets.Sdk.Product.MemoryParameter), "Offset", "Memory/Offset"),
            (typeof(global::Knx.Ets.Sdk.Product.PropertyParameter), "BaseIndex", "Property/BaseIndex"),
            (typeof(global::Knx.Ets.Sdk.Product.PropertyParameter), "BaseOccurrence", "Property/BaseOccurrence"),
            (typeof(global::Knx.Ets.Sdk.Product.PropertyParameter), "BaseOffset", "Property/BaseOffset"),
            (typeof(global::Knx.Ets.Sdk.Product.PropertyParameter), "ObjectIndex", "Property/ObjectIndex"),
            (typeof(global::Knx.Ets.Sdk.Product.PropertyParameter), "ObjectType", "Property/ObjectType"),
            (typeof(global::Knx.Ets.Sdk.Product.PropertyParameter), "Occurrence", "Property/Occurrence"),
            (typeof(global::Knx.Ets.Sdk.Product.PropertyParameter), "PropertyId", "Property/PropertyId"),
            (typeof(global::Knx.Ets.Sdk.Product.PropertyParameter), "PropertyOffset", "Property/Offset"),
            (typeof(global::Knx.Ets.Sdk.Product.PropertyParameter), "PropertyBitOffset", "Property/BitOffset"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionMemoryParameter), "BaseOffset", "../Memory/BaseOffset"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionMemoryParameter), "BitOffset", "../Memory/BitOffset"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionMemoryParameter), "Offset", "../Memory/Offset"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionMemoryParameter), "UnionOffset", "Offset"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionMemoryParameter), "UnionBitOffset", "BitOffset"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionPropertyParameter), "BaseIndex", "../Property/BaseIndex"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionPropertyParameter), "BaseOccurrence", "../Property/BaseOccurrence"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionPropertyParameter), "BaseOffset", "../Property/BaseOffset"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionPropertyParameter), "ObjectIndex", "../Property/ObjectIndex"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionPropertyParameter), "ObjectType", "../Property/ObjectType"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionPropertyParameter), "Occurrence", "../Property/Occurrence"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionPropertyParameter), "PropertyId", "../Property/PropertyId"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionPropertyParameter), "PropertyOffset", "../Property/Offset"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionPropertyParameter), "PropertyBitOffset", "../Property/BitOffset"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionPropertyParameter), "UnionOffset", "Offset"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionPropertyParameter), "UnionBitOffset", "BitOffset"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeNumber), "SizeInBit", "TypeNumber/SizeInBit"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeNumber), "NumberType", "TypeNumber/Type"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeNumber), "MinInclusive", "TypeNumber/minInclusive"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeNumber), "MaxInclusive", "TypeNumber/maxInclusive"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeNumber), "Increment", "TypeNumber/Increment"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeNumber), "UiHint", "TypeNumber/UIHint"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeFloat), "MinInclusive", "TypeFloat/minInclusive"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeFloat), "MaxInclusive", "TypeFloat/maxInclusive"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeFloat), "Increment", "TypeFloat/Increment"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeFloat), "DisplayFormat", "TypeFloat/DisplayFormat"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeFloat), "UiHint", "TypeFloat/UIHint"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeRestriction), "BaseType", "TypeRestriction/Base"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeRestriction), "SizeInBit", "TypeRestriction/SizeInBit"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeText), "SizeInBit", "TypeText/SizeInBit"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeText), "Pattern", "TypeText/Pattern"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeTime), "SizeInBit", "TypeTime/SizeInBit"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeTime), "MinInclusive", "TypeTime/minInclusive"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeTime), "MaxInclusive", "TypeTime/maxInclusive"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeTime), "TimeUnit", "TypeTime/Unit"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeTime), "UiHint", "TypeTime/UIHint"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeDate), "DisplayTheYear", "TypeDate/DisplayTheYear"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeIPAddress), "AddressType", "TypeIPAddress/AddressType"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeIPAddress), "Version", "TypeIPAddress/Version"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypePicture), "HorizontalAlignment", "TypePicture/HorizontalAlignment"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeColor), "Space", "TypeColor/Space"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationOptions), "DownloadInactiveParameters", "DownloadInvisibleParameters"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationOptions), "PreferPartialDownload", "PreferPartialDownloadIfApplicationLoaded"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationExtension), "EtsDataHandlerPlugin", "EtsDataHandler"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationExtension), "DataHandlerCapabilities", "EtsDataHandlerCapabilities"),
            (typeof(global::Knx.Ets.Sdk.Project.RfFastAckSlot), "GroupAddress", "GroupAddressRefId"),
            (typeof(global::Knx.Ets.Sdk.Project.BuildingPart), "Usage", "Usage"),
            (typeof(global::Knx.Ets.Sdk.Project.BuildingPart), "CurrentLine", "DefaultLine"),
            (typeof(global::Knx.Ets.Sdk.Project.BuildingFunction), "DefaultGroupRange", "DefaultGroupRange"),
            (typeof(global::Knx.Ets.Sdk.Project.BuildingFunction), "FunctionType", "Type"),
            (typeof(global::Knx.Ets.Sdk.Project.GroupAddressRef), "GroupAddress", "RefId"),
            (typeof(global::Knx.Ets.Sdk.MasterData.FunctionPoint), "DatapointType", "DatapointType"),
            (typeof(global::Knx.Ets.Sdk.MasterData.FunctionPoint), "Role", "Role"),
            (typeof(global::Knx.Ets.Sdk.MasterData.InterfaceObjectProperty), "InterfaceObjectType", "ObjectType"),
            (typeof(global::Knx.Ets.Sdk.MasterData.MaskVersion), "MediumType", "MediumTypeRefId"),
            (typeof(global::Knx.Ets.Sdk.MasterData.MaskVersion), "OtherMediumType", "OtherMediumTypeRefId"),
            (typeof(global::Knx.Ets.Sdk.Product.Hardware), "OriginalManufacturer", "OriginalManufacturer"),
            (typeof(global::Knx.Ets.Sdk.Product.CatalogItem), "Product", "ProductRefId"),
            (typeof(global::Knx.Ets.Sdk.Product.CatalogItem), "Hardware2Program", "Hardware2ProgramRefId"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationProgram), "MaskVersion", "MaskVersion"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationProgram), "OriginalManufacturer", "OriginalManufacturer"),
            (typeof(global::Knx.Ets.Sdk.Product.ComObjectRef), "ComObject", "RefId"),
            (typeof(global::Knx.Ets.Sdk.Product.Parameter), "ParameterType", "ParameterType"),
            (typeof(global::Knx.Ets.Sdk.Product.MemoryParameter), "CodeSegment", "Memory/CodeSegment"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionMemoryParameter), "CodeSegment", "../Memory/CodeSegment"),
            (typeof(global::Knx.Ets.Sdk.Product.UnionPropertyParameter), "ParameterType", "ParameterType"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterRef), "Parameter", "RefId"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypePicture), "Baggage", "TypePicture/RefId"),
            (typeof(global::Knx.Ets.Sdk.Product.AddressTable), "Segment", "CodeSegment"),
            (typeof(global::Knx.Ets.Sdk.Product.AssociationTable), "Segment", "CodeSegment"),
            (typeof(global::Knx.Ets.Sdk.Product.CalculationParameter), "ParameterRef", "RefId"),
            (typeof(global::Knx.Ets.Sdk.Product.ValidationParameter), "ParameterRef", "RefId"),
        ];

        private static readonly (global::System.Type Owner, global::System.Type Collection, string Path)[] Places =
        [
            (typeof(global::Knx.Ets.Sdk.Project.Installation), typeof(global::Knx.Ets.Sdk.Project.AreaCollection), "Topology/Area"),
            (typeof(global::Knx.Ets.Sdk.Project.Installation), typeof(global::Knx.Ets.Sdk.Project.GroupRangeCollection), "GroupAddresses/GroupRanges/GroupRange"),
            (typeof(global::Knx.Ets.Sdk.Project.Installation), typeof(global::Knx.Ets.Sdk.Project.TradeCollection), "Trades/Trade"),
            (typeof(global::Knx.Ets.Sdk.Project.Installation), typeof(global::Knx.Ets.Sdk.Project.BuildingPartCollection), "Locations/Space|Buildings/BuildingPart"),
            (typeof(global::Knx.Ets.Sdk.Project.Installation), typeof(global::Knx.Ets.Sdk.Project.SplitInfoCollection), "SplitInfos/SplitInfo"),
            (typeof(global::Knx.Ets.Sdk.Project.Area), typeof(global::Knx.Ets.Sdk.Project.LineCollection), "Line"),
            (typeof(global::Knx.Ets.Sdk.Project.Device), typeof(global::Knx.Ets.Sdk.Project.AdditionalDeviceAddressInfoCollection), "AdditionalAddresses/Address"),
            (typeof(global::Knx.Ets.Sdk.Project.Device), typeof(global::Knx.Ets.Sdk.Project.DeviceBinaryDataCollection), "BinaryData/BinaryData"),
            (typeof(global::Knx.Ets.Sdk.Project.Device), typeof(global::Knx.Ets.Sdk.Project.RfFastAckSlotCollection), "RfFastAckSlots/Slot"),
            (typeof(global::Knx.Ets.Sdk.Project.BuildingPart), typeof(global::Knx.Ets.Sdk.Project.BuildingPartCollection), "Space|BuildingPart"),
            (typeof(global::Knx.Ets.Sdk.Project.BuildingPart), typeof(global::Knx.Ets.Sdk.Project.BuildingFunctionCollection), "Function"),
            (typeof(global::Knx.Ets.Sdk.Project.BuildingFunction), typeof(global::Knx.Ets.Sdk.Project.GroupAddressRefCollection), "GroupAddressRef"),
            (typeof(global::Knx.Ets.Sdk.Project.Trade), typeof(global::Knx.Ets.Sdk.Project.TradeCollection), "Trade"),
            (typeof(global::Knx.Ets.Sdk.Project.GroupRange), typeof(global::Knx.Ets.Sdk.Project.GroupRangeCollection), "GroupRange"),
            (typeof(global::Knx.Ets.Sdk.Project.GroupRange), typeof(global::Knx.Ets.Sdk.Project.GroupAddressCollection), "GroupAddress"),
            (typeof(global::Knx.Ets.Sdk.MasterData.KnxMasterData), typeof(global::Knx.Ets.Sdk.MasterData.DatapointTypeCollection), "DatapointTypes/DatapointType"),
            (typeof(global::Knx.Ets.Sdk.MasterData.KnxMasterData), typeof(global::Knx.Ets.Sdk.MasterData.DatapointRoleCollection), "DatapointRoles/DatapointRole"),
            (typeof(global::Knx.Ets.Sdk.MasterData.KnxMasterData), typeof(global::Knx.Ets.Sdk.MasterData.MaskVersionCollection), "MaskVersions/MaskVersion"),
            (typeof(global::Knx.Ets.Sdk.MasterData.KnxMasterData), typeof(global::Knx.Ets.Sdk.MasterData.MediumTypeCollection), "MediumTypes/MediumType"),
            (typeof(global::Knx.Ets.Sdk.MasterData.KnxMasterData), typeof(global::Knx.Ets.Sdk.MasterData.PropertyDataTypeCollection), "PropertyDataTypes/PropertyDataType"),
            (typeof(global::Knx.Ets.Sdk.MasterData.KnxMasterData), typeof(global::Knx.Ets.Sdk.MasterData.SpaceUsageCollection), "SpaceUsages/SpaceUsage"),
            (typeof(global::Knx.Ets.Sdk.MasterData.KnxMasterData), typeof(global::Knx.Ets.Sdk.MasterData.InterfaceObjectTypeCollection), "InterfaceObjectTypes/InterfaceObjectType"),
            (typeof(global::Knx.Ets.Sdk.MasterData.KnxMasterData), typeof(global::Knx.Ets.Sdk.MasterData.InterfaceObjectPropertyCollection), "InterfaceObjectProperties/InterfaceObjectProperty"),
            (typeof(global::Knx.Ets.Sdk.MasterData.KnxMasterData), typeof(global::Knx.Ets.Sdk.MasterData.FunctionTypeCollection), "FunctionTypes/FunctionType|FunctionTypes/FunctionGroup//FunctionType"),
            (typeof(global::Knx.Ets.Sdk.MasterData.KnxMasterData), typeof(global::Knx.Ets.Sdk.MasterData.FunctionGroupCollection), "FunctionTypes//FunctionGroup|FunctionGroups//FunctionGroup"),
            (typeof(global::Knx.Ets.Sdk.MasterData.DatapointType), typeof(global::Knx.Ets.Sdk.MasterData.DatapointSubtypeCollection), "DatapointSubtypes/DatapointSubtype"),
            (typeof(global::Knx.Ets.Sdk.MasterData.FunctionType), typeof(global::Knx.Ets.Sdk.MasterData.FunctionPointCollection), "FunctionPoint"),
            (typeof(global::Knx.Ets.Sdk.MasterData.FunctionGroup), typeof(global::Knx.Ets.Sdk.MasterData.RefFunctionGroupCollection), "FunctionGroup"),
            (typeof(global::Knx.Ets.Sdk.MasterData.FunctionGroup), typeof(global::Knx.Ets.Sdk.MasterData.RefFunctionTypeCollection), "FunctionType"),
            (typeof(global::Knx.Ets.Sdk.MasterData.MaskVersion), typeof(global::Knx.Ets.Sdk.MasterData.MaskEntryCollection), "MaskEntries/MaskEntry"),
            (typeof(global::Knx.Ets.Sdk.Product.Hardware), typeof(global::Knx.Ets.Sdk.Product.ProductCollection), "Products/Product"),
            (typeof(global::Knx.Ets.Sdk.Product.Hardware), typeof(global::Knx.Ets.Sdk.Product.Hardware2ProgramCollection), "Hardware2Programs/Hardware2Program"),
            (typeof(global::Knx.Ets.Sdk.Product.Product), typeof(global::Knx.Ets.Sdk.Product.ProductAttributeCollection), "Attributes/Attribute"),
            (typeof(global::Knx.Ets.Sdk.Product.Product), typeof(global::Knx.Ets.Sdk.Product.ProductBaggageCollection), "Baggages/Baggage"),
            (typeof(global::Knx.Ets.Sdk.Product.CatalogSection), typeof(global::Knx.Ets.Sdk.Product.CatalogSectionCollection), "CatalogSection"),
            (typeof(global::Knx.Ets.Sdk.Product.CatalogSection), typeof(global::Knx.Ets.Sdk.Product.CatalogItemCollection), "CatalogItem"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationProgram), typeof(global::Knx.Ets.Sdk.Product.ComObjectCollection), "Static/ComObjectTable/ComObject|Static/ComObjects/ComObject"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationProgram), typeof(global::Knx.Ets.Sdk.Product.ComObjectRefCollection), "Static/ComObjectRefs/ComObjectRef"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationProgram), typeof(global::Knx.Ets.Sdk.Product.ParameterRefCollection), "Static/ParameterRefs/ParameterRef"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationProgram), typeof(global::Knx.Ets.Sdk.Product.ParameterTypeCollection), "Static/ParameterTypes/ParameterType"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationProgram), typeof(global::Knx.Ets.Sdk.Product.ParameterCalculationCollection), "Static/ParameterCalculations/ParameterCalculation"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationProgram), typeof(global::Knx.Ets.Sdk.Product.ParameterValidationCollection), "Static/ParameterValidations/ParameterValidation"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationProgram), typeof(global::Knx.Ets.Sdk.Product.ApplicationSegmentCollection), "Static/Code/AbsoluteSegment"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationProgram), typeof(global::Knx.Ets.Sdk.Product.ApplicationSegmentCollection), "Static/Code/RelativeSegment"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationProgram), typeof(global::Knx.Ets.Sdk.Product.ApplicationBinaryDataCollection), "Static/BinaryData/BinaryData"),
            (typeof(global::Knx.Ets.Sdk.Product.ApplicationProgram), typeof(global::Knx.Ets.Sdk.Product.ModuleDefCollection), "ModuleDefs/ModuleDef"),
            (typeof(global::Knx.Ets.Sdk.Product.ModuleDef), typeof(global::Knx.Ets.Sdk.Product.ComObjectCollection), "Static/ComObjects/ComObject"),
            (typeof(global::Knx.Ets.Sdk.Product.ModuleDef), typeof(global::Knx.Ets.Sdk.Product.ComObjectRefCollection), "Static/ComObjectRefs/ComObjectRef"),
            (typeof(global::Knx.Ets.Sdk.Product.ModuleDef), typeof(global::Knx.Ets.Sdk.Product.ParameterRefCollection), "Static/ParameterRefs/ParameterRef"),
            (typeof(global::Knx.Ets.Sdk.Product.ModuleDef), typeof(global::Knx.Ets.Sdk.Product.ParameterCalculationCollection), "Static/ParameterCalculations/ParameterCalculation"),
            (typeof(global::Knx.Ets.Sdk.Product.ModuleDef), typeof(global::Knx.Ets.Sdk.Product.ParameterValidationCollection), "Static/ParameterValidations/ParameterValidation"),
            (typeof(global::Knx.Ets.Sdk.Product.ModuleDef), typeof(global::Knx.Ets.Sdk.Product.ModuleDefCollection), "SubModuleDefs/ModuleDef"),
            (typeof(global::Knx.Ets.Sdk.Product.Union), typeof(global::Knx.Ets.Sdk.Product.ParameterCollection), "Parameter"),
            (typeof(global::Knx.Ets.Sdk.Product.ParameterTypeRestriction), typeof(global::Knx.Ets.Sdk.Product.TypeRestrictionEnumerationCollection), "TypeRestriction/Enumeration"),
        ];
    }
}

#nullable restore

#pragma warning restore

namespace Knx.Ets.Sdk.Network
{
    public sealed partial class DeviceManagement
    {
        public Task<(byte, byte[])> CoapGetAsync(string path, CancellationToken token) => throw Offline.Bus();
        public Task<(byte, string)> CoapGetCollectionAsync(string path, CancellationToken token) => throw Offline.Bus();
        public Task<(byte, byte[])> CoapPutAsync(string path, byte[] data, CancellationToken token) => throw Offline.Bus();
        public Task<(byte, byte[])> CoapPostAsync(string path, byte[] data, CancellationToken token) => throw Offline.Bus();
    }
}

namespace Knx.Ets.Sdk.PlugIn
{
    using Knx.Ets.Sdk.Product;

    /// <summary>Device and logging context for legacy parameter windows.</summary>
    public abstract class UiParameterPluginBase : IDisposable
    {
        protected UiParameterPluginBase(Project.Device device, object context)
        {
            Device = device;
            Logger = new Logger(GetType());
        }

        public Project.Device Device { get; }
        public Logger Logger { get; }
        protected virtual System.Windows.Window CreatePluginWindow() => new();
        protected virtual void Dispose(bool disposing) { }
        public void Dispose()
        {
            Dispose(true);
            GC.SuppressFinalize(this);
        }
    }

    /// <summary>The steps of a download, and the memory that they write.</summary>
    public class DownloadProcedure
    {
        public DownloadProcedure(ApplicationProgram applicationProgram) => ApplicationProgram = applicationProgram;
        internal ApplicationProgram ApplicationProgram { get; }
        public ImageSegments ImageSegments { get; } = new();
        public global::Knx.Ets.Sdk.LoadControls.LoadControls LoadControls { get; } = new();
    }

    /// <summary>What a plug-in wants to be read from a device next, when one pass is not enough.</summary>
    public sealed class MultiPassResult
    {
        // What the second and the third argument mean is not known.
        public MultiPassResult(DownloadProcedure procedure, bool flag, ushort number) => (Procedure, Flag, Number) = (procedure, flag, number);
        internal DownloadProcedure Procedure { get; }
        internal bool Flag { get; }
        internal ushort Number { get; }
    }
}

namespace Knx.Ets.Sdk.AddIns.AddInViews
{
    /// <summary>A column of the lists that older versions showed for an app.</summary>
    public partial class ColumnDescriptor
    {
        public string Caption { get; set; } = "";
        public int Width { get; set; }
    }
}

#nullable disable
#pragma warning disable CS0067, CS0108, CS0114, CS0169, CS0612, CS0618, CS0649, CS0660, CS0661, CS8632, SYSLIB0051
namespace Knx.Ets.Sdk.AddIns.AddInViews
{
    using System.Windows.Controls;
    using Knx.Ets.Sdk.Project;
    using Project = global::Knx.Ets.Sdk.Project.Project;
    using Brush = global::System.Windows.Media.Brush;
    using FontStyle = global::System.Windows.FontStyle;

    [global::System.ObsoleteAttribute("Not supported any more in version 6.2 and higher")] public partial class ColumnDescriptor
    {
        public ColumnDescriptor() { }
    }

    public partial interface IAddInToolbarButton : IAddInToolbarItem
    {
    }

    public partial interface IAddInToolbarItem
    {
        bool IsEnabled { get; set; }
        bool IsVisible { get; set; }
        string Text { get; set; }
        string ToolTip { get; set; }
    }

    public partial interface IAddInToolbarMenuItem : IAddInToolbarItem
    {
        bool IsChecked { get; set; }
    }

    public partial interface IAddInToolbarToggleButton : IAddInToolbarItem
    {
        bool IsChecked { get; set; }
    }

    public partial interface IDeviceConfigurationAddIn : IEts4AddInV2, IEts4AddIn, IDisposable
    {
        FrameworkElement GetDcaUi(IEnumerable<Device> devices);
    }

    public partial interface IDeviceConfigurationLifeCycleEvent
    {
        void OnDeviceAffectingOperationIsStarting(DcaLifeCycleEventReasons reason, IEnumerable<Device> affectedDevices);
    }

    public partial interface IDialogService
    {
        MessageBoxResult ShowMessageBox(string messageBoxText, string caption, MessageBoxButton button, MessageBoxImage icon, ModalScope scope);
        bool? ShowModal(CommonDialog dialog, ModalScope scope);
        bool? ShowModal(Control dialog, ModalScope scope);
    }

    public partial interface IEditAddInConfiguration
    {
        bool ShowConfigurationDialog(XmlDocument configuration, XmlDocument userConfiguration, IDialogService dialogService);
    }

    public partial interface IEts4AddIn : IDisposable
    {
        void Ets4SelectionChanged(IEnumerable<DomObject> selectedObjects);
        FrameworkElement GetAddInUI();
        FrameworkElement GetSidebarControl(IEnumerable<Object> selectedObjects);
        void Initialize(IInitializationContext initializationContext);
        void OnProjectClosing(Project closingProject, bool changesSinceProjectOpened);
        void OnProjectOpened(Project openedProject);
        bool ShowConfigurationDialog(XmlDocument configuration, XmlDocument userConfiguration);
        void ToolbarItemClick(string itemIdentifier);
        string AppId { get; }
        XmlDocument Configuration { get; }
        XmlDocument UserConfiguration { get; }
    }

    public partial interface IEts4AddInV2 : IEts4AddIn, IDisposable
    {
        FrameworkElement GetSidebarProperties(IEnumerable<Object> selectedObjects);
    }

    public partial interface IEts5ClosableAddin
    {
        bool OnPanelClosing();
    }

    public partial interface IHostNotification
    {
        IAddInToolbarItem GetToolbarItem(string id);
        void SelectionChanged(IEnumerable<Object> selectedObjects);
        void ShowAppHelp();
        void SuggestContentSelectorWidth(double width);
    }

    public partial interface IInitializationContext
    {
        XmlDocument Configuration { get; }
        IDialogService DialogService { get; }
        IHostNotification HostNotification { get; }
        Project Project { get; }
        IEtsResources Resources { get; }
        XmlDocument UserConfiguration { get; }
    }

    public partial interface IMonitorAddIn
    {
        void InspectTelegram(ITelegram telegram);
        void ProjectSelectionChanged(Project project);
    }

    [global::System.ObsoleteAttribute("Not supported any more in version 6.2 and higher")] public partial interface IMonitorAddInSpecifyAdditionalColumns
    {
        ColumnDescriptor[] GetMonitorColumns();
    }

    public partial interface ITelegram
    {
        [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")] string[] AdditionalColumns { get; set; }
        [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")] Brush BackgroundBrush { get; set; }
        string DataPointTypeName { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
        string DestinationAddress { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
        string DestinationDescription { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
        string DestinationName { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
        string Flags { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
        [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")] FontStyle FontStyle { get; set; }
        [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")] FontWeight FontWeight { get; set; }
        [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")] Brush ForegroundBrush { get; set; }
        string Iack { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
        string Info { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
        string MediumInfo { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
        string Priority { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
        byte[] RawData { get; }
        int? RoutingCounter { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
        string Service { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
        string SourceAddress { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
        string SourceDescription { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
        string SourceName { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
        string TimestampLocal { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
        string Type { get; [global::System.ObsoleteAttribute("Not supported anymore in version 6.2 and higher")]  set; }
    }
}

#nullable restore

#pragma warning restore

// Members that the documentation of 6.3 does not list, but apps for 6.0 call.

namespace Knx.Ets.Sdk.AddIns.AddInViews
{
    public partial interface IHostNotification
    {
        void SetStatusbarText(string text1, string text2);
    }
}
