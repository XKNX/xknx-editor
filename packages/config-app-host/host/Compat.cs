#if BUILD_DRAWING
using System.Globalization;
using System.Runtime.CompilerServices;

namespace Portable.Drawing
{
    using SkiaSharp;

    /// <summary>Where a brush is used: how the world lies on the points of the picture.</summary>
    internal readonly record struct Place(SKMatrix ToPoints, SKPointI Origin, float Shift, SKSamplingOptions Sampling);

    internal abstract class GpBrush
    {
        public abstract void Into(SKPaint paint, in Place at);
        public abstract GpBrush Clone();

        protected static (SKShaderTileMode, SKShaderTileMode) Tiles(int wrap) => wrap switch
        {
            0 => (SKShaderTileMode.Repeat, SKShaderTileMode.Repeat),
            1 => (SKShaderTileMode.Mirror, SKShaderTileMode.Repeat),
            2 => (SKShaderTileMode.Repeat, SKShaderTileMode.Mirror),
            3 => (SKShaderTileMode.Mirror, SKShaderTileMode.Mirror),
            _ => (SKShaderTileMode.Decal, SKShaderTileMode.Decal),
        };
    }

    internal sealed class SolidBrush(uint color) : GpBrush
    {
        public uint Color = color;
        public override void Into(SKPaint paint, in Place at) => paint.Color = Color;
        public override GpBrush Clone() => new SolidBrush(Color);
    }

    internal sealed class HatchBrush(int style, uint fore, uint back) : GpBrush
    {
        public int Style => style;
        public uint Fore => fore;
        public uint Back => back;

        /// <summary>Eight rows of eight points each, the upper left one first.</summary>
        private static readonly ulong[] Patterns =
        [
            0xFF00000000000000, 0x8080808080808080, 0x8040201008040201, 0x0102040810204080, 0xFF80808080808080, 0x8142241818244281, 0x8000000008000000, 0x8000080080000800,
            0x8800220088002200, 0x8822882288228822, 0xAA44AA11AA44AA11, 0xAA55AA51AA55AA15, 0xAA55AA55AA55AA55, 0xEE55BB55EE55BB55, 0x77DD77DD77DD77DD, 0x77FFDDFF77FFDDFF,
            0xEFFFFEFFEFFFFEFF, 0xFFFFFFF7FFFFFF7F, 0x8844221188442211, 0x1122448811224488, 0xCC663399CC663399, 0x3366CC993366CC99, 0xC1E070381C0E0783, 0x83070E1C3870E0C1,
            0x8888888888888888, 0xFF000000FF000000, 0x5555555555555555, 0xFF00FF00FF00FF00, 0xCCCCCCCCCCCCCCCC, 0xFFFF0000FFFF0000, 0x0000884422110000, 0x0000112244880000,
            0xF00000000F000000, 0x8080808008080808, 0x8008400210012004, 0xB130031BD8C00C8D, 0x8142241881422418, 0x001825C0001825C0, 0x0102040818244281, 0xFF808080FF080808,
            0x8854224588142251, 0xAA55AA55F0F0F0F0, 0x0010081000800180, 0xAA00800080008000, 0x8000220008002200, 0x038448300C020101, 0xFF66FF99FF66FF99, 0x77898F8F7798F8F8,
            0xFF888888FF888888, 0x9966669999666699, 0xF0F0F0F00F0F0F0F, 0x8244281028448201, 0x10387CFE7C381000,
        ];

        public override unsafe void Into(SKPaint paint, in Place at)
        {
            using var tile = new SKBitmap(new SKImageInfo(8, 8, SKColorType.Bgra8888, SKAlphaType.Premul));
            var p = (uint*)tile.GetPixels();
            var (f, b) = (Imaging.PixelLayouts.Premultiply(fore), Imaging.PixelLayouts.Premultiply(back));
            for (var i = 0; i < 64; i++) p[i] = (Patterns[style] >> 63 - i & 1) != 0 ? f : b;
            tile.SetImmutable();
            using var image = SKImage.FromBitmap(tile);
            // It does not move or grow with what is drawn.
            var place = at.ToPoints.CanInvert() ? at.ToPoints.Inverse().Moved(at.Origin.X, at.Origin.Y, Maths.Prepend) : SKMatrix.Identity;
            using var shader = image.ToShader(SKShaderTileMode.Repeat, SKShaderTileMode.Repeat, SKSamplingOptions.Default, place);
            paint.Shader = shader;
        }
        public override GpBrush Clone() => new HatchBrush(style, fore, back);
    }

    internal sealed class TextureBrush(GpBitmap image, int wrap, SKRectI part) : GpBrush
    {
        public GpBitmap Image => image;
        public int Wrap = wrap;
        public SKMatrix Transform = SKMatrix.Identity;

        public override void Into(SKPaint paint, in Place at)
        {
            using var all = image.ToImage();
            using var cut = part == new SKRectI(0, 0, all.Width, all.Height) ? null : all.Subset(part);
            var (x, y) = Tiles(Wrap);
            using var shader = (cut ?? all).ToShader(x, y, at.Sampling, Transform.Moved(-at.Shift, -at.Shift, 1));
            paint.Shader = shader;
        }
        public override GpBrush Clone() => new TextureBrush((GpBitmap)image.Clone(), Wrap, part) { Transform = Transform };
    }

    /// <summary>How far the second color has come at places between 0 and 1; or colors of its own there.</summary>
    internal sealed class Blend
    {
        public float[] Factors = [1], Positions = [0];
        public SKColor[]? Colors;
        public float[] ColorPositions = [];
        public Blend Clone() => (Blend)MemberwiseClone();

        public void Set(float[] factors, float[] positions)
        {
            if (factors.Length > 1 && (positions[0] != 0 || positions[^1] != 1)) throw Maths.Wrong();
            (Factors, Positions, Colors) = (factors, positions, null);
        }
        public void Set(SKColor[] colors, float[] positions)
        {
            if (colors.Length < 2 || positions[0] != 0 || positions[^1] != 1) throw Maths.Wrong();
            (Colors, ColorPositions) = (colors, positions);
        }
        public void Triangle(float focus, float scale)
        {
            if (focus is < 0 or > 1 || scale is < 0 or > 1) throw Maths.Wrong();
            if (focus == 0) Set([scale, 0], [0, 1]);
            else if (focus == 1) Set([0, scale], [0, 1]);
            else Set([0, scale, 0], [0, focus, 1]);
        }
        /// <summary>Rises and falls as the sum of a bell does, which is cut off at twice its width.</summary>
        public void Bell(float focus, float scale)
        {
            if (focus is < 0 or > 1 || scale is < 0 or > 1) throw Maths.Wrong();
            const int steps = 255;
            static double Sum(double x)
            {
                // The sum under the bell up to x, after Abramowitz and Stegun.
                var t = 1 / (1 + .2316419 * Math.Abs(x));
                var rest = Math.Exp(-x * x / 2) / Math.Sqrt(2 * Math.PI) * t * (.319381530 + t * (-.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
                return x >= 0 ? 1 - rest : rest;
            }
            var (low, high) = (Sum(-2), Sum(2));
            float At(int i) => i == 0 ? 0 : i == steps ? scale : (float)((Sum((i / (double)steps - .5) * 4) - low) / (high - low) * scale);
            var (f, p) = (new List<float>(), new List<float>());
            if (focus > 0) for (var i = 0; i <= steps; i++) { f.Add(At(i)); p.Add(focus * i / steps); }
            if (focus < 1) for (var i = focus > 0 ? 1 : 0; i <= steps; i++) { f.Add(At(steps - i)); p.Add(i == steps ? 1 : focus + (1 - focus) * i / steps); }
            Set([.. f], [.. p]);
        }

        /// <summary>The colors between two with the factors, or those that were given.</summary>
        public (SKColor[] Colors, float[] Positions) Between(SKColor a, SKColor b) => Colors != null ? (Colors, ColorPositions)
            : Factors.Length < 2 ? ([a, b], [0, 1]) : ([.. Factors.Select(f => Maths.Mix(a, b, f))], Positions);
    }

    internal sealed class LinearBrush : GpBrush
    {
        /// <summary>The colors run from the left of this to its right; the matrix turns it as it should be.</summary>
        public readonly RectF Rect;
        public SKMatrix Transform;
        public uint First, Second;
        public int Wrap;
        public bool Gamma;
        public Blend Blend = new();

        public LinearBrush(RectF rect, SKMatrix transform, uint first, uint second, int wrap) => (Rect, Transform, First, Second, Wrap) = (rect, transform, first, second, wrap);

        public static LinearBrush Between(SKPoint a, SKPoint b, uint first, uint second, int wrap)
        {
            if (a == b) throw new OutOfMemoryException();
            var d = b - a;
            var r = new RectF(Math.Min(a.X, b.X), Math.Min(a.Y, b.Y), Math.Abs(d.X), Math.Abs(d.Y));
            if (r.Height == 0) (r.Height, r.Y) = (r.Width, r.Y - r.Width / 2);
            if (r.Width == 0) (r.Width, r.X) = (r.Height, r.X - r.Height / 2);
            var length = d.Length;
            var (c, s) = (d.X / length, d.Y / length);
            return new(r, Lying(r, new((a.X + b.X) / 2, (a.Y + b.Y) / 2), new(d.X, d.Y), Across(r, c, s)), first, second, wrap);
        }
        public static LinearBrush Turned(RectF r, float angle, bool scaled, uint first, uint second, int wrap)
        {
            if (r.Width == 0 || r.Height == 0) throw Maths.Wrong();
            var m = Maths.Turn(angle);
            var (c, s) = (m.ScaleX, m.SkewY);
            var middle = new SKPoint(r.X + r.Width / 2, r.Y + r.Height / 2);
            if (!scaled)
            {
                var along = Math.Abs(r.Width * c) + Math.Abs(r.Height * s);
                return new(r, Lying(r, middle, new(along * c, along * s), Across(r, c, s)), first, second, wrap);
            }
            // Turned in a square, which then becomes the rectangle.
            var l = Math.Abs(c) + Math.Abs(s);
            return new(r, Lying(r, middle, new(l * c * r.Width, l * s * r.Height), new(-l * s * r.Width, l * c * r.Height)), first, second, wrap);
        }
        private static SKPoint Across(RectF r, float c, float s) { var l = Math.Abs(r.Width * s) + Math.Abs(r.Height * c); return new(-l * s, l * c); }
        private static SKMatrix Lying(RectF r, SKPoint middle, SKPoint along, SKPoint across) =>
            Maths.Matrix(along.X / r.Width, along.Y / r.Width, across.X / r.Height, across.Y / r.Height, middle.X, middle.Y).Moved(-(r.X + r.Width / 2), -(r.Y + r.Height / 2), Maths.Prepend);

        public override void Into(SKPaint paint, in Place at)
        {
            var (colors, positions) = Blend.Between(First, Second);
            using var shader = SKShader.CreateLinearGradient(new(Rect.X, 0), new(Rect.X + Rect.Width, 0), colors, positions, Wrap is 1 or 3 ? SKShaderTileMode.Mirror : SKShaderTileMode.Repeat, Transform);
            paint.Shader = shader;
            paint.IsDither = false;
        }
        public override GpBrush Clone() => new LinearBrush(Rect, Transform, First, Second, Wrap) { Gamma = Gamma, Blend = Blend.Clone() };
    }

    /// <summary>From a point in the middle to the edge of a shape.</summary>
    internal sealed class PathBrush : GpBrush
    {
        public readonly GpPath Path;
        public SKMatrix Transform = SKMatrix.Identity;
        public SKPoint Center;
        public uint CenterColor = 0xFF000000;
        public uint[] Around = [0xFFFFFFFF];
        public int Wrap;
        public (float X, float Y) Focus;
        public Blend Blend = new();
        public RectF Bounds => Path.Bounds;

        public PathBrush(GpPath path, int wrap)
        {
            if (path.Points.Count < 2) throw new OutOfMemoryException();
            (Path, Wrap) = (path, wrap);
            var corners = path.Clone();
            corners.Flatten(null, 0);
            Center = new(corners.Points.Average(p => p.X), corners.Points.Average(p => p.Y));
        }
        private PathBrush(PathBrush from) => (Path, Transform, Center, CenterColor, Around, Wrap, Focus, Blend) =
            (from.Path.Clone(), from.Transform, from.Center, from.CenterColor, from.Around, from.Wrap, from.Focus, from.Blend.Clone());
        public override GpBrush Clone() => new PathBrush(this);

        public override void Into(SKPaint paint, in Place at)
        {
            var flat = Path.Clone();
            flat.Flatten(null, .1f);
            var n = flat.Points.Count;
            // What was given for the points of the path. Between two of them the color runs from one to the other.
            var given = Path.Points.Count == n ? null : Path.Points;
            SKColor Edge(int i) => Around.Length == 1 ? Around[0] : Around[Math.Min(given == null ? i % n : Nearest(given, flat.Points[i % n]), Around.Length - 1)];
            var (positions, rings) = Blend.Colors != null ? (Blend.ColorPositions, Blend.ColorPositions.Length) : Blend.Factors.Length < 2 ? ([0f, 1f], 2) : (Blend.Positions, Blend.Positions.Length);
            SKColor At(int i, int ring) => Blend.Colors != null ? Blend.Colors[ring] : Maths.Mix(Edge(i), CenterColor, Blend.Factors.Length < 2 ? positions[ring] : Blend.Factors[ring]);
            // The innermost ring is not a point when there is a focus.
            SKPoint Spot(int i, int ring)
            {
                var (p, t) = (flat.Points[i % n], positions[ring]);
                return new(p.X + (Center.X - p.X) * t * (1 - Focus.X), p.Y + (Center.Y - p.Y) * t * (1 - Focus.Y));
            }
            var (points, colors) = (new List<SKPoint>(), new List<SKColor>());
            void Corner(int i, int ring) { points.Add(Spot(i, ring)); colors.Add(At(i, ring)); }
            for (var i = 0; i < n; i++)
            {
                for (var ring = 0; ring + 1 < rings; ring++)
                {
                    Corner(i, ring); Corner(i + 1, ring); Corner(i, ring + 1);
                    Corner(i + 1, ring); Corner(i + 1, ring + 1); Corner(i, ring + 1);
                }
                if (Focus != default)
                {
                    Corner(i, rings - 1); Corner(i + 1, rings - 1);
                    points.Add(Center);
                    colors.Add(At(i, rings - 1));
                }
            }
            SKRect box = Bounds;
            using var recorder = new SKPictureRecorder();
            // A picture as a brush always begins at 0.
            var all = new SKRect(0, 0, box.Width, box.Height);
            var canvas = recorder.BeginRecording(all);
            canvas.Translate(-box.Left, -box.Top);
            using (var vertices = SKVertices.CreateCopy(SKVertexMode.Triangles, [.. points], null, [.. colors]))
            using (var plain = new SKPaint { Color = SKColors.White, IsAntialias = false }) canvas.DrawVertices(vertices, SKBlendMode.Modulate, plain);
            using var picture = recorder.EndRecording();
            var (x, y) = Tiles(Wrap);
            using var shader = SKShader.CreatePicture(picture, x, y, SKFilterMode.Nearest, Transform.Moved(box.Left, box.Top, Maths.Prepend), all);
            paint.Shader = shader;
        }
        private static int Nearest(List<SKPoint> all, SKPoint p)
        {
            var (best, at) = (float.MaxValue, 0);
            for (var i = 0; i < all.Count; i++) if (SKPoint.DistanceSquared(all[i], p) is var d && d < best) (best, at) = (d, i);
            return at;
        }
    }

    public static unsafe partial class Flat
    {
        private static GpBrush Brush(nint b) => Of<GpBrush>(b);
        private static LinearBrush Line(nint b) => Of<LinearBrush>(b);
        private static PathBrush Radial(nint b) => Of<PathBrush>(b);
        private static TextureBrush Texture(nint b) => Of<TextureBrush>(b);
        private static float[] Floats(float* p, int count) => new ReadOnlySpan<float>(p, count).ToArray();
        private static SKColor[] Colors(uint* p, int count) => [.. new ReadOnlySpan<uint>(p, count).ToArray().Select(c => (SKColor)c)];

        public static void GdipCloneBrush(nint b, nint* to) => Put(to, Brush(b).Clone());
        public static void GdipDeleteBrush(nint b) => Handles.Release(b);

        public static void GdipCreateSolidFill(uint color, nint* to) => Put(to, new SolidBrush(color));
        public static void GdipGetSolidFillColor(nint b, uint* to) => *to = Of<SolidBrush>(b).Color;
        public static void GdipSetSolidFillColor(nint b, uint to) => Of<SolidBrush>(b).Color = to;

        public static void GdipCreateHatchBrush(int style, uint fore, uint back, nint* to) => Put(to, new HatchBrush(style is >= 0 and < 53 ? style : throw Maths.Wrong(), fore, back));
        public static void GdipGetHatchStyle(nint b, int* to) => *to = Of<HatchBrush>(b).Style;
        public static void GdipGetHatchForegroundColor(nint b, uint* to) => *to = Of<HatchBrush>(b).Fore;
        public static void GdipGetHatchBackgroundColor(nint b, uint* to) => *to = Of<HatchBrush>(b).Back;

        public static void GdipCreateTexture(nint image, int wrap, nint* to) => Put(to, new TextureBrush((GpBitmap)Bits(image).Clone(), wrap, new(0, 0, Bits(image).Width, Bits(image).Height)));
        public static void GdipCreateTexture2(nint image, int wrap, float x, float y, float w, float h, nint* to) => Textured(Bits(image), wrap, x, y, w, h, to);
        public static void GdipCreateTextureIA(nint image, nint attributes, float x, float y, float w, float h, nint* to) =>
            Textured(attributes == 0 ? Bits(image) : Of<GpAttributes>(attributes).Apply(Bits(image), ImageAdjust.Brush), wrap: attributes == 0 ? 0 : Of<GpAttributes>(attributes).Wrap, x, y, w, h, to);
        private static void Textured(GpBitmap image, int wrap, float x, float y, float w, float h, nint* to)
        {
            var part = new SKRectI((int)x, (int)y, (int)(x + w), (int)(y + h));
            // What System.Drawing has always said to a part that is not in the picture.
            if (part.Width <= 0 || part.Height <= 0 || part.Left < 0 || part.Top < 0 || part.Right > image.Width || part.Bottom > image.Height) throw new OutOfMemoryException();
            Put(to, new TextureBrush((GpBitmap)image.Clone(), wrap, part));
        }
        public static void GdipGetTextureImage(nint b, nint* to) => Put(to, Texture(b).Image.Clone());
        public static void GdipGetTextureWrapMode(nint b, int* to) => *to = Texture(b).Wrap;
        public static void GdipSetTextureWrapMode(nint b, int to) => Texture(b).Wrap = to;
        public static void GdipGetTextureTransform(nint b, nint m) => Mat(m) = Texture(b).Transform;
        public static void GdipSetTextureTransform(nint b, nint m) => Texture(b).Transform = Mat(m);
        public static void GdipResetTextureTransform(nint b) => Texture(b).Transform = SKMatrix.Identity;
        public static void GdipMultiplyTextureTransform(nint b, nint m, int order) => Texture(b).Transform = Texture(b).Transform.Join(Mat(m), order);
        public static void GdipTranslateTextureTransform(nint b, float x, float y, int order) => Texture(b).Transform = Texture(b).Transform.Moved(x, y, order);
        public static void GdipScaleTextureTransform(nint b, float x, float y, int order) => Texture(b).Transform = Texture(b).Transform.Scaled(x, y, order);
        public static void GdipRotateTextureTransform(nint b, float angle, int order) => Texture(b).Transform = Texture(b).Transform.Turned(angle, order);

        public static void GdipCreateLineBrush(SKPoint* a, SKPoint* b, uint first, uint second, int wrap, nint* to) => Put(to, LinearBrush.Between(*a, *b, first, second, Lasting(wrap)));
        public static void GdipCreateLineBrushFromRect(RectF* r, uint first, uint second, int mode, int wrap, nint* to) => Put(to, LinearBrush.Turned(*r, mode switch { 0 => 0, 1 => 90, 2 => 45, _ => 135 }, true, first, second, Lasting(wrap)));
        public static void GdipCreateLineBrushFromRectWithAngle(RectF* r, uint first, uint second, float angle, int scaled, int wrap, nint* to) => Put(to, LinearBrush.Turned(*r, angle, scaled != 0, first, second, Lasting(wrap)));
        /// <summary>Colors that run along a line have to go on behind its end.</summary>
        private static int Lasting(int wrap) => wrap is >= 0 and < 4 ? wrap : throw Maths.Wrong();
        public static void GdipGetLineRect(nint b, RectF* to) => *to = Line(b).Rect;
        public static void GdipGetLineColors(nint b, uint* to) => (to[0], to[1]) = (Line(b).First, Line(b).Second);
        public static void GdipSetLineColors(nint b, uint first, uint second) => (Line(b).First, Line(b).Second) = (first, second);
        public static void GdipGetLineGammaCorrection(nint b, int* to) => *to = Told(Line(b).Gamma);
        public static void GdipSetLineGammaCorrection(nint b, int to) => Line(b).Gamma = to != 0;
        public static void GdipGetLineWrapMode(nint b, int* to) => *to = Line(b).Wrap;
        public static void GdipSetLineWrapMode(nint b, int to) => Line(b).Wrap = Lasting(to);
        public static void GdipGetLineBlendCount(nint b, int* to) => *to = Line(b).Blend.Factors.Length;
        public static void GdipGetLineBlend(nint b, float* f, float* p, int count) { Fill(f, Line(b).Blend.Factors, count); Fill(p, Line(b).Blend.Positions, count); }
        public static void GdipSetLineBlend(nint b, float* f, float* p, int count) => Line(b).Blend.Set(Floats(f, count), Floats(p, count));
        public static void GdipGetLinePresetBlendCount(nint b, int* to) => *to = Line(b).Blend.Colors?.Length ?? 0;
        public static void GdipGetLinePresetBlend(nint b, uint* c, float* p, int count) => Give(Line(b).Blend, c, p, count);
        public static void GdipSetLinePresetBlend(nint b, uint* c, float* p, int count) => Line(b).Blend.Set(Colors(c, count), Floats(p, count));
        public static void GdipSetLineLinearBlend(nint b, float focus, float scale) => Line(b).Blend.Triangle(focus, scale);
        public static void GdipSetLineSigmaBlend(nint b, float focus, float scale) => Line(b).Blend.Bell(focus, scale);
        private static void Give(Blend b, uint* c, float* p, int count)
        {
            if (b.Colors == null) throw Maths.Wrong();
            for (var i = 0; i < count && i < b.Colors.Length; i++) (c[i], p[i]) = ((uint)b.Colors[i], b.ColorPositions[i]);
        }
        public static void GdipGetLineTransform(nint b, nint m) => Mat(m) = Line(b).Transform;
        public static void GdipSetLineTransform(nint b, nint m) => Line(b).Transform = Mat(m);
        public static void GdipResetLineTransform(nint b) => Line(b).Transform = SKMatrix.Identity;
        public static void GdipMultiplyLineTransform(nint b, nint m, int order) => Line(b).Transform = Line(b).Transform.Join(Mat(m), order);
        public static void GdipTranslateLineTransform(nint b, float x, float y, int order) => Line(b).Transform = Line(b).Transform.Moved(x, y, order);
        public static void GdipScaleLineTransform(nint b, float x, float y, int order) => Line(b).Transform = Line(b).Transform.Scaled(x, y, order);
        public static void GdipRotateLineTransform(nint b, float angle, int order) => Line(b).Transform = Line(b).Transform.Turned(angle, order);

        public static void GdipCreatePathGradient(SKPoint* p, int count, int wrap, nint* to) => Put(to, Around(Maths.Points(p, count), wrap));
        public static void GdipCreatePathGradientI(SKPointI* p, int count, int wrap, nint* to) => Put(to, Around(Maths.Points(p, count), wrap));
        public static void GdipCreatePathGradientFromPath(nint p, nint* to) => Put(to, new PathBrush(Path(p).Clone(), 4));
        private static PathBrush Around(SKPoint[] points, int wrap) { var p = new GpPath(); p.Lines(points); p.CloseFigure(); return new(p, wrap); }
        public static void GdipGetPathGradientRect(nint b, RectF* to) => *to = Radial(b).Bounds;
        public static void GdipGetPathGradientCenterPoint(nint b, SKPoint* to) => *to = Radial(b).Center;
        public static void GdipSetPathGradientCenterPoint(nint b, SKPoint* to) => Radial(b).Center = *to;
        public static void GdipGetPathGradientCenterColor(nint b, uint* to) => *to = Radial(b).CenterColor;
        public static void GdipSetPathGradientCenterColor(nint b, uint to) => Radial(b).CenterColor = to;
        public static void GdipGetPathGradientSurroundColorCount(nint b, int* to) => *to = Radial(b).Path.Points.Count;
        public static void GdipGetPathGradientSurroundColorsWithCount(nint b, uint* to, int* count)
        {
            var all = Radial(b).Around;
            for (var i = 0; i < *count; i++) to[i] = all[Math.Min(i, all.Length - 1)];
            *count = all.Length;
        }
        public static void GdipSetPathGradientSurroundColorsWithCount(nint b, uint* from, int* count) =>
            Radial(b).Around = *count > 0 && *count <= Radial(b).Path.Points.Count ? new ReadOnlySpan<uint>(from, *count).ToArray() : throw Maths.Wrong();
        public static void GdipGetPathGradientWrapMode(nint b, int* to) => *to = Radial(b).Wrap;
        public static void GdipSetPathGradientWrapMode(nint b, int to) => Radial(b).Wrap = to;
        public static void GdipGetPathGradientFocusScales(nint b, float* x, float* y) => (*x, *y) = Radial(b).Focus;
        public static void GdipSetPathGradientFocusScales(nint b, float x, float y) => Radial(b).Focus = (x, y);
        public static void GdipGetPathGradientBlendCount(nint b, int* to) => *to = Radial(b).Blend.Factors.Length;
        public static void GdipGetPathGradientBlend(nint b, float* f, float* p, int count) { Fill(f, Radial(b).Blend.Factors, count); Fill(p, Radial(b).Blend.Positions, count); }
        public static void GdipSetPathGradientBlend(nint b, float* f, float* p, int count) => Radial(b).Blend.Set(Floats(f, count), Floats(p, count));
        public static void GdipGetPathGradientPresetBlendCount(nint b, int* to) => *to = Radial(b).Blend.Colors?.Length ?? 0;
        public static void GdipGetPathGradientPresetBlend(nint b, uint* c, float* p, int count) => Give(Radial(b).Blend, c, p, count);
        public static void GdipSetPathGradientPresetBlend(nint b, uint* c, float* p, int count) => Radial(b).Blend.Set(Colors(c, count), Floats(p, count));
        public static void GdipSetPathGradientLinearBlend(nint b, float focus, float scale) => Radial(b).Blend.Triangle(focus, scale);
        public static void GdipSetPathGradientSigmaBlend(nint b, float focus, float scale) => Radial(b).Blend.Bell(focus, scale);
        public static void GdipGetPathGradientTransform(nint b, nint m) => Mat(m) = Radial(b).Transform;
        public static void GdipSetPathGradientTransform(nint b, nint m) => Radial(b).Transform = Mat(m);
        public static void GdipResetPathGradientTransform(nint b) => Radial(b).Transform = SKMatrix.Identity;
        public static void GdipMultiplyPathGradientTransform(nint b, nint m, int order) => Radial(b).Transform = Radial(b).Transform.Join(Mat(m), order);
        public static void GdipTranslatePathGradientTransform(nint b, float x, float y, int order) => Radial(b).Transform = Radial(b).Transform.Moved(x, y, order);
        public static void GdipScalePathGradientTransform(nint b, float x, float y, int order) => Radial(b).Transform = Radial(b).Transform.Scaled(x, y, order);
        public static void GdipRotatePathGradientTransform(nint b, float angle, int order) => Radial(b).Transform = Radial(b).Transform.Turned(angle, order);
    }
}

namespace Portable.Drawing
{
    using System.Buffers.Binary;
    using System.Runtime.InteropServices;
    using Portable.Imaging;
    using Portable.Windows;
    using SkiaSharp;

    /// <summary>What older functions of Windows draw on.</summary>
    internal sealed class Dc(GpBitmap? bitmap) : IDisposable
    {
        public GpBitmap? Bitmap = bitmap;
        /// <summary>For a printer: what it prints.</summary>
        public Pages? Pages;
        public IGround? Ground => Bitmap ?? (IGround?)Pages;
        public bool IsMemory;
        public SKPointI Origin, Window;
        public GpRegion Clip = new();
        public uint Text, Back = 0xFFFFFF;
        public int Opaque = 2, Map = 1, Mix = 13;
        /// <summary>By what they are: the numbers of what is chosen.</summary>
        public Dictionary<Type, nint> Chosen = [];
        private readonly List<(SKPointI, SKPointI, GpRegion, Dictionary<Type, nint>)> _kept = [];

        public GpFont? Font => Chosen.TryGetValue(typeof(GdiFont), out var f) && Handles.Find<GdiFont>(f) is { } g ? Flat.FontOf(g.Log) : null;

        public int Keep() { _kept.Add((Origin, Window, Clip.Clone(), new(Chosen))); return _kept.Count; }
        public bool Back_(int to)
        {
            // Below 0 it counts from the last one.
            if (to < 0) to += _kept.Count + 1;
            if (to < 1 || to > _kept.Count) return false;
            (Origin, Window, Clip, Chosen) = _kept[to - 1];
            _kept.RemoveRange(to - 1, _kept.Count - to + 1);
            return true;
        }
        public void Draw(Action<GpGraphics> draw) { if (Ground != null) draw(new(this)); }
        public void Dispose() => Bitmap?.Sync();
    }

    /// <summary>An icon as older parts of Windows hand it on. System.Drawing asks it for a file.</summary>
    internal static unsafe class OldPicture
    {
        private struct Head { public nint* Table; public nint Icon; public int Count; }
        private static readonly nint* Table = Make();
        private static nint* Make()
        {
            var t = (nint*)NativeMemory.Alloc(17, (nuint)sizeof(nint));
            for (var i = 0; i < 17; i++) t[i] = (nint)(delegate* unmanaged[Stdcall]<int>)&None;
            t[0] = (nint)(delegate* unmanaged[Stdcall]<Head*, Guid*, Head**, int>)&Query;
            t[1] = (nint)(delegate* unmanaged[Stdcall]<Head*, int>)&AddRef;
            t[2] = (nint)(delegate* unmanaged[Stdcall]<Head*, int>)&Release;
            t[3] = (nint)(delegate* unmanaged[Stdcall]<Head*, int*, int>)&Handle;
            t[5] = (nint)(delegate* unmanaged[Stdcall]<Head*, short*, int>)&Kind;
            t[15] = (nint)(delegate* unmanaged[Stdcall]<Head*, nint, int, int*, int>)&Save;
            return t;
        }
        public static nint Of(nint icon)
        {
            var h = (Head*)NativeMemory.Alloc((nuint)sizeof(Head));
            *h = new() { Table = Table, Icon = icon, Count = 1 };
            Handles.AddRef(icon);
            return (nint)h;
        }
        [UnmanagedCallersOnly(CallConvs = [typeof(CallConvStdcall)])] private static int None() => unchecked((int)0x80004001);
        [UnmanagedCallersOnly(CallConvs = [typeof(CallConvStdcall)])] private static int Query(Head* me, Guid* what, Head** to) { *to = me; return Interlocked.Increment(ref me->Count) > 0 ? 0 : 1; }
        [UnmanagedCallersOnly(CallConvs = [typeof(CallConvStdcall)])] private static int AddRef(Head* me) => Interlocked.Increment(ref me->Count);
        [UnmanagedCallersOnly(CallConvs = [typeof(CallConvStdcall)])]
        private static int Release(Head* me)
        {
            var left = Interlocked.Decrement(ref me->Count);
            if (left == 0) { Handles.Release(me->Icon); NativeMemory.Free(me); }
            return left;
        }
        [UnmanagedCallersOnly(CallConvs = [typeof(CallConvStdcall)])] private static int Handle(Head* me, int* to) { *to = (int)me->Icon; return 0; }
        [UnmanagedCallersOnly(CallConvs = [typeof(CallConvStdcall)])] private static int Kind(Head* me, short* to) { *to = 3; return 0; }
        [UnmanagedCallersOnly(CallConvs = [typeof(CallConvStdcall)])]
        private static int Save(Head* me, nint stream, int copy, int* size)
        {
            try
            {
                if (Handles.Find<Cursor>(me->Icon)?.Picture is not { } p) return unchecked((int)0x80004005);
                var file = FileOf(p);
                new ComStream(stream).Write(file, 0, file.Length);
                if (size != null) *size = file.Length;
                return 0;
            }
            catch (Exception e) { return Marshal.GetHRForException(e); }
        }

        /// <summary>An .ico file with one picture: colours with alpha, the lowest row first, and after them the mask.</summary>
        public static byte[] FileOf(SKImage icon)
        {
            using var b = Gui.PointsOf(icon, Formats.Argb32);
            var (row, mask) = (4 * b.Width, (b.Width + 31) / 32 * 4);
            var size = 40 + (row + mask) * b.Height;
            var f = new byte[22 + size];
            void Int(int at, int value) => BinaryPrimitives.WriteInt32LittleEndian(f.AsSpan(at), value);
            (f[2], f[4], f[6], f[7], f[10], f[12]) = (1, 1, (byte)b.Width, (byte)b.Height, 1, 32);
            Int(14, size); Int(18, 22); Int(22, 40); Int(26, b.Width); Int(30, 2 * b.Height);
            (f[34], f[36]) = (1, 32);
            Int(42, (row + mask) * b.Height);
            for (var y = 0; y < b.Height; y++)
            {
                var line = new ReadOnlySpan<byte>(b.Row(b.Height - 1 - y), row);
                line.CopyTo(f.AsSpan(62 + y * row));
                for (var x = 0; x < b.Width; x++) if (line[4 * x + 3] == 0) f[62 + b.Height * row + y * mask + (x >> 3)] |= (byte)(0x80 >> (x & 7));
            }
            return f;
        }
    }

    internal sealed record GdiFont(Flat.LogFont Log);
    internal sealed record Stock(int Kind);

    /// <summary>What belongs to the system: its font, its screen, its pictures.</summary>
    internal static class Gui
    {
        private static readonly Dictionary<int, nint> Icons = [], Objects = [];

        public static GpFont Font { get; } = new(GpFamily.Any("Segoe UI", "Arial"), 12, 0, 0);
        public static Flat.LogFont Log(string name, int height)
        {
            var l = new Flat.LogFont { Height = -height, Weight = 400, CharSet = 1, Quality = 5 };
            unsafe { for (var i = 0; i < name.Length; i++) l.Name[i] = name[i]; }
            return l;
        }

        public static SKSizeI Screen
        {
            get
            {
                // A program without windows has no screen, and one in a terminal has cells.
                try { if (!Cells.On && Portable.Windows.Screen.Primary.Bounds is { Width: > 0 } b) return new(b.Width, b.Height); }
                catch (InvalidOperationException) { }
                return new(1920, 1080);
            }
        }

        public static nint Object(int what)
        {
            lock (Objects)
                return Objects.TryGetValue(what, out var h) ? h : Objects[what] = Handles.Add(what is >= 10 and <= 17 ? new GdiFont(Log("Microsoft Sans Serif", 11) with { CharSet = 0 }) : new Stock(what is 6 or 7 or 8 or 19 ? 1 : what == 15 ? 5 : 2));
        }

        public static nint IconOf(int what)
        {
            lock (Icons) return Icons.TryGetValue(what, out var h) ? h : Icons[what] = Handles.Add(new Cursor { Picture = Draw(what, 32) });
        }

        /// <summary>The numbers are those of Windows: 32512 program, 32513 stop, 32514 question, 32515 warning, 32516 information, 32518 shield; 0 a file.</summary>
        public static SKImage Draw(int what, int size)
        {
            using var s = SKSurface.Create(new SKImageInfo(size, size, SKColorType.Bgra8888, SKAlphaType.Premul));
            var c = s.Canvas;
            c.Scale(size / 32f);
            using var p = new SKPaint { IsAntialias = true };
            void Fill(uint color, Action<SKPath> make) { using var path = new SKPath(); make(path); p.Style = SKPaintStyle.Fill; p.Color = color; c.DrawPath(path, p); }
            void Line(uint color, float width, params SKPoint[] at) { using var path = new SKPath(); path.AddPoly(at, false); (p.Style, p.Color, p.StrokeWidth, p.StrokeCap, p.StrokeJoin) = (SKPaintStyle.Stroke, color, width, SKStrokeCap.Round, SKStrokeJoin.Round); c.DrawPath(path, p); }
            switch (what)
            {
                case 32513:
                    Fill(0xFFE81123, x => x.AddCircle(16, 16, 14.5f));
                    Line(0xFFFFFFFF, 3, new(11, 11), new(21, 21));
                    Line(0xFFFFFFFF, 3, new(21, 11), new(11, 21));
                    break;
                case 32514:
                    Fill(0xFF0078D7, x => x.AddCircle(16, 16, 14.5f));
                    using (var hook = new SKPath())
                    {
                        hook.MoveTo(11.5f, 12);
                        hook.CubicTo(11.5f, 6, 20.5f, 6, 20.5f, 12);
                        hook.CubicTo(20.5f, 15.5f, 16, 15.5f, 16, 19);
                        (p.Style, p.Color, p.StrokeWidth, p.StrokeCap) = (SKPaintStyle.Stroke, 0xFFFFFFFF, 2.8f, SKStrokeCap.Round);
                        c.DrawPath(hook, p);
                    }
                    Fill(0xFFFFFFFF, x => x.AddCircle(16, 24, 1.9f));
                    break;
                case 32515:
                    Fill(0xFFFFB900, x => { x.MoveTo(16, 2); x.LineTo(30.5f, 28.5f); x.LineTo(1.5f, 28.5f); x.Close(); });
                    Line(0xFF000000, 3, new(16, 12), new(16, 19));
                    Fill(0xFF000000, x => x.AddCircle(16, 24.2f, 1.8f));
                    break;
                case 32516:
                    Fill(0xFF0078D7, x => x.AddCircle(16, 16, 14.5f));
                    Line(0xFFFFFFFF, 3, new(16, 15), new(16, 23));
                    Fill(0xFFFFFFFF, x => x.AddCircle(16, 9.2f, 2));
                    break;
                case 32518:
                    Fill(0xFF0078D7, x => { x.MoveTo(16, 1.5f); x.CubicTo(20, 5, 25, 6, 29, 6); x.CubicTo(29, 18, 25, 26, 16, 30.5f); x.CubicTo(7, 26, 3, 18, 3, 6); x.CubicTo(7, 6, 12, 5, 16, 1.5f); x.Close(); });
                    Fill(0xFFFFB900, x => { x.MoveTo(16, 4.5f); x.CubicTo(19, 7, 23, 8.2f, 26.5f, 8.5f); x.LineTo(26, 16); x.LineTo(16, 16); x.Close(); });
                    Fill(0xFFFFB900, x => { x.MoveTo(6, 16); x.LineTo(16, 16); x.LineTo(16, 27.5f); x.CubicTo(10, 24.5f, 7, 20, 6, 16); x.Close(); });
                    break;
                case 0:
                    Fill(0xFF8A8A8A, x => { x.MoveTo(6, 1.5f); x.LineTo(20, 1.5f); x.LineTo(27, 8.5f); x.LineTo(27, 30.5f); x.LineTo(6, 30.5f); x.Close(); });
                    Fill(0xFFFFFFFF, x => { x.MoveTo(7, 2.5f); x.LineTo(19.5f, 2.5f); x.LineTo(26, 9); x.LineTo(26, 29.5f); x.LineTo(7, 29.5f); x.Close(); });
                    Line(0xFF8A8A8A, 1, new(19.5f, 2.5f), new(19.5f, 9), new(26, 9));
                    break;
                default:
                    Fill(0xFF6D6D6D, x => x.AddRect(new(2, 4, 30, 28)));
                    Fill(0xFFFFFFFF, x => x.AddRect(new(3, 10, 29, 27)));
                    Fill(0xFF0078D7, x => x.AddRect(new(3, 5, 29, 10)));
                    break;
            }
            return s.Snapshot();
        }

        /// <summary>An icon with the points of a bitmap as they are now. It keeps them when the bitmap changes or goes.</summary>
        public static nint IconOf(GpBitmap b) => Handles.Add(new Cursor { Picture = b.ToImage() });
        /// <summary>The points of an icon, not multiplied with their alpha.</summary>
        public static unsafe GpBitmap PointsOf(SKImage icon, int format)
        {
            var b = new GpBitmap(icon.Width, icon.Height, format);
            icon.ReadPixels(new(b.Width, b.Height, SKColorType.Bgra8888, SKAlphaType.Unpremul), (nint)b.Scan0, b.Stride, 0, 0);
            return b;
        }
        /// <summary>The same four bytes for each point, called something else.</summary>
        public static unsafe GpBitmap Called(Picture from, int format)
        {
            var b = new GpBitmap(from.Width, from.Height, format) { Dpi = (from.DpiX, from.DpiY) };
            from.Copy(new(0, 0, b.Width, b.Height), b.Stride, b.Scan0);
            return b;
        }
    }

    public static unsafe partial class Flat
    {
        private static Cursor? IconAt(nint h) => Handles.Find<Cursor>(h);

        // Between GDI+ and what Windows had before.

        public static void GdipCreateHBITMAPFromBitmap(nint image, nint* to, uint back)
        {
            var from = Bits(image);
            var b = new GpBitmap(from.Width, from.Height, Formats.PArgb32);
            var row = new uint[b.Width];
            fixed (uint* r = row)
                for (var y = 0; y < b.Height; y++)
                {
                    from.Read(0, y, b.Width, r);
                    var line = (uint*)b.Row(y);
                    for (var x = 0; x < b.Width; x++)
                    {
                        // The colour behind shows through, but how much of it does stays in the fourth byte.
                        var (p, rest) = (PixelLayouts.Premultiply(r[x]), 255 - (r[x] >> 24));
                        uint One(int s) => (p >> s & 255) + ((back >> s & 255) * rest + 127) / 255 << s;
                        line[x] = rest == 0 ? p : p & 0xFF000000 | One(0) | One(8) | One(16);
                    }
                }
            Put(to, b);
        }
        public static void GdipCreateBitmapFromHBITMAP(nint h, nint palette, nint* to)
        {
            var b = Of<Picture>(h);
            Put(to, b.Layout.Bits() == 32 ? Gui.Called(b, Formats.Rgb32) : GpBitmap.Of(b));
        }
        public static void GdipCreateHICONFromBitmap(nint image, nint* to) => *to = Gui.IconOf(Bits(image));
        public static void GdipCreateBitmapFromHICON(nint icon, nint* to) => Put(to, IconAt(icon)?.Picture is { } p ? Gui.PointsOf(p, Formats.Argb32) : throw Maths.Wrong());
        public static nint GdipCreateHalftonePalette() => Gui.Object(15);

        // Icons.

        public struct IconInfo { internal int IsIcon, X, Y; internal nint Mask, Colors; }
        public static int GetIconInfo(nint icon, IconInfo* to)
        {
            if (IconAt(icon) is not { Picture: { } p } i) return 0;
            var colors = Gui.PointsOf(p, Formats.Rgb32);
            var mask = new GpBitmap(p.Width, p.Height, Formats.Indexed1);
            for (var y = 0; y < p.Height; y++)
                for (var x = 0; x < p.Width; x++)
                    if (((uint*)colors.Row(y))[x] >> 24 == 0) mask.Row(y)[x >> 3] |= (byte)(0x80 >> (x & 7));
            *to = new() { IsIcon = Told(i.HotX == 0 && i.HotY == 0), X = i.HotX, Y = i.HotY, Mask = New(mask), Colors = New(colors) };
            return 1;
        }
        public static nint CreateIconFromResourceEx(byte* bits, uint size, int isIcon, uint version, int width, int height, uint flags)
        {
            var data = new ReadOnlySpan<byte>(bits, (int)size).ToArray();
            var (x, y) = (0, 0);
            if (isIcon == 0) (x, y, data) = (BitConverter.ToInt16(data), BitConverter.ToInt16(data, 2), data[4..]);
            var file = new byte[22 + data.Length];
            // A file with one picture.
            (file[2], file[4], file[10], file[18]) = (1, 1, 1, 22);
            if (data is not [0x89, 0x50, ..] && data.Length > 16) (file[6], file[7], file[12]) = (data[4], (byte)(BitConverter.ToInt32(data, 8) / 2), data[14]);
            BinaryPrimitives.WriteInt32LittleEndian(file.AsSpan(14), data.Length);
            data.CopyTo(file, 22);
            if (Decoder.Open(file)?.Frames is not { Count: > 0 } frames) return 0;
            return New(new Cursor { Picture = frames[0].ToImage(), HotX = x, HotY = y });
        }
        public struct PictureInfo { internal uint Size, Kind; internal nint Handle; }
        public static int OleCreatePictureIndirect(PictureInfo* from, Guid* what, int own, nint* to)
        {
            if (from->Kind != 3) return unchecked((int)0x80004001);
            *to = OldPicture.Of(from->Handle);
            return 0;
        }
        public static int DestroyIcon(nint icon) { Handles.Release(icon); return 1; }
        public static int DestroyCursor(nint icon) { Handles.Release(icon); return 1; }
        public static nint LoadIconW(nint module, char* name) => (nint)name is > 0 and < 0x10000 and var id ? Gui.IconOf((int)id) : 0;
        public static nint CopyImage(nint h, uint kind, int width, int height, uint flags)
        {
            if (kind == 0) return Handles.Find<GpBitmap>(h) is { } b ? New(b.Clone()) : 0;
            if (IconAt(h) is not { Picture: { } p } i) return 0;
            if (width == 0 || height == 0) (width, height) = (p.Width, p.Height);
            return New(new Cursor { Picture = Sized(p, width, height), HotX = i.HotX, HotY = i.HotY });
        }
        private static SKImage Sized(SKImage from, int width, int height)
        {
            using var s = SKSurface.Create(new SKImageInfo(width, height, SKColorType.Bgra8888, SKAlphaType.Premul));
            s.Canvas.DrawImage(from, new SKRect(0, 0, width, height), width == from.Width && height == from.Height ? SKSamplingOptions.Default : new(SKFilterMode.Linear, SKMipmapMode.Linear));
            return s.Snapshot();
        }
        public static int DrawIconEx(nint dc, int x, int y, nint icon, int width, int height, uint step, nint brush, uint flags)
        {
            if (Handles.Find<Dc>(dc) is not { } d || IconAt(icon)?.Picture is not { } p) return 0;
            if (width == 0) width = (flags & 8) != 0 ? 32 : p.Width;
            if (height == 0) height = (flags & 8) != 0 ? 32 : p.Height;
            using var b = Gui.PointsOf(p, Formats.Argb32);
            d.Draw(g => { g.Interpolation = 7; g.Image(b, new(0, 0, b.Width, b.Height), new RectF(x, y, width, height)); });
            return 1;
        }

        private static nint IconIn(string path, int size)
        {
            if (path.EndsWith(".ico", StringComparison.OrdinalIgnoreCase) && File.Exists(path) && Decoder.Open(File.ReadAllBytes(path))?.Frames is { Count: > 0 } all)
            {
                using var best = all.OrderBy(f => f.Width < size).ThenBy(f => Math.Abs(f.Width - size)).First().ToImage();
                return New(new Cursor { Picture = Sized(best, size, size) });
            }
            return New(new Cursor { Picture = Gui.Draw(Path_(path) is ".exe" or ".dll" or "" ? 32512 : 0, size) });
        }
        private static string Path_(string path) => System.IO.Path.GetExtension(path).ToLowerInvariant();
        public static nint ExtractAssociatedIconW(nint module, char* path, ushort* index) => IconIn(new string(path), 32);
        public static int SHDefExtractIconW(char* path, int index, uint flags, nint* large, nint* small, uint sizes)
        {
            var name = new string(path);
            // The stock pictures have no file here, so the name says which one it is.
            nint Of(int size) => name.StartsWith("stock:") ? New(new Cursor { Picture = Gui.Draw(index, size) }) : IconIn(name, size);
            if (large != null) *large = Of((int)(sizes & 0xFFFF) is > 0 and var l ? l : 32);
            if (small != null) *small = Of((int)(sizes >> 16) is > 0 and var s ? s : 16);
            return 0;
        }
        public struct StockIcon { internal uint Size; internal nint Icon; internal int System, Index; internal fixed char Path[260]; }
        public static int SHGetStockIconInfo(int what, uint flags, StockIcon* to)
        {
            var kind = what switch { 77 => 32518, 78 => 32515, 79 => 32516, 80 => 32513, 23 => 32514, 2 => 32512, _ => 0 };
            if ((flags & 0x100) != 0) to->Icon = New(new Cursor { Picture = Gui.Draw(kind, (flags & 1) != 0 ? 16 : 32) });
            to->Index = kind;
            "stock:\0".CopyTo(new Span<char>(to->Path, 260));
            return 0;
        }

        // What older functions draw on.

        public static nint GetDC(nint window) => New(new Dc(null));
        public static nint GetDCEx(nint window, nint region, uint flags) => New(new Dc(null));
        public static int ReleaseDC(nint window, nint dc) { Handles.Release(dc); return 1; }
        public static nint CreateCompatibleDC(nint dc) { var d = new Dc(null) { IsMemory = true }; d.Chosen[typeof(GpBitmap)] = Gui.Object(-1); return New(d); }
        public static int DeleteDC(nint dc) { Handles.Release(dc); return 1; }
        public static nint WindowFromDC(nint dc) => 0;
        public static int SaveDC(nint dc) => Handles.Find<Dc>(dc)?.Keep() ?? 0;
        public static int RestoreDC(nint dc, int to) => Told(Handles.Find<Dc>(dc)?.Back_(to) ?? false);
        public static int GetDeviceCaps(nint dc, int what) => PagesOf(dc) is { } p ? p.Say(what) : what switch
        {
            2 => 1, 4 => 508, 6 => 286, 8 or 118 => Gui.Screen.Width, 10 or 117 => Gui.Screen.Height, 12 => 32, 14 => 1, 24 => -1, 38 => 0x7E99,
            88 => (int)(Handles.Find<Dc>(dc)?.Bitmap?.DpiX ?? 96), 90 => (int)(Handles.Find<Dc>(dc)?.Bitmap?.DpiY ?? 96), _ => 0,
        };
        public static uint SetTextColor(nint dc, uint to) { if (Handles.Find<Dc>(dc) is not { } d) return uint.MaxValue; var old = d.Text; d.Text = to; return old; }
        public static uint SetBkColor(nint dc, uint to) { if (Handles.Find<Dc>(dc) is not { } d) return uint.MaxValue; var old = d.Back; d.Back = to; return old; }
        public static int SetBkMode(nint dc, int to) { if (Handles.Find<Dc>(dc) is not { } d) return 0; var old = d.Opaque; d.Opaque = to; return old; }
        public static int SetMapMode(nint dc, int to) { if (Handles.Find<Dc>(dc) is not { } d) return 0; var old = d.Map; d.Map = to; return old; }
        public static int SetROP2(nint dc, int to) { if (Handles.Find<Dc>(dc) is not { } d) return 0; var old = d.Mix; d.Mix = to; return old; }
        public static int GetViewportOrgEx(nint dc, SKPointI* to) { *to = Handles.Find<Dc>(dc)?.Origin ?? default; return 1; }
        public static int GetWindowOrgEx(nint dc, SKPointI* to) { *to = Handles.Find<Dc>(dc)?.Window ?? default; return 1; }
        public static int GetViewportExtEx(nint dc, SKSizeI* to) { *to = new(1, 1); return 1; }
        public static int OffsetViewportOrgEx(nint dc, int x, int y, SKPointI* old)
        {
            if (Handles.Find<Dc>(dc) is not { } d) return 0;
            if (old != null) *old = d.Origin;
            d.Origin = new(d.Origin.X + x, d.Origin.Y + y);
            return 1;
        }
        public static int GetWorldTransform(nint dc, float* to) { (to[0], to[1], to[2], to[3], to[4], to[5]) = (1, 0, 0, 1, 0, 0); return 1; }

        private static int KindOf(GpRegion r) => r.IsEmpty ? 1 : r.Shape?.IsRect != false ? 2 : 3;
        public static nint CreateRectRgn(int left, int top, int right, int bottom) => Portable.Windows.Region.Rectangle(left, top, right, bottom);
        public static int CombineRgn(nint to, nint a, nint b, int how) => Portable.Windows.Region.Combine(to, a, b, how);
        public static int GetClipRgn(nint dc, nint region)
        {
            if (Handles.Find<Dc>(dc) is not { } d || Handles.Find<Portable.Windows.Region>(region) is not { } r) return -1;
            if (d.Clip.Shape is not { } s) return 0;
            r.Shape.Reset();
            r.Shape.AddPath(s);
            return 1;
        }
        public static int SelectClipRgn(nint dc, nint region)
        {
            if (Handles.Find<Dc>(dc) is not { } d) return 0;
            d.Clip = region == 0 ? new() : new(new SKPath(Of<Portable.Windows.Region>(region).Shape));
            return KindOf(d.Clip);
        }
        public static int IntersectClipRect(nint dc, int left, int top, int right, int bottom)
        {
            if (Handles.Find<Dc>(dc) is not { } d) return 0;
            d.Clip.Combine(new(new SKRect(left + d.Origin.X, top + d.Origin.Y, right + d.Origin.X, bottom + d.Origin.Y)), GpRegion.Intersect);
            return KindOf(d.Clip);
        }
        public struct RegionHead { internal int Size, Type, Count, Bytes; internal SKRectI Bounds; }
        public static uint GetRegionData(nint region, uint size, RegionHead* to)
        {
            var all = new GpRegion(new SKPath(Of<Portable.Windows.Region>(region).Shape)).Pieces(SKMatrix.Identity);
            var need = (uint)(sizeof(RegionHead) + all.Length * sizeof(SKRectI));
            if (to == null || size < need) return to == null ? need : 0;
            var at = (SKRectI*)(to + 1);
            foreach (var r in all) *at++ = SKRectI.Round(r);
            *to = new() { Size = sizeof(RegionHead), Type = 1, Count = all.Length, Bytes = all.Length * sizeof(SKRectI), Bounds = SKRectI.Round(Of<Portable.Windows.Region>(region).Shape.Bounds) };
            return need;
        }

        public static nint SelectObject(nint dc, nint h)
        {
            if (Handles.Find<Dc>(dc) is not { } d || Handles.Find<object>(h) is not { } o) return 0;
            var kind = o is Stock { Kind: 7 } ? typeof(GpBitmap) : o.GetType();
            if (kind == typeof(GpBitmap)) { d.Bitmap?.Sync(); d.Bitmap = o as GpBitmap; }
            if (o is Portable.Windows.Region) return SelectClipRgn(dc, h);
            var old = d.Chosen.GetValueOrDefault(kind, Gui.Object(kind == typeof(GdiFont) ? 13 : kind == typeof(GpBitmap) ? -1 : kind == typeof(GpPen) ? 7 : 0));
            d.Chosen[kind] = h;
            return old;
        }
        // What belongs to the system stays, whoever throws it away.
        public static int DeleteObject(nint h) { if (Handles.Find<Stock>(h) == null && h != Gui.Object(17) && h != Gui.Object(13)) Handles.Release(h); return 1; }
        public static nint GetStockObject(int what) => Gui.Object(what);
        public static uint GetObjectType(nint h) => Handles.Find<object>(h) switch { GpPen => 1u, GpBrush => 2, Dc d => d.IsMemory ? 10u : 3, GdiFont => 6, GpBitmap => 7, Portable.Windows.Region => 8, Stock s => (uint)s.Kind, _ => 0 };
        public static nint CreatePen(int style, int width, uint color) => New(new GpPen(new SolidBrush(Argb(color)), Math.Max(width, 1), 0) { DashStyle = style });
        public static nint CreateSolidBrush(uint color) => New(new SolidBrush(Argb(color)));
        public static nint GetSysColorBrush(int what) => New(new SolidBrush(Argb(GetSysColor(what))));
        private static uint Argb(uint red) => 0xFF000000 | (red & 255) << 16 | red & 0xFF00 | red >> 16 & 255;
        public static int Rectangle(nint dc, int left, int top, int right, int bottom)
        {
            if (Handles.Find<Dc>(dc) is not { } d) return 0;
            using var p = new SKPath();
            p.AddRect(new(left, top, right - 1, bottom - 1));
            d.Draw(g =>
            {
                if (Handles.Find<GpBrush>(d.Chosen.GetValueOrDefault(typeof(SolidBrush))) is { } b) g.Fill(p, b);
                if (Handles.Find<GpPen>(d.Chosen.GetValueOrDefault(typeof(GpPen))) is { } pen) g.Draw(p, pen);
            });
            return 1;
        }
        public static int BitBlt(nint dc, int x, int y, int width, int height, nint from, int fx, int fy, uint how)
        {
            if (Handles.Find<Dc>(dc) is not { } d) return 0;
            if (how is 0x42 or 0xFF0062)
            {
                using var p = new SKPath();
                p.AddRect(new(x, y, x + width, y + height));
                d.Draw(g => g.Fill(p, new SolidBrush(how == 0x42 ? 0xFF000000 : 0xFFFFFFFF)));
            }
            else if (Handles.Find<Dc>(from)?.Bitmap is { } b)
                d.Draw(g => { g.Compositing = 1; g.Interpolation = 5; g.Image(b, new(fx, fy, width, height), new RectF(x, y, width, height)); });
            return 1;
        }

        // Bitmaps of old.

        public struct BitmapInfo { internal int Size, Width, Height; internal short Planes, Bits; internal int Compression, Bytes, PerMeterX, PerMeterY, Used, Important; internal uint First; }
        private static int FormatOf(int bits, uint green = 0) => bits switch { 1 => Formats.Indexed1, 4 => Formats.Indexed4, 8 => Formats.Indexed8, 16 => green == 0x7E0 ? Formats.Rgb565 : Formats.Rgb555, 24 => Formats.Rgb24, _ => Formats.Rgb32 };
        public static nint CreateBitmap(int width, int height, uint planes, uint bits, byte* from)
        {
            if (width <= 0 || height <= 0) return 0;
            var b = new GpBitmap(width, height, FormatOf((int)(planes * bits)));
            // Here the rows end on two bytes, there on four.
            var row = (int)(width * planes * bits + 15) / 16 * 2;
            if (from != null) for (var y = 0; y < height; y++) Buffer.MemoryCopy(from + (long)y * row, b.Row(y), Math.Abs(b.Stride), row);
            return New(b);
        }
        public static nint CreateCompatibleBitmap(nint dc, int width, int height) => width <= 0 || height <= 0 ? 0 : New(new GpBitmap(width, height, Handles.Find<Dc>(dc) is { IsMemory: true, Bitmap: null } ? Formats.Indexed1 : Formats.Rgb32));
        public static nint CreateDIBSection(nint dc, BitmapInfo* info, uint usage, byte** bits, nint file, uint offset)
        {
            var (width, height, up) = (info->Width, Math.Abs(info->Height), info->Height > 0);
            if (width <= 0 || height == 0 || file != 0) return 0;
            var format = FormatOf(info->Bits, info->Compression == 3 ? (&info->First)[1] : 0);
            var stride = (width * info->Bits + 31) / 32 * 4;
            var memory = (byte*)NativeMemory.AllocZeroed((nuint)((long)stride * height));
            // Usually the lowest row comes first.
            var b = new GpBitmap(width, height, format, up ? -stride : stride, up ? memory + (long)stride * (height - 1) : memory) { Memory = memory };
            if (b.Colors != null) b.Colors = [.. Enumerable.Range(0, info->Used > 0 ? info->Used : 1 << info->Bits).Select(i => 0xFF000000 | (&info->First)[i])];
            if (bits != null) *bits = memory;
            return New(b);
        }
        public static int GetDIBits(nint dc, nint bitmap, uint start, uint lines, byte* to, BitmapInfo* info, uint usage)
        {
            if (Handles.Find<Picture>(bitmap) is not { } b) return 0;
            if (to == null || info->Bits == 0)
            {
                if (info->Bits == 0) (info->Width, info->Height, info->Planes, info->Bits, info->Compression) = (b.Width, b.Height, 1, (short)b.Layout.Bits(), 0);
                info->Bytes = (b.Width * info->Bits + 31) / 32 * 4 * b.Height;
                return 1;
            }
            var (layout, stride, count) = (Formats.Layout(FormatOf(info->Bits)), (info->Width * info->Bits + 31) / 32 * 4, (int)Math.Min(lines, b.Height - start));
            if (info->Width != b.Width) return 0;
            var row = new uint[b.Width];
            fixed (uint* r = row)
                for (var i = 0; i < count; i++)
                {
                    var y = info->Height > 0 ? b.Height - 1 - (int)start - i : (int)start + i;
                    if (b.Layout.Bits() == 32 && info->Bits == 32) { b.Copy(new(0, y, b.Width, 1), stride, to + (long)i * stride); continue; }
                    b.Read(0, y, b.Width, r);
                    layout.Write(r, to + (long)i * stride, b.Width, Formats.Usual(layout));
                }
            return count;
        }
        public struct OldBitmap { internal int Type, Width, Height, Stride; internal short Planes, Bits; internal nint Points; }
        public static int GetObjectW(nint h, int size, void* to)
        {
            switch (Handles.Find<object>(h))
            {
                case GdiFont f:
                    if (to != null) { var l = f.Log; Buffer.MemoryCopy(&l, to, size, Math.Min(size, sizeof(LogFont))); }
                    return sizeof(LogFont);
                case GpBitmap b:
                    var o = new OldBitmap { Width = b.Width, Height = b.Height, Stride = Math.Abs(b.Stride), Planes = 1, Bits = (short)b.Layout.Bits(), Points = (nint)b.Scan0 };
                    if (to != null) Buffer.MemoryCopy(&o, to, size, Math.Min(size, sizeof(OldBitmap)));
                    return sizeof(OldBitmap);
                default: return 0;
            }
        }
        public static nint CreateFontIndirectW(LogFont* from) => New(new GdiFont(*from));

        /// <summary>Read the selected face, or one table whose tag is in Windows byte order.</summary>
        internal static uint GetFontData(nint dc, uint table, uint offset, byte* destination, uint count)
        {
            if (Handles.Find<Dc>(dc) is not { } context) return uint.MaxValue;
            var font = context.Font ?? Gui.Font;
            var face = font.Family.Of(font.Style).Face;
            var tag = BinaryPrimitives.ReverseEndianness(table);
            var data = table == 0 || tag == 0x74746366 && face.Bytes.IsCollection
                ? face.Bytes.Span : face.Table(tag);
            if (offset >= data.Length) return uint.MaxValue;
            data = data[(int)offset..];
            if (destination == null || count == 0) return (uint)data.Length;
            var length = (int)Math.Min(count, (uint)data.Length);
            data[..length].CopyTo(new Span<byte>(destination, length));
            GC.KeepAlive(face);
            return (uint)length;
        }

        public static int AddFontResourceExW(char* name, uint flags, void* more) => 1;

        // What the system says about itself.

        public static uint GetSysColor(int what) => (uint)Metrics.Color(what);
        public static int GetSystemMetrics(int what) => what switch { 0 => Gui.Screen.Width, 1 => Gui.Screen.Height, 11 or 12 or 13 or 14 => 32, 49 or 50 => 16, _ => Cells.On ? 0 : Metrics.Get(what) };
        public static uint GetCurrentThreadId() => (uint)Environment.CurrentManagedThreadId;
        public static uint GetSystemDefaultLCID() => 1033;
        public static uint GetThreadLocale() => 1033;
        public struct WindowFonts { internal int Size, Border, ScrollWidth, ScrollHeight, CaptionWidth, CaptionHeight; internal LogFont Caption; internal int SmallWidth, SmallHeight; internal LogFont Small; internal int MenuWidth, MenuHeight; internal LogFont Menu, Status, Message; internal int Padded; }
        public static int SystemParametersInfoW(uint what, uint more, void* to, uint update)
        {
            var l = Gui.Log("Segoe UI", 12);
            switch (what)
            {
                case 0x1F: *(LogFont*)to = l; return 1;
                case 0x29:
                    var f = (WindowFonts*)to;
                    *f = new() { Size = f->Size, Border = 1, ScrollWidth = 17, ScrollHeight = 17, CaptionWidth = 36, CaptionHeight = 22, Caption = l, SmallWidth = 22, SmallHeight = 22, Small = l, MenuWidth = 19, MenuHeight = 19, Menu = l, Status = l, Message = l };
                    return 1;
                default: return 0;
            }
        }
        public static int SystemParametersInfoForDpi(uint what, uint more, void* to, uint update, uint dpi) => SystemParametersInfoW(what, more, to, update);

        /// <summary>There are none.</summary>
    }
}

namespace Portable.Drawing
{
    using SkiaSharp;

    /// <summary>What draws on a picture. Without one it only measures.</summary>
    internal sealed class GpGraphics
    {
        public const int Pixel = 2;

        private sealed class State
        {
            /// <summary>From the page to the points: in a container it is what was outside.</summary>
            public SKMatrix Base = SKMatrix.Identity, World = SKMatrix.Identity;
            public int PageUnit = 1, Smoothing, Interpolation = 3, Offset, TextHint, Contrast = 4, Compositing, CompositingQuality;
            public float PageScale = 1;
            /// <summary>In points of the picture, so it stays where it is when the world moves.</summary>
            public GpRegion Clip = new(), Outside = new();
            public SKPointI Origin;
            public State Clone() { var s = (State)MemberwiseClone(); (s.Clip, s.Outside) = (Clip.Clone(), Outside.Clone()); return s; }
        }

        public IGround? Target { get; }
        private State _now = new();
        private readonly List<(int Number, State State)> _kept = [];
        private int _last;

        public GpGraphics(GpBitmap? target)
        {
            Target = target;
            _ = target?.Canvas;
        }
        public GpGraphics(Dc dc)
        {
            Target = dc.Ground;
            _now.Base = SKMatrix.CreateTranslation(dc.Origin.X, dc.Origin.Y);
            _now.Outside = dc.Clip.Clone();
        }

        // A screen gives its own number and no other: a picture says what it was made for.
        public float DpiX => (float)(Target?.DpiX ?? 96);
        public float DpiY => (float)(Target?.DpiY ?? 96);

        /// <summary>What belongs to no unit is a point on a screen, and a hundredth of an inch on paper.</summary>
        private float PerInchHere(int unit, float dpi) => unit == 1 && Target is Pages ? dpi / 100 : PerInch(unit, dpi);
        public static float PerInch(int unit, float dpi) => unit switch { 3 => dpi / 72, 4 => dpi, 5 => dpi / 300, 6 => dpi / 25.4f, _ => 1 };
        private SKMatrix Page => SKMatrix.CreateScale(PerInchHere(_now.PageUnit, DpiX) * _now.PageScale, PerInchHere(_now.PageUnit, DpiY) * _now.PageScale);
        private SKMatrix Device => SKMatrix.Concat(_now.Base, Page);
        private SKMatrix Total => SKMatrix.Concat(Device, _now.World);

        /// <summary>The height of a font in the units of the world.</summary>
        public float EmOf(GpFont font) => font.Unit == 0 ? font.Size : font.Pixels(DpiY) / (PerInchHere(_now.PageUnit, DpiY) * _now.PageScale);

        public int PageUnit { get => _now.PageUnit; set => _now.PageUnit = value is >= 1 and <= 6 ? value : throw Maths.Wrong(); }
        public float PageScale { get => _now.PageScale; set => _now.PageScale = value > 0 ? value : throw Maths.Wrong(); }
        public int Smoothing { get => _now.Smoothing; set => _now.Smoothing = value is >= 0 and <= 5 ? value : throw Maths.Wrong(); }
        public int Interpolation { get => _now.Interpolation; set => _now.Interpolation = value is >= 0 and <= 7 ? value switch { 0 or 1 => 3, 2 => 7, _ => value } : throw Maths.Wrong(); }
        public int Offset { get => _now.Offset; set => _now.Offset = value is >= 0 and <= 4 ? value : throw Maths.Wrong(); }
        public int TextHint { get => _now.TextHint; set => _now.TextHint = value; }
        public int Contrast { get => _now.Contrast; set => _now.Contrast = value; }
        public int Compositing { get => _now.Compositing; set => _now.Compositing = value; }
        public int CompositingQuality { get => _now.CompositingQuality; set => _now.CompositingQuality = value; }
        public SKPointI Origin { get => _now.Origin; set => _now.Origin = value; }
        public SKMatrix World { get => _now.World; set => _now.World = value; }

        private bool IsSmooth => _now.Smoothing is 2 or 4 or 5;
        // The middle of a point is where its number is, unless the program wants it half a point further.
        private float Half => _now.Offset is 2 or 4 ? 0 : .5f;
        private float HalfHard => Half == 0 ? -1 / 64f : .5f - 1 / 64f;

        private SKSamplingOptions Sampling(float growth) => _now.Interpolation switch
        {
            5 => new(SKFilterMode.Nearest),
            7 or 4 when growth >= 1 => new(SKCubicResampler.CatmullRom),
            4 or 6 or 7 => new(SKFilterMode.Linear, SKMipmapMode.Linear),
            _ => new(SKFilterMode.Linear),
        };

        // What was set is kept and comes back.

        public int Keep() { _kept.Add((++_last, _now.Clone())); return _last; }
        public void Back(int number)
        {
            var at = _kept.FindIndex(k => k.Number == number);
            if (at < 0) return;
            _now = _kept[at].State;
            _kept.RemoveRange(at, _kept.Count - at);
        }
        public int Open(SKMatrix between)
        {
            var n = Keep();
            var inside = Outer;
            _now = new() { Base = SKMatrix.Concat(Total, between), PageUnit = Pixel, Outside = inside };
            return n;
        }

        // Where it may draw.

        private GpRegion Outer { get { var r = _now.Clip.Clone(); r.Combine(_now.Outside, GpRegion.Intersect); return r; } }

        public void Clip(GpRegion with, int how) { var r = with.Clone(); r.Transform(Total); _now.Clip.Combine(r, how); }
        public void ClipAs(GpGraphics other, int how) => _now.Clip.Combine(other._now.Clip, how);
        public void ClipOff() => _now.Clip = new();
        public void ClipMove(float x, float y) { var v = Total.MapVector(x, y); _now.Clip.Transform(SKMatrix.CreateTranslation(v.X, v.Y)); }
        public GpRegion ClipNow => InWorld(_now.Clip.Clone());
        private GpRegion InWorld(GpRegion r) { r.Transform(Total.Inverse()); return r; }
        public GpRegion Visible
        {
            get
            {
                var r = Outer;
                r.Combine(new(Target == null ? new SKRect(0, 0, Gui.Screen.Width, Gui.Screen.Height) : new SKRect(0, 0, Target.Width, Target.Height)), GpRegion.Intersect);
                return InWorld(r);
            }
        }

        /// <summary>0 is the world, 1 the page, 2 the points.</summary>
        public SKMatrix Between(int to, int from)
        {
            SKMatrix Of(int space) => space switch { 0 => Total, 1 => Device, 2 => SKMatrix.Identity, _ => throw Maths.Wrong() };
            return SKMatrix.Concat(Of(to).Inverse(), Of(from));
        }

        // Drawing.

        private void On(SKMatrix matrix, Action<SKCanvas> draw)
        {
            if (Target?.Canvas is not { } c) return;
            c.Save();
            try
            {
                foreach (var r in (ReadOnlySpan<GpRegion>)[_now.Outside, _now.Clip])
                {
                    if (r.Shape is not { } shape) continue;
                    c.SetMatrix(SKMatrix.CreateTranslation(HalfHard, HalfHard));
                    if (shape.IsRect) c.ClipRect(shape.Bounds); else c.ClipPath(shape);
                }
                c.SetMatrix(matrix);
                draw(c);
            }
            finally { c.Restore(); }
            Target.Drawn();
        }

        private SKPaint PaintOf(GpBrush? brush, SKMatrix matrix, float half, bool smooth)
        {
            var p = new SKPaint { IsAntialias = smooth, BlendMode = _now.Compositing == 1 ? SKBlendMode.Src : SKBlendMode.SrcOver };
            var growth = matrix.Growth();
            brush?.Into(p, new(matrix, _now.Origin, growth > 0 ? half / growth : 0, Sampling(growth)));
            return p;
        }

        public void Clear(uint color) => On(SKMatrix.Identity, c =>
        {
            using var p = new SKPaint { Color = color, BlendMode = SKBlendMode.Src };
            c.DrawPaint(p);
        });

        public void Fill(SKPath path, GpBrush brush, bool hard = false)
        {
            var half = IsSmooth && !hard ? Half : HalfHard;
            var m = Total.Moved(half, half, 1);
            On(m, c =>
            {
                using var p = PaintOf(brush, m, half, IsSmooth && !hard);
                if (path.IsRect) c.DrawRect(path.Bounds, p); else c.DrawPath(path, p);
            });
        }
        public void Fill(GpRegion region, GpBrush brush)
        {
            if (region.Shape is { } s) { Fill(s, brush, true); return; }
            On(Total, c => { using var p = PaintOf(brush, Total, 0, false); c.DrawPaint(p); });
        }

        public void Draw(SKPath path, GpPen pen)
        {
            var (total, half) = (Total, Half);
            var growth = total.Growth();
            if (growth <= 0) return;
            // Nothing gets thinner than a point.
            var width = Math.Max(pen.Width, 1 / growth);
            var m = total.Moved(half, half, 1);
            // The thinnest lines of Skia begin with the point after the half, so short pieces have to begin with the whole.
            if (!IsSmooth && pen.DashStyle != 0 && width * growth <= 1.5f) m = total.Moved(1 / 64f, 1 / 64f, 1);
            var thin = Target is not Pages && !IsSmooth && width * growth <= 1.5f && pen is { OwnStart: null, OwnEnd: null, StartCap: < 3, EndCap: < 3 };
            On(m, c =>
            {
                if (thin)
                {
                    using var p = PaintOf(pen.Brush, m, half, false);
                    using var dashes = pen.Dashes(width);
                    (p.Style, p.StrokeWidth, p.StrokeCap, p.PathEffect) = (SKPaintStyle.Stroke, 0, dashes == null ? SKStrokeCap.Square : SKStrokeCap.Butt, dashes);
                    c.DrawPath(path, p);
                    return;
                }
                using var outline = pen.Outline(path, growth, width);
                using var f = PaintOf(pen.Brush, m, half, IsSmooth);
                if (!IsSmooth) c.Translate(-1 / 64f / growth, -1 / 64f / growth);
                c.DrawPath(outline, f);
            });
        }

        public void Text(string text, GpFont font, RectF box, GpFormat format, GpBrush brush)
        {
            if (text.Length == 0) return;
            var vertical = (format.Flags & GpFormat.Vertical) != 0;
            var inside = vertical ? new RectF(0, 0, box.Height, box.Width) : box;
            var layout = new TextLayout(text, font, EmOf(font), inside, format);
            // Downwards: the lines begin on the right.
            var m = vertical ? SKMatrix.Concat(Total, SKMatrix.Concat(SKMatrix.CreateTranslation(box.X + (box.Width > 0 ? box.Width : layout.Box.Height), box.Y), Maths.Turn(90))) : Total;
            On(m, c =>
            {
                if ((format.Flags & GpFormat.NoClip) == 0 && box is { Width: > 0 } or { Height: > 0 })
                    c.ClipRect(new(inside.Width > 0 ? inside.X : -1e6f, inside.Height > 0 ? inside.Y : -1e6f, inside.Width > 0 ? inside.X + inside.Width : 1e6f, inside.Height > 0 ? inside.Y + inside.Height : 1e6f));
                using var p = PaintOf(brush, m, 0, true);
                layout.Draw(c, p, _now.TextHint is 1 or 2 ? SKFontEdging.Alias : SKFontEdging.Antialias);
            });
        }

        /// <summary>Single signs, each at a place that the program says.</summary>
        public void Signs(string text, GpFont font, SKPoint[] at, GpBrush brush, SKMatrix turned)
        {
            var f = font.Family.Of(font.Style);
            var m = SKMatrix.Concat(Total, turned);
            On(m, c =>
            {
                using var p = PaintOf(brush, m, 0, true);
                using var s = new SKFont(f.Face.Typeface, EmOf(font)) { Subpixel = true, Embolden = f.MadeBold, SkewX = f.MadeOblique ? -.25f : 0, Edging = _now.TextHint is 1 or 2 ? SKFontEdging.Alias : SKFontEdging.Antialias };
                for (var i = 0; i < text.Length && i < at.Length; i++) c.DrawText(text.Substring(i, 1), at[i].X, at[i].Y, SKTextAlign.Left, s, p);
            });
        }

        // Pictures.

        /// <summary>How large a picture is when nobody says it: as it was on the device that it was made for.</summary>
        public (float Width, float Height) SizeOf(GpBitmap image, float width, float height)
        {
            var p = Page;
            return (width * DpiX / (float)image.DpiX / p.ScaleX, height * DpiY / (float)image.DpiY / p.ScaleY);
        }
        public static RectF PartOf(GpBitmap image, RectF part, int unit) =>
            unit is Pixel or 0 or 1 ? part : new(part.X * PerInch(unit, (float)image.DpiX), part.Y * PerInch(unit, (float)image.DpiY), part.Width * PerInch(unit, (float)image.DpiX), part.Height * PerInch(unit, (float)image.DpiY));

        public void Image(GpBitmap image, RectF from, SKPoint a, SKPoint b, SKPoint d, GpAttributes? changes = null)
        {
            if (from.Width == 0 || from.Height == 0) return;
            // Both may be written from the right to the left: then it is turned over.
            var upright = new SKRect(Math.Min(from.X, from.X + from.Width), Math.Min(from.Y, from.Y + from.Height), Math.Max(from.X, from.X + from.Width), Math.Max(from.Y, from.Y + from.Height));
            var place = Flat.Between(from, a, b, d);
            var m = SKMatrix.Concat(Total, place);
            if (!m.CanInvert()) return;
            var changed = changes?.Apply(image, ImageAdjust.Bitmap) ?? image;
            try
            {
                using var picture = changed.ToImage();
                var whole = new SKRect(0, 0, picture.Width, picture.Height);
                On(m, c =>
                {
                    using var p = PaintOf(null, m, 0, IsSmooth);
                    var exact = m is { SkewX: 0, SkewY: 0, ScaleX: 1, ScaleY: 1 } && m.TransX == MathF.Round(m.TransX) && m.TransY == MathF.Round(m.TransY);
                    if (exact && whole.Contains(upright)) { c.DrawImage(picture, upright, upright, SKSamplingOptions.Default, p); return; }
                    var (across, down) = changes?.Wrap switch { 0 => (SKShaderTileMode.Repeat, SKShaderTileMode.Repeat), 1 => (SKShaderTileMode.Mirror, SKShaderTileMode.Repeat), 2 => (SKShaderTileMode.Repeat, SKShaderTileMode.Mirror), 3 => (SKShaderTileMode.Mirror, SKShaderTileMode.Mirror), _ => (SKShaderTileMode.Decal, SKShaderTileMode.Decal) };
                    // The middles of the points lie on each other, not their corners: a picture that grows moves up and to the left by that.
                    var put = m.Moved(HalfHard, HalfHard, 1);
                    var grown = Half == 0 ? m : m.Moved(Half, Half, 1).Moved(-Half, -Half, Maths.Prepend);
                    using var shader = picture.ToShader(across, down, Sampling(m.Growth()), SKMatrix.Concat(put.Inverse(), grown));
                    p.Shader = shader;
                    c.SetMatrix(put);
                    c.DrawRect(upright, p);
                });
            }
            finally { if (changed != image) changed.Dispose(); }
        }
        public void Image(GpBitmap image, RectF from, RectF to, GpAttributes? changes = null) => Image(image, from, new(to.X, to.Y), new(to.X + to.Width, to.Y), new(to.X, to.Y + to.Height), changes);
        public void Image(GpBitmap image, float x, float y, RectF from)
        {
            var (w, h) = SizeOf(image, from.Width, from.Height);
            Image(image, from, new(x, y, w, h));
        }
    }

    public static unsafe partial class Flat
    {
        private static GpGraphics Canvas(nint g) => Of<GpGraphics>(g);

        public static void GdipGetImageGraphicsContext(nint image, nint* to) => Put(to, new GpGraphics(Bits(image)));
        public static void GdipCreateFromHDC(nint dc, nint* to) => Put(to, Handles.Find<Dc>(dc) is { } d ? new GpGraphics(d) : new GpGraphics((GpBitmap?)null));
        public static void GdipCreateFromHDC2(nint dc, nint device, nint* to) => GdipCreateFromHDC(dc, to);
        public static void GdipCreateFromHWND(nint window, nint* to) => Put(to, new GpGraphics((GpBitmap?)null));
        public static void GdipDeleteGraphics(nint g) => Handles.Release(g);
        public static void GdipFlush(nint g, int how) => Canvas(g).Target?.Sync();
        public static void GdipGetDC(nint g, nint* to) => Put(to, Canvas(g).Target is Pages p ? new Dc(null) { Pages = p } : new Dc(Canvas(g).Target as GpBitmap));
        public static void GdipReleaseDC(nint g, nint dc) { Canvas(g); Handles.Release(dc); }

        // How it draws.

        public static void GdipGetDpiX(nint g, float* to) => *to = Canvas(g).DpiX;
        public static void GdipGetDpiY(nint g, float* to) => *to = Canvas(g).DpiY;
        public static void GdipGetPageUnit(nint g, int* to) => *to = Canvas(g).PageUnit;
        public static void GdipSetPageUnit(nint g, int to) => Canvas(g).PageUnit = to;
        public static void GdipGetPageScale(nint g, float* to) => *to = Canvas(g).PageScale;
        public static void GdipSetPageScale(nint g, float to) => Canvas(g).PageScale = to;
        public static void GdipGetSmoothingMode(nint g, int* to) => *to = Canvas(g).Smoothing switch { 2 or 5 => 4, 0 or 1 => 3, var s => s };
        public static void GdipSetSmoothingMode(nint g, int to) => Canvas(g).Smoothing = to;
        public static void GdipGetInterpolationMode(nint g, int* to) => *to = Canvas(g).Interpolation;
        public static void GdipSetInterpolationMode(nint g, int to) => Canvas(g).Interpolation = to;
        public static void GdipGetPixelOffsetMode(nint g, int* to) => *to = Canvas(g).Offset;
        public static void GdipSetPixelOffsetMode(nint g, int to) => Canvas(g).Offset = to;
        public static void GdipGetTextRenderingHint(nint g, int* to) => *to = Canvas(g).TextHint;
        public static void GdipSetTextRenderingHint(nint g, int to) => Canvas(g).TextHint = to;
        public static void GdipGetTextContrast(nint g, uint* to) => *to = (uint)Canvas(g).Contrast;
        public static void GdipSetTextContrast(nint g, uint to) => Canvas(g).Contrast = (int)to;
        public static void GdipGetCompositingMode(nint g, int* to) => *to = Canvas(g).Compositing;
        public static void GdipSetCompositingMode(nint g, int to) => Canvas(g).Compositing = to;
        public static void GdipGetCompositingQuality(nint g, int* to) => *to = Canvas(g).CompositingQuality;
        public static void GdipSetCompositingQuality(nint g, int to) => Canvas(g).CompositingQuality = to;
        public static void GdipGetRenderingOrigin(nint g, int* x, int* y) => (*x, *y) = (Canvas(g).Origin.X, Canvas(g).Origin.Y);
        public static void GdipSetRenderingOrigin(nint g, int x, int y) => Canvas(g).Origin = new(x, y);
        public static void GdipGetNearestColor(nint g, uint* color) => Canvas(g);

        public static void GdipGetWorldTransform(nint g, nint m) => Mat(m) = Canvas(g).World;
        public static void GdipSetWorldTransform(nint g, nint m) => Canvas(g).World = Mat(m).CanInvert() ? Mat(m) : throw Maths.Wrong();
        public static void GdipResetWorldTransform(nint g) => Canvas(g).World = SKMatrix.Identity;
        public static void GdipMultiplyWorldTransform(nint g, nint m, int order) => Canvas(g).World = Canvas(g).World.Join(Mat(m), order);
        public static void GdipTranslateWorldTransform(nint g, float x, float y, int order) => Canvas(g).World = Canvas(g).World.Moved(x, y, order);
        public static void GdipScaleWorldTransform(nint g, float x, float y, int order) => Canvas(g).World = x != 0 && y != 0 ? Canvas(g).World.Scaled(x, y, order) : throw Maths.Wrong();
        public static void GdipRotateWorldTransform(nint g, float angle, int order) => Canvas(g).World = Canvas(g).World.Turned(angle, order);
        public static void GdipTransformPoints(nint g, int to, int from, SKPoint* p, int count) { var m = Canvas(g).Between(to, from); for (var i = 0; i < count; i++) p[i] = m.MapPoint(p[i]); }
        public static void GdipTransformPointsI(nint g, int to, int from, SKPointI* p, int count) { var m = Canvas(g).Between(to, from); for (var i = 0; i < count; i++) p[i] = SKPointI.Round(m.MapPoint(p[i])); }

        public static void GdipSaveGraphics(nint g, uint* to) => *to = (uint)Canvas(g).Keep();
        public static void GdipRestoreGraphics(nint g, uint to) => Canvas(g).Back((int)to);
        public static void GdipBeginContainer(nint g, RectF* to, RectF* from, int unit, uint* state) =>
            *state = (uint)Canvas(g).Open(Between(new(from->X * GpGraphics.PerInch(unit, Canvas(g).DpiX), from->Y * GpGraphics.PerInch(unit, Canvas(g).DpiY), from->Width * GpGraphics.PerInch(unit, Canvas(g).DpiX), from->Height * GpGraphics.PerInch(unit, Canvas(g).DpiY)),
                new(to->X, to->Y), new(to->X + to->Width, to->Y), new(to->X, to->Y + to->Height)));
        public static void GdipBeginContainer2(nint g, uint* state) => *state = (uint)Canvas(g).Open(SKMatrix.Identity);
        public static void GdipEndContainer(nint g, uint state) => Canvas(g).Back((int)state);

        public static void GdipSetClipGraphics(nint g, nint other, int how) => Canvas(g).ClipAs(Canvas(other), how);
        public static void GdipSetClipRect(nint g, float x, float y, float w, float h, int how) => Canvas(g).Clip(new(Upright(new(x, y, w, h))), how);
        public static void GdipSetClipPath(nint g, nint path, int how) => Canvas(g).Clip(new(Path(path).ToSkia()), how);
        public static void GdipSetClipRegion(nint g, nint region, int how) => Canvas(g).Clip(Region(region), how);
        public static void GdipResetClip(nint g) => Canvas(g).ClipOff();
        public static void GdipTranslateClip(nint g, float x, float y) => Canvas(g).ClipMove(x, y);
        public static void GdipGetClip(nint g, nint to) => Region(to).Combine(Canvas(g).ClipNow, GpRegion.Replace);
        public static void GdipGetClipBounds(nint g, RectF* to) => *to = Canvas(g).ClipNow.Bounds;
        public static void GdipIsClipEmpty(nint g, int* yes) => *yes = Told(Canvas(g).ClipNow.IsEmpty);
        public static void GdipGetVisibleClipBounds(nint g, RectF* to) => *to = Canvas(g).Visible.Bounds;
        public static void GdipIsVisibleClipEmpty(nint g, int* yes) => *yes = Told(Canvas(g).Visible.IsEmpty);
        public static void GdipIsVisiblePoint(nint g, float x, float y, int* yes) => *yes = Told(Canvas(g).Visible.Contains(x, y));
        public static void GdipIsVisibleRect(nint g, float x, float y, float w, float h, int* yes) => *yes = Told(Canvas(g).Visible.Touches(new(x, y, w, h)));

        // Lines.

        private static void Drawn(nint g, nint pen, Action<GpPath> make)
        {
            var p = new GpPath();
            make(p);
            using var s = p.ToSkia();
            Canvas(g).Draw(s, Pen(pen));
        }
        private static void Filled(nint g, nint brush, int mode, Action<GpPath> make)
        {
            var p = new GpPath(mode);
            make(p);
            using var s = p.ToSkia();
            Canvas(g).Fill(s, Brush(brush));
        }
        private static SKPoint[] Some(SKPoint[] p, int least) => p.Length >= least ? p : throw Maths.Wrong();

        public static void GdipGraphicsClear(nint g, uint color) => Canvas(g).Clear(color);
        public static void GdipDrawLine(nint g, nint pen, float x1, float y1, float x2, float y2) => Drawn(g, pen, p => p.Lines([new(x1, y1), new(x2, y2)]));
        public static void GdipDrawLines(nint g, nint pen, SKPoint* at, int count) { var a = Some(Maths.Points(at, count), 2); Drawn(g, pen, p => p.Lines(a)); }
        public static void GdipDrawLinesI(nint g, nint pen, SKPointI* at, int count) { var a = Some(Maths.Points(at, count), 2); Drawn(g, pen, p => p.Lines(a)); }
        public static void GdipDrawArc(nint g, nint pen, float x, float y, float w, float h, float start, float sweep) => Drawn(g, pen, p => p.Arc(new(x, y, w, h), start, sweep));
        public static void GdipDrawBezier(nint g, nint pen, float x1, float y1, float x2, float y2, float x3, float y3, float x4, float y4) => Drawn(g, pen, p => p.Curves([new(x1, y1), new(x2, y2), new(x3, y3), new(x4, y4)]));
        public static void GdipDrawBeziers(nint g, nint pen, SKPoint* at, int count) { var a = Some(Maths.Points(at, count), 4); Drawn(g, pen, p => p.Curves(a)); }
        public static void GdipDrawBeziersI(nint g, nint pen, SKPointI* at, int count) { var a = Some(Maths.Points(at, count), 4); Drawn(g, pen, p => p.Curves(a)); }
        public static void GdipDrawRectangle(nint g, nint pen, float x, float y, float w, float h) => Drawn(g, pen, p => p.Rectangle(new(x, y, w, h)));
        public static void GdipDrawRectangles(nint g, nint pen, RectF* r, int count) { var a = new ReadOnlySpan<RectF>(r, count).ToArray(); Drawn(g, pen, p => { foreach (var x in a) p.Rectangle(x); }); }
        public static void GdipDrawRectanglesI(nint g, nint pen, RectI* r, int count) { var a = new ReadOnlySpan<RectI>(r, count).ToArray(); Drawn(g, pen, p => { foreach (var x in a) p.Rectangle(x); }); }
        public static void GdipDrawEllipse(nint g, nint pen, float x, float y, float w, float h) => Drawn(g, pen, p => p.Ellipse(new(x, y, w, h)));
        public static void GdipDrawPie(nint g, nint pen, float x, float y, float w, float h, float start, float sweep) => Drawn(g, pen, p => p.Pie(new(x, y, w, h), start, sweep));
        public static void GdipDrawPolygon(nint g, nint pen, SKPoint* at, int count) { var a = Some(Maths.Points(at, count), 2); Drawn(g, pen, p => p.Polygon(a)); }
        public static void GdipDrawPolygonI(nint g, nint pen, SKPointI* at, int count) { var a = Some(Maths.Points(at, count), 2); Drawn(g, pen, p => p.Polygon(a)); }
        public static void GdipDrawPath(nint g, nint pen, nint path) { using var s = Path(path).ToSkia(); Canvas(g).Draw(s, Pen(pen)); }

        private static void Curve(nint g, nint pen, SKPoint[] a, int from, int count, float tension, bool closed) => Drawn(g, pen, p => p.Spline(a, from, count, tension, closed));
        public static void GdipDrawCurve(nint g, nint pen, SKPoint* at, int count) => Curve(g, pen, Some(Maths.Points(at, count), 2), 0, count - 1, .5f, false);
        public static void GdipDrawCurveI(nint g, nint pen, SKPointI* at, int count) => Curve(g, pen, Some(Maths.Points(at, count), 2), 0, count - 1, .5f, false);
        public static void GdipDrawCurve2(nint g, nint pen, SKPoint* at, int count, float tension) => Curve(g, pen, Some(Maths.Points(at, count), 2), 0, count - 1, tension, false);
        public static void GdipDrawCurve2I(nint g, nint pen, SKPointI* at, int count, float tension) => Curve(g, pen, Some(Maths.Points(at, count), 2), 0, count - 1, tension, false);
        public static void GdipDrawCurve3(nint g, nint pen, SKPoint* at, int count, int from, int segments, float tension) => Curve(g, pen, Some(Maths.Points(at, count), 2), from, segments, tension, false);
        public static void GdipDrawCurve3I(nint g, nint pen, SKPointI* at, int count, int from, int segments, float tension) => Curve(g, pen, Some(Maths.Points(at, count), 2), from, segments, tension, false);
        public static void GdipDrawClosedCurve(nint g, nint pen, SKPoint* at, int count) => Curve(g, pen, Some(Maths.Points(at, count), 3), 0, count, .5f, true);
        public static void GdipDrawClosedCurveI(nint g, nint pen, SKPointI* at, int count) => Curve(g, pen, Some(Maths.Points(at, count), 3), 0, count, .5f, true);
        public static void GdipDrawClosedCurve2(nint g, nint pen, SKPoint* at, int count, float tension) => Curve(g, pen, Some(Maths.Points(at, count), 3), 0, count, tension, true);
        public static void GdipDrawClosedCurve2I(nint g, nint pen, SKPointI* at, int count, float tension) => Curve(g, pen, Some(Maths.Points(at, count), 3), 0, count, tension, true);

        // Filled.

        public static void GdipFillRectangle(nint g, nint brush, float x, float y, float w, float h) { if (w > 0 && h > 0) Filled(g, brush, 0, p => p.Rectangle(new(x, y, w, h))); }
        public static void GdipFillRectangles(nint g, nint brush, RectF* r, int count) { for (var i = 0; i < count; i++) GdipFillRectangle(g, brush, r[i].X, r[i].Y, r[i].Width, r[i].Height); }
        public static void GdipFillRectanglesI(nint g, nint brush, RectI* r, int count) { for (var i = 0; i < count; i++) GdipFillRectangle(g, brush, r[i].X, r[i].Y, r[i].Width, r[i].Height); }
        public static void GdipFillEllipse(nint g, nint brush, float x, float y, float w, float h) => Filled(g, brush, 0, p => p.Ellipse(new(x, y, w, h)));
        public static void GdipFillPie(nint g, nint brush, float x, float y, float w, float h, float start, float sweep) => Filled(g, brush, 0, p => p.Pie(new(x, y, w, h), start, sweep));
        public static void GdipFillPolygon(nint g, nint brush, SKPoint* at, int count, int mode) { var a = Some(Maths.Points(at, count), 3); Filled(g, brush, mode, p => p.Polygon(a)); }
        public static void GdipFillPolygonI(nint g, nint brush, SKPointI* at, int count, int mode) { var a = Some(Maths.Points(at, count), 3); Filled(g, brush, mode, p => p.Polygon(a)); }
        public static void GdipFillPath(nint g, nint brush, nint path) { using var s = Path(path).ToSkia(); Canvas(g).Fill(s, Brush(brush)); }
        public static void GdipFillRegion(nint g, nint brush, nint region) => Canvas(g).Fill(Region(region), Brush(brush));
        private static void Curved(nint g, nint brush, SKPoint[] a, float tension, int mode) => Filled(g, brush, mode, p => p.Spline(a, tension, true));
        public static void GdipFillClosedCurve(nint g, nint brush, SKPoint* at, int count) => Curved(g, brush, Some(Maths.Points(at, count), 3), .5f, 0);
        public static void GdipFillClosedCurveI(nint g, nint brush, SKPointI* at, int count) => Curved(g, brush, Some(Maths.Points(at, count), 3), .5f, 0);
        public static void GdipFillClosedCurve2(nint g, nint brush, SKPoint* at, int count, float tension, int mode) => Curved(g, brush, Some(Maths.Points(at, count), 3), tension, mode);
        public static void GdipFillClosedCurve2I(nint g, nint brush, SKPointI* at, int count, float tension, int mode) => Curved(g, brush, Some(Maths.Points(at, count), 3), tension, mode);

        // Pictures.

        private static RectF Whole(nint image) => new(0, 0, Bits(image).Width, Bits(image).Height);
        private static void Put(nint g, nint image, SKPoint[] p, RectF from, int unit, nint changes)
        {
            if (p.Length == 4) throw new NotImplementedException();
            if (p.Length != 3) throw Maths.Wrong();
            Canvas(g).Image(Bits(image), GpGraphics.PartOf(Bits(image), from, unit), p[0], p[1], p[2], If<GpAttributes>(changes));
        }
        public static void GdipDrawImage(nint g, nint image, float x, float y) => Canvas(g).Image(Bits(image), x, y, Whole(image));
        public static void GdipDrawImagePointRect(nint g, nint image, float x, float y, float sx, float sy, float sw, float sh, int unit) => Canvas(g).Image(Bits(image), x, y, GpGraphics.PartOf(Bits(image), new(sx, sy, sw, sh), unit));
        public static void GdipDrawImageRect(nint g, nint image, float x, float y, float w, float h) => Canvas(g).Image(Bits(image), Whole(image), new RectF(x, y, w, h));
        public static void GdipDrawImageRectRect(nint g, nint image, float x, float y, float w, float h, float sx, float sy, float sw, float sh, int unit, nint changes, nint asked, void* data) =>
            Canvas(g).Image(Bits(image), GpGraphics.PartOf(Bits(image), new(sx, sy, sw, sh), unit), new RectF(x, y, w, h), If<GpAttributes>(changes));
        public static void GdipDrawImagePoints(nint g, nint image, SKPoint* p, int count) => Put(g, image, Maths.Points(p, count), Whole(image), GpGraphics.Pixel, 0);
        public static void GdipDrawImagePointsI(nint g, nint image, SKPointI* p, int count) => Put(g, image, Maths.Points(p, count), Whole(image), GpGraphics.Pixel, 0);
        public static void GdipDrawImagePointsRect(nint g, nint image, SKPoint* p, int count, float x, float y, float w, float h, int unit, nint changes, nint asked, void* data) => Put(g, image, Maths.Points(p, count), new(x, y, w, h), unit, changes);
        public static void GdipDrawImagePointsRectI(nint g, nint image, SKPointI* p, int count, int x, int y, int w, int h, int unit, nint changes, nint asked, void* data) => Put(g, image, Maths.Points(p, count), new(x, y, w, h), unit, changes);
        public static void GdipDrawCachedBitmap(nint g, nint image, int x, int y) => Canvas(g).Image(Bits(image), Whole(image), new RectF(x, y, Bits(image).Width, Bits(image).Height));
    }
}

namespace Portable.Drawing
{
    using System.Buffers.Binary;
    using System.Runtime.InteropServices;
    using Portable.Imaging;
    using SkiaSharp;

    /// <summary>The numbers that System.Drawing has for the ways a point is kept.</summary>
    internal static class Formats
    {
        public const int Indexed1 = 0x30101, Indexed4 = 0x30402, Indexed8 = 0x30803, Gray16 = 0x101004, Rgb555 = 0x21005, Rgb565 = 0x21006, Argb1555 = 0x61007, Rgb24 = 0x21808, Rgb32 = 0x22009,
            Argb32 = 0x26200A, PArgb32 = 0xE200B, Rgb48 = 0x10300C, Argb64 = 0x34400D, PArgb64 = 0x1A400E;

        public static PixelLayout Layout(int format) => format switch
        {
            Indexed1 => PixelLayout.Indexed1, Indexed4 => PixelLayout.Indexed4, Indexed8 => PixelLayout.Indexed8, Gray16 => PixelLayout.Gray16, Rgb555 or Argb1555 => PixelLayout.Bgr555, Rgb565 => PixelLayout.Bgr565,
            Rgb24 => PixelLayout.Bgr24, Rgb32 => PixelLayout.Bgr32, Argb32 => PixelLayout.Bgra32, PArgb32 => PixelLayout.Pbgra32, Rgb48 => PixelLayout.Rgb48, Argb64 => PixelLayout.Rgba64, PArgb64 => PixelLayout.Prgba64,
            _ => throw Maths.Wrong(),
        };
        public static int Of(PixelLayout layout) => layout switch
        {
            PixelLayout.Indexed1 or PixelLayout.BlackWhite => Indexed1, PixelLayout.Indexed2 or PixelLayout.Indexed4 or PixelLayout.Gray2 or PixelLayout.Gray4 => Indexed4, PixelLayout.Indexed8 or PixelLayout.Gray8 => Indexed8,
            PixelLayout.Bgr555 => Rgb555, PixelLayout.Bgr565 => Rgb565, PixelLayout.Gray16 => Rgb24, PixelLayout.Bgr24 or PixelLayout.Rgb24 => Rgb24, PixelLayout.Pbgra32 => PArgb32,
            _ => layout.HasAlpha() ? Argb32 : Rgb32,
        };

        private static readonly uint[] Sixteen = [0xFF000000, 0xFF800000, 0xFF008000, 0xFF808000, 0xFF000080, 0xFF800080, 0xFF008080, 0xFF808080, 0xFFC0C0C0, 0xFFFF0000, 0xFF00FF00, 0xFFFFFF00, 0xFF0000FF, 0xFFFF00FF, 0xFF00FFFF, 0xFFFFFFFF];
        /// <summary>The colors that a new picture with a palette has.</summary>
        public static uint[]? Usual(PixelLayout layout) => layout switch { PixelLayout.Indexed1 => [0xFF000000, 0xFFFFFFFF], PixelLayout.Indexed4 => Sixteen, PixelLayout.Indexed8 => Palette.Made(8, true).Colors, _ => null };
    }

    /// <summary>What stands beside the points in a picture file. The numbers are those of TIFF.</summary>
    internal sealed record Property(int Id, short Type, byte[] Value);

    internal sealed unsafe class GpBitmap : Picture, IGround, IDisposable
    {
        // The places where another part of the same picture is.
        public static readonly Guid Time = new("6aedbd6d-3fb5-418a-83a6-7f45229dc872"), Resolution = new("84236f7b-3bd3-428f-8dab-4ea1439ca315"), Page = new("7462dc86-6180-4c7e-8e3f-ee7333a7a483");
        public static readonly Guid MemoryBmp = new("b96b3caa-0728-11d3-9d7b-0000f81ef32e");

        private byte* _bits;
        /// <summary>Also goes away with the picture.</summary>
        public byte* Memory;
        private readonly bool _own;
        private SKSurface? _surface;
        private byte* _shadow;
        private bool _isDrawn;
        private Kept? _image;

        public override int Width { get; }
        public override int Height { get; }
        public override PixelLayout Layout { get; }
        public int Format { get; }
        public int Stride { get; }
        public byte* Scan0 => _bits;
        public (double X, double Y) Dpi = (96, 96);
        public override double DpiX => Dpi.X;
        public override double DpiY => Dpi.Y;
        public uint[]? Colors;
        public override Palette? Palette => Colors == null ? null : new() { Colors = Colors };
        public Guid Raw = MemoryBmp;
        public List<Property> Properties = [];
        private Decoder? _file;
        private int _frame;

        public GpBitmap(int width, int height, int format, int stride = 0, byte* bits = null)
        {
            (Layout, Format) = (Formats.Layout(format), format);
            if (width <= 0 || height <= 0 || (long)width * height > int.MaxValue / 4) throw Maths.Wrong();
            (Width, Height) = (width, height);
            _own = bits == null;
            Stride = _own ? Layout.Stride(width) + 3 & ~3 : stride;
            _bits = _own ? (byte*)NativeMemory.AllocZeroed((nuint)((long)Stride * height)) : bits;
            Colors = Formats.Usual(Layout);
        }

        /// <summary>The same points, in another form if one is asked for.</summary>
        public static GpBitmap Of(Picture from, int format = 0)
        {
            if (format == 0) format = Formats.Of(from.Layout);
            var to = new GpBitmap(from.Width, from.Height, format) { Dpi = (from.DpiX, from.DpiY) };
            if (from.Palette is { } p && to.Layout.IsIndexed()) to.Colors = p.Colors;
            else if (to.Layout == PixelLayout.Indexed8 && from.Layout == PixelLayout.Gray8) to.Colors = [.. Enumerable.Range(0, 256).Select(i => 0xFF000000 | (uint)(i * 0x10101))];
            if (from.Layout == to.Layout || from.Layout == PixelLayout.Gray8 && to.Layout == PixelLayout.Indexed8) from.Copy(new(0, 0, to.Width, to.Height), to.Stride, to._bits);
            else
            {
                var row = new uint[to.Width];
                fixed (uint* r = row)
                    for (var y = 0; y < to.Height; y++) { from.Read(0, y, to.Width, r); to.Layout.Write(r, to.Row(y), to.Width, to.Colors); }
            }
            return to;
        }

        public static GpBitmap Open(byte[] file)
        {
            var d = Decoder.Open(file) ?? throw Maths.Wrong();
            var b = Frame(d, d.Kind == FileKind.Ico ? Largest(d) : 0);
            if (d.Kind == FileKind.Gif) b = b.Counted();
            (b._file, b.Raw) = (d, RawOf(d.Kind));
            if (d.Kind == FileKind.Jpeg) b.Properties = Exif.Read(file);
            if (d.Kind == FileKind.Gif && d.Frames.Count > 1)
            {
                using var codec = SKCodec.Create(SKData.CreateCopy(file));
                var times = new byte[4 * d.Frames.Count];
                for (var i = 0; i < d.Frames.Count; i++) BinaryPrimitives.WriteInt32LittleEndian(times.AsSpan(4 * i), codec.FrameInfo[i].Duration / 10);
                b.Properties = [new(0x5100, 4, times), new(0x5101, 3, BitConverter.GetBytes((short)Math.Max(0, codec.RepetitionCount)))];
            }
            return b;
        }
        private static int Largest(Decoder d) => Enumerable.Range(0, d.Frames.Count).MaxBy(i => d.Frames[i].Width * d.Frames[i].Height);
        private static GpBitmap Frame(Decoder d, int n)
        {
            var f = d.Frames[n];
            // The way through the codec makes 32 bits of everything; a file without holes has 24.
            return Of(f, f.Layout == PixelLayout.Bgr32 && d.Kind != FileKind.Bmp ? Formats.Rgb24 : 0);
        }
        /// <summary>With a number for each colour, if there are not too many.</summary>
        private GpBitmap Counted()
        {
            var (all, row) = (new Dictionary<uint, byte>(), new uint[Width]);
            var to = new GpBitmap(Width, Height, Formats.Indexed8) { Dpi = Dpi };
            fixed (uint* r = row)
                for (var y = 0; y < Height; y++)
                {
                    Read(0, y, Width, r);
                    for (var x = 0; x < Width; x++)
                    {
                        var c = r[x] >> 24 == 0 ? 0xFFFFFF : r[x];
                        if (!all.TryGetValue(c, out var n))
                        {
                            if (all.Count == 256) { to.Dispose(); return this; }
                            all[c] = n = (byte)all.Count;
                        }
                        to.Row(y)[x] = n;
                    }
                }
            to.Colors = [.. all.Keys.Concat(Enumerable.Repeat(0xFF000000, 256 - all.Count))];
            Dispose();
            return to;
        }
        private static Guid RawOf(FileKind k) => new(0xb96b3c00 | (uint)(k == FileKind.Bmp ? 0xab : k == FileKind.Jpeg ? 0xae : k == FileKind.Png ? 0xaf : k == FileKind.Gif ? 0xb0 : k == FileKind.Tiff ? 0xb1 : k == FileKind.Ico ? 0xb5 : 0xb7), 0x0728, 0x11d3, 0x9d, 0x7b, 0, 0, 0xf8, 0x1e, 0xf3, 0x2e);

        public Picture Clone() => new GpBitmap(this);
        private GpBitmap(GpBitmap from) : this(from.Width, from.Height, from.Format)
        {
            from.Copy(new(0, 0, Width, Height), Stride, _bits);
            (Dpi, Colors, Raw, Properties, _file, _frame) = (from.Dpi, from.Colors, from.Raw, [.. from.Properties], from._file, from._frame);
        }

        public Guid Dimension => _file?.Kind == FileKind.Gif ? Time : Page;
        public int FrameCount => _file?.Frames.Count ?? 1;
        /// <summary>This picture with another part of the file, or a new one where that has another size.</summary>
        public GpBitmap Select(int frame)
        {
            if (frame < 0 || frame >= FrameCount) throw Maths.Wrong();
            if (frame == _frame || _file == null) return this;
            _frame = frame;
            var f = Frame(_file, frame);
            if (_file.Kind == FileKind.Gif) f = f.Counted();
            if (f.Width != Width || f.Height != Height || f.Format != Format)
            {
                (f._file, f._frame, f.Raw, f.Properties) = (_file, frame, Raw, Properties);
                return f;
            }
            f.Copy(new(0, 0, Width, Height), Stride, _bits);
            if (f.Colors != null) Colors = f.Colors;
            f.Dispose();
            Touched();
            return this;
        }

        public byte* Row(int y) => _bits + (long)y * Stride;

        public override void Copy(Area part, int stride, byte* to)
        {
            Sync();
            var bits = Layout.Bits();
            var (first, shift, bytes) = (part.X * bits / 8, part.X * bits % 8, Layout.Stride(part.Width));
            for (var y = 0; y < part.Height; y++, to += stride)
            {
                var from = Row(part.Y + y) + first;
                if (shift == 0) Buffer.MemoryCopy(from, to, bytes, bytes);
                else for (var i = 0; i < bytes; i++) to[i] = (byte)(from[i] << shift | (first + i + 1 < Math.Abs(Stride) ? from[i + 1] >> 8 - shift : 0));
            }
        }

        public uint this[int x, int y]
        {
            get { uint c; if (x < 0 || y < 0 || x >= Width || y >= Height) throw Maths.Wrong(); Read(x, y, 1, &c); return c; }
            set
            {
                if (x < 0 || y < 0 || x >= Width || y >= Height || Layout.IsIndexed()) throw Maths.Wrong();
                Sync();
                Layout.Write(&value, Row(y) + (long)x * Layout.Bits() / 8, 1, Colors);
                Touched();
            }
        }

        // Skia draws on points that are multiplied with their alpha, in 32 bits. A picture of that kind is drawn on as it is, others have a double
        // for that, and what was drawn there goes back when somebody looks at the picture.

        private bool IsDirect => Layout is PixelLayout.Pbgra32 or PixelLayout.Bgr32 && Stride > 0;

        public SKCanvas Canvas
        {
            get
            {
                if (_surface != null) return _surface.Canvas;
                if (Layout.IsIndexed()) throw new InvalidOperationException("A Graphics object cannot be created from an image that has an indexed pixel format.");
                var info = new SKImageInfo(Width, Height, SKColorType.Bgra8888, Layout.HasAlpha() || Format == Formats.Argb1555 ? SKAlphaType.Premul : SKAlphaType.Opaque);
                if (IsDirect) _surface = SKSurface.Create(info, (nint)_bits, Stride);
                else
                {
                    _shadow = (byte*)NativeMemory.Alloc((nuint)info.BytesSize64);
                    Load();
                    _surface = SKSurface.Create(info, (nint)_shadow, info.RowBytes);
                }
                return _surface.Canvas;
            }
        }
        private void Load()
        {
            for (var y = 0; y < Height; y++)
            {
                var row = (uint*)_shadow + (long)y * Width;
                Layout.Read(Row(y), row, Width, Colors);
                if (Layout.HasAlpha()) for (var x = 0; x < Width; x++) row[x] = PixelLayouts.Premultiply(row[x]);
            }
        }

        /// <summary>Somebody has drawn on it.</summary>
        public void Drawn() { _isDrawn = true; Forget(); }
        private void Forget() { _image?.Release(); _image = null; }

        public void Sync()
        {
            if (!_isDrawn || _surface == null) return;
            _surface.Flush();
            _isDrawn = false;
            if (_shadow == null) return;
            var was = new uint[Width];
            fixed (uint* r = was)
                for (var y = 0; y < Height; y++)
                {
                    var row = (uint*)_shadow + (long)y * Width;
                    Layout.Read(Row(y), r, Width, Colors);
                    var changed = false;
                    // What nobody has drawn on stays as it was: on the way through the alpha the last bits would get lost.
                    for (var x = 0; x < Width; x++)
                        if (row[x] != (Layout.HasAlpha() ? PixelLayouts.Premultiply(r[x]) : r[x])) { r[x] = PixelLayouts.Unmultiply(row[x]); changed = true; }
                    if (changed) Layout.Write(r, Row(y), Width, Colors);
                }
        }

        /// <summary>Somebody has written to the points.</summary>
        public void Touched()
        {
            Forget();
            if (_shadow == null) return;
            _surface!.Flush();
            Load();
            _surface.Canvas.Discard();
        }

        public override SKImage ToImage()
        {
            if (!_own) return base.ToImage();
            // The one who asks puts it away after use. What was drawn with it may still look into it then.
            return (_image ??= new(base.ToImage())).Lend();
        }

        /// <summary>
        /// The points of a bitmap as they were at one moment, in the form of the renderer. Images look into them without a
        /// copy. The points stay until the last of these images is gone, and not only until the bitmap changes or is put
        /// away: a page for a printer is drawn later, and an icon lives longer than the bitmap that it was made of.
        /// </summary>
        private sealed class Kept(SKImage points)
        {
            // The bitmap itself is the first that holds them.
            private int _holders = 1;

            /// <summary>An image that looks into the points, and holds them as long as it or a drawing with it is there.</summary>
            public SKImage Lend()
            {
                using var at = points.PeekPixels();
                Interlocked.Increment(ref _holders);
                var lent = SKImage.FromPixels(at, (_, _) => Release());
                // Skia makes no image of what it takes for wrong, and then it never says that it is done with the points.
                if (lent == null) Release();
                return lent!;
            }

            public void Release()
            {
                if (Interlocked.Decrement(ref _holders) == 0) points.Dispose();
            }
        }

        public void Dispose()
        {
            Forget();
            // The memory belongs to somebody who wants to see in it what was drawn.
            if (!_own) Sync();
            _surface?.Dispose();
            _surface = null;
            GC.SuppressFinalize(this);
            Free();
        }
        ~GpBitmap() => Free();
        private void Free()
        {
            if (_shadow != null) NativeMemory.Free(_shadow);
            if (_own && _bits != null) NativeMemory.Free(_bits);
            if (Memory != null) NativeMemory.Free(Memory);
            _shadow = _bits = Memory = null;
        }

        public int Flags => (Layout.HasAlpha() || Colors is { } c && Array.Exists(c, x => x >> 24 != 255) ? 2 : 0) | (_file == null ? 0 : 0x13000 | (Layout == PixelLayout.Indexed8 && _file.Kind == FileKind.Jpeg ? 0x40 : 0x10));

        // Files that get one page after the other.

        private (FileKind Kind, Func<Stream> To, int Quality, List<Picture> Frames)? _saving;

        public void Save(FileKind kind, Func<Stream> to, int quality, bool more)
        {
            Sync();
            using (var s = to()) Encoder.Write(kind, [this], s, quality);
            _saving = more ? (kind, to, quality, [Clone()]) : null;
        }
        public void SaveMore(GpBitmap? next)
        {
            if (_saving is not var (kind, to, quality, frames)) throw Maths.Wrong();
            frames.Add((next ?? this).Clone());
            using var s = to();
            Encoder.Write(kind, frames, s, quality);
        }
        public void SaveEnd() => _saving = null;
    }

    /// <summary>What a camera writes beside the picture.</summary>
    internal static class Exif
    {
        public static List<Property> Read(byte[] f)
        {
            var all = new List<Property>();
            for (var at = 2; at + 10 <= f.Length && f[at] == 0xFF && f[at + 1] != 0xDA; at += 2 + BinaryPrimitives.ReadUInt16BigEndian(f.AsSpan(at + 2)))
                if (f[at + 1] == 0xE1 && f.AsSpan(at + 4, 4).SequenceEqual("Exif"u8))
                {
                    try { Directory(f.AsSpan(at + 10, Math.Min(BinaryPrimitives.ReadUInt16BigEndian(f.AsSpan(at + 2)) - 8, f.Length - at - 10)), -1, all, 0); }
                    catch (ArgumentOutOfRangeException) { /* Cut off: what came before counts. */ }
                    break;
                }
            return all;
        }
        private static void Directory(ReadOnlySpan<byte> t, int at, List<Property> to, int depth)
        {
            var big = t[0] == 'M';
            int Short(ReadOnlySpan<byte> s, int i) => big ? BinaryPrimitives.ReadUInt16BigEndian(s[i..]) : BinaryPrimitives.ReadUInt16LittleEndian(s[i..]);
            int Int(ReadOnlySpan<byte> s, int i) => big ? BinaryPrimitives.ReadInt32BigEndian(s[i..]) : BinaryPrimitives.ReadInt32LittleEndian(s[i..]);
            if (at < 0) at = Int(t, 4);
            var count = Short(t, at);
            for (var i = 0; i < count; i++)
            {
                var e = at + 2 + 12 * i;
                var (id, type, n) = (Short(t, e), Short(t, e + 2), Int(t, e + 4));
                if (type is < 1 or > 12 || n is < 0 or > 1 << 20) continue;
                var size = type is 1 or 2 or 6 or 7 ? 1 : type is 3 or 8 ? 2 : type is 5 or 10 or 12 ? 8 : 4;
                var from = size * n <= 4 ? e + 8 : Int(t, e + 8);
                if (from < 0 || from + size * n > t.Length) continue;
                var value = t.Slice(from, size * n).ToArray();
                // System.Drawing gives numbers as the machine has them.
                var unit = size == 8 && type != 12 ? 4 : size;
                if (big && unit > 1) for (var k = 0; k + unit <= value.Length; k += unit) Array.Reverse(value, k, unit);
                if (id is 0x8769 or 0x8825 && depth == 0) Directory(t, BitConverter.ToInt32(value), to, 1);
                else to.Add(new(id, (short)(type is 6 ? 1 : type is 8 ? 3 : type), value));
            }
        }
    }

    internal enum ImageAdjust { Default, Bitmap, Brush, Pen, Text }

    /// <summary>How the colors of a picture change while it is drawn.</summary>
    internal sealed unsafe class GpAttributes
    {
        private sealed class Change
        {
            public float[]? Matrix, Gray;
            public int MatrixFlags, Channel = -1;
            public float? Gamma, Threshold;
            public (uint Low, uint High)? Keys;
            public (uint From, uint To)[]? Table;
            public bool IsOff;
            public bool IsNothing => IsOff || Matrix == null && Gamma == null && Threshold == null && Keys == null && Table == null && Channel < 0;
            public Change Clone() => (Change)MemberwiseClone();
        }
        private Change?[] _changes = new Change?[5];
        public int Wrap = 4;
        public uint Outside;

        public GpAttributes Clone() => new() { _changes = [.. _changes.Select(c => c?.Clone())], Wrap = Wrap, Outside = Outside };
        private Change At(int type) => _changes[type is >= 0 and < 5 ? type : throw Maths.Wrong()] ??= new();

        public void Matrix(int type, float[]? matrix, float[]? gray, int flags) { var c = At(type); (c.Matrix, c.Gray, c.MatrixFlags) = (matrix, gray, flags); }
        public void Gamma(int type, float? to) => At(type).Gamma = to;
        public void Threshold(int type, float? to) => At(type).Threshold = to;
        public void Keys(int type, (uint, uint)? to) => At(type).Keys = to;
        public void Table(int type, (uint, uint)[]? to) => At(type).Table = to;
        public void Off(int type, bool to) => At(type).IsOff = to;
        public void Channel(int type, int to) => At(type).Channel = to;

        public bool Changes(ImageAdjust what) => Of(what) is { IsNothing: false };
        private Change? Of(ImageAdjust what) => _changes[(int)what] ?? _changes[0];

        public uint[] Apply(uint[] colors, ImageAdjust what)
        {
            var to = (uint[])colors.Clone();
            if (Of(what) is { IsNothing: false } c) fixed (uint* p = to) Apply(c, p, to.Length);
            return to;
        }
        public GpBitmap Apply(GpBitmap from, ImageAdjust what)
        {
            if (Of(what) is not { IsNothing: false } c) return from;
            var to = GpBitmap.Of(from, Formats.Argb32);
            for (var y = 0; y < to.Height; y++) Apply(c, (uint*)to.Row(y), to.Width);
            return to;
        }
        private static void Apply(Change c, uint* p, int count)
        {
            static float Part(uint v, int shift) => (v >> shift & 255) / 255f;
            static uint Whole(float f) => (uint)Math.Clamp(f * 255 + .5f, 0, 255);
            var gamma = c.Gamma is { } g ? Enumerable.Range(0, 256).Select(i => (uint)Math.Clamp(Math.Pow(i / 255.0, g) * 255 + .5, 0, 255)).ToArray() : null;
            for (var i = 0; i < count; i++)
            {
                var v = p[i];
                if (c.Table != null) foreach (var (from, to) in c.Table) if (v == from) { v = to; break; }
                if (c.Keys is var (low, high))
                {
                    bool In(int s) => (v >> s & 255) >= (low >> s & 255) && (v >> s & 255) <= (high >> s & 255);
                    if (In(0) && In(8) && In(16)) { p[i] = 0; continue; }
                }
                var m = c.Matrix;
                if (m != null && c.MatrixFlags != 0 && (v & 255) == (v >> 8 & 255) && (v & 255) == (v >> 16 & 255)) m = c.MatrixFlags == 2 ? c.Gray : null;
                if (m != null)
                {
                    var (r, gr, b, a) = (Part(v, 16), Part(v, 8), Part(v, 0), Part(v, 24));
                    float Row(int k) => r * m[k] + gr * m[5 + k] + b * m[10 + k] + a * m[15 + k] + m[20 + k];
                    v = Whole(Row(2)) | Whole(Row(1)) << 8 | Whole(Row(0)) << 16 | Whole(Row(3)) << 24;
                }
                if (gamma != null) v = gamma[v & 255] | gamma[v >> 8 & 255] << 8 | gamma[v >> 16 & 255] << 16 | v & 0xFF000000;
                if (c.Threshold is { } t) v = (Part(v, 0) > t ? 255u : 0) | (Part(v, 8) > t ? 255u : 0) << 8 | (Part(v, 16) > t ? 255u : 0) << 16 | v & 0xFF000000;
                if (c.Channel >= 0)
                {
                    // Cyan, magenta and yellow are what is missing to white, and black what all three have.
                    var (cy, ma, ye) = (255 - (v >> 16 & 255), 255 - (v >> 8 & 255), 255 - (v & 255));
                    var k = Math.Min(cy, Math.Min(ma, ye));
                    var one = 255 - (c.Channel switch { 0 => cy - k, 1 => ma - k, 2 => ye - k, _ => k });
                    v = one | one << 8 | one << 16 | v & 0xFF000000;
                }
                p[i] = v;
            }
        }
    }

    /// <summary>A stream of COM, as System.Drawing makes one of every stream of .NET.</summary>
    internal sealed unsafe class ComStream(nint at) : Stream
    {
        private readonly nint* _table = *(nint**)at;
        private static void Check(int result) { if (result < 0) Marshal.ThrowExceptionForHR(result); }

        public static byte[] All(nint at)
        {
            using var s = new ComStream(at);
            s.Position = 0;
            using var to = new MemoryStream();
            s.CopyTo(to);
            return to.ToArray();
        }

        public override int Read(byte[] buffer, int offset, int count)
        {
            uint read = 0;
            if (count > 0) fixed (byte* b = &buffer[offset]) Check(((delegate* unmanaged[Stdcall]<nint, byte*, uint, uint*, int>)_table[3])(at, b, (uint)count, &read));
            return (int)read;
        }
        public override void Write(byte[] buffer, int offset, int count)
        {
            uint written = 0;
            if (count > 0) fixed (byte* b = &buffer[offset]) Check(((delegate* unmanaged[Stdcall]<nint, byte*, uint, uint*, int>)_table[4])(at, b, (uint)count, &written));
        }
        public override long Seek(long offset, SeekOrigin origin)
        {
            ulong now = 0;
            Check(((delegate* unmanaged[Stdcall]<nint, long, uint, ulong*, int>)_table[5])(at, offset, (uint)origin, &now));
            return (long)now;
        }
        public override bool CanRead => true;
        public override bool CanWrite => true;
        public override bool CanSeek => true;
        public override long Length { get { var now = Position; var end = Seek(0, SeekOrigin.End); Position = now; return end; } }
        public override long Position { get => Seek(0, SeekOrigin.Current); set => Seek(value, SeekOrigin.Begin); }
        public override void SetLength(long value) => Check(((delegate* unmanaged[Stdcall]<nint, ulong, int>)_table[6])(at, (ulong)value));
        public override void Flush() { }
    }

    public static unsafe partial class Flat
    {
        private static GpBitmap Bits(nint image) => Of<GpBitmap>(image);

        private static byte[] FileAt(char* name)
        {
            var path = new string(name);
            // What System.Drawing has always said when there is no such file.
            return File.Exists(path) ? File.ReadAllBytes(path) : throw new FileNotFoundException(path);
        }
        public static void GdipCreateBitmapFromFile(char* name, nint* to) => Put(to, GpBitmap.Open(FileAt(name)));
        public static void GdipCreateBitmapFromFileICM(char* name, nint* to) => Put(to, GpBitmap.Open(FileAt(name)));
        public static void GdipLoadImageFromFile(char* name, nint* to) => Put(to, GpBitmap.Open(FileAt(name)));
        public static void GdipLoadImageFromFileICM(char* name, nint* to) => Put(to, GpBitmap.Open(FileAt(name)));
        public static void GdipCreateBitmapFromStream(nint s, nint* to) => Put(to, GpBitmap.Open(ComStream.All(s)));
        public static void GdipCreateBitmapFromStreamICM(nint s, nint* to) => Put(to, GpBitmap.Open(ComStream.All(s)));
        public static void GdipLoadImageFromStream(nint s, nint* to) => Put(to, GpBitmap.Open(ComStream.All(s)));
        public static void GdipLoadImageFromStreamICM(nint s, nint* to) => Put(to, GpBitmap.Open(ComStream.All(s)));
        public static void GdipCreateBitmapFromScan0(int width, int height, int stride, int format, byte* scan0, nint* to) => Put(to, new GpBitmap(width, height, format, stride, scan0));
        public static void GdipCreateBitmapFromGraphics(int width, int height, nint g, nint* to) => Put(to, new GpBitmap(width, height, Formats.PArgb32) { Dpi = (Canvas(g).DpiX, Canvas(g).DpiY) });
        public static void GdipCloneImage(nint image, nint* to) => Put(to, Bits(image).Clone());
        public static void GdipDisposeImage(nint image) => Handles.Release(image);
        public static void GdipCloneBitmapArea(float x, float y, float w, float h, int format, nint image, nint* to) => GdipCloneBitmapAreaI((int)x, (int)y, (int)w, (int)h, format, image, to);
        public static void GdipCloneBitmapAreaI(int x, int y, int w, int h, int format, nint image, nint* to)
        {
            var b = Bits(image);
            if (w <= 0 || h <= 0 || x < 0 || y < 0 || x + w > b.Width || y + h > b.Height) throw new OutOfMemoryException();
            var made = GpBitmap.Of(new Clipped(b, new(x, y, w, h)), format);
            made.Raw = b.Raw;
            Put(to, made);
        }
        public static void GdipBitmapConvertFormat(nint image, int format, int dither, int kind, uint* palette, float threshold) => throw new NotImplementedException();

        public static void GdipBitmapGetPixel(nint image, int x, int y, uint* to) => *to = Bits(image)[x, y];
        public static void GdipBitmapSetPixel(nint image, int x, int y, uint to) => Bits(image)[x, y] = to;
        public static void GdipBitmapSetResolution(nint image, float x, float y) => Bits(image).Dpi = x > 0 && y > 0 ? (x, y) : throw Maths.Wrong();

        public struct LockedData { internal int Width, Height, Stride, Format; internal byte* Scan0; internal nint Reserved; }
        /// <summary>1 for reading, 2 for writing, 4 for memory that the app brings.</summary>
        private sealed record Locked(int X, int Y, int How, bool IsDirect, bool IsTheirs);

        public static void GdipBitmapLockBits(nint image, RectI* part, uint how, int format, LockedData* to)
        {
            var b = Bits(image);
            var r = part == null ? new RectI { Width = b.Width, Height = b.Height } : *part;
            if (r.X < 0 || r.Y < 0 || r.Width <= 0 || r.Height <= 0 || r.X + r.Width > b.Width || r.Y + r.Height > b.Height) throw Maths.Wrong();
            b.Sync();
            var (layout, theirs) = (Formats.Layout(format), (how & 4) != 0);
            (to->Width, to->Height, to->Format) = (r.Width, r.Height, format);
            var direct = !theirs && format == b.Format && r.X * layout.Bits() % 8 == 0;
            to->Reserved = New(new Locked(r.X, r.Y, (int)how, direct, theirs));
            if (direct) { to->Stride = b.Stride; to->Scan0 = b.Row(r.Y) + r.X * layout.Bits() / 8; return; }
            if (!theirs)
            {
                to->Stride = layout.Stride(r.Width) + 3 & ~3;
                to->Scan0 = (byte*)NativeMemory.AllocZeroed((nuint)((long)to->Stride * r.Height));
            }
            if ((how & 1) == 0 && theirs) return;
            var row = new uint[r.Width];
            fixed (uint* p = row)
                for (var y = 0; y < r.Height; y++)
                {
                    var line = to->Scan0 + (long)y * to->Stride;
                    if (layout == b.Layout) { b.Copy(new(r.X, r.Y + y, r.Width, 1), 0, line); continue; }
                    b.Read(r.X, r.Y + y, r.Width, p);
                    layout.Write(p, line, r.Width, b.Colors ?? Formats.Usual(layout));
                }
        }
        public static void GdipBitmapUnlockBits(nint image, LockedData* data)
        {
            var b = Bits(image);
            var l = Of<Locked>(data->Reserved);
            Handles.Forget(data->Reserved);
            if ((l.How & 2) != 0)
            {
                if (!l.IsDirect)
                {
                    var layout = Formats.Layout(data->Format);
                    var row = new uint[data->Width];
                    fixed (uint* p = row)
                        for (var y = 0; y < data->Height; y++)
                        {
                            layout.Read(data->Scan0 + (long)y * data->Stride, p, data->Width, b.Colors ?? Formats.Usual(layout));
                            b.Layout.Write(p, b.Row(l.Y + y) + (long)l.X * b.Layout.Bits() / 8, data->Width, b.Colors);
                        }
                }
                b.Touched();
            }
            if (!l.IsDirect && !l.IsTheirs) NativeMemory.Free(data->Scan0);
            data->Scan0 = null;
            data->Reserved = 0;
        }

        public static void GdipGetImageWidth(nint image, int* to) => *to = Bits(image).Width;
        public static void GdipGetImageHeight(nint image, int* to) => *to = Bits(image).Height;
        public static void GdipGetImageDimension(nint image, float* w, float* h) => (*w, *h) = (Bits(image).Width, Bits(image).Height);
        public static void GdipGetImageBounds(nint image, RectF* to, int* unit) => (*to, *unit) = (new(0, 0, Bits(image).Width, Bits(image).Height), GpGraphics.Pixel);
        public static void GdipGetImageHorizontalResolution(nint image, float* to) => *to = (float)Bits(image).DpiX;
        public static void GdipGetImageVerticalResolution(nint image, float* to) => *to = (float)Bits(image).DpiY;
        public static void GdipGetImagePixelFormat(nint image, int* to) => *to = Bits(image).Format;
        public static void GdipGetImageRawFormat(nint image, Guid* to) => *to = Bits(image).Raw;
        public static void GdipGetImageType(nint image, int* to) => *to = Told(Bits(image) != null);
        public static void GdipGetImageFlags(nint image, int* to) => *to = Bits(image).Flags;
        public static void GdipImageForceValidation(nint image) => Bits(image);
        public static void GdipImageGetFrameDimensionsCount(nint image, int* to) => *to = Told(Bits(image) != null);
        public static void GdipImageGetFrameDimensionsList(nint image, Guid* to, int count) { if (count > 0) *to = Bits(image).Dimension; }
        public static void GdipImageGetFrameCount(nint image, Guid* dimension, int* to) => *to = *dimension == Bits(image).Dimension || *dimension == GpBitmap.Page ? Bits(image).FrameCount : throw Maths.Wrong();
        public static void GdipImageSelectActiveFrame(nint image, Guid* dimension, int frame)
        {
            var b = Bits(image);
            if (b.Select(frame) is var other && other != b) { Handles.Replace(image, other); b.Dispose(); }
        }

        public static void GdipGetImagePaletteSize(nint image, int* to) => *to = 8 + 4 * (Bits(image).Colors?.Length ?? 0);
        /// <summary>First what kind of colors there are and how many, then they themselves.</summary>
        public static void GdipGetImagePalette(nint image, uint* to, int size)
        {
            var c = Bits(image).Colors ?? [];
            to[0] = (Array.Exists(c, x => x >> 24 != 255) ? 1u : 0) | (c.Length > 0 && Array.TrueForAll(c, x => (x & 255) == (x >> 8 & 255) && (x & 255) == (x >> 16 & 255)) ? 2u : 0);
            to[1] = (uint)c.Length;
            Fill(to + 2, c, (size - 8) / 4);
        }
        public static void GdipSetImagePalette(nint image, uint* from)
        {
            var b = Bits(image);
            if (!b.Layout.IsIndexed() || from[1] > 256) throw Maths.Wrong();
            b.Colors = new ReadOnlySpan<uint>(from + 2, (int)from[1]).ToArray();
            b.Touched();
        }

        public static void GdipImageRotateFlip(nint image, int how)
        {
            // The picture stays the same for the app, but it may get another size: so the number means another one from now on.
            var b = Bits(image);
            if (how == 0) return;
            var turned = GpBitmap.Of(new Swapped(b, how), b.Format);
            (turned.Raw, turned.Properties, turned.Colors, turned.Dpi) = (b.Raw, b.Properties, b.Colors, how % 2 == 0 ? b.Dpi : (b.Dpi.Y, b.Dpi.X));
            Handles.Replace(image, turned);
            b.Dispose();
        }
        /// <summary>First turned to the right by some quarters, and then left and right are changed.</summary>
        private sealed class Swapped(GpBitmap from, int how) : Picture
        {
            public override int Width => how % 2 == 0 ? from.Width : from.Height;
            public override int Height => how % 2 == 0 ? from.Height : from.Width;
            public override PixelLayout Layout => from.Layout;
            public override Palette? Palette => from.Palette;
            public override void Copy(Area part, int stride, byte* to)
            {
                var bits = Layout.Bits();
                from.Sync();
                for (var y = 0; y < part.Height; y++)
                    for (var x = 0; x < part.Width; x++)
                    {
                        var (u, v) = (part.X + x, part.Y + y);
                        if (how >= 4) u = Width - 1 - u;
                        var (p, q) = (how & 3) switch { 0 => (u, v), 1 => (v, from.Height - 1 - u), 2 => (from.Width - 1 - u, from.Height - 1 - v), _ => (from.Width - 1 - v, u) };
                        byte* source = from.Row(q) + (long)p * bits / 8, target = to + (long)y * stride + (long)x * bits / 8;
                        if (bits >= 8) { for (var i = 0; i < bits / 8; i++) target[i] = source[i]; continue; }
                        var (mask, at) = ((1 << bits) - 1, 8 - bits - x * bits % 8);
                        *target = (byte)(*target & ~(mask << at) | (*source >> 8 - bits - p * bits % 8 & mask) << at);
                    }
            }
        }

        public static void GdipGetImageThumbnail(nint image, int width, int height, nint* to, nint asked, void* data)
        {
            if (width <= 0 || height <= 0) (width, height) = (120, 120);
            var small = new GpBitmap(width, height, Formats.PArgb32);
            using (var from = Bits(image).ToImage()) small.Canvas.DrawImage(from, new SKRect(0, 0, width, height), new SKSamplingOptions(SKFilterMode.Linear, SKMipmapMode.Linear));
            small.Drawn();
            Put(to, small);
        }

        // What stands beside the points.

        public struct Item { internal int Id, Length; internal short Type; internal byte* Value; }
        private static void Give(Property p, Item* to, byte* at)
        {
            *to = new() { Id = p.Id, Length = p.Value.Length, Type = p.Type, Value = at };
            p.Value.CopyTo(new Span<byte>(at, p.Value.Length));
        }
        private static Property Property(nint image, int id) => Bits(image).Properties.Find(p => p.Id == id) ?? throw new ArgumentException("Property cannot be found.");
        public static void GdipGetPropertyCount(nint image, int* to) => *to = Bits(image).Properties.Count;
        public static void GdipGetPropertyIdList(nint image, int count, int* to) => Fill(to, [.. Bits(image).Properties.Select(p => p.Id)], count);
        public static void GdipGetPropertyItemSize(nint image, int id, int* to) => *to = sizeof(Item) + Property(image, id).Value.Length;
        public static void GdipGetPropertyItem(nint image, int id, int size, Item* to) => Give(Property(image, id), to, (byte*)(to + 1));
        public static void GdipGetPropertySize(nint image, int* size, int* count) => (*size, *count) = (Bits(image).Properties.Sum(p => sizeof(Item) + p.Value.Length), Bits(image).Properties.Count);
        public static void GdipGetAllPropertyItems(nint image, int size, int count, Item* to)
        {
            var at = (byte*)(to + count);
            foreach (var p in Bits(image).Properties) { Give(p, to++, at); at += p.Value.Length; }
        }
        public static void GdipSetPropertyItem(nint image, Item* from)
        {
            Bits(image).Properties.RemoveAll(p => p.Id == from->Id);
            Bits(image).Properties.Add(new(from->Id, from->Type, new ReadOnlySpan<byte>(from->Value, from->Length).ToArray()));
        }
        public static void GdipRemovePropertyItem(nint image, int id) => Bits(image).Properties.Remove(Property(image, id));

        // Files.

        private sealed record Codec(FileKind? Kind, string Name, string Endings, string Mime, byte Number, byte Format, bool Writes, byte[][] Begins, byte[][] Masks)
        {
            public Guid Id => new(0x557cf400u + Number, 0x1a04, 0x11d3, 0x9a, 0x73, 0, 0, 0xf8, 0x1e, 0xf3, 0x2e);
            public Guid FormatId => new(0xb96b3c00u + Format, 0x0728, 0x11d3, 0x9d, 0x7b, 0, 0, 0xf8, 0x1e, 0xf3, 0x2e);
        }
        private static readonly Codec[] Codecs =
        [
            Known(FileKind.Bmp, "BMP", "*.BMP;*.DIB;*.RLE", "image/bmp", 0, 0xab, "BM"u8.ToArray()),
            Known(FileKind.Jpeg, "JPEG", "*.JPG;*.JPEG;*.JPE;*.JFIF", "image/jpeg", 1, 0xae, [0xFF, 0xD8]),
            Known(FileKind.Gif, "GIF", "*.GIF", "image/gif", 2, 0xb0, "GIF89a"u8.ToArray(), "GIF87a"u8.ToArray()),
            Known(FileKind.Tiff, "TIFF", "*.TIF;*.TIFF", "image/tiff", 5, 0xb1, "II"u8.ToArray(), "MM"u8.ToArray()),
            Known(FileKind.Png, "PNG", "*.PNG", "image/png", 6, 0xaf, [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]),
            Known(FileKind.Ico, "ICO", "*.ICO", "image/x-icon", 7, 0xb5, [0, 0, 1, 0]) with { Writes = false },
        ];
        private static Codec Known(FileKind kind, string name, string endings, string mime, byte number, byte format, params byte[][] begins) =>
            new(kind, name, endings, mime, number, format, true, begins, [.. begins.Select(b => Enumerable.Repeat((byte)0xFF, b.Length).ToArray())]);

        public struct CodecInfo { internal Guid Id, Format; internal char* Name, Dll, Description, Endings, Mime; internal int Flags, Version, Count, Size; internal byte* Patterns, Masks; }
        private static int SizeOf(Codec[] all) => all.Sum(c => sizeof(CodecInfo) + 2 * ($"Built-in {c.Name} Codec".Length + c.Name.Length + c.Endings.Length + c.Mime.Length + 4) + 2 * c.Begins.Sum(b => b.Length));
        private static void Give(Codec[] all, int size, CodecInfo* to)
        {
            if (size < SizeOf(all)) throw Maths.Wrong();
            var at = (byte*)(to + all.Length);
            char* Text(string s) { var p = (char*)at; s.CopyTo(new Span<char>(p, s.Length)); p[s.Length] = '\0'; at += 2 * (s.Length + 1); return p; }
            byte* Bytes(byte[][] b) { var p = at; foreach (var x in b) { x.CopyTo(new Span<byte>(at, x.Length)); at += x.Length; } return p; }
            for (var i = 0; i < all.Length; i++)
            {
                var c = all[i];
                to[i] = new()
                {
                    Id = c.Id, Format = c.FormatId, Name = Text($"Built-in {c.Name} Codec"), Description = Text(c.Name), Endings = Text(c.Endings), Mime = Text(c.Mime),
                    Flags = c.Writes ? 0x10007 : 0x10006, Version = 1, Count = c.Begins.Length, Size = c.Begins[0].Length,
                };
            }
            for (var i = 0; i < all.Length; i++) { to[i].Patterns = Bytes(all[i].Begins); to[i].Masks = Bytes(all[i].Masks); }
        }
        private static Codec[] Writers => [.. Codecs.Where(c => c.Writes)];
        public static void GdipGetImageDecodersSize(int* count, int* size) => (*count, *size) = (Codecs.Length, SizeOf(Codecs));
        public static void GdipGetImageDecoders(int count, int size, CodecInfo* to) => Give(Codecs, size, to);
        public static void GdipGetImageEncodersSize(int* count, int* size) => (*count, *size) = (Writers.Length, SizeOf(Writers));
        public static void GdipGetImageEncoders(int count, int size, CodecInfo* to) => Give(Writers, size, to);

        public struct Wish { internal Guid What; internal int Count, Type; internal void* Value; }
        public struct Wishes { internal int Count; internal Wish First; }
        private static readonly Guid Quality = new("1d5be4b5-fa4a-452d-9cdd-5db35105e7eb"), SaveFlag = new("292266fc-ac40-47bf-8cfc-a85b89a655de");
        private static int? Wanted(Wishes* all, in Guid what)
        {
            for (var i = 0; all != null && i < all->Count; i++)
                if ((&all->First)[i] is { Count: > 0 } w && w.What == what) return w.Type == 3 ? *(short*)w.Value : *(int*)w.Value;
            return null;
        }
        private static void Save(nint image, Guid* encoder, Wishes* wishes, Func<Stream> to)
        {
            var kind = Array.Find(Codecs, c => c.Writes && c.Id == *encoder)?.Kind ?? throw new FileNotFoundException("No codec for that.");
            Bits(image).Save(kind, to, Math.Clamp(Wanted(wishes, Quality) ?? 75, 1, 100), Wanted(wishes, SaveFlag) == 18);
        }
        public static void GdipSaveImageToFile(nint image, char* name, Guid* encoder, Wishes* wishes) { var path = new string(name); Save(image, encoder, wishes, () => File.Create(path)); }
        public static void GdipSaveImageToStream(nint image, nint stream, Guid* encoder, Wishes* wishes)
        {
            // Its place is where the picture begins, also when it is written again with one page more.
            var start = new ComStream(stream).Position;
            Save(image, encoder, wishes, () => { var s = new ComStream(stream); s.Position = start; return s; });
        }
        public static void GdipSaveAdd(nint image, Wishes* wishes) { if (Wanted(wishes, SaveFlag) == 20) Bits(image).SaveEnd(); else Bits(image).SaveMore(null); }
        public static void GdipSaveAddImage(nint image, nint next, Wishes* wishes) => Bits(image).SaveMore(Bits(next));

        // How colors change.

        private static GpAttributes Changes(nint a) => Of<GpAttributes>(a);
        public static void GdipCreateImageAttributes(nint* to) => Put(to, new GpAttributes());
        public static void GdipCloneImageAttributes(nint a, nint* to) => Put(to, Changes(a).Clone());
        public static void GdipDisposeImageAttributes(nint a) => Handles.Release(a);
        public static void GdipSetImageAttributesColorMatrix(nint a, int type, int on, float* matrix, float* gray, int flags) =>
            Changes(a).Matrix(type, on != 0 ? Floats(matrix, 25) : null, on != 0 && gray != null ? Floats(gray, 25) : null, flags);
        public static void GdipSetImageAttributesGamma(nint a, int type, int on, float to) => Changes(a).Gamma(type, on != 0 ? to : null);
        public static void GdipSetImageAttributesThreshold(nint a, int type, int on, float to) => Changes(a).Threshold(type, on != 0 ? to : null);
        public static void GdipSetImageAttributesNoOp(nint a, int type, int on) => Changes(a).Off(type, on != 0);
        public static void GdipSetImageAttributesColorKeys(nint a, int type, int on, uint low, uint high) => Changes(a).Keys(type, on != 0 ? (low, high) : null);
        public static void GdipSetImageAttributesOutputChannel(nint a, int type, int on, int channel) => Changes(a).Channel(type, on != 0 ? channel : -1);
        public static void GdipSetImageAttributesRemapTable(nint a, int type, int on, int count, uint* pairs) => Changes(a).Table(type, on != 0 ? [.. Enumerable.Range(0, count).Select(i => (pairs[2 * i], pairs[2 * i + 1]))] : null);
        public static void GdipSetImageAttributesWrapMode(nint a, int wrap, uint outside, int clamp) => (Changes(a).Wrap, Changes(a).Outside) = (wrap, outside);
        public static void GdipGetImageAttributesAdjustedPalette(nint a, uint* palette, int type)
        {
            var all = Changes(a).Apply(new ReadOnlySpan<uint>(palette + 2, (int)palette[1]).ToArray(), (ImageAdjust)type);
            Fill(palette + 2, all, all.Length);
        }

        // A picture that is drawn often.

        public static void GdipCreateCachedBitmap(nint image, nint g, nint* to) => Put(to, (GpBitmap)Bits(image).Clone());
        public static void GdipDeleteCachedBitmap(nint b) => Handles.Release(b);
    }
}

namespace Portable.Drawing
{
    using System.Runtime.InteropServices;

    /// <summary>Direct imports of user32 and gdi32 share the drawing library's handles.</summary>
    public static unsafe class NativeFonts
    {
        public static void Register() => WindowsLibraries.RegisterDrawing(typeof(User), typeof(Gdi));

        private static class User
        {
            [UnmanagedCallersOnly] public static nint GetDC(nint window) => Flat.GetDC(window);
            [UnmanagedCallersOnly] public static int ReleaseDC(nint window, nint dc) => Flat.ReleaseDC(window, dc);
        }

        private static class Gdi
        {
            [UnmanagedCallersOnly] public static nint CreateCompatibleDC(nint dc) => Flat.CreateCompatibleDC(dc);
            [UnmanagedCallersOnly] public static nint CreateDC(nint driver, nint device, nint port, nint mode) => Flat.GetDC(0);
            [UnmanagedCallersOnly] public static int DeleteDC(nint dc) => Flat.DeleteDC(dc);
            [UnmanagedCallersOnly] public static int DeleteObject(nint handle) => Flat.DeleteObject(handle);
            [UnmanagedCallersOnly] public static nint GetStockObject(int index) => Flat.GetStockObject(index);
            [UnmanagedCallersOnly] public static nint CreateFontIndirectW(Flat.LogFont* font) => font == null ? 0 : Flat.CreateFontIndirectW(font);
            [UnmanagedCallersOnly] public static nint SelectObject(nint dc, nint handle) => Flat.SelectObject(dc, handle);
            [UnmanagedCallersOnly] public static int GetDeviceCaps(nint dc, int index) => Flat.GetDeviceCaps(dc, index);
            [UnmanagedCallersOnly] public static uint GetFontData(nint dc, uint table, uint offset, byte* destination, uint size)
            {
                try { return Flat.GetFontData(dc, table, offset, destination, size); }
                catch (Exception) { return uint.MaxValue; } // No exception may cross the native boundary.
            }
        }
    }
}

namespace Portable.Drawing
{
    using System.Runtime.InteropServices;
    using SkiaSharp;

    /// <summary>Whether System.Drawing goes to the functions here or to those of Windows.</summary>
    public static class Own
    {
        /// <summary>On Windows those of Windows are taken. CONFIG_APP_DRAWING=own is for comparing the two.</summary>
        public static bool IsOn { get; } = !OperatingSystem.IsWindows() || Environment.GetEnvironmentVariable("CONFIG_APP_DRAWING") == "own";

        /// <summary>Only Windows says when its colors change. Elsewhere .NET throws when somebody wants to hear of it: once for the first brush in such a color.</summary>
        public static void Hear(Microsoft.Win32.UserPreferenceChangedEventHandler told) { if (OperatingSystem.IsWindows()) Microsoft.Win32.SystemEvents.UserPreferenceChanged += told; }

        /// <summary>Nobody has written that one yet. The number says so to System.Drawing.</summary>
        public static int Missing(string function)
        {
            _ = Portable.Missing.Call("gdiplus", function);
            return (int)Status.NotImplemented;
        }
    }

    /// <summary>What the functions of GDI+ answer. Most of ours throw what System.Drawing would make of it instead.</summary>
    internal enum Status { Ok = 0, InvalidParameter = 2, OutOfMemory = 3, InsufficientBuffer = 5, NotImplemented = 6, FontFamilyNotFound = 14, NotTrueTypeFont = 16, PropertyNotFound = 19 }

    [StructLayout(LayoutKind.Sequential)]
    public struct RectF(float x, float y, float width, float height)
    {
        public float X = x, Y = y, Width = width, Height = height;
        public static implicit operator SKRect(RectF r) => new(r.X, r.Y, r.X + r.Width, r.Y + r.Height);
        public static implicit operator RectF(SKRect r) => new(r.Left, r.Top, r.Width, r.Height);
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct RectI
    {
        public int X, Y, Width, Height;
        public static implicit operator SKRect(RectI r) => new(r.X, r.Y, r.X + r.Width, r.Y + r.Height);
        public static implicit operator RectF(RectI r) => new(r.X, r.Y, r.Width, r.Height);
    }

    /// <summary>In GDI+ a matrix is a thing of its own with a number.</summary>
    internal sealed class GpMatrix(SKMatrix value) { public SKMatrix M = value; }

    internal static unsafe class Maths
    {
        public const int Prepend = 0;

        /// <summary>x' = x·a + y·c + dx, y' = x·b + y·d + dy.</summary>
        public static SKMatrix Matrix(float a, float b, float c, float d, float dx, float dy) => new(a, c, dx, b, d, dy, 0, 0, 1);
        public static SKMatrix Join(this SKMatrix m, SKMatrix with, int order) => order == Prepend ? SKMatrix.Concat(m, with) : SKMatrix.Concat(with, m);
        public static SKMatrix Moved(this SKMatrix m, float x, float y, int order) => m.Join(SKMatrix.CreateTranslation(x, y), order);
        public static SKMatrix Scaled(this SKMatrix m, float x, float y, int order) => m.Join(SKMatrix.CreateScale(x, y), order);
        public static SKMatrix Turned(this SKMatrix m, float degrees, int order) => m.Join(Turn(degrees), order);
        /// <summary>With the sharp corners exact: the sine of 180 degrees is not quite 0 otherwise.</summary>
        public static SKMatrix Turn(float degrees)
        {
            var (s, c) = (degrees % 360) switch
            {
                0 => (0.0, 1.0), 90 or -270 => (1, 0), 180 or -180 => (0, -1), 270 or -90 => (-1, 0),
                var d => Math.SinCos(d * Math.PI / 180),
            };
            return Matrix((float)c, (float)s, (float)-s, (float)c, 0, 0);
        }
        public static SKMatrix Inverse(this SKMatrix m) => m.TryInvert(out var i) ? i : throw Wrong();
        public static bool CanInvert(this SKMatrix m) => m.TryInvert(out _) && Math.Abs((double)m.ScaleX * m.ScaleY - (double)m.SkewX * m.SkewY) > 1e-30;
        /// <summary>How much longer things get, on average.</summary>
        public static float Growth(this SKMatrix m) => (float)Math.Sqrt(Math.Abs((double)m.ScaleX * m.ScaleY - (double)m.SkewX * m.SkewY));
        public static bool IsUpright(this SKMatrix m) => m is { SkewX: 0, SkewY: 0 } or { ScaleX: 0, ScaleY: 0 };

        /// <summary>What System.Drawing throws for a wrong parameter.</summary>
        public static ArgumentException Wrong() => new("Parameter is not valid.");

        public static SKPoint[] Points(SKPointI* p, int count)
        {
            var to = new SKPoint[Math.Max(count, 0)];
            for (var i = 0; i < to.Length; i++) to[i] = p[i];
            return to;
        }
        public static SKPoint[] Points(SKPoint* p, int count) => new ReadOnlySpan<SKPoint>(p, Math.Max(count, 0)).ToArray();

        public static SKColor Mix(SKColor a, SKColor b, float t)
        {
            byte One(byte x, byte y) => (byte)Math.Clamp(x + (y - x) * t + .5f, 0, 255);
            return new(One(a.Red, b.Red), One(a.Green, b.Green), One(a.Blue, b.Blue), One(a.Alpha, b.Alpha));
        }
    }

    // The drawing adapter matches these methods by name.
    public static unsafe partial class Flat
    {
        private static nint New(object o) => Handles.Add(o);
        private static void Put(nint* to, object o) => *to = Handles.Add(o);
        private static T Of<T>(nint h) where T : class => Handles.Find<T>(h) ?? throw Maths.Wrong();
        private static T? If<T>(nint h) where T : class => h == 0 ? null : Of<T>(h);
        private static int Told(bool yes) => yes ? 1 : 0;

        private static void Copy(float* from, float* to, int count) => Buffer.MemoryCopy(from, to, 4L * count, 4L * count);
        private static void Fill<T>(T* to, IReadOnlyList<T> from, int count) where T : unmanaged
        {
            for (var i = 0; i < count && i < from.Count; i++) to[i] = from[i];
        }

        // Matrices.

        private static ref SKMatrix Mat(nint m) => ref Of<GpMatrix>(m).M;

        public static void GdipCreateMatrix(nint* m) => Put(m, new GpMatrix(SKMatrix.Identity));
        public static void GdipCreateMatrix2(float a, float b, float c, float d, float dx, float dy, nint* m) => Put(m, new GpMatrix(Maths.Matrix(a, b, c, d, dx, dy)));
        public static void GdipCreateMatrix3(RectF* r, SKPoint* p, nint* m) => Put(m, new GpMatrix(Between(*r, p[0], p[1], p[2])));
        public static void GdipCreateMatrix3I(RectI* r, SKPointI* p, nint* m) => Put(m, new GpMatrix(Between(*r, p[0], p[1], p[2])));
        /// <summary>Puts the upper left, upper right and lower left corner of a rectangle onto three points.</summary>
        internal static SKMatrix Between(RectF r, SKPoint a, SKPoint b, SKPoint c)
        {
            if (r.Width == 0 || r.Height == 0) throw Maths.Wrong();
            return Maths.Matrix((b.X - a.X) / r.Width, (b.Y - a.Y) / r.Width, (c.X - a.X) / r.Height, (c.Y - a.Y) / r.Height, a.X, a.Y).Moved(-r.X, -r.Y, Maths.Prepend);
        }
        public static void GdipCloneMatrix(nint m, nint* to) => Put(to, new GpMatrix(Mat(m)));
        public static void GdipDeleteMatrix(nint m) => Handles.Release(m);
        public static void GdipSetMatrixElements(nint m, float a, float b, float c, float d, float dx, float dy) => Mat(m) = Maths.Matrix(a, b, c, d, dx, dy);
        public static void GdipGetMatrixElements(nint m, float* to)
        {
            var x = Mat(m);
            (to[0], to[1], to[2], to[3], to[4], to[5]) = (x.ScaleX, x.SkewY, x.SkewX, x.ScaleY, x.TransX, x.TransY);
        }
        public static void GdipMultiplyMatrix(nint m, nint with, int order) => Mat(m) = Mat(m).Join(Mat(with), order);
        public static void GdipTranslateMatrix(nint m, float x, float y, int order) => Mat(m) = Mat(m).Moved(x, y, order);
        public static void GdipScaleMatrix(nint m, float x, float y, int order) => Mat(m) = Mat(m).Scaled(x, y, order);
        public static void GdipRotateMatrix(nint m, float angle, int order) => Mat(m) = Mat(m).Turned(angle, order);
        public static void GdipShearMatrix(nint m, float x, float y, int order) => Mat(m) = Mat(m).Join(Maths.Matrix(1, y, x, 1, 0, 0), order);
        public static void GdipInvertMatrix(nint m) => Mat(m) = Mat(m).CanInvert() ? Mat(m).Inverse() : throw Maths.Wrong();
        public static void GdipTransformMatrixPoints(nint m, SKPoint* p, int count) { for (var i = 0; i < count; i++) p[i] = Mat(m).MapPoint(p[i]); }
        public static void GdipTransformMatrixPointsI(nint m, SKPointI* p, int count) { for (var i = 0; i < count; i++) p[i] = SKPointI.Round(Mat(m).MapPoint(p[i])); }
        public static void GdipVectorTransformMatrixPoints(nint m, SKPoint* p, int count) { for (var i = 0; i < count; i++) p[i] = Mat(m).MapVector(p[i]); }
        public static void GdipVectorTransformMatrixPointsI(nint m, SKPointI* p, int count) { for (var i = 0; i < count; i++) p[i] = SKPointI.Round(Mat(m).MapVector(p[i])); }
        public static void GdipIsMatrixInvertible(nint m, int* yes) => *yes = Told(Mat(m).CanInvert());
        public static void GdipIsMatrixIdentity(nint m, int* yes) => *yes = Told(Mat(m).IsIdentity);
        public static void GdipIsMatrixEqual(nint m, nint other, int* yes) => *yes = Told(Mat(m) == Mat(other));

        public static int GdiplusStartup(nint* token, void* input, void* output) { *token = 1; return 0; }
    }
}

namespace Portable.Drawing
{
    using SkiaSharp;

    /// <summary>A path as GDI+ keeps it: points, and beside each what it is. Apps read both.</summary>
    internal sealed class GpPath
    {
        public const byte Start = 0, Line = 1, Curve = 3, Kind = 7, Marker = 0x20, Close = 0x80;
        private const float Tolerance = .25f;

        public readonly List<SKPoint> Points = [];
        public readonly List<byte> Types = [];
        /// <summary>0: every other one that overlaps is a hole, 1: the way round counts.</summary>
        public int FillMode;
        private bool _next = true;

        public GpPath(int fillMode = 0) => FillMode = fillMode;
        public GpPath(IEnumerable<SKPoint> points, IEnumerable<byte> types, int fillMode)
        {
            (Points, Types, FillMode, _next) = ([.. points], [.. types], fillMode, false);
            if (Types.Count > 0) Types[0] = (byte)(Types[0] & ~Kind);
        }
        public GpPath Clone() => new(Points, Types, FillMode) { _next = _next };

        private void Add(SKPoint p, byte type) { Points.Add(p); Types.Add(type); }
        private void To(SKPoint p)
        {
            if (_next || Points.Count == 0) { Add(p, Start); _next = false; }
            else if (Points[^1] != p) Add(p, Line);
        }

        public void Lines(ReadOnlySpan<SKPoint> p)
        {
            if (p.Length == 0) return;
            To(p[0]);
            foreach (var q in p[1..]) Add(q, Line);
        }
        /// <summary>The first point, then three for each curve.</summary>
        public void Curves(ReadOnlySpan<SKPoint> p)
        {
            if (p.Length == 0) return;
            To(p[0]);
            foreach (var q in p[1..]) Add(q, Curve);
        }
        public void Polygon(ReadOnlySpan<SKPoint> p)
        {
            if (p.Length < 3) throw Maths.Wrong();
            _next = true;
            Lines(p);
            // The way back to the first point is made by closing it.
            if (p.Length > 3 && p[^1] == p[0]) { Points.RemoveAt(Points.Count - 1); Types.RemoveAt(Types.Count - 1); }
            CloseFigure();
        }
        public void Rectangle(RectF r)
        {
            if (r.Width == 0 || r.Height == 0) return;
            Polygon([new(r.X, r.Y), new(r.X + r.Width, r.Y), new(r.X + r.Width, r.Y + r.Height), new(r.X, r.Y + r.Height)]);
        }
        public void Ellipse(RectF r)
        {
            _next = true;
            var p = ArcOf(r, 0, 360);
            p[^1] = p[0];
            Curves(p);
            CloseFigure();
        }
        public void Arc(RectF r, float start, float sweep) => Curves(ArcOf(r, start, sweep));
        public void Pie(RectF r, float start, float sweep)
        {
            _next = true;
            if (Math.Abs(sweep) < 360) To(new(r.X + r.Width / 2, r.Y + r.Height / 2));
            Curves(ArcOf(r, start, sweep));
            CloseFigure();
        }
        public void Spline(ReadOnlySpan<SKPoint> p, float tension, bool closed) => Spline(p, 0, closed ? p.Length : p.Length - 1, tension, closed);
        public void Spline(ReadOnlySpan<SKPoint> p, int from, int count, float tension, bool closed = false)
        {
            if (p.Length < (closed ? 3 : 2) || from < 0 || count < 1 || from + count > (closed ? p.Length : p.Length - 1)) throw Maths.Wrong();
            if (closed) _next = true;
            Curves(SplineOf(p, from, count, tension, closed));
            if (closed) CloseFigure();
        }

        /// <summary>Through all points; how they bend there comes from the two neighbours.</summary>
        private static SKPoint[] SplineOf(ReadOnlySpan<SKPoint> p, int from, int count, float tension, bool closed)
        {
            var n = p.Length;
            var to = new SKPoint[1 + 3 * count];
            SKPoint At(ReadOnlySpan<SKPoint> q, int i) => closed ? q[(i + n) % n] : q[Math.Clamp(i, 0, n - 1)];
            var c = tension / 3;
            to[0] = p[from];
            for (var k = 0; k < count; k++)
            {
                var i = from + k;
                var (a, b, d, e) = (At(p, i - 1), At(p, i), At(p, i + 1), At(p, i + 2));
                to[3 * k + 1] = new(b.X + c * (d.X - a.X), b.Y + c * (d.Y - a.Y));
                to[3 * k + 2] = new(d.X - c * (e.X - b.X), d.Y - c * (e.Y - b.Y));
                to[3 * k + 3] = d;
            }
            return to;
        }

        /// <summary>The angles are those that one sees from the middle, also where it is wider than high.</summary>
        private static SKPoint[] ArcOf(RectF r, float start, float sweep)
        {
            sweep = Math.Clamp(sweep, -360, 360);
            double rx = r.Width / 2, ry = r.Height / 2, cx = r.X + rx, cy = r.Y + ry;
            double Seen(double degrees)
            {
                var quarter = Math.Floor(degrees / 90 + .5) * 90;
                if (Math.Abs(degrees - quarter) < 1e-9 || rx == ry) return degrees * Math.PI / 180;
                var a = degrees * Math.PI / 180;
                var (s, c) = Math.SinCos(a);
                var b = Math.Atan2(rx * s, ry * c);
                return b + Math.Round((a - b) / (2 * Math.PI)) * 2 * Math.PI;
            }
            var pieces = Math.Max(1, (int)Math.Ceiling(Math.Abs(sweep) / 90 - 1e-6));
            var to = new SKPoint[1 + 3 * pieces];
            for (var i = 0; i < pieces; i++)
            {
                var (a, b) = (Seen(start + Math.Sign(sweep) * 90.0 * i), Seen(i == pieces - 1 ? (double)start + sweep : start + Math.Sign(sweep) * 90.0 * (i + 1)));
                var k = 4.0 / 3 * Math.Tan((b - a) / 4);
                var ((sa, ca), (sb, cb)) = (Math.SinCos(a), Math.SinCos(b));
                to[3 * i] = new((float)(cx + rx * ca), (float)(cy + ry * sa));
                to[3 * i + 1] = new((float)(cx + rx * (ca - k * sa)), (float)(cy + ry * (sa + k * ca)));
                to[3 * i + 2] = new((float)(cx + rx * (cb + k * sb)), (float)(cy + ry * (sb - k * cb)));
                to[3 * i + 3] = new((float)(cx + rx * cb), (float)(cy + ry * sb));
            }
            return to;
        }

        public void StartFigure() => _next = true;
        public void CloseFigure()
        {
            if (Types.Count > 0) Types[^1] |= Close;
            _next = true;
        }
        public void CloseAll()
        {
            for (var i = 1; i < Types.Count; i++) if ((Types[i] & Kind) == Start) Types[i - 1] |= Close;
            CloseFigure();
        }
        public void SetMarker() { if (Types.Count > 0) Types[^1] |= Marker; }
        public void ClearMarkers() { for (var i = 0; i < Types.Count; i++) Types[i] = (byte)(Types[i] & ~Marker); }
        public void Reset() { Points.Clear(); Types.Clear(); (_next, FillMode) = (true, 0); }

        public void Append(GpPath other, bool connect)
        {
            if (other.Points.Count == 0) return;
            var first = Points.Count;
            Points.AddRange(other.Points);
            Types.AddRange(other.Types);
            if (connect && first > 0 && !_next)
            {
                if (Points[first - 1] == Points[first]) { Points.RemoveAt(first); Types.RemoveAt(first); }
                else Types[first] = (byte)(Types[first] & ~Kind | Line);
            }
            _next = other._next || (Types[^1] & Close) != 0;
        }
        public void Append(SKPath path)
        {
            using var all = path.CreateRawIterator();
            var p = new SKPoint[4];
            for (SKPathVerb v; (v = all.Next(p)) != SKPathVerb.Done;)
                switch (v)
                {
                    case SKPathVerb.Move: _next = true; To(p[0]); break;
                    case SKPathVerb.Line: To(p[0]); Add(p[1], Line); break;
                    case SKPathVerb.Quad: Quad(p[0], p[1], p[2]); break;
                    case SKPathVerb.Conic:
                        var q = SKPath.ConvertConicToQuads(p[0], p[1], p[2], all.ConicWeight(), 2);
                        for (var i = 0; i + 2 < q.Length; i += 2) Quad(q[i], q[i + 1], q[i + 2]);
                        break;
                    case SKPathVerb.Cubic: Curves(p); break;
                    case SKPathVerb.Close: CloseFigure(); break;
                }
            // A place where nothing begins any more.
            while (Types.Count > 0 && Types[^1] == Start) { Types.RemoveAt(Types.Count - 1); Points.RemoveAt(Points.Count - 1); }
        }
        private void Quad(SKPoint a, SKPoint b, SKPoint c) => Curves([a, new((a.X + 2 * b.X) / 3, (a.Y + 2 * b.Y) / 3), new((c.X + 2 * b.X) / 3, (c.Y + 2 * b.Y) / 3), c]);

        public void Transform(SKMatrix m) { for (var i = 0; i < Points.Count; i++) Points[i] = m.MapPoint(Points[i]); }

        public SKPath ToSkia()
        {
            var to = new SKPath { FillType = FillMode == 0 ? SKPathFillType.EvenOdd : SKPathFillType.Winding };
            for (var i = 0; i < Points.Count; i++)
            {
                var kind = Types[i] & Kind;
                if (kind == Start) to.MoveTo(Points[i]);
                else if (kind == Curve && i + 2 < Points.Count) { to.CubicTo(Points[i], Points[i + 1], Points[i + 2]); i += 2; }
                else to.LineTo(Points[i]);
                if ((Types[i] & Close) != 0) to.Close();
            }
            return to;
        }
        public static GpPath Of(SKPath path)
        {
            var p = new GpPath(path.FillType is SKPathFillType.EvenOdd or SKPathFillType.InverseEvenOdd ? 0 : 1);
            p.Append(path);
            return p;
        }

        /// <summary>With short lines for the curves.</summary>
        public void Flatten(SKMatrix? by, float tolerance)
        {
            if (by is { } m) Transform(m);
            if (!Types.Exists(t => (t & Kind) == Curve)) return;
            if (tolerance <= 0) tolerance = Tolerance;
            var (points, types) = (Points.ToArray(), Types.ToArray());
            Points.Clear();
            Types.Clear();
            for (var i = 0; i < points.Length; i++)
            {
                if ((types[i] & Kind) != Curve || i == 0 || i + 2 >= points.Length) { Add(points[i], types[i]); continue; }
                Split(points[i - 1], points[i], points[i + 1], points[i + 2], tolerance, 0);
                Types[^1] = (byte)(Types[^1] | types[i + 2] & ~Kind);
                i += 2;
            }
        }
        private void Split(SKPoint a, SKPoint b, SKPoint c, SKPoint d, float tolerance, int depth)
        {
            static SKPoint Mid(SKPoint p, SKPoint q) => new((p.X + q.X) / 2, (p.Y + q.Y) / 2);
            // How far the two that pull are from where they would lie on a straight line.
            var off = Math.Max(Math.Abs(a.X - 2 * b.X + c.X) + Math.Abs(a.Y - 2 * b.Y + c.Y), Math.Abs(b.X - 2 * c.X + d.X) + Math.Abs(b.Y - 2 * c.Y + d.Y));
            if (depth >= 10 || off * .75f <= tolerance) { Add(d, Line); return; }
            var (ab, bc, cd) = (Mid(a, b), Mid(b, c), Mid(c, d));
            var (abc, bcd) = (Mid(ab, bc), Mid(bc, cd));
            var mid = Mid(abc, bcd);
            Split(a, ab, abc, mid, tolerance, depth + 1);
            Split(mid, bcd, cd, d, tolerance, depth + 1);
        }

        /// <summary>Puts what lies in a rectangle between four points, or three for a parallelogram.</summary>
        public void Warp(SKMatrix? by, ReadOnlySpan<SKPoint> to, RectF from, int mode, float tolerance)
        {
            Flatten(by, tolerance);
            if (from.Width == 0 || from.Height == 0) throw Maths.Wrong();
            var (a, b, c) = (to[0], to[1], to[2]);
            var d = to.Length > 3 ? to[3] : new SKPoint(b.X + c.X - a.X, b.Y + c.Y - a.Y);
            // As one would see it: the sides of the four corners run to one point each.
            double dx1 = b.X - d.X, dx2 = c.X - d.X, dx3 = a.X - b.X + d.X - c.X, dy1 = b.Y - d.Y, dy2 = c.Y - d.Y, dy3 = a.Y - b.Y + d.Y - c.Y, det = dx1 * dy2 - dx2 * dy1;
            var (g, h) = mode != 0 || det == 0 ? (0.0, 0.0) : ((dx3 * dy2 - dx2 * dy3) / det, (dx1 * dy3 - dx3 * dy1) / det);
            for (var i = 0; i < Points.Count; i++)
            {
                double u = (Points[i].X - from.X) / from.Width, v = (Points[i].Y - from.Y) / from.Height;
                if (mode != 0) Points[i] = new((float)((1 - v) * ((1 - u) * a.X + u * b.X) + v * ((1 - u) * c.X + u * d.X)), (float)((1 - v) * ((1 - u) * a.Y + u * b.Y) + v * ((1 - u) * c.Y + u * d.Y)));
                else
                {
                    var w = g * u + h * v + 1;
                    Points[i] = new((float)(((b.X - a.X + g * b.X) * u + (c.X - a.X + h * c.X) * v + a.X) / w), (float)(((b.Y - a.Y + g * b.Y) * u + (c.Y - a.Y + h * c.Y) * v + a.Y) / w));
                }
            }
        }

        public void Replace(SKPath with)
        {
            Points.Clear();
            Types.Clear();
            _next = true;
            FillMode = with.FillType == SKPathFillType.EvenOdd ? 0 : 1;
            Append(with);
        }

        public void Reverse()
        {
            var (points, types) = (new List<SKPoint>(), new List<byte>());
            for (var end = Points.Count; end > 0;)
            {
                var start = end - 1;
                while (start > 0 && (Types[start] & Kind) != Start) start--;
                for (var i = end - 1; i >= start; i--)
                {
                    points.Add(Points[i]);
                    // The kind belongs to the way that leads to the point, and that is now the one that led away from it.
                    types.Add(i == end - 1 ? Start : (byte)(Types[i + 1] & Kind));
                }
                if ((Types[end - 1] & Close) != 0) types[^1] |= Close;
                end = start;
            }
            Points.Clear();
            Types.Clear();
            Points.AddRange(points);
            Types.AddRange(types);
        }

        public RectF Bounds
        {
            get
            {
                if (Points.Count == 0) return default;
                using var p = ToSkia();
                return p.GetTightBounds(out var r) ? r : p.Bounds;
            }
        }

        /// <summary>Where the pieces begin and end, both with their points.</summary>
        public IEnumerable<(int From, int To, bool IsClosed)> Figures()
        {
            for (var i = 0; i < Points.Count;)
            {
                var from = i++;
                while (i < Points.Count && (Types[i] & Kind) != Start) i++;
                yield return (from, i - 1, (Types[i - 1] & Close) != 0);
            }
        }
    }

    /// <summary>Goes through the pieces of a path.</summary>
    internal sealed class GpPathIterator(GpPath? path)
    {
        public readonly GpPath Path = path?.Clone() ?? new();
        private int _figure, _marker, _kind, _to = -1;

        public void Rewind() => (_figure, _marker, _kind, _to) = (0, 0, 0, -1);

        public (int Count, int From, int To, bool IsClosed) NextFigure()
        {
            var f = Path.Figures().Skip(_figure).Take(1).ToList();
            if (f.Count == 0) return default;
            _figure++;
            (_kind, _to) = (f[0].From, f[0].To);
            return (_to - _kind + 1, _kind, _to, f[0].IsClosed);
        }
        public (int Count, int From, int To) NextMarker()
        {
            if (_marker >= Path.Points.Count) return default;
            var from = _marker;
            var to = from;
            while (to < Path.Points.Count - 1 && (Path.Types[to] & GpPath.Marker) == 0) to++;
            _marker = to + 1;
            return (to - from + 1, from, to);
        }
        /// <summary>The next points of one kind within the figure that was asked for last.</summary>
        public (int Count, byte Kind, int From, int To) NextKind()
        {
            if (_to < 0 || _kind >= _to) return default;
            var from = _kind;
            var kind = (byte)(Path.Types[from + 1] & GpPath.Kind);
            var to = from + 1;
            while (to < _to && (Path.Types[to + 1] & GpPath.Kind) == kind) to++;
            _kind = to;
            return (to - from + 1, kind, from, to);
        }
    }

    public static unsafe partial class Flat
    {
        private static GpPath Path(nint p) => Of<GpPath>(p);
        private static GpPathIterator Iter(nint p) => Of<GpPathIterator>(p);

        public static void GdipCreatePath(int mode, nint* to) => Put(to, new GpPath(mode));
        public static void GdipCreatePath2(SKPoint* p, byte* types, int count, int mode, nint* to) => Put(to, new GpPath(Maths.Points(p, count), new ReadOnlySpan<byte>(types, count).ToArray(), mode));
        public static void GdipCreatePath2I(SKPointI* p, byte* types, int count, int mode, nint* to) => Put(to, new GpPath(Maths.Points(p, count), new ReadOnlySpan<byte>(types, count).ToArray(), mode));
        public static void GdipClonePath(nint p, nint* to) => Put(to, Path(p).Clone());
        public static void GdipDeletePath(nint p) => Handles.Release(p);
        public static void GdipResetPath(nint p) => Path(p).Reset();
        public static void GdipGetPointCount(nint p, int* to) => *to = Path(p).Points.Count;
        public static void GdipGetPathTypes(nint p, byte* to, int count) => Fill(to, Path(p).Types, count);
        public static void GdipGetPathPoints(nint p, SKPoint* to, int count) => Fill(to, Path(p).Points, count);
        public static void GdipGetPathData(nint p, PathData* to) { Fill(to->Points, Path(p).Points, to->Count); Fill(to->Types, Path(p).Types, to->Count); }
        public struct PathData { internal int Count; internal SKPoint* Points; internal byte* Types; }
        public static void GdipGetPathFillMode(nint p, int* to) => *to = Path(p).FillMode;
        public static void GdipSetPathFillMode(nint p, int to) => Path(p).FillMode = to;
        public static void GdipStartPathFigure(nint p) => Path(p).StartFigure();
        public static void GdipClosePathFigure(nint p) => Path(p).CloseFigure();
        public static void GdipClosePathFigures(nint p) => Path(p).CloseAll();
        public static void GdipSetPathMarker(nint p) => Path(p).SetMarker();
        public static void GdipClearPathMarkers(nint p) => Path(p).ClearMarkers();
        public static void GdipReversePath(nint p) => Path(p).Reverse();
        public static void GdipGetPathLastPoint(nint p, SKPoint* to) => *to = Path(p).Points is { Count: > 0 } all ? all[^1] : throw Maths.Wrong();

        public static void GdipAddPathLine(nint p, float x1, float y1, float x2, float y2) => Path(p).Lines([new(x1, y1), new(x2, y2)]);
        public static void GdipAddPathLine2(nint p, SKPoint* q, int count) => Path(p).Lines(Maths.Points(q, count));
        public static void GdipAddPathLine2I(nint p, SKPointI* q, int count) => Path(p).Lines(Maths.Points(q, count));
        public static void GdipAddPathArc(nint p, float x, float y, float w, float h, float start, float sweep) => Path(p).Arc(new(x, y, w, h), start, sweep);
        public static void GdipAddPathBezier(nint p, float x1, float y1, float x2, float y2, float x3, float y3, float x4, float y4) => Path(p).Curves([new(x1, y1), new(x2, y2), new(x3, y3), new(x4, y4)]);
        private static int Triples(int count) => count % 3 == 1 ? count : throw Maths.Wrong();
        public static void GdipAddPathBeziers(nint p, SKPoint* q, int count) => Path(p).Curves(Maths.Points(q, Triples(count)));
        public static void GdipAddPathBeziersI(nint p, SKPointI* q, int count) => Path(p).Curves(Maths.Points(q, Triples(count)));
        public static void GdipAddPathCurve2(nint p, SKPoint* q, int count, float tension) => Path(p).Spline(Maths.Points(q, count), tension, false);
        public static void GdipAddPathCurve2I(nint p, SKPointI* q, int count, float tension) => Path(p).Spline(Maths.Points(q, count), tension, false);
        public static void GdipAddPathCurve3(nint p, SKPoint* q, int count, int from, int pieces, float tension) => Path(p).Spline(Maths.Points(q, count), from, pieces, tension);
        public static void GdipAddPathCurve3I(nint p, SKPointI* q, int count, int from, int pieces, float tension) => Path(p).Spline(Maths.Points(q, count), from, pieces, tension);
        public static void GdipAddPathClosedCurve2(nint p, SKPoint* q, int count, float tension) => Path(p).Spline(Maths.Points(q, count), tension, true);
        public static void GdipAddPathClosedCurve2I(nint p, SKPointI* q, int count, float tension) => Path(p).Spline(Maths.Points(q, count), tension, true);
        public static void GdipAddPathRectangle(nint p, float x, float y, float w, float h) => Path(p).Rectangle(new(x, y, w, h));
        public static void GdipAddPathRectangles(nint p, RectF* r, int count) { for (var i = 0; i < count; i++) Path(p).Rectangle(r[i]); }
        public static void GdipAddPathRectanglesI(nint p, RectI* r, int count) { for (var i = 0; i < count; i++) Path(p).Rectangle(r[i]); }
        public static void GdipAddPathEllipse(nint p, float x, float y, float w, float h) => Path(p).Ellipse(new(x, y, w, h));
        public static void GdipAddPathPie(nint p, float x, float y, float w, float h, float start, float sweep) => Path(p).Pie(new(x, y, w, h), start, sweep);
        public static void GdipAddPathPolygon(nint p, SKPoint* q, int count) => Path(p).Polygon(Maths.Points(q, count));
        public static void GdipAddPathPolygonI(nint p, SKPointI* q, int count) => Path(p).Polygon(Maths.Points(q, count));
        public static void GdipAddPathPath(nint p, nint other, int connect) => Path(p).Append(Path(other), connect != 0);

        public static void GdipTransformPath(nint p, nint m) { if (m != 0) Path(p).Transform(Mat(m)); }
        public static void GdipFlattenPath(nint p, nint m, float flatness) => Path(p).Flatten(m == 0 ? null : Mat(m), flatness);
        public static void GdipWarpPath(nint p, nint m, SKPoint* q, int count, float x, float y, float w, float h, int mode, float flatness) =>
            Path(p).Warp(m == 0 ? null : Mat(m), Maths.Points(q, count is 3 or 4 ? count : throw Maths.Wrong()), new(x, y, w, h), mode, flatness);
        public static void GdipWidenPath(nint p, nint pen, nint m, float flatness)
        {
            var path = Path(p);
            if (m != 0) path.Transform(Mat(m));
            using var from = path.ToSkia();
            using var wide = Pen(pen).Outline(from, 1);
            path.Replace(wide);
            path.Flatten(null, flatness);
        }
        public static void GdipGetPathWorldBounds(nint p, RectF* to, nint m, nint pen)
        {
            var path = Path(p).Clone();
            if (m != 0) path.Transform(Mat(m));
            if (pen == 0 || path.Points.Count == 0) { *to = path.Bounds; return; }
            using var from = path.ToSkia();
            using var wide = Pen(pen).Outline(from, 1);
            *to = wide.TightBounds;
        }
        public static void GdipIsVisiblePathPoint(nint p, float x, float y, nint g, int* yes) { using var s = Path(p).ToSkia(); *yes = Told(s.Contains(x, y)); }
        public static void GdipIsOutlineVisiblePathPoint(nint p, float x, float y, nint pen, nint g, int* yes)
        {
            using var s = Path(p).ToSkia();
            using var wide = Pen(pen).Outline(s, 1);
            *yes = Told(wide.Contains(x, y));
        }

        public static void GdipCreatePathIter(nint* to, nint p) => Put(to, new GpPathIterator(If<GpPath>(p)));
        public static void GdipDeletePathIter(nint i) => Handles.Release(i);
        public static void GdipPathIterRewind(nint i) => Iter(i).Rewind();
        public static void GdipPathIterGetCount(nint i, int* to) => *to = Iter(i).Path.Points.Count;
        public static void GdipPathIterGetSubpathCount(nint i, int* to) => *to = Iter(i).Path.Figures().Count();
        public static void GdipPathIterHasCurve(nint i, int* yes) => *yes = Told(Iter(i).Path.Types.Exists(t => (t & GpPath.Kind) == GpPath.Curve));
        public static void GdipPathIterIsValid(nint i, int* yes) => *yes = 1;
        public static void GdipPathIterNextSubpath(nint i, int* count, int* from, int* to, int* closed) { (*count, *from, *to, var c) = Iter(i).NextFigure(); *closed = Told(c); }
        public static void GdipPathIterNextSubpathPath(nint i, int* count, nint path, int* closed) { (*count, var from, var to, var c) = Iter(i).NextFigure(); *closed = Told(c); Give(Iter(i), path, *count, from, to); }
        public static void GdipPathIterNextMarker(nint i, int* count, int* from, int* to) => (*count, *from, *to) = Iter(i).NextMarker();
        public static void GdipPathIterNextMarkerPath(nint i, int* count, nint path) { (*count, var from, var to) = Iter(i).NextMarker(); Give(Iter(i), path, *count, from, to); }
        public static void GdipPathIterNextPathType(nint i, int* count, byte* kind, int* from, int* to) => (*count, *kind, *from, *to) = Iter(i).NextKind();
        private static void Give(GpPathIterator i, nint path, int count, int from, int to)
        {
            if (path == 0) return;
            var p = Path(path);
            p.Reset();
            if (count > 0) p.Append(new GpPath(i.Path.Points[from..(to + 1)], i.Path.Types[from..(to + 1)], i.Path.FillMode), false);
        }
        public static void GdipPathIterEnumerate(nint i, int* done, SKPoint* points, byte* types, int count)
        {
            var p = Iter(i).Path;
            Fill(points, p.Points, count);
            Fill(types, p.Types, count);
            *done = Math.Min(count, p.Points.Count);
        }
        public static void GdipPathIterCopyData(nint i, int* done, SKPoint* points, byte* types, int from, int to)
        {
            var p = Iter(i).Path;
            *done = 0;
            if (from < 0 || to >= p.Points.Count || to < from) return;
            Fill(points, p.Points[from..(to + 1)], to - from + 1);
            Fill(types, p.Types[from..(to + 1)], to - from + 1);
            *done = to - from + 1;
        }
    }
}

namespace Portable.Drawing
{
    using SkiaSharp;

    /// <summary>The end of a line as an app makes it: a shape to fill or to draw, in widths of the line; up is the way the line goes.</summary>
    internal class GpCap
    {
        public GpPath? Filled, Drawn;
        public int Base;
        public float Inset, Scale = 1;
        public int StrokeStart, StrokeEnd, StrokeJoin;
        public virtual GpCap Clone() => (GpCap)MemberwiseClone();

        /// <summary>How far before its end the line stops.</summary>
        public virtual float Short => Inset;

        public virtual SKPath Shape()
        {
            var to = new SKPath { FillType = SKPathFillType.Winding };
            if (Filled != null) { using var f = Filled.ToSkia(); to.AddPath(f); }
            if (Drawn != null)
            {
                using var d = Drawn.ToSkia();
                using var paint = new SKPaint { IsStroke = true, StrokeWidth = 1, StrokeCap = GpPen.CapOf(StrokeEnd), StrokeJoin = GpPen.JoinOf(StrokeJoin) };
                using var wide = new SKPath();
                paint.GetFillPath(d, wide);
                to.AddPath(wide);
            }
            return to;
        }
    }

    internal sealed class GpArrow : GpCap
    {
        public float Height, Width, Middle;
        public bool IsFilled;

        public override float Short => IsFilled ? Math.Max(0, Height - Middle) : 0;
        public override SKPath Shape()
        {
            var to = new SKPath { FillType = SKPathFillType.Winding };
            to.MoveTo(-Width / 2, -Height);
            to.LineTo(0, 0);
            to.LineTo(Width / 2, -Height);
            if (IsFilled) { to.LineTo(0, -Height + Middle); to.Close(); return to; }
            using var paint = new SKPaint { IsStroke = true, StrokeWidth = 1, StrokeJoin = GpPen.JoinOf(StrokeJoin) };
            var wide = new SKPath();
            paint.GetFillPath(to, wide);
            to.Dispose();
            return wide;
        }
    }

    internal sealed class GpPen
    {
        public GpBrush Brush;
        public float Width;
        public int Unit, Alignment, StartCap, EndCap, DashCap, Join, DashStyle;
        public float Miter = 10, DashOffset;
        public float[] Dash = [], Compound = [];
        public GpCap? OwnStart, OwnEnd;
        public SKMatrix Transform = SKMatrix.Identity;

        private const int Custom = 0xFF;

        public GpPen(GpBrush brush, float width, int unit) => (Brush, Width, Unit) = (brush, width, unit);
        public GpPen Clone()
        {
            var p = (GpPen)MemberwiseClone();
            (p.Brush, p.OwnStart, p.OwnEnd) = (Brush.Clone(), OwnStart?.Clone(), OwnEnd?.Clone());
            return p;
        }

        public static SKStrokeCap CapOf(int cap) => cap switch { 1 => SKStrokeCap.Square, 2 => SKStrokeCap.Round, _ => SKStrokeCap.Butt };
        public static SKStrokeJoin JoinOf(int join) => join switch { 1 => SKStrokeJoin.Bevel, 2 => SKStrokeJoin.Round, _ => SKStrokeJoin.Miter };

        public float[] Pattern => DashStyle switch { 0 => [], 1 => [3, 1], 2 => [1, 1], 3 => [3, 1, 1, 1], 4 => [3, 1, 1, 1, 1, 1], _ => Dash };

        public SKPathEffect? Dashes(float width)
        {
            var p = Pattern;
            if (p.Length == 0) return null;
            if (p.Length % 2 != 0) p = [.. p, .. p];
            return SKPathEffect.CreateDash([.. p.Select(d => Math.Max(d * width, 1e-3f))], DashOffset * width);
        }

        private bool HasEnds => StartCap != 0 || EndCap != 0;

        /// <summary>What the pen covers when it goes along a path.</summary>
        /// <param name="detail">How much larger it is going to be drawn: round things need more pieces then.</param>
        /// <param name="width">Not what the pen says: in the units of the path, and at least a point wide.</param>
        public SKPath Outline(SKPath path, float detail, float? width = null)
        {
            var w = width ?? Math.Max(Width, 1e-3f);
            var nib = Transform;
            (nib.TransX, nib.TransY) = (0, 0);
            if (!nib.IsIdentity && nib.CanInvert())
            {
                // The pen is drawn out or turned, and not the way it goes.
                using var other = new SKPath();
                path.Transform(nib.Inverse(), other);
                var plain = new GpPen(Brush, Width, Unit) { Alignment = Alignment, StartCap = StartCap, EndCap = EndCap, DashCap = DashCap, Join = Join, DashStyle = DashStyle, Miter = Miter, DashOffset = DashOffset, Dash = Dash, Compound = Compound, OwnStart = OwnStart, OwnEnd = OwnEnd };
                using var made = plain.Outline(other, detail * nib.Growth(), w);
                var back = new SKPath();
                made.Transform(nib, back);
                return back;
            }
            if (Alignment == 1 && IsClosed(path))
            {
                // Inside: twice as wide, and cut off at the edge.
                using var wide = Stroke(path, 2 * w, detail);
                return wide.Op(path, SKPathOp.Intersect) ?? new SKPath(wide);
            }
            if (!HasEnds) return Lines(path, w, detail);

            var to = new SKPath { FillType = SKPathFillType.Winding };
            using var rest = new SKPath();
            using var pieces = new SKPathMeasure(path, false, detail);
            do
            {
                var length = pieces.Length;
                if (length <= 0) continue;
                if (pieces.IsClosed) { pieces.GetSegment(0, length, rest, true); rest.Close(); continue; }
                var (a, b) = (End(to, pieces, StartCap, OwnStart, w, true), End(to, pieces, EndCap, OwnEnd, w, false));
                if (a + b < length) pieces.GetSegment(a, length - b, rest, true);
            } while (pieces.NextContour());
            using var body = Lines(rest, w, detail);
            to.AddPath(body);
            return to;
        }
        private static bool IsClosed(SKPath p) { using var m = new SKPathMeasure(p); return m.IsClosed; }

        /// <summary>Puts an end on a piece, and tells how much shorter that has to become.</summary>
        private static float End(SKPath to, SKPathMeasure piece, int cap, GpCap? own, float w, bool isStart)
        {
            if (cap == 0 || !piece.GetPositionAndTangent(isStart ? 0 : piece.Length, out var p, out var t)) return 0;
            if (isStart) t = new(-t.X, -t.Y);
            // Up in the shape is the way out of the line.
            var scale = cap == Custom ? w * (own?.Scale ?? 1) : w;
            var place = Maths.Matrix(t.Y * scale, -t.X * scale, t.X * scale, t.Y * scale, p.X, p.Y);
            using var s = new SKPath { FillType = SKPathFillType.Winding };
            var shorter = 0f;
            switch (cap)
            {
                case 1: s.AddRect(new(-.5f, -.01f, .5f, .5f)); break;
                case 2: s.AddCircle(0, 0, .5f); break;
                case 3: s.AddPoly([new(-.5f, 0), new(0, .5f), new(.5f, 0)]); break;
                case 0x11: s.AddRect(new(-.7071f, -.7071f, .7071f, .7071f)); break;
                case 0x12: s.AddCircle(0, 0, 1); break;
                case 0x13: s.AddPoly([new(0, -1), new(1, 0), new(0, 1), new(-1, 0)]); break;
                case 0x14: s.AddPoly([new(-1, -1.732f), new(0, 0), new(1, -1.732f)]); shorter = 1 * w; break;
                case Custom when own != null:
                    using (var shape = own.Shape()) s.AddPath(shape);
                    shorter = own.Short * scale;
                    break;
            }
            s.Transform(place);
            to.AddPath(s);
            return shorter;
        }

        private SKPath Lines(SKPath path, float w, float detail)
        {
            if (Compound.Length < 2) return Stroke(path, w, detail);
            // Several lines beside each other, the same on both sides: each pair is a wide one without its middle.
            var to = new SKPath();
            for (var i = 0; i + 1 < Compound.Length; i += 2)
            {
                var (a, b) = (Compound[i], Compound[i + 1]);
                if (a >= .5f) break;
                using var outer = Stroke(path, w * (1 - 2 * a), detail);
                using var inner = b < .5f ? Stroke(path, w * (1 - 2 * b), detail) : null;
                using var ring = inner == null ? new SKPath(outer) : outer.Op(inner, SKPathOp.Difference);
                if (ring != null) to.AddPath(ring);
            }
            return to;
        }
        private SKPath Stroke(SKPath path, float w, float detail)
        {
            using var effect = Dashes(w);
            using var paint = new SKPaint { IsStroke = true, StrokeWidth = w, StrokeJoin = JoinOf(Join), StrokeMiter = Math.Max(Miter, 1), StrokeCap = effect == null ? SKStrokeCap.Butt : CapOf(DashCap), PathEffect = effect };
            var to = new SKPath();
            paint.GetFillPath(path, to, Math.Max(detail, .01f));
            return to;
        }
    }

    public static unsafe partial class Flat
    {
        private static GpPen Pen(nint p) => Of<GpPen>(p);
        private static GpCap Cap(nint c) => Of<GpCap>(c);
        private static GpArrow Arrow(nint c) => Of<GpArrow>(c);

        public static void GdipCreatePen1(uint color, float width, int unit, nint* to) => Put(to, new GpPen(new SolidBrush(color), width, unit));
        public static void GdipCreatePen2(nint brush, float width, int unit, nint* to) => Put(to, new GpPen(Brush(brush).Clone(), width, unit));
        public static void GdipClonePen(nint p, nint* to) => Put(to, Pen(p).Clone());
        public static void GdipDeletePen(nint p) => Handles.Release(p);
        public static void GdipGetPenWidth(nint p, float* to) => *to = Pen(p).Width;
        public static void GdipSetPenWidth(nint p, float to) => Pen(p).Width = to;
        public static void GdipGetPenMode(nint p, int* to) => *to = Pen(p).Alignment;
        public static void GdipSetPenMode(nint p, int to) => Pen(p).Alignment = to;
        public static void GdipGetPenColor(nint p, uint* to) => *to = Pen(p).Brush is SolidBrush b ? b.Color : throw Maths.Wrong();
        public static void GdipSetPenColor(nint p, uint to) => Pen(p).Brush = new SolidBrush(to);
        public static void GdipGetPenBrushFill(nint p, nint* to) => Put(to, Pen(p).Brush.Clone());
        public static void GdipSetPenBrushFill(nint p, nint to) => Pen(p).Brush = Brush(to).Clone();
        public static void GdipGetPenFillType(nint p, int* to) => *to = Pen(p).Brush switch { SolidBrush => 0, HatchBrush => 1, TextureBrush => 2, PathBrush => 3, _ => 4 };
        public static void GdipGetPenMiterLimit(nint p, float* to) => *to = Pen(p).Miter;
        public static void GdipSetPenMiterLimit(nint p, float to) => Pen(p).Miter = Math.Max(to, 1);
        public static void GdipGetPenLineJoin(nint p, int* to) => *to = Pen(p).Join;
        public static void GdipSetPenLineJoin(nint p, int to) => Pen(p).Join = to;
        public static void GdipGetPenStartCap(nint p, int* to) => *to = Pen(p).StartCap;
        public static void GdipSetPenStartCap(nint p, int to) => Pen(p).StartCap = to;
        public static void GdipGetPenEndCap(nint p, int* to) => *to = Pen(p).EndCap;
        public static void GdipSetPenEndCap(nint p, int to) => Pen(p).EndCap = to;
        public static void GdipSetPenLineCap197819(nint p, int start, int end, int dash) => (Pen(p).StartCap, Pen(p).EndCap, Pen(p).DashCap) = (start, end, dash);
        public static void GdipGetPenCustomStartCap(nint p, nint* to) => Put(to, Pen(p).OwnStart?.Clone() ?? throw Maths.Wrong());
        public static void GdipSetPenCustomStartCap(nint p, nint to) => (Pen(p).OwnStart, Pen(p).StartCap) = (If<GpCap>(to)?.Clone(), to == 0 ? 0 : 0xFF);
        public static void GdipGetPenCustomEndCap(nint p, nint* to) => Put(to, Pen(p).OwnEnd?.Clone() ?? throw Maths.Wrong());
        public static void GdipSetPenCustomEndCap(nint p, nint to) => (Pen(p).OwnEnd, Pen(p).EndCap) = (If<GpCap>(to)?.Clone(), to == 0 ? 0 : 0xFF);
        public static void GdipGetPenDashStyle(nint p, int* to) => *to = Pen(p).DashStyle;
        public static void GdipSetPenDashStyle(nint p, int to) => Pen(p).DashStyle = to;
        public static void GdipGetPenDashCap197819(nint p, int* to) => *to = Pen(p).DashCap;
        public static void GdipSetPenDashCap197819(nint p, int to) => Pen(p).DashCap = to;
        public static void GdipGetPenDashOffset(nint p, float* to) => *to = Pen(p).DashOffset;
        public static void GdipSetPenDashOffset(nint p, float to) => Pen(p).DashOffset = to;
        public static void GdipGetPenDashCount(nint p, int* to) => *to = Pen(p).Pattern.Length;
        public static void GdipGetPenDashArray(nint p, float* to, int count) => Fill(to, Pen(p).Pattern, count);
        public static void GdipSetPenDashArray(nint p, float* from, int count) =>
            (Pen(p).Dash, Pen(p).DashStyle) = (Floats(from, count) is { Length: > 0 } d && Array.TrueForAll(d, x => x > 0) ? d : throw Maths.Wrong(), 5);
        public static void GdipGetPenCompoundCount(nint p, int* to) => *to = Pen(p).Compound.Length;
        public static void GdipGetPenCompoundArray(nint p, float* to, int count) => Fill(to, Pen(p).Compound, count);
        public static void GdipSetPenCompoundArray(nint p, float* from, int count) => Pen(p).Compound = count > 0 && count % 2 == 0 ? Floats(from, count) : throw Maths.Wrong();
        public static void GdipGetPenTransform(nint p, nint m) => Mat(m) = Pen(p).Transform;
        public static void GdipSetPenTransform(nint p, nint m) => Pen(p).Transform = Mat(m);
        public static void GdipResetPenTransform(nint p) => Pen(p).Transform = SKMatrix.Identity;
        public static void GdipMultiplyPenTransform(nint p, nint m, int order) => Pen(p).Transform = Pen(p).Transform.Join(Mat(m), order);
        public static void GdipTranslatePenTransform(nint p, float x, float y, int order) => Pen(p).Transform = Pen(p).Transform.Moved(x, y, order);
        public static void GdipScalePenTransform(nint p, float x, float y, int order) => Pen(p).Transform = Pen(p).Transform.Scaled(x, y, order);
        public static void GdipRotatePenTransform(nint p, float angle, int order) => Pen(p).Transform = Pen(p).Transform.Turned(angle, order);

        public static void GdipCreateCustomLineCap(nint filled, nint drawn, int cap, float inset, nint* to) =>
            Put(to, new GpCap { Filled = If<GpPath>(filled)?.Clone(), Drawn = If<GpPath>(drawn)?.Clone(), Base = cap, Inset = inset });
        public static void GdipCloneCustomLineCap(nint c, nint* to) => Put(to, Cap(c).Clone());
        public static void GdipDeleteCustomLineCap(nint c) => Handles.Release(c);
        public static void GdipGetCustomLineCapType(nint c, int* to) => *to = Told(Cap(c) is GpArrow);
        public static void GdipGetCustomLineCapBaseCap(nint c, int* to) => *to = Cap(c).Base;
        public static void GdipSetCustomLineCapBaseCap(nint c, int to) => Cap(c).Base = to;
        public static void GdipGetCustomLineCapBaseInset(nint c, float* to) => *to = Cap(c).Inset;
        public static void GdipSetCustomLineCapBaseInset(nint c, float to) => Cap(c).Inset = to;
        public static void GdipGetCustomLineCapWidthScale(nint c, float* to) => *to = Cap(c).Scale;
        public static void GdipSetCustomLineCapWidthScale(nint c, float to) => Cap(c).Scale = to;
        public static void GdipGetCustomLineCapStrokeJoin(nint c, int* to) => *to = Cap(c).StrokeJoin;
        public static void GdipSetCustomLineCapStrokeJoin(nint c, int to) => Cap(c).StrokeJoin = to;
        public static void GdipGetCustomLineCapStrokeCaps(nint c, int* start, int* end) => (*start, *end) = (Cap(c).StrokeStart, Cap(c).StrokeEnd);
        public static void GdipSetCustomLineCapStrokeCaps(nint c, int start, int end) => (Cap(c).StrokeStart, Cap(c).StrokeEnd) = (start, end);
        public static void GdipCreateAdjustableArrowCap(float height, float width, int filled, nint* to) => Put(to, new GpArrow { Height = height, Width = width, IsFilled = filled != 0, Base = 3 });
        public static void GdipGetAdjustableArrowCapHeight(nint c, float* to) => *to = Arrow(c).Height;
        public static void GdipSetAdjustableArrowCapHeight(nint c, float to) => Arrow(c).Height = to;
        public static void GdipGetAdjustableArrowCapWidth(nint c, float* to) => *to = Arrow(c).Width;
        public static void GdipSetAdjustableArrowCapWidth(nint c, float to) => Arrow(c).Width = to;
        public static void GdipGetAdjustableArrowCapMiddleInset(nint c, float* to) => *to = Arrow(c).Middle;
        public static void GdipSetAdjustableArrowCapMiddleInset(nint c, float to) => Arrow(c).Middle = to;
        public static void GdipGetAdjustableArrowCapFillState(nint c, int* to) => *to = Told(Arrow(c).IsFilled);
        public static void GdipSetAdjustableArrowCapFillState(nint c, int to) => Arrow(c).IsFilled = to != 0;
    }
}

namespace Portable.Drawing
{
    using System.Runtime.InteropServices;
    using Portable.Printing;
    using SkiaSharp;

    /// <summary>What can be drawn on: a picture, or a page for a printer.</summary>
    internal interface IGround
    {
        SKCanvas? Canvas { get; }
        double DpiX { get; }
        double DpiY { get; }
        int Width { get; }
        int Height { get; }
        void Drawn();
        void Sync();
    }

    /// <summary>What is being printed. It is drawn in the points of the printer, from the corner where it can begin.</summary>
    internal sealed class Pages(Printer printer, DeviceMode mode) : IGround, IDisposable
    {
        private PrinterSheet _sheet = new(printer, mode);
        private PrintWork? _work;
        private SKPictureRecorder? _page;

        public Printer Printer => printer;
        public int Say(int what) => _sheet.Say(what);
        public double DpiX => Say(88);
        public double DpiY => Say(90);
        public int Width => Math.Max(1, Say(8));
        public int Height => Math.Max(1, Say(10));
        public void Drawn() { }
        public void Sync() { }

        /// <summary>Programs take what draws before they say that the page begins. Between documents there is nothing to draw on.</summary>
        public SKCanvas? Canvas => _work == null ? null : _page?.RecordingCanvas ?? (_page = new()).BeginRecording(new(0, 0, Say(110), Say(111)));

        public void Change(DeviceMode to) => _sheet = new(printer, to);

        public bool Begin(string name, string? file)
        {
            var work = new PrintWork(name.Length > 0 ? name : "Document") { File = file };
            if (!printer.Prepare(work)) return false;
            _work = work;
            return true;
        }

        public bool EndPage()
        {
            if (_work == null) return false;
            _ = Canvas;
            using var drawn = _page!.EndRecording();
            _page.Dispose();
            _page = null;
            var unit = 96f / Say(88);
            var (w, h) = (Say(110) * unit, Say(111) * unit);
            using var whole = new SKPictureRecorder();
            var c = whole.BeginRecording(new(0, 0, w, h));
            c.Scale(unit);
            c.Translate(Say(112), Say(113));
            c.DrawPicture(drawn);
            if (_work.Sheets.Count == 0)
            {
                var m = _sheet.Mode;
                (_work.Paper, _work.IsLandscape, _work.Copies, _work.IsCollated, _work.Sides, _work.IsGrey) =
                    (m.PaperOf(printer), m.IsLandscape, Math.Max((short)1, m.Copies), m.IsCollated, m.Sides, printer.HasColor && !m.HasColor);
            }
            _work.Sheets.Add(new(whole.EndRecording(), w, h));
            return true;
        }

        public bool End()
        {
            if (_work is not { } work) return false;
            Stop();
            return work.Sheets.Count == 0 || printer.Print(work) != null;
        }
        public void Stop() { _page?.Dispose(); (_page, _work) = (null, null); }
        public void Dispose() => Stop();
    }

    public static unsafe partial class Flat
    {
        private static Pages? PagesOf(nint dc) => Handles.Find<Dc>(dc)?.Pages;

        private static int Fails(int error, int result = 0)
        {
            // Some of the callers take the error from the system themselves.
            Marshal.SetLastSystemError(error);
            Marshal.SetLastPInvokeError(error);
            return result;
        }

        private static nint PrinterDc(char* device, void* mode) =>
            device == null || Printers.Find(new string(device)) is not { } p ? New(new Dc(null)) : New(new Dc(null) { Pages = new(p, mode == null ? DeviceMode.Of(p) : DeviceMode.At((byte*)mode)) });
        public static nint CreateDCW(char* driver, char* device, char* port, void* mode) => PrinterDc(device, mode);
        public static nint CreateICW(char* driver, char* device, char* port, void* mode) => PrinterDc(device, mode);

        public struct DocInfo { internal int Size; internal char* Name, Output, Kind; internal uint How; }
        public static int StartDocW(nint dc, DocInfo* about)
        {
            if (PagesOf(dc) is not { } p) return Fails(6, -1);
            // "FILE:" is how a program says that Windows shall ask.
            var file = about->Output == null ? null : new string(about->Output);
            return p.Begin(about->Name == null ? "" : new string(about->Name), file is { Length: > 0 } && !file.EndsWith(':') ? file : null) ? 1 : Fails(Spooler.Cancelled, -1);
        }
        public static int StartPage(nint dc) => PagesOf(dc) is { Canvas: not null } ? 1 : Fails(6, -1);
        public static int EndPage(nint dc) => PagesOf(dc)?.EndPage() == true ? 1 : Fails(6, -1);
        public static int EndDoc(nint dc)
        {
            if (PagesOf(dc) is not { } p) return Fails(6, -1);
            try { return p.End() ? 1 : Fails(Spooler.Cancelled, -1); }
            catch (PrinterException) { return Fails(3008, -1); } // there is no such connection to a printer
        }
        public static int AbortDoc(nint dc) { PagesOf(dc)?.Stop(); return 1; }
        public static nint ResetDCW(nint dc, void* mode)
        {
            if (PagesOf(dc) is not { } p) return 0;
            if (mode != null) p.Change(DeviceMode.At((byte*)mode));
            return dc;
        }
        public static int ExtEscape(nint dc, int what, int size, byte* given, int room, byte* to) => 0;

        public static int DocumentPropertiesW(nint window, nint printer, char* name, void* to, void* from, uint how) =>
            name != null && Printers.Find(new string(name)) is { } p ? Spooler.Settle(p, (byte*)to, (byte*)from, how) : Fails(Spooler.NoSuchPrinter, -1);

        public static int DeviceCapabilitiesW(char* name, char* port, ushort what, char* to, void* mode) =>
            name != null && Printers.Find(new string(name)) is { } p ? (int)Spooler.Able(p, what, (byte*)to) : Fails(Spooler.NoSuchPrinter, -1);

        /// <summary>The fourth kind: the name, the server, what it is like.</summary>
        public static int EnumPrintersW(uint flags, char* name, uint level, byte* to, uint size, uint* need, uint* count)
        {
            var all = Printers.All;
            var head = level == 4 ? 3 * sizeof(nint) : level == 2 ? 21 * sizeof(nint) : 0;
            (*need, *count) = ((uint)all.Sum(p => head + 2 * (p.Name.Length + 1)), 0);
            if (head == 0) return 1;
            if (size < *need || to == null) return Fails(Spooler.TooSmall);
            new Span<byte>(to, (int)*need).Clear();
            var text = (char*)(to + head * all.Count);
            for (var i = 0; i < all.Count; i++)
            {
                ((nint*)(to + head * i))[level == 4 ? 0 : 1] = (nint)text;
                all[i].Name.CopyTo(new Span<char>(text, all[i].Name.Length));
                text += all[i].Name.Length + 1;
            }
            *count = (uint)all.Count;
            return 1;
        }

        /// <summary>System.Drawing asks it for one thing only: which printer is the usual one.</summary>
        public struct PrintDialog { internal int Size; internal nint Owner, Mode, Names, Dc; internal uint Flags; }
        public static int PrintDlgExW(PrintDialog* d)
        {
            const uint usual = 0x400;
            if ((d->Flags & usual) == 0) return unchecked((int)0x80004001);
            var p = Printers.Default;
            d->Mode = GlobalAlloc(0x42, DeviceMode.Size);
            Spooler.Settle(p, (byte*)d->Mode, null, Spooler.Out);
            string[] texts = ["winspool", p.Name, p.Port];
            // Where each of them begins, counted in letters, and whether it is the usual one.
            d->Names = GlobalAlloc(0x42, (nuint)(2 * (4 + texts.Sum(t => t.Length + 1))));
            var to = (char*)d->Names;
            var at = 4;
            for (var i = 0; i < texts.Length; at += texts[i++].Length + 1)
            {
                to[i] = (char)at;
                texts[i].CopyTo(new Span<char>(to + at, texts[i].Length));
            }
            to[3] = (char)1;
            return 0;
        }
        public static nint GetDesktopWindow() => 0;

        // Memory that is handed around by a number: here the number is its place, so that Marshal.FreeHGlobal can give it back too.

        private static readonly System.Collections.Concurrent.ConcurrentDictionary<nint, nuint> Sizes = [];
        public static nint GlobalAlloc(uint flags, nuint size)
        {
            var p = (nint)((flags & 0x40) != 0 ? NativeMemory.AllocZeroed(size) : NativeMemory.Alloc(size));
            Sizes[p] = size;
            return p;
        }
        public static nint GlobalReAlloc(nint h, nuint size, uint flags)
        {
            var old = GlobalSize(h);
            Sizes.TryRemove(h, out _);
            var p = (byte*)NativeMemory.Realloc((void*)h, size);
            if (size > old) NativeMemory.Clear(p + old, size - old);
            Sizes[(nint)p] = size;
            return (nint)p;
        }
        public static nint GlobalFree(nint h) { Sizes.TryRemove(h, out _); NativeMemory.Free((void*)h); return 0; }
        public static void* GlobalLock(nint h) => (void*)h;
        public static int GlobalUnlock(nint h) => 1;
        public static nuint GlobalSize(nint h) => Sizes.GetValueOrDefault(h);
    }
}

namespace Portable.Drawing
{
    using SkiaSharp;

    /// <summary>A part of the plane, or all of it.</summary>
    internal sealed class GpRegion
    {
        public const int Replace = 0, Intersect = 1, Union = 2, Xor = 3, Exclude = 4, Complement = 5;

        /// <summary>What GDI+ calls the whole plane.</summary>
        public static readonly RectF All = new(-4194304, -4194304, 8388608, 8388608);

        /// <summary>Null is everything.</summary>
        public SKPath? Shape { get; private set; }
        public bool IsAll => Shape == null;
        public bool IsEmpty => Shape is { } s && (s.IsEmpty || s.TightBounds is { Width: <= 0 } or { Height: <= 0 });

        public GpRegion(SKPath? shape = null) => Shape = shape;
        public GpRegion(SKRect r) => Shape = Box(r);
        public GpRegion Clone() => new(Shape == null ? null : new SKPath(Shape));
        private static SKPath Box(SKRect r) { var p = new SKPath(); if (r is { Width: > 0, Height: > 0 }) p.AddRect(r); return p; }

        /// <summary>A path that is cut with, also where this one has no end.</summary>
        private static SKPath Solid(SKPath? s) => s ?? Box(All);

        public void Combine(GpRegion with, int how)
        {
            Shape = how switch
            {
                Replace => with.Clone().Shape,
                Intersect when IsAll => with.Clone().Shape,
                Intersect when with.IsAll => Shape,
                Union when IsAll || with.IsAll => null,
                Exclude when with.IsAll => new(),
                Complement when IsAll => new(),
                Xor when IsAll && with.IsAll => new(),
                Complement when with.IsAll && Shape!.IsEmpty => null,
                Xor or Exclude when with.Shape is { IsEmpty: true } => Shape,
                Xor when Shape is { IsEmpty: true } => with.Clone().Shape,
                _ => Cut(Solid(Shape), Solid(with.Shape), how),
            };
        }
        private static SKPath Cut(SKPath a, SKPath b, int how)
        {
            if (how == Intersect && a.IsRect && b.IsRect) return Box(SKRect.Intersect(a.Bounds, b.Bounds));
            if (how == Complement) (a, b, how) = (b, a, Exclude);
            return a.Op(b, how switch { Intersect => SKPathOp.Intersect, Union => SKPathOp.Union, Xor => SKPathOp.Xor, _ => SKPathOp.Difference }) ?? new();
        }

        public void Transform(SKMatrix m) { if (Shape != null) { var p = new SKPath(); Shape.Transform(m, p); Shape = p; } }

        public RectF Bounds => Shape == null ? All : IsEmpty ? default : Shape.TightBounds;

        /// <summary>The right and the lower edge do not belong to it.</summary>
        public bool Contains(float x, float y) => Shape == null || Shape.Contains(x + 1 / 256f, y + 1 / 256f);
        public bool Touches(RectF r)
        {
            if (r.Width <= 0 || r.Height <= 0) return false;
            if (Shape == null) return true;
            using var cut = Cut(Shape, Box(r), Intersect);
            return !cut.IsEmpty && cut.TightBounds is { Width: > 0, Height: > 0 };
        }
        public bool Is(GpRegion other)
        {
            if (IsAll || other.IsAll) return IsAll == other.IsAll;
            var d = Clone();
            d.Combine(other, Xor);
            return d.IsEmpty;
        }

        /// <summary>The same made of rectangles with whole numbers.</summary>
        public RectF[] Pieces(SKMatrix by)
        {
            if (Shape == null) return [All];
            using var s = new SKPath();
            Shape.Transform(by, s);
            using var r = new SKRegion();
            var b = s.TightBounds;
            if (!(b.Width > 0 && b.Height > 0)) return [];
            using var whole = new SKRegion(SKRectI.Ceiling(b, true));
            r.SetPath(s, whole);
            var to = new List<RectF>();
            using var all = r.CreateRectIterator();
            while (all.Next(out var one)) to.Add((SKRect)one);
            return [.. to];
        }

        // As bytes. The form is that of the metafiles, which is described in public; what was put together of parts is one part here.

        private const uint Magic = 0xDBC01002, RectNode = 0x10000000, PathNode = 0x10000001, EmptyNode = 0x10000002, AllNode = 0x10000003;

        public byte[] Save()
        {
            using var s = new MemoryStream();
            using var w = new BinaryWriter(s);
            w.Write(0); w.Write(0); w.Write(Magic); w.Write(0);
            if (Shape == null) w.Write(AllNode);
            else if (IsEmpty) w.Write(EmptyNode);
            else if (Shape.IsRect) { var r = Shape.Bounds; w.Write(RectNode); w.Write(r.Left); w.Write(r.Top); w.Write(r.Width); w.Write(r.Height); }
            else
            {
                var p = GpPath.Of(Shape);
                w.Write(PathNode);
                w.Write(12 + 8 * p.Points.Count + (p.Types.Count + 3 & ~3));
                w.Write(Magic); w.Write(p.Points.Count); w.Write(p.FillMode == 0 ? 0 : 0x2000);
                foreach (var q in p.Points) { w.Write(q.X); w.Write(q.Y); }
                foreach (var t in p.Types) w.Write(t);
                while (s.Length % 4 != 0) w.Write((byte)0);
            }
            s.Position = 0;
            w.Write((int)s.Length - 8);
            return s.ToArray();
        }
        public static GpRegion Load(byte[] data)
        {
            using var r = new BinaryReader(new MemoryStream(data));
            if (data.Length < 20) throw Maths.Wrong();
            r.ReadInt32(); r.ReadInt32();
            if ((r.ReadUInt32() & 0xFFFFF000) != 0xDBC01000) throw Maths.Wrong();
            r.ReadInt32();
            return Node(r);
        }
        private static GpRegion Node(BinaryReader r)
        {
            var type = r.ReadUInt32();
            switch (type)
            {
                case AllNode: return new();
                case EmptyNode: return new(new SKPath());
                case RectNode: return new((SKRect)new RectF(r.ReadSingle(), r.ReadSingle(), r.ReadSingle(), r.ReadSingle()));
                case PathNode:
                    var end = r.ReadInt32() + r.BaseStream.Position;
                    r.ReadUInt32();
                    var (count, flags) = (r.ReadInt32(), r.ReadInt32());
                    var points = new SKPoint[count];
                    // Small whole numbers may be kept shorter.
                    for (var i = 0; i < count; i++) points[i] = (flags & 0x4000) != 0 ? new(r.ReadInt16(), r.ReadInt16()) : new(r.ReadSingle(), r.ReadSingle());
                    var types = r.ReadBytes(count);
                    r.BaseStream.Position = end;
                    return new(new GpPath(points, types, (flags & 0x2000) != 0 ? 1 : 0).ToSkia());
                case >= Intersect and <= Complement:
                    var first = Node(r);
                    first.Combine(Node(r), (int)type);
                    return first;
                default: throw Maths.Wrong();
            }
        }
    }

    public static unsafe partial class Flat
    {
        private static GpRegion Region(nint r) => Of<GpRegion>(r);

        public static void GdipCreateRegion(nint* to) => Put(to, new GpRegion());
        public static void GdipCreateRegionRect(RectF* r, nint* to) => Put(to, new GpRegion(Upright(*r)));
        public static void GdipCreateRegionPath(nint p, nint* to) => Put(to, new GpRegion(Path(p).ToSkia()));
        public static void GdipCreateRegionRgnData(byte* data, int size, nint* to) => Put(to, GpRegion.Load(new ReadOnlySpan<byte>(data, size).ToArray()));
        public static void GdipCreateRegionHrgn(nint h, nint* to) => Put(to, new GpRegion(new SKPath(Of<Portable.Windows.Region>(h).Shape)));
        private static SKRect Upright(RectF r) => new(Math.Min(r.X, r.X + r.Width), Math.Min(r.Y, r.Y + r.Height), Math.Max(r.X, r.X + r.Width), Math.Max(r.Y, r.Y + r.Height));
        public static void GdipCloneRegion(nint r, nint* to) => Put(to, Region(r).Clone());
        public static void GdipDeleteRegion(nint r) => Handles.Release(r);
        public static void GdipSetInfinite(nint r) => Region(r).Combine(new(), GpRegion.Replace);
        public static void GdipSetEmpty(nint r) => Region(r).Combine(new(new SKPath()), GpRegion.Replace);
        public static void GdipCombineRegionRect(nint r, RectF* with, int how) => Region(r).Combine(new(Upright(*with)), how);
        public static void GdipCombineRegionPath(nint r, nint with, int how) => Region(r).Combine(new(Path(with).ToSkia()), how);
        public static void GdipCombineRegionRegion(nint r, nint with, int how) => Region(r).Combine(Region(with), how);
        public static void GdipTranslateRegion(nint r, float x, float y) => Region(r).Transform(SKMatrix.CreateTranslation(x, y));
        public static void GdipTransformRegion(nint r, nint m) => Region(r).Transform(Mat(m));
        public static void GdipGetRegionBounds(nint r, nint g, RectF* to) => *to = Region(r).Bounds;
        public static void GdipGetRegionHRgn(nint r, nint g, nint* to) => *to = Region(r).Shape is { } s ? New(new Portable.Windows.Region(new SKPath(s))) : 0;
        public static void GdipIsEmptyRegion(nint r, nint g, int* yes) => *yes = Told(Region(r).IsEmpty);
        public static void GdipIsInfiniteRegion(nint r, nint g, int* yes) => *yes = Told(Region(r).IsAll);
        public static void GdipIsEqualRegion(nint r, nint other, nint g, int* yes) => *yes = Told(Region(r).Is(Region(other)));
        public static void GdipIsVisibleRegionPoint(nint r, float x, float y, nint g, int* yes) => *yes = Told(Region(r).Contains(x, y));
        public static void GdipIsVisibleRegionRect(nint r, float x, float y, float w, float h, nint g, int* yes) => *yes = Told(Region(r).Touches(new(x, y, w, h)));
        public static void GdipGetRegionDataSize(nint r, int* to) => *to = Region(r).Save().Length;
        public static void GdipGetRegionData(nint r, byte* to, int size, int* done)
        {
            var d = Region(r).Save();
            d.AsSpan(0, Math.Min(size, d.Length)).CopyTo(new(to, size));
            if (done != null) *done = d.Length;
        }
        public static void GdipGetRegionScansCount(nint r, int* to, nint m) => *to = Region(r).Pieces(Mat(m)).Length;
        public static void GdipGetRegionScans(nint r, RectF* to, int* count, nint m)
        {
            var all = Region(r).Pieces(Mat(m));
            if (to != null) Fill(to, all, all.Length);
            *count = all.Length;
        }
    }
}

namespace Portable.Drawing
{
    using Portable.Fonts;
    using SkiaSharp;

    /// <summary>A family of fonts under the name that the app asked for: another one may stand in for it.</summary>
    internal sealed record GpFamily(Family Family, string Name)
    {
        public const int Bold = 1, Italic = 2, Underline = 4, Strikeout = 8;

        public static GpFamily? Find(FontSet set, string name)
        {
            // Windows takes a name with @ for the same font, turned for writing downwards.
            if (name.StartsWith('@')) name = name[1..];
            return set.Find(name) is { } f ? new(f, name) : null;
        }
        public static GpFamily Any(params string[] names)
        {
            foreach (var n in names) if (Find(FontSet.Installed, n) is { } f) return f;
            var first = FontSet.Installed.Families.FirstOrDefault(f => f.Name.Contains("Sans", StringComparison.OrdinalIgnoreCase)) ?? FontSet.Installed.Families.FirstOrDefault();
            return first != null ? new(first, first.Name) : throw new ArgumentException("There is no font on this system.");
        }
        public FamilyFont Of(int style) => Family.Matching((style & Bold) != 0 ? 700 : 400, 5, (style & Italic) != 0 ? 2 : 0).First();
    }

    internal sealed class GpFontCollection
    {
        private readonly List<Func<FontBytes>> _files = [];
        private FontSet? _set;
        public bool IsInstalled { get; init; }
        public FontSet Set => IsInstalled ? FontSet.Installed : _set ??= new(_files, false, false);
        public void Add(Func<FontBytes> file) { _files.Add(file); _set = null; }
    }

    internal sealed record GpFont(GpFamily Family, float Size, int Style, int Unit)
    {
        /// <summary>How many points of the screen it is high.</summary>
        public float Pixels(float dpi) => Unit is 0 or 1 or 2 ? Size : Size * GpGraphics.PerInch(Unit, dpi);
        public float LineHeight(float em) { var f = Family.Of(Style).Face; return (f.Ascent + f.Descent + f.LineGap) * em / f.UnitsPerEm; }
    }

    internal sealed class GpFormat
    {
        public const int RightToLeft = 1, Vertical = 2, ShowsTrailing = 0x800, NoWrap = 0x1000, LineLimit = 0x2000, NoClip = 0x4000;
        public int Flags, Align, LineAlign, Trimming = 1, Hotkey, Digits;
        public ushort Language, DigitLanguage;
        public float FirstTab;
        public float[] Tabs = [];
        public (int First, int Length)[] Ranges = [];
        /// <summary>The usual one leaves a sixth of the letter's height free on each side and lets the letters stand wider.</summary>
        public bool IsPlain;
        public GpFormat Clone() => (GpFormat)MemberwiseClone();

        public static readonly GpFormat Usual = new();
        public static GpFormat Typographic => new() { Flags = 4 | LineLimit | NoClip, Trimming = 0, IsPlain = true };
    }

    /// <summary>A text that has found its places.</summary>
    internal sealed class TextLayout
    {
        private const ushort Nothing = 0xFFFF;
        private sealed record Letter(int At, Face Face, bool Bold, bool Oblique, ushort Glyph, float X, float Across, float Up, float Advance);
        private sealed record Row(int From, int To, float Width, List<Letter> Letters, float X, float Top);

        private readonly List<Row> _rows = [];
        private readonly FamilyFont _font;
        private readonly GpFont _asked;
        private readonly float _em;
        private readonly int _underlined = -1;
        private readonly int[] _where = [];

        public RectF Box { get; private set; }
        public int Lines => _rows.Count;
        /// <summary>How many characters of the text there was room for.</summary>
        public int Fitted { get; private set; }
        private float Ascent => _font.Face.Ascent * _em / _font.Face.UnitsPerEm;
        private float Cell => (_font.Face.Ascent + _font.Face.Descent) * _em / _font.Face.UnitsPerEm;

        public TextLayout(string text, GpFont font, float em, RectF box, GpFormat format)
        {
            (_asked, _em, _font) = (font, em, font.Family.Of(font.Style));
            var line = font.LineHeight(em);
            var (margin, wider) = format.IsPlain ? (0f, 1f) : (em / 6, 1.03f);
            var width = box.Width > 0 ? Math.Max(box.Width - 2 * margin, 0) : float.PositiveInfinity;

            // What is written: without the marks for the keys, and with a number for each place in the text as it was.
            var (clean, where) = (new System.Text.StringBuilder(), new List<int>());
            for (var i = 0; i < text.Length; i++)
            {
                if (text[i] == '\r' && i + 1 < text.Length && text[i + 1] == '\n') continue;
                if (format.Hotkey != 0 && text[i] == '&' && i + 1 < text.Length)
                {
                    i++;
                    if (text[i] != '&' && format.Hotkey == 1 && _underlined < 0) _underlined = clean.Length;
                }
                clean.Append(text[i] == '\r' ? '\n' : text[i]);
                where.Add(i);
            }
            where.Add(text.Length);
            _where = [.. where];
            var s = clean.ToString();

            var top = 0f;
            var most = box.Height > 0 ? box.Height : float.PositiveInfinity;
            var rtl = (format.Flags & GpFormat.RightToLeft) != 0;
            // A quarter of a line has to be there for it to be begun, or all of it.
            bool Fits(float at) => at + ((format.Flags & GpFormat.LineLimit) != 0 ? line : line / 4) <= most + .01f;
            var full = false;
            for (var start = 0; start <= s.Length && !full;)
            {
                var end = s.IndexOf('\n', start);
                if (end < 0) end = s.Length;
                if (start == s.Length && start > 0) break;
                var all = Shape(s, start, end, wider, rtl, format);
                var from = start;
                do
                {
                    if (_rows.Count > 0 && !Fits(top)) { full = true; break; }
                    var to = Break(s, all, start, from, end, width, (format.Flags & GpFormat.NoWrap) != 0, format.Trimming);
                    // The last one there is room for, and more would come.
                    var isLast = to < end && !Fits(top + line) || to < end && (format.Flags & GpFormat.NoWrap) != 0;
                    // The last line is filled up to the edge.
                    if (isLast && format.Trimming == 1) to = Break(s, all, start, from, end, width, true, 1);
                    var shown = isLast && format.Trimming >= 3 ? Shortened(s, all, start, from, end, width, wider, format.Trimming) : null;
                    Put(s, all, start, from, to, rtl, (format.Flags & GpFormat.ShowsTrailing) != 0, shown, top);
                    top += line;
                    from = to;
                    while (from < end && s[from] == ' ' && from > start && to < end) from++;
                    if ((format.Flags & GpFormat.NoWrap) != 0) { full = to < end; from = end; }
                } while (from < end);
                start = end + 1;
            }

            Fitted = _rows.Count == 0 ? 0 : _where[Math.Min(_rows[^1].To, s.Length)];
            var wide = _rows.Count == 0 ? 0 : _rows.Max(r => r.Width);
            var high = _rows.Count == 0 ? 0 : _rows.Count == 1 ? Cell : _rows.Count * line;
            if (s.Length == 0) { Box = new(box.X, box.Y, 0, 0); return; }
            // Near is where the reading begins.
            float Across(float w)
            {
                var near = format.Align == 1 ? .5f : format.Align == 0 != rtl ? 0 : 1;
                return box.Width > 0 ? box.X + margin + (box.Width - 2 * margin - w) * near : box.X - (w + 2 * margin) * near + margin;
            }
            var all_ = high + (format.IsPlain ? 0 : em / 8);
            var down = format.LineAlign switch { 1 => box.Height > 0 ? (box.Height - all_) / 2 : -all_ / 2, 2 => box.Height > 0 ? box.Height - all_ : -all_, _ => 0 };
            for (var i = 0; i < _rows.Count; i++) _rows[i] = _rows[i] with { X = Across(_rows[i].Width), Top = box.Y + down + _rows[i].Top };
            Box = new(Across(wide) - margin, box.Y + down, wide + 2 * margin, box.Height > 0 && (format.Flags & GpFormat.NoClip) == 0 ? Math.Min(all_, Math.Max(box.Height, 0)) : all_);
        }

        /// <summary>The letters of a paragraph with their widths, each at 0.</summary>
        private List<Letter> Shape(string s, int from, int to, float wider, bool rtl, GpFormat format)
        {
            var letters = new List<Letter>();
            var tabs = 0f;
            for (var i = from; i < to;)
            {
                if (s[i] == '\t')
                {
                    letters.Add(new(i, _font.Face, false, false, Nothing, 0, 0, 0, NextTab(letters.Sum(l => l.Advance), format, ref tabs)));
                    i++;
                    continue;
                }
                // As long as one font has the signs and they belong to one script.
                var (font, script) = (FontFor(s, i), ScriptAt(s, i));
                var end = i;
                while (end < to && s[end] != '\t' && FontFor(s, end) == font && ScriptAt(s, end) is var next && (next == script || next == 0 || script == 0))
                {
                    if (script == 0) script = next;
                    end += char.IsHighSurrogate(s[end]) && end + 1 < to ? 2 : 1;
                }
                var back = IsBackwards(script);
                // Windows sets Latin letters one beside the other here, without drawing pairs together.
                (uint, uint, uint, uint)[] features = IsJoined(script) ? [] : [(Face.Tag("kern"), 0, 0, uint.MaxValue), (Face.Tag("liga"), 0, 0, uint.MaxValue), (Face.Tag("clig"), 0, 0, uint.MaxValue), (Face.Tag("calt"), 0, 0, uint.MaxValue)];
                var glyphs = Shaping.Shape(font.Face, s.AsSpan(i, end - i), back, script == 0 ? Shaping.Common : script, "", features);
                var scale = _em / font.Face.UnitsPerEm;
                foreach (var g in glyphs) letters.Add(new(i + g.Cluster, font.Face, font.MadeBold, font.MadeOblique, g.Glyph, 0, g.AcrossOffset * scale, g.UpOffset * scale, g.Advance * scale * wider));
                i = end;
            }
            return letters;
        }
        private float NextTab(float now, GpFormat format, ref float at)
        {
            if (format.Tabs.Length == 0) { var step = 4 * _em; return step - now % step; }
            at = format.FirstTab;
            for (var i = 0; at <= now + .01f && i < 1000; i++) at += Math.Max(format.Tabs[Math.Min(i, format.Tabs.Length - 1)], .1f);
            return at - now;
        }

        private FamilyFont FontFor(string s, int i)
        {
            var c = char.IsHighSurrogate(s[i]) && i + 1 < s.Length ? char.ConvertToUtf32(s[i], s[i + 1]) : s[i];
            if (c <= ' ' || _font.Face.Has(c) || char.IsControl(s[i])) return _font;
            return FontSet.Installed.Covering(c, CultureInfo.CurrentUICulture)?.Matching((_asked.Style & GpFamily.Bold) != 0 ? 700 : 400, 5, (_asked.Style & GpFamily.Italic) != 0 ? 2 : 0).First() ?? _font;
        }
        private static uint ScriptAt(string s, int i)
        {
            var script = Shaping.ScriptOf(char.IsHighSurrogate(s[i]) && i + 1 < s.Length ? char.ConvertToUtf32(s[i], s[i + 1]) : s[i]);
            return script == Shaping.Common || script == Shaping.Inherited || script == Shaping.Unknown ? 0 : script;
        }
        private static readonly uint[] Backwards = [.. new[] { "Arab", "Hebr", "Syrc", "Thaa", "Nkoo" }.Select(Face.Tag)], Simple = [.. new[] { "Latn", "Cyrl", "Grek", "Hani", "Hira", "Kana", "Hang", "Armn", "Geor" }.Select(Face.Tag)];
        private static bool IsBackwards(uint script) => Backwards.Contains(script);
        private static bool IsJoined(uint script) => script != 0 && !Simple.Contains(script);

        private static float WidthOf(List<Letter> all, int from, int to) { var w = 0f; foreach (var l in all) if (l.At >= from && l.At < to) w += l.Advance; return w; }

        private int Break(string s, List<Letter> all, int start, int from, int end, float width, bool never, int trimming)
        {
            if (float.IsInfinity(width) || never && trimming == 0) return end;
            float w = 0;
            var (good, at) = (-1, from);
            foreach (var l in all.Where(l => l.At >= from).OrderBy(l => l.At))
            {
                // A blank may hang over the edge, and after it the line may end.
                if (s[l.At] != ' ' && w + l.Advance > width + .017f * _em)
                {
                    at = l.At;
                    if (never && trimming is 1 or 3) return Math.Max(at, from + 1);
                    return good > from ? good : Math.Max(at, from + (char.IsHighSurrogate(s[from]) ? 2 : 1));
                }
                w += l.Advance;
                var next = l.At + (char.IsHighSurrogate(s[l.At]) ? 2 : 1);
                if (s[l.At] is ' ' or '\t' or '-' || s[l.At] >= 0x2E80 && !char.IsSurrogate(s[l.At]) || next < end && s[next] >= 0x2E80 && !char.IsSurrogate(s[next])) good = next;
            }
            return end;
        }

        private (string Text, int To)? Shortened(string s, List<Letter> all, int start, int from, int end, float width, float wider, int trimming)
        {
            const string dots = "…";
            var room = width - Shape(dots, 0, 1, wider, false, GpFormat.Usual).Sum(l => l.Advance);
            // In the middle of a path: its last part stays.
            if (trimming == 5 && s.LastIndexOfAny(['\\', '/'], end - 1, end - from) is var slash and > 0)
            {
                var tail = WidthOf(all, slash, end);
                if (tail < room)
                {
                    var head = from;
                    while (head < slash && WidthOf(all, from, head + 1) + tail <= room) head++;
                    return (s[from..head] + dots + s[slash..end], end);
                }
            }
            var to = from;
            while (to < end && WidthOf(all, from, to + 1) <= room) to++;
            if (trimming == 4 && to < end && to > from && s.LastIndexOf(' ', to - 1, to - from) is var blank and > 0) to = blank;
            return (s[from..to].TrimEnd(' ') + dots, to);
        }

        private void Put(string s, List<Letter> all, int start, int from, int to, bool rtl, bool trailing, (string Text, int To)? shown, float top)
        {
            IEnumerable<Letter> mine;
            if (shown is var (text, until)) { mine = Shape(text, 0, text.Length, 1.03f, rtl, GpFormat.Usual).Select(l => l with { At = from + l.At }); to = until; }
            else
            {
                var end = to;
                if (!trailing) while (end > from && s[end - 1] == ' ') end--;
                mine = all.Where(l => l.At >= from && l.At < end);
            }
            // Pieces that are read backwards stand backwards, and if the whole is, the pieces do too.
            var runs = new List<List<Letter>>();
            foreach (var l in mine)
            {
                if (runs.Count == 0 || Back(runs[^1][^1]) != Back(l)) runs.Add([]);
                runs[^1].Add(l);
            }
            bool Back(Letter l) => l.At < s.Length && IsBackwards(ScriptAt(s, l.At));
            if (rtl) runs.Reverse();
            var (x, row) = (0f, new List<Letter>());
            foreach (var run in runs)
                foreach (var l in Back(run[0]) ? Enumerable.Reverse(run) : run) { row.Add(l with { X = x }); x += l.Advance; }
            _rows.Add(new(from, to, x, row, 0, top));
        }

        private SKFont FontOf(Letter l, SKFontEdging edging, bool hinted) => new(l.Face.Typeface, _em)
        {
            Edging = edging, Subpixel = edging != SKFontEdging.Alias, Hinting = hinted ? SKFontHinting.Normal : SKFontHinting.None, Embolden = l.Bold, SkewX = l.Oblique ? -.25f : 0, LinearMetrics = true,
        };

        public void Draw(SKCanvas canvas, SKPaint paint, SKFontEdging edging)
        {
            foreach (var row in _rows)
            {
                foreach (var run in Runs(row))
                {
                    using var font = FontOf(run[0], edging, edging == SKFontEdging.Alias);
                    using var builder = new SKTextBlobBuilder();
                    builder.AddPositionedRun([.. run.Select(l => l.Glyph)], font, [.. run.Select(l => new SKPoint(row.X + l.X + l.Across, row.Top + Ascent - l.Up))]);
                    using var blob = builder.Build();
                    if (blob != null) canvas.DrawText(blob, 0, 0, paint);
                }
                foreach (var r in Rules(row)) canvas.DrawRect(r, paint);
            }
        }
        private static IEnumerable<List<Letter>> Runs(Row row)
        {
            List<Letter>? run = null;
            foreach (var l in row.Letters)
            {
                if (l.Glyph == Nothing) continue;
                if (run != null && (run[0].Face != l.Face || run[0].Bold != l.Bold)) { yield return run; run = null; }
                (run ??= []).Add(l);
            }
            if (run != null) yield return run;
        }
        /// <summary>The lines under the text and through it.</summary>
        private IEnumerable<SKRect> Rules(Row row)
        {
            var (f, scale, baseline) = (_font.Face, _em / _font.Face.UnitsPerEm, row.Top + Ascent);
            var under = new SKRect(0, baseline - f.UnderlinePosition * scale, 0, baseline + (f.UnderlineThickness - f.UnderlinePosition) * scale);
            if ((_asked.Style & GpFamily.Underline) != 0) yield return under with { Left = row.X, Right = row.X + row.Width };
            else if (_underlined >= 0 && row.Letters.Find(l => l.At == _underlined) is { } key) yield return under with { Left = row.X + key.X, Right = row.X + key.X + key.Advance };
            if ((_asked.Style & GpFamily.Strikeout) != 0) yield return new(row.X, baseline - f.StrikePosition * scale, row.X + row.Width, baseline + (f.StrikeThickness - f.StrikePosition) * scale);
        }

        public SKPath Outline()
        {
            var to = new SKPath { FillType = SKPathFillType.Winding };
            foreach (var row in _rows)
            {
                foreach (var run in Runs(row))
                {
                    using var font = FontOf(run[0], SKFontEdging.Antialias, false);
                    foreach (var l in run)
                        using (var p = font.GetGlyphPath(l.Glyph)) if (p != null) to.AddPath(p, row.X + l.X + l.Across, row.Top + Ascent - l.Up);
                }
                foreach (var r in Rules(row)) to.AddRect(r);
            }
            return to;
        }

        /// <summary>What a part of the text covers, a rectangle for each line.</summary>
        public SKPath Cover(int first, int length)
        {
            var to = new SKPath();
            var line = _asked.LineHeight(_em);
            foreach (var row in _rows)
            {
                var mine = row.Letters.Where(l => _where[Math.Min(l.At, _where.Length - 1)] is var at && at >= first && at < first + length).ToList();
                if (mine.Count > 0) to.AddRect(new(row.X + mine.Min(l => l.X), row.Top, row.X + mine.Max(l => l.X + l.Advance), row.Top + (_rows.Count == 1 ? Cell : line)));
            }
            return to;
        }
    }

    public static unsafe partial class Flat
    {
        private static GpFamily FamilyOf(nint f) => Of<GpFamily>(f);
        private static GpFont FontOf(nint f) => Of<GpFont>(f);
        private static GpFormat Format(nint f) => If<GpFormat>(f) ?? GpFormat.Usual;

        public static void GdipNewInstalledFontCollection(nint* to) => Put(to, new GpFontCollection { IsInstalled = true });
        public static void GdipNewPrivateFontCollection(nint* to) => Put(to, new GpFontCollection());
        public static void GdipDeletePrivateFontCollection(nint* c) { Handles.Release(*c); *c = 0; }
        public static void GdipPrivateAddFontFile(nint c, char* name) { var path = new string(name); if (!File.Exists(path)) throw new FileNotFoundException(path); Of<GpFontCollection>(c).Add(() => new FontBytes(path)); }
        public static void GdipPrivateAddMemoryFont(nint c, byte* data, int size) { var copy = new ReadOnlySpan<byte>(data, size).ToArray(); Of<GpFontCollection>(c).Add(() => new FontBytes(new MemoryStream(copy), "memory")); }
        public static void GdipGetFontCollectionFamilyCount(nint c, int* to) => *to = Of<GpFontCollection>(c).Set.Families.Count;
        public static void GdipGetFontCollectionFamilyList(nint c, int most, nint* to, int* count)
        {
            var all = Of<GpFontCollection>(c).Set.Families;
            *count = Math.Min(most, all.Count);
            for (var i = 0; i < *count; i++) Put(to + i, new GpFamily(all[i], all[i].Name));
        }

        public static int GdipCreateFontFamilyFromName(char* name, nint collection, nint* to)
        {
            *to = 0;
            if (GpFamily.Find(collection == 0 ? FontSet.Installed : Of<GpFontCollection>(collection).Set, new string(name)) is not { } f) return (int)Status.FontFamilyNotFound;
            Put(to, f);
            return 0;
        }
        public static void GdipCloneFontFamily(nint f, nint* to) => Put(to, FamilyOf(f));
        public static void GdipDeleteFontFamily(nint f) => Handles.Release(f);
        public static void GdipGetGenericFontFamilySansSerif(nint* to) => Put(to, GpFamily.Any("Microsoft Sans Serif", "Arial"));
        public static void GdipGetGenericFontFamilySerif(nint* to) => Put(to, GpFamily.Any("Times New Roman", "Georgia"));
        public static void GdipGetGenericFontFamilyMonospace(nint* to) => Put(to, GpFamily.Any("Courier New", "Consolas"));
        public static void GdipGetFamilyName(nint f, char* to, ushort language)
        {
            var n = FamilyOf(f).Name;
            if (n.Length > 31) n = n[..31];
            n.CopyTo(new Span<char>(to, 32));
            to[n.Length] = '\0';
        }
        public static void GdipIsStyleAvailable(nint f, int style, int* yes) => *yes = Told(FamilyOf(f) != null);
        public static void GdipGetEmHeight(nint f, int style, ushort* to) => *to = (ushort)FamilyOf(f).Of(style).Face.UnitsPerEm;
        public static void GdipGetCellAscent(nint f, int style, ushort* to) => *to = (ushort)FamilyOf(f).Of(style).Face.Ascent;
        public static void GdipGetCellDescent(nint f, int style, ushort* to) => *to = (ushort)FamilyOf(f).Of(style).Face.Descent;
        public static void GdipGetLineSpacing(nint f, int style, ushort* to) => *to = (ushort)(FamilyOf(f).Of(style).Face is var x ? x.Ascent + x.Descent + x.LineGap : 0);

        public static void GdipCreateFont(nint family, float size, int style, int unit, nint* to) => Put(to, new GpFont(FamilyOf(family), size > 0 && unit != 1 ? size : throw Maths.Wrong(), style, unit));
        public static void GdipCloneFont(nint f, nint* to) => Put(to, FontOf(f));
        public static void GdipDeleteFont(nint f) => Handles.Release(f);
        public static void GdipGetFamily(nint f, nint* to) => Put(to, FontOf(f).Family);
        public static void GdipGetFontSize(nint f, float* to) => *to = FontOf(f).Size;
        public static void GdipGetFontStyle(nint f, int* to) => *to = FontOf(f).Style;
        public static void GdipGetFontUnit(nint f, int* to) => *to = FontOf(f).Unit;
        public static void GdipGetFontHeight(nint f, nint g, float* to) => *to = g == 0 ? FontOf(f).LineHeight(FontOf(f).Size) : FontOf(f).LineHeight(Canvas(g).EmOf(FontOf(f)));
        public static void GdipGetFontHeightGivenDPI(nint f, float dpi, float* to) => *to = FontOf(f).LineHeight(FontOf(f).Pixels(dpi));

        public struct LogFont { internal int Height, Width, Escapement, Orientation, Weight; internal byte Italic, Underline, StrikeOut, CharSet, OutPrecision, ClipPrecision, Quality, PitchAndFamily; internal fixed char Name[32]; }
        public static void GdipGetLogFontW(nint f, nint g, LogFont* to)
        {
            var font = FontOf(f);
            *to = LogOf(font, If<GpGraphics>(g)?.DpiY ?? 96);
        }
        internal static LogFont LogOf(GpFont font, float dpi)
        {
            var l = new LogFont
            {
                Height = -(int)MathF.Round(font.Pixels(dpi)), Weight = (font.Style & GpFamily.Bold) != 0 ? 700 : 400, CharSet = 1,
                Italic = (byte)Told((font.Style & GpFamily.Italic) != 0), Underline = (byte)Told((font.Style & GpFamily.Underline) != 0), StrikeOut = (byte)Told((font.Style & GpFamily.Strikeout) != 0),
            };
            for (var i = 0; i < Math.Min(font.Family.Name.Length, 31); i++) l.Name[i] = font.Family.Name[i];
            return l;
        }
        public static void GdipCreateFontFromLogfontW(nint dc, LogFont* from, nint* to) => Put(to, FontOf(*from));
        internal static GpFont FontOf(LogFont l)
        {
            var family = GpFamily.Find(FontSet.Installed, new string(l.Name)) ?? GpFamily.Any("Microsoft Sans Serif", "Arial");
            var style = (l.Weight >= 600 ? GpFamily.Bold : 0) | (l.Italic != 0 ? GpFamily.Italic : 0) | (l.Underline != 0 ? GpFamily.Underline : 0) | (l.StrikeOut != 0 ? GpFamily.Strikeout : 0);
            // Below 0 it is the height of the letters, above that of the whole line.
            var face = family.Of(style).Face;
            var size = l.Height < 0 ? -l.Height : l.Height == 0 ? 16 : l.Height * (float)face.UnitsPerEm / (face.Ascent + face.Descent);
            return new(family, size, style, 0);
        }
        public static void GdipCreateFontFromDC(nint dc, nint* to) => Put(to, (Handles.Find<Dc>(dc)?.Font ?? Gui.Font) is var f ? f with { Unit = 0, Size = f.Pixels(96) } : null!);

        public static void GdipCreateStringFormat(int flags, ushort language, nint* to) => Put(to, new GpFormat { Flags = flags, Language = language });
        public static void GdipStringFormatGetGenericDefault(nint* to) => Put(to, GpFormat.Usual.Clone());
        public static void GdipStringFormatGetGenericTypographic(nint* to) => Put(to, GpFormat.Typographic);
        public static void GdipCloneStringFormat(nint f, nint* to) => Put(to, Format(f).Clone());
        public static void GdipDeleteStringFormat(nint f) => Handles.Release(f);
        public static void GdipGetStringFormatFlags(nint f, int* to) => *to = Format(f).Flags;
        public static void GdipSetStringFormatFlags(nint f, int to) => Format(f).Flags = to;
        public static void GdipGetStringFormatAlign(nint f, int* to) => *to = Format(f).Align;
        public static void GdipSetStringFormatAlign(nint f, int to) => Format(f).Align = to;
        public static void GdipGetStringFormatLineAlign(nint f, int* to) => *to = Format(f).LineAlign;
        public static void GdipSetStringFormatLineAlign(nint f, int to) => Format(f).LineAlign = to;
        public static void GdipGetStringFormatTrimming(nint f, int* to) => *to = Format(f).Trimming;
        public static void GdipSetStringFormatTrimming(nint f, int to) => Format(f).Trimming = to;
        public static void GdipGetStringFormatHotkeyPrefix(nint f, int* to) => *to = Format(f).Hotkey;
        public static void GdipSetStringFormatHotkeyPrefix(nint f, int to) => Format(f).Hotkey = to;
        public static void GdipGetStringFormatDigitSubstitution(nint f, ushort* language, int* to) => (*language, *to) = (Format(f).DigitLanguage, Format(f).Digits);
        public static void GdipSetStringFormatDigitSubstitution(nint f, ushort language, int to) => (Format(f).DigitLanguage, Format(f).Digits) = (language, to);
        public static void GdipGetStringFormatTabStopCount(nint f, int* to) => *to = Format(f).Tabs.Length;
        public static void GdipGetStringFormatTabStops(nint f, int count, float* first, float* to) { *first = Format(f).FirstTab; Fill(to, Format(f).Tabs, count); }
        public static void GdipSetStringFormatTabStops(nint f, float first, int count, float* from) => (Format(f).FirstTab, Format(f).Tabs) = (first, Floats(from, count));
        public static void GdipGetStringFormatMeasurableCharacterRangeCount(nint f, int* to) => *to = Format(f).Ranges.Length;
        public static void GdipSetStringFormatMeasurableCharacterRanges(nint f, int count, int* ranges) => Format(f).Ranges = [.. Enumerable.Range(0, count).Select(i => (ranges[2 * i], ranges[2 * i + 1]))];

        private static string Text(char* s, int length) => length < 0 ? new string(s) : new string(s, 0, length);

        public static void GdipDrawString(nint g, char* s, int length, nint font, RectF* box, nint format, nint brush) => Canvas(g).Text(Text(s, length), FontOf(font), *box, Format(format), Brush(brush));
        public static void GdipMeasureString(nint g, char* s, int length, nint font, RectF* box, nint format, RectF* to, int* fitted, int* lines)
        {
            var (c, f) = (Canvas(g), Format(format));
            var vertical = (f.Flags & GpFormat.Vertical) != 0;
            var l = new TextLayout(Text(s, length), FontOf(font), c.EmOf(FontOf(font)), vertical ? new(0, 0, box->Height, box->Width) : *box, f);
            *to = vertical ? new(box->X, box->Y, l.Box.Height, l.Box.Width) : l.Box;
            if (fitted != null) *fitted = l.Fitted;
            if (lines != null) *lines = l.Lines;
        }
        public static void GdipMeasureCharacterRanges(nint g, char* s, int length, nint font, RectF* box, nint format, int count, nint* regions)
        {
            var f = Format(format);
            var l = new TextLayout(Text(s, length), FontOf(font), Canvas(g).EmOf(FontOf(font)), *box, f);
            for (var i = 0; i < count && i < f.Ranges.Length; i++) Region(regions[i]).Combine(new(l.Cover(f.Ranges[i].First, f.Ranges[i].Length)), GpRegion.Replace);
        }
        public static void GdipAddPathString(nint p, char* s, int length, nint family, int style, float em, RectF* box, nint format)
        {
            var l = new TextLayout(Text(s, length), new(FamilyOf(family), em, style, 0), em, *box, Format(format));
            using var o = l.Outline();
            Path(p).Append(o);
        }
    }
}
#endif

#if BUILD_MICROSOFT_WIN32_REGISTRY
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading;
using System;

namespace Microsoft.Win32
{
    using System.Security.AccessControl;
    using System.Security.Principal;
    using Microsoft.Win32.SafeHandles;
    using AppHost.Compat;

    public enum RegistryHive { ClassesRoot = unchecked((int)0x80000000), CurrentUser, LocalMachine, Users, PerformanceData, CurrentConfig }
    public enum RegistryValueKind { String = 1, ExpandString = 2, Binary = 3, DWord = 4, MultiString = 7, QWord = 11, Unknown = 0, None = -1 }
    public enum RegistryKeyPermissionCheck { Default, ReadSubTree, ReadWriteSubTree }
    [Flags] public enum RegistryOptions { None, Volatile }
    [Flags] public enum RegistryValueOptions { None, DoNotExpandEnvironmentNames }
    public enum RegistryView { Default = 0, Registry64 = 256, Registry32 = 512 }

    public static class Registry
    {
        public static readonly RegistryKey CurrentUser = RegistryKey.OpenBaseKey(RegistryHive.CurrentUser, RegistryView.Default);
        public static readonly RegistryKey LocalMachine = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Default);
        public static readonly RegistryKey ClassesRoot = RegistryKey.OpenBaseKey(RegistryHive.ClassesRoot, RegistryView.Default);
        public static readonly RegistryKey Users = RegistryKey.OpenBaseKey(RegistryHive.Users, RegistryView.Default);
        public static readonly RegistryKey PerformanceData = RegistryKey.OpenBaseKey(RegistryHive.PerformanceData, RegistryView.Default);
        public static readonly RegistryKey CurrentConfig = RegistryKey.OpenBaseKey(RegistryHive.CurrentConfig, RegistryView.Default);

        private static RegistryKey Split(string keyName, out string rest)
        {
            ArgumentNullException.ThrowIfNull(keyName);
            var at = keyName.IndexOf('\\');
            rest = at < 0 ? "" : keyName[(at + 1)..];
            return (at < 0 ? keyName : keyName[..at]).ToUpperInvariant() switch
            {
                "HKEY_CURRENT_USER" => CurrentUser, "HKEY_LOCAL_MACHINE" => LocalMachine, "HKEY_CLASSES_ROOT" => ClassesRoot,
                "HKEY_USERS" => Users, "HKEY_PERFORMANCE_DATA" => PerformanceData, "HKEY_CURRENT_CONFIG" => CurrentConfig,
                _ => throw new ArgumentException("Registry key name must start with a valid base key name.", nameof(keyName)),
            };
        }

        public static object? GetValue(string keyName, string? valueName, object? defaultValue)
        {
            using var k = Split(keyName, out var rest).OpenSubKey(rest);
            return k?.GetValue(valueName, defaultValue);
        }

        public static void SetValue(string keyName, string? valueName, object value) => SetValue(keyName, valueName, value, RegistryValueKind.Unknown);
        public static void SetValue(string keyName, string? valueName, object value, RegistryValueKind valueKind)
        {
            using var k = Split(keyName, out var rest).CreateSubKey(rest);
            k.SetValue(valueName, value, valueKind);
        }
    }

    public sealed class RegistryKey : MarshalByRefObject, IDisposable
    {
        private readonly Node _node;
        private readonly bool _isHive, _isWritable;
        private bool _isClosed;

        private RegistryKey(Node node, string name, RegistryView view, bool isWritable, bool isHive = false) => (_node, Name, View, _isWritable, _isHive) = (node, name, view, isWritable, isHive);

        public string Name { get; }
        public RegistryView View { get; }
        public override string ToString() => Name;

        /// <summary>Something is done with the key, and nobody else is at it meanwhile.</summary>
        private T Do<T>(Func<Node, T> what, bool changes = false)
        {
            ObjectDisposedException.ThrowIf(_isClosed, this);
            if (changes && !_isWritable) throw new UnauthorizedAccessException("Cannot write to the registry key.");
            lock (Store.Lock)
            {
                if (_node.IsDeleted) throw new IOException("Illegal operation attempted on a registry key that has been marked for deletion.");
                var result = what(_node);
                if (changes && !_node.IsVolatile) Store.Save();
                return result;
            }
        }

        private static string Clean(string subkey)
        {
            ArgumentNullException.ThrowIfNull(subkey);
            var parts = subkey.Split('\\', StringSplitOptions.RemoveEmptyEntries);
            if (parts.Any(p => p.Length > 255)) throw new ArgumentException("Registry key names should not be greater than 255 characters.", nameof(subkey));
            return string.Join('\\', parts);
        }

        private string Under(string subkey) => subkey.Length == 0 ? Name : Name + "\\" + subkey;

        // ------------------------------------------------------------ keys

        public static RegistryKey OpenBaseKey(RegistryHive hKey, RegistryView view)
        {
            var name = hKey switch
            {
                RegistryHive.ClassesRoot => "HKEY_CLASSES_ROOT", RegistryHive.CurrentUser => "HKEY_CURRENT_USER", RegistryHive.LocalMachine => "HKEY_LOCAL_MACHINE",
                RegistryHive.Users => "HKEY_USERS", RegistryHive.PerformanceData => "HKEY_PERFORMANCE_DATA", RegistryHive.CurrentConfig => "HKEY_CURRENT_CONFIG",
                _ => throw new ArgumentException("Registry HKEY was out of the legal range.", nameof(hKey)),
            };
            lock (Store.Lock) return new(Store.Hive(name), name, view, true, true);
        }

        public static RegistryKey OpenRemoteBaseKey(RegistryHive hKey, string machineName) => OpenRemoteBaseKey(hKey, machineName, RegistryView.Default);
        public static RegistryKey OpenRemoteBaseKey(RegistryHive hKey, string machineName, RegistryView view) =>
            machineName.Length == 0 ? OpenBaseKey(hKey, view) : throw new IOException("The network path was not found.");

        public RegistryKey? OpenSubKey(string name) => OpenSubKey(name, false);
        public RegistryKey? OpenSubKey(string name, bool writable)
        {
            name = Clean(name);
            return Do(n => n.Find(name)) is { } k ? new(k, Under(name), View, writable) : null;
        }
        public RegistryKey? OpenSubKey(string name, RegistryKeyPermissionCheck permissionCheck) => OpenSubKey(name, IsWritable(permissionCheck));
        public RegistryKey? OpenSubKey(string name, RegistryRights rights) => OpenSubKey(name, (rights & (RegistryRights.SetValue | RegistryRights.CreateSubKey)) != 0);
        public RegistryKey? OpenSubKey(string name, RegistryKeyPermissionCheck permissionCheck, RegistryRights rights) => OpenSubKey(name, rights);
        private bool IsWritable(RegistryKeyPermissionCheck check) => check == RegistryKeyPermissionCheck.Default ? _isWritable : check == RegistryKeyPermissionCheck.ReadWriteSubTree;

        public RegistryKey CreateSubKey(string subkey) => CreateSubKey(subkey, _isWritable);
        public RegistryKey CreateSubKey(string subkey, bool writable) => CreateSubKey(subkey, writable, RegistryOptions.None);
        public RegistryKey CreateSubKey(string subkey, bool writable, RegistryOptions options)
        {
            subkey = Clean(subkey);
            // One that is there already is only opened, whatever the rights are.
            if (Do(n => n.Find(subkey)) is { } there) return new(there, Under(subkey), View, writable);
            return new(Do(n => n.Make(subkey, n.IsVolatile || options.HasFlag(RegistryOptions.Volatile)), true), Under(subkey), View, writable);
        }
        public RegistryKey CreateSubKey(string subkey, RegistryKeyPermissionCheck permissionCheck) => CreateSubKey(subkey, IsWritable(permissionCheck));
        public RegistryKey CreateSubKey(string subkey, RegistryKeyPermissionCheck permissionCheck, RegistryOptions options) => CreateSubKey(subkey, IsWritable(permissionCheck), options);
        public RegistryKey CreateSubKey(string subkey, RegistryKeyPermissionCheck permissionCheck, RegistrySecurity? registrySecurity) => CreateSubKey(subkey, IsWritable(permissionCheck));
        public RegistryKey CreateSubKey(string subkey, RegistryKeyPermissionCheck permissionCheck, RegistryOptions registryOptions, RegistrySecurity? registrySecurity) => CreateSubKey(subkey, IsWritable(permissionCheck), registryOptions);

        public void DeleteSubKey(string subkey) => DeleteSubKey(subkey, true);
        public void DeleteSubKey(string subkey, bool throwOnMissingSubKey) => Delete(subkey, throwOnMissingSubKey, false);
        public void DeleteSubKeyTree(string subkey) => DeleteSubKeyTree(subkey, true);
        public void DeleteSubKeyTree(string subkey, bool throwOnMissingSubKey) => Delete(subkey, throwOnMissingSubKey, true);

        private void Delete(string subkey, bool isWanted, bool withAll)
        {
            subkey = Clean(subkey);
            if (subkey.Length == 0) throw new ArgumentException("Cannot delete a registry hive's subtree.", nameof(subkey));
            Do(n =>
            {
                var at = subkey.LastIndexOf('\\');
                var parent = at < 0 ? n : n.Find(subkey[..at]);
                if (parent == null || !parent.Keys.TryGetValue(subkey[(at + 1)..], out var k))
                    return isWanted ? throw new ArgumentException("Cannot delete a subkey tree because the subkey does not exist.") : false;
                if (!withAll && k.Keys.Count > 0) throw new InvalidOperationException("Registry key has subkeys and recursive removes are not supported by this method.");
                Forget(k);
                return parent.Keys.Remove(subkey[(at + 1)..]);
            }, true);
            static void Forget(Node n) { n.IsDeleted = true; foreach (var k in n.Keys.Values) Forget(k); }
        }

        public int SubKeyCount => Do(n => n.Keys.Count);
        public string[] GetSubKeyNames() => Do(n => n.Keys.Keys.ToArray());

        // ------------------------------------------------------------ values

        public int ValueCount => Do(n => n.Values.Count);
        public string[] GetValueNames() => Do(n => n.Values.Keys.ToArray());
        public object? GetValue(string? name) => GetValue(name, null);
        public object? GetValue(string? name, object? defaultValue) => GetValue(name, defaultValue, RegistryValueOptions.None);
        public object? GetValue(string? name, object? defaultValue, RegistryValueOptions options) => Do(n => !n.Values.TryGetValue(name ?? "", out var v) ? defaultValue : v switch
        {
            (RegistryValueKind.ExpandString, string s) when !options.HasFlag(RegistryValueOptions.DoNotExpandEnvironmentNames) => Environment.ExpandEnvironmentVariables(s),
            // What the caller does with it stays with the caller.
            (_, Array a) => a.Clone(),
            _ => v.Value,
        });

        public RegistryValueKind GetValueKind(string? name) => Do(n => n.Values.TryGetValue(name ?? "", out var v) ? v.Kind : throw new IOException("The specified registry key does not exist."));

        public void SetValue(string? name, object value) => SetValue(name, value, RegistryValueKind.Unknown);
        public void SetValue(string? name, object value, RegistryValueKind valueKind)
        {
            ArgumentNullException.ThrowIfNull(value);
            if (name is { Length: > 16383 }) throw new ArgumentException("Registry value names should not be greater than 16,383 characters.", nameof(name));
            if (!Enum.IsDefined(valueKind)) throw new ArgumentException("The specified RegistryValueKind is an invalid value.", nameof(valueKind));
            if (valueKind == RegistryValueKind.Unknown) valueKind = value switch
            {
                int => RegistryValueKind.DWord,
                byte[] => RegistryValueKind.Binary,
                string[] => RegistryValueKind.MultiString,
                Array => throw new ArgumentException($"RegistryKey.SetValue does not support arrays of type '{value.GetType().Name}'. Only Byte[] and String[] are supported."),
                _ => RegistryValueKind.String,
            };
            object kept;
            try
            {
                kept = valueKind switch
                {
                    RegistryValueKind.DWord => Convert.ToInt32(value, CultureInfo.InvariantCulture),
                    RegistryValueKind.QWord => Convert.ToInt64(value, CultureInfo.InvariantCulture),
                    RegistryValueKind.String or RegistryValueKind.ExpandString => value.ToString() ?? "",
                    RegistryValueKind.MultiString => ((string[])value).Contains(null) ? throw new ArgumentException("RegistryKey.SetValue does not allow a String[] that contains a null String reference.") : ((string[])value).Clone(),
                    _ => ((byte[])value).Clone(),
                };
            }
            catch (Exception e) when (e is OverflowException or InvalidOperationException or FormatException or InvalidCastException)
            {
                throw new ArgumentException("The type of the value object did not match the specified RegistryValueKind or the object could not be properly converted.", e);
            }
            Do(n => { n.Values[name ?? ""] = (valueKind, kept); return true; }, true);
        }

        public void DeleteValue(string name) => DeleteValue(name, true);
        public void DeleteValue(string name, bool throwOnMissingValue) => Do(n => n.Values.Remove(name ?? "") || !throwOnMissingValue ? true : throw new ArgumentException("No value exists with that name."), true);

        // ------------------------------------------------------------ the rest

        // Everything is written already.
        public void Flush() { }
        // The great ones stay open for all.
        public void Close() => _isClosed = !_isHive;
        public void Dispose() => Close();

        public SafeRegistryHandle Handle => throw new PlatformNotSupportedException("A registry key has a handle on Windows only.");
        public static RegistryKey FromHandle(SafeRegistryHandle handle) => FromHandle(handle, RegistryView.Default);
        public static RegistryKey FromHandle(SafeRegistryHandle handle, RegistryView view) => throw new PlatformNotSupportedException("A registry key has a handle on Windows only.");
        public RegistrySecurity GetAccessControl() => new();
        public RegistrySecurity GetAccessControl(AccessControlSections includeSections) => new();
        public void SetAccessControl(RegistrySecurity registrySecurity) => throw new PlatformNotSupportedException("The rights to registry keys are there on Windows only.");
    }
}

namespace Microsoft.Win32.SafeHandles
{
    using System.Security.AccessControl;
    using System.Security.Principal;
    using Microsoft.Win32.SafeHandles;
    using AppHost.Compat;

    public sealed class SafeRegistryHandle : SafeHandleZeroOrMinusOneIsInvalid
    {
        public SafeRegistryHandle() : base(false) { }
        public SafeRegistryHandle(IntPtr preexistingHandle, bool ownsHandle) : base(false) => SetHandle(preexistingHandle);
        protected override bool ReleaseHandle() => true;
    }
}

// Only for the names: .NET has no rights of the Windows kind elsewhere, and refuses to make them.
namespace System.Security.AccessControl
{
    using System.Security.AccessControl;
    using System.Security.Principal;
    using Microsoft.Win32.SafeHandles;
    using AppHost.Compat;

    [Flags]
    public enum RegistryRights
    {
        QueryValues = 1, SetValue = 2, CreateSubKey = 4, EnumerateSubKeys = 8, Notify = 16, CreateLink = 32, ReadKey = 0x20019, ExecuteKey = ReadKey, WriteKey = 0x20006,
        Delete = 0x10000, ReadPermissions = 0x20000, ChangePermissions = 0x40000, TakeOwnership = 0x80000, FullControl = 0xF003F,
    }

    public sealed class RegistryAccessRule(IdentityReference identity, RegistryRights registryRights, InheritanceFlags inheritanceFlags, PropagationFlags propagationFlags, AccessControlType type)
        : AccessRule(identity, (int)registryRights, false, inheritanceFlags, propagationFlags, type)
    {
        public RegistryAccessRule(IdentityReference identity, RegistryRights registryRights, AccessControlType type) : this(identity, registryRights, InheritanceFlags.None, PropagationFlags.None, type) { }
        public RegistryAccessRule(string identity, RegistryRights registryRights, AccessControlType type) : this(new NTAccount(identity), registryRights, type) { }
        public RegistryAccessRule(string identity, RegistryRights registryRights, InheritanceFlags inheritanceFlags, PropagationFlags propagationFlags, AccessControlType type) : this(new NTAccount(identity), registryRights, inheritanceFlags, propagationFlags, type) { }
        public RegistryRights RegistryRights => (RegistryRights)AccessMask;
    }

    public sealed class RegistryAuditRule(IdentityReference identity, RegistryRights registryRights, InheritanceFlags inheritanceFlags, PropagationFlags propagationFlags, AuditFlags flags)
        : AuditRule(identity, (int)registryRights, false, inheritanceFlags, propagationFlags, flags)
    {
        public RegistryAuditRule(string identity, RegistryRights registryRights, InheritanceFlags inheritanceFlags, PropagationFlags propagationFlags, AuditFlags flags) : this(new NTAccount(identity), registryRights, inheritanceFlags, propagationFlags, flags) { }
        public RegistryRights RegistryRights => (RegistryRights)AccessMask;
    }

    public sealed class RegistrySecurity() : NativeObjectSecurity(true, ResourceType.RegistryKey)
    {
        public override Type AccessRightType => typeof(RegistryRights);
        public override Type AccessRuleType => typeof(RegistryAccessRule);
        public override Type AuditRuleType => typeof(RegistryAuditRule);
        public override AccessRule AccessRuleFactory(IdentityReference identityReference, int accessMask, bool isInherited, InheritanceFlags inheritanceFlags, PropagationFlags propagationFlags, AccessControlType type) => new RegistryAccessRule(identityReference, (RegistryRights)accessMask, inheritanceFlags, propagationFlags, type);
        public override AuditRule AuditRuleFactory(IdentityReference identityReference, int accessMask, bool isInherited, InheritanceFlags inheritanceFlags, PropagationFlags propagationFlags, AuditFlags flags) => new RegistryAuditRule(identityReference, (RegistryRights)accessMask, inheritanceFlags, propagationFlags, flags);
        public void AddAccessRule(RegistryAccessRule rule) => base.AddAccessRule(rule);
        public void SetAccessRule(RegistryAccessRule rule) => base.SetAccessRule(rule);
        public void ResetAccessRule(RegistryAccessRule rule) => base.ResetAccessRule(rule);
        public bool RemoveAccessRule(RegistryAccessRule rule) => base.RemoveAccessRule(rule);
        public void AddAuditRule(RegistryAuditRule rule) => base.AddAuditRule(rule);
    }
}

namespace AppHost.Compat
{
    using System.Text.Json;
    using Microsoft.Win32;

    /// <summary>One key with its values and the keys in it.</summary>
    internal sealed class Node
    {
        public readonly SortedDictionary<string, Node> Keys = new(StringComparer.OrdinalIgnoreCase);
        public readonly SortedDictionary<string, (RegistryValueKind Kind, object Value)> Values = new(StringComparer.OrdinalIgnoreCase);
        /// <summary>Is gone when the program ends.</summary>
        public bool IsVolatile;
        public bool IsDeleted;

        public Node? Find(string path)
        {
            var n = this;
            foreach (var part in path.Split('\\', StringSplitOptions.RemoveEmptyEntries)) if (!n.Keys.TryGetValue(part, out n)) return null;
            return n;
        }

        public Node Make(string path, bool isVolatile = false)
        {
            var n = this;
            foreach (var part in path.Split('\\', StringSplitOptions.RemoveEmptyEntries))
            {
                if (!n.Keys.TryGetValue(part, out var next)) n.Keys[part] = next = new() { IsVolatile = isVolatile };
                n = next;
            }
            return n;
        }
    }

    /// <summary>
    /// The registry of a computer that has none: a file of the user. It is written after each change. Two programs at the same time
    /// do not see each other's changes, and the later one wins.
    /// </summary>
    internal static class Store
    {
        public static readonly Lock Lock = new();
        private static readonly Node Root = Load();
        private static string File => AppContext.GetData("AppHost.Registry") as string
            ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData, Environment.SpecialFolderOption.DoNotVerify), "AppHost", "registry.json");

        public static Node Hive(string name) => name == "HKEY_CLASSES_ROOT" ? Root.Make("HKEY_LOCAL_MACHINE\\SOFTWARE\\Classes") : Root.Make(name);

        private static Node Load()
        {
            var root = new Node();
            try
            {
                if (System.IO.File.Exists(File))
                {
                    using var text = JsonDocument.Parse(System.IO.File.ReadAllBytes(File));
                    Read(text.RootElement, root);
                }
            }
            catch (Exception e) when (e is FileNotFoundException or DirectoryNotFoundException) { }
            catch (Exception e) when (e is JsonException or InvalidOperationException or FormatException)
            {
                // Somebody has been at it. It is kept, so that it can be mended.
                System.IO.File.Copy(File, File + ".broken", true);
                root = new();
            }
            // Programs look here for the version of .NET Framework. They get the abilities of 4.8. Only this one key is gone
            // when the program ends. The keys around it stay, and with them what apps keep for the whole computer.
            var net = root.Make("HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\NET Framework Setup\\NDP\\v4").Make("Full", true);
            (net.Values["Release"], net.Values["Version"], net.Values["Install"]) = ((RegistryValueKind.DWord, 528040), (RegistryValueKind.String, "4.8.03752"), (RegistryValueKind.DWord, 1));
            return root;
        }

        private static void Read(JsonElement from, Node to)
        {
            if (from.TryGetProperty("values", out var values))
                foreach (var v in values.EnumerateObject())
                {
                    var kind = Enum.Parse<RegistryValueKind>(v.Value[0].GetString()!);
                    var x = v.Value[1];
                    to.Values[v.Name] = (kind, kind switch
                    {
                        RegistryValueKind.DWord => x.GetInt32(),
                        RegistryValueKind.QWord => x.GetInt64(),
                        RegistryValueKind.String or RegistryValueKind.ExpandString => x.GetString()!,
                        RegistryValueKind.MultiString => x.EnumerateArray().Select(s => s.GetString()!).ToArray(),
                        _ => x.GetBytesFromBase64(),
                    });
                }
            if (from.TryGetProperty("keys", out var keys)) foreach (var k in keys.EnumerateObject()) Read(k.Value, to.Keys[k.Name] = new());
        }

        public static void Save()
        {
            Directory.CreateDirectory(Path.GetDirectoryName(File)!);
            var next = $"{File}.{Environment.ProcessId}";
            using (var f = System.IO.File.Create(next))
            using (var w = new Utf8JsonWriter(f, new() { Indented = true })) Write(w, Root);
            System.IO.File.Move(next, File, true);
        }

        private static void Write(Utf8JsonWriter w, Node n)
        {
            w.WriteStartObject();
            if (n.Values.Count > 0)
            {
                w.WriteStartObject("values");
                foreach (var (name, (kind, value)) in n.Values)
                {
                    w.WriteStartArray(name);
                    w.WriteStringValue(kind.ToString());
                    switch (value)
                    {
                        case int i: w.WriteNumberValue(i); break;
                        case long l: w.WriteNumberValue(l); break;
                        case string s: w.WriteStringValue(s); break;
                        case string[] all:
                            w.WriteStartArray();
                            foreach (var s in all) w.WriteStringValue(s);
                            w.WriteEndArray();
                            break;
                        case byte[] b: w.WriteBase64StringValue(b); break;
                    }
                    w.WriteEndArray();
                }
                w.WriteEndObject();
            }
            if (n.Keys.Values.Any(k => !k.IsVolatile || k.Keys.Count > 0))
            {
                w.WriteStartObject("keys");
                foreach (var (name, k) in n.Keys)
                    if (!k.IsVolatile) { w.WritePropertyName(name); Write(w, k); }
                w.WriteEndObject();
            }
            w.WriteEndObject();
        }
    }
}
#endif

#if BUILD_SYSTEM
extern alias real;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.CompilerServices;
using System;

#nullable enable

namespace Microsoft.CSharp
{
    using System.CodeDom.Compiler;
    using System.Diagnostics;
    using System.Reflection;
    using System.Runtime.Loader;
    using Microsoft.CodeAnalysis;
    using Microsoft.CodeAnalysis.CSharp;

    /// <summary>Compiles C# while an app runs. .NET only writes code here and does not compile it: the compiler itself does.</summary>
    public class CSharpCodeProvider : real::Microsoft.CSharp.CSharpCodeProvider
    {
        public CSharpCodeProvider() { }
        public CSharpCodeProvider(IDictionary<string, string> providerOptions) : base(providerOptions) { }

        public override CompilerResults CompileAssemblyFromFile(CompilerParameters options, params string[] fileNames) =>
            Compile(options, [.. fileNames.Select(f => (File.ReadAllText(f), f))]);

        public override CompilerResults CompileAssemblyFromSource(CompilerParameters options, params string[] sources) => Compile(options, [.. sources.Select(s => (s, ""))]);

        private static CompilerResults Compile(CompilerParameters options, (string Text, string File)[] sources)
        {
            var asking = Asking();
            var name = options.OutputAssembly is { Length: > 0 } o ? Path.GetFileNameWithoutExtension(o) : "made-" + Guid.NewGuid().ToString("N")[..8];
            var kind = options.GenerateExecutable ? OutputKind.ConsoleApplication : OutputKind.DynamicallyLinkedLibrary;
            var made = CSharpCompilation.Create(name, sources.Select(s => CSharpSyntaxTree.ParseText(s.Text, path: s.File)), References(options, asking),
                new CSharpCompilationOptions(kind, mainTypeName: string.IsNullOrEmpty(options.MainClass) ? null : options.MainClass, optimizationLevel: options.IncludeDebugInformation ? OptimizationLevel.Debug : OptimizationLevel.Release));
            using var to = new MemoryStream();
            var emitted = made.Emit(to);
            var results = new CompilerResults(options.TempFiles) { NativeCompilerReturnValue = emitted.Success ? 0 : 1 };
            foreach (var d in emitted.Diagnostics.Where(d => d.Severity >= DiagnosticSeverity.Warning))
            {
                var at = d.Location.GetLineSpan();
                results.Errors.Add(new CompilerError(at.Path ?? "", at.StartLinePosition.Line + 1, at.StartLinePosition.Character + 1, d.Id, d.GetMessage()) { IsWarning = d.Severity == DiagnosticSeverity.Warning });
                results.Output.Add(d.ToString());
            }
            if (!emitted.Success) return results;
            if (!options.GenerateInMemory)
            {
                results.PathToAssembly = options.OutputAssembly is { Length: > 0 } wanted ? wanted : Path.Combine(Path.GetTempPath(), name + (options.GenerateExecutable ? ".exe" : ".dll"));
                File.WriteAllBytes(results.PathToAssembly, to.ToArray());
            }
            to.Position = 0;
            // It belongs to the app: it may use what that has brought along.
            results.CompiledAssembly = asking.LoadFromStream(to);
            return results;
        }

        private static IEnumerable<MetadataReference> References(CompilerParameters options, AssemblyLoadContext asking)
        {
            var all = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            foreach (var f in ((string?)AppContext.GetData("TRUSTED_PLATFORM_ASSEMBLIES") ?? "").Split(Path.PathSeparator)) if (f.Length > 0) all.TryAdd(Path.GetFileName(f), f);
            foreach (var r in options.ReferencedAssemblies.Cast<string>())
            {
                // "System.dll" and the like are there already; others are said by their path, or lie beside the app.
                if (all.ContainsKey(Path.GetFileName(r))) continue;
                if ((File.Exists(r) ? Path.GetFullPath(r) : asking.Assemblies.FirstOrDefault(a => string.Equals(Path.GetFileName(a.Location), Path.GetFileName(r), StringComparison.OrdinalIgnoreCase))?.Location) is { Length: > 0 } f) all[Path.GetFileName(r)] = f;
            }
            foreach (var f in all.Values)
            {
                MetadataReference? m = null;
                try { m = MetadataReference.CreateFromFile(f); }
                catch (IOException) { }
                if (m != null) yield return m;
            }
        }

        /// <summary>Where the code that calls us was loaded.</summary>
        private static AssemblyLoadContext Asking()
        {
            var own = AssemblyLoadContext.GetLoadContext(typeof(CSharpCodeProvider).Assembly);
            foreach (var f in new StackTrace().GetFrames())
                if (f.GetMethod()?.DeclaringType?.Assembly is { } a && AssemblyLoadContext.GetLoadContext(a) is { } c && c != own && c != AssemblyLoadContext.Default) return c;
            return AssemblyLoadContext.Default;
        }
    }
}

#nullable restore

#nullable enable

namespace System.Diagnostics
{
    using System.Reflection;
    using System.Security;
    using Real = real::System.Diagnostics.Process;

    /// <summary>A process, but one that opens links, folders and documents too when an app only says their name, as it was with .NET Framework.</summary>
    public class Process : Real
    {
        public new bool Start()
        {
            Fit(StartInfo);
            if (Portable.Windows.Host.RouteStart(StartInfo)) return false;
            return base.Start();
        }

        public static new Process? Start(ProcessStartInfo startInfo)
        {
            var p = new Process { StartInfo = startInfo ?? throw new ArgumentNullException(nameof(startInfo)) };
            return p.Start() ? p : null;
        }

        public static new Process? Start(string fileName) => Start(new ProcessStartInfo(fileName));
        public static new Process? Start(string fileName, string arguments) => Start(new ProcessStartInfo(fileName, arguments));
        public static new Process? Start(string fileName, string userName, SecureString password, string domain) => Start(fileName, "", userName, password, domain);
        public static new Process? Start(string fileName, string arguments, string userName, SecureString password, string domain) =>
            Start(new ProcessStartInfo(fileName, arguments) { UserName = userName, Password = password, Domain = domain });

        public static new Process GetCurrentProcess() => Of(Real.GetCurrentProcess());
        public static new Process GetProcessById(int processId) => Of(Real.GetProcessById(processId));
        public static new Process GetProcessById(int processId, string machineName) => Of(Real.GetProcessById(processId, machineName));
        public static new Process[] GetProcesses() => [.. Real.GetProcesses().Select(Of)];
        public static new Process[] GetProcesses(string machineName) => [.. Real.GetProcesses(machineName).Select(Of)];
        public static new Process[] GetProcessesByName(string? processName) => [.. Real.GetProcessesByName(processName).Select(Of)];
        public static new Process[] GetProcessesByName(string? processName, string machineName) => [.. Real.GetProcessesByName(processName, machineName).Select(Of)];

        private static readonly ConstructorInfo? Known = typeof(Real).GetConstructors(BindingFlags.Instance | BindingFlags.NonPublic)
            .FirstOrDefault(c => c.GetParameters() is [{ ParameterType: var a }, { ParameterType: var b }, { ParameterType: var i }, _] && a == typeof(string) && b == typeof(bool) && i == typeof(int));

        /// <summary>The same process as an object of this class. The way to one that runs already is not public.</summary>
        private static Process Of(Real p)
        {
            if (Known == null) throw new PlatformNotSupportedException("This .NET has another Process than the one that apps were tried with.");
            using (p)
            {
                var own = (Process)RuntimeHelpers.GetUninitializedObject(typeof(Process));
                Known.Invoke(own, [p.MachineName, p.MachineName != ".", p.Id, null]);
                return own;
            }
        }

        /// <summary>Leaves to the system what is no program. An app that wants to read what a program writes means a program.</summary>
        private static void Fit(ProcessStartInfo i)
        {
            if (i.UseShellExecute || i.RedirectStandardError || i.RedirectStandardInput || i.RedirectStandardOutput || !string.IsNullOrEmpty(i.UserName)) return;
            var f = i.FileName;
            var isLink = Uri.TryCreate(f, UriKind.Absolute, out var uri) && !uri.IsFile;
            if (isLink || Directory.Exists(f) || File.Exists(f) && !Portable.Windows.Host.IsProgram(f)) i.UseShellExecute = true;
        }

    }
}

#nullable restore

namespace Microsoft.Win32
{
    using Real = real::Microsoft.Win32.SystemEvents;

    /// <summary>What Windows tells every program. Anywhere else nobody says anything, where .NET throws.</summary>
    public sealed class SystemEvents
    {
        private SystemEvents() { }

        public static event EventHandler DisplaySettingsChanged { add { if (Is) Real.DisplaySettingsChanged += value; } remove { if (Is) Real.DisplaySettingsChanged -= value; } }
        public static event EventHandler DisplaySettingsChanging { add { if (Is) Real.DisplaySettingsChanging += value; } remove { if (Is) Real.DisplaySettingsChanging -= value; } }
        public static event EventHandler EventsThreadShutdown { add { if (Is) Real.EventsThreadShutdown += value; } remove { if (Is) Real.EventsThreadShutdown -= value; } }
        public static event EventHandler InstalledFontsChanged { add { if (Is) Real.InstalledFontsChanged += value; } remove { if (Is) Real.InstalledFontsChanged -= value; } }
        public static event EventHandler LowMemory { add { if (Is) Real.LowMemory += value; } remove { if (Is) Real.LowMemory -= value; } }
        public static event EventHandler PaletteChanged { add { if (Is) Real.PaletteChanged += value; } remove { if (Is) Real.PaletteChanged -= value; } }
        public static event PowerModeChangedEventHandler PowerModeChanged { add { if (Is) Real.PowerModeChanged += value; } remove { if (Is) Real.PowerModeChanged -= value; } }
        public static event SessionEndedEventHandler SessionEnded { add { if (Is) Real.SessionEnded += value; } remove { if (Is) Real.SessionEnded -= value; } }
        public static event SessionEndingEventHandler SessionEnding { add { if (Is) Real.SessionEnding += value; } remove { if (Is) Real.SessionEnding -= value; } }
        public static event SessionSwitchEventHandler SessionSwitch { add { if (Is) Real.SessionSwitch += value; } remove { if (Is) Real.SessionSwitch -= value; } }
        public static event EventHandler TimeChanged { add { if (Is) Real.TimeChanged += value; } remove { if (Is) Real.TimeChanged -= value; } }
        public static event TimerElapsedEventHandler TimerElapsed { add { if (Is) Real.TimerElapsed += value; } remove { if (Is) Real.TimerElapsed -= value; } }
        public static event UserPreferenceChangedEventHandler UserPreferenceChanged { add { if (Is) Real.UserPreferenceChanged += value; } remove { if (Is) Real.UserPreferenceChanged -= value; } }
        public static event UserPreferenceChangingEventHandler UserPreferenceChanging { add { if (Is) Real.UserPreferenceChanging += value; } remove { if (Is) Real.UserPreferenceChanging -= value; } }

        private static bool Is => OperatingSystem.IsWindows();

        public static IntPtr CreateTimer(int interval) => Is ? Real.CreateTimer(interval) : IntPtr.Zero;
        public static void KillTimer(IntPtr timerId) { if (Is) Real.KillTimer(timerId); }
        public static void InvokeOnEventsThread(Delegate method) { if (Is) Real.InvokeOnEventsThread(method); else method.DynamicInvoke(); }
    }
}
#endif

#if BUILD_SYSTEM_DRAWING
using System.Drawing.Design;
using System.Runtime.CompilerServices;
[assembly: TypeForwardedTo(typeof(UITypeEditor))]
[assembly: TypeForwardedTo(typeof(UITypeEditorEditStyle))]
[assembly: TypeForwardedTo(typeof(PaintValueEventArgs))]

// In .NET these stand beside Windows Forms. An app for .NET Framework looks for them here.
#endif

#if BUILD_SYSTEM_SERVICEMODEL
extern alias real;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using System.Threading;

// What a service is made of. Microsoft's packages for .NET have this for clients only.
namespace System.ServiceModel
{
    using System.Collections.ObjectModel;
    using System.Reflection;
    using System.ServiceModel.Channels;
    using System.ServiceModel.Dispatcher;

    /// <summary>How a service works with its callers. Names that are here without an effect say so.</summary>
    [AttributeUsage(AttributeTargets.Class)]
    public sealed class ServiceBehaviorAttribute : Attribute, Description.IServiceBehavior
    {
        public InstanceContextMode InstanceContextMode { get; set; } = InstanceContextMode.PerSession;
        public ConcurrencyMode ConcurrencyMode { get; set; } = ConcurrencyMode.Single;
        public bool IncludeExceptionDetailInFaults { get; set; }
        /// <summary>The operations run where the host was opened, as in the thread of a window.</summary>
        public bool UseSynchronizationContext { get; set; } = true;
        public string? Name { get; set; }
        public string? Namespace { get; set; }
        public string? ConfigurationName { get; set; }
        // Without an effect.
        public AddressFilterMode AddressFilterMode { get; set; }
        public bool AutomaticSessionShutdown { get; set; } = true;
        public bool EnsureOrderedDispatch { get; set; }
        public bool IgnoreExtensionDataObject { get; set; }
        public int MaxItemsInObjectGraph { get; set; } = int.MaxValue;
        public bool ReleaseServiceInstanceOnTransactionComplete { get; set; } = true;
        public bool TransactionAutoCompleteOnSessionClose { get; set; }
        public string? TransactionTimeout { get; set; }
        public bool ValidateMustUnderstand { get; set; } = true;

        void Description.IServiceBehavior.Validate(Description.ServiceDescription serviceDescription, ServiceHostBase serviceHostBase) { }
        void Description.IServiceBehavior.AddBindingParameters(Description.ServiceDescription serviceDescription, ServiceHostBase serviceHostBase, Collection<Description.ServiceEndpoint> endpoints, BindingParameterCollection bindingParameters) { }
        void Description.IServiceBehavior.ApplyDispatchBehavior(Description.ServiceDescription serviceDescription, ServiceHostBase serviceHostBase) { }
    }

    public enum AddressFilterMode { Exact, Prefix, Any }
}

namespace System.ServiceModel.Description
{
    using System.Collections.ObjectModel;
    using System.Reflection;
    using System.ServiceModel.Channels;
    using System.ServiceModel.Dispatcher;

    public interface IServiceBehavior
    {
        void Validate(ServiceDescription serviceDescription, ServiceHostBase serviceHostBase);
        void AddBindingParameters(ServiceDescription serviceDescription, ServiceHostBase serviceHostBase, Collection<ServiceEndpoint> endpoints, BindingParameterCollection bindingParameters);
        void ApplyDispatchBehavior(ServiceDescription serviceDescription, ServiceHostBase serviceHostBase);
    }

    public class ServiceDebugBehavior : IServiceBehavior
    {
        public bool IncludeExceptionDetailInFaults { get; set; }
        /// <summary>The page that a browser gets.</summary>
        public bool HttpHelpPageEnabled { get; set; } = true;
        public bool HttpsHelpPageEnabled { get; set; } = true;
        public Uri? HttpHelpPageUrl { get; set; }
        public Uri? HttpsHelpPageUrl { get; set; }
        void IServiceBehavior.Validate(ServiceDescription serviceDescription, ServiceHostBase serviceHostBase) { }
        void IServiceBehavior.AddBindingParameters(ServiceDescription serviceDescription, ServiceHostBase serviceHostBase, Collection<ServiceEndpoint> endpoints, BindingParameterCollection bindingParameters) { }
        void IServiceBehavior.ApplyDispatchBehavior(ServiceDescription serviceDescription, ServiceHostBase serviceHostBase) { }
    }

    public class ServiceEndpointCollection : Collection<ServiceEndpoint>
    {
        internal ServiceEndpointCollection() { }
        public ServiceEndpoint? Find(Type contractType) => this.FirstOrDefault(e => e.Contract.ContractType == contractType);
        public ServiceEndpoint? Find(Uri address) => this.FirstOrDefault(e => e.Address?.Uri == address);
        public Collection<ServiceEndpoint> FindAll(Type contractType) => new([.. this.Where(e => e.Contract.ContractType == contractType)]);
    }

    public class ServiceDescription
    {
        public ServiceDescription() { }
        public ServiceDescription(IEnumerable<ServiceEndpoint> endpoints) { foreach (var e in endpoints) Endpoints.Add(e); }

        public string Name { get; set; } = "";
        public string Namespace { get; set; } = "http://tempuri.org/";
        public string ConfigurationName { get; set; } = "";
        public Type? ServiceType { get; set; }
        public KeyedByTypeCollection<IServiceBehavior> Behaviors { get; } = [];
        public ServiceEndpointCollection Endpoints { get; } = [];

        public static ServiceDescription GetService(Type serviceType)
        {
            ArgumentNullException.ThrowIfNull(serviceType);
            if (!serviceType.IsClass) throw new ArgumentException($"{serviceType} is no class.", nameof(serviceType));
            var d = new ServiceDescription { ServiceType = serviceType, Name = serviceType.Name, ConfigurationName = serviceType.FullName ?? serviceType.Name };
            // First what the class says of itself, then what each service has.
            foreach (var b in serviceType.GetCustomAttributes(true).OfType<IServiceBehavior>()) d.Behaviors.Add(b);
            if (d.Behaviors.Find<ServiceBehaviorAttribute>() is not { } own) d.Behaviors.Insert(0, own = new());
            if (!d.Behaviors.Contains(typeof(ServiceDebugBehavior))) d.Behaviors.Add(new ServiceDebugBehavior());
            (d.Name, d.Namespace, d.ConfigurationName) = (own.Name ?? d.Name, own.Namespace ?? d.Namespace, own.ConfigurationName ?? d.ConfigurationName);
            return d;
        }

        public static ServiceDescription GetService(object serviceImplementation) => GetService((serviceImplementation ?? throw new ArgumentNullException(nameof(serviceImplementation))).GetType());
    }
}

namespace System.ServiceModel.Dispatcher
{
    using System.Collections.ObjectModel;
    using System.Reflection;
    using System.ServiceModel.Channels;
    using System.ServiceModel.Dispatcher;

    public class ChannelDispatcherCollection : SynchronizedCollection<ChannelDispatcherBase>
    {
        internal ChannelDispatcherCollection() { }
    }
}

namespace System.ServiceModel
{
    using System.Net;
    using System.Net.Security;
    using System.ServiceModel.Channels;

    /// <summary>
    /// One connection over a pipe or TCP, as the open specification MC-NMF describes it: first the caller says whom he wants and how he
    /// writes, then messages go to and fro, each with its length in front.
    /// </summary>
    /// <param name="find">Who answers for the address that the caller wants.</param>
    internal sealed class Connection(Stream stream, Func<Uri, OverStream?> find, CancellationToken cancel)
    {
        private enum Record : byte { Version, Mode, Via, KnownEncoding, OtherEncoding, Unsized, Sized, End, Fault, Upgrade, UpgradeAnswer, PreambleAnswer, PreambleEnd }

        private static readonly BufferManager Buffers = BufferManager.CreateBufferManager(1 << 20, 1 << 16);
        private const string Faults = "http://schemas.microsoft.com/ws/2006/05/framing/faults/";
        private readonly SemaphoreSlim _writing = new(1, 1);
        private Stream _stream = stream;

        private sealed class Refused(string fault) : Exception { public string Fault => fault; }

        public async Task Serve()
        {
            // The caller may keep the connection for later.
            try { while (await One().ConfigureAwait(false)) { } }
            catch (Refused r)
            {
                var text = Encoding.UTF8.GetBytes(Faults + r.Fault);
                // Closed at once, the caller would not get it: there may be something from it that nobody has read yet.
                using var soon = CancellationTokenSource.CreateLinkedTokenSource(cancel);
                soon.CancelAfter(TimeSpan.FromSeconds(5));
                try
                {
                    await _stream.WriteAsync((byte[])[(byte)Record.Fault, .. Length(text.Length), .. text], soon.Token).ConfigureAwait(false);
                    var rest = new byte[256];
                    while (await _stream.ReadAsync(rest, soon.Token).ConfigureAwait(false) > 0) { }
                }
                catch (Exception e) when (e is IOException or ObjectDisposedException or OperationCanceledException) { }
            }
            catch (Exception e) when (e is IOException or ObjectDisposedException or OperationCanceledException or EndOfStreamException) { }
            finally { await _stream.DisposeAsync().ConfigureAwait(false); }
        }

        private async Task<bool> One()
        {
            byte mode = 0;
            OverStream? to = null;
            string? encoding = null;
            while (true)
            {
                var first = new byte[1];
                if (await _stream.ReadAsync(first, cancel).ConfigureAwait(false) == 0) return false;
                switch ((Record)first[0])
                {
                    case Record.Version:
                        if (await Byte() != 1) throw new Refused("UnsupportedVersion");
                        await Byte();
                        break;
                    case Record.Mode: mode = await Byte(); break;
                    case Record.Via:
                        to = Uri.TryCreate(await Text(2048), UriKind.Absolute, out var via) ? find(via) : null;
                        if (to == null) throw new Refused("EndpointNotFound");
                        break;
                    case Record.KnownEncoding:
                        encoding = await Byte() switch
                        {
                            0 => "text/xml; charset=utf-8", 1 => "text/xml; charset=utf-16", 2 => "text/xml; charset=unicodeLE",
                            3 => "application/soap+xml; charset=utf-8", 4 => "application/soap+xml; charset=utf-16", 5 => "application/soap+xml; charset=unicodeLE",
                            7 => "application/soap+msbin1", 8 => "application/soap+msbinsession1", _ => throw new Refused("ContentTypeInvalid"),
                        };
                        break;
                    case Record.OtherEncoding: encoding = await Text(256); break;
                    case Record.Upgrade:
                        if (await Text(256) != "application/negotiate" || to?.Protection is not { } protection) throw new Refused("UpgradeInvalid");
                        await Write([(byte)Record.UpgradeAnswer]);
                        var safe = new NegotiateStream(_stream);
                        _stream = safe;
                        await safe.AuthenticateAsServerAsync(CredentialCache.DefaultNetworkCredentials, null, protection, System.Security.Principal.TokenImpersonationLevel.Identification).ConfigureAwait(false);
                        break;
                    case Record.PreambleEnd:
                        if (to == null || encoding == null) throw new Refused("InvalidRecordSequence");
                        if (to.Protection != null && _stream is not NegotiateStream) throw new Refused("UpgradeInvalid");
                        var encoder = mode == 2 ? to.Encoders.CreateSessionEncoder() : to.Encoders.Encoder;
                        if (!encoder.IsContentTypeSupported(encoding)) throw new Refused("ContentTypeInvalid");
                        await Write([(byte)Record.PreambleAnswer]);
                        switch (mode)
                        {
                            case 1: await Once(to, encoder, encoding); break;
                            case 2: await Many(to, encoder, encoding, true); break;
                            case 3: await Many(to, encoder, encoding, false); break;
                            default: throw new Refused("UnsupportedMode");
                        }
                        return _stream is not NegotiateStream;
                    default: throw new Refused("InvalidRecordSequence");
                }
            }
        }

        // ------------------------------------------------------------ messages

        /// <summary>A session: both sides keep in mind the names that came before, so messages have to be read and written one after the other.</summary>
        private async Task Many(OverStream to, MessageEncoder encoder, string encoding, bool isAnswered)
        {
            using var session = new Session();
            var running = new List<Task>();
            var isOver = false;
            while (true)
            {
                var kind = (Record)await Byte();
                if (kind == Record.End) break;
                if (kind != Record.Sized) throw new Refused("InvalidRecordSequence");
                var size = await Number();
                if (size > to.Most) throw new Refused("MaxMessageSizeExceededFault");
                var buffer = Buffers.TakeBuffer(size);
                await _stream.ReadExactlyAsync(buffer.AsMemory(0, size), cancel).ConfigureAwait(false);
                var request = encoder.ReadMessage(new ArraySegment<byte>(buffer, 0, size), Buffers, encoding);
                running.RemoveAll(t => t.IsCompleted);
                running.Add(Answer(request));
            }
            await Task.WhenAll(running).ConfigureAwait(false);
            if (isOver) return;
            await Write([(byte)Record.End]);

            async Task Answer(Message request)
            {
                using (request)
                {
                    var outcome = await to.Operations.Answer(request, null, session).ConfigureAwait(false);
                    using var reply = outcome.Reply;
                    if (isOver) return;
                    if (reply == null || !isAnswered) { if (outcome.IsOver) await Leave(); return; }
                    await _writing.WaitAsync(cancel).ConfigureAwait(false);
                    try
                    {
                        var all = encoder.WriteMessage(reply, int.MaxValue, Buffers, 0);
                        await _stream.WriteAsync((byte[])[(byte)Record.Sized, .. Length(all.Count), .. all], cancel).ConfigureAwait(false);
                        Buffers.ReturnBuffer(all.Array!);
                        if (outcome.IsOver) await Leave();
                    }
                    finally { _writing.Release(); }
                }
            }

            // Without the usual goodbye: by this the caller knows that something was wrong.
            async Task Leave() { isOver = true; await _stream.DisposeAsync().ConfigureAwait(false); }
        }

        /// <summary>A question and its answer, without a session.</summary>
        private async Task Once(OverStream to, MessageEncoder encoder, string encoding)
        {
            if ((Record)await Byte() != Record.Unsized) throw new Refused("InvalidRecordSequence");
            var all = new MemoryStream();
            for (int size; (size = await Number()) > 0;)
            {
                if (all.Length + size > to.Most) throw new Refused("MaxMessageSizeExceededFault");
                var part = new byte[size];
                await _stream.ReadExactlyAsync(part, cancel).ConfigureAwait(false);
                all.Write(part);
            }
            all.Position = 0;
            using (var request = encoder.ReadMessage(all, 65536, encoding))
            using (var reply = (await to.Operations.Answer(request, null, null).ConfigureAwait(false)).Reply)
                if (reply != null)
                {
                    var text = new MemoryStream();
                    encoder.WriteMessage(reply, text);
                    await Write([(byte)Record.Unsized, .. Length((int)text.Length), .. text.ToArray(), 0]);
                }
            if ((Record)await Byte() != Record.End) throw new Refused("InvalidRecordSequence");
            await Write([(byte)Record.End]);
        }

        // ------------------------------------------------------------ bytes

        private async Task<byte> Byte()
        {
            var b = new byte[1];
            await _stream.ReadExactlyAsync(b, cancel).ConfigureAwait(false);
            return b[0];
        }

        /// <summary>Seven bits in each byte, the lowest first.</summary>
        private async Task<int> Number()
        {
            var n = 0;
            for (var shift = 0; shift < 35; shift += 7)
            {
                var b = await Byte();
                n |= (b & 0x7F) << shift;
                if (b < 0x80) return n >= 0 ? n : throw new Refused("InvalidEncoding");
            }
            throw new Refused("InvalidEncoding");
        }

        private static byte[] Length(int n)
        {
            var all = new List<byte>();
            for (; n >= 0x80; n >>= 7) all.Add((byte)(n | 0x80));
            all.Add((byte)n);
            return [.. all];
        }

        private async Task<string> Text(int most)
        {
            var size = await Number();
            if (size > most) throw new Refused("ViaTooLong");
            var text = new byte[size];
            await _stream.ReadExactlyAsync(text, cancel).ConfigureAwait(false);
            return Encoding.UTF8.GetString(text);
        }

        private Task Write(byte[] bytes) => _stream.WriteAsync(bytes, cancel).AsTask();
    }
}

namespace System.ServiceModel
{
    using System.ServiceModel.Channels;
    using System.ServiceModel.Description;

    /// <summary>The place where a service is reached.</summary>
    internal abstract class Listening : IDisposable
    {
        protected Listening(ServiceEndpoint endpoint, Operations operations)
        {
            (Address, Operations) = (endpoint.ListenUri ?? endpoint.Address.Uri, operations);
            Elements = endpoint.Binding.CreateBindingElements();
            if (Elements.Find<MessageEncodingBindingElement>() is not { } encoding) throw new NotSupportedException($"{endpoint.Binding.Name} does not say how messages are written.");
            Encoders = encoding.CreateMessageEncoderFactory();
            var most = Elements.Find<TransportBindingElement>()?.MaxReceivedMessageSize ?? 65536;
            Most = (int)Math.Min(most, int.MaxValue);
            if (Elements.Any(e => e is SecurityBindingElement)) throw new NotSupportedException($"{endpoint.Binding.Name} protects each message. Services here know only the security of the connection.");
        }

        public Uri Address { get; }
        public Operations Operations { get; }
        protected BindingElementCollection Elements { get; }
        public MessageEncoderFactory Encoders { get; }
        /// <summary>The greatest message that is taken, in bytes.</summary>
        public int Most { get; }

        public static Listening For(ServiceEndpoint e, Operations o) => e.Binding.Scheme switch
        {
            "http" => new OverHttp(e, o),
            "net.tcp" => new OverTcp(e, o),
            "net.pipe" => new OverPipe(e, o),
            var other => throw new NotSupportedException($"Services at {other}: are not possible here."),
        };

        public abstract void Start();
        public abstract void Dispose();
    }
}

namespace System.ServiceModel
{
    using System.Reflection;
    using System.Runtime.Serialization;
    using System.ServiceModel.Channels;
    using System.ServiceModel.Description;
    using System.ServiceModel.Dispatcher;
    using System.Xml;

    /// <summary>The objects that do the work: one for all, one for each session or one for each call.</summary>
    internal sealed class Instances(ServiceHostBase host, ServiceBehaviorAttribute how, SynchronizationContext? context)
    {
        internal sealed class Instance(object service) : IDisposable
        {
            public object Service { get; } = service;
            public SemaphoreSlim Turn { get; } = new(1, 1);
            public void Dispose() { (Service as IDisposable)?.Dispose(); Turn.Dispose(); }
        }

        private Instance? _single;
        private readonly Lock _lock = new();
        private Type Type => host.Description!.ServiceType!;
        public bool IsAlone => how.ConcurrencyMode != ConcurrencyMode.Multiple;
        public bool TellsAll => how.IncludeExceptionDetailInFaults || host.Description!.Behaviors.Find<ServiceDebugBehavior>()?.IncludeExceptionDetailInFaults == true;

        private Instance Make() => new(Activator.CreateInstance(Type, true)!);

        /// <param name="session">What the session has had so far; stays null where there are no sessions.</param>
        public async Task<T> With<T>(Session? session, Func<object, Task<T>> work)
        {
            var isOnce = false;
            Instance i;
            lock (_lock)
                if (how.InstanceContextMode == InstanceContextMode.Single) i = _single ??= host.Single is { } given ? new(given) : Make();
                else if (how.InstanceContextMode == InstanceContextMode.PerSession && session != null) i = session.Instance ??= Make();
                else (i, isOnce) = (Make(), true);
            if (IsAlone) await i.Turn.WaitAsync().ConfigureAwait(false);
            try { return await Run(() => work(i.Service)).ConfigureAwait(false); }
            finally
            {
                if (IsAlone) i.Turn.Release();
                if (isOnce) i.Dispose();
            }
        }

        private Task<T> Run<T>(Func<Task<T>> work)
        {
            if (context == null) return Task.Run(work);
            var done = new TaskCompletionSource<T>(TaskCreationOptions.RunContinuationsAsynchronously);
            context.Post(async _ =>
            {
                try { done.SetResult(await work()); }
                catch (Exception e) { done.SetException(e); }
            }, null);
            return done.Task;
        }
    }

    /// <summary>One caller who stays connected.</summary>
    internal sealed class Session : IDisposable
    {
        public Instances.Instance? Instance { get; set; }
        public void Dispose() => Instance?.Dispose();
    }

    /// <param name="Reply">Null when nobody waits for one.</param>
    /// <param name="IsOver">After an error that nobody has expected the service has nothing more to do with the session.</param>
    internal readonly record struct Outcome(Message? Reply, bool IsOver = false);

    /// <summary>Turns the messages that come to an address into calls of the service, and what comes out of these into answers.</summary>
    internal sealed class Operations
    {
        private const string Inner = "http://schemas.microsoft.com/net/2005/12/windowscommunicationfoundation/dispatcher";
        private readonly ServiceHostBase _host;
        private readonly ChannelDispatcher _dispatcher;
        private readonly Instances _instances;
        private IErrorHandler[] _handlers = [];
        private readonly Dictionary<string, Operation> _all = new(StringComparer.Ordinal);

        public Operations(ServiceHostBase host, ServiceEndpoint endpoint, ChannelDispatcher dispatcher, Instances instances)
        {
            (_host, _dispatcher, _instances) = (host, dispatcher, instances);
            if (endpoint.Contract.CallbackContractType != null) throw new NotSupportedException($"The contract {endpoint.Contract.Name} calls its callers back. Services here cannot do that.");
            foreach (var o in endpoint.Contract.Operations) _all[o.Messages[0].Action] = new(o);
        }

        public string Name => _host.Description!.Name;

        /// <summary>Handlers of errors that are added later have no effect, as it was.</summary>
        public void Start() => _handlers = [.. _dispatcher.ErrorHandlers];

        /// <param name="action">What the request wants, where its transport says so and not the message.</param>
        public async Task<Outcome> Answer(Message request, string? action, Session? session)
        {
            action ??= request.Headers.Action ?? "";
            if (!_all.TryGetValue(action, out var o) && !_all.TryGetValue("*", out o))
            {
                _host.Unknown(request);
                return new(Reply(request, Fault(request, new FaultCode("ActionNotSupported", "http://www.w3.org/2005/08/addressing"), $"The service has no operation for {action}."), null));
            }
            try
            {
                object?[] given;
                try { given = o.Read(request); }
                catch (Exception e) when (e is SerializationException or XmlException or FormatException)
                {
                    return o.IsOneWay ? default : new(Reply(request, Fault(request, new FaultCode("DeserializationFailed", Inner), $"What came for {o.Name} cannot be read: {e.Message}"), Inner + "/fault"));
                }
                var (result, others) = await _instances.With(session, s => o.Call(s, given)).ConfigureAwait(false);
                if (o.IsOneWay) return default;
                return new(Reply(request, o.IsUntyped && result is Message own ? own : Message.CreateMessage(request.Version, o.ReplyAction, o.Write(result, others)), null));
            }
            catch (Exception e) { return Failed(request, o, e); }
        }

        private Outcome Failed(Message request, Operation o, Exception e)
        {
            Message? fault = null;
            foreach (var h in _handlers) h.ProvideFault(e, request.Version, ref fault!);
            var known = e as FaultException;
            var isOver = !_handlers.Any(h => h.HandleError(e)) && known == null;
            if (o.IsOneWay) return new(null, isOver);
            if (fault != null) return new(Reply(request, fault, null), isOver);
            if (known != null) return new(Reply(request, Message.CreateMessage(request.Version, known.CreateMessageFault(), known.Action ?? o.FaultAction(known) ?? "http://www.w3.org/2005/08/addressing/soap/fault"), null));
            var code = FaultCode.CreateReceiverFaultCode("InternalServiceFault", Inner);
            return new(Reply(request, Message.CreateMessage(request.Version, _instances.TellsAll
                ? MessageFault.CreateFault(code, new FaultReason(e.Message), new ExceptionDetail(e))
                : MessageFault.CreateFault(code, $"The operation {o.Name} failed. The service does not say why: IncludeExceptionDetailInFaults is off."), Inner + "/fault"), null), isOver);
        }

        private static Message Fault(Message request, FaultCode code, string reason) =>
            Message.CreateMessage(request.Version, MessageFault.CreateFault(FaultCode.CreateSenderFaultCode(code), reason), "http://www.w3.org/2005/08/addressing/fault");

        /// <summary>The caller knows by the header which of its questions this is for.</summary>
        private static Message Reply(Message request, Message reply, string? action)
        {
            if (reply.Version.Addressing == AddressingVersion.None)
            {
                // The answer to a question over HTTP needs no address, and the old form of SOAP has no place for one.
                (reply.Headers.Action, reply.Headers.To) = (null, null);
                return reply;
            }
            if (action != null) reply.Headers.Action = action;
            if (reply.Headers.RelatesTo == null && request.Headers.MessageId is { } id) reply.Headers.RelatesTo = id;
            if (reply.Headers.To == null && request.Headers.ReplyTo is { IsAnonymous: false } to) reply.Headers.To = to.Uri;
            return reply;
        }

        // ------------------------------------------------------------ one operation

        private sealed class Operation
        {
            private readonly OperationDescription _of;
            private readonly MethodInfo _method;
            private readonly MethodInfo? _end;
            private readonly MessageDescription _request;
            private readonly MessageDescription? _reply;
            private readonly Dictionary<MessagePartDescription, XmlObjectSerializer> _serializers = [];

            public Operation(OperationDescription of)
            {
                _of = of;
                _method = of.SyncMethod ?? of.TaskMethod ?? of.BeginMethod;
                _end = _method == of.BeginMethod ? of.EndMethod : null;
                _request = of.Messages[0];
                _reply = of.Messages.Count > 1 ? of.Messages[1] : null;
                if (of.Messages.Any(m => m.MessageType != null)) throw new NotSupportedException($"The operation {of.Name} has a message contract. Services here know only data contracts.");
                if (of.Behaviors.Contains(typeof(XmlSerializerOperationBehavior))) throw new NotSupportedException($"The operation {of.Name} uses the XmlSerializer. Services here know only data contracts.");
            }

            public string Name => _of.Name;
            public bool IsOneWay => _reply == null;
            public string ReplyAction => _reply!.Action;
            public bool IsUntyped => _reply?.Body.ReturnValue?.Type == typeof(Message);
            private bool TakesMessage => _request.Body.Parts.Count == 1 && _request.Body.Parts[0].Type == typeof(Message);
            public string? FaultAction(FaultException e) => e.GetType() is { IsGenericType: true } t ? _of.Faults.FirstOrDefault(f => f.DetailType == t.GetGenericArguments()[0])?.Action : null;

            private XmlObjectSerializer Serializer(MessagePartDescription p)
            {
                lock (_serializers)
                    return _serializers.TryGetValue(p, out var s) ? s : _serializers[p] = _of.Behaviors.Find<DataContractSerializerOperationBehavior>() is { } b
                        ? b.CreateSerializer(p.Type, p.Name, p.Namespace, _of.KnownTypes) : new DataContractSerializer(p.Type, p.Name, p.Namespace, _of.KnownTypes);
            }

            /// <summary>What the operation is called with. Something that the caller left out is as if it was never set.</summary>
            public object?[] Read(Message request)
            {
                if (TakesMessage) return [request];
                var parts = _request.Body.Parts;
                var all = parts.ToDictionary(p => p, p => p.Type.IsValueType ? Activator.CreateInstance(p.Type) : null);
                if (!request.IsEmpty)
                {
                    using var r = request.GetReaderAtBodyContents();
                    var isWrapped = _request.Body.WrapperName != null;
                    if (isWrapped)
                    {
                        var isEmpty = r.IsEmptyElement;
                        r.ReadStartElement(_request.Body.WrapperName!, _request.Body.WrapperNamespace);
                        if (isEmpty) return [.. parts.OrderBy(p => p.Index).Select(p => all[p])];
                    }
                    while (r.MoveToContent() == XmlNodeType.Element)
                    {
                        if (parts.FirstOrDefault(p => p.Name == r.LocalName && p.Namespace == r.NamespaceURI) is { } part) all[part] = Serializer(part).ReadObject(r, false);
                        else r.Skip();
                    }
                }
                return [.. parts.OrderBy(p => p.Index).Select(p => all[p])];
            }

            /// <summary>Calls the method, whichever of the three forms it has.</summary>
            public async Task<(object? Result, object?[] Others)> Call(object service, object?[] given)
            {
                const BindingFlags AsItIs = BindingFlags.DoNotWrapExceptions;
                var parameters = _method.GetParameters();
                if (_end != null) parameters = parameters[..^2];
                var arguments = new object?[parameters.Length + (_end == null ? 0 : 2)];
                var next = 0;
                for (var i = 0; i < parameters.Length; i++) if (!parameters[i].IsOut || !parameters[i].ParameterType.IsByRef) arguments[i] = next < given.Length ? given[next++] : null;
                if (_end != null)
                {
                    var done = new TaskCompletionSource<IAsyncResult>(TaskCreationOptions.RunContinuationsAsynchronously);
                    arguments[^2] = new AsyncCallback(r => done.TrySetResult(r));
                    _method.Invoke(service, AsItIs, null, arguments, null);
                    var results = _end.GetParameters();
                    var ended = new object?[results.Length];
                    ended[^1] = await done.Task;
                    return (_end.Invoke(service, AsItIs, null, ended, null), [.. ended[..^1].Where((_, i) => results[i].ParameterType.IsByRef)]);
                }
                var result = _method.Invoke(service, AsItIs, null, arguments, null);
                if (result is Task task)
                {
                    await task;
                    var kind = _method.ReturnType;
                    return (kind.IsGenericType ? kind.GetProperty("Result")!.GetValue(task) : null, []);
                }
                return (result, [.. arguments.Where((_, i) => parameters[i].ParameterType.IsByRef)]);
            }

            public BodyWriter Write(object? result, object?[] others) => new Answered(this, result, others);

            private sealed class Answered(Operation of, object? result, object?[] others) : BodyWriter(true)
            {
                protected override void OnWriteBodyContents(XmlDictionaryWriter writer)
                {
                    var body = of._reply!.Body;
                    if (body.WrapperName != null) writer.WriteStartElement(body.WrapperName, body.WrapperNamespace);
                    if (body.ReturnValue is { } value && value.Type != typeof(void)) of.Serializer(value).WriteObject(writer, result);
                    foreach (var p in body.Parts.OrderBy(p => p.Index)) of.Serializer(p).WriteObject(writer, p.Index < others.Length ? others[p.Index] : null);
                    if (body.WrapperName != null) writer.WriteEndElement();
                }
            }
        }
    }
}

// Microsoft's binding for pipes cannot even be made outside Windows. This one can: there a service is open to the programs
// of the same user. On Windows it has the parts of Microsoft's.
namespace System.ServiceModel
{
    using System.ServiceModel.Channels;
    using System.Net.Security;
    using System.Xml;

    public class NetNamedPipeBinding : Binding
    {
        private NetNamedPipeSecurity _security;
        private XmlDictionaryReaderQuotas _quotas = new();

        public NetNamedPipeBinding() : this(NetNamedPipeSecurityMode.Transport) { }
        public NetNamedPipeBinding(NetNamedPipeSecurityMode securityMode) => _security = new() { Mode = securityMode };

        public TransferMode TransferMode { get; set; } = TransferMode.Buffered;
        public HostNameComparisonMode HostNameComparisonMode { get; set; } = HostNameComparisonMode.StrongWildcard;
        public long MaxBufferPoolSize { get; set; } = 512 * 1024;
        public int MaxBufferSize { get; set; } = 65536;
        public int MaxConnections { get; set; } = 10;
        public long MaxReceivedMessageSize { get; set; } = 65536;
        public XmlDictionaryReaderQuotas ReaderQuotas { get => _quotas; set => (value ?? throw new ArgumentNullException(nameof(value))).CopyTo(_quotas); }
        public NetNamedPipeSecurity Security { get => _security; set => _security = value ?? throw new ArgumentNullException(nameof(value)); }
        public bool TransactionFlow { get; set; }
        public EnvelopeVersion EnvelopeVersion => EnvelopeVersion.Soap12;
        public override string Scheme => "net.pipe";

        public override BindingElementCollection CreateBindingElements()
        {
            if (TransactionFlow) throw new NotSupportedException("There are no transactions here that go from one program to another.");
            if (!OperatingSystem.IsWindows())
            {
                var encoding = new BinaryMessageEncodingBindingElement();
                _quotas.CopyTo(encoding.ReaderQuotas);
                return [encoding, new PipeTransport { MaxReceivedMessageSize = MaxReceivedMessageSize, MaxBufferPoolSize = MaxBufferPoolSize }];
            }
            var theirs = new real::System.ServiceModel.NetNamedPipeBinding(Security.Mode)
            {
                Name = Name, Namespace = Namespace, OpenTimeout = OpenTimeout, CloseTimeout = CloseTimeout, SendTimeout = SendTimeout, ReceiveTimeout = ReceiveTimeout,
                TransferMode = TransferMode, MaxBufferPoolSize = MaxBufferPoolSize, MaxConnections = MaxConnections, MaxReceivedMessageSize = MaxReceivedMessageSize, MaxBufferSize = MaxBufferSize,
            };
            theirs.Security.Transport.ProtectionLevel = Security.Transport.ProtectionLevel;
            _quotas.CopyTo(theirs.ReaderQuotas);
            return theirs.CreateBindingElements();
        }
    }

    public sealed class NetNamedPipeSecurity
    {
        private NamedPipeTransportSecurity _transport = new();
        public NetNamedPipeSecurityMode Mode { get; set; } = NetNamedPipeSecurityMode.Transport;
        public NamedPipeTransportSecurity Transport { get => _transport; set => _transport = value ?? throw new ArgumentNullException(nameof(value)); }
    }

    public sealed class NamedPipeTransportSecurity
    {
        public ProtectionLevel ProtectionLevel { get; set; } = ProtectionLevel.EncryptAndSign;
    }

    /// <summary>Enough for a service. Callers are not there outside Windows: who would be called is a program for Windows.</summary>
    internal sealed class PipeTransport : TransportBindingElement
    {
        public PipeTransport() { }
        private PipeTransport(PipeTransport other) : base(other) { }
        public override string Scheme => "net.pipe";
        public override BindingElement Clone() => new PipeTransport(this);
        public override bool CanBuildChannelFactory<TChannel>(BindingContext context) => typeof(TChannel) == typeof(IDuplexSessionChannel);
        public override IChannelFactory<TChannel> BuildChannelFactory<TChannel>(BindingContext context) => throw new PlatformNotSupportedException("Services over named pipes can be called on Windows only.");
    }
}

namespace System.ServiceModel
{
    using System.IO.MemoryMappedFiles;
    using System.IO.Pipes;
    using System.Net;
    using System.Net.Security;
    using System.Net.Sockets;
    using System.Security.Cryptography;
    using System.ServiceModel.Channels;
    using System.ServiceModel.Description;

    /// <summary>A service over a stream.</summary>
    internal abstract class OverStream : Listening
    {
        protected CancellationTokenSource Stopped { get; } = new();

        protected OverStream(ServiceEndpoint e, Operations o) : base(e, o)
        {
            if (Elements.Find<SslStreamSecurityBindingElement>() != null) throw new NotSupportedException($"{e.Binding.Name} wants certificates. Services here know only the security of Windows, or none.");
            Protection = Elements.Find<WindowsStreamSecurityBindingElement>()?.ProtectionLevel;
        }

        /// <summary>Null for a connection that is open to all.</summary>
        public ProtectionLevel? Protection { get; }
        protected static string PathOf(Uri u) => u.LocalPath.TrimEnd('/').ToUpperInvariant() + "/";
        public bool IsFor(Uri asked) => PathOf(asked) == PathOf(Address);
        public override void Dispose() => Stopped.Cancel();
    }

    internal sealed class OverTcp(ServiceEndpoint e, Operations o) : OverStream(e, o)
    {
        /// <summary>One port can have several services.</summary>
        private sealed class Port(List<TcpListener> listeners)
        {
            public List<TcpListener> Listeners { get; } = listeners;
            public List<OverTcp> All { get; } = [];
            public CancellationTokenSource Stopped { get; } = new();
        }

        private static readonly Dictionary<int, Port> Ports = [];
        private Port? _port;
        private int Number => Address.Port > 0 ? Address.Port : 808;

        public override void Start()
        {
            lock (Ports)
            {
                if (!Ports.TryGetValue(Number, out _port))
                {
                    // What is meant for this computer stays on it.
                    var all = new List<TcpListener>();
                    if (!Address.IsLoopback) all.Add(TcpListener.Create(Number));
                    else
                    {
                        // Callers try the new kind of address first, and would wait there for seconds.
                        if (Socket.OSSupportsIPv4) all.Add(new(IPAddress.Loopback, Number));
                        if (Socket.OSSupportsIPv6) all.Add(new(IPAddress.IPv6Loopback, Number));
                    }
                    try { foreach (var l in all) l.Start(); }
                    catch (SocketException e)
                    {
                        foreach (var l in all) l.Stop();
                        throw new CommunicationException($"The port {Number} cannot be opened: {e.Message}", e);
                    }
                    Ports[Number] = _port = new(all);
                    foreach (var l in all) _ = Accept(_port, l);
                }
                if (_port.All.Any(s => s.IsFor(Address))) throw new InvalidOperationException($"There is a service at {Address} already.");
                _port.All.Add(this);
            }
        }

        private static async Task Accept(Port port, TcpListener listener)
        {
            try
            {
                while (true)
                {
                    var client = await listener.AcceptTcpClientAsync(port.Stopped.Token).ConfigureAwait(false);
                    client.NoDelay = true;
                    _ = new Connection(client.GetStream(), via => { lock (Ports) return port.All.Find(s => s.IsFor(via)); }, port.Stopped.Token).Serve();
                }
            }
            catch (Exception e) when (e is OperationCanceledException or SocketException or ObjectDisposedException) { }
        }

        public override void Dispose()
        {
            base.Dispose();
            lock (Ports)
            {
                if (_port == null) return;
                _port.All.Remove(this);
                if (_port.All.Count == 0 && Ports.Remove(Number)) { _port.Stopped.Cancel(); foreach (var l in _port.Listeners) l.Stop(); }
                _port = null;
            }
        }
    }

    /// <summary>
    /// The pipe has a name that nobody could guess. Callers find it in a piece of shared memory, whose name they make from the address.
    /// Only Windows has such memory, and only there Microsoft has clients for it: on other systems the pipe itself is named after the address.
    /// </summary>
    internal sealed class OverPipe(ServiceEndpoint e, Operations o) : OverStream(e, o)
    {
        private readonly Guid _name = Guid.NewGuid();
        private readonly List<MemoryMappedFile> _told = [];
        private string PipeName => OperatingSystem.IsWindows() ? $"{_name}" : "net.pipe." + Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(PathOf(Address))))[..32];

        /// <summary>Long ones are told by their hash, which older and newer clients make in different ways.</summary>
        private static IEnumerable<string> NamesOf(Uri address)
        {
            var whole = Encoding.UTF8.GetBytes("net.pipe://+" + PathOf(address));
            return whole.Length < 128 ? ["Local\\net.pipe:E" + Convert.ToBase64String(whole)]
                : ["Local\\net.pipe:H" + Convert.ToBase64String(SHA256.HashData(whole)), "Local\\net.pipe:H" + Convert.ToBase64String(SHA1.HashData(whole))];
        }

        private NamedPipeServerStream Open(bool isFirst)
        {
            // Nobody else on this computer gets in, and nobody from outside.
            var how = PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly | (isFirst ? PipeOptions.FirstPipeInstance : 0);
            return new(PipeName, PipeDirection.InOut, NamedPipeServerStream.MaxAllowedServerInstances, OperatingSystem.IsWindows() ? PipeTransmissionMode.Message : PipeTransmissionMode.Byte, how, 65536, 65536);
        }

        public override void Start()
        {
            NamedPipeServerStream first;
            try { first = Open(true); }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException) { throw new InvalidOperationException($"There is a service at {Address} already.", e); }
            _ = Accept(first);
            if (!OperatingSystem.IsWindows()) return;
            foreach (var name in NamesOf(Address))
            {
                MemoryMappedFile told;
                try { told = MemoryMappedFile.CreateNew(name, 20); }
                catch (IOException e) { throw new InvalidOperationException($"There is a service at {Address} already.", e); }
                _told.Add(told);
                using var view = told.CreateViewAccessor(0, 20);
                view.WriteArray(4, _name.ToByteArray(), 0, 16);
                // Last, as it says that the rest is there.
                view.Write(0, true);
            }
        }

        private async Task Accept(NamedPipeServerStream pipe)
        {
            try
            {
                while (true)
                {
                    await pipe.WaitForConnectionAsync(Stopped.Token).ConfigureAwait(false);
                    _ = new Connection(pipe, via => IsFor(via) ? this : null, Stopped.Token).Serve();
                    pipe = Open(false);
                }
            }
            catch (Exception e) when (e is OperationCanceledException or IOException or ObjectDisposedException) { await pipe.DisposeAsync().ConfigureAwait(false); }
        }

        public override void Dispose()
        {
            foreach (var t in _told) t.Dispose();
            _told.Clear();
            base.Dispose();
        }
    }

    internal sealed class OverHttp : Listening
    {
        private readonly HttpListener _listener = new();

        public OverHttp(ServiceEndpoint e, Operations o) : base(e, o)
        {
            if (Elements.Find<HttpTransportBindingElement>() is { } t) _listener.AuthenticationSchemes = t.AuthenticationScheme;
        }

        public override void Start()
        {
            var path = Address.AbsolutePath.TrimEnd('/') + "/";
            // Windows gives whole computers only to administrators, and an address on it to everybody.
            if (!(!Address.IsLoopback && Try("+")) && !Try(Address.Host)) throw new AddressAccessDeniedException($"This user may not open {Address}. An administrator can allow it with netsh http add urlacl.");
            _ = Accept();

            bool Try(string host)
            {
                _listener.Prefixes.Clear();
                _listener.Prefixes.Add($"http://{host}:{Address.Port}{path}");
                try { _listener.Start(); return true; }
                catch (HttpListenerException e) when (e.ErrorCode == 5) { return false; }
                // Already exists. Outside Windows .NET has the number of HTTP for it.
                catch (HttpListenerException e) when (e.ErrorCode is 183 or 400) { throw new InvalidOperationException($"There is a service at {Address} already.", e); }
                catch (HttpListenerException e) { throw new CommunicationException($"{Address} cannot be opened: {e.Message}", e); }
            }
        }

        private async Task Accept()
        {
            try { while (true) _ = Serve(await _listener.GetContextAsync().ConfigureAwait(false)); }
            catch (Exception e) when (e is HttpListenerException or ObjectDisposedException or InvalidOperationException) { }
        }

        private async Task Serve(HttpListenerContext c)
        {
            try
            {
                var (asked, answer) = (c.Request, c.Response);
                if (asked.Url?.AbsolutePath.TrimEnd('/').Equals(Address.AbsolutePath.TrimEnd('/'), StringComparison.OrdinalIgnoreCase) != true) { answer.StatusCode = 404; answer.Close(); return; }
                if (asked.HttpMethod != "POST")
                {
                    answer.ContentType = "text/plain; charset=utf-8";
                    answer.Close(Encoding.UTF8.GetBytes($"SOAP service {Operations.Name}"), false);
                    return;
                }
                if (asked.ContentLength64 > Most || !Encoders.Encoder.IsContentTypeSupported(asked.ContentType ?? "")) { answer.StatusCode = asked.ContentLength64 > Most ? 413 : 415; answer.Close(); return; }
                var all = new MemoryStream();
                var part = new byte[8192];
                for (int n; (n = await asked.InputStream.ReadAsync(part).ConfigureAwait(false)) > 0;)
                {
                    all.Write(part, 0, n);
                    if (all.Length > Most) { answer.StatusCode = 413; answer.Close(); return; }
                }
                all.Position = 0;
                Message request;
                try { request = Encoders.Encoder.ReadMessage(all, 65536, asked.ContentType); }
                catch (Exception e) when (e is Xml.XmlException or CommunicationException or FormatException) { answer.StatusCode = 400; answer.Close(); return; }
                using (request)
                using (var reply = (await Operations.Answer(request, request.Version.Addressing == AddressingVersion.None ? asked.Headers["SOAPAction"]?.Trim('"') : null, null).ConfigureAwait(false)).Reply)
                {
                    if (reply == null) { answer.StatusCode = 202; answer.Close(); return; }
                    answer.StatusCode = reply.IsFault ? 500 : 200;
                    answer.ContentType = Encoders.Encoder.ContentType;
                    var text = new MemoryStream();
                    Encoders.Encoder.WriteMessage(reply, text);
                    answer.Close(text.ToArray(), false);
                }
            }
            // The caller is gone.
            catch (Exception e) when (e is HttpListenerException or ObjectDisposedException or IOException) { }
        }

        public override void Dispose() => _listener.Close();
    }
}

// A small host for services: for contracts with data contracts, over named pipes, TCP and HTTP, with the security of
// Windows or without any. There are no callbacks, message contracts, transactions, metadata and settings from app.config.
namespace System.ServiceModel
{
    using System.Collections.ObjectModel;
    using System.Reflection;
    using System.ServiceModel.Channels;
    using System.ServiceModel.Description;
    using System.ServiceModel.Dispatcher;

    public abstract class ServiceHostBase : CommunicationObject, IExtensibleObject<ServiceHostBase>, IDisposable
    {
        private readonly List<Listening> _listening = [];
        private IDictionary<string, ContractDescription> _contracts = new Dictionary<string, ContractDescription>();
        private UriSchemeKeyedCollection _base = new();
        private SynchronizationContext? _context;

        protected ServiceHostBase() => Extensions = new ExtensionCollection<ServiceHostBase>(this);

        public ReadOnlyCollection<Uri> BaseAddresses => new([.. _base]);
        public ChannelDispatcherCollection ChannelDispatchers { get; } = [];
        public ServiceDescription? Description { get; private set; }
        public IExtensionCollection<ServiceHostBase> Extensions { get; }
        public TimeSpan OpenTimeout { get; set; } = TimeSpan.FromMinutes(1);
        public TimeSpan CloseTimeout { get; set; } = TimeSpan.FromSeconds(10);
        protected override TimeSpan DefaultOpenTimeout => OpenTimeout;
        protected override TimeSpan DefaultCloseTimeout => CloseTimeout;
        protected internal IDictionary<string, ContractDescription> ImplementedContracts => _contracts;
        public event EventHandler<UnknownMessageReceivedEventArgs>? UnknownMessageReceived;
        internal void Unknown(Message message)
        {
            if (UnknownMessageReceived is { } heard && typeof(UnknownMessageReceivedEventArgs).GetConstructor(BindingFlags.Instance | BindingFlags.NonPublic, [typeof(Message)]) is { } make)
                heard(this, (UnknownMessageReceivedEventArgs)make.Invoke([message]));
        }

        // ------------------------------------------------------------ what it has

        protected abstract ServiceDescription CreateDescription(out IDictionary<string, ContractDescription> implementedContracts);
        internal abstract object? Single { get; }

        protected void InitializeDescription(UriSchemeKeyedCollection baseAddresses)
        {
            foreach (var a in baseAddresses) AddBaseAddress(a);
            Description = CreateDescription(out _contracts);
            ApplyConfiguration();
        }

        /// <summary>The settings of a service are in the file of a program, and an app has none.</summary>
        protected virtual void ApplyConfiguration() { }

        protected void AddBaseAddress(Uri baseAddress)
        {
            if (!baseAddress.IsAbsoluteUri) throw new ArgumentException($"{baseAddress} is no whole address.", nameof(baseAddress));
            _base.Add(baseAddress);
        }

        public ServiceEndpoint AddServiceEndpoint(string implementedContract, Binding binding, string address) => AddServiceEndpoint(implementedContract, binding, new Uri(address, UriKind.RelativeOrAbsolute));
        public ServiceEndpoint AddServiceEndpoint(string implementedContract, Binding binding, Uri address) => AddServiceEndpoint(implementedContract, binding, address, null);
        public ServiceEndpoint AddServiceEndpoint(string implementedContract, Binding binding, string address, Uri? listenUri) => AddServiceEndpoint(implementedContract, binding, new Uri(address, UriKind.RelativeOrAbsolute), listenUri);
        public ServiceEndpoint AddServiceEndpoint(string implementedContract, Binding binding, Uri address, Uri? listenUri)
        {
            ArgumentNullException.ThrowIfNull(implementedContract);
            ArgumentNullException.ThrowIfNull(binding);
            ArgumentNullException.ThrowIfNull(address);
            if (State is not (CommunicationState.Created or CommunicationState.Opening)) throw new InvalidOperationException("The service is open already.");
            if (!_contracts.TryGetValue(implementedContract, out var contract)) throw new InvalidOperationException($"The service {Description?.Name} does not implement the contract {implementedContract}.");
            var endpoint = new ServiceEndpoint(contract, binding, new EndpointAddress(Whole(address, binding))) { ListenUri = Whole(listenUri ?? address, binding) };
            Description!.Endpoints.Add(endpoint);
            return endpoint;
        }

        public virtual void AddServiceEndpoint(ServiceEndpoint endpoint) => (Description ?? throw new InvalidOperationException("The service has no description yet.")).Endpoints.Add(endpoint);

        private Uri Whole(Uri address, Binding binding)
        {
            if (address.IsAbsoluteUri) return address;
            if (!_base.Contains(binding.Scheme)) throw new InvalidOperationException($"The service has no address that begins with {binding.Scheme}, as {binding.Name} needs it.");
            var b = _base[binding.Scheme];
            return address.OriginalString.Length == 0 ? b : new Uri(b.AbsoluteUri.TrimEnd('/') + "/" + address.OriginalString.TrimStart('/'));
        }

        /// <summary>One for every contract at every address, with the usual binding.</summary>
        public virtual ReadOnlyCollection<ServiceEndpoint> AddDefaultEndpoints() => new([..
            from a in _base
            let binding = a.Scheme switch { "http" => new BasicHttpBinding(), "net.tcp" => new NetTcpBinding(), "net.pipe" => (Binding)new NetNamedPipeBinding(), _ => null }
            where binding != null
            from c in _contracts.Keys
            select AddServiceEndpoint(c, binding, "")]);

        // ------------------------------------------------------------ open and closed

        protected virtual void InitializeRuntime()
        {
            var d = Description ?? throw new InvalidOperationException("The service has no description.");
            if (d.Endpoints.Count == 0) AddDefaultEndpoints();
            // A class without any contract was let through, whatever it may be good for.
            if (d.Endpoints.Count == 0 && _contracts.Count > 0) throw new InvalidOperationException($"The service {d.Name} has no address where it could be reached.");
            if (Single != null && d.Behaviors.Find<ServiceBehaviorAttribute>()?.InstanceContextMode != InstanceContextMode.Single)
                throw new InvalidOperationException($"The service {d.Name} is given as an object, so its InstanceContextMode has to be Single.");
            foreach (var b in d.Behaviors) b.Validate(d, this);
            foreach (var b in d.Behaviors) b.AddBindingParameters(d, this, d.Endpoints, []);
            var instances = new Instances(this, d.Behaviors.Find<ServiceBehaviorAttribute>() ?? new(), _context);
            foreach (var e in d.Endpoints)
            {
                var dispatcher = NewDispatcher();
                ChannelDispatchers.Add(dispatcher);
                _listening.Add(Listening.For(e, new Operations(this, e, dispatcher, instances)));
            }
            foreach (var b in d.Behaviors) b.ApplyDispatchBehavior(d, this);
        }

        /// <summary>Only there for its handlers of errors, which an app adds to it. Microsoft's package does not let others make one.</summary>
        private static ChannelDispatcher NewDispatcher()
        {
            var inner = typeof(ChannelDispatcher).Assembly.GetType("System.ServiceModel.Dispatcher.SharedRuntimeState", true)!;
            const BindingFlags Hidden = BindingFlags.Instance | BindingFlags.NonPublic;
            var state = inner.GetConstructor(Hidden, [typeof(bool)])!.Invoke([true]);
            return (ChannelDispatcher)typeof(ChannelDispatcher).GetConstructor(Hidden, [inner])!.Invoke([state]);
        }

        // Later it may be another thread.
        protected override void OnOpening()
        {
            base.OnOpening();
            _context = Description?.Behaviors.Find<ServiceBehaviorAttribute>()?.UseSynchronizationContext == false ? null : SynchronizationContext.Current;
        }

        protected override void OnOpen(TimeSpan timeout)
        {
            InitializeRuntime();
            try { foreach (var l in _listening) { l.Operations.Start(); l.Start(); } }
            catch { Stop(); throw; }
        }

        private void Stop()
        {
            foreach (var l in _listening) l.Dispose();
            _listening.Clear();
        }

        // Microsoft's package asks for these if the host is one of ours, and for the others if an app has made its own.
        protected override Task OnOpenAsync(TimeSpan timeout) { OnOpen(timeout); return Task.CompletedTask; }
        protected override Task OnCloseAsync(TimeSpan timeout) { OnClose(timeout); return Task.CompletedTask; }
        protected override void OnClose(TimeSpan timeout) => Stop();
        protected override void OnAbort() => Stop();
        protected override IAsyncResult OnBeginOpen(TimeSpan timeout, AsyncCallback callback, object state) => TaskToAsyncResult.Begin(Task.Run(() => OnOpen(timeout)), callback, state);
        protected override void OnEndOpen(IAsyncResult result) => TaskToAsyncResult.End(result);
        protected override IAsyncResult OnBeginClose(TimeSpan timeout, AsyncCallback callback, object state) => TaskToAsyncResult.Begin(Task.Run(() => OnClose(timeout)), callback, state);
        protected override void OnEndClose(IAsyncResult result) => TaskToAsyncResult.End(result);
        void IDisposable.Dispose() { if (State == CommunicationState.Faulted) Abort(); else Close(); }
    }

    public class ServiceHost : ServiceHostBase
    {
        private Type? _type;

        protected ServiceHost() { }
        public ServiceHost(Type serviceType, params Uri[] baseAddresses) => InitializeDescription(serviceType ?? throw new ArgumentNullException(nameof(serviceType)), new(baseAddresses));
        public ServiceHost(object singletonInstance, params Uri[] baseAddresses) => InitializeDescription(singletonInstance ?? throw new ArgumentNullException(nameof(singletonInstance)), new(baseAddresses));

        public object? SingletonInstance { get; private set; }
        internal override object? Single => SingletonInstance;

        protected void InitializeDescription(Type serviceType, UriSchemeKeyedCollection baseAddresses)
        {
            _type = serviceType;
            InitializeDescription(baseAddresses);
        }

        protected void InitializeDescription(object singletonInstance, UriSchemeKeyedCollection baseAddresses)
        {
            SingletonInstance = singletonInstance;
            InitializeDescription(singletonInstance.GetType(), baseAddresses);
        }

        protected override ServiceDescription CreateDescription(out IDictionary<string, ContractDescription> implementedContracts)
        {
            var all = _type!.GetInterfaces().Append(_type).Where(t => t.IsDefined(typeof(ServiceContractAttribute), false)).Select(t => ContractDescription.GetContract(t)).ToList();
            implementedContracts = all.ToDictionary(c => c.ConfigurationName ?? c.ContractType.FullName!);
            return ServiceDescription.GetService(_type);
        }

        private string NameOf(Type contract) => ImplementedContracts.FirstOrDefault(c => c.Value.ContractType == contract).Key ?? throw new InvalidOperationException($"The service {Description?.Name} does not implement the contract {contract}.");

        public ServiceEndpoint AddServiceEndpoint(Type implementedContract, Binding binding, string address) => AddServiceEndpoint(NameOf(implementedContract), binding, address);
        public ServiceEndpoint AddServiceEndpoint(Type implementedContract, Binding binding, Uri address) => AddServiceEndpoint(NameOf(implementedContract), binding, address);
        public ServiceEndpoint AddServiceEndpoint(Type implementedContract, Binding binding, string address, Uri? listenUri) => AddServiceEndpoint(NameOf(implementedContract), binding, address, listenUri);
        public ServiceEndpoint AddServiceEndpoint(Type implementedContract, Binding binding, Uri address, Uri? listenUri) => AddServiceEndpoint(NameOf(implementedContract), binding, address, listenUri);
    }
}
#endif

#if BUILD_SYSTEM_WEB
using System;

#nullable enable

namespace System.Web
{
    using System.Runtime.InteropServices;
    using System.Runtime.Serialization;

    /// <summary>An error that a web server answers with. Apps use it for errors of their own clients.</summary>
    public class HttpException : ExternalException
    {
        private readonly int _status = 500;

        public HttpException() { }
        public HttpException(string? message) : base(message) { }
        public HttpException(string? message, int hr) : base(message) => HResult = hr;
        public HttpException(string? message, Exception? innerException) : base(message, innerException) { }
        public HttpException(int httpCode, string? message) : base(message) => _status = httpCode;
        public HttpException(int httpCode, string? message, int hr) : base(message) => (_status, HResult) = (httpCode, hr);
        public HttpException(int httpCode, string? message, Exception? innerException) : base(message, innerException) => _status = httpCode;
        protected HttpException(SerializationInfo info, StreamingContext context) : base(info, context) { }

        public int GetHttpCode() => _status;
        public string? GetHtmlErrorMessage() => null;
        public int WebEventCode => 0;
    }
}

#nullable restore
#endif

#if BUILD_SYSTEM_WEB_EXTENSIONS
namespace System.Web.Script.Serialization
{
    using System.Text.Json;
    using System.Text.Json.Serialization.Metadata;

    // The .NET Framework JSON methods used by DCA configuration files.
    public sealed class JavaScriptSerializer
    {
        private static readonly JsonSerializerOptions Options = new()
        {
            IncludeFields = true,
            PropertyNameCaseInsensitive = true,
            MaxDepth = 100,
            TypeInfoResolver = new DefaultJsonTypeInfoResolver().WithAddedModifier(info =>
            {
                foreach (var member in info.Properties)
                    if (member.AttributeProvider?.IsDefined(typeof(ScriptIgnoreAttribute), true) == true)
                        member.ShouldSerialize = static (_, _) => false;
            })
        };

        public string Serialize(object? obj) => JsonSerializer.Serialize(obj, Options);
        public T? Deserialize<T>(string input) => JsonSerializer.Deserialize<T>(input, Options);
    }

    [AttributeUsage(AttributeTargets.Field | AttributeTargets.Property)]
    public sealed class ScriptIgnoreAttribute : Attribute;
}
#endif

#if BUILD_SYSTEM_WINDOWS_EXTENSIONS
namespace System.Security.Cryptography.X509Certificates
{
    public enum X509SelectionFlag { SingleSelection = 0, MultiSelection = 1 }

    /// <summary>The windows in which Windows shows certificates. There is nothing like them elsewhere.</summary>
    public sealed class X509Certificate2UI
    {
        public static void DisplayCertificate(X509Certificate2 certificate) => throw new PlatformNotSupportedException();
        public static void DisplayCertificate(X509Certificate2 certificate, nint hwndParent) => throw new PlatformNotSupportedException();
        public static X509Certificate2Collection SelectFromCollection(X509Certificate2Collection certificates, string? title, string? message, X509SelectionFlag selectionFlag) => throw new PlatformNotSupportedException();
        public static X509Certificate2Collection SelectFromCollection(X509Certificate2Collection certificates, string? title, string? message, X509SelectionFlag selectionFlag, nint hwndParent) => throw new PlatformNotSupportedException();
    }
}

namespace System.Xaml.Permissions
{
    using System.Reflection;

    /// <summary>Says whose hidden members a piece of XAML may use.</summary>
    public class XamlAccessLevel
    {
        private readonly string _assembly;

        private XamlAccessLevel(string assembly, string? type) => (_assembly, PrivateAccessToTypeName) = (assembly, type);

        public AssemblyName AssemblyAccessToAssemblyName => new(_assembly);
        public string? PrivateAccessToTypeName { get; }

        public static XamlAccessLevel AssemblyAccessTo(Assembly assembly)
        {
            ArgumentNullException.ThrowIfNull(assembly);
            return new(assembly.FullName!, null);
        }

        public static XamlAccessLevel AssemblyAccessTo(AssemblyName assemblyName)
        {
            ArgumentNullException.ThrowIfNull(assemblyName);
            return new(assemblyName.FullName, null);
        }

        public static XamlAccessLevel PrivateAccessTo(Type type)
        {
            ArgumentNullException.ThrowIfNull(type);
            return new(type.Assembly.FullName!, type.FullName);
        }

        public static XamlAccessLevel PrivateAccessTo(string assemblyQualifiedTypeName)
        {
            ArgumentNullException.ThrowIfNull(assemblyQualifiedTypeName);
            // The comma behind the name of the type: those inside of brackets belong to its arguments.
            var depth = 0;
            for (var i = 0; i < assemblyQualifiedTypeName.Length; i++)
            {
                var c = assemblyQualifiedTypeName[i];
                if (c == '[') depth++;
                else if (c == ']') depth--;
                else if (c == ',' && depth == 0) return new(new AssemblyName(assemblyQualifiedTypeName[(i + 1)..].Trim()).FullName, assemblyQualifiedTypeName[..i].Trim());
            }
            throw new ArgumentException("The name of the type has to come with that of its assembly.", nameof(assemblyQualifiedTypeName));
        }
    }
}

namespace System.Media
{
    using System.ComponentModel;
    using System.Diagnostics;
    using System.Runtime.InteropServices;
    using System.Runtime.Serialization;

    /// <summary>
    /// Plays a file through Windows, or through the player that the system has; where there is none it stays silent. So it does while an
    /// agent works in an app: nobody has pressed anything then who would expect a sound.
    /// </summary>
    internal static class Player
    {
        private static Process? _now;

        [DllImport("winmm.dll", EntryPoint = "PlaySoundW", CharSet = CharSet.Unicode)] private static extern bool PlaySound(string? file, nint module, int how);
        [DllImport("user32.dll")] private static extern bool MessageBeep(int type);

        public static void Beep(int type)
        {
            if (OperatingSystem.IsWindows() && Portable.Windows.Desktop.Apart == null) MessageBeep(type);
        }

        public static void Play(string? file, bool wait, bool again)
        {
            if (Portable.Windows.Desktop.Apart != null) return;
            // A file name, and no sound of the system instead.
            if (OperatingSystem.IsWindows()) { PlaySound(file, 0, file == null ? 0 : 0x20002 | (wait ? 0 : 1) | (again ? 8 : 0)); return; }
            try { _now?.Kill(); } catch (Exception e) when (e is InvalidOperationException or Win32Exception) { /* It is over already. */ }
            _now = null;
            if (file == null) return;
            foreach (var player in OperatingSystem.IsMacOS() ? ["afplay"] : new[] { "pw-play", "paplay", "aplay" })
                try
                {
                    _now = Process.Start(new ProcessStartInfo(player, [file]) { UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true });
                    if (_now == null) continue;
                    var p = _now;
                    if (wait) p.WaitForExit();
                    else if (again) { p.EnableRaisingEvents = true; p.Exited += (_, _) => { if (_now == p) Play(file, false, true); }; }
                    return;
                }
                catch (Win32Exception) { /* There is no such player, the next one. */ }
        }
    }

    public class SystemSound
    {
        private readonly int _type;
        internal SystemSound(int type) => _type = type;
        public void Play() => Player.Beep(_type);
    }

    public static class SystemSounds
    {
        public static SystemSound Asterisk { get; } = new(0x40);
        public static SystemSound Beep { get; } = new(0);
        public static SystemSound Exclamation { get; } = new(0x30);
        public static SystemSound Hand { get; } = new(0x10);
        public static SystemSound Question { get; } = new(0x20);
    }

    public class SoundPlayer : Component, ISerializable
    {
        private string _location = "";
        private Stream? _stream;
        private string? _file;

        public SoundPlayer() { }
        public SoundPlayer(string soundLocation) => _location = soundLocation ?? "";
        public SoundPlayer(Stream? stream) => _stream = stream;
        protected SoundPlayer(SerializationInfo serializationInfo, StreamingContext context) => throw new PlatformNotSupportedException();

        public int LoadTimeout { get; set; } = 10000;
        public object? Tag { get; set; }
        public bool IsLoadCompleted => _file != null;

        public string SoundLocation
        {
            get => _location;
            set { if (_location == (value ?? "")) return; _location = value ?? ""; _stream = null; Forget(); OnSoundLocationChanged(EventArgs.Empty); }
        }
        public Stream? Stream
        {
            get => _stream;
            set { if (_stream == value) return; _stream = value; _location = ""; Forget(); OnStreamChanged(EventArgs.Empty); }
        }

        public event AsyncCompletedEventHandler? LoadCompleted;
        public event EventHandler? SoundLocationChanged;
        public event EventHandler? StreamChanged;

        public void Load()
        {
            if (_file != null) return;
            if (_stream != null)
            {
                var to = Path.Combine(Path.GetTempPath(), $"{Guid.NewGuid():n}.wav");
                using (var f = File.Create(to)) _stream.CopyTo(f);
                _file = to;
            }
            else
            {
                var from = _location.StartsWith("file:", StringComparison.OrdinalIgnoreCase) ? new Uri(_location).LocalPath : _location;
                _file = File.Exists(from) ? Path.GetFullPath(from) : throw new FileNotFoundException("There is no sound at this place.", _location);
            }
            OnLoadCompleted(new AsyncCompletedEventArgs(null, false, null));
        }

        public void LoadAsync() => Load();
        public void Play() { Load(); Player.Play(_file, false, false); }
        public void PlaySync() { Load(); Player.Play(_file, true, false); }
        public void PlayLooping() { Load(); Player.Play(_file, false, true); }
        public void Stop() => Player.Play(null, false, false);

        protected virtual void OnLoadCompleted(AsyncCompletedEventArgs e) => LoadCompleted?.Invoke(this, e);
        protected virtual void OnSoundLocationChanged(EventArgs e) => SoundLocationChanged?.Invoke(this, e);
        protected virtual void OnStreamChanged(EventArgs e) => StreamChanged?.Invoke(this, e);

        protected override void Dispose(bool disposing)
        {
            Forget();
            base.Dispose(disposing);
        }

        void ISerializable.GetObjectData(SerializationInfo info, StreamingContext context) => throw new PlatformNotSupportedException();

        private void Forget()
        {
            var own = _file != null && _location.Length == 0 ? _file : null;
            _file = null;
            if (own != null) try { File.Delete(own); } catch (IOException) { /* It is being played; the system clears this folder. */ }
        }
    }
}
#endif

#if BUILD_SYSTEM_WINDOWS_FORMS
using System.Collections;
using System.Globalization;
using System.Linq;
using System.Runtime.CompilerServices;

namespace Portable
{
    using System.ComponentModel;
    using System.Drawing;

    /// <summary>The help of apps is shown by the program around them, if it wants to.</summary>
    public static class HelpOfApps
    {
        /// <summary>Gets the file, the page to begin with, and the window that asks. Says whether it has shown the help. Without it, or when it says no, the system opens the file.</summary>
        public static Func<string, string?, System.Windows.Window?, bool>? Show { get; set; }
    }
}

namespace System.Windows.Forms
{
    using System.ComponentModel;
    using System.Drawing;

    using Point = System.Drawing.Point;
    using W = System.Windows.Controls;

    /// <summary>Opens a file or a page with help.</summary>
    public static class Help
    {
        public static void ShowHelp(Control? parent, string? url) => ShowHelp(parent, url, HelpNavigator.TableOfContents, null);
        public static void ShowHelp(Control? parent, string? url, HelpNavigator navigator) => ShowHelp(parent, url, navigator, null);
        public static void ShowHelp(Control? parent, string? url, string? keyword) => ShowHelp(parent, url, string.IsNullOrEmpty(keyword) ? HelpNavigator.TableOfContents : HelpNavigator.Topic, keyword);
        public static void ShowHelpIndex(Control? parent, string? url) => ShowHelp(parent, url, HelpNavigator.Index, null);
        public static void ShowPopup(Control? parent, string? caption, Point location) => MessageBox.Show(parent, caption ?? "", "Help");
        public static void ShowHelp(Control? parent, string? url, HelpNavigator command, object? parameter)
        {
            if (string.IsNullOrEmpty(url)) return;
            // The page may stand behind the name of the file: "file.chm::/page.htm".
            var parts = url.Split("::", 2);
            var file = parts[0] is var f && f.StartsWith("file:", StringComparison.OrdinalIgnoreCase) && Uri.TryCreate(f, UriKind.Absolute, out var u) ? u.LocalPath : f;
            foreach (var before in new[] { "mk:@MSITStore:", "ms-its:", "its:" }) if (file.StartsWith(before, StringComparison.OrdinalIgnoreCase)) file = file[before.Length..];
            var page = command == HelpNavigator.Topic && parameter is string { Length: > 0 } p ? p : parts.Length > 1 ? parts[1] : null;
            CommonDialog.OnUi(() =>
            {
                if (IO.File.Exists(file)) file = IO.Path.GetFullPath(file);
                else if (!Uri.TryCreate(file, UriKind.Absolute, out var at) || at.IsFile) { MessageBox.Show(parent, $"The help file does not exist.\n{file}", "Help", MessageBoxButtons.OK, MessageBoxIcon.Information); return false; }
                if (Portable.HelpOfApps.Show?.Invoke(file, page, CommonDialog.Front) == true) return true;
                try { Portable.Windows.Desktop.Asking.Host.Open(file); return true; }
                catch (Win32Exception e) { MessageBox.Show(parent, $"The help cannot be opened.\n{file}\n{e.Message}", "Help", MessageBoxButtons.OK, MessageBoxIcon.Information); return false; }
            });
        }
    }

    /// <summary>Puts a sign beside a control whose value is wrong, and says why when the mouse is over it.</summary>
    public class ErrorProvider : Component, ISupportInitialize
    {
        private static readonly ConditionalWeakTable<Control, Sign> All = [];
        private readonly HashSet<Control> _mine = [];
        public ErrorProvider() { }
        public ErrorProvider(ContainerControl parentControl) => ContainerControl = parentControl;
        public ErrorProvider(IContainer container) => container.Add(this);
        public ContainerControl? ContainerControl { get; set; }
        /// <summary>The sign does not blink here.</summary>
        public ErrorBlinkStyle BlinkStyle { get; set; }
        public int BlinkRate { get; set { ArgumentOutOfRangeException.ThrowIfNegative(value); field = value; } } = 250;
        public Icon? Icon { get; set; }
        public object? Tag { get; set; }
        public bool HasErrors => _mine.Any(c => GetError(c) != "");
        private Sign Of(Control c) { ArgumentNullException.ThrowIfNull(c); _mine.Add(c); return All.GetOrCreateValue(c); }
        private void Tell(Control c, Action<Sign> how) { var s = Of(c); how(s); if (c.Parent is { HasFace: true } p) p.Face.Field.Take(); c.Put(); }
        public string GetError(Control control) => Of(control).Error;
        public void SetError(Control control, string? value) => Tell(control, s => s.Error = value ?? "");
        public ErrorIconAlignment GetIconAlignment(Control control) => Of(control).Alignment;
        public void SetIconAlignment(Control control, ErrorIconAlignment value) => Tell(control, s => s.Alignment = value);
        public int GetIconPadding(Control control) => Of(control).Gap;
        public void SetIconPadding(Control control, int padding) => Tell(control, s => s.Gap = padding);
        public void Clear() { foreach (var c in _mine) if (GetError(c) != "") SetError(c, null); }
        public bool CanExtend(object? extendee) => extendee is Control and not Form;
        public void BeginInit() { }
        public void EndInit() { }
        protected override void Dispose(bool disposing) { if (disposing) Clear(); base.Dispose(disposing); }

        internal static Sign? Beside(Control c) => All.TryGetValue(c, out var s) && s.Error != "" ? s : null;

        internal sealed class Sign
        {
            private const int Side = 16;
            public string Error = "";
            public ErrorIconAlignment Alignment = ErrorIconAlignment.MiddleRight;
            public int Gap;
            private W.Border? _made;
            /// <summary>What is seen: it lies where the control lies, beside it.</summary>
            public UIElement Element(Control of)
            {
                var b = _made ??= new() { Width = Side, Height = Side, CornerRadius = new(Side / 2.0), Background = System.Windows.Media.Brushes.Firebrick, Child = new W.TextBlock { Text = "!", FontWeight = FontWeights.Bold, Foreground = System.Windows.Media.Brushes.White, HorizontalAlignment = System.Windows.HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center } };
                b.ToolTip = Error;
                System.Windows.Automation.AutomationProperties.SetName(b, Error);
                Stand(of.Bounds);
                return b;
            }
            public void Stand(Rectangle beside)
            {
                if (_made == null) return;
                var isLeft = Alignment is ErrorIconAlignment.TopLeft or ErrorIconAlignment.MiddleLeft or ErrorIconAlignment.BottomLeft;
                W.Canvas.SetLeft(_made, isLeft ? beside.Left - Gap - Side : beside.Right + Gap);
                W.Canvas.SetTop(_made, Alignment switch
                {
                    ErrorIconAlignment.TopLeft or ErrorIconAlignment.TopRight => beside.Top,
                    ErrorIconAlignment.BottomLeft or ErrorIconAlignment.BottomRight => beside.Bottom - Side,
                    _ => beside.Top + (beside.Height - Side) / 2,
                });
            }
        }
    }
}

namespace System.Windows.Forms
{
    using System.ComponentModel;
    using System.Drawing;
    using System.Drawing.Printing;
    using System.Windows.Threading;
    using Point = System.Drawing.Point;
    using Size = System.Drawing.Size;
    using W = System.Windows.Controls;

    // Strips with buttons, and menus.

    public abstract class ToolStripItem : Component
    {
        internal ToolStripItemCollection? In;
        private FrameworkElement? _made;
        private protected ToolStripItem() { }
        private protected ToolStripItem(string? text, Image? image, EventHandler? onClick) { Text = text ?? ""; Image = image; if (onClick != null) Click += onClick; }
        public virtual string Text { get; set { field = value ?? ""; Put(); } } = "";
        public string Name { get; set; } = "";
        public object? Tag { get; set; }
        public virtual Image? Image { get; set { field = value; Put(); } }
        public virtual bool Enabled { get; set { field = value; Put(); } } = true;
        public bool Visible { get; set { field = value; Put(); } } = true;
        public bool Available { get => Visible; set => Visible = value; }
        public string? ToolTipText { get; set { field = value; Put(); } }
        public ToolStripItemAlignment Alignment { get; set; }
        public virtual ToolStripItemDisplayStyle DisplayStyle { get; set { field = value; Put(); } } = ToolStripItemDisplayStyle.ImageAndText;
        public TextImageRelation TextImageRelation { get; set; } = TextImageRelation.ImageBeforeText;
        public System.Drawing.Color ImageTransparentColor { get; set; }
        public virtual bool AutoSize { get; set; } = true;
        public virtual Size Size { get; set { field = value; Put(); } }
        public int Width { get => Size.Width; set => Size = new(value, Size.Height); }
        public int Height { get => Size.Height; set => Size = new(Size.Width, value); }
        public ToolStrip? Owner => In?.Strip;
        public event EventHandler? Click;
        protected virtual void OnClick(EventArgs e) => Click?.Invoke(this, e);
        public void PerformClick() => Press();
        internal void Press() { if (!Enabled) return; OnClick(EventArgs.Empty); In?.Say(this); }

        internal FrameworkElement Element { get { if (_made == null) { _made = Make(); Put(); } return _made; } }
        internal abstract FrameworkElement Make();
        internal object Look
        {
            get
            {
                var (text, image) = ((DisplayStyle & ToolStripItemDisplayStyle.Text) != 0 && Text != "", (DisplayStyle & ToolStripItemDisplayStyle.Image) != 0 ? Looks.Of(Image) : null);
                if (image == null) return Looks.Access(Text);
                var all = new W.StackPanel { Orientation = W.Orientation.Horizontal };
                all.Children.Add(new W.Image { Source = image, Width = 16, Height = 16 });
                if (text) all.Children.Add(new W.AccessText { Text = Looks.Access(Text), Margin = new(4, 0, 0, 0) });
                return all;
            }
        }
        internal virtual void Put()
        {
            if (_made is not { } m) return;
            m.IsEnabled = Enabled;
            m.Visibility = Visible ? Visibility.Visible : Visibility.Collapsed;
            m.ToolTip = string.IsNullOrEmpty(ToolTipText) ? null : ToolTipText;
            if (!AutoSize && Width > 0) m.Width = Width;
            if (m is W.HeaderedItemsControl h) h.Header = Look; else if (m is W.ContentControl c) c.Content = Look;
        }
    }

    public class ToolStripItemCollection : Layout.ArrangedElementCollection, IList
    {
        private List<ToolStripItem> Items => (List<ToolStripItem>)Inner;
        internal readonly ToolStrip? Strip;
        internal Func<W.ItemCollection?> Shown;
        internal ToolStripItemCollection(ToolStrip? strip, Func<W.ItemCollection?> shown) : base(new List<ToolStripItem>()) => (Strip, Shown) = (strip, shown);
        public virtual ToolStripItem this[int index] => Items[index];
        public virtual ToolStripItem? this[string key] => Items.FirstOrDefault(i => string.Equals(i.Name, key, StringComparison.OrdinalIgnoreCase));
        public ToolStripItem Add(string? text) => Add(text, null, null);
        public ToolStripItem Add(Image? image) => Add(null, image, null);
        public ToolStripItem Add(string? text, Image? image) => Add(text, image, null);
        public ToolStripItem Add(string? text, Image? image, EventHandler? onClick)
        {
            ToolStripItem i = text == "-" ? new ToolStripSeparator() : Strip is null or ToolStripDropDown or MenuStrip ? new ToolStripMenuItem(text, image, onClick) : new ToolStripButton(text, image, onClick);
            Add(i);
            return i;
        }
        public int Add(ToolStripItem value) { Insert(Count, value); return IndexOf(value); }
        public void AddRange(params ToolStripItem[] toolStripItems) { foreach (var i in toolStripItems) Add(i); }
        public void AddRange(ToolStripItemCollection toolStripItems) { foreach (var i in toolStripItems.Items.ToArray()) Add(i); }
        public void Insert(int index, ToolStripItem value)
        {
            value.In?.Remove(value); // It lies in one only.
            value.In = this;
            Items.Insert(index = Math.Min(index, Count), value);
            Shown()?.Insert(index, value.Element);
        }
        public void Remove(ToolStripItem value) { if (IndexOf(value) is var i and >= 0) RemoveAt(i); }
        public void RemoveAt(int index) { Items[index].In = null; Items.RemoveAt(index); Shown()?.RemoveAt(index); }
        public virtual void RemoveByKey(string key) { if (this[key] is { } i) Remove(i); }
        public virtual void Clear() { while (Count > 0) RemoveAt(Count - 1); }
        public bool Contains(ToolStripItem value) => Items.Contains(value);
        public int IndexOf(ToolStripItem value) => Items.IndexOf(value);
        public virtual int IndexOfKey(string key) => this[key] is { } i ? IndexOf(i) : -1;
        public void CopyTo(ToolStripItem[] array, int index) => Items.CopyTo(array, index);
        public virtual bool ContainsKey(string key) => this[key] != null;
        private protected override void Put(int index, object value) => Insert(index, (ToolStripItem)value);
        private protected override void Take(int index) => RemoveAt(index);
        internal void Say(ToolStripItem i) => Strip?.Say(i);
        internal void Fill() { if (Shown() is { } s) { s.Clear(); foreach (var i in Items) s.Add(i.Element); } }
    }

    public class ToolStripButton : ToolStripItem
    {
        public ToolStripButton() { }
        public ToolStripButton(string? text) : this(text, null, null) { }
        public ToolStripButton(Image? image) : this(null, image, null) { }
        public ToolStripButton(string? text, Image? image) : this(text, image, null) { }
        public ToolStripButton(string? text, Image? image, EventHandler? onClick) : base(text, image, onClick) { }
        public bool CheckOnClick { get; set; }
        public bool Checked { get; set { if (field == value) return; field = value; Put(); CheckedChanged?.Invoke(this, EventArgs.Empty); } }
        public event EventHandler? CheckedChanged;
        internal override FrameworkElement Make() { var b = new W.Primitives.ToggleButton(); b.Click += (_, _) => { if (CheckOnClick) Checked = !Checked; else Put(); Press(); }; return b; }
        internal override void Put() { base.Put(); if (In != null && Owner is { HasFace: true }) ((W.Primitives.ToggleButton)Element).IsChecked = Checked; }
    }

    public class ToolStripLabel : ToolStripItem
    {
        public ToolStripLabel() { }
        public ToolStripLabel(string? text) : base(text, null, null) { }
        internal override FrameworkElement Make() { var l = new W.Label { Padding = new(3, 0, 3, 0), VerticalContentAlignment = VerticalAlignment.Center }; l.MouseLeftButtonUp += (_, _) => Press(); return l; }
    }
    public class ToolStripStatusLabel : ToolStripLabel
    {
        public ToolStripStatusLabel() { }
        public ToolStripStatusLabel(string? text) : base(text) { }
        public bool Spring { get; set; }
    }

    public class ToolStripSeparator : ToolStripItem
    {
        internal override FrameworkElement Make() => new W.Separator();
    }

    /// <summary>A control that stands in a strip.</summary>
    public class ToolStripControlHost : ToolStripItem
    {
        public ToolStripControlHost(Control c) { Control = c; base.Size = c.Size; }
        public ToolStripControlHost(Control c, string? name) : this(c) => Name = name ?? "";
        public Control Control { get; }
        public override string Text { get => Control?.Text ?? ""; set { if (Control != null) Control.Text = value ?? ""; } }
        public override bool Enabled { get => Control?.Enabled ?? true; set { if (Control != null) Control.Enabled = value; } }
        public override Size Size { get => base.Size; set { base.Size = value; if (Control != null) Control.Size = value; } }
        internal override FrameworkElement Make() => Control.Face;
        internal override void Put() { base.Put(); if (In != null && Width > 0) Element.Width = Width; }
    }

    public class ToolStripTextBox() : ToolStripControlHost(new TextBox())
    {
        public TextBox TextBox => (TextBox)Control;
    }

    public class ToolStripProgressBar() : ToolStripControlHost(new ProgressBar { Size = new(100, 15) })
    {
        public ToolStripProgressBar(string? name) : this() => Name = name ?? "";
        public ProgressBar ProgressBar => (ProgressBar)Control;
        public int Minimum { get => ProgressBar.Minimum; set => ProgressBar.Minimum = value; }
        public int Maximum { get => ProgressBar.Maximum; set => ProgressBar.Maximum = value; }
        public int Value { get => ProgressBar.Value; set => ProgressBar.Value = value; }
        public int Step { get => ProgressBar.Step; set => ProgressBar.Step = value; }
        public int MarqueeAnimationSpeed { get => ProgressBar.MarqueeAnimationSpeed; set => ProgressBar.MarqueeAnimationSpeed = value; }
        public ProgressBarStyle Style { get => ProgressBar.Style; set => ProgressBar.Style = value; }
        public void PerformStep() => ProgressBar.PerformStep();
        public void Increment(int value) => ProgressBar.Increment(value);
        internal override FrameworkElement Make() { var f = base.Make(); f.Height = Height; return f; }
    }

    public class ToolStripComboBox() : ToolStripControlHost(new ComboBox())
    {
        public ComboBox ComboBox => (ComboBox)Control;
        public ComboBox.ObjectCollection Items => ComboBox.Items;
        public int SelectedIndex { get => ComboBox.SelectedIndex; set => ComboBox.SelectedIndex = value; }
        public object? SelectedItem { get => ComboBox.SelectedItem; set => ComboBox.SelectedItem = value; }
        public ComboBoxStyle DropDownStyle { get => ComboBox.DropDownStyle; set => ComboBox.DropDownStyle = value; }
        public event EventHandler? SelectedIndexChanged { add => ComboBox.SelectedIndexChanged += value; remove => ComboBox.SelectedIndexChanged -= value; }
    }

    public abstract class ToolStripDropDownItem : ToolStripItem
    {
        private W.MenuItem? _item;
        private protected ToolStripDropDownItem(string? text, Image? image, EventHandler? onClick) : base(text, image, onClick) => DropDownItems = new(null, () => _item?.Items);
        public ToolStripItemCollection DropDownItems { get; }
        public bool HasDropDownItems => DropDownItems.Count > 0;
        public event EventHandler? DropDownOpening;
        protected virtual void OnDropDownOpening(EventArgs e) => DropDownOpening?.Invoke(this, e);
        internal W.MenuItem Menu
        {
            get
            {
                if (_item != null) return _item;
                _item = new();
                DropDownItems.Fill();
                _item.SubmenuOpened += (_, e) => { if (e.OriginalSource == _item) OnDropDownOpening(EventArgs.Empty); };
                _item.Click += (_, e) => { if (e.OriginalSource == _item) Press(); };
                return _item;
            }
        }
        internal override FrameworkElement Make() => Menu;
    }

    public class ToolStripMenuItem : ToolStripDropDownItem
    {
        public ToolStripMenuItem() : this(null, null, (EventHandler?)null) { }
        public ToolStripMenuItem(string? text) : this(text, null, (EventHandler?)null) { }
        public ToolStripMenuItem(string? text, Image? image) : this(text, image, (EventHandler?)null) { }
        public ToolStripMenuItem(string? text, Image? image, EventHandler? onClick) : base(text, image, onClick) { }
        public ToolStripMenuItem(string? text, Image? image, params ToolStripItem[]? dropDownItems) : this(text, image, (EventHandler?)null) => DropDownItems.AddRange(dropDownItems ?? []);
        public bool CheckOnClick { get; set; }
        public bool Checked { get; set { if (field == value) return; field = value; Put(); CheckedChanged?.Invoke(this, EventArgs.Empty); } }
        public Keys ShortcutKeys { get; set; }
        public string? ShortcutKeyDisplayString { get; set; }
        public event EventHandler? CheckedChanged;
        protected override void OnClick(EventArgs e) { if (CheckOnClick) Checked = !Checked; base.OnClick(e); }
        internal override void Put()
        {
            base.Put();
            if (In == null) return;
            var m = Menu;
            m.Header = Looks.Access(Text);
            m.Icon = Looks.Of(Image) is { } i ? new W.Image { Source = i, Width = 16, Height = 16 } : null;
            m.IsChecked = Checked;
            m.InputGestureText = ShortcutKeyDisplayString ?? (ShortcutKeys == 0 ? "" : ((ShortcutKeys & Keys.Control) != 0 ? "Ctrl+" : "") + ((ShortcutKeys & Keys.Alt) != 0 ? "Alt+" : "") + ((ShortcutKeys & Keys.Shift) != 0 ? "Shift+" : "") + (ShortcutKeys & Keys.KeyCode));
        }
    }

    public class ToolStripDropDownButton : ToolStripDropDownItem
    {
        public ToolStripDropDownButton() : this(null, null, null) { }
        public ToolStripDropDownButton(string? text) : this(text, null, null) { }
        public ToolStripDropDownButton(string? text, Image? image, EventHandler? onClick) : base(text, image, onClick) { }
        internal override FrameworkElement Make() { var m = new W.Menu { Background = System.Windows.Media.Brushes.Transparent }; m.Items.Add(Menu); return m; }
        internal override void Put() { base.Put(); if (In != null) Menu.Header = Look; }
    }

    /// <summary>A button with a second one beside it that opens a menu.</summary>
    public class ToolStripSplitButton : ToolStripDropDownItem
    {
        private W.Button? _button;
        public ToolStripSplitButton() : this(null, null, (EventHandler?)null) { }
        public ToolStripSplitButton(string? text) : this(text, null, (EventHandler?)null) { }
        public ToolStripSplitButton(Image? image) : this(null, image, (EventHandler?)null) { }
        public ToolStripSplitButton(string? text, Image? image) : this(text, image, (EventHandler?)null) { }
        public ToolStripSplitButton(string? text, Image? image, EventHandler? onClick) : base(text, image, onClick) { }
        public ToolStripSplitButton(string? text, Image? image, params ToolStripItem[]? dropDownItems) : this(text, image, (EventHandler?)null) => DropDownItems.AddRange(dropDownItems ?? []);
        public ToolStripItem? DefaultItem { get; set { if (field == value) return; field = value; DefaultItemChanged?.Invoke(this, EventArgs.Empty); } }
        public event EventHandler? ButtonClick, DefaultItemChanged;
        protected virtual void OnButtonClick(EventArgs e) { DefaultItem?.PerformClick(); ButtonClick?.Invoke(this, e); }
        public void PerformButtonClick() { if (Enabled) OnButtonClick(EventArgs.Empty); }
        internal override FrameworkElement Make()
        {
            _button = new();
            _button.Click += (_, _) => { Press(); PerformButtonClick(); };
            var more = new W.Menu { Background = System.Windows.Media.Brushes.Transparent, VerticalAlignment = VerticalAlignment.Center };
            more.Items.Add(Menu);
            Menu.Header = "▾";
            return new W.StackPanel { Orientation = W.Orientation.Horizontal, Children = { _button, more } };
        }
        internal override void Put() { base.Put(); _button?.Content = Look; }
    }

    public class ToolStrip : ScrollableControl
    {
        public ToolStrip() { Dock = DockStyle.Top; TabStop = false; Items = new(this, () => HasFace ? (Face.Inner as W.ItemsControl)?.Items : null); }
        public ToolStrip(params ToolStripItem[] items) : this() => Items.AddRange(items);
        protected override Size DefaultSize => new(100, 25);
        public virtual ToolStripItemCollection Items { get; }
        public ToolStripGripStyle GripStyle { get; set; } = ToolStripGripStyle.Visible;
        public Size ImageScalingSize { get; set; } = new(16, 16);
        public bool ShowItemToolTips { get; set; } = true;
        public bool Stretch { get; set; }
        public event ToolStripItemClickedEventHandler? ItemClicked;
        protected virtual void OnItemClicked(ToolStripItemClickedEventArgs e) => ItemClicked?.Invoke(this, e);
        internal void Say(ToolStripItem i) => OnItemClicked(new(i));
        internal virtual W.ItemsControl Bar() => new W.ToolBar { Focusable = false };
        internal override FrameworkElement Make() { var b = Bar(); foreach (ToolStripItem i in Items) b.Items.Add(i.Element); return b; }
    }
    public class MenuStrip : ToolStrip { protected override Size DefaultSize => new(200, 24); internal override W.ItemsControl Bar() => new W.Menu(); }
    public class StatusStrip : ToolStrip
    {
        public StatusStrip() => Dock = DockStyle.Bottom;
        protected override Size DefaultSize => new(200, 22);
        public bool SizingGrip { get; set; } = true;
        internal override W.ItemsControl Bar() => new W.Primitives.StatusBar();
    }
    /// <summary>The older bar at the lower edge. It shows its text or its panels.</summary>
    public class StatusBar : Control
    {
        public StatusBar() { Dock = DockStyle.Bottom; TabStop = false; Panels = new(this); }
        protected override Size DefaultSize => new(100, 22);
        public StatusBarPanelCollection Panels { get; }
        public bool ShowPanels { get; set { field = value; Put(); } }
        public bool SizingGrip { get; set; } = true;
        public event StatusBarPanelClickEventHandler? PanelClick;
        protected virtual void OnPanelClick(StatusBarPanelClickEventArgs e) => PanelClick?.Invoke(this, e);
        internal override FrameworkElement Make() => new W.Primitives.StatusBar();
        internal override void Put()
        {
            base.Put();
            if (!HasFace) return;
            var bar = (W.Primitives.StatusBar)Face.Inner!;
            bar.Items.Clear();
            if (!ShowPanels) { bar.Items.Add(new W.TextBlock { Text = Text }); return; }
            var row = new W.Grid();
            foreach (var p in Panels.All)
            {
                row.ColumnDefinitions.Add(new() { MinWidth = p.MinWidth, Width = p.AutoSize switch { StatusBarPanelAutoSize.Spring => new(1, GridUnitType.Star), StatusBarPanelAutoSize.Contents => GridLength.Auto, _ => new(p.Width) } });
                var text = new W.TextBlock { Text = p.Text, Margin = new(4, 0, 4, 0), TextTrimming = TextTrimming.CharacterEllipsis, TextAlignment = p.Alignment switch { HorizontalAlignment.Right => TextAlignment.Right, HorizontalAlignment.Center => TextAlignment.Center, _ => TextAlignment.Left }, ToolTip = p.ToolTipText == "" ? null : p.ToolTipText };
                text.MouseLeftButtonUp += (_, e) => { var at = e.GetPosition(Face); OnPanelClick(new(p, MouseButtons.Left, 1, (int)at.X, (int)at.Y)); };
                W.Grid.SetColumn(text, row.ColumnDefinitions.Count - 1);
                row.Children.Add(text);
            }
            bar.Items.Add(new W.Primitives.StatusBarItem { Content = row, HorizontalContentAlignment = System.Windows.HorizontalAlignment.Stretch, Padding = default });
        }

        public class StatusBarPanelCollection(StatusBar owner) : ShownItems<StatusBarPanel>, IList
        {
            internal new IReadOnlyList<StatusBarPanel> All => base.All;
            public virtual StatusBarPanel this[int index] { get => base.All[index]; set => Change(index, value); }
            public virtual StatusBarPanel? this[string? key] => base.All.Find(p => string.Equals(p.Name, key, StringComparison.OrdinalIgnoreCase));
            public virtual int Add(StatusBarPanel value) { Put(Count, value); return Count - 1; }
            public virtual StatusBarPanel Add(string? text) { var p = new StatusBarPanel { Text = text ?? "" }; Add(p); return p; }
            public virtual void AddRange(params StatusBarPanel[] panels) { foreach (var p in panels) Add(p); }
            public virtual void Insert(int index, StatusBarPanel value) => Put(index, value);
            public virtual void Remove(StatusBarPanel value) => TakeOut(value);
            public bool Contains(StatusBarPanel? panel) => panel != null && base.All.Contains(panel);
            public int IndexOf(StatusBarPanel? panel) => panel == null ? -1 : base.All.IndexOf(panel);
            private protected override void Comes(StatusBarPanel item) => item.Parent = owner;
            private protected override void Goes(StatusBarPanel item) => item.Parent = null;
            private protected override void Changed() => owner.Put();
        }
    }
    public class StatusBarPanel : Component, ISupportInitialize
    {
        public StatusBar? Parent { get; internal set; }
        public string Text { get; set { field = value ?? ""; Parent?.Put(); } } = "";
        public string Name { get; set; } = "";
        public object? Tag { get; set; }
        public int Width { get; set { field = value; Parent?.Put(); } } = 100;
        public int MinWidth { get; set { field = value; Parent?.Put(); } } = 10;
        public StatusBarPanelAutoSize AutoSize { get; set { field = value; Parent?.Put(); } } = StatusBarPanelAutoSize.None;
        public HorizontalAlignment Alignment { get; set { field = value; Parent?.Put(); } }
        public string ToolTipText { get; set { field = value ?? ""; Parent?.Put(); } } = "";
        public StatusBarPanelBorderStyle BorderStyle { get; set; } = StatusBarPanelBorderStyle.Sunken;
        public StatusBarPanelStyle Style { get; set; } = StatusBarPanelStyle.Text;
        public Icon? Icon { get; set; }
        public void BeginInit() { }
        public void EndInit() { }
        public override string ToString() => $"StatusBarPanel: {{{Text}}}";
    }

    public class ToolStripDropDown : ToolStrip
    {
        private W.ContextMenu? _menu;
        public ToolStripDropDown() => Items.Shown = () => _menu?.Items;
        public event CancelEventHandler? Opening;
        public event EventHandler? Opened;
        public event ToolStripDropDownClosedEventHandler? Closed;
        protected virtual void OnClosed(ToolStripDropDownClosedEventArgs e) => Closed?.Invoke(this, e);
        protected virtual void OnOpening(CancelEventArgs e) => Opening?.Invoke(this, e);
        protected virtual void OnOpened(EventArgs e) => Opened?.Invoke(this, e);
        internal W.ContextMenu Menu
        {
            get
            {
                if (_menu != null) return _menu;
                _menu = new();
                Items.Fill();
                _menu.Opened += (_, _) => { var e = new CancelEventArgs(); OnOpening(e); if (e.Cancel) _menu.IsOpen = false; else OnOpened(EventArgs.Empty); };
                _menu.Closed += (_, _) => OnClosed(new(ToolStripDropDownCloseReason.AppFocusChange));
                return _menu;
            }
        }
        public void Show(Control control, Point position) { Menu.PlacementTarget = control.Face; Menu.Placement = W.Primitives.PlacementMode.RelativePoint; (Menu.HorizontalOffset, Menu.VerticalOffset) = (position.X, position.Y); Menu.IsOpen = true; }
        public void Show(Control control, int x, int y) => Show(control, new Point(x, y));
        public void Show(Point screenLocation) { Menu.Placement = W.Primitives.PlacementMode.AbsolutePoint; (Menu.HorizontalOffset, Menu.VerticalOffset) = (screenLocation.X, screenLocation.Y); Menu.IsOpen = true; }
        public void Show(int x, int y) => Show(new Point(x, y));
        public void Close() { if (_menu != null) _menu.IsOpen = false; }
    }
    public class ContextMenuStrip : ToolStripDropDown
    {
        public ContextMenuStrip() { }
        public ContextMenuStrip(IContainer container) => container.Add(this);
    }

    // What has no face.

    public class ToolTip : Component
    {
        private static readonly System.Runtime.CompilerServices.ConditionalWeakTable<Control, string> All = [];
        public ToolTip() { }
        public ToolTip(IContainer cont) => cont.Add(this);
        public bool Active { get; set; } = true;
        public bool ShowAlways { get; set; }
        public int AutomaticDelay { get; set; } = 500;
        public int AutoPopDelay { get; set; } = 5000;
        public int InitialDelay { get; set; } = 500;
        public int ReshowDelay { get; set; } = 100;
        public string ToolTipTitle { get; set; } = "";
        public void SetToolTip(Control control, string? caption) { if (string.IsNullOrEmpty(caption)) All.Remove(control); else All.AddOrUpdate(control, caption); control.Put(); }
        public string GetToolTip(Control? control) => control != null && Of(control) is { } t ? t : "";
        public void RemoveAll() { foreach (var (c, _) in All.ToArray()) SetToolTip(c, null); }
        internal static string? Of(Control c) => All.TryGetValue(c, out var t) ? t : null;
    }

    public class Timer : Component
    {
        private readonly Lazy<DispatcherTimer> _timer;
        public Timer() => _timer = new(() => { var t = new DispatcherTimer(); t.Tick += (_, _) => OnTick(EventArgs.Empty); return t; });
        public Timer(IContainer container) : this() => container.Add(this);
        public int Interval { get; set { field = value; if (_timer.IsValueCreated) _timer.Value.Interval = TimeSpan.FromMilliseconds(value); } } = 100;
        public virtual bool Enabled { get => _timer.IsValueCreated && _timer.Value.IsEnabled; set { if (value == Enabled) return; _timer.Value.Interval = TimeSpan.FromMilliseconds(Interval); if (value) _timer.Value.Start(); else _timer.Value.Stop(); } }
        public object? Tag { get; set; }
        public event EventHandler? Tick;
        protected virtual void OnTick(EventArgs e) => Tick?.Invoke(this, e);
        public void Start() => Enabled = true;
        public void Stop() => Enabled = false;
        protected override void Dispose(bool disposing) { if (disposing) Stop(); base.Dispose(disposing); }
    }

    public sealed class Cursor : IDisposable
    {
        internal readonly System.Windows.Input.Cursor Its;
        internal Cursor(System.Windows.Input.Cursor its) => Its = its;
        public Cursor(IO.Stream stream) => Its = new(stream);
        public Cursor(string fileName) => Its = new(IO.Path.GetFullPath(fileName));
        public static Cursor? Current { get => System.Windows.Input.Mouse.OverrideCursor is { } c ? new(c) : Cursors.Default; set => System.Windows.Input.Mouse.OverrideCursor = value == null || value == Cursors.Default ? null : value.Its; }
        public static Point Position
        {
            get
            {
                if (CommonDialog.Front is not { } w || PresentationSource.FromVisual(w) == null) return default;
                var p = w.PointToScreen(System.Windows.Input.Mouse.GetPosition(w));
                return new((int)p.X, (int)p.Y);
            }
            set { } // The mouse is its user's.
        }
        public static void Show() { }
        public static void Hide() { }
        public void Dispose() { }
        public override bool Equals(object? obj) => obj is Cursor c && ReferenceEquals(c.Its, Its);
        public override int GetHashCode() => Its.GetHashCode();
        public static bool operator ==(Cursor? a, Cursor? b) => Equals(a, b);
        public static bool operator !=(Cursor? a, Cursor? b) => !Equals(a, b);
    }

    public static class Cursors
    {
        private static readonly Dictionary<string, Cursor> All = [];
        private static Cursor Of(System.Windows.Input.Cursor c, [System.Runtime.CompilerServices.CallerMemberName] string name = "") { lock (All) return All.TryGetValue(name, out var made) ? made : All[name] = new(c); }
        public static Cursor Default => Of(System.Windows.Input.Cursors.Arrow);
        public static Cursor Arrow => Of(System.Windows.Input.Cursors.Arrow);
        public static Cursor AppStarting => Of(System.Windows.Input.Cursors.AppStarting);
        public static Cursor Cross => Of(System.Windows.Input.Cursors.Cross);
        public static Cursor Hand => Of(System.Windows.Input.Cursors.Hand);
        public static Cursor Help => Of(System.Windows.Input.Cursors.Help);
        public static Cursor IBeam => Of(System.Windows.Input.Cursors.IBeam);
        public static Cursor No => Of(System.Windows.Input.Cursors.No);
        public static Cursor SizeAll => Of(System.Windows.Input.Cursors.SizeAll);
        public static Cursor SizeNESW => Of(System.Windows.Input.Cursors.SizeNESW);
        public static Cursor SizeNS => Of(System.Windows.Input.Cursors.SizeNS);
        public static Cursor SizeNWSE => Of(System.Windows.Input.Cursors.SizeNWSE);
        public static Cursor SizeWE => Of(System.Windows.Input.Cursors.SizeWE);
        public static Cursor HSplit => Of(System.Windows.Input.Cursors.SizeNS);
        public static Cursor VSplit => Of(System.Windows.Input.Cursors.SizeWE);
        public static Cursor WaitCursor => Of(System.Windows.Input.Cursors.Wait);
    }

    public static class SystemInformation
    {
        public static Size DragSize => new(4, 4);
        public static Size DoubleClickSize => new(4, 4);
        public static int DoubleClickTime => 500;
        public static int HorizontalScrollBarHeight => (int)SystemParameters.HorizontalScrollBarHeight;
        public static int VerticalScrollBarWidth => (int)SystemParameters.VerticalScrollBarWidth;
        public static int MouseWheelScrollLines => 3;
        public static bool HighContrast => false;
        public static Size PrimaryMonitorSize => Screen.PrimaryScreen!.Bounds.Size;
        public static Rectangle WorkingArea => Screen.PrimaryScreen!.WorkingArea;
        public static string ComputerName => Environment.MachineName;
        public static string UserName => Environment.UserName;
    }

    /// <summary>The screen. Only the first one is known here.</summary>
    public class Screen
    {
        private Screen() { }
        public static Screen? PrimaryScreen { get; } = new();
        public static Screen[] AllScreens => [PrimaryScreen!];
        public bool Primary => true;
        public string DeviceName => "DISPLAY1";
        public Rectangle Bounds => new(0, 0, (int)SystemParameters.PrimaryScreenWidth, (int)SystemParameters.PrimaryScreenHeight);
        public Rectangle WorkingArea { get { var a = SystemParameters.WorkArea; return new((int)a.X, (int)a.Y, (int)a.Width, (int)a.Height); } }
        public static Screen FromControl(Control control) => PrimaryScreen!;
        public static Screen FromHandle(IntPtr hwnd) => PrimaryScreen!;
        public static Screen FromPoint(Point point) => PrimaryScreen!;
        public static Rectangle GetWorkingArea(Control ctl) => PrimaryScreen!.WorkingArea;
        public static Rectangle GetWorkingArea(Point pt) => PrimaryScreen!.WorkingArea;
        public static Rectangle GetWorkingArea(Rectangle rect) => PrimaryScreen!.WorkingArea;
    }

    public static class Clipboard
    {
        public static void SetText(string text) => System.Windows.Clipboard.SetText(text);
        public static string GetText() => System.Windows.Clipboard.GetText();
        public static bool ContainsText() => System.Windows.Clipboard.ContainsText();
        public static void Clear() => System.Windows.Clipboard.Clear();
        public static IDataObject? GetDataObject() => System.Windows.Clipboard.GetDataObject() is { } its ? new DataObject(its) : null;
        public static void SetDataObject(object data) => SetDataObject(data, false);
        public static void SetDataObject(object data, bool copy) => System.Windows.Clipboard.SetDataObject(data is DataObject d ? d.Its : data, copy);
    }

    public interface IDataObject
    {
        object? GetData(string format, bool autoConvert);
        object? GetData(string format);
        object? GetData(Type format);
        void SetData(string format, bool autoConvert, object? data);
        void SetData(string format, object? data);
        void SetData(Type format, object? data);
        void SetData(object? data);
        bool GetDataPresent(string format, bool autoConvert);
        bool GetDataPresent(string format);
        bool GetDataPresent(Type format);
        string[] GetFormats(bool autoConvert);
        string[] GetFormats();
    }

    /// <summary>Data that is copied or dragged, in one form or several. WPF holds it.</summary>
    public class DataObject : IDataObject
    {
        internal readonly System.Windows.IDataObject Its;
        internal DataObject(System.Windows.IDataObject its) => Its = its;
        public DataObject() : this(new System.Windows.DataObject()) { }
        public DataObject(object data) : this(new System.Windows.DataObject(data)) { }
        public DataObject(string format, object data) : this(new System.Windows.DataObject(format, data)) { }
        public virtual object? GetData(string format, bool autoConvert) => Its.GetData(format, autoConvert);
        public virtual object? GetData(string format) => Its.GetData(format);
        public virtual object? GetData(Type format) => Its.GetData(format);
        public virtual void SetData(string format, bool autoConvert, object? data) => Its.SetData(format, data, autoConvert);
        public virtual void SetData(string format, object? data) => Its.SetData(format, data);
        public virtual void SetData(Type format, object? data) => Its.SetData(format, data);
        public virtual void SetData(object? data) => Its.SetData(data);
        public virtual bool GetDataPresent(string format, bool autoConvert) => Its.GetDataPresent(format, autoConvert);
        public virtual bool GetDataPresent(string format) => Its.GetDataPresent(format);
        public virtual bool GetDataPresent(Type format) => Its.GetDataPresent(format);
        public virtual string[] GetFormats(bool autoConvert) => Its.GetFormats(autoConvert);
        public virtual string[] GetFormats() => Its.GetFormats();
    }

    /// <summary>The names of the forms that data has. They are the same everywhere in Windows.</summary>
    public static class DataFormats
    {
        public static readonly string Text = System.Windows.DataFormats.Text, UnicodeText = System.Windows.DataFormats.UnicodeText, OemText = System.Windows.DataFormats.OemText, Rtf = System.Windows.DataFormats.Rtf,
            Html = System.Windows.DataFormats.Html, CommaSeparatedValue = System.Windows.DataFormats.CommaSeparatedValue, StringFormat = System.Windows.DataFormats.StringFormat, Serializable = System.Windows.DataFormats.Serializable,
            FileDrop = System.Windows.DataFormats.FileDrop, Bitmap = System.Windows.DataFormats.Bitmap, Dib = System.Windows.DataFormats.Dib, Tiff = System.Windows.DataFormats.Tiff, Palette = System.Windows.DataFormats.Palette,
            EnhancedMetafile = System.Windows.DataFormats.EnhancedMetafile, MetafilePict = System.Windows.DataFormats.MetafilePicture, SymbolicLink = System.Windows.DataFormats.SymbolicLink, Dif = System.Windows.DataFormats.Dif,
            PenData = System.Windows.DataFormats.PenData, Riff = System.Windows.DataFormats.Riff, WaveAudio = System.Windows.DataFormats.WaveAudio, Locale = System.Windows.DataFormats.Locale;
    }

    public sealed class Application
    {
        private Application() { }
        public static string ExecutablePath => Environment.ProcessPath ?? "";
        public static string StartupPath => AppContext.BaseDirectory.TrimEnd(IO.Path.DirectorySeparatorChar);
        public static string ProductName => Reflection.Assembly.GetEntryAssembly()?.GetCustomAttributes(typeof(Reflection.AssemblyProductAttribute), false).OfType<Reflection.AssemblyProductAttribute>().FirstOrDefault()?.Product ?? "";
        public static string ProductVersion => Reflection.Assembly.GetEntryAssembly()?.GetName().Version?.ToString() ?? "";
        public static bool MessageLoop => Control.CanShow;
        public static bool RenderWithVisualStyles => true;
        public static FormCollection OpenForms => new(System.Windows.Application.Current is { } a ? a.Windows.Cast<Window>().Select(w => (w.Content as Place)?.Child is Face { Owner: Form f } ? f : null).OfType<Form>() : []);
        public static void EnableVisualStyles() { }
        public static void SetCompatibleTextRenderingDefault(bool defaultValue) { }
        public static void AddMessageFilter(IMessageFilter? value) { } // There are no messages to look at.
        public static void RemoveMessageFilter(IMessageFilter? value) { }
        /// <summary>Lets everything happen that waits.</summary>
        public static void DoEvents()
        {
            if (!Control.CanShow) return;
            var f = new DispatcherFrame();
            Dispatcher.CurrentDispatcher.BeginInvoke(DispatcherPriority.Background, () => f.Continue = false);
            Dispatcher.PushFrame(f);
        }
        public static void Run() => Dispatcher.Run();
        public static void Run(Form? mainForm)
        {
            if (mainForm == null) { Run(); return; }
            var f = new DispatcherFrame();
            mainForm.FormClosed += (_, _) => f.Continue = false;
            mainForm.Show();
            Dispatcher.PushFrame(f);
        }
        /// <summary>Closes the windows of the app that says it. The program goes on: it does not belong to the app.</summary>
        public static void Exit()
        {
            var app = Portable.Copies.Asking();
            System.Windows.Application.Current?.Dispatcher.Invoke(() => Form.Exit([.. OpenForms.Cast<Form>().Where(f => Portable.Copies.Of(f.GetType().Assembly) == app)]));
        }
        public static event EventHandler? ApplicationExit { add { if (System.Windows.Application.Current is { } a && value != null) a.Exit += (s, e) => value(s, e); } remove { } }
        public static event EventHandler? Idle { add { } remove { } }
    }
}

namespace System.Windows.Forms
{
    using System.ComponentModel;
    using System.Drawing;
    using System.Windows.Media;
    using Color = System.Drawing.Color;
    using Size = System.Drawing.Size;
    using W = System.Windows.Controls;

    public class Label : Control
    {
        public Label() => TabStop = false;
        protected override Size DefaultSize => new(100, 23);
        protected override Padding DefaultMargin => new(3, 0, 3, 0);
        public virtual ContentAlignment TextAlign { get; set { field = value; Put(); } } = ContentAlignment.TopLeft;
        public virtual BorderStyle BorderStyle { get; set { field = value; Put(); } }
        public Image? Image { get; set { field = value; Put(); } }
        public bool UseMnemonic { get; set; } = true;
        public bool AutoEllipsis { get; set; }
        public FlatStyle FlatStyle { get; set; } = FlatStyle.Standard;
        public bool UseCompatibleTextRendering { get; set; }
        internal override FrameworkElement Make() => new W.TextBlock { TextWrapping = TextWrapping.Wrap };
        internal override void Put()
        {
            base.Put();
            if (!HasFace) return;
            var t = (W.TextBlock)Face.Inner!;
            t.Text = UseMnemonic ? Text.Replace("&&", "\0", StringComparison.Ordinal).Replace("&", "", StringComparison.Ordinal).Replace('\0', '&') : Text;
            (t.HorizontalAlignment, t.VerticalAlignment, t.TextAlignment) = Looks.Of(TextAlign);
            t.Margin = Padding.Thick;
            if (AutoEllipsis) t.TextTrimming = TextTrimming.CharacterEllipsis;
            if (Image != null) Face.Background = Looks.Of(Image, ImageLayout.Center);
            Borders.Put(this, BorderStyle);
        }
    }

    public class LinkLabel : Label
    {
        public event LinkLabelLinkClickedEventHandler? LinkClicked;
        public Color LinkColor { get; set { field = value; Put(); } } = Color.FromArgb(0, 0, 255);
        public bool LinkVisited { get; set; }
        protected virtual void OnLinkClicked(LinkLabelLinkClickedEventArgs e) => LinkClicked?.Invoke(this, e);
        protected override void OnMouseClick(MouseEventArgs e) { base.OnMouseClick(e); OnLinkClicked(new(e.Button)); }
        internal override void Put()
        {
            base.Put();
            if (!HasFace) return;
            var t = (W.TextBlock)Face.Inner!;
            (t.Foreground, t.TextDecorations, t.Cursor) = (Looks.Of(LinkColor), TextDecorations.Underline, System.Windows.Input.Cursors.Hand);
        }
    }

    public interface IButtonControl { DialogResult DialogResult { get; set; } void NotifyDefault(bool value); void PerformClick(); }

    /// <summary>How the edge of a flat button looks.</summary>
    public class FlatButtonAppearance
    {
        private readonly ButtonBase _of;
        internal FlatButtonAppearance(ButtonBase of) => _of = of;
        public Color BorderColor { get; set { field = value; _of.Put(); } }
        public int BorderSize { get; set { ArgumentOutOfRangeException.ThrowIfNegative(value); field = value; _of.Put(); } } = 1;
        public Color CheckedBackColor { get; set; }
        public Color MouseDownBackColor { get; set; }
        public Color MouseOverBackColor { get; set; }
    }

    public abstract class ButtonBase : Control
    {
        private protected ButtonBase() { }
        protected override Size DefaultSize => new(75, 23);
        protected override ImeMode DefaultImeMode => ImeMode.Disable;
        public virtual ContentAlignment TextAlign { get; set { field = value; Put(); } } = ContentAlignment.MiddleCenter;
        // It has a picture of its own or one of a list. The one that is given last counts.
        public Image? Image { get => field ?? Listed?.Ready; set { field = value; if (value != null) (ImageList, ImageIndex, ImageKey) = (null, -1, ""); Put(); } }
        public ImageList? ImageList { get; set { if (value != null) Image = null; field = value; Put(); } }
        public int ImageIndex { get; set { if (value >= 0) (Image, ImageKey) = (null, ""); field = value; Put(); } } = -1;
        public string ImageKey { get; set { if (!string.IsNullOrEmpty(value)) (Image, ImageIndex) = (null, -1); field = value ?? ""; Put(); } } = "";
        private ImageList.Picture? Listed => ImageList?.Find(ImageIndex, ImageKey);
        public FlatButtonAppearance FlatAppearance => field ??= new(this);
        public ContentAlignment ImageAlign { get; set; } = ContentAlignment.MiddleCenter;
        public TextImageRelation TextImageRelation { get; set { field = value; Put(); } }
        public FlatStyle FlatStyle { get; set { field = value; Put(); } } = FlatStyle.Standard;
        public bool UseVisualStyleBackColor { get; set; }
        public bool UseMnemonic { get; set; } = true;
        public bool AutoEllipsis { get; set; }
        internal override bool ClicksItself => true;
        internal abstract W.Primitives.ButtonBase NewButton();
        internal override FrameworkElement Make() { var b = NewButton(); b.Click += (_, _) => OnClick(EventArgs.Empty); return b; }
        internal override void Put()
        {
            base.Put();
            if (!HasFace) return;
            var b = (W.Primitives.ButtonBase)Face.Inner!;
            (b.HorizontalContentAlignment, b.VerticalContentAlignment, _) = Looks.Of(TextAlign);
            if (FlatStyle == FlatStyle.Flat && this is Button)
            {
                b.BorderThickness = new(FlatAppearance.BorderSize);
                if (!FlatAppearance.BorderColor.IsEmpty) b.BorderBrush = Looks.Of(FlatAppearance.BorderColor);
            }
            if ((Listed?.Source ?? Looks.Of(Image)) is not { } picture) { b.Content = Looks.Access(Text, UseMnemonic); return; }
            var both = new W.StackPanel { Orientation = TextImageRelation is TextImageRelation.ImageAboveText or TextImageRelation.TextAboveImage ? W.Orientation.Vertical : W.Orientation.Horizontal };
            both.Children.Add(new W.Image { Source = picture, Stretch = Stretch.None });
            if (Text != "") both.Children.Insert(TextImageRelation is TextImageRelation.TextBeforeImage or TextImageRelation.TextAboveImage ? 0 : 1, new W.AccessText { Text = Looks.Access(Text, UseMnemonic), VerticalAlignment = VerticalAlignment.Center, Margin = new(both.Orientation == W.Orientation.Horizontal ? 3 : 0, 0, both.Orientation == W.Orientation.Horizontal ? 3 : 0, 0) });
            b.Content = both;
        }
    }

    public class Button : ButtonBase, IButtonControl
    {
        public virtual DialogResult DialogResult { get; set; }
        public AutoSizeMode AutoSizeMode { get; set; } = AutoSizeMode.GrowOnly;
        internal override W.Primitives.ButtonBase NewButton() => new W.Button();
        public virtual void NotifyDefault(bool value) { }
        public void PerformClick() { if (Enabled) OnClick(EventArgs.Empty); }
        protected override void OnClick(EventArgs e)
        {
            if (FindForm() is { } form) form.DialogResult = DialogResult; // Whoever hears of the click may still take the answer back.
            base.OnClick(e);
        }
    }

    public class CheckBox : ButtonBase
    {
        public CheckBox() => TextAlign = ContentAlignment.MiddleLeft;
        protected override Size DefaultSize => new(104, 24);
        public ContentAlignment CheckAlign { get; set; } = ContentAlignment.MiddleLeft;
        public bool AutoCheck { get; set; } = true;
        public bool ThreeState { get; set { field = value; Put(); } }
        public bool Checked { get => CheckState != CheckState.Unchecked; set { if (value != Checked) CheckState = value ? CheckState.Checked : CheckState.Unchecked; } }
        public CheckState CheckState
        {
            get;
            set { if (field == value) return; var was = Checked; field = value; Put(); if (was != Checked) OnCheckedChanged(EventArgs.Empty); OnCheckStateChanged(EventArgs.Empty); }
        }
        public event EventHandler? CheckedChanged, CheckStateChanged;
        protected virtual void OnCheckedChanged(EventArgs e) => CheckedChanged?.Invoke(this, e);
        protected virtual void OnCheckStateChanged(EventArgs e) => CheckStateChanged?.Invoke(this, e);
        internal override W.Primitives.ButtonBase NewButton() => new W.CheckBox();
        protected override void OnClick(EventArgs e)
        {
            if (AutoCheck && HasFace) CheckState = ((W.CheckBox)Face.Inner!).IsChecked switch { true => CheckState.Checked, false => CheckState.Unchecked, _ => CheckState.Indeterminate };
            else Put();
            base.OnClick(e);
        }
        internal override void Put() { base.Put(); if (HasFace) { var c = (W.CheckBox)Face.Inner!; c.IsThreeState = ThreeState; c.IsChecked = CheckState == CheckState.Indeterminate ? null : Checked; } }
    }

    public class RadioButton : ButtonBase
    {
        public RadioButton() => TextAlign = ContentAlignment.MiddleLeft;
        protected override Size DefaultSize => new(104, 24);
        public ContentAlignment CheckAlign { get; set; } = ContentAlignment.MiddleLeft;
        public bool AutoCheck { get; set; } = true;
        public bool Checked
        {
            get;
            set
            {
                if (field == value) return;
                field = value;
                Put();
                if (value && AutoCheck && Parent != null) foreach (Control c in Parent.Controls) if (c is RadioButton r && r != this) r.Checked = false; // One of those that stand together.
                OnCheckedChanged(EventArgs.Empty);
            }
        }
        public event EventHandler? CheckedChanged;
        protected virtual void OnCheckedChanged(EventArgs e) => CheckedChanged?.Invoke(this, e);
        public void PerformClick() => OnClick(EventArgs.Empty);
        internal override W.Primitives.ButtonBase NewButton() => new W.RadioButton { GroupName = Guid.NewGuid().ToString() };
        protected override void OnClick(EventArgs e) { if (AutoCheck) Checked = true; else Put(); base.OnClick(e); }
        internal override void Put() { base.Put(); if (HasFace) ((W.RadioButton)Face.Inner!).IsChecked = Checked; }
    }

    public abstract class TextBoxBase : Control
    {
        private protected TextBoxBase() { }
        internal override bool HearsRight => false;
        protected override Size DefaultSize => new(100, 20);
        public virtual bool ReadOnly { get; set { field = value; Put(); } }
        public virtual bool Multiline { get; set { field = value; Put(); } }
        public virtual bool WordWrap { get; set { field = value; Put(); } } = true;
        public bool AcceptsTab { get; set { field = value; Put(); } }
        public BorderStyle BorderStyle { get; set { field = value; Put(); } } = BorderStyle.Fixed3D;
        public virtual int MaxLength { get; set { field = value; Put(); } } = 32767;
        public bool HideSelection { get; set; } = true;
        public virtual int TextLength => Text.Length;
        public bool Modified { get; set; }
        public string[] Lines { get => Text.Replace("\r\n", "\n", StringComparison.Ordinal).Split('\n'); set => Text = string.Join(Between, value ?? []); }
        private protected virtual string Between => "\r\n";
        public void AppendText(string? text) { Text += text; if (Box is { } b) { b.CaretIndex = b.Text.Length; b.ScrollToEnd(); } }
        public void Clear() => Text = "";

        /// <summary>The text as it stands in the field.</summary>
        private protected virtual string Seen { get => Text; set => Text = value; }
        internal W.TextBox? Box => HasFace ? Face.Inner as W.TextBox : null;
        private W.PasswordBox? Secret => HasFace ? Face.Inner as W.PasswordBox : null;
        /// <summary>A field that does not show what is written in it.</summary>
        private protected W.PasswordBox NewSecret()
        {
            var p = new W.PasswordBox { Password = Text };
            p.PasswordChanged += (_, _) => Text = p.Password;
            return p;
        }
        private int _start, _length;
        public int SelectionStart { get => Box?.SelectionStart ?? _start; set { _start = value; Box?.Select(value, Box.SelectionLength); } }
        public virtual int SelectionLength { get => Box?.SelectionLength ?? _length; set { _length = value; Box?.Select(Box.SelectionStart, value); } }
        public virtual string SelectedText
        {
            get { if (Box is { } b) return b.SelectedText; var from = Math.Min(_start, TextLength); return Text.Substring(from, Math.Min(_length, TextLength - from)); }
            set { if (Box is { } b) b.SelectedText = value ?? ""; else Text = Text.Remove(_start, _length).Insert(_start, value ?? ""); }
        }
        public void Select(int start, int length) { (_start, _length) = (start, length); Box?.Select(start, length); }
        public void SelectAll() => Select(0, TextLength);
        public void DeselectAll() => SelectionLength = 0;
        public void ScrollToCaret() { if (Box is { } b) b.ScrollToLine(Math.Max(0, b.GetLineIndexFromCharacterIndex(b.CaretIndex))); }
        public void Copy() => Box?.Copy();
        public void Cut() => Box?.Cut();
        public void Paste() => Box?.Paste();
        public void Undo() { if (CanUndo) System.Windows.Input.ApplicationCommands.Undo.Execute(null, Box); }
        public bool CanUndo => Box is { } b && System.Windows.Input.ApplicationCommands.Undo.CanExecute(null, b);

        internal override FrameworkElement Make()
        {
            var b = new W.TextBox { Text = Seen };
            b.TextChanged += (_, _) => { if (b.Text == Seen) return; Modified = true; Seen = b.Text; };
            b.Select(_start, _length);
            return b;
        }
        internal virtual bool Returns => Multiline;
        internal override void Put()
        {
            base.Put();
            if (Secret is { } s && s.Password != Text) s.Password = Text;
            if (Box is not { } b) return;
            if (b.Text != Seen) b.Text = Seen;
            b.IsReadOnly = ReadOnly;
            b.AcceptsReturn = Returns;
            b.AcceptsTab = AcceptsTab;
            b.TextWrapping = Multiline && WordWrap ? TextWrapping.Wrap : TextWrapping.NoWrap;
            b.VerticalContentAlignment = Multiline ? VerticalAlignment.Top : VerticalAlignment.Center;
            b.MaxLength = MaxLength == 32767 ? 0 : MaxLength;
            if (BorderStyle == BorderStyle.None) b.BorderThickness = default;
        }
    }

    public class TextBox : TextBoxBase
    {
        public bool AcceptsReturn { get; set { field = value; Put(); } }
        public char PasswordChar { get; set; }
        public bool UseSystemPasswordChar { get; set; }
        public CharacterCasing CharacterCasing { get; set { field = value; Put(); } }
        public ScrollBars ScrollBars { get; set { field = value; Put(); } }
        public HorizontalAlignment TextAlign { get; set { field = value; Put(); } }
        public virtual string PlaceholderText { get; set; } = "";
        internal override FrameworkElement Make() => PasswordChar == 0 && !UseSystemPasswordChar ? base.Make() : NewSecret();
        internal override void Put()
        {
            base.Put();
            if (Box is not { } b) return;
            b.CharacterCasing = CharacterCasing switch { CharacterCasing.Upper => W.CharacterCasing.Upper, CharacterCasing.Lower => W.CharacterCasing.Lower, _ => W.CharacterCasing.Normal };
            b.TextAlignment = TextAlign switch { HorizontalAlignment.Right => TextAlignment.Right, HorizontalAlignment.Center => TextAlignment.Center, _ => TextAlignment.Left };
            if (!Multiline) return;
            b.VerticalScrollBarVisibility = (ScrollBars & ScrollBars.Vertical) != 0 ? W.ScrollBarVisibility.Visible : W.ScrollBarVisibility.Hidden;
            b.HorizontalScrollBarVisibility = (ScrollBars & ScrollBars.Horizontal) != 0 && !WordWrap ? W.ScrollBarVisibility.Visible : W.ScrollBarVisibility.Hidden;
        }
    }

    /// <summary>Takes a text in RTF and shows it without its looks.</summary>
    public class RichTextBox : TextBoxBase
    {
        private string? _rtf;
        public RichTextBox() => Multiline = true;
        protected override Size DefaultSize => new(100, 96);
        private protected override string Between => "\n";
        public override string Text { get => base.Text; set { _rtf = null; base.Text = (value ?? "").Replace("\r\n", "\n", StringComparison.Ordinal); } }
        public string? Rtf
        {
            get => _rtf ?? ToRtf(Text);
            set { base.Text = string.IsNullOrEmpty(value) ? "" : ToPlain(value); _rtf = string.IsNullOrEmpty(value) ? null : value; }
        }

        private static string ToPlain(string rtf)
        {
            var d = new System.Windows.Documents.FlowDocument();
            var all = new System.Windows.Documents.TextRange(d.ContentStart, d.ContentEnd);
            // RTF is ASCII, and everything else is written out in it.
            using (var s = new MemoryStream(System.Text.Encoding.Latin1.GetBytes(rtf))) all.Load(s, System.Windows.DataFormats.Rtf);
            all = new(d.ContentStart, d.ContentEnd);
            var text = all.Text.Replace("\r\n", "\n", StringComparison.Ordinal);
            return text.EndsWith('\n') ? text[..^1] : text;
        }

        private static string ToRtf(string text)
        {
            var d = new System.Windows.Documents.FlowDocument();
            foreach (var line in text.Split('\n')) d.Blocks.Add(new System.Windows.Documents.Paragraph(new System.Windows.Documents.Run(line)));
            using var s = new MemoryStream();
            new System.Windows.Documents.TextRange(d.ContentStart, d.ContentEnd).Save(s, System.Windows.DataFormats.Rtf);
            return System.Text.Encoding.Latin1.GetString(s.ToArray());
        }
        internal override void Put() { base.Put(); if (Box is { } b) b.VerticalScrollBarVisibility = W.ScrollBarVisibility.Auto; }
    }

    public class PictureBox : Control, ISupportInitialize
    {
        public PictureBox() => TabStop = false;
        protected override Size DefaultSize => new(100, 50);
        public Image? Image { get; set { field = value; if (value != null && SizeMode == PictureBoxSizeMode.AutoSize) Size = value.Size; Put(); } }
        public PictureBoxSizeMode SizeMode { get; set { field = value; if (value == PictureBoxSizeMode.AutoSize && Image != null) Size = Image.Size; Put(); } }
        public BorderStyle BorderStyle { get; set { field = value; Put(); } }
        public string? ImageLocation { get; set { field = value; if (value != null) Image = Image.FromFile(value); } }
        public void BeginInit() { }
        public void EndInit() { }
        internal override FrameworkElement Make() => new W.Image();
        internal override void Put()
        {
            base.Put();
            if (!HasFace) return;
            var i = (W.Image)Face.Inner!;
            i.Source = Looks.Of(Image);
            i.Stretch = SizeMode switch { PictureBoxSizeMode.StretchImage => Stretch.Fill, PictureBoxSizeMode.Zoom => Stretch.Uniform, _ => Stretch.None };
            (i.HorizontalAlignment, i.VerticalAlignment) = SizeMode is PictureBoxSizeMode.Normal or PictureBoxSizeMode.AutoSize ? (System.Windows.HorizontalAlignment.Left, VerticalAlignment.Top) : (System.Windows.HorizontalAlignment.Center, VerticalAlignment.Center);
            Borders.Put(this, BorderStyle);
        }
    }

    /// <summary>What has a value between two others.</summary>
    public abstract class RangeControl : Control
    {
        private protected RangeControl() { }
        private protected int From, To = 100, At;
        private protected void Go(int to, bool strict = true)
        {
            if (strict && (to < From || to > To)) throw new ArgumentOutOfRangeException(nameof(to), $"{to} is not between {From} and {To}.");
            to = Math.Clamp(to, From, To);
            if (At == to) return;
            At = to;
            Put();
            Moved();
        }
        private protected virtual void Moved() { }
        public int Minimum { get => From; set { From = value; To = Math.Max(To, value); Go(Math.Max(At, From)); Put(); } }
        public int Maximum { get => To; set { To = value; From = Math.Min(From, value); Go(Math.Min(At, To)); Put(); } }
        public int Value { get => At; set => Go(value); }
        internal override void Put()
        {
            base.Put();
            if (!HasFace) return;
            var (r, at) = ((W.Primitives.RangeBase)Face.Inner!, At);
            (r.Minimum, r.Maximum, r.Value) = (From, To, at);
        }
    }

    public class ProgressBar : RangeControl
    {
        public ProgressBar() => TabStop = false;
        protected override Size DefaultSize => new(100, 23);
        public int Step { get; set; } = 10;
        public int MarqueeAnimationSpeed { get; set; } = 100;
        public ProgressBarStyle Style { get; set { field = value; Put(); } }
        public void PerformStep() => Increment(Step);
        public void Increment(int value) => Go(At + value, false);
        internal override FrameworkElement Make() => new W.ProgressBar();
        internal override void Put() { base.Put(); if (HasFace) ((W.ProgressBar)Face.Inner!).IsIndeterminate = Style == ProgressBarStyle.Marquee; }
    }

    public class TrackBar : RangeControl, ISupportInitialize
    {
        public TrackBar() => To = 10;
        protected override Size DefaultSize => new(104, 45);
        public int SmallChange { get; set; } = 1;
        public int LargeChange { get; set; } = 5;
        public int TickFrequency { get; set { field = value; Put(); } } = 1;
        public TickStyle TickStyle { get; set { field = value; Put(); } } = TickStyle.BottomRight;
        public Orientation Orientation { get; set { field = value; Put(); } }
        public event EventHandler? ValueChanged, Scroll;
        protected virtual void OnValueChanged(EventArgs e) => ValueChanged?.Invoke(this, e);
        protected virtual void OnScroll(EventArgs e) => Scroll?.Invoke(this, e);
        private protected override void Moved() => OnValueChanged(EventArgs.Empty);
        public void BeginInit() { }
        public void EndInit() { }
        internal override FrameworkElement Make()
        {
            var s = new W.Slider { Minimum = From, Maximum = To, Value = At };
            s.ValueChanged += (_, e) => { var to = (int)Math.Round(e.NewValue); if (to == At) return; Go(to, false); OnScroll(EventArgs.Empty); };
            return s;
        }
        internal override void Put()
        {
            base.Put();
            if (!HasFace) return;
            var s = (W.Slider)Face.Inner!;
            (s.SmallChange, s.LargeChange, s.TickFrequency, s.Orientation) = (SmallChange, LargeChange, TickFrequency, (W.Orientation)(int)Orientation);
            s.TickPlacement = TickStyle switch { TickStyle.None => W.Primitives.TickPlacement.None, TickStyle.TopLeft => W.Primitives.TickPlacement.TopLeft, TickStyle.Both => W.Primitives.TickPlacement.Both, _ => W.Primitives.TickPlacement.BottomRight };
        }
    }

    public abstract class ScrollBar : RangeControl
    {
        private protected ScrollBar() => TabStop = false;
        public int SmallChange { get; set; } = 1;
        public int LargeChange { get; set; } = 10;
        public event EventHandler? ValueChanged;
        public event ScrollEventHandler? Scroll;
        protected virtual void OnValueChanged(EventArgs e) => ValueChanged?.Invoke(this, e);
        protected virtual void OnScroll(ScrollEventArgs se) => Scroll?.Invoke(this, se);
        private protected override void Moved() => OnValueChanged(EventArgs.Empty);
        internal abstract W.Orientation Way { get; }
        internal override FrameworkElement Make()
        {
            var b = new W.Primitives.ScrollBar { Orientation = Way, Minimum = From, Maximum = To, Value = At };
            b.ValueChanged += (_, e) => { var (was, to) = (At, (int)Math.Round(e.NewValue)); if (to == At) return; Go(to, false); OnScroll(new(ScrollEventType.ThumbPosition, was, to, (ScrollOrientation)(int)Way)); };
            return b;
        }
        internal override void Put() { base.Put(); if (!HasFace) return; var b = (W.Primitives.ScrollBar)Face.Inner!; (b.SmallChange, b.LargeChange, b.ViewportSize) = (SmallChange, LargeChange, LargeChange); }
    }
    public class HScrollBar : ScrollBar { protected override Size DefaultSize => new(80, 17); internal override W.Orientation Way => W.Orientation.Horizontal; }
    public class VScrollBar : ScrollBar { protected override Size DefaultSize => new(17, 80); internal override W.Orientation Way => W.Orientation.Vertical; }

    public class NumericUpDown : ContainerControl, ISupportInitialize
    {
        private readonly TextBox _box = new() { Dock = DockStyle.Fill };
        private decimal _value, _min, _max = 100;
        public NumericUpDown()
        {
            var keys = new Panel { Dock = DockStyle.Right, Width = 17 };
            foreach (var (text, by, dock) in new[] { ("▲", 1, DockStyle.Top), ("▼", -1, DockStyle.Fill) })
            {
                var b = new Button { Text = text, Dock = dock, Height = 10, TabStop = false };
                b.Click += (_, _) => { if (by > 0) UpButton(); else DownButton(); };
                keys.Controls.Add(b);
                b.BringToFront();
            }
            Controls.Add(_box);
            Controls.Add(keys);
            _box.Leave += (_, _) => Read();
            _box.KeyDown += (_, e) =>
            {
                if (e.KeyCode == Keys.Up) UpButton(); else if (e.KeyCode == Keys.Down) DownButton(); else if (e.KeyCode == Keys.Enter) { Read(); return; } else return;
                e.Handled = true;
            };
            Write();
        }
        protected override Size DefaultSize => new(120, 20);
        public decimal Value { get { Read(); return _value; } set { if (value < _min || value > _max) throw new ArgumentOutOfRangeException(nameof(value)); Go(value); } }
        public decimal Minimum { get => _min; set { _min = value; _max = Math.Max(_max, value); Go(Math.Max(_value, _min)); } }
        public decimal Maximum { get => _max; set { _max = value; _min = Math.Min(_min, value); Go(Math.Min(_value, _max)); } }
        public decimal Increment { get; set; } = 1;
        public int DecimalPlaces { get; set { field = value; Write(); } }
        public bool ThousandsSeparator { get; set { field = value; Write(); } }
        public bool Hexadecimal { get; set { field = value; Write(); } }
        public bool ReadOnly { get => _box.ReadOnly; set => _box.ReadOnly = value; }
        public HorizontalAlignment TextAlign { get => _box.TextAlign; set => _box.TextAlign = value; }
        public override string Text { get => _box.Text; set => _box.Text = value; }
        public event EventHandler? ValueChanged;
        protected virtual void OnValueChanged(EventArgs e) => ValueChanged?.Invoke(this, e);
        public void UpButton() { Read(); Go(Math.Min(_max, _value + Increment)); }
        public void DownButton() { Read(); Go(Math.Max(_min, _value - Increment)); }
        public void BeginInit() { }
        public void EndInit() { }
        private void Go(decimal to) { var other = to != _value; _value = to; Write(); if (other) OnValueChanged(EventArgs.Empty); }
        private void Write() => _box.Text = Hexadecimal ? ((long)_value).ToString("X", null) : _value.ToString((ThousandsSeparator ? "N" : "F") + DecimalPlaces, null);
        private void Read()
        {
            decimal? read = Hexadecimal ? long.TryParse(_box.Text, Globalization.NumberStyles.HexNumber, null, out var h) ? h : null : decimal.TryParse(_box.Text, out var v) ? v : null;
            if (read is { } r && r != Math.Round(_value, DecimalPlaces)) Go(Math.Clamp(r, _min, _max)); else if (read == null) Write();
        }
    }

    public class DateTimePicker : Control
    {
        public static readonly DateTime MinDateTime = new(1753, 1, 1), MaxDateTime = new(9998, 12, 31);
        protected override Size DefaultSize => new(200, 20);
        public DateTime Value { get; set { if (field == value) return; field = value; Put(); OnValueChanged(EventArgs.Empty); } } = DateTime.Now;
        public DateTime MinDate { get; set { field = value; Put(); } } = MinDateTime;
        public DateTime MaxDate { get; set { field = value; Put(); } } = MaxDateTime;
        public DateTimePickerFormat Format { get; set; } = DateTimePickerFormat.Long;
        public string? CustomFormat { get; set; }
        public bool ShowCheckBox { get; set; }
        public bool Checked { get; set; } = true;
        public bool ShowUpDown { get; set; }
        public event EventHandler? ValueChanged;
        protected virtual void OnValueChanged(EventArgs e) => ValueChanged?.Invoke(this, e);
        internal override FrameworkElement Make()
        {
            var d = new W.DatePicker { SelectedDate = Value.Date };
            d.SelectedDateChanged += (_, _) => { if (d.SelectedDate is { } to && to.Date != Value.Date) Value = to.Date + Value.TimeOfDay; };
            return d;
        }
        internal override void Put()
        {
            base.Put();
            if (!HasFace) return;
            var d = (W.DatePicker)Face.Inner!;
            d.SelectedDate = Value.Date;
            d.SelectedDateFormat = Format == DateTimePickerFormat.Long ? W.DatePickerFormat.Long : W.DatePickerFormat.Short;
            (d.DisplayDateStart, d.DisplayDateEnd) = (MinDate == MinDateTime ? null : MinDate, MaxDate == MaxDateTime ? null : MaxDate);
        }
    }
}

namespace System.Windows.Forms
{
    // Lists as compiled code knows them: each has members with its own types, and a common one of Windows Forms below it.

    /// <summary>What some lists of Windows Forms have in common.</summary>
    public class BaseCollection : MarshalByRefObject, ICollection
    {
        internal BaseCollection(IList inner) => Inner = inner;
        internal IList Inner { get; }
        public virtual int Count => Inner.Count;
        public bool IsReadOnly => false;
        public bool IsSynchronized => false;
        public object SyncRoot => this;
        public void CopyTo(Array ar, int index) => Inner.CopyTo(ar, index);
        public IEnumerator GetEnumerator() => Inner.GetEnumerator();
    }

    /// <summary>
    /// A list of which each change is told to who shows it. What has the type of its things in its signature stands in the classes made of it:
    /// compiled code asks for it there.
    /// </summary>
    public abstract class ShownItems<T> : IList where T : class
    {
        private protected readonly List<T> All = [];
        private protected ShownItems() { }
        private protected virtual void Comes(T item) { }
        private protected virtual void Goes(T item) { }
        private protected abstract void Changed();
        private protected void Put(int index, T item) { Comes(item); All.Insert(index, item); Changed(); }
        private protected void Change(int index, T item) { if (All[index] == item) return; Comes(item); Goes(All[index]); All[index] = item; Changed(); }
        private protected void TakeOut(T item) { if (All.IndexOf(item) is var i and >= 0) RemoveAt(i); }
        public int Count => All.Count;
        public bool IsReadOnly => false;
        public IEnumerator GetEnumerator() => All.GetEnumerator();
        public void CopyTo(Array array, int index) => ((ICollection)All).CopyTo(array, index);
        public virtual void RemoveAt(int index) { var item = All[index]; All.RemoveAt(index); Goes(item); Changed(); }
        public virtual void Clear() { var was = All.ToArray(); All.Clear(); foreach (var i in was) Goes(i); Changed(); }
        bool ICollection.IsSynchronized => false;
        object ICollection.SyncRoot => this;
        bool IList.IsFixedSize => false;
        object? IList.this[int index] { get => All[index]; set => Change(index, (T)value!); }
        int IList.Add(object? value) { Put(Count, (T)value!); return All.IndexOf((T)value!); }
        bool IList.Contains(object? value) => value is T i && All.Contains(i);
        int IList.IndexOf(object? value) => value is T i ? All.IndexOf(i) : -1;
        void IList.Insert(int index, object? value) => Put(index, (T)value!);
        void IList.Remove(object? value) { if (value is T i) TakeOut(i); }
    }

    /// <summary>What is chosen in a list, as it is at the moment when somebody looks.</summary>
    public abstract class ChosenItems<T> : IList
    {
        private readonly Func<IReadOnlyList<T>> _now;
        private protected ChosenItems(Func<IReadOnlyList<T>> now) => _now = now;
        internal IReadOnlyList<T> Now => _now();
        private int Find(object? value) { var all = Now; for (var i = 0; i < all.Count; i++) if (Equals(all[i], value)) return i; return -1; }
        public int Count => Now.Count;
        public bool IsReadOnly => true;
        public IEnumerator GetEnumerator() => ((IEnumerable)Now).GetEnumerator();
        public void CopyTo(Array destination, int index) { foreach (var i in Now) destination.SetValue(i, index++); }
        bool ICollection.IsSynchronized => false;
        object ICollection.SyncRoot => this;
        bool IList.IsFixedSize => true;
        object? IList.this[int index] { get => Now[index]; set => throw new NotSupportedException(); }
        bool IList.Contains(object? value) => Find(value) >= 0;
        int IList.IndexOf(object? value) => Find(value);
        int IList.Add(object? value) => throw new NotSupportedException();
        void IList.Clear() => throw new NotSupportedException();
        void IList.Insert(int index, object? value) => throw new NotSupportedException();
        void IList.Remove(object? value) => throw new NotSupportedException();
        void IList.RemoveAt(int index) => throw new NotSupportedException();
        private protected bool Has(object? value) => Find(value) >= 0;
        private protected int At(object? value) => Find(value);
    }

    /// <summary>The windows that are open.</summary>
    public class FormCollection : ReadOnlyCollectionBase
    {
        internal FormCollection(IEnumerable<Form> all) { foreach (var f in all) InnerList.Add(f); }
        public virtual Form? this[int index] => (Form?)InnerList[index];
        public virtual Form? this[string? name] => InnerList.Cast<Form>().FirstOrDefault(f => string.Equals(f.Name, name, StringComparison.OrdinalIgnoreCase));
    }
}

namespace System.Windows.Forms.Layout
{
    /// <summary>What stands in something: controls, or what lies in a strip.</summary>
    public class ArrangedElementCollection : IList
    {
        internal ArrangedElementCollection(IList inner) => Inner = inner;
        internal IList Inner { get; }
        public virtual int Count => Inner.Count;
        public virtual bool IsReadOnly => false;
        public virtual IEnumerator GetEnumerator() => Inner.GetEnumerator();
        public void CopyTo(Array array, int index) => Inner.CopyTo(array, index);
        private protected virtual void Put(int index, object value) => throw new NotSupportedException();
        private protected virtual void Take(int index) => throw new NotSupportedException();
        bool IList.IsFixedSize => false;
        bool ICollection.IsSynchronized => false;
        object ICollection.SyncRoot => this;
        object? IList.this[int index] { get => Inner[index]; set => throw new NotSupportedException(); }
        int IList.Add(object? value) { Put(Count, value!); return Inner.IndexOf(value); }
        void IList.Clear() { while (Count > 0) Take(Count - 1); }
        bool IList.Contains(object? value) => Inner.Contains(value);
        int IList.IndexOf(object? value) => Inner.IndexOf(value);
        void IList.Insert(int index, object? value) => Put(index, value!);
        void IList.Remove(object? value) { if (Inner.IndexOf(value) is var i and >= 0) Take(i); }
        void IList.RemoveAt(int index) => Take(index);
    }
}

namespace System.Windows.Forms
{
    using System.ComponentModel;
    using System.Drawing;
    using System.Windows.Media;
    using System.Windows.Threading;
    using Point = System.Drawing.Point;
    using Size = System.Drawing.Size;
    using W = System.Windows.Controls;

    public class ScrollableControl : Control
    {
        public virtual bool AutoScroll { get; set { field = value; Put(); } }
        public Size AutoScrollMargin { get; set; }
        public Size AutoScrollMinSize { get; set { field = value; if (!value.IsEmpty) AutoScroll = true; } }
        private W.ScrollViewer? Scroller => HasFace ? Face.Inner as W.ScrollViewer : null;
        public Point AutoScrollPosition
        {
            get => Scroller is { } s ? new(-(int)s.HorizontalOffset, -(int)s.VerticalOffset) : default;
            set { Scroller?.ScrollToHorizontalOffset(value.X); Scroller?.ScrollToVerticalOffset(value.Y); }
        }
        public void ScrollControlIntoView(Control? activeControl) { if (activeControl is { HasFace: true }) activeControl.Face.BringIntoView(); }
        public event ScrollEventHandler? Scroll;
        protected virtual void OnScroll(ScrollEventArgs se) => Scroll?.Invoke(this, se);
        internal override void Put()
        {
            if (HasFace && AutoScroll && Face.Inner == null)
            {
                var s = new W.ScrollViewer { HorizontalScrollBarVisibility = W.ScrollBarVisibility.Auto, VerticalScrollBarVisibility = W.ScrollBarVisibility.Auto, Focusable = false };
                s.ScrollChanged += (_, e) =>
                {
                    if (e.VerticalChange != 0) OnScroll(new(ScrollEventType.ThumbPosition, (int)(e.VerticalOffset - e.VerticalChange), (int)e.VerticalOffset, ScrollOrientation.VerticalScroll));
                    if (e.HorizontalChange != 0) OnScroll(new(ScrollEventType.ThumbPosition, (int)(e.HorizontalOffset - e.HorizontalChange), (int)e.HorizontalOffset, ScrollOrientation.HorizontalScroll));
                };
                Face.Inner = s;
            }
            base.Put();
        }
    }

    public interface IContainerControl { Control? ActiveControl { get; set; } bool ActivateControl(Control active); }

    public class ContainerControl : ScrollableControl, IContainerControl
    {
        public SizeF AutoScaleDimensions { get; set; }
        public AutoScaleMode AutoScaleMode { get; set; } = AutoScaleMode.Inherit;
        public SizeF CurrentAutoScaleDimensions => AutoScaleDimensions;
        public Control? ActiveControl { get => FocusIn(this); set => value?.Focus(); }
        private static Control? FocusIn(Control c) => c.Controls.Cast<Control>().Select(i => i.Focused ? i : i.ContainsFocus ? FocusIn(i) : null).FirstOrDefault(i => i != null);
        bool IContainerControl.ActivateControl(Control active) => active.Focus();
        public bool Validate() => true;
        public virtual bool ValidateChildren() => true;
    }

    public class UserControl : ContainerControl
    {
        private bool _loaded;
        protected override Size DefaultSize => new(150, 150);
        public AutoSizeMode AutoSizeMode { get; set; } = AutoSizeMode.GrowOnly;
        public BorderStyle BorderStyle { get; set { field = value; Put(); } }
        public event EventHandler? Load;
        protected virtual void OnLoad(EventArgs e) => Load?.Invoke(this, e);
        protected override void OnCreateControl() { base.OnCreateControl(); if (_loaded) return; _loaded = true; OnLoad(EventArgs.Empty); }
        internal override void Put() { base.Put(); Borders.Put(this, BorderStyle); }
    }

    internal static class Borders
    {
        private static readonly System.Runtime.CompilerServices.ConditionalWeakTable<Control, W.Border> All = [];
        public static void Put(Control of, BorderStyle style)
        {
            if (!of.HasFace || style == BorderStyle.None && !All.TryGetValue(of, out _)) return;
            if (!All.TryGetValue(of, out var b)) { All.Add(of, b = new() { BorderBrush = System.Windows.Media.Brushes.Gray, IsHitTestVisible = false }); of.Face.Children.Add(b); }
            b.BorderThickness = new(style == BorderStyle.None ? 0 : 1);
        }
    }

    public class Panel : ScrollableControl
    {
        protected override Size DefaultSize => new(200, 100);
        public virtual AutoSizeMode AutoSizeMode { get; set; } = AutoSizeMode.GrowOnly;
        public BorderStyle BorderStyle { get; set { field = value; Put(); } }
        internal override void Put() { base.Put(); Borders.Put(this, BorderStyle); }
    }

    public class GroupBox : Control
    {
        protected override Size DefaultSize => new(200, 100);
        protected override Padding DefaultPadding => new(3);
        public FlatStyle FlatStyle { get; set; } = FlatStyle.Standard;
        public override Rectangle DisplayRectangle { get { var r = base.DisplayRectangle; return new(r.X, r.Y + 13, r.Width, Math.Max(0, r.Height - 13)); } }
        internal override FrameworkElement Make() => new W.GroupBox { Focusable = false };
        internal override void Put() { base.Put(); if (HasFace) ((W.GroupBox)Face.Inner!).Header = Looks.Access(Text); }
    }

    public class FlowLayoutPanel : Panel
    {
        private readonly HashSet<Control> _breaks = [];
        public FlowDirection FlowDirection { get; set { field = value; PerformLayout(); } }
        public bool WrapContents { get; set { field = value; PerformLayout(); } } = true;
        public void SetFlowBreak(Control control, bool value) { if (value) _breaks.Add(control); else _breaks.Remove(control); PerformLayout(); }
        public bool GetFlowBreak(Control control) => _breaks.Contains(control);

        internal override void Arrange()
        {
            var area = DisplayRectangle;
            var across = FlowDirection is FlowDirection.LeftToRight or FlowDirection.RightToLeft;
            var (at, line, thick, most) = (0, 0, 0, across ? area.Width : area.Height);
            foreach (Control c in Controls)
            {
                if (!c.Wanted) continue;
                if (c.AutoSize) c.Place(new(c.Location, c.Fitting(0)));
                var (w, h) = (c.Width + c.Margin.Horizontal, c.Height + c.Margin.Vertical);
                var (length, height) = across ? (w, h) : (h, w);
                if (WrapContents && at > 0 && at + length > most) { line += thick; at = thick = 0; }
                var (x, y) = across ? (at, line) : (line, at);
                if (FlowDirection == FlowDirection.RightToLeft) x = area.Width - at - w;
                if (FlowDirection == FlowDirection.BottomUp) y = area.Height - at - h;
                c.Place(new(area.X + x + c.Margin.Left, area.Y + y + c.Margin.Top, c.Width, c.Height));
                at += length;
                thick = Math.Max(thick, height);
                if (_breaks.Contains(c)) { line += thick; at = thick = 0; }
            }
        }
    }

    public abstract class TableLayoutStyle
    {
        public SizeType SizeType { get; set; }
        internal float Amount;
    }
    public class ColumnStyle : TableLayoutStyle
    {
        public ColumnStyle() { }
        public ColumnStyle(SizeType sizeType) => SizeType = sizeType;
        public ColumnStyle(SizeType sizeType, float width) => (SizeType, Amount) = (sizeType, width);
        public float Width { get => Amount; set => Amount = value; }
    }
    public class RowStyle : TableLayoutStyle
    {
        public RowStyle() { }
        public RowStyle(SizeType sizeType) => SizeType = sizeType;
        public RowStyle(SizeType sizeType, float height) => (SizeType, Amount) = (sizeType, height);
        public float Height { get => Amount; set => Amount = value; }
    }
    public abstract class TableLayoutStyleCollection : IEnumerable
    {
        private protected readonly List<TableLayoutStyle> All = [];
        public int Count => All.Count;
        public void Clear() => All.Clear();
        public void RemoveAt(int index) => All.RemoveAt(index);
        public int Add(TableLayoutStyle style) { All.Add(style); return All.Count - 1; }
        public IEnumerator GetEnumerator() => All.GetEnumerator();
        internal TableLayoutStyle? At(int i) => i < All.Count ? All[i] : null;
    }
    public class TableLayoutColumnStyleCollection : TableLayoutStyleCollection
    {
        public int Add(ColumnStyle columnStyle) => base.Add(columnStyle);
        public ColumnStyle this[int index] { get => (ColumnStyle)All[index]; set => All[index] = value; }
    }
    public class TableLayoutRowStyleCollection : TableLayoutStyleCollection
    {
        public int Add(RowStyle rowStyle) => base.Add(rowStyle);
        public RowStyle this[int index] { get => (RowStyle)All[index]; set => All[index] = value; }
    }

    public class TableLayoutControlCollection(TableLayoutPanel container) : Control.ControlCollection(container)
    {
        public TableLayoutPanel Container => container;
        public virtual void Add(Control control, int column, int row) { container.Tell(control, p => p with { Column = column, Row = row }); Add(control); }
    }

    public class TableLayoutPanel : Panel
    {
        internal readonly record struct Cell(int Column, int Row, int Columns, int Rows);
        private readonly Dictionary<Control, Cell> _cells = [];
        private Cell Of(Control c) => _cells.TryGetValue(c, out var p) ? p : new Cell(-1, -1, 1, 1);
        internal void Tell(Control c, Func<Cell, Cell> how) { _cells[c] = how(Of(c)); if (c.Parent == this) PerformLayout(); }

        public new TableLayoutControlCollection Controls => (TableLayoutControlCollection)base.Controls;
        protected override ControlCollection CreateControlsInstance() => new TableLayoutControlCollection(this);
        public TableLayoutColumnStyleCollection ColumnStyles { get; } = new();
        public TableLayoutRowStyleCollection RowStyles { get; } = new();
        public int ColumnCount { get; set { field = value; PerformLayout(); } }
        public int RowCount { get; set { field = value; PerformLayout(); } }
        public TableLayoutPanelCellBorderStyle CellBorderStyle { get; set { field = value; PerformLayout(); } }
        /// <summary>How thick the lines between the cells are. There is one before the first cell and one after the last too.</summary>
        private int Line => CellBorderStyle switch { TableLayoutPanelCellBorderStyle.None => 0, TableLayoutPanelCellBorderStyle.InsetDouble or TableLayoutPanelCellBorderStyle.OutsetDouble or TableLayoutPanelCellBorderStyle.OutsetPartial => 3, TableLayoutPanelCellBorderStyle.Single => 1, _ => 2 };
        public void SetColumn(Control control, int column) => Tell(control, p => p with { Column = column });
        public void SetRow(Control control, int row) => Tell(control, p => p with { Row = row });
        public void SetColumnSpan(Control control, int value) => Tell(control, p => p with { Columns = value });
        public void SetRowSpan(Control control, int value) => Tell(control, p => p with { Rows = value });
        public int GetColumn(Control control) => Of(control).Column;
        public int GetRow(Control control) => Of(control).Row;
        public int GetColumnSpan(Control control) => Of(control).Columns;
        public int GetRowSpan(Control control) => Of(control).Rows;
        public Control? GetControlFromPosition(int column, int row) =>
            Places().FirstOrDefault(p => column >= p.At.Column && column < p.At.Column + p.At.Columns && row >= p.At.Row && row < p.At.Row + p.At.Rows).Of;

        /// <summary>Who has no place of their own takes the next free one.</summary>
        private List<(Control Of, Cell At)> Places()
        {
            var all = base.Controls.Cast<Control>().Where(c => c.Wanted).Select(c => (Of: c, At: Of(c))).ToList();
            var taken = new HashSet<(int, int)>();
            void Take(Cell p) { for (var x = 0; x < p.Columns; x++) for (var y = 0; y < p.Rows; y++) taken.Add((p.Column + x, p.Row + y)); }
            foreach (var (_, p) in all) if (p is { Column: >= 0, Row: >= 0 }) Take(p);
            for (var i = 0; i < all.Count; i++)
            {
                var p = all[i].At;
                if (p is { Column: >= 0, Row: >= 0 }) continue;
                var columns = Math.Max(Math.Max(1, ColumnCount), p.Column + 1);
                (int X, int Y) at;
                if (p.Row >= 0) { at = (0, p.Row); while (taken.Contains(at)) at.X++; }
                else if (p.Column >= 0) { at = (p.Column, 0); while (taken.Contains(at)) at.Y++; }
                else { at = default; while (taken.Contains(at)) at = at.X + 1 < columns ? (at.X + 1, at.Y) : (0, at.Y + 1); }
                p = p with { Column = at.X, Row = at.Y };
                Take(p);
                all[i] = (all[i].Of, p);
            }
            return all;
        }

        private static int[] Lengths(int count, int whole, Func<int, TableLayoutStyle?> style, Func<int, int> need)
        {
            var l = new int[count];
            var percent = 0f;
            for (var i = 0; i < count; i++)
                if (style(i) is { SizeType: SizeType.Percent } p) percent += p.Amount;
                else l[i] = style(i) is { SizeType: SizeType.Absolute } a ? (int)a.Amount : need(i);
            var left = Math.Max(0, whole - l.Sum());
            if (percent > 0) { for (var i = 0; i < count; i++) if (style(i) is { SizeType: SizeType.Percent } p) l[i] = (int)(left * p.Amount / percent); }
            else if (count > 0) l[^1] += left; // The last one has what is left.
            return l;
        }

        internal override void Arrange()
        {
            var (area, all) = (DisplayRectangle, Places());
            foreach (var (c, _) in all) if (c.AutoSize) c.Place(new(c.Location, c.Fitting(0)));
            var (across, down, line) = (Math.Max(ColumnCount, all.Select(p => p.At.Column + p.At.Columns).DefaultIfEmpty().Max()), Math.Max(RowCount, all.Select(p => p.At.Row + p.At.Rows).DefaultIfEmpty().Max()), Line);
            var columns = Lengths(across, area.Width - line * (across + 1), ColumnStyles.At,
                i => all.Where(p => p.At.Column == i && p.At.Columns == 1).Select(p => p.Of.Natural.Width + p.Of.Margin.Horizontal).DefaultIfEmpty().Max());
            var rows = Lengths(down, area.Height - line * (down + 1), RowStyles.At,
                i => all.Where(p => p.At.Row == i && p.At.Rows == 1).Select(p => p.Of.Natural.Height + p.Of.Margin.Vertical).DefaultIfEmpty().Max());
            Draw(area, columns, rows);
            foreach (var (c, p) in all)
            {
                var (m, b) = (c.Margin, c.Bounds);
                var cell = new Rectangle(area.X + columns.Take(p.Column).Sum() + line * (p.Column + 1) + m.Left, area.Y + rows.Take(p.Row).Sum() + line * (p.Row + 1) + m.Top,
                    Math.Max(0, columns.Skip(p.Column).Take(p.Columns).Sum() + line * (p.Columns - 1) - m.Horizontal), Math.Max(0, rows.Skip(p.Row).Take(p.Rows).Sum() + line * (p.Rows - 1) - m.Vertical));
                bool Has(AnchorStyles a, DockStyle d) => c.Dock == DockStyle.Fill || c.Dock == d || c.Dock == DockStyle.None && (c.Anchor & a) != 0;
                static (int, int) Fit(bool near, bool far, int from, int room, int own) => near && far ? (from, room) : (near ? from : far ? from + room - own : from + (room - own) / 2, own);
                var isWide = c.Dock is DockStyle.Top or DockStyle.Bottom;
                var isHigh = c.Dock is DockStyle.Left or DockStyle.Right;
                (b.X, b.Width) = Fit(isWide || Has(AnchorStyles.Left, DockStyle.Left), isWide || Has(AnchorStyles.Right, DockStyle.Right), cell.X, cell.Width, b.Width);
                (b.Y, b.Height) = Fit(isHigh || Has(AnchorStyles.Top, DockStyle.Top), isHigh || Has(AnchorStyles.Bottom, DockStyle.Bottom), cell.Y, cell.Height, b.Height);
                c.Place(b);
            }
        }

        private Shapes.Path? _lines;
        /// <summary>Draws the lines between the cells. Where one lies over several, they go through behind it.</summary>
        private void Draw(Rectangle area, int[] columns, int[] rows)
        {
            if (!HasFace || Line == 0 && _lines == null) return;
            if (_lines == null) Face.Children.Insert(0, _lines = new() { IsHitTestVisible = false, StrokeThickness = 1, SnapsToDevicePixels = true });
            var (all, line, x, y) = (new GeometryGroup(), Line, (double)area.X, (double)area.Y);
            if (line > 0 && area is { Width: > 0, Height: > 0 })
            {
                for (var i = 0; i <= columns.Length; i++) { all.Children.Add(new LineGeometry(new(x + line / 2.0, area.Y), new(x + line / 2.0, area.Bottom))); if (i < columns.Length) x += columns[i] + line; }
                for (var i = 0; i <= rows.Length; i++) { all.Children.Add(new LineGeometry(new(area.X, y + line / 2.0), new(area.Right, y + line / 2.0))); if (i < rows.Length) y += rows[i] + line; }
            }
            (_lines.Data, _lines.Stroke) = (all, System.Windows.Media.Brushes.Gray);
        }
    }

    public sealed class SplitterPanel(SplitContainer owner) : Panel { internal SplitContainer Split => owner; }

    public class SplitContainer : ContainerControl, ISupportInitialize
    {
        private int _distance = 50, _was;
        public SplitContainer() { Panel1 = new(this); Panel2 = new(this); Controls.AddRange(Panel1, Panel2, Bar); }
        protected override Size DefaultSize => new(150, 100);
        public SplitterPanel Panel1 { get; }
        public SplitterPanel Panel2 { get; }
        private Splitter Bar { get; } = new();
        public BorderStyle BorderStyle { get; set; }
        public FixedPanel FixedPanel { get; set; }
        public bool IsSplitterFixed { get; set { field = value; Bar.Enabled = !value; } }
        public Orientation Orientation { get; set { field = value; PerformLayout(); } } = Orientation.Vertical;
        public bool Panel1Collapsed { get => !Panel1.Wanted; set => Panel1.Visible = !value; }
        public bool Panel2Collapsed { get => !Panel2.Wanted; set => Panel2.Visible = !value; }
        public int Panel1MinSize { get; set; } = 25;
        public int Panel2MinSize { get; set; } = 25;
        public int SplitterWidth { get; set { field = value; PerformLayout(); } } = 4;
        public int SplitterDistance { get => _distance; set { _distance = Math.Max(0, value); PerformLayout(); SplitterMoved?.Invoke(this, new(0, 0, Bar.Left, Bar.Top)); } }
        public event SplitterEventHandler? SplitterMoved;
        public void BeginInit() { }
        public void EndInit() { }
        private int Whole => Orientation == Orientation.Vertical ? Width : Height;
        internal void Drag(int by) { var to = Math.Min(_distance + by, Whole - SplitterWidth - Panel2MinSize); SplitterDistance = Math.Max(Panel1MinSize, to); }

        internal override void Arrange()
        {
            if (Panel2 == null) return; // Not yet made.
            var (across, whole) = (Orientation == Orientation.Vertical, Whole);
            if (_was > 0 && whole != _was) _distance = FixedPanel switch { FixedPanel.Panel1 => _distance, FixedPanel.Panel2 => _distance + whole - _was, _ => (int)((long)_distance * whole / _was) };
            _was = whole;
            var both = Panel1.Wanted && Panel2.Wanted;
            if (Bar.Wanted != both) Bar.Visible = both;
            var first = !Panel2.Wanted ? whole : !Panel1.Wanted ? 0 : Math.Clamp(_distance, 0, Math.Max(0, whole - SplitterWidth));
            var second = both ? first + SplitterWidth : first;
            Rectangle Part(int from, int length) => across ? new(from, 0, length, Height) : new(0, from, Width, length);
            Panel1.Place(Part(0, first));
            Bar.Place(Part(first, SplitterWidth));
            Panel2.Place(Part(second, Math.Max(0, whole - second)));
        }
    }

    /// <summary>The bar between two parts. It moves with the mouse: in a SplitContainer its parts, else the control that it stands by.</summary>
    public class Splitter : Control
    {
        public Splitter() => Dock = DockStyle.Left;
        protected override Size DefaultSize => new(3, 3);
        internal override FrameworkElement Make()
        {
            var t = new W.Primitives.Thumb { Opacity = 0, Focusable = false };
            t.DragDelta += (_, e) =>
            {
                if (Parent is SplitContainer s) { s.Drag((int)(s.Orientation == Orientation.Vertical ? e.HorizontalChange : e.VerticalChange)); return; }
                var next = Parent?.Controls.Cast<Control>().SkipWhile(c => c != this).Skip(1).FirstOrDefault(c => c.Dock == Dock);
                if (next == null) return;
                if (Dock is DockStyle.Left or DockStyle.Right) next.Width += (int)(Dock == DockStyle.Left ? e.HorizontalChange : -e.HorizontalChange);
                else next.Height += (int)(Dock == DockStyle.Top ? e.VerticalChange : -e.VerticalChange);
            };
            return t;
        }
        internal override void Put()
        {
            base.Put();
            if (HasFace) Face.Cursor = (Parent is SplitContainer s ? s.Orientation == Orientation.Vertical : Dock is DockStyle.Left or DockStyle.Right) ? System.Windows.Input.Cursors.SizeWE : System.Windows.Input.Cursors.SizeNS;
        }
    }

    public class TabPage : Panel
    {
        public TabPage() { }
        public TabPage(string? text) => Text = text ?? "";
        public int ImageIndex { get; set; } = -1;
        public string ToolTipText { get; set; } = "";
        public bool UseVisualStyleBackColor { get; set; }
        protected override void OnTextChanged(EventArgs e) { base.OnTextChanged(e); Parent?.Put(); }
    }

    public class TabControl : Control
    {
        public TabControl() => TabPages = new(this);
        protected override Size DefaultSize => new(200, 100);
        public TabPageCollection TabPages { get; }
        public int TabCount => Controls.Count;
        public int SelectedIndex { get; set { if (field == value) return; field = value; Put(); PerformLayout(); OnSelectedIndexChanged(EventArgs.Empty); } }
        public TabPage? SelectedTab { get => SelectedIndex >= 0 && SelectedIndex < TabCount ? (TabPage)Controls[SelectedIndex] : null; set => SelectedIndex = Controls.IndexOf(value); }
        public bool Multiline { get; set; }
        public event EventHandler? SelectedIndexChanged;
        protected virtual void OnSelectedIndexChanged(EventArgs e) => SelectedIndexChanged?.Invoke(this, e);
        public override Rectangle DisplayRectangle => new(4, 26, Math.Max(0, Width - 8), Math.Max(0, Height - 30));
        protected override void OnControlAdded(ControlEventArgs e) { base.OnControlAdded(e); Put(); }
        protected override void OnControlRemoved(ControlEventArgs e) { base.OnControlRemoved(e); if (SelectedIndex >= TabCount) SelectedIndex = Math.Max(0, TabCount - 1); Put(); }
        internal override FrameworkElement Make()
        {
            var t = new W.TabControl();
            t.SelectionChanged += (_, e) => { if (e.OriginalSource == t && t.SelectedIndex >= 0) SelectedIndex = t.SelectedIndex; };
            return t;
        }
        internal override void Put()
        {
            base.Put();
            for (var i = 0; i < TabCount; i++) Controls[i].Visible = i == SelectedIndex;
            if (!HasFace) return;
            var t = (W.TabControl)Face.Inner!;
            var selected = SelectedIndex;
            while (t.Items.Count > TabCount) t.Items.RemoveAt(t.Items.Count - 1);
            while (t.Items.Count < TabCount) t.Items.Add(new W.TabItem());
            for (var i = 0; i < TabCount; i++) ((W.TabItem)t.Items[i]!).Header = Controls[i].Text;
            t.SelectedIndex = selected;
        }
        internal override void Arrange() { foreach (Control c in Controls) c.Place(DisplayRectangle); }

        public class TabPageCollection(TabControl owner) : IEnumerable
        {
            public int Count => owner.Controls.Count;
            public TabPage this[int index] => (TabPage)owner.Controls[index];
            public TabPage? this[string key] => owner.Controls[key] as TabPage;
            public void Add(TabPage value) => owner.Controls.Add(value);
            public void Add(string? text) => Add(new TabPage(text));
            public void AddRange(params TabPage[] pages) => owner.Controls.AddRange(pages);
            public void Remove(TabPage value) => owner.Controls.Remove(value);
            public void RemoveAt(int index) => owner.Controls.RemoveAt(index);
            public void Clear() => owner.Controls.Clear();
            public bool Contains(TabPage page) => owner.Controls.Contains(page);
            public int IndexOf(TabPage page) => owner.Controls.IndexOf(page);
            public IEnumerator GetEnumerator() => owner.Controls.GetEnumerator();
        }
    }

    /// <summary>A window. It is one of WPF with the controls in it.</summary>
    public class Form : ContainerControl
    {
        private Window? _window;
        private bool _asked, _loaded;
        private DialogResult _answer;
        private CloseReason _reason = CloseReason.UserClosing;
        public Form() => NotYet();
        protected override Size DefaultSize => new(300, 300);
        public AutoSizeMode AutoSizeMode { get; set { field = value; Fit(); } } = AutoSizeMode.GrowOnly;
        /// <summary>One that has the size of what is in it. It may be larger, unless it shall shrink too.</summary>
        private void Fit()
        {
            if (!AutoSize || _window is not { WindowState: System.Windows.WindowState.Normal } w || Controls.Count == 0) return;
            var (want, own) = (PreferredSize, Asked);
            if (AutoSizeMode == AutoSizeMode.GrowOnly) want = new(Math.Max(want.Width, own.Width), Math.Max(want.Height, own.Height));
            if (w.Width != want.Width) w.Width = want.Width;
            if (w.Height != want.Height) w.Height = want.Height;
        }
        protected override void OnLayout(LayoutEventArgs levent) { base.OnLayout(levent); Fit(); }
        internal override Size Frame => FormBorderStyle == FormBorderStyle.None ? default : new(16, 39);
        protected override void SetVisibleCore(bool value)
        {
            if (TopLevel) { if (value) Open(null); else { _window?.Hide(); base.SetVisibleCore(false); } return; }
            // This one stands in a panel or in a page, as any control does.
            if (value && Parent is not { HasFace: false }) { CreateControl(); Loads(); }
            base.SetVisibleCore(value);
        }
        protected override void OnCreateControl() { base.OnCreateControl(); if (!TopLevel && Wanted) Loads(); }
        private void Loads()
        {
            if (_loaded || !HasFace) return;
            _loaded = true;
            OnLoad(EventArgs.Empty);
            if (!TopLevel) Face.Dispatcher.BeginInvoke(DispatcherPriority.Loaded, () => { if (!IsDisposed) OnShown(EventArgs.Empty); });
        }

        public IButtonControl? AcceptButton { get; set; }
        public IButtonControl? CancelButton { get; set; }
        /// <summary>The window goes when the work that is going on has come to its end, and only if the answer still stands then.</summary>
        public DialogResult DialogResult
        {
            get => _answer;
            set { _answer = value; if (_asked && value != DialogResult.None) _window?.Dispatcher.BeginInvoke(DispatcherPriority.Send, Answered); }
        }
        private void Answered()
        {
            if (!_asked || _answer == DialogResult.None || _window is not { } w) return;
            _reason = CloseReason.None;
            try { w.Close(); } finally { _reason = CloseReason.UserClosing; }
        }
        public FormBorderStyle FormBorderStyle { get; set { field = value; Put(); } } = FormBorderStyle.Sizable;
        public FormStartPosition StartPosition { get; set; } = FormStartPosition.WindowsDefaultLocation;
        public FormWindowState WindowState
        {
            get => _window == null ? field : _window.WindowState == System.Windows.WindowState.Minimized ? FormWindowState.Minimized : _window.WindowState == System.Windows.WindowState.Maximized ? FormWindowState.Maximized : FormWindowState.Normal;
            set { field = value; if (_window != null) _window.WindowState = (WindowState)(int)value; }
        }
        public bool MaximizeBox { get; set { field = value; Put(); } } = true;
        public bool MinimizeBox { get; set { field = value; Put(); } } = true;
        public bool ControlBox { get; set; } = true;
        public bool ShowIcon { get; set; } = true;
        public bool ShowInTaskbar { get; set { field = value; Put(); } } = true;
        public bool TopMost { get; set { field = value; Put(); } }
        public bool KeyPreview { get; set; }
        public double Opacity { get; set { field = value; Put(); } } = 1;
        public Icon? Icon { get; set; }
        public Form? Owner { get; set; }
        public bool Modal => _asked;
        /// <summary>One that is not has no window: it is put into a panel or into a page.</summary>
        public bool TopLevel
        {
            get;
            set { if (value && Parent != null) throw new ArgumentException("Top-level style of a parented control cannot be changed.", nameof(value)); field = value; }
        } = true;

        public event EventHandler? Load, Shown, Activated, Deactivate;
        public event FormClosingEventHandler? FormClosing;
        public event FormClosedEventHandler? FormClosed;
        protected virtual void OnLoad(EventArgs e) => Load?.Invoke(this, e);
        protected virtual void OnShown(EventArgs e) => Shown?.Invoke(this, e);
        protected virtual void OnActivated(EventArgs e) => Activated?.Invoke(this, e);
        protected virtual void OnDeactivate(EventArgs e) => Deactivate?.Invoke(this, e);
        protected virtual void OnFormClosing(FormClosingEventArgs e) => FormClosing?.Invoke(this, e);
        protected virtual void OnFormClosed(FormClosedEventArgs e) => FormClosed?.Invoke(this, e);

        internal Window Window
        {
            get
            {
                if (_window != null) return _window;
                var w = _window = new Window { Width = Width, Height = Height };
                if (StartPosition == FormStartPosition.Manual) (w.Left, w.Top) = (Left, Top);
                else w.WindowStartupLocation = StartPosition == FormStartPosition.CenterScreen ? WindowStartupLocation.CenterScreen : StartPosition == FormStartPosition.CenterParent ? WindowStartupLocation.CenterOwner : WindowStartupLocation.Manual;
                w.Content = new Place(this);
                Loads();
                Put();
                Fit();
                foreach (var (b, accept) in new[] { (AcceptButton as Button, true), (CancelButton as Button, false) })
                    if (b?.Face.Inner is W.Button i) { if (accept) i.IsDefault = true; else i.IsCancel = true; }
                var shown = false;
                w.ContentRendered += (_, _) => { if (shown) return; shown = true; OnShown(EventArgs.Empty); };
                w.Activated += (_, _) => OnActivated(EventArgs.Empty);
                w.Deactivated += (_, _) => OnDeactivate(EventArgs.Empty);
                w.Closing += (_, e) =>
                {
                    if (_asked && _answer == DialogResult.None) _answer = DialogResult.Cancel;
                    e.Cancel = !_leaves && !MayClose();
                };
                w.Closed += (_, _) =>
                {
                    LetGo(w);
                    OnFormClosed(new(_reason));
                    if (_asked) return;
                    NotYet();
                    Dispose();
                };
                return w;
            }
        }

        /// <summary>The next time it gets another window.</summary>
        private void LetGo(Window w)
        {
            if (w.Content is Place p) p.Child = null;
            (_window, w.Content) = (null, null);
        }
        private bool _leaves;

        /// <summary>An app ends. All its forms are asked first, and if one refuses, all of them stay.</summary>
        internal static void Exit(IReadOnlyList<Form> forms)
        {
            foreach (var f in forms) f._reason = CloseReason.ApplicationExitCall;
            try
            {
                if (!forms.All(f => f.MayClose())) return;
                foreach (var f in forms) { f._leaves = true; f._window?.Close(); }
            }
            finally { foreach (var f in forms) (f._reason, f._leaves) = (CloseReason.UserClosing, false); }
        }

        private bool MayClose()
        {
            var c = new FormClosingEventArgs(_reason, false);
            OnFormClosing(c);
            if (c.Cancel) _answer = DialogResult.None;
            return !c.Cancel;
        }

        internal override void Put()
        {
            base.Put();
            if (_window is not { } w) return;
            Face.Visibility = Visibility.Visible;
            w.Title = Text;
            w.Topmost = TopMost;
            w.ShowInTaskbar = ShowInTaskbar;
            w.WindowStyle = FormBorderStyle switch { FormBorderStyle.None => WindowStyle.None, FormBorderStyle.FixedToolWindow or FormBorderStyle.SizableToolWindow => WindowStyle.ToolWindow, _ => WindowStyle.SingleBorderWindow };
            w.ResizeMode = FormBorderStyle is FormBorderStyle.Sizable or FormBorderStyle.SizableToolWindow ? ResizeMode.CanResize : MinimizeBox ? ResizeMode.CanMinimize : ResizeMode.NoResize;
            if (GivenBack.IsEmpty) w.Background = System.Windows.SystemColors.ControlBrush;
            if (Opacity < 1) w.Opacity = Opacity;
        }

        private Window Ready(IWin32Window? owner)
        {
            var w = Window;
            if (((owner as Form ?? Owner)?._window ?? CommonDialog.Front) is { IsVisible: true } o && o != w) w.Owner = o;
            return w;
        }
        private void Open(IWin32Window? owner)
        {
            if (IsDisposed) throw new ObjectDisposedException(GetType().Name);
            var w = Ready(owner);
            if (w != _window) return; // It has closed itself while it was loading.
            base.SetVisibleCore(true);
            w.Show();
        }
        public void Show(IWin32Window? owner) => Open(owner);
        public DialogResult ShowDialog() => ShowDialog(null);
        public DialogResult ShowDialog(IWin32Window? owner)
        {
            if (Visible) throw new InvalidOperationException("Form that is already visible cannot be displayed as a modal dialog box. Set the form's visible property to false before calling showDialog.");
            if (!TopLevel) throw new InvalidOperationException("Form that is not a top-level form cannot be displayed as a modal dialog box. Remove the form from any parent form before calling showDialog.");
            (_answer, _loaded, _asked) = (DialogResult.None, false, true);
            try
            {
                var w = Ready(owner);
                if (w != _window) return _answer == DialogResult.None ? _answer = DialogResult.Cancel : _answer;
                // One that has its answer before it is seen is not shown at all.
                if (_answer != DialogResult.None) { LetGo(w); return _answer; }
                base.SetVisibleCore(true);
                w.ShowDialog();
            }
            finally { _asked = false; base.SetVisibleCore(false); }
            return _answer == DialogResult.None ? _answer = DialogResult.Cancel : _answer;
        }
        public void Close()
        {
            if (_window != null) { _window.Close(); return; }
            if (!TopLevel && HasFace)
            {
                if (!MayClose()) return;
                OnFormClosed(new(_reason));
                base.SetVisibleCore(false);
            }
            Dispose();
        }
        public void Activate() => _window?.Activate();
        protected void CenterToScreen() => StartPosition = FormStartPosition.CenterScreen;
        protected void CenterToParent() => StartPosition = FormStartPosition.CenterParent;
    }

    /// <summary>Where a control stands in what is of WPF. The control is as large as its place.</summary>
    internal sealed class Place : W.Decorator
    {
        private readonly Control _control;
        public Place(Control control)
        {
            Child = (_control = control).Face;
            (control.Face.Width, control.Face.Height) = (double.NaN, double.NaN);
            // Not while it is being arranged: what gets another size then keeps the old clip.
            SizeChanged += (_, e) => control.Place(new(control.Location, new Size((int)e.NewSize.Width, (int)e.NewSize.Height) + control.Frame));
        }
        protected override System.Windows.Size MeasureOverride(System.Windows.Size constraint)
        {
            var s = _control.AutoSize ? _control.PreferredSize : _control.Asked - _control.Frame;
            Child!.Measure(constraint);
            return new(Math.Min(s.Width, constraint.Width), Math.Min(s.Height, constraint.Height));
        }
    }
}

namespace System.Windows.Forms
{
    using System.ComponentModel;
    using System.Drawing;
    using System.Windows.Input;
    using System.Windows.Media;
    using System.Windows.Media.Imaging;
    using System.Windows.Threading;
    using Brush = System.Windows.Media.Brush;
    using Color = System.Drawing.Color;
    using Point = System.Drawing.Point;
    using Size = System.Drawing.Size;
    using SystemColors = System.Drawing.SystemColors;
    using W = System.Windows.Controls;

    /// <summary>
    /// A control of Windows Forms. What is seen of it is an element of WPF, its face, and that is made when it is first needed:
    /// an app may use a control without ever showing it. A place is counted in the units of WPF.
    /// </summary>
    public class Control : Component, IWin32Window, ISynchronizeInvoke
    {
        public Control() { _bounds.Size = Asked = DefaultSize; _margin = DefaultMargin; _padding = DefaultPadding; Controls = CreateControlsInstance(); }
        public Control(string? text) : this() => Text = text ?? "";
        public Control(Control? parent, string? text) : this(text) => Parent = parent;

        protected virtual Size DefaultSize => default;
        protected virtual Padding DefaultMargin => new(3);
        protected virtual Padding DefaultPadding => default;

        // What it is told.

        private string _text = "";
        private Rectangle _bounds;
        private Padding _margin, _padding;
        private bool _enabled = true, _visible = true, _autoSize, _tabStop = true;
        private int _tabIndex;
        private Color _back, _fore;
        private Font? _font;
        private Cursor? _cursor;
        private Image? _backgroundImage;
        private DockStyle _dock;
        private AnchorStyles _anchor = AnchorStyles.Top | AnchorStyles.Left;

        private bool Set<T>(ref T field, T value, Action<EventArgs>? changed = null, bool layout = false)
        {
            if (EqualityComparer<T>.Default.Equals(field, value)) return false;
            field = value;
            Put();
            changed?.Invoke(EventArgs.Empty);
            if (!layout) return true;
            if (AutoSize && Controls.Count == 0 && Dock == DockStyle.None && CanShow) Place(new(Location, Fitting(0)));
            (Parent ?? this).PerformLayout();
            return true;
        }

        public string Name { get; set; } = "";
        public object? Tag { get; set; }
        public virtual string Text { get => _text; set => Set(ref _text, value ?? "", OnTextChanged, AutoSize); }
        public bool Enabled { get => _enabled && Parent?.Enabled != false; set => Set(ref _enabled, value, OnEnabledChanged); }
        public bool Visible { get => _visible && Parent?.Visible != false; set => SetVisibleCore(value); }
        protected virtual void SetVisibleCore(bool value) => Set(ref _visible, value, OnVisibleChanged, true);
        internal bool Wanted => _visible;
        /// <summary>A form is not seen until somebody shows it. Everything else is, as soon as that in which it stands is seen.</summary>
        internal void NotYet() => _visible = false;
        public virtual bool AutoSize { get => _autoSize; set => Set(ref _autoSize, value, layout: true); }
        public Padding Margin { get => _margin; set => Set(ref _margin, value, layout: true); }
        public Padding Padding { get => _padding; set => Set(ref _padding, value, layout: true); }
        public virtual Size MinimumSize { get; set; }
        public virtual Size MaximumSize { get; set; }
        public virtual DockStyle Dock { get => _dock; set { if (Set(ref _dock, value, layout: true)) DockChanged?.Invoke(this, EventArgs.Empty); } }
        public virtual AnchorStyles Anchor { get => _anchor; set { _dock = DockStyle.None; _held = null; Set(ref _anchor, value, layout: true); } }
        public int TabIndex { get => _tabIndex; set => Set(ref _tabIndex, value); }
        public bool TabStop { get => _tabStop; set => Set(ref _tabStop, value); }
        public bool CausesValidation { get; set; } = true;
        public virtual bool AllowDrop { get; set; }
        public virtual RightToLeft RightToLeft { get; set; } = RightToLeft.No;
        public bool UseWaitCursor { get; set; }
        /// <summary>How letters of other scripts are written. The system decides that here.</summary>
        public ImeMode ImeMode { get => _ime ?? (DefaultImeMode == ImeMode.Inherit ? Parent?.ImeMode ?? ImeMode.NoControl : DefaultImeMode); set => _ime = value == ImeMode.Inherit ? null : value; }
        protected virtual ImeMode DefaultImeMode => ImeMode.Inherit;
        private ImeMode? _ime;
        public string? AccessibleName { get; set; }
        public string? AccessibleDescription { get; set; }
        public ContextMenuStrip? ContextMenuStrip { get; set { field = value; Put(); } }

        // What it does not know of itself, it has from what it stands in.

        public static Color DefaultBackColor => SystemColors.Control;
        public static Color DefaultForeColor => SystemColors.ControlText;
        public static Font DefaultFont => field ??= new Font("Microsoft Sans Serif", 8.25f);
        public virtual Color BackColor { get => !_back.IsEmpty ? _back : Parent?.BackColor ?? DefaultBackColor; set { if (Set(ref _back, value, OnBackColorChanged)) PutAll(); } }
        public virtual Color ForeColor { get => !_fore.IsEmpty ? _fore : Parent?.ForeColor ?? DefaultForeColor; set { if (Set(ref _fore, value, OnForeColorChanged)) PutAll(); } }
        public virtual Font Font { get => _font ?? Parent?.Font ?? DefaultFont; set { if (Set(ref _font, value, OnFontChanged, AutoSize)) PutAll(); } }
        public virtual Cursor Cursor { get => _cursor ?? Parent?.Cursor ?? Cursors.Default; set => Set(ref _cursor, value); }
        public virtual Image? BackgroundImage { get => _backgroundImage; set => Set(ref _backgroundImage, value); }
        public virtual ImageLayout BackgroundImageLayout { get; set { field = value; Put(); } } = ImageLayout.Tile;
        public virtual void ResetBackColor() => BackColor = Color.Empty;
        public virtual void ResetForeColor() => ForeColor = Color.Empty;
        public virtual void ResetText() => Text = "";
        internal Color GivenBack => _back;
        internal Color GivenFore => !_fore.IsEmpty ? _fore : Parent?.GivenFore ?? Color.Empty;
        internal Font? GivenFont => _font ?? Parent?.GivenFont;

        // Where it is.

        public Rectangle Bounds { get => _bounds; set => SetBounds(value.X, value.Y, value.Width, value.Height); }
        public Point Location { get => _bounds.Location; set => SetBounds(value.X, value.Y, Width, Height); }
        public Size Size { get => _bounds.Size; set => SetBounds(Left, Top, value.Width, value.Height); }
        public int Left { get => _bounds.X; set => SetBounds(value, Top, Width, Height); }
        public int Top { get => _bounds.Y; set => SetBounds(Left, value, Width, Height); }
        public int Width { get => _bounds.Width; set => SetBounds(Left, Top, value, Height); }
        public int Height { get => _bounds.Height; set => SetBounds(Left, Top, Width, value); }
        public int Right => _bounds.Right;
        public int Bottom => _bounds.Bottom;
        internal virtual Size Frame => default;
        public Size ClientSize { get => Size - Frame; set => SetClientSizeCore(value.Width, value.Height); }
        protected virtual void SetClientSizeCore(int x, int y) => Size = new Size(x, y) + Frame;
        public Rectangle ClientRectangle => new(default, ClientSize);
        public virtual Rectangle DisplayRectangle => new(Padding.Left, Padding.Top, ClientSize.Width - Padding.Horizontal, ClientSize.Height - Padding.Vertical);

        public void SetBounds(int x, int y, int width, int height)
        {
            (_held, Asked) = (null, new(width, height));
            Place(new(x, y, width, height));
            Parent?.PerformLayout();
            ((_face?.Parent as UIElement) is Place p ? p : null)?.InvalidateMeasure();
        }
        /// <summary>The size that it was given, whatever its place made of it.</summary>
        internal Size Asked;
        internal Size Natural => AutoSize ? Size : Asked;
        protected virtual void SetBoundsCore(int x, int y, int width, int height, BoundsSpecified specified) => SetBounds(x, y, width, height);

        internal void Place(Rectangle to)
        {
            static int Between(int v, int min, int max) => Math.Max(min, max > 0 ? Math.Min(v, max) : Math.Max(0, v));
            to.Size = new(Between(to.Width, MinimumSize.Width, MaximumSize.Width), Between(to.Height, MinimumSize.Height, MaximumSize.Height));
            var was = _bounds;
            if (was == to) return;
            _bounds = to;
            if (_face?.Parent is Field) Field.Put(_face);
            if (was.Location != to.Location) { OnLocationChanged(EventArgs.Empty); OnMove(EventArgs.Empty); }
            if (was.Size == to.Size) return;
            OnResize(EventArgs.Empty);
            OnSizeChanged(EventArgs.Empty);
            PerformLayout();
            if (Draws) Invalidate();
        }

        public Size PreferredSize => GetPreferredSize(default);
        public virtual Size GetPreferredSize(Size proposedSize)
        {
            if (Controls.Count > 0) return Around() + new Size(Padding.Right, Padding.Bottom) + Frame;
            if (!CanShow || Face.Inner is not { } inner) return Size;
            inner.Measure(new(proposedSize.Width > 0 ? proposedSize.Width : double.PositiveInfinity, double.PositiveInfinity));
            return new((int)Math.Ceiling(inner.DesiredSize.Width), (int)Math.Ceiling(inner.DesiredSize.Height));
        }
        /// <summary>How much room those in it need. Who goes with an edge needs no more than that the edge is there.</summary>
        internal Size Around()
        {
            var (stand, dock, fill) = (default(Size), default(Size), default(Size));
            static Size Most(Size a, int width, int height) => new(Math.Max(a.Width, width), Math.Max(a.Height, height));
            foreach (Control c in Controls)
            {
                if (!c.Wanted) continue;
                if (c.Dock is DockStyle.Left or DockStyle.Right) dock.Width += c.Width;
                else if (c.Dock is DockStyle.Top or DockStyle.Bottom) dock.Height += c.Height;
                else if (c.Dock == DockStyle.Fill) fill = c.Controls.Count > 0 ? Most(fill, c.Around().Width, c.Around().Height) : fill;
                else stand = Most(stand, (c.Anchor & AnchorStyles.Right) == 0 ? c.Right + c.Margin.Right : 0, (c.Anchor & AnchorStyles.Bottom) == 0 ? c.Bottom + c.Margin.Bottom : 0);
            }
            return Most(stand, dock.Width + fill.Width, dock.Height + fill.Height);
        }

        // How it lays out what stands in it.

        private int _suspended;
        private Size? _held; // How far its right and lower edges are from those of what it stands in.

        public void SuspendLayout() => _suspended++;
        public void ResumeLayout() => ResumeLayout(true);
        public void ResumeLayout(bool performLayout)
        {
            if (_suspended > 0 && --_suspended > 0) return;
            if (performLayout) PerformLayout(); else foreach (Control c in Controls) c.Hold(DisplayRectangle);
        }
        public void PerformLayout() => PerformLayout(this, null);
        public void PerformLayout(Control? affectedControl, string? affectedProperty)
        {
            if (_suspended > 0) return;
            _suspended++;
            try { OnLayout(new LayoutEventArgs(affectedControl, affectedProperty)); }
            finally { _suspended--; }
            _face?.Field.Spread();
        }
        private void Hold(Rectangle area) => _held ??= new(area.Right - Right, area.Bottom - Bottom);

        internal virtual void Arrange()
        {
            var area = DisplayRectangle;
            for (var i = Controls.Count - 1; i >= 0; i--) // What is farthest behind comes first.
            {
                var c = Controls[i];
                if (!c.Wanted) continue;
                if (c.AutoSize && c.Dock != DockStyle.Fill) c.Place(new(c.Location, c.Fitting(c.Dock is DockStyle.Top or DockStyle.Bottom ? area.Width : 0)));
                switch (c.Dock)
                {
                    case DockStyle.Top: c.Place(new(area.X, area.Y, area.Width, c.Height)); area.Y += c.Height; area.Height -= c.Height; break;
                    case DockStyle.Bottom: c.Place(new(area.X, area.Bottom - c.Height, area.Width, c.Height)); area.Height -= c.Height; break;
                    case DockStyle.Left: c.Place(new(area.X, area.Y, c.Width, area.Height)); area.X += c.Width; area.Width -= c.Width; break;
                    case DockStyle.Right: c.Place(new(area.Right - c.Width, area.Y, c.Width, area.Height)); area.Width -= c.Width; break;
                    case DockStyle.Fill: c.Place(area); break;
                    default:
                        var (b, whole) = (c.Bounds, DisplayRectangle);
                        if (c._held is not { } held) { c.Hold(whole); break; }
                        var (left, right, top, bottom) = ((c.Anchor & AnchorStyles.Left) != 0, (c.Anchor & AnchorStyles.Right) != 0, (c.Anchor & AnchorStyles.Top) != 0, (c.Anchor & AnchorStyles.Bottom) != 0);
                        var (dx, dy) = (whole.Right - held.Width - b.Right, whole.Bottom - held.Height - b.Bottom);
                        if (right) { if (left) b.Width += dx; else b.X += dx; }
                        if (bottom) { if (top) b.Height += dy; else b.Y += dy; }
                        c.Place(b);
                        break;
                }
            }
        }
        internal Size Fitting(int width) => GetPreferredSize(new(width, 0));

        // What it stands in, and what stands in it.

        private Control? _parent;
        public Control? Parent { get => _parent; set { if (_parent == value) return; if (value == null) _parent!.Controls.Remove(this); else value.Controls.Add(this); } }
        internal void Stand(Control? parent) { (_parent, _held) = (parent, null); OnParentChanged(EventArgs.Empty); PutAll(); }
        public Control? TopLevelControl { get { var c = this; while (c.Parent is { } p) c = p; return c; } }
        public ControlCollection Controls { get; }
        public bool HasChildren => Controls.Count > 0;
        protected virtual ControlCollection CreateControlsInstance() => new(this);
        public Form? FindForm() { var c = this; while (c is not null and not Form) c = c.Parent; return c as Form; }
        public bool Contains(Control? control) { for (var c = control?.Parent; c != null; c = c.Parent) if (c == this) return true; return false; }
        public Control? GetChildAtPoint(Point pt) => Controls.Cast<Control>().FirstOrDefault(c => c.Visible && c.Bounds.Contains(pt));
        public Control? GetNextControl(Control? ctl, bool forward)
        {
            var all = Controls.Cast<Control>().OrderBy(c => c.TabIndex).ToList();
            var i = ctl == null ? (forward ? 0 : all.Count - 1) : all.IndexOf(ctl) + (forward ? 1 : -1);
            return i >= 0 && i < all.Count ? all[i] : null;
        }
        public void BringToFront() => Parent?.Controls.SetChildIndex(this, 0);
        public void SendToBack() => Parent?.Controls.SetChildIndex(this, Parent.Controls.Count - 1);

        public class ControlCollection(Control owner) : Layout.ArrangedElementCollection(new List<Control>()), IList
        {
            private List<Control> _all => (List<Control>)Inner;
            public Control Owner => owner;
            public virtual Control this[int index] => _all[index];
            public virtual Control? this[string? key] => _all.Find(c => string.Equals(c.Name, key, StringComparison.OrdinalIgnoreCase));
            public virtual void Add(Control? value)
            {
                if (value == null) return;
                if (value is Form { TopLevel: true }) throw new ArgumentException("Top-level control cannot be added to a control.", nameof(value));
                if (value.Parent == owner) { value.SendToBack(); return; }
                value.Parent?.Controls.Remove(value);
                _all.Add(value);
                value.Stand(owner);
                Changed();
                owner.OnControlAdded(new(value));
            }
            public virtual void AddRange(params Control[] controls) { owner.SuspendLayout(); foreach (var c in controls) Add(c); owner.ResumeLayout(true); }
            public virtual void Remove(Control? value)
            {
                if (value == null || !_all.Remove(value)) return;
                value.Stand(null);
                Changed();
                owner.OnControlRemoved(new(value));
            }
            public void RemoveAt(int index) => Remove(_all[index]);
            public virtual void RemoveByKey(string? key) => Remove(this[key]);
            public virtual void Clear() { foreach (var c in _all.ToArray()) Remove(c); }
            public bool Contains(Control? control) => control != null && _all.Contains(control);
            public virtual bool ContainsKey(string? key) => this[key] != null;
            public int IndexOf(Control? control) => control == null ? -1 : _all.IndexOf(control);
            public int GetChildIndex(Control child) => IndexOf(child);
            public virtual void SetChildIndex(Control child, int newIndex)
            {
                if (!_all.Remove(child)) return;
                _all.Insert(Math.Clamp(newIndex, 0, _all.Count), child);
                Changed();
            }
            public Control[] Find(string key, bool searchAllChildren) => [.. _all.Where(c => string.Equals(c.Name, key, StringComparison.OrdinalIgnoreCase)), .. searchAllChildren ? _all.SelectMany(c => c.Controls.Find(key, true)) : []];
            private void Changed() { owner._face?.Field.Take(); owner.PerformLayout(); }
            public override IEnumerator GetEnumerator() => _all.GetEnumerator();
            private protected override void Put(int index, object value) { if (index != Count) throw new NotSupportedException(); Add((Control)value); }
            private protected override void Take(int index) => RemoveAt(index);
        }

        // What is seen of it.

        private Face? _face;
        private static int _handles = 0x10000;
        private static readonly Dictionary<IntPtr, WeakReference<Control>> ByHandle = [];
        private IntPtr _handle;

        /// <summary>Elements can be made only where WPF runs.</summary>
        internal static bool CanShow => Dispatcher.FromThread(Thread.CurrentThread) != null;
        internal Face Face
        {
            get
            {
                if (_face != null) return _face;
                _face = new Face(this);
                _face.Field.Take();
                if (Make() is { } inner) _face.Inner = inner;
                Put();
                Listen(_face);
                OnHandleCreated(EventArgs.Empty);
                OnCreateControl();
                PerformLayout();
                if (Draws) Invalidate();
                return _face;
            }
        }
        internal bool HasFace => _face != null;

        /// <summary>The element of WPF that does the work of this control.</summary>
        internal virtual FrameworkElement? Make() => null;
        /// <summary>Tells the face everything that there is to tell.</summary>
        internal virtual void Put()
        {
            if (_face is not { } f) return;
            if (!f.Dispatcher.CheckAccess()) { f.Dispatcher.BeginInvoke(Put); return; }
            f.Visibility = _visible ? Visibility.Visible : Visibility.Collapsed;
            f.IsEnabled = _enabled;
            f.Background = Looks.Of(_backgroundImage, BackgroundImageLayout) ?? (_back.IsEmpty ? System.Windows.Media.Brushes.Transparent : Looks.Of(_back));
            f.Cursor = _cursor?.Its;
            f.ToolTip = ToolTip.Of(this);
            f.ContextMenu = ContextMenuStrip?.Menu;
            if (AccessibleName is { } n) System.Windows.Automation.AutomationProperties.SetName(f, n);
            if (_font != null) Looks.Put(f, _font); else if (_wore != null) Looks.Plain(f);
            if (!_fore.IsEmpty) f.SetValue(System.Windows.Documents.TextElement.ForegroundProperty, Looks.Of(_fore));
            KeyboardNavigation.SetTabIndex(f, _tabIndex);
            if (f.Inner is not W.Control c) return;
            c.TabIndex = _tabIndex;
            c.IsTabStop = _tabStop;
            if (!_back.IsEmpty) c.Background = Looks.Of(_back);
            if (!GivenFore.IsEmpty) c.Foreground = Looks.Of(GivenFore);
            if (GivenFont is { } font) Looks.Put(c, font); else if (_wore != null) Looks.Plain(c);
            _wore = GivenFont;
        }
        /// <summary>The font that its element has got. It must go again when the app takes it back.</summary>
        private Font? _wore;
        private void PutAll() { Put(); foreach (Control c in Controls) c.PutAll(); }

        public IntPtr Handle
        {
            get
            {
                if (_handle == 0) lock (ByHandle) ByHandle[_handle = ++_handles] = new(this);
                if (CanShow) _ = Face;
                return _handle;
            }
        }
        public bool IsHandleCreated => _face != null;
        public bool Created => _face != null && !IsDisposed;
        public bool IsDisposed { get; private set; }
        public bool Disposing { get; private set; }
        public static Control? FromHandle(IntPtr handle) { lock (ByHandle) return ByHandle.TryGetValue(handle, out var c) && c.TryGetTarget(out var t) ? t : null; }
        public static Control? FromChildHandle(IntPtr handle) => FromHandle(handle);
        public void CreateControl() { if (CanShow) _ = Face; }
        protected virtual void CreateHandle() => CreateControl();
        protected virtual void DestroyHandle() { }
        protected void RecreateHandle() { }
        protected virtual CreateParams CreateParams => new() { Caption = Text, X = Left, Y = Top, Width = Width, Height = Height };
        protected virtual void WndProc(ref Message m) { }
        protected virtual void DefWndProc(ref Message m) { }
        protected virtual bool DoubleBuffered { get; set; }
        protected bool ResizeRedraw { get; set; }
        private ControlStyles _styles = ControlStyles.UserPaint | ControlStyles.StandardClick | ControlStyles.Selectable | ControlStyles.StandardDoubleClick;
        protected void SetStyle(ControlStyles flag, bool value) => _styles = value ? _styles | flag : _styles & ~flag;
        protected bool GetStyle(ControlStyles flag) => (_styles & flag) == flag;
        protected void UpdateStyles() { }

        protected override void Dispose(bool disposing)
        {
            if (IsDisposed) return;
            Disposing = true;
            if (disposing) { Parent = null; foreach (var c in Controls.Cast<Control>().ToArray()) c.Dispose(); }
            (IsDisposed, Disposing) = (true, false);
            if (_face != null) OnHandleDestroyed(EventArgs.Empty);
            base.Dispose(disposing);
        }

        // Its own drawing.

        private bool _drawing;
        private bool Draws => Paint != null || GetType().GetMethod(nameof(OnPaint), Reflection.BindingFlags.Instance | Reflection.BindingFlags.NonPublic, [typeof(PaintEventArgs)])!.DeclaringType!.Assembly != typeof(Control).Assembly;

        /// <summary>What is seen of it shall be drawn again, by whoever has drawn it.</summary>
        internal virtual void Again() { }
        public void Invalidate()
        {
            if (_face == null) return;
            if (_face.Dispatcher.CheckAccess()) Again(); else _face.Dispatcher.BeginInvoke(Again);
            DrawAgain();
        }
        /// <summary>Its own drawing is made again, a moment later.</summary>
        internal void DrawAgain()
        {
            if (_face == null || _drawing || !Draws) return;
            _drawing = true;
            _face.Dispatcher.BeginInvoke(DispatcherPriority.Render, () => { _drawing = false; Draw(); });
        }
        public void Invalidate(bool invalidateChildren) => Invalidate();
        public void Invalidate(Rectangle rc) => Invalidate();
        public void Invalidate(Rectangle rc, bool invalidateChildren) => Invalidate();
        public void Invalidate(Region? region) => Invalidate();
        public void Invalidate(Region? region, bool invalidateChildren) => Invalidate();
        public void Update() { if (_drawing) Draw(); }
        public virtual void Refresh() { Invalidate(); Update(); }
        public Graphics CreateGraphics() => Graphics.FromImage(new Bitmap(Math.Max(1, Width), Math.Max(1, Height)));

        /// <summary>What it draws itself lies over the element that does its work, not behind it.</summary>
        internal virtual bool DrawsOver => false;
        private void Draw()
        {
            if (_face == null || ClientSize is not { Width: > 0, Height: > 0 } size) return;
            using var image = new Bitmap(size.Width, size.Height);
            using (var g = Graphics.FromImage(image))
            {
                var e = new PaintEventArgs(g, new(default, size));
                if (!DrawsOver) OnPaintBackground(e);
                OnPaint(e);
            }
            _face.Painted = Looks.Of(image);
        }
        protected virtual void OnPaint(PaintEventArgs e) => Paint?.Invoke(this, e);
        protected virtual void OnPaintBackground(PaintEventArgs pevent) { if (!_back.IsEmpty) pevent.Graphics.Clear(_back); }

        // The mouse and the keys.

        private MouseButton? _pressed;
        public static Keys ModifierKeys => Pressing.Modifiers;
        public static MouseButtons MouseButtons => Pressing.Buttons;
        public static Point MousePosition => Cursor.Position;
        public virtual bool Focused => _face is { IsKeyboardFocusWithin: true } f && Keyboard.FocusedElement is DependencyObject o && Face.Around(o) == f;
        public bool ContainsFocus => _face is { IsKeyboardFocusWithin: true };
        public bool CanFocus => Visible && Enabled && _face != null;
        public bool CanSelect => CanFocus && GetStyle(ControlStyles.Selectable);
        public bool Capture { get => _face?.IsMouseCaptureWithin == true; set { if (value) _face?.CaptureMouse(); else if (_face?.IsMouseCaptured == true) _face.ReleaseMouseCapture(); } }
        public bool Focus()
        {
            if (_face == null) return false;
            if (_face.Inner is { Focusable: true } i) return i.Focus();
            return Controls.Cast<Control>().OrderBy(c => c.TabIndex).FirstOrDefault(c => c.CanSelect && c.TabStop && c is not Label)?.Focus() ?? _face.Focus();
        }
        public void Select() => Focus();
        public bool SelectNextControl(Control? ctl, bool forward, bool tabStopOnly, bool nested, bool wrap) => (ctl?._face ?? _face)?.MoveFocus(new(forward ? FocusNavigationDirection.Next : FocusNavigationDirection.Previous)) == true;
        public void Show() => Visible = true;
        public void Hide() => Visible = false;
        protected virtual bool IsInputKey(Keys keyData) => false;
        protected virtual bool IsInputChar(char charCode) => true;
        protected virtual bool ProcessCmdKey(ref Message msg, Keys keyData) => Parent?.ProcessCmdKey(ref msg, keyData) ?? false;
        protected virtual bool ProcessDialogKey(Keys keyData) => Parent?.ProcessDialogKey(keyData) ?? false;

        public Point PointToScreen(Point p)
        {
            if (_face == null || PresentationSource.FromVisual(_face) == null) return p;
            var at = _face.PointToScreen(new(p.X, p.Y));
            return new((int)at.X, (int)at.Y);
        }
        public Point PointToClient(Point p)
        {
            if (_face == null || PresentationSource.FromVisual(_face) == null) return p;
            var at = _face.PointFromScreen(new(p.X, p.Y));
            return new((int)at.X, (int)at.Y);
        }
        public Rectangle RectangleToScreen(Rectangle r) => new(PointToScreen(r.Location), r.Size);
        public Rectangle RectangleToClient(Rectangle r) => new(PointToClient(r.Location), r.Size);

        private void Listen(Face f)
        {
            bool Mine(RoutedEventArgs e) => Face.Around(e.OriginalSource as DependencyObject) == f;
            MouseEventArgs M(System.Windows.Input.MouseEventArgs e, MouseButtons b, int clicks, int delta = 0) { var p = e.GetPosition(f); return new HandledMouseEventArgs(b, clicks, (int)p.X, (int)p.Y, delta); }
            // A second press soon after the first is a double click, and no click any more. A button is only pressed twice.
            var clicks = 1;
            f.AddHandler(Down, new MouseButtonEventHandler((_, e) =>
            {
                if (!Mine(e)) return;
                (_pressed, clicks) = (e.ChangedButton, e.ClickCount % 2 == 0 && !ClicksItself ? 2 : 1);
                if (e.ChangedButton == MouseButton.Left && f.Inner == null && GetStyle(ControlStyles.Selectable)) f.Focus();
                OnMouseDown(M(e, Pressing.Of(e.ChangedButton), clicks));
            }), true);
            f.AddHandler(UIElement.MouseUpEvent, new MouseButtonEventHandler((_, e) =>
            {
                if (!Mine(e)) return;
                var m = M(e, Pressing.Of(e.ChangedButton), clicks);
                var isClick = e.ChangedButton == _pressed && ClientRectangle.Contains(m.Location) && (e.ChangedButton == MouseButton.Left || HearsRight);
                _pressed = null;
                if (isClick && clicks == 2) { OnDoubleClick(m); OnMouseDoubleClick(m); }
                else if (isClick) { if (!ClicksItself) OnClick(m); OnMouseClick(m); }
                OnMouseUp(m);
            }), true);
            f.MouseMove += (_, e) => { if (Mine(e)) OnMouseMove(M(e, Pressing.Buttons, 0)); };
            f.MouseEnter += (_, _) => OnMouseEnter(EventArgs.Empty);
            f.MouseLeave += (_, _) => OnMouseLeave(EventArgs.Empty);
            f.MouseWheel += (_, e) => { if (!Mine(e)) return; var m = (HandledMouseEventArgs)M(e, MouseButtons.None, 0, e.Delta); OnMouseWheel(m); if (m.Handled) e.Handled = true; };
            f.PreviewKeyDown += (_, e) =>
            {
                if (!Mine(e)) return;
                var key = Pressing.Of(e) | Pressing.Modifiers;
                var m = Message.Create(_handle, 0x100, (IntPtr)(int)(key & Keys.KeyCode), 0);
                if (ProcessCmdKey(ref m, key)) { e.Handled = true; return; }
                OnPreviewKeyDown(new(key));
                var k = new KeyEventArgs(key);
                if (FindForm() is { KeyPreview: true } form && form != this) form.OnKeyDown(k);
                if (!k.Handled) OnKeyDown(k);
                if (k.Handled) e.Handled = true;
            };
            f.PreviewKeyUp += (_, e) => { if (!Mine(e)) return; var k = new KeyEventArgs(Pressing.Of(e) | Pressing.Modifiers); OnKeyUp(k); if (k.Handled) e.Handled = true; };
            f.PreviewTextInput += (_, e) => { if (!Mine(e)) return; foreach (var c in e.Text ?? "") { var k = new KeyPressEventArgs(c); OnKeyPress(k); if (k.Handled) e.Handled = true; } };
            f.IsKeyboardFocusWithinChanged += (_, e) =>
            {
                if (e.NewValue is true) { OnEnter(EventArgs.Empty); return; }
                OnLeave(EventArgs.Empty);
                if (!CausesValidation) return;
                var c = new CancelEventArgs();
                OnValidating(c);
                if (!c.Cancel) OnValidated(EventArgs.Empty);
            };
            f.GotKeyboardFocus += (_, e) => { if (Mine(e)) OnGotFocus(EventArgs.Empty); };
            f.LostKeyboardFocus += (_, e) => { if (Mine(e)) OnLostFocus(EventArgs.Empty); };
        }
        /// <summary>Its element says when it is clicked, with a key too.</summary>
        internal virtual bool ClicksItself => false;
        /// <summary>A click with the right button is a click too.</summary>
        internal virtual bool HearsRight => !ClicksItself;
        /// <summary>What it hears when a button of the mouse goes down: before its element does something, or afterwards.</summary>
        internal virtual RoutedEvent Down => UIElement.MouseDownEvent;

        // The thread it lives on.

        private Dispatcher? Its => _face?.Dispatcher ?? System.Windows.Application.Current?.Dispatcher;
        public bool InvokeRequired => Its is { } d && !d.CheckAccess();
        public object? Invoke(Delegate method) => Invoke(method, null);
        public object? Invoke(Delegate method, params object?[]? args) => InvokeRequired ? Its!.Invoke(() => method.DynamicInvoke(args)) : method.DynamicInvoke(args);
        public void Invoke(Action method) { if (InvokeRequired) Its!.Invoke(method); else method(); }
        public T Invoke<T>(Func<T> method) => InvokeRequired ? Its!.Invoke(method) : method();
        public IAsyncResult BeginInvoke(Delegate method) => BeginInvoke(method, null);
        public IAsyncResult BeginInvoke(Action method) => BeginInvoke(method, null);
        public IAsyncResult BeginInvoke(Delegate method, params object?[]? args)
        {
            var done = new TaskCompletionSource<object?>();
            void Do() { try { done.SetResult(method.DynamicInvoke(args)); } catch (Reflection.TargetInvocationException e) { done.SetException(e.InnerException!); } }
            if (Its is { } d) d.BeginInvoke(Do); else Do();
            return done.Task;
        }
        public object? EndInvoke(IAsyncResult asyncResult) => ((Task<object?>)asyncResult).GetAwaiter().GetResult();

        // What happens to it.

        public event EventHandler? Click, DoubleClick, TextChanged, EnabledChanged, VisibleChanged, LocationChanged, Move, Resize, SizeChanged, ParentChanged, DockChanged, BackColorChanged, ForeColorChanged, FontChanged,
            MouseEnter, MouseLeave, Enter, Leave, GotFocus, LostFocus, Validated, HandleCreated, HandleDestroyed;
    #pragma warning disable CS0067 // Nobody says these here.
        public event EventHandler? MouseHover, MouseCaptureChanged;
    #pragma warning restore CS0067
        public event CancelEventHandler? Validating;
        public event MouseEventHandler? MouseDown, MouseUp, MouseMove, MouseClick, MouseDoubleClick, MouseWheel;
        public event KeyEventHandler? KeyDown, KeyUp;
        public event KeyPressEventHandler? KeyPress;
        public event PreviewKeyDownEventHandler? PreviewKeyDown;
        public event PaintEventHandler? Paint;
        public event LayoutEventHandler? Layout;
        public event ControlEventHandler? ControlAdded, ControlRemoved;

        protected virtual void OnClick(EventArgs e) => Click?.Invoke(this, e);
        protected virtual void OnDoubleClick(EventArgs e) => DoubleClick?.Invoke(this, e);
        protected virtual void OnTextChanged(EventArgs e) => TextChanged?.Invoke(this, e);
        protected virtual void OnEnabledChanged(EventArgs e) => EnabledChanged?.Invoke(this, e);
        protected virtual void OnVisibleChanged(EventArgs e) => VisibleChanged?.Invoke(this, e);
        protected virtual void OnLocationChanged(EventArgs e) => LocationChanged?.Invoke(this, e);
        protected virtual void OnMove(EventArgs e) => Move?.Invoke(this, e);
        protected virtual void OnResize(EventArgs e) => Resize?.Invoke(this, e);
        protected virtual void OnSizeChanged(EventArgs e) => SizeChanged?.Invoke(this, e);
        protected virtual void OnParentChanged(EventArgs e) => ParentChanged?.Invoke(this, e);
        protected virtual void OnBackColorChanged(EventArgs e) => BackColorChanged?.Invoke(this, e);
        protected virtual void OnForeColorChanged(EventArgs e) => ForeColorChanged?.Invoke(this, e);
        protected virtual void OnFontChanged(EventArgs e) => FontChanged?.Invoke(this, e);
        protected virtual void OnMouseEnter(EventArgs e) => MouseEnter?.Invoke(this, e);
        protected virtual void OnMouseLeave(EventArgs e) => MouseLeave?.Invoke(this, e);
        protected virtual void OnEnter(EventArgs e) => Enter?.Invoke(this, e);
        protected virtual void OnLeave(EventArgs e) => Leave?.Invoke(this, e);
        protected virtual void OnGotFocus(EventArgs e) => GotFocus?.Invoke(this, e);
        protected virtual void OnLostFocus(EventArgs e) => LostFocus?.Invoke(this, e);
        protected virtual void OnValidating(CancelEventArgs e) => Validating?.Invoke(this, e);
        protected virtual void OnValidated(EventArgs e) => Validated?.Invoke(this, e);
        protected virtual void OnHandleCreated(EventArgs e) => HandleCreated?.Invoke(this, e);
        protected virtual void OnHandleDestroyed(EventArgs e) => HandleDestroyed?.Invoke(this, e);
        protected virtual void OnCreateControl() { }
        protected virtual void OnMouseDown(MouseEventArgs e) => MouseDown?.Invoke(this, e);
        protected virtual void OnMouseUp(MouseEventArgs e) => MouseUp?.Invoke(this, e);
        protected virtual void OnMouseMove(MouseEventArgs e) => MouseMove?.Invoke(this, e);
        protected virtual void OnMouseClick(MouseEventArgs e) => MouseClick?.Invoke(this, e);
        protected virtual void OnMouseDoubleClick(MouseEventArgs e) => MouseDoubleClick?.Invoke(this, e);
        protected virtual void OnMouseWheel(MouseEventArgs e) => MouseWheel?.Invoke(this, e);
        protected virtual void OnKeyDown(KeyEventArgs e) => KeyDown?.Invoke(this, e);
        protected virtual void OnKeyUp(KeyEventArgs e) => KeyUp?.Invoke(this, e);
        protected virtual void OnKeyPress(KeyPressEventArgs e) => KeyPress?.Invoke(this, e);
        protected virtual void OnPreviewKeyDown(PreviewKeyDownEventArgs e) => PreviewKeyDown?.Invoke(this, e);
        protected virtual void OnControlAdded(ControlEventArgs e) => ControlAdded?.Invoke(this, e);
        protected virtual void OnControlRemoved(ControlEventArgs e) => ControlRemoved?.Invoke(this, e);
        protected virtual void OnLayout(LayoutEventArgs levent) { Arrange(); Layout?.Invoke(this, levent); }
        protected void InvokeOnClick(Control? toInvoke, EventArgs e) => toInvoke?.OnClick(e);

        public override string ToString() => $"{GetType()}, Text: {Text}";
    }

    /// <summary>A control of COM. It stays empty: there are only the names, so that an app loads that has one in a corner of it.</summary>
    public abstract class AxHost : Control
    {
        protected AxHost(string clsid) : this(clsid, 0) { }
        protected AxHost(string clsid, int flags) => throw new PlatformNotSupportedException($"Controls of COM cannot be shown here: {clsid}.");

        public class ConnectionPointCookie
        {
            public ConnectionPointCookie(object source, object sink, Type eventInterface) => throw new PlatformNotSupportedException($"Events of COM do not come through here: {eventInterface}.");
            public void Disconnect() { }
        }
    }

    /// <summary>What is seen of a control: what it draws itself, the element that does its work, and the faces of those in it.</summary>
    internal sealed class Face : W.Grid
    {
        public readonly Control Owner;
        public readonly Field Field;
        private W.Image? _painted;

        public Face(Control owner)
        {
            (Owner, Field) = (owner, new Field(owner));
            ClipToBounds = true;
            Focusable = false;
            Children.Add(Field);
        }

        public FrameworkElement? Inner
        {
            get;
            set
            {
                if (field == value) return;
                if (field != null) Children.Remove(field);
                field = value;
                if (value is W.ScrollViewer s) { Children.Remove(Field); s.Content = Field; }
                if (value != null) Children.Insert(_painted == null ? 0 : 1, value);
                if (value is not W.ScrollViewer && !Children.Contains(Field)) Children.Add(Field);
            }
        }

        public ImageSource? Painted
        {
            set
            {
                if (_painted == null) Children.Insert(Owner.DrawsOver ? Children.Count : 0, _painted = new W.Image { Stretch = Stretch.None, HorizontalAlignment = System.Windows.HorizontalAlignment.Left, VerticalAlignment = VerticalAlignment.Top, IsHitTestVisible = false });
                _painted.Source = value;
            }
        }

        /// <summary>The face that something lies in.</summary>
        public static Face? Around(DependencyObject? o)
        {
            while (o is not null and not Face) o = (o is Visual ? VisualTreeHelper.GetParent(o) : null) ?? LogicalTreeHelper.GetParent(o);
            return o as Face;
        }
    }

    /// <summary>Where the faces of those lie that stand in a control, at the places that its layout gave them.</summary>
    internal sealed class Field(Control owner) : W.Canvas
    {
        public void Take()
        {
            Children.Clear();
            for (var i = owner.Controls.Count - 1; i >= 0; i--) // Here the first one lies at the top.
            {
                var f = owner.Controls[i].Face;
                (f.Parent as W.Panel)?.Children.Remove(f);
                Put(f);
                Children.Add(f);
            }
            foreach (Control c in owner.Controls) if (c.Wanted && ErrorProvider.Beside(c) is { } sign) Children.Add(sign.Element(c));
        }

        public static void Put(Face f)
        {
            var b = f.Owner.Bounds;
            SetLeft(f, b.X);
            SetTop(f, b.Y);
            (f.Width, f.Height) = (b.Width, b.Height);
            ErrorProvider.Beside(f.Owner)?.Stand(b);
        }

        /// <summary>What is scrolled must say how large it is.</summary>
        public void Spread() { if (Parent is W.ScrollViewer && owner.Around() is var s) (Width, Height) = (s.Width, s.Height); }
    }

    /// <summary>From what System.Drawing has to what WPF has.</summary>
    internal static class Looks
    {
        public static Brush Of(Color c) { var b = new System.Windows.Media.SolidColorBrush(System.Windows.Media.Color.FromArgb(c.A, c.R, c.G, c.B)); b.Freeze(); return b; }

        public static ImageSource? Of(Image? image)
        {
            if (image == null) return null;
            var s = new MemoryStream();
            image.Save(s, System.Drawing.Imaging.ImageFormat.Png);
            s.Position = 0;
            var b = new BitmapImage();
            b.BeginInit();
            b.CacheOption = BitmapCacheOption.OnLoad;
            b.StreamSource = s;
            b.EndInit();
            b.Freeze();
            return b;
        }

        /// <summary>A text with a picture before it. Without a picture it stays a text.</summary>
        public static object With(ImageList.Picture? picture, string text)
        {
            if (picture == null) return text;
            var both = new W.StackPanel { Orientation = W.Orientation.Horizontal };
            both.Children.Add(new W.Image { Source = picture.Source, Stretch = Stretch.None, Margin = new(0, 0, 3, 0) });
            both.Children.Add(new W.TextBlock { Text = text, VerticalAlignment = VerticalAlignment.Center });
            return both;
        }

        public static Brush? Of(Image? image, ImageLayout how) => Of(image) is not { } s ? null : new ImageBrush(s)
        {
            Stretch = how switch { ImageLayout.Stretch => Stretch.Fill, ImageLayout.Zoom => Stretch.Uniform, _ => Stretch.None },
            TileMode = how == ImageLayout.Tile ? TileMode.Tile : TileMode.None,
            AlignmentX = how == ImageLayout.None ? AlignmentX.Left : AlignmentX.Center,
            AlignmentY = how == ImageLayout.None ? AlignmentY.Top : AlignmentY.Center,
            ViewportUnits = how == ImageLayout.Tile ? BrushMappingMode.Absolute : BrushMappingMode.RelativeToBoundingBox,
            Viewport = how == ImageLayout.Tile ? new(0, 0, s.Width, s.Height) : new(0, 0, 1, 1),
        };

        public static void Put(FrameworkElement to, Font font)
        {
            to.SetValue(System.Windows.Documents.TextElement.FontFamilyProperty, new System.Windows.Media.FontFamily(font.Name));
            to.SetValue(System.Windows.Documents.TextElement.FontSizeProperty, font.SizeInPoints * 96.0 / 72);
            to.SetValue(System.Windows.Documents.TextElement.FontWeightProperty, font.Bold ? FontWeights.Bold : FontWeights.Normal);
            to.SetValue(System.Windows.Documents.TextElement.FontStyleProperty, font.Italic ? FontStyles.Italic : FontStyles.Normal);
        }

        /// <summary>The font of the program again.</summary>
        public static void Plain(FrameworkElement of)
        {
            foreach (var p in new[] { System.Windows.Documents.TextElement.FontFamilyProperty, System.Windows.Documents.TextElement.FontSizeProperty, System.Windows.Documents.TextElement.FontWeightProperty, System.Windows.Documents.TextElement.FontStyleProperty }) of.ClearValue(p);
        }

        /// <summary>The letter to press with Alt stands after another sign there.</summary>
        public static string Access(string text, bool mnemonic = true)
        {
            text = text.Replace("_", "__", StringComparison.Ordinal);
            return mnemonic ? text.Replace("&&", "\0", StringComparison.Ordinal).Replace('&', '_').Replace('\0', '&') : text;
        }

        public static (System.Windows.HorizontalAlignment X, VerticalAlignment Y, TextAlignment Text) Of(ContentAlignment a)
        {
            var x = ((int)a & 0x111) != 0 ? 0 : ((int)a & 0x222) != 0 ? 1 : 2;
            return ((System.Windows.HorizontalAlignment)x, (int)a < 0x10 ? VerticalAlignment.Top : (int)a < 0x100 ? VerticalAlignment.Center : VerticalAlignment.Bottom, x == 0 ? TextAlignment.Left : x == 1 ? TextAlignment.Center : TextAlignment.Right);
        }
    }

    /// <summary>From the keys and buttons of WPF to those here.</summary>
    internal static class Pressing
    {
        public static Keys Of(System.Windows.Input.KeyEventArgs e) => (Keys)KeyInterop.VirtualKeyFromKey(e.Key == Key.System ? e.SystemKey : e.Key);
        public static Keys Modifiers
        {
            get { var m = Keyboard.Modifiers; return ((m & System.Windows.Input.ModifierKeys.Shift) != 0 ? Keys.Shift : 0) | ((m & System.Windows.Input.ModifierKeys.Control) != 0 ? Keys.Control : 0) | ((m & System.Windows.Input.ModifierKeys.Alt) != 0 ? Keys.Alt : 0); }
        }
        public static MouseButtons Buttons => (Mouse.LeftButton == MouseButtonState.Pressed ? MouseButtons.Left : 0) | (Mouse.RightButton == MouseButtonState.Pressed ? MouseButtons.Right : 0) | (Mouse.MiddleButton == MouseButtonState.Pressed ? MouseButtons.Middle : 0);
        public static MouseButtons Of(MouseButton b) => b switch { MouseButton.Left => MouseButtons.Left, MouseButton.Right => MouseButtons.Right, MouseButton.Middle => MouseButtons.Middle, MouseButton.XButton1 => MouseButtons.XButton1, _ => MouseButtons.XButton2 };
    }
}

#pragma warning restore

namespace System.Windows.Forms
{
    using System.ComponentModel;

    public interface IWin32Window { IntPtr Handle { get; } }

    public enum DialogResult { None = 0, OK = 1, Cancel = 2, Abort = 3, Retry = 4, Ignore = 5, Yes = 6, No = 7 }

    public delegate void MethodInvoker();

    /// <summary>A dialog of the system. It is the one that the dialogs of WPF are here.</summary>
    public abstract class CommonDialog : Component
    {
        public object? Tag { get; set; }
    #pragma warning disable CS0067 // our dialogs have no help
        public event EventHandler? HelpRequest;
    #pragma warning restore CS0067

        public abstract void Reset();
        public DialogResult ShowDialog() => ShowDialog(null);
        public DialogResult ShowDialog(IWin32Window? owner) => RunDialog(owner?.Handle ?? IntPtr.Zero) ? DialogResult.OK : DialogResult.Cancel;
        protected abstract bool RunDialog(IntPtr hwndOwner);

        /// <summary>The window in front: handles of windows say nothing here.</summary>
        internal static Window? Front => System.Windows.Application.Current is { } a ? a.Dispatcher.Invoke(() => a.Windows.Cast<Window>().LastOrDefault(w => w.IsActive) ?? a.MainWindow) : null;
        internal static T OnUi<T>(Func<T> work) => System.Windows.Application.Current is { } a && !a.Dispatcher.CheckAccess() ? a.Dispatcher.Invoke(work) : work();
    }

    public abstract class FileDialog : CommonDialog
    {
        private protected FileDialog() { }
        private protected abstract Microsoft.Win32.FileDialog Own { get; }

        public bool AddExtension { get => Own.AddExtension; set => Own.AddExtension = value; }
        public virtual bool CheckFileExists { get => Own.CheckFileExists; set => Own.CheckFileExists = value; }
        public bool CheckPathExists { get => Own.CheckPathExists; set => Own.CheckPathExists = value; }
        public string DefaultExt { get => Own.DefaultExt; set => Own.DefaultExt = value?.TrimStart('.') ?? ""; }
        public bool DereferenceLinks { get => Own.DereferenceLinks; set => Own.DereferenceLinks = value; }
        public string FileName { get => Own.FileName; set => Own.FileName = value ?? ""; }
        public string[] FileNames => Own.FileNames;
        public string Filter
        {
            get => Own.Filter;
            set
            {
                if (!string.IsNullOrEmpty(value) && value.Split('|').Length % 2 != 0) throw new ArgumentException("A filter is made of pairs of a description and its patterns.", nameof(value));
                Own.Filter = value ?? "";
            }
        }
        public int FilterIndex { get => Own.FilterIndex; set => Own.FilterIndex = value; }
        public string InitialDirectory { get => Own.InitialDirectory; set => Own.InitialDirectory = value ?? ""; }
        public bool RestoreDirectory { get => Own.RestoreDirectory; set => Own.RestoreDirectory = value; }
        public bool ShowHelp { get; set; }
        public bool SupportMultiDottedExtensions { get; set; }
        public string Title { get => Own.Title; set => Own.Title = value ?? ""; }
        public bool ValidateNames { get => Own.ValidateNames; set => Own.ValidateNames = value; }
        public bool AutoUpgradeEnabled { get; set; } = true;

        public event CancelEventHandler? FileOk { add => Own.FileOk += value; remove => Own.FileOk -= value; }

        public override void Reset() => Own.Reset();
        protected override bool RunDialog(IntPtr hwndOwner) => OnUi(() => Own.ShowDialog(Front) == true);
        public override string ToString() => $"{GetType()}: Title: {Title}, FileName: {FileName}";
    }

    public sealed class OpenFileDialog : FileDialog
    {
        private readonly Microsoft.Win32.OpenFileDialog _own = new();
        private protected override Microsoft.Win32.FileDialog Own => _own;
        public bool Multiselect { get => _own.Multiselect; set => _own.Multiselect = value; }
        public bool ReadOnlyChecked { get => _own.ReadOnlyChecked; set => _own.ReadOnlyChecked = value; }
        public bool ShowReadOnly { get => _own.ShowReadOnly; set => _own.ShowReadOnly = value; }
        public string SafeFileName => _own.SafeFileName;
        public string[] SafeFileNames => _own.SafeFileNames;
        public IO.Stream OpenFile() => _own.OpenFile();
    }

    public sealed class SaveFileDialog : FileDialog
    {
        private readonly Microsoft.Win32.SaveFileDialog _own = new();
        private protected override Microsoft.Win32.FileDialog Own => _own;
        public bool CreatePrompt { get => _own.CreatePrompt; set => _own.CreatePrompt = value; }
        public bool OverwritePrompt { get => _own.OverwritePrompt; set => _own.OverwritePrompt = value; }
        public IO.Stream OpenFile() => _own.OpenFile();
    }

    public sealed class FolderBrowserDialog : CommonDialog
    {
        public string Description { get; set; } = "";
        public bool UseDescriptionForTitle { get; set; }
        /// <summary>Where to begin when no folder is selected. Unlike there, one may leave it.</summary>
        public Environment.SpecialFolder RootFolder { get; set; } = Environment.SpecialFolder.Desktop;
        public string SelectedPath { get => _path; set => _path = value ?? ""; }
        private string _path = "";
        public string InitialDirectory { get; set; } = "";
        public bool ShowNewFolderButton { get; set; } = true;
        public bool AutoUpgradeEnabled { get; set; } = true;

        public override void Reset() => (Description, RootFolder, SelectedPath, InitialDirectory, ShowNewFolderButton) = ("", Environment.SpecialFolder.Desktop, "", "", true);

        protected override bool RunDialog(IntPtr hwndOwner) => OnUi(() =>
        {
            var start = new[] { SelectedPath, InitialDirectory, Environment.GetFolderPath(RootFolder) }.FirstOrDefault(IO.Directory.Exists) ?? "";
            var ask = new Microsoft.Win32.OpenFolderDialog { Title = Description, InitialDirectory = start };
            if (ask.ShowDialog(Front) != true) return false;
            SelectedPath = ask.FolderName;
            return true;
        });
    }
}

#pragma warning restore

namespace System.Windows.Forms
{
    using System.Drawing;
    using System.Windows.Data;
    using System.Windows.Media;

    using Color = System.Drawing.Color;
    using DashStyle = System.Drawing.Drawing2D.DashStyle;
    using Pen = System.Drawing.Pen;
    using Point = System.Drawing.Point;
    using Size = System.Drawing.Size;
    using SolidBrush = System.Drawing.SolidBrush;
    using SystemColors = System.Drawing.SystemColors;
    using W = System.Windows.Controls;

    // What an app draws itself in a list, and what helps it.

    public class DrawItemEventArgs(Graphics graphics, Font? font, Rectangle rect, int index, DrawItemState state, Color foreColor, Color backColor) : EventArgs, IDisposable
    {
        public DrawItemEventArgs(Graphics graphics, Font? font, Rectangle rect, int index, DrawItemState state) : this(graphics, font, rect, index, state, SystemColors.WindowText, SystemColors.Window) { }
        private bool IsSelected => (state & DrawItemState.Selected) != 0;
        public Graphics Graphics => graphics;
        public Font? Font => font;
        public Rectangle Bounds => rect;
        public int Index => index;
        public DrawItemState State => state;
        public Color ForeColor => IsSelected ? SystemColors.HighlightText : foreColor;
        public Color BackColor => IsSelected ? SystemColors.Highlight : backColor;
        public virtual void DrawBackground() { using var b = new SolidBrush(BackColor); graphics.FillRectangle(b, rect); }
        public virtual void DrawFocusRectangle() { if ((state & (DrawItemState.Focus | DrawItemState.NoFocusRect)) == DrawItemState.Focus) ControlPaint.DrawFocusRectangle(graphics, rect, ForeColor, BackColor); }
        public void Dispose() { Dispose(true); GC.SuppressFinalize(this); }
        protected virtual void Dispose(bool disposing) { }
    }
    public class MeasureItemEventArgs(Graphics graphics, int index, int itemHeight) : EventArgs
    {
        public MeasureItemEventArgs(Graphics graphics, int index) : this(graphics, index, 0) { }
        public Graphics Graphics => graphics;
        public int Index => index;
        public int ItemHeight { get; set; } = itemHeight;
        public int ItemWidth { get; set; }
    }
    public delegate void DrawItemEventHandler(object? sender, DrawItemEventArgs e);
    public delegate void MeasureItemEventHandler(object? sender, MeasureItemEventArgs e);

    /// <summary>A list whose app draws the things in it.</summary>
    internal interface IDrawsItems
    {
        int HeightOf(int index);
        void Draw(Graphics g, Rectangle bounds, int index, DrawItemState state);
    }

    /// <summary>A place in such a list. It still says its text, for those who look for one.</summary>
    internal sealed record ItemToDraw(IDrawsItems Of, int Index, string Text) { public override string ToString() => Text; }

    /// <summary>Shows what the app has drawn for a place in a list.</summary>
    internal sealed class DrawnItem : FrameworkElement
    {
        public static readonly DependencyProperty IsLitProperty = DependencyProperty.Register(nameof(IsLit), typeof(bool), typeof(DrawnItem), new FrameworkPropertyMetadata(false, FrameworkPropertyMetadataOptions.AffectsRender));
        public static DataTemplate Template => field ??= new() { VisualTree = new(typeof(DrawnItem)) };
        public bool IsLit => (bool)GetValue(IsLitProperty)!;
        /// <summary>It stands in the closed box, not in the list.</summary>
        private bool _isInBox = true;

        public DrawnItem()
        {
            DataContextChanged += (_, _) => { InvalidateMeasure(); InvalidateVisual(); };
            Loaded += (_, _) =>
            {
                for (DependencyObject? o = this; o != null; o = VisualTreeHelper.GetParent(o))
                {
                    if (o is not W.ListBoxItem i) continue;
                    // The app draws the whole row, up to its edges.
                    (_isInBox, i.Padding, i.HorizontalContentAlignment) = (false, default, System.Windows.HorizontalAlignment.Stretch);
                    SetBinding(IsLitProperty, new Binding(i is W.ComboBoxItem ? nameof(W.ComboBoxItem.IsHighlighted) : nameof(i.IsSelected)) { Source = i });
                    InvalidateVisual();
                    break;
                }
            };
        }
        protected override System.Windows.Size MeasureOverride(System.Windows.Size availableSize) =>
            new(double.IsInfinity(availableSize.Width) ? 0 : availableSize.Width, DataContext is ItemToDraw i ? Math.Min(i.Of.HeightOf(i.Index), availableSize.Height) : 0);
        protected override void OnRender(DrawingContext drawingContext)
        {
            if (DataContext is not ItemToDraw i || ActualWidth < 1 || ActualHeight < 1) return;
            using var image = new Bitmap((int)Math.Ceiling(ActualWidth), (int)Math.Ceiling(ActualHeight));
            using (var g = Graphics.FromImage(image)) i.Of.Draw(g, new(default, image.Size), i.Index, (_isInBox ? DrawItemState.ComboBoxEdit : 0) | (IsLit ? DrawItemState.Selected | DrawItemState.Focus : 0) | (IsEnabled ? 0 : DrawItemState.Disabled));
            drawingContext.DrawImage(Looks.Of(image), new(0, 0, image.Width, image.Height));
        }
        /// <summary>The app wants to draw all of them again.</summary>
        public static void Again(DependencyObject below)
        {
            if (below is DrawnItem d) d.InvalidateVisual();
            for (var i = 0; i < VisualTreeHelper.GetChildrenCount(below); i++) Again(VisualTreeHelper.GetChild(below, i)!);
        }
    }

    public sealed class ControlPaint
    {
        private ControlPaint() { }
        public static void DrawFocusRectangle(Graphics graphics, Rectangle rectangle) => DrawFocusRectangle(graphics, rectangle, SystemColors.ControlText, SystemColors.Control);
        public static void DrawFocusRectangle(Graphics graphics, Rectangle rectangle, Color foreColor, Color backColor) => DrawBorder(graphics, rectangle, foreColor, ButtonBorderStyle.Dotted);
        public static void DrawBorder(Graphics graphics, Rectangle bounds, Color color, ButtonBorderStyle style)
        {
            if (style == ButtonBorderStyle.None || bounds.Width < 1 || bounds.Height < 1) return;
            using var pen = new Pen(color) { DashStyle = style switch { ButtonBorderStyle.Dotted => DashStyle.Dot, ButtonBorderStyle.Dashed => DashStyle.Dash, _ => DashStyle.Solid } };
            graphics.DrawRectangle(pen, bounds.X, bounds.Y, bounds.Width - 1, bounds.Height - 1);
        }
    }

    /// <summary>Draws and measures a text in a given place.</summary>
    public sealed class TextRenderer
    {
        private TextRenderer() { }
        public static void DrawText(IDeviceContext dc, string? text, Font? font, Point pt, Color foreColor) => DrawText(dc, text, font, pt, foreColor, Color.Empty, TextFormatFlags.Default);
        public static void DrawText(IDeviceContext dc, string? text, Font? font, Point pt, Color foreColor, TextFormatFlags flags) => DrawText(dc, text, font, pt, foreColor, Color.Empty, flags);
        public static void DrawText(IDeviceContext dc, string? text, Font? font, Point pt, Color foreColor, Color backColor, TextFormatFlags flags) => DrawText(dc, text, font, new Rectangle(pt, MeasureText(text, font)), foreColor, backColor, flags | TextFormatFlags.NoClipping);
        public static void DrawText(IDeviceContext dc, string? text, Font? font, Rectangle bounds, Color foreColor) => DrawText(dc, text, font, bounds, foreColor, Color.Empty, TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
        public static void DrawText(IDeviceContext dc, string? text, Font? font, Rectangle bounds, Color foreColor, TextFormatFlags flags) => DrawText(dc, text, font, bounds, foreColor, Color.Empty, flags);
        public static void DrawText(IDeviceContext dc, string? text, Font? font, Rectangle bounds, Color foreColor, Color backColor, TextFormatFlags flags)
        {
            if (string.IsNullOrEmpty(text)) return;
            var g = dc as Graphics ?? throw new ArgumentException("A text is drawn on Graphics only.", nameof(dc));
            using var how = How(flags);
            if (backColor is { IsEmpty: false, A: > 0 }) { using var behind = new SolidBrush(backColor); g.FillRectangle(behind, bounds); }
            using var brush = new SolidBrush(foreColor);
            g.DrawString(text, font ?? Control.DefaultFont, brush, bounds, how);
        }
        public static Size MeasureText(string? text, Font? font) => MeasureText(text, font, new(int.MaxValue, int.MaxValue), TextFormatFlags.Default);
        public static Size MeasureText(string? text, Font? font, Size proposedSize) => MeasureText(text, font, proposedSize, TextFormatFlags.Default);
        public static Size MeasureText(string? text, Font? font, Size proposedSize, TextFormatFlags flags)
        {
            using var on = new Bitmap(1, 1);
            using var g = Graphics.FromImage(on);
            return MeasureText(g, text, font, proposedSize, flags);
        }
        public static Size MeasureText(IDeviceContext dc, string? text, Font? font) => MeasureText(dc, text, font, new(int.MaxValue, int.MaxValue), TextFormatFlags.Default);
        public static Size MeasureText(IDeviceContext dc, string? text, Font? font, Size proposedSize) => MeasureText(dc, text, font, proposedSize, TextFormatFlags.Default);
        public static Size MeasureText(IDeviceContext dc, string? text, Font? font, Size proposedSize, TextFormatFlags flags)
        {
            if (string.IsNullOrEmpty(text)) return default;
            using var how = How(flags);
            static float Most(int length) => length is <= 0 or > 100_000 ? 100_000 : length;
            return Size.Ceiling((dc as Graphics ?? throw new ArgumentException("A text is measured on Graphics only.", nameof(dc))).MeasureString(text, font ?? Control.DefaultFont, new SizeF(Most(proposedSize.Width), Most(proposedSize.Height)), how));
        }

        private static StringFormat How(TextFormatFlags f)
        {
            static StringAlignment Of(bool center, bool far) => center ? StringAlignment.Center : far ? StringAlignment.Far : StringAlignment.Near;
            bool Has(TextFormatFlags flag) => (f & flag) != 0;
            var how = new StringFormat
            {
                Alignment = Of(Has(TextFormatFlags.HorizontalCenter), Has(TextFormatFlags.Right)),
                LineAlignment = Of(Has(TextFormatFlags.VerticalCenter), Has(TextFormatFlags.Bottom)),
                HotkeyPrefix = Has(TextFormatFlags.NoPrefix) ? System.Drawing.Text.HotkeyPrefix.None : Has(TextFormatFlags.HidePrefix) ? System.Drawing.Text.HotkeyPrefix.Hide : System.Drawing.Text.HotkeyPrefix.Show,
                Trimming = Has(TextFormatFlags.EndEllipsis) ? StringTrimming.EllipsisCharacter : Has(TextFormatFlags.WordEllipsis) ? StringTrimming.EllipsisWord : Has(TextFormatFlags.PathEllipsis) ? StringTrimming.EllipsisPath : StringTrimming.None,
            };
            if (!Has(TextFormatFlags.WordBreak | TextFormatFlags.TextBoxControl)) how.FormatFlags |= StringFormatFlags.NoWrap;
            if (Has(TextFormatFlags.NoClipping)) how.FormatFlags |= StringFormatFlags.NoClip;
            if (Has(TextFormatFlags.RightToLeft)) how.FormatFlags |= StringFormatFlags.DirectionRightToLeft;
            return how;
        }
    }
}

namespace System.Windows.Forms.VisualStyles
{
    using System.Drawing;
    using System.Windows.Data;
    using System.Windows.Media;

    /// <summary>A part of a control in the look of Windows. Here the look is that of the program, so these are names only.</summary>
    public class VisualStyleElement
    {
        private VisualStyleElement(string className, int part, int state) => (ClassName, Part, State) = (className, part, state);
        public string ClassName { get; }
        public int Part { get; }
        public int State { get; }
        public static VisualStyleElement CreateElement(string className, int part, int state) => new(className, part, state);
        public static class Window { }
        public static class TextBox { }
        public static class ProgressBar { }
        public static class StartPanel { }
        public static class TaskbarClock { }
    }
}

namespace System.Drawing.Design
{
    using System.ComponentModel;

    public enum UITypeEditorEditStyle { None = 1, Modal = 2, DropDown = 3 }

    public class PaintValueEventArgs(ITypeDescriptorContext? context, object? value, Graphics graphics, Rectangle bounds) : EventArgs
    {
        public ITypeDescriptorContext? Context => context;
        public object? Value => value;
        public Graphics Graphics => graphics;
        public Rectangle Bounds => bounds;
    }

    /// <summary>Edits a value in a list of properties. There is no such list here, so nobody calls it. It is there so that an app can be loaded that has one.</summary>
    public class UITypeEditor
    {
        public virtual bool IsDropDownResizable => false;
        public object? EditValue(IServiceProvider provider, object? value) => EditValue(null, provider, value);
        public virtual object? EditValue(ITypeDescriptorContext? context, IServiceProvider provider, object? value) => value;
        public UITypeEditorEditStyle GetEditStyle() => GetEditStyle(null);
        public virtual UITypeEditorEditStyle GetEditStyle(ITypeDescriptorContext? context) => UITypeEditorEditStyle.None;
        public bool GetPaintValueSupported() => GetPaintValueSupported(null);
        public virtual bool GetPaintValueSupported(ITypeDescriptorContext? context) => false;
        public void PaintValue(object? value, Graphics canvas, Rectangle rectangle) => PaintValue(new(null, value, canvas, rectangle));
        public virtual void PaintValue(PaintValueEventArgs e) { }
    }
}

namespace System.Windows.Forms
{
    using System.ComponentModel;
    using System.Drawing;
    using Color = System.Drawing.Color;
    using Point = System.Drawing.Point;
    using Size = System.Drawing.Size;
    using SystemColors = System.Drawing.SystemColors;
    using Why = DataGridViewDataErrorContexts;

    /// <summary>The table displays rows supplied directly by the app. Data binding is unsupported.</summary>
    public partial class DataGridView : Control, ISupportInitialize
    {
        public DataGridView()
        {
            Columns = CreateColumnsInstance();
            Rows = CreateRowsInstance();
            TopLeftHeaderCell = new DataGridViewTopLeftHeaderCell();
        }
        protected override Size DefaultSize => new(240, 150);
        protected virtual DataGridViewColumnCollection CreateColumnsInstance() => new(this);
        protected virtual DataGridViewRowCollection CreateRowsInstance() => new(this);
        public DataGridViewColumnCollection Columns { get; }
        public DataGridViewRowCollection Rows { get; }
        /// <summary>The columns as they stand beside each other.</summary>
        internal List<DataGridViewColumn> InOrder { get; } = [];
        void ISupportInitialize.BeginInit() { }
        void ISupportInitialize.EndInit() { }

        private void Set<T>(ref T field, T value, Action<EventArgs>? changed = null)
        {
            if (EqualityComparer<T>.Default.Equals(field, value)) return;
            field = value;
            Stale();
            changed?.Invoke(EventArgs.Empty);
        }

        // How it is.

        public bool ReadOnly { get; set => Set(ref field, value, OnReadOnlyChanged); }
        public bool MultiSelect { get; set { if (field == value) return; ClearSelection(); Set(ref field, value, OnMultiSelectChanged); } } = true;
        public bool AllowUserToDeleteRows { get; set => Set(ref field, value, OnAllowUserToDeleteRowsChanged); } = true;
        public bool AllowUserToOrderColumns { get; set => Set(ref field, value, OnAllowUserToOrderColumnsChanged); }
        public bool AllowUserToResizeColumns { get; set => Set(ref field, value, OnAllowUserToResizeColumnsChanged); } = true;
        public bool AllowUserToResizeRows { get; set => Set(ref field, value, OnAllowUserToResizeRowsChanged); } = true;
        public bool AutoGenerateColumns { get; set => Set(ref field, value, OnAutoGenerateColumnsChanged); } = true;
        public DataGridViewEditMode EditMode { get; set => Set(ref field, value, OnEditModeChanged); } = DataGridViewEditMode.EditOnKeystrokeOrF2;
        public DataGridViewSelectionMode SelectionMode
        {
            get;
            set
            {
                if (field == value) return;
                if (value is DataGridViewSelectionMode.FullColumnSelect or DataGridViewSelectionMode.ColumnHeaderSelect && Columns.All.Exists(c => c.SortMode == DataGridViewColumnSortMode.Automatic))
                    throw new InvalidOperationException($"DataGridView control's SelectionMode cannot be set to {value} while it has a column with SortMode set to DataGridViewColumnSortMode.Automatic.");
                ClearSelection();
                Set(ref field, value);
            }
        } = DataGridViewSelectionMode.RowHeaderSelect;
        public DataGridViewClipboardCopyMode ClipboardCopyMode { get; set => Set(ref field, value); } = DataGridViewClipboardCopyMode.EnableWithAutoHeaderText;
        public DataGridViewAutoSizeColumnsMode AutoSizeColumnsMode
        {
            get;
            set { if (field == value) return; DataGridViewAutoSizeColumnMode[] was = [.. Columns.All.Select(c => c.InheritedAutoSizeMode)]; Set(ref field, value); OnAutoSizeColumnsModeChanged(new(was)); }
        } = DataGridViewAutoSizeColumnsMode.None;
        public DataGridViewAutoSizeRowsMode AutoSizeRowsMode { get; set { if (field == value) return; var was = field; Set(ref field, value); OnAutoSizeRowsModeChanged(new(was != DataGridViewAutoSizeRowsMode.None)); } }
        public DataGridViewColumnHeadersHeightSizeMode ColumnHeadersHeightSizeMode { get; set { if (field == value) return; var was = field; Set(ref field, value); OnColumnHeadersHeightSizeModeChanged(new(was == DataGridViewColumnHeadersHeightSizeMode.AutoSize)); } }
        public DataGridViewRowHeadersWidthSizeMode RowHeadersWidthSizeMode { get; set { if (field == value) return; var was = field; Set(ref field, value); OnRowHeadersWidthSizeModeChanged(new(was > DataGridViewRowHeadersWidthSizeMode.DisableResizing)); } }
        public bool ColumnHeadersVisible { get; set => Set(ref field, value); } = true;
        public bool RowHeadersVisible { get; set => Set(ref field, value); } = true;
        public int ColumnHeadersHeight { get; set { ArgumentOutOfRangeException.ThrowIfLessThan(value, 4); Set(ref field, value, OnColumnHeadersHeightChanged); } } = 23;
        public int RowHeadersWidth { get; set { ArgumentOutOfRangeException.ThrowIfLessThan(value, 4); Set(ref field, value, OnRowHeadersWidthChanged); } } = 41;
        public ScrollBars ScrollBars { get; set => Set(ref field, value); } = ScrollBars.Both;
        public bool ShowCellErrors { get; set => Set(ref field, value); } = true;
        public bool ShowRowErrors { get; set => Set(ref field, value); } = true;
        public bool ShowCellToolTips { get; set => Set(ref field, value); } = true;
        public bool ShowEditingIcon { get; set; } = true;
        public bool StandardTab { get; set; }
        public DataGridViewHeaderCell TopLeftHeaderCell { get; set { field = value; value.DataGridView = this; Stale(); } }

        // How it looks.

        public Color BackgroundColor { get; set => Set(ref field, value, OnBackgroundColorChanged); } = SystemColors.AppWorkspace;
        public Color GridColor { get; set => Set(ref field, value, OnGridColorChanged); } = SystemColors.ControlDark;
        public BorderStyle BorderStyle { get; set => Set(ref field, value, OnBorderStyleChanged); } = BorderStyle.FixedSingle;
        public bool EnableHeadersVisualStyles { get; set => Set(ref field, value); } = true;
        public DataGridViewHeaderBorderStyle ColumnHeadersBorderStyle { get; set => Set(ref field, value, OnColumnHeadersBorderStyleChanged); } = DataGridViewHeaderBorderStyle.Raised;
        public DataGridViewHeaderBorderStyle RowHeadersBorderStyle { get; set => Set(ref field, value, OnRowHeadersBorderStyleChanged); } = DataGridViewHeaderBorderStyle.Raised;
        public DataGridViewCellBorderStyle CellBorderStyle { get; set { AdvancedCellBorderStyle.Right = Has(value, true); AdvancedCellBorderStyle.Bottom = Has(value, false); Set(ref field, value, OnCellBorderStyleChanged); } } = DataGridViewCellBorderStyle.Single;
        /// <summary>Whether cells have lines on their right side, or below them.</summary>
        private static DataGridViewAdvancedCellBorderStyle Has(DataGridViewCellBorderStyle s, bool onRight) =>
            s == DataGridViewCellBorderStyle.None || (onRight ? s >= DataGridViewCellBorderStyle.SingleHorizontal : s is >= DataGridViewCellBorderStyle.SingleVertical and <= DataGridViewCellBorderStyle.SunkenVertical)
                ? DataGridViewAdvancedCellBorderStyle.None : DataGridViewAdvancedCellBorderStyle.Single;
        public DataGridViewAdvancedBorderStyle AdvancedCellBorderStyle { get; } = new() { All = DataGridViewAdvancedCellBorderStyle.Single };
        public DataGridViewAdvancedBorderStyle AdvancedColumnHeadersBorderStyle { get; } = new() { All = DataGridViewAdvancedCellBorderStyle.Single };
        public DataGridViewAdvancedBorderStyle AdvancedRowHeadersBorderStyle { get; } = new() { All = DataGridViewAdvancedCellBorderStyle.Single };

        private DataGridViewCellStyle Follow(DataGridViewCellStyle? was, DataGridViewCellStyle now) { was?.Changed -= Stale; now.Changed += Stale; Stale(); return now; }
        public DataGridViewCellStyle DefaultCellStyle
        {
            get => field ??= Follow(null, new()
            {
                Alignment = DataGridViewContentAlignment.MiddleLeft, BackColor = SystemColors.Window, ForeColor = SystemColors.ControlText, SelectionBackColor = SystemColors.Highlight, SelectionForeColor = SystemColors.HighlightText,
                WrapMode = DataGridViewTriState.False,
            });
            set { field = Follow(field, value ?? new()); OnDefaultCellStyleChanged(EventArgs.Empty); }
        }
        public DataGridViewCellStyle RowsDefaultCellStyle { get => field ??= Follow(null, new()); set { field = Follow(field, value ?? new()); OnRowsDefaultCellStyleChanged(EventArgs.Empty); } }
        public DataGridViewCellStyle AlternatingRowsDefaultCellStyle { get => field ??= Follow(null, new()); set { field = Follow(field, value ?? new()); OnAlternatingRowsDefaultCellStyleChanged(EventArgs.Empty); } }
        private static DataGridViewCellStyle Heading => new()
        {
            Alignment = DataGridViewContentAlignment.MiddleLeft, BackColor = SystemColors.Control, ForeColor = SystemColors.WindowText, SelectionBackColor = SystemColors.Highlight, SelectionForeColor = SystemColors.HighlightText,
            WrapMode = DataGridViewTriState.True,
        };
        public DataGridViewCellStyle ColumnHeadersDefaultCellStyle { get => field ??= Follow(null, Heading); set { field = Follow(field, value ?? new()); OnColumnHeadersDefaultCellStyleChanged(EventArgs.Empty); } }
        public DataGridViewCellStyle RowHeadersDefaultCellStyle { get => field ??= Follow(null, Heading); set { field = Follow(field, value ?? new()); OnRowHeadersDefaultCellStyleChanged(EventArgs.Empty); } }

        /// <summary>What is said nearer to the cell counts more.</summary>
        internal DataGridViewCellStyle StyleOf(DataGridViewElement of)
        {
            var s = new DataGridViewCellStyle(DefaultCellStyle);
            void Over(DataGridViewBand? band) { if (band?.HasDefaultCellStyle == true) s.ApplyStyle(band.DefaultCellStyle); }
            void Row(DataGridViewRow? row)
            {
                s.ApplyStyle(RowsDefaultCellStyle);
                if (row?.Index % 2 == 1) s.ApplyStyle(AlternatingRowsDefaultCellStyle);
                Over(row);
            }
            switch (of)
            {
                case DataGridViewRowHeaderCell or DataGridViewColumnHeaderCell: s.ApplyStyle(of is DataGridViewRowHeaderCell ? RowHeadersDefaultCellStyle : ColumnHeadersDefaultCellStyle); break;
                case DataGridViewColumn c: Over(c); break;
                case DataGridViewRow r: Row(r); break;
                case DataGridViewCell c: Over(c.OwningColumn); Row(c.OwningRow); break;
            }
            if (of is DataGridViewCell { HasStyle: true } own) s.ApplyStyle(own.Style);
            s.Font ??= Font;
            return s;
        }

        // Cells, and how many there are.

        internal DataGridViewCell? CellAt(int column, int row) =>
            column < -1 || row < -1 || column >= Columns.Count || row >= Rows.Count ? null :
            row < 0 ? column < 0 ? TopLeftHeaderCell : Columns[column].HeaderCell : column < 0 ? Rows[row].HeaderCell : Rows[row].Cells[column];
        private static DataGridViewCellEventArgs At(DataGridViewCell c) => new(c.ColumnIndex, c.RowIndex);
        public DataGridViewCell this[int columnIndex, int rowIndex] { get => Rows[rowIndex].Cells[columnIndex]; set => Rows[rowIndex].Cells[columnIndex] = value; }
        public DataGridViewCell this[string columnName, int rowIndex] { get => Rows[rowIndex].Cells[columnName]; set => Rows[rowIndex].Cells[columnName] = value; }
        public int ColumnCount
        {
            get => Columns.Count;
            set
            {
                ArgumentOutOfRangeException.ThrowIfNegative(value);
                if (value == 0) Columns.Clear();
                while (Columns.Count > value) Columns.RemoveAt(Columns.Count - 1);
                while (Columns.Count < value) Columns.Add(null, null);
            }
        }
        public int RowCount
        {
            get => Rows.Count;
            set
            {
                var least = AllowUserToAddRows ? 1 : 0;
                if (value < least) throw new ArgumentOutOfRangeException(nameof(value), $"Value of '{value}' is not valid for 'RowCount'. 'RowCount' must be greater than or equal to {least}.");
                if (Columns.Count == 0 && value > 0) ColumnCount = 1;
                if (value > Rows.Count) Rows.Add(value - Rows.Count);
                else if (value == 0) Rows.Clear();
                else while (Rows.Count > value) Rows.RemoveAt(Rows.Count - 1 - (NewRow != null ? 1 : 0));
            }
        }
        public DataGridViewRow RowTemplate { get => field ??= new(); set { if (value?.DataGridView != null) throw new InvalidOperationException("A row that stands in a table cannot be the pattern for others."); field = value; } }
        internal DataGridViewRow Another()
        {
            var r = (DataGridViewRow)RowTemplate.Clone();
            if (r.Cells.Count == 0) r.CreateCells(this);
            return r;
        }

        // The empty row at the end, where the user begins another one.

        internal DataGridViewRow? NewRow { get; private set; }
        public int NewRowIndex => NewRow?.Index ?? -1;
        public bool AllowUserToAddRows { get; set { if (field == value) return; field = value; if (value) Offer(); else TakeBack(); OnAllowUserToAddRowsChanged(EventArgs.Empty); } } = true;
        private void Offer()
        {
            if (!AllowUserToAddRows || Columns.Count == 0 || NewRow != null) return;
            NewRow = Another();
            Rows.Put(Rows.Count, [NewRow], isNew: true);
        }
        private void TakeBack() { if (NewRow is not { } n) return; NewRow = null; Rows.Take(n.Index, 1); }
        /// <summary>The user has begun to write in the empty row, so it is a row like the others now.</summary>
        private void Accept()
        {
            if (NewRow == null || _current?.OwningRow != NewRow) return;
            _begun = NewRow;
            NewRow = null;
            Offer();
            if (NewRow is { } n) OnUserAddedRow(new(n));
        }
        /// <summary>A row that the user has begun, as long as nothing in it is a value.</summary>
        private DataGridViewRow? _begun;

        // Columns and rows come and go. Their lists say how. The current cell is left before, and entered again afterwards: it has another place then.

        internal void Came(DataGridViewColumn c, bool isBetween, Action how)
        {
            Stale();
            void Come()
            {
                how();
                var was = InOrder.ToArray();
                InOrder.Insert(Math.Clamp(c.AskedIndex ?? c.Index, 0, InOrder.Count), c);
                foreach (var r in Rows.All) r.Cells.Set(c.Index, c.NewCell());
                Moved(was);
                OnColumnAdded(new(c));
            }
            if (isBetween) Shift(Come); else Come();
            Offer();
        }
        internal void Goes(DataGridViewColumn c, Action how)
        {
            if (Columns.Count == 1) Empty();
            Stale();
            if (SortedColumn == c) (SortedColumn, SortOrder) = (null, SortOrder.None);
            Choosing(() =>
            {
                Forget(ChosenCells.Of.Where(i => i.OwningColumn == c));
                Forget(c);
                var row = _current?.OwningColumn == c ? _current.OwningRow : null;
                var next = InOrder.Skip(c.DisplayIndex + 1).Concat(InOrder.Take(c.DisplayIndex).Reverse()).FirstOrDefault(i => i.Visible);
                if (row != null) Lose();
                Shift(() =>
                {
                    var (was, index) = (InOrder.ToArray(), c.Index);
                    how();
                    InOrder.Remove(c);
                    foreach (var r in Rows.All) r.Cells.Drop(index);
                    Moved(was);
                    OnColumnRemoved(new(c));
                });
                if (row != null && next != null) Go(row.Cells[next.Index], choose: HasNoChoice, byUser: true);
            });
        }
        internal void AllGo(DataGridViewColumn[] columns, Action how)
        {
            Empty();
            Stale();
            ClearSelection();
            (SortedColumn, SortOrder) = (null, SortOrder.None);
            InOrder.Clear();
            how();
            foreach (var c in columns) OnColumnRemoved(new(c));
        }
        internal void MoveTo(DataGridViewColumn c, int to)
        {
            if (to < 0 || to >= InOrder.Count) throw new ArgumentOutOfRangeException(nameof(to), $"There is no place {to} for a column.");
            var was = InOrder.ToArray();
            InOrder.Remove(c);
            InOrder.Insert(to, c);
            Moved(was);
        }
        /// <summary>Tells which columns do not stand any more where they stood.</summary>
        private void Moved(DataGridViewColumn[] was)
        {
            foreach (var c in was.Where((c, i) => c.DataGridView == this && c.DisplayIndex != i).OrderBy(c => c.Index).ToArray()) OnColumnDisplayIndexChanged(new(c));
            Stale();
        }

        private void Shift(Action how)
        {
            if (_current is not { } c) { how(); return; }
            var moves = Go(null, choose: false);
            how();
            if (moves && c.DataGridView == this) Go(c, choose: false);
        }
        internal void Came(int at, int count, bool isNew, Action how)
        {
            Stale();
            void Come() { how(); OnRowsAdded(new(at, count)); }
            if (_current is { } c && c.RowIndex >= at) Shift(Come); else Come();
            if (!isNew) First();
        }
        /// <summary>Rows go. If the current cell is in one of them, the one that comes to its place becomes the current one, or else the one before it.</summary>
        internal void Goes(int at, List<DataGridViewRow> rows, Action how)
        {
            Stale();
            var gone = rows.ToHashSet();
            if (_begun != null && gone.Contains(_begun)) _begun = null;
            Choosing(() =>
            {
                foreach (var r in rows) Forget(r);
                Forget(ChosenCells.Of.Where(i => gone.Contains(i.OwningRow!)));
                var column = _current?.OwningRow is { } mine && gone.Contains(mine) ? _current.OwningColumn : null;
                if (column != null) Lose();
                void Take() { how(); OnRowsRemoved(new(at, rows.Count)); }
                if (_current is { } c && c.RowIndex >= at) Shift(Take); else Take();
                if (column != null && Rows.Count > 0 && Rows[Math.Clamp((NewRow?.Index ?? Rows.Count) - 1, 0, at)] is { Visible: true } next) Go(column is { Visible: true } ? next.Cells[column.Index] : FirstOf(next), choose: HasNoChoice, byUser: true);
            });
        }
        /// <summary>All rows go, the empty one too.</summary>
        private void Empty()
        {
            if (Rows.Count == 0) return;
            ClearSelection();
            Go(null, choose: false);
            NewRow = null;
            Rows.Take(0, Rows.Count);
        }
        internal void ClearRows() { Empty(); Offer(); }
        /// <summary>Another cell stands in the place of one.</summary>
        internal void Changed(DataGridViewCell was, DataGridViewCell now)
        {
            if (ChosenCells.Remove(was)) ChosenCells.Add(now);
            if (_current == was) { Drop(); _current = now; }
            if (was.View is { } v) v.Take();
        }

        // The current cell.

        private DataGridViewCell? _current;
        private bool _isGoing;
        public DataGridViewCell? CurrentCell
        {
            get => _current;
            set
            {
                if (value is DataGridViewHeaderCell || value != null && value.DataGridView != this) throw new ArgumentException("The cell is not one of this table.", nameof(value));
                if (value is { Visible: false }) throw new InvalidOperationException("Current cell cannot be set to an invisible cell.");
                if (value == null) ClearSelection();
                if (!Go(value)) throw new InvalidOperationException("Operation did not succeed because the program cannot commit or quit a cell value change.");
            }
        }
        public Point CurrentCellAddress => _current is { } c ? new(c.ColumnIndex, c.RowIndex) : new(-1, -1);
        public DataGridViewRow? CurrentRow => _current?.OwningRow;
        private DataGridViewCell? FirstOf(DataGridViewRow r) => InOrder.Find(c => c.Visible) is { } c ? r.Cells[c.Index] : null;
        /// <summary>As soon as there is a row to see, one cell is the current one. The empty row does not count, as long as the user does not come.</summary>
        private void First(bool withNew = false) { if (_current == null && HasFace && !_isGoing && Rows.All.Find(r => r.Visible && (withNew || r != NewRow)) is { } row && FirstOf(row) is { } c) Go(c, byUser: true); }
        /// <summary>The current cell goes away. The app is not asked.</summary>
        private void Lose() { Drop(); _current = null; OnCurrentCellChanged(EventArgs.Empty); }

        /// <summary>
        /// Another cell becomes the current one, if the app agrees with what is written in the old one. The app hears of it in the order that it knows:
        /// what is chosen changes before, when the app has asked for the move itself, and afterwards, when the user has.
        /// </summary>
        private bool Go(DataGridViewCell? to, bool choose = true, bool byUser = false)
        {
            if (_current is not { } was) was = null!;
            if (was == to) return true;
            if (_isGoing) return false;
            _isGoing = true;
            try
            {
                var isOtherRow = was?.OwningRow != to?.OwningRow;
                if (was != null)
                {
                    OnCellLeave(At(was));
                    if (isOtherRow) OnRowLeave(At(was));
                    if (!Finish(Why.Parsing | Why.Commit | Why.CurrentCellChange) || isOtherRow && !LeaveRow(was))
                    {
                        if (isOtherRow) OnRowEnter(At(was));
                        OnCellEnter(At(was));
                        ShowCurrent();
                        return false;
                    }
                }
                void Choose() { if (choose) Choosing(() => { None(); if (to != null) SetSelectedCellCore(to.ColumnIndex, to.RowIndex, true); }); }
                if (!byUser) Choose();
                if (to != null && isOtherRow) { if (to.OwningRow!.IsNewRow) OnDefaultValuesNeeded(new(to.OwningRow)); OnRowEnter(At(to)); }
                _current = to;
                OnCurrentCellChanged(EventArgs.Empty);
                if (to != null) OnCellEnter(At(to));
                if (byUser) Choose();
            }
            finally { _isGoing = false; }
            ShowCurrent();
            if (EditMode == DataGridViewEditMode.EditOnEnter && ContainsFocus && _current != null) BeginEdit(true);
            return true;
        }
        private bool LeaveRow(DataGridViewCell was)
        {
            var e = new DataGridViewCellCancelEventArgs(was.ColumnIndex, was.RowIndex);
            OnRowValidating(e);
            if (e.Cancel) return false;
            OnRowValidated(At(was));
            (_begun, IsCurrentRowDirty) = (null, false);
            return true;
        }
        protected virtual bool SetCurrentCellAddressCore(int columnIndex, int rowIndex, bool setAnchorCellAddress, bool validateCurrentCell, bool throughMouseClick) => Go(columnIndex < 0 || rowIndex < 0 ? null : this[columnIndex, rowIndex], choose: false, byUser: throughMouseClick);

        // What is chosen. A whole row is one thing, and so is a whole column.

        private sealed class Chosen<T>(HashSet<object> changed) where T : class
        {
            private readonly HashSet<T> _all = [];
            /// <summary>What was chosen last stands at the end.</summary>
            public readonly List<T> Of = [];
            private void Changed(T what) { if (!changed.Remove(what)) changed.Add(what); }
            public bool Contains(T? what) => what != null && _all.Contains(what);
            public bool Add(T what) { if (!_all.Add(what)) return false; Of.Add(what); Changed(what); return true; }
            public bool Remove(T what) { if (!_all.Remove(what)) return false; Of.Remove(what); Changed(what); return true; }
            public void Clear() { foreach (var i in Of) Changed(i); Of.Clear(); _all.Clear(); }
        }
        private readonly HashSet<object> _changed = [];
        private Chosen<DataGridViewRow> ChosenRows => field ??= new(_changed);
        private Chosen<DataGridViewColumn> ChosenColumns => field ??= new(_changed);
        private Chosen<DataGridViewCell> ChosenCells => field ??= new(_changed);
        private bool _isChoosing;
        private bool ChoosesRows => SelectionMode is DataGridViewSelectionMode.FullRowSelect or DataGridViewSelectionMode.RowHeaderSelect;
        private bool ChoosesColumns => SelectionMode is DataGridViewSelectionMode.FullColumnSelect or DataGridViewSelectionMode.ColumnHeaderSelect;

        /// <summary>Changes what is chosen. The app hears of it once, and only if something is different afterwards.</summary>
        private void Choosing(Action how, bool isSeen = false)
        {
            if (_isChoosing) { how(); return; }
            _isChoosing = true;
            try { how(); }
            finally { _isChoosing = false; }
            if (_changed.Count == 0) return;
            _changed.Clear();
            if (!isSeen) ShowChoice();
            OnSelectionChanged(EventArgs.Empty);
        }
        private void None() { ChosenRows.Clear(); ChosenColumns.Clear(); ChosenCells.Clear(); }
        private bool HasNoChoice => ChosenRows.Of.Count + ChosenColumns.Of.Count + ChosenCells.Of.Count == 0;
        /// <summary>What goes away is not chosen any more.</summary>
        private void Forget(DataGridViewBand b) { if (b is DataGridViewRow r) ChosenRows.Remove(r); else ChosenColumns.Remove((DataGridViewColumn)b); }
        private void Forget(IEnumerable<DataGridViewCell> cells) { foreach (var c in cells.ToArray()) ChosenCells.Remove(c); }
        internal bool IsChosen(DataGridViewCell c) => ChosenCells.Contains(c) || ChosenRows.Contains(c.OwningRow) || ChosenColumns.Contains(c.OwningColumn);
        internal bool IsChosen(DataGridViewBand b) => b is DataGridViewRow r ? ChosenRows.Contains(r) : ChosenColumns.Contains((DataGridViewColumn)b);
        internal void Choose(DataGridViewCell c, bool on) => Choosing(() => { if (on && !MultiSelect && !IsChosen(c)) None(); SetSelectedCellCore(c.ColumnIndex, c.RowIndex, on); });
        internal void Choose(DataGridViewBand b, bool on) => Choosing(() =>
        {
            if (b is DataGridViewRow ? !ChoosesRows : !ChoosesColumns) return;
            if (on && !MultiSelect && !IsChosen(b)) None();
            if (b is DataGridViewRow) SetSelectedRowCore(b.Index, on); else SetSelectedColumnCore(b.Index, on);
        });
        protected virtual void SetSelectedRowCore(int rowIndex, bool selected) => Choosing(() =>
        {
            var r = Rows[rowIndex];
            if (selected) { Forget(ChosenCells.Of.Where(i => i.OwningRow == r)); ChosenRows.Add(r); } else ChosenRows.Remove(r);
        });
        protected virtual void SetSelectedColumnCore(int columnIndex, bool selected) => Choosing(() =>
        {
            var c = Columns[columnIndex];
            if (selected) { Forget(ChosenCells.Of.Where(i => i.OwningColumn == c)); ChosenColumns.Add(c); } else ChosenColumns.Remove(c);
        });
        protected virtual void SetSelectedCellCore(int columnIndex, int rowIndex, bool selected) => Choosing(() =>
        {
            var c = this[columnIndex, rowIndex];
            if (SelectionMode == DataGridViewSelectionMode.FullRowSelect) { SetSelectedRowCore(rowIndex, selected); return; }
            if (SelectionMode == DataGridViewSelectionMode.FullColumnSelect) { SetSelectedColumnCore(columnIndex, selected); return; }
            if (selected) { if (!IsChosen(c)) ChosenCells.Add(c); return; }
            // The others of its row, or of its column, stay chosen.
            if (ChosenRows.Remove(c.OwningRow!)) foreach (DataGridViewCell o in c.OwningRow!.Cells) if (o != c) ChosenCells.Add(o);
            if (ChosenColumns.Remove(c.OwningColumn!)) foreach (var r in Rows.All) if (r != c.OwningRow) ChosenCells.Add(r.Cells[columnIndex]);
            ChosenCells.Remove(c);
        });
        public void ClearSelection() => Choosing(None);
        public void SelectAll() => Choosing(() =>
        {
            if (!MultiSelect) return;
            None();
            if (ChoosesRows) foreach (var r in Rows.All) ChosenRows.Add(r);
            else if (ChoosesColumns) foreach (var c in Columns.All) ChosenColumns.Add(c);
            else foreach (var r in Rows.All) foreach (DataGridViewCell c in r.Cells) ChosenCells.Add(c);
        });
        public bool AreAllCellsSelected(bool includeInvisibleCells) => Rows.All.TrueForAll(r => r.Cells.All.TrueForAll(c => !includeInvisibleCells && !c.Visible || IsChosen(c)));
        public DataGridViewSelectedRowCollection SelectedRows => new(ChosenRows.Of.AsEnumerable().Reverse());
        public DataGridViewSelectedColumnCollection SelectedColumns => new(ChosenColumns.Of.AsEnumerable().Reverse());
        public DataGridViewSelectedCellCollection SelectedCells => new(
            [.. SelectedRows.All.SelectMany(r => r.Cells.All), .. SelectedColumns.All.SelectMany(c => Rows.All.Select(r => r.Cells[c.Index])), .. ChosenCells.Of.AsEnumerable().Reverse()]);

        // A value is written.

        private readonly Dictionary<Type, Control> _editors = [];
        private DataGridViewCell? _editing;
        public Control? EditingControl { get; private set; }
        public Panel EditingPanel { get { if (field != null) return field; field = new(); field.Stand(this); return field; } }
        public bool IsCurrentCellInEditMode => _editing != null;
        public bool IsCurrentCellDirty { get; private set; }
        public bool IsCurrentRowDirty { get; private set; }

        public virtual void NotifyCurrentCellDirty(bool dirty)
        {
            if (_isPreparing || IsCurrentCellDirty == dirty) return;
            if (dirty) { Accept(); IsCurrentRowDirty = true; }
            IsCurrentCellDirty = dirty;
            OnCurrentCellDirtyStateChanged(EventArgs.Empty);
        }
        /// <summary>The control gets its value, which is no change by the user.</summary>
        private bool _isPreparing;

        /// <summary>What the user sees in a cell that is written in.</summary>
        internal object? EditedValue(DataGridViewCell c, Why why) => _editing != c ? null : EditingControl is IDataGridViewEditingControl e ? e.GetEditingControlFormattedValue(why) : (c as IDataGridViewEditingCell)?.GetEditingCellFormattedValue(why);

        public virtual bool BeginEdit(bool selectAll)
        {
            if (_current is not { } c) throw new InvalidOperationException("Operation cannot be performed because there is no current cell. The CurrentCell property needs to be set first.");
            if (_editing != null) return true;
            if (c.ReadOnly || c.EditType == null && c is not IDataGridViewEditingCell) return false;
            var e = new DataGridViewCellCancelEventArgs(c.ColumnIndex, c.RowIndex);
            OnCellBeginEdit(e);
            if (e.Cancel || _current != c || _editing != null) return _editing != null;
            _isPreparing = true;
            try
            {
                if (c.EditType is { } type)
                {
                    if (!_editors.TryGetValue(type, out var control)) _editors.Add(type, control = Activator.CreateInstance(type) as Control ?? throw new InvalidOperationException($"{type} is no control."));
                    if (control is not IDataGridViewEditingControl editor) throw new InvalidOperationException($"{type} cannot edit the value of a cell.");
                    var style = c.InheritedStyle;
                    var shown = c.Shown(ref style);
                    (_editing, EditingControl, editor.EditingControlDataGridView, editor.EditingControlRowIndex) = (c, control, this, c.RowIndex);
                    c.InitializeEditingControl(c.RowIndex, shown, style);
                    (control.Dock, EditingPanel.Size) = (DockStyle.Fill, c.Size);
                    EditingPanel.Controls.Add(control);
                    var s = new DataGridViewEditingControlShowingEventArgs(control, style);
                    OnEditingControlShowing(s);
                    editor.ApplyCellStyleToEditingControl(s.CellStyle);
                    editor.EditingControlValueChanged = false;
                    ShowEditor(c, control);
                    editor.PrepareEditingControlForEdit(selectAll);
                }
                else { _editing = c; ((IDataGridViewEditingCell)c).PrepareEditingCellForEdit(selectAll); Show(c); }
            }
            finally { _isPreparing = false; }
            return true;
        }

        public bool EndEdit() => EndEdit(Why.Parsing | Why.Commit);
        public bool EndEdit(Why context) { if (_editing == null) return true; if (!CommitEdit(context)) return false; End(); return true; }

        /// <summary>What the user has written becomes the value. The cell is still written in afterwards.</summary>
        public bool CommitEdit(Why context) => Commit(context) != Outcome.Refused;
        private enum Outcome { Taken, LetGo, Refused }
        private Outcome Commit(Why context)
        {
            if (!IsCurrentCellDirty || _current is not { } c) return Outcome.Taken;
            var (style, written) = (c.InheritedStyle, c.GetEditedFormattedValue(c.RowIndex, context));
            try
            {
                var e = new DataGridViewCellParsingEventArgs(c.RowIndex, c.ColumnIndex, written, c.ValueType, style);
                OnCellParsing(e);
                c.Value = e.ParsingApplied ? e.Value : c.ParseFormattedValue(written, e.InheritedCellStyle ?? style, null, null);
            }
            catch (Exception wrong) when (wrong is FormatException or ArgumentException or InvalidCastException or OverflowException or NotSupportedException)
            {
                var e = new DataGridViewDataErrorEventArgs(wrong, c.ColumnIndex, c.RowIndex, context | Why.Parsing) { Cancel = true };
                OnDataError(true, e);
                if (e.ThrowException) throw;
                if (e.Cancel) return Outcome.Refused;
                CancelEdit();
                return Outcome.LetGo;
            }
            _begun = null;
            NotifyCurrentCellDirty(false);
            return Outcome.Taken;
        }

        /// <summary>The value comes back that was there before.</summary>
        public bool CancelEdit()
        {
            if (_editing is not { } c) return true;
            if (IsCurrentCellDirty) { RefreshEdit(); NotifyCurrentCellDirty(false); }
            // A row that was only begun is the empty one again.
            if (_begun == null || _begun != c.OwningRow || NewRow is not { } n) return true;
            OnUserDeletingRow(new(n));
            TakeBack();
            OnUserDeletedRow(new(n));
            (NewRow, _begun, IsCurrentRowDirty) = (c.OwningRow, null, false);
            OnDefaultValuesNeeded(new(NewRow!));
            Stale();
            return true;
        }
        public bool RefreshEdit()
        {
            if (_editing is not { } c) return false;
            _isPreparing = true;
            try
            {
                var style = c.InheritedStyle;
                if (EditingControl is IDataGridViewEditingControl e) { c.InitializeEditingControl(c.RowIndex, c.Shown(ref style), style); e.EditingControlValueChanged = false; e.PrepareEditingControlForEdit(true); }
                else c.DetachEditingControl();
            }
            finally { _isPreparing = false; }
            Show(c);
            return true;
        }

        private void End() { if (_editing is not { } c) return; Drop(); OnCellEndEdit(At(c)); }
        /// <summary>The cell shows its value again.</summary>
        private void Drop()
        {
            if (_editing is not { } c) return;
            var hadFocus = EditingControl?.ContainsFocus == true;
            c.DetachEditingControl();
            _editing = null;
            if (EditingControl is { } control)
            {
                EditingControl = null;
                HideEditor();
                _isPreparing = true;
                EditingPanel.Controls.Remove(control);
                _isPreparing = false;
            }
            IsCurrentCellDirty = false;
            Show(c);
            if (hadFocus) FocusCurrent();
        }
        /// <summary>The user goes away from the current cell. The app can refuse what is written in it.</summary>
        private bool Finish(Why why)
        {
            if (_current is not { } c) return true;
            var e = new DataGridViewCellValidatingEventArgs(c.ColumnIndex, c.RowIndex, c.GetEditedFormattedValue(c.RowIndex, why));
            OnCellValidating(e);
            if (e.Cancel || Commit(why) is var o && o == Outcome.Refused) return false;
            if (o == Outcome.Taken) OnCellValidated(At(c));
            End();
            return true;
        }
        /// <summary>Gives a control the look of the cell that it stands in.</summary>
        internal static void Dress(Control control, DataGridViewCellStyle style)
        {
            // The font of the program stays, if the app does not want another one.
            control.Font = ((control as IDataGridViewEditingControl)?.EditingControlDataGridView is { } g ? g.FontOf(style) : style.Font)!;
            if (!style.BackColor.IsSystemColor) (control.BackColor, control.ForeColor) = (style.BackColor, style.ForeColor);
            else { control.ResetBackColor(); if (style.ForeColor.IsSystemColor) control.ResetForeColor(); else control.ForeColor = style.ForeColor; }
        }

        // Sorting.

        public DataGridViewColumn? SortedColumn { get; private set; }
        public SortOrder SortOrder { get; private set; }
        public virtual void Sort(DataGridViewColumn dataGridViewColumn, ListSortDirection direction)
        {
            ArgumentNullException.ThrowIfNull(dataGridViewColumn);
            if (dataGridViewColumn.DataGridView != this) throw new ArgumentException("The column is not one of this table.", nameof(dataGridViewColumn));
            var at = dataGridViewColumn.Index;
            Order((a, b) =>
            {
                var e = new DataGridViewSortCompareEventArgs(dataGridViewColumn, a.Cells[at].Value, b.Cells[at].Value, a.Index, b.Index);
                OnSortCompare(e);
                if (e.Handled) return e.SortResult;
                var (x, y) = (e.CellValue1 is DBNull ? null : e.CellValue1, e.CellValue2 is DBNull ? null : e.CellValue2);
                return x is IComparable && y != null && x.GetType() != y.GetType() || x is not null and not IComparable ? string.Compare(x.ToString(), y?.ToString(), StringComparison.CurrentCulture) : Comparer.Default.Compare(x, y);
            }, direction == ListSortDirection.Descending, dataGridViewColumn, direction == ListSortDirection.Descending ? SortOrder.Descending : SortOrder.Ascending);
        }
        public virtual void Sort(IComparer comparer) { ArgumentNullException.ThrowIfNull(comparer); Order(comparer.Compare, false, null, SortOrder.None); }
        private void Order(Comparison<DataGridViewRow> compare, bool isBack, DataGridViewColumn? column, SortOrder order)
        {
            // Rows that are equal stay in the order that they have. The empty one stays last.
            var rows = Rows.All.Where(r => r != NewRow).ToList();
            var sorted = isBack ? rows.OrderDescending(Comparer<DataGridViewRow>.Create(compare)) : rows.Order(Comparer<DataGridViewRow>.Create(compare));
            Stale();
            Shift(() => Rows.Order([.. sorted, .. NewRow is { } n ? [n] : Array.Empty<DataGridViewRow>()]));
            SortedColumn?.HeaderCell.SortGlyphDirection = SortOrder.None;
            (SortedColumn, SortOrder) = (column, order);
            column?.HeaderCell.SortGlyphDirection = order;
            OnSorted(EventArgs.Empty);
        }

        // What the user does. Which cell is meant, the face knows.

        private DataGridViewCell? _pressedAt, _currentBefore;
        private DataGridViewCellMouseEventArgs Local(DataGridViewCell c, MouseEventArgs e) { var r = WhereIs(c); return new(c.ColumnIndex, c.RowIndex, e.X - r.X, e.Y - r.Y, e); }
        /// <summary>The app hears of it before the cell becomes the current one.</summary>
        internal override RoutedEvent Down => UIElement.PreviewMouseDownEvent;
        protected override void OnMouseDown(MouseEventArgs e)
        {
            (_currentBefore, _pressedAt) = (_current, null);
            base.OnMouseDown(e);
            _pressedAt = Under(e.X, e.Y);
            if (_pressedAt is { } c) OnCellMouseDown(Local(c, e));
        }
        protected override void OnClick(EventArgs e)
        {
            base.OnClick(e);
            if (e is MouseEventArgs { Button: MouseButtons.Left } m && Under(m.X, m.Y) is { } c && c == _pressedAt) OnCellClick(At(c));
        }
        protected override void OnMouseClick(MouseEventArgs e)
        {
            base.OnMouseClick(e);
            if (Under(e.X, e.Y) is not { } c || c != _pressedAt) return;
            var hitsContent = e.Button == MouseButtons.Left && (c.View?.WasPressed == true || c.ContentBounds is var b && Local(c, e) is var at && b.Contains(at.X, at.Y));
            if (e.Button == MouseButtons.Left && c == _current && EditMode != DataGridViewEditMode.EditProgrammatically) Touch(c, Local(c, e));
            OnCellMouseClick(Local(c, e));
            if (e.Button == MouseButtons.Left && c.RowIndex < 0 && c.ColumnIndex >= 0) OnColumnHeaderMouseClick(Local(c, e));
            if (c.ColumnIndex < 0 && c.RowIndex >= 0) OnRowHeaderMouseClick(Local(c, e));
            if (hitsContent && c.DataGridView == this) OnCellContentClick(At(c));
        }
        /// <summary>A click at the current cell begins to write in it.</summary>
        private void Touch(DataGridViewCell c, MouseEventArgs at)
        {
            var isAtArrow = c is DataGridViewComboBoxCell { DisplayStyle: not DataGridViewComboBoxDisplayStyle.Nothing } && at.X > c.Size.Width - 20;
            if (_currentBefore != c && !isAtArrow || _editing != null || c.EditType == null || !BeginEdit(true)) return;
            if (EditingControl is ComboBox { HasFace: true } b) b.DroppedDown = true;
        }
        protected override void OnMouseUp(MouseEventArgs e)
        {
            if (Under(e.X, e.Y) is { } c && c == _pressedAt) OnCellMouseUp(Local(c, e));
            _pressedAt = null;
            base.OnMouseUp(e);
        }
        /// <summary>The button in a cell says that it was pressed. If that was the mouse, the click comes here by itself.</summary>
        internal void Pressed(DataGridViewCell c) { if (_pressedAt != null) c.View?.WasPressed = true; else if (Go(c, byUser: true)) Press(c); }
        private void Press(DataGridViewCell c) { OnCellClick(At(c)); if (c.DataGridView == this) OnCellContentClick(At(c)); }
        /// <summary>A check box has its new state before the app hears of the click. It becomes the value later.</summary>
        private void Mark(DataGridViewCellEventArgs e) { if (CellAt(e.ColumnIndex, e.RowIndex) is DataGridViewCheckBoxCell c && c == _current && EditMode != DataGridViewEditMode.EditProgrammatically && BeginEdit(false)) c.Toggle(); }
        protected virtual void OnCellContentClick(DataGridViewCellEventArgs e) { Mark(e); CellContentClick?.Invoke(this, e); }
        protected virtual void OnCellContentDoubleClick(DataGridViewCellEventArgs e) { Mark(e); CellContentDoubleClick?.Invoke(this, e); }
        protected override void OnMouseDoubleClick(MouseEventArgs e)
        {
            var c = Under(e.X, e.Y);
            if (c != null && e.Button == MouseButtons.Left) OnCellDoubleClick(At(c));
            base.OnMouseDoubleClick(e);
            if (c == null) return;
            OnCellMouseDoubleClick(Local(c, e));
            if (c is DataGridViewColumnHeaderCell { ColumnIndex: >= 0 }) OnColumnHeaderMouseDoubleClick(Local(c, e));
            if (c is DataGridViewRowHeaderCell) OnRowHeaderMouseDoubleClick(Local(c, e));
            if (e.Button == MouseButtons.Left && (c.View?.WasPressed == true || Local(c, e) is var at && c.ContentBounds.Contains(at.X, at.Y))) OnCellContentDoubleClick(At(c));
        }
        private DataGridViewCell? _over;
        protected override void OnMouseMove(MouseEventArgs e)
        {
            base.OnMouseMove(e);
            Hover(Under(e.X, e.Y));
            if (_over is { } c) OnCellMouseMove(Local(c, e));
        }
        protected override void OnMouseLeave(EventArgs e) { Hover(null); base.OnMouseLeave(e); }
        private void Hover(DataGridViewCell? c)
        {
            if (_over == c) return;
            if (_over is { } was && was.DataGridView == this) OnCellMouseLeave(At(was));
            _over = c;
            if (c != null) OnCellMouseEnter(At(c));
        }
        protected override void OnLeave(EventArgs e) { if (_editing != null) EndEdit(Why.Parsing | Why.Commit | Why.LeaveControl); base.OnLeave(e); }
        protected override void OnValidating(CancelEventArgs e) { if (_editing != null && !EndEdit(Why.Parsing | Why.Commit | Why.LeaveControl)) e.Cancel = true; base.OnValidating(e); }

        protected virtual void OnColumnHeaderMouseClick(DataGridViewCellMouseEventArgs e)
        {
            if (e.Button == MouseButtons.Left && Columns[e.ColumnIndex] is { SortMode: DataGridViewColumnSortMode.Automatic } c)
                Sort(c, SortedColumn == c && SortOrder == SortOrder.Ascending ? ListSortDirection.Descending : ListSortDirection.Ascending);
            ColumnHeaderMouseClick?.Invoke(this, e);
        }

        protected override void OnKeyDown(KeyEventArgs e) { base.OnKeyDown(e); if (!e.Handled && ProcessDataGridViewKey(e)) e.Handled = true; }
        protected override void OnKeyPress(KeyPressEventArgs e)
        {
            base.OnKeyPress(e);
            if (e.Handled || _editing != null || _current is not DataGridViewTextBoxCell || EditMode is not (DataGridViewEditMode.EditOnKeystroke or DataGridViewEditMode.EditOnKeystrokeOrF2) || char.IsControl(e.KeyChar)) return;
            if (!BeginEdit(true) || EditingControl is not TextBoxBase t) return;
            // The letter that began it stands there instead of the old text.
            t.Text = e.KeyChar.ToString();
            t.Select(t.TextLength, 0);
            e.Handled = true;
        }
        /// <summary>The keys that the table of WPF does not know, or that mean something else here. Those for moving it knows itself.</summary>
        protected virtual bool ProcessDataGridViewKey(KeyEventArgs e)
        {
            ArgumentNullException.ThrowIfNull(e);
            switch (e.KeyCode)
            {
                case Keys.F2: return ProcessF2Key(e.KeyData);
                case Keys.Escape: return ProcessEscapeKey(e.KeyData);
                case Keys.Delete: return ProcessDeleteKey(e.KeyData);
                case Keys.Enter when _editing != null: return ProcessEnterKey(e.KeyData);
                default: return false;
            }
        }
        protected bool ProcessF2Key(Keys keyData) => _current != null && _editing == null && EditMode is DataGridViewEditMode.EditOnF2 or DataGridViewEditMode.EditOnKeystrokeOrF2 && BeginEdit(false);
        protected bool ProcessEscapeKey(Keys keyData) { if (_editing == null) return false; CancelEdit(); End(); return true; }
        /// <summary>A button is pressed when the key comes up again.</summary>
        protected override void OnKeyUp(KeyEventArgs e)
        {
            base.OnKeyUp(e);
            if (!e.Handled && e.KeyData == Keys.Space && _current is { HasButton: true } c) Press(c);
        }
        protected bool ProcessSpaceKey(Keys keyData) => false;
        protected bool ProcessEnterKey(Keys keyData)
        {
            if (_current is not { } c) return false;
            if (!EndEdit()) return true;
            if (Rows.GetNextRow(c.RowIndex, DataGridViewElementStates.Visible) is var next and >= 0) Go(Rows[next].Cells[c.ColumnIndex], byUser: true);
            return true;
        }
        protected bool ProcessDeleteKey(Keys keyData)
        {
            if (!AllowUserToDeleteRows || ReadOnly || _editing != null || ChosenRows.Of.Count == 0) return false;
            foreach (var r in ChosenRows.Of.OrderByDescending(r => r.Index).ToArray())
            {
                if (r.IsNewRow || r.DataGridView != this) continue;
                var e = new DataGridViewRowCancelEventArgs(r);
                OnUserDeletingRow(e);
                if (e.Cancel) continue;
                Rows.Remove(r);
                OnUserDeletedRow(new(r));
            }
            return true;
        }

        // What cells, rows and columns say to it.

        internal void Raise(DataGridViewCellEventArgs e, bool isContent) { if (isContent) OnCellContentClick(e); else OnCellClick(e); }
        internal void Raise(DataGridViewDataErrorEventArgs e) { OnDataError(false, e); if (e.ThrowException && e.Exception != null) throw e.Exception; }
        internal void Raise(DataGridViewCellFormattingEventArgs e) => OnCellFormatting(e);
        internal void ValueChanged(DataGridViewCell c)
        {
            if (c is DataGridViewHeaderCell) { Stale(); return; }
            Show(c);
            OnCellValueChanged(At(c));
        }
        internal void ErrorChanged(DataGridViewCell c) => OnCellErrorTextChanged(At(c));
        internal void WidthChanged(DataGridViewColumn c) => OnColumnWidthChanged(new(c));
        internal void HeightChanged(DataGridViewRow r) => OnRowHeightChanged(new(r));
        /// <summary>A row or a column is shown or hidden.</summary>
        internal void ShownChanged(DataGridViewBand b)
        {
            Stale();
            if (!b.Visible && _current is { } c && (b == c.OwningRow || b == c.OwningColumn)) Go(null, choose: b is DataGridViewRow);
        }
        protected virtual void OnDataError(bool displayErrorDialogIfNoHandler, DataGridViewDataErrorEventArgs e)
        {
            // A box for each cell that cannot be shown would help nobody.
            if (DataError == null) global::System.Diagnostics.Trace.WriteLine($"A cell of the table \"{Name}\" has a wrong value ({e.RowIndex}, {e.ColumnIndex}): {e.Exception?.Message}");
            DataError?.Invoke(this, e);
        }
        public void UpdateCellValue(int columnIndex, int rowIndex) => Show(this[columnIndex, rowIndex]);
        public void InvalidateCell(DataGridViewCell dataGridViewCell) => Show(dataGridViewCell);
        public void InvalidateCell(int columnIndex, int rowIndex) { if (CellAt(columnIndex, rowIndex) is { } c) Show(c); }
        public void InvalidateColumn(int columnIndex) { foreach (var r in Rows.All) Show(r.Cells[columnIndex]); }
        public void InvalidateRow(int rowIndex) { foreach (DataGridViewCell c in Rows[rowIndex].Cells) Show(c); }

        /// <summary>What is chosen, as text with tabs between the columns.</summary>
        public virtual DataObject? GetClipboardContent()
        {
            var cells = SelectedCells.All.Where(c => c.Visible).ToHashSet();
            if (cells.Count == 0 || ClipboardCopyMode == DataGridViewClipboardCopyMode.Disable) return null;
            var hasHeads = ClipboardCopyMode == DataGridViewClipboardCopyMode.EnableAlwaysIncludeHeaderText;
            var isRows = RowHeadersVisible && ClipboardCopyMode != DataGridViewClipboardCopyMode.EnableWithoutHeaderText && ChosenCells.Of.Count == 0 && ChosenRows.Of.Count > 0;
            var columns = InOrder.Where(c => cells.Any(i => i.OwningColumn == c)).ToList();
            if (columns.Count > 0) columns = InOrder.GetRange(columns[0].DisplayIndex, columns[^1].DisplayIndex - columns[0].DisplayIndex + 1).Where(c => c.Visible).ToList();
            var (from, to) = (cells.Min(c => c.RowIndex), cells.Max(c => c.RowIndex));
            IEnumerable<string> lines = Rows.All.GetRange(from, to - from + 1).Where(r => r.Visible).Select(r =>
                string.Join('\t', [.. isRows ? [r.HeaderCell.Value as string ?? ""] : Array.Empty<string>(), .. columns.Select(c => cells.Contains(r.Cells[c.Index]) ? r.Cells[c.Index].FormattedValue as string ?? "" : "")]));
            if (hasHeads) lines = lines.Prepend(string.Join('\t', [.. isRows ? [""] : Array.Empty<string>(), .. columns.Select(c => c.HeaderText)]));
            var o = new DataObject();
            var text = string.Join("\r\n", lines);
            o.SetData(DataFormats.UnicodeText, text);
            o.SetData(DataFormats.Text, text);
            return o;
        }

        protected override void Dispose(bool disposing) { if (disposing) foreach (var c in _editors.Values) c.Dispose(); base.Dispose(disposing); }
    }
}

namespace System.Windows.Forms
{
    using System.ComponentModel;
    using System.Drawing;
    using System.Windows.Media;
    using Color = System.Drawing.Color;
    using Pen = System.Drawing.Pen;
    using Size = System.Drawing.Size;
    using SolidBrush = System.Drawing.SolidBrush;
    using SystemColors = System.Drawing.SystemColors;
    using W = System.Windows.Controls;

    /// <summary>A cell that is edited in itself, without a control for it.</summary>
    public interface IDataGridViewEditingCell
    {
        object EditingCellFormattedValue { get; set; }
        bool EditingCellValueChanged { get; set; }
        object GetEditingCellFormattedValue(DataGridViewDataErrorContexts context);
        void PrepareEditingCellForEdit(bool selectAll);
    }

    /// <summary>A control in which the value of a cell is edited.</summary>
    public interface IDataGridViewEditingControl
    {
        DataGridView? EditingControlDataGridView { get; set; }
        object EditingControlFormattedValue { get; set; }
        int EditingControlRowIndex { get; set; }
        bool EditingControlValueChanged { get; set; }
        Cursor EditingPanelCursor { get; }
        bool RepositionEditingControlOnValueChange { get; }
        void ApplyCellStyleToEditingControl(DataGridViewCellStyle dataGridViewCellStyle);
        bool EditingControlWantsInputKey(Keys keyData, bool dataGridViewWantsInputKey);
        object GetEditingControlFormattedValue(DataGridViewDataErrorContexts context);
        void PrepareEditingControlForEdit(bool selectAll);
    }

    public abstract class DataGridViewCell : DataGridViewElement, ICloneable, IDisposable
    {
        private DataGridViewCellStyle? _style;
        private object? _value;
        /// <summary>It is read only, whatever is said of its row and its column.</summary>
        internal bool IsLocked { get; set => Set(ref field, value); }
        protected DataGridViewCell() { }

        /// <summary>Where it is seen, as long as it is.</summary>
        internal CellView? View;
        internal void Again() => DataGridView?.Show(this);
        private protected void Set<T>(ref T field, T value) { if (EqualityComparer<T>.Default.Equals(field, value)) return; field = value; Again(); }

        // Where it stands.

        public DataGridViewRow? OwningRow { get; internal set; }
        public DataGridViewColumn? OwningColumn { get; internal set; }
        public int RowIndex => DataGridView == null ? -1 : OwningRow?.Index ?? -1;
        public int ColumnIndex => DataGridView == null ? -1 : OwningColumn?.Index ?? -1;
        public Size Size => GetSize(RowIndex);
        protected virtual Size GetSize(int rowIndex) => new(OwningColumn?.Width ?? DataGridView?.RowHeadersWidth ?? -1, OwningRow?.Height ?? DataGridView?.ColumnHeadersHeight ?? -1);
        public Size PreferredSize { get { if (DataGridView == null) return new(-1, -1); var s = InheritedStyle; return TextRenderer.MeasureText(Shown(ref s) as string, s.Font) + new Size(6, 4); } }

        // How it is.

        public object? Tag { get; set; }
        public string ToolTipText { get; set => Set(ref field, value ?? ""); } = "";
        public string ErrorText { get; set { value ??= ""; if (field == value) return; Set(ref field, value); DataGridView?.ErrorChanged(this); } } = "";
        public virtual ContextMenuStrip? ContextMenuStrip { get; set; }
        public bool HasStyle => _style != null;
        public DataGridViewCellStyle Style
        {
            get { if (_style == null) (_style = new()).Changed += Again; return _style; }
            set { _style?.Changed -= Again; _style = value; value?.Changed += Again; Again(); }
        }
        public DataGridViewCellStyle InheritedStyle => DataGridView?.StyleOf(this) ?? new(Style);
        public virtual bool ReadOnly
        {
            get => IsLocked || DataGridView?.ReadOnly == true || OwningRow?.IsReadOnly == true || OwningColumn?.IsReadOnly == true;
            set { if (!value && DataGridView != null) { OwningRow?.Open(this); OwningColumn?.Open(this); } IsLocked = value; }
        }
        public virtual bool Selected { get => DataGridView?.IsChosen(this) == true; set => DataGridView?.Choose(this, value); }
        public virtual bool Visible => OwningRow?.Visible != false && OwningColumn?.Visible != false;
        public virtual bool Frozen => OwningRow?.Frozen == true || OwningColumn?.Frozen == true;
        public virtual bool Resizable => OwningRow?.Resizable != DataGridViewTriState.False || OwningColumn?.Resizable != DataGridViewTriState.False;
        public virtual bool Displayed => View != null && DataGridView?.WhereIs(this).IsEmpty == false;
        public override DataGridViewElementStates State => States(Visible, ReadOnly, Selected, Frozen, Resizable, Displayed);
        public DataGridViewElementStates InheritedState => State;
        public Rectangle ContentBounds => GetContentBounds(RowIndex);
        /// <summary>The sign at the head of a row is not what is in it.</summary>
        public Rectangle GetContentBounds(int rowIndex) => DataGridView is { } g && View is { Usual: { } e } && (this is not DataGridViewRowHeaderCell || Value != null) ? g.Within(this, e) : default;
        public bool IsInEditMode => DataGridView is { IsCurrentCellInEditMode: true } g && g.CurrentCell == this;

        // What is in it.

        public object? Value { get => GetValue(RowIndex); set => SetValue(RowIndex, value); }
        protected virtual object? GetValue(int rowIndex) => _value;
        protected virtual bool SetValue(int rowIndex, object? value)
        {
            if (Equals(_value, value)) return true;
            _value = value;
            DataGridView?.ValueChanged(this);
            return true;
        }
        public virtual object? DefaultNewRowValue => null;
        private Type? _type;
        public virtual Type? ValueType { get => _type ?? OwningColumn?.ValueType ?? typeof(object); set => _type = value; }
        public virtual Type? FormattedValueType => typeof(string);
        public virtual Type? EditType => typeof(DataGridViewTextBoxEditingControl);
        public object? FormattedValue { get { var s = InheritedStyle; return Shown(ref s); } }
        public object? EditedFormattedValue => GetEditedFormattedValue(RowIndex, DataGridViewDataErrorContexts.Formatting);
        public object? GetEditedFormattedValue(int rowIndex, DataGridViewDataErrorContexts context) => DataGridView?.EditedValue(this, context) ?? FormattedValue;
        /// <summary>The value as it is shown. The app can change the value and the style for it.</summary>
        internal object? Shown(ref DataGridViewCellStyle style, DataGridViewDataErrorContexts why = DataGridViewDataErrorContexts.Formatting) => GetFormattedValue(Value, RowIndex, ref style, null, null, why);
        protected virtual object? GetFormattedValue(object? value, int rowIndex, ref DataGridViewCellStyle cellStyle, TypeConverter? valueTypeConverter, TypeConverter? formattedValueTypeConverter, DataGridViewDataErrorContexts context)
        {
            if (DataGridView is not { } grid) return null;
            var e = new DataGridViewCellFormattingEventArgs(ColumnIndex, rowIndex, value, FormattedValueType, cellStyle);
            grid.Raise(e);
            cellStyle = e.CellStyle ?? cellStyle;
            return e.FormattingApplied ? e.Value : Format(e.Value, cellStyle, context);
        }
        private protected virtual object? Format(object? value, DataGridViewCellStyle style, DataGridViewDataErrorContexts context) => value switch
        {
            null or DBNull => style.NullValue,
            string s => s,
            IFormattable f => f.ToString(style.Format == "" ? null : style.Format, style.FormatProvider),
            _ => value.ToString(),
        };
        /// <summary>From what the user has written to a value.</summary>
        public virtual object? ParseFormattedValue(object? formattedValue, DataGridViewCellStyle cellStyle, TypeConverter? formattedValueTypeConverter, TypeConverter? valueTypeConverter)
        {
            ArgumentNullException.ThrowIfNull(cellStyle);
            var type = ValueType ?? typeof(object);
            if (formattedValue == null || Equals(formattedValue, cellStyle.NullValue)) return cellStyle.IsDataSourceNullValueDefault && !type.IsValueType ? null : cellStyle.DataSourceNullValue;
            if (type.IsInstanceOfType(formattedValue)) return formattedValue;
            try { return (valueTypeConverter ?? TypeDescriptor.GetConverter(type)).ConvertFrom(null, cellStyle.FormatProvider as CultureInfo ?? CultureInfo.CurrentCulture, formattedValue); }
            catch (Exception e) when (e is not FormatException) { throw new FormatException($"\"{formattedValue}\" is not a value of the type {type.Name}.", e); }
        }

        // How it is edited.

        /// <summary>Gives the control that edits the value what it needs.</summary>
        public virtual void InitializeEditingControl(int rowIndex, object? initialFormattedValue, DataGridViewCellStyle dataGridViewCellStyle) { }
        public virtual void DetachEditingControl() { }
        public virtual bool KeyEntersEditMode(KeyEventArgs e) => false;

        // What is seen of it.

        /// <summary>An element of WPF that shows the value.</summary>
        internal virtual FrameworkElement Look(object? shown, DataGridViewCellStyle style) => TextOf(shown as string ?? "", style);
        private protected static W.TextBlock TextOf(string text, DataGridViewCellStyle style)
        {
            var (x, y, t) = Looks.Of((ContentAlignment)style.Alignment);
            var p = style.Padding.Thick;
            return new()
            {
                Text = text, HorizontalAlignment = x, VerticalAlignment = y, TextAlignment = t, Margin = new(3 + p.Left, p.Top, 3 + p.Right, p.Bottom),
                TextWrapping = style.WrapMode == DataGridViewTriState.True ? TextWrapping.Wrap : TextWrapping.NoWrap, TextTrimming = TextTrimming.CharacterEllipsis,
            };
        }
        /// <summary>A click on its element does more than one on the cell.</summary>
        internal virtual bool HasButton => false;

        internal void PaintOn(DataGridViewCellPaintingEventArgs e, Rectangle clip, DataGridViewPaintParts parts) => Paint(e.Graphics, clip, e.CellBounds, e.RowIndex, e.State, e.Value, e.FormattedValue, e.ErrorText, e.CellStyle, e.AdvancedBorderStyle ?? new(), parts);
        /// <summary>Draws the cell for an app that draws the rest itself.</summary>
        protected virtual void Paint(Graphics graphics, Rectangle clipBounds, Rectangle cellBounds, int rowIndex, DataGridViewElementStates cellState, object? value, object? formattedValue, string? errorText, DataGridViewCellStyle cellStyle,
            DataGridViewAdvancedBorderStyle advancedBorderStyle, DataGridViewPaintParts paintParts)
        {
            bool Has(DataGridViewPaintParts p) => (paintParts & p) != 0;
            var isLit = (cellState & DataGridViewElementStates.Selected) != 0 && Has(DataGridViewPaintParts.SelectionBackground);
            var was = graphics.Save();
            try
            {
                graphics.IntersectClip(clipBounds);
                if (Has(DataGridViewPaintParts.Background)) { using var b = new SolidBrush(isLit ? cellStyle.SelectionBackColor : cellStyle.BackColor); graphics.FillRectangle(b, cellBounds); }
                if (Has(DataGridViewPaintParts.Border)) PaintBorder(graphics, clipBounds, cellBounds, cellStyle, advancedBorderStyle);
                var p = cellStyle.Padding;
                var inside = new Rectangle(cellBounds.X + p.Left, cellBounds.Y + p.Top, Math.Max(0, cellBounds.Width - 1 - p.Horizontal), Math.Max(0, cellBounds.Height - 1 - p.Vertical));
                if (Has(DataGridViewPaintParts.ContentForeground)) Draw(graphics, inside, formattedValue, cellStyle, isLit ? cellStyle.SelectionForeColor : cellStyle.ForeColor);
                if (Has(DataGridViewPaintParts.ErrorIcon) && !string.IsNullOrEmpty(errorText)) TextRenderer.DrawText(graphics, "!", cellStyle.Font, inside, Color.Firebrick, TextFormatFlags.Right | TextFormatFlags.VerticalCenter);
            }
            finally { graphics.Restore(was); }
        }
        protected virtual void PaintBorder(Graphics graphics, Rectangle clipBounds, Rectangle bounds, DataGridViewCellStyle cellStyle, DataGridViewAdvancedBorderStyle advancedBorderStyle)
        {
            using var pen = new Pen(DataGridView?.GridColor ?? SystemColors.ControlDark);
            if (advancedBorderStyle.Right != DataGridViewAdvancedCellBorderStyle.None) graphics.DrawLine(pen, bounds.Right - 1, bounds.Top, bounds.Right - 1, bounds.Bottom - 1);
            if (advancedBorderStyle.Bottom != DataGridViewAdvancedCellBorderStyle.None) graphics.DrawLine(pen, bounds.Left, bounds.Bottom - 1, bounds.Right - 1, bounds.Bottom - 1);
        }
        private protected virtual void Draw(Graphics g, Rectangle at, object? shown, DataGridViewCellStyle style, Color fore) => TextRenderer.DrawText(g, shown as string, style.Font, at, fore, Flags(style));
        private protected static TextFormatFlags Flags(DataGridViewCellStyle style)
        {
            var a = (int)style.Alignment;
            return ((a & 0x222) != 0 ? TextFormatFlags.HorizontalCenter : (a & 0x444) != 0 ? TextFormatFlags.Right : 0) | (a >= 0x100 ? TextFormatFlags.Bottom : a is > 0 and < 0x10 ? TextFormatFlags.Top : TextFormatFlags.VerticalCenter)
                | (style.WrapMode == DataGridViewTriState.True ? TextFormatFlags.WordBreak : TextFormatFlags.EndEllipsis) | TextFormatFlags.NoPrefix;
        }

        /// <summary>Another cell like this one. The value does not go with it.</summary>
        public virtual object Clone()
        {
            var c = (DataGridViewCell)Activator.CreateInstance(GetType())!;
            if (HasStyle) c.Style = Style.Clone();
            (c.IsLocked, c._type, c.Tag, c.ToolTipText, c.ErrorText, c.ContextMenuStrip) = (IsLocked, _type, Tag, ToolTipText, ErrorText, ContextMenuStrip);
            return c;
        }
        public void Dispose() { Dispose(true); GC.SuppressFinalize(this); }
        protected virtual void Dispose(bool disposing) { }
        public override string ToString() => $"{GetType().Name} {{ ColumnIndex={ColumnIndex}, RowIndex={RowIndex} }}";
    }

    public class DataGridViewTextBoxCell : DataGridViewCell
    {
        public virtual int MaxInputLength { get; set { ArgumentOutOfRangeException.ThrowIfNegative(value); field = value; } } = 32767;
        public override bool KeyEntersEditMode(KeyEventArgs e) => e.KeyCode is >= Keys.D0 and <= Keys.Z or >= Keys.NumPad0 and <= Keys.Divide or >= Keys.OemSemicolon and <= Keys.OemBackslash or Keys.Space && e.Modifiers is Keys.None or Keys.Shift;
        public override void InitializeEditingControl(int rowIndex, object? initialFormattedValue, DataGridViewCellStyle dataGridViewCellStyle)
        {
            base.InitializeEditingControl(rowIndex, initialFormattedValue, dataGridViewCellStyle);
            if (DataGridView?.EditingControl is not TextBox t) return;
            (t.Multiline, t.MaxLength, t.Text) = (dataGridViewCellStyle.WrapMode == DataGridViewTriState.True, MaxInputLength, initialFormattedValue as string ?? "");
        }
        public override object Clone() { var c = (DataGridViewTextBoxCell)base.Clone(); c.MaxInputLength = MaxInputLength; return c; }
    }

    public class DataGridViewButtonCell : DataGridViewCell
    {
        public FlatStyle FlatStyle { get; set => Set(ref field, value); } = FlatStyle.Standard;
        /// <summary>All buttons of the column say the same.</summary>
        public bool UseColumnTextForButtonValue { get; set => Set(ref field, value); }
        protected override object? GetValue(int rowIndex) => UseColumnTextForButtonValue && OwningRow?.IsNewRow == false && OwningColumn is DataGridViewButtonColumn c ? c.Text : base.GetValue(rowIndex);
        public override Type? EditType => null;
        internal override bool HasButton => true;
        internal override FrameworkElement Look(object? shown, DataGridViewCellStyle style)
        {
            var b = new W.Button { Content = Looks.Access(shown as string ?? "", false), Focusable = false, Padding = new(2, 0, 2, 0), Margin = new(1), MinHeight = 0, MinWidth = 0 };
            if (FlatStyle == FlatStyle.Flat) b.BorderThickness = new(1);
            if (!style.BackColor.IsEmpty) b.Background = Looks.Of(style.BackColor);
            if (!style.ForeColor.IsEmpty) b.Foreground = Looks.Of(style.ForeColor);
            b.Click += (_, _) => DataGridView?.Pressed(this);
            return b;
        }
        private protected override void Draw(Graphics g, Rectangle at, object? shown, DataGridViewCellStyle style, Color fore)
        {
            at.Inflate(-1, -1);
            if (at is not { Width: > 0, Height: > 0 }) return;
            using (var b = new SolidBrush(Color.FromArgb(24, fore))) g.FillRectangle(b, at);
            ControlPaint.DrawBorder(g, at, Color.FromArgb(128, fore), ButtonBorderStyle.Solid);
            TextRenderer.DrawText(g, shown as string, style.Font, at, fore, TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);
        }
        public override object Clone() { var c = (DataGridViewButtonCell)base.Clone(); (c.FlatStyle, c.UseColumnTextForButtonValue) = (FlatStyle, UseColumnTextForButtonValue); return c; }
    }

    public class DataGridViewLinkCell : DataGridViewCell
    {
        public LinkBehavior LinkBehavior { get; set => Set(ref field, value); }
        public Color LinkColor { get; set => Set(ref field, value); }
        public Color ActiveLinkColor { get; set => Set(ref field, value); }
        public Color VisitedLinkColor { get; set => Set(ref field, value); }
        public bool TrackVisitedState { get; set; } = true;
        public bool LinkVisited { get; set => Set(ref field, value); }
        public bool UseColumnTextForLinkValue { get; set => Set(ref field, value); }
        protected override object? GetValue(int rowIndex) => UseColumnTextForLinkValue && OwningRow?.IsNewRow == false && OwningColumn is DataGridViewLinkColumn c ? c.Text : base.GetValue(rowIndex);
        public override Type? EditType => null;
        internal override bool HasButton => true;
        internal override FrameworkElement Look(object? shown, DataGridViewCellStyle style)
        {
            var t = TextOf("", style);
            var link = new System.Windows.Documents.Hyperlink(new System.Windows.Documents.Run(shown as string ?? "")) { Focusable = false };
            if (!LinkColor.IsEmpty) link.Foreground = Looks.Of(LinkColor);
            if (LinkBehavior == LinkBehavior.NeverUnderline) link.TextDecorations = null;
            link.Click += (_, _) => { if (TrackVisitedState) LinkVisited = true; DataGridView?.Pressed(this); };
            t.Inlines.Add(link);
            return t;
        }
        public override object Clone()
        {
            var c = (DataGridViewLinkCell)base.Clone();
            (c.LinkBehavior, c.LinkColor, c.ActiveLinkColor, c.VisitedLinkColor, c.TrackVisitedState, c.UseColumnTextForLinkValue) = (LinkBehavior, LinkColor, ActiveLinkColor, VisitedLinkColor, TrackVisitedState, UseColumnTextForLinkValue);
            return c;
        }
    }

    public class DataGridViewImageCell : DataGridViewCell
    {
        public DataGridViewImageCell() : this(false) { }
        public DataGridViewImageCell(bool valueIsIcon) => ValueIsIcon = valueIsIcon;
        public bool ValueIsIcon { get; set; }
        public string Description { get; set => Set(ref field, value ?? ""); } = "";
        public DataGridViewImageCellLayout ImageLayout { get; set => Set(ref field, value); }
        protected override object? GetValue(int rowIndex) => base.GetValue(rowIndex) ?? (OwningColumn is DataGridViewImageColumn c ? (object?)c.Image ?? c.Icon : null);
        public override Type? EditType => null;
        public override Type? ValueType { get => ValueIsIcon ? typeof(Icon) : typeof(Image); set { } }
        public override Type? FormattedValueType => ValueType;
        private protected override object? Format(object? value, DataGridViewCellStyle style, DataGridViewDataErrorContexts context) => value is DBNull ? null : value;
        private static Image? Of(object? shown) => shown as Image ?? (shown as Icon)?.ToBitmap();
        internal override FrameworkElement Look(object? shown, DataGridViewCellStyle style)
        {
            var (x, y, _) = Looks.Of((ContentAlignment)(style.Alignment is DataGridViewContentAlignment.NotSet or DataGridViewContentAlignment.MiddleLeft ? DataGridViewContentAlignment.MiddleCenter : style.Alignment));
            var i = new W.Image { Source = Looks.Of(Of(shown)), HorizontalAlignment = x, VerticalAlignment = y, Margin = style.Padding.Thick };
            i.Stretch = ImageLayout switch { DataGridViewImageCellLayout.Stretch => Stretch.Fill, DataGridViewImageCellLayout.Zoom => Stretch.Uniform, _ => Stretch.None };
            System.Windows.Automation.AutomationProperties.SetName(i, Description);
            return i;
        }
        private protected override void Draw(Graphics g, Rectangle at, object? shown, DataGridViewCellStyle style, Color fore) { if (Of(shown) is { } i) g.DrawImage(i, at.X + (at.Width - i.Width) / 2, at.Y + (at.Height - i.Height) / 2, i.Width, i.Height); }
        public override object Clone() { var c = (DataGridViewImageCell)base.Clone(); (c.ValueIsIcon, c.Description, c.ImageLayout) = (ValueIsIcon, Description, ImageLayout); return c; }
    }

    public class DataGridViewCheckBoxCell : DataGridViewCell, IDataGridViewEditingCell
    {
        private CheckState? _edited;
        public DataGridViewCheckBoxCell() : this(false) { }
        public DataGridViewCheckBoxCell(bool threeState) => ThreeState = threeState;
        public bool ThreeState { get; set => Set(ref field, value); }
        public object? TrueValue { get; set => Set(ref field, value); }
        public object? FalseValue { get; set => Set(ref field, value); }
        public object? IndeterminateValue { get; set => Set(ref field, value); }
        public FlatStyle FlatStyle { get; set; } = FlatStyle.Standard;
        public override Type? EditType => null;
        public override Type? FormattedValueType => ThreeState ? typeof(CheckState) : typeof(bool);
        public override Type? ValueType { get => base.ValueType is { } t && t != typeof(object) ? t : FormattedValueType; set => base.ValueType = value; }

        private object Of(CheckState s) => ThreeState ? s : s == CheckState.Checked;
        /// <summary>Nothing, if the value says neither yes nor no.</summary>
        private CheckState? StateOf(object? value)
        {
            if (value is null or DBNull) return ThreeState ? CheckState.Indeterminate : CheckState.Unchecked;
            if (TrueValue != null && Equals(value, TrueValue)) return CheckState.Checked;
            if (FalseValue != null && Equals(value, FalseValue)) return CheckState.Unchecked;
            if (IndeterminateValue != null && Equals(value, IndeterminateValue)) return CheckState.Indeterminate;
            static CheckState Is(bool yes) => yes ? CheckState.Checked : CheckState.Unchecked;
            return value switch { CheckState s => s, bool b => Is(b), string t => bool.TryParse(t, out var b) ? Is(b) : null, char or DateTime => null, IConvertible c => Is(c.ToDouble(CultureInfo.InvariantCulture) != 0), _ => null };
        }
        private protected override object? Format(object? value, DataGridViewCellStyle style, DataGridViewDataErrorContexts context)
        {
            if (StateOf(value) is { } s) return Of(s);
            DataGridView?.Raise(new DataGridViewDataErrorEventArgs(new FormatException($"{value} is not a valid value for Boolean."), ColumnIndex, RowIndex, context));
            return value;
        }
        public override object? ParseFormattedValue(object? formattedValue, DataGridViewCellStyle cellStyle, TypeConverter? formattedValueTypeConverter, TypeConverter? valueTypeConverter)
        {
            var s = StateOf(formattedValue) ?? throw new FormatException($"{formattedValue} is not a valid value for Boolean.");
            if ((s switch { CheckState.Checked => TrueValue, CheckState.Unchecked => FalseValue, _ => IndeterminateValue }) is { } own) return own;
            return ValueType is { } t && t != typeof(bool) && t != typeof(CheckState) && typeof(IConvertible).IsAssignableFrom(t) ? Convert.ChangeType(s == CheckState.Checked, t, CultureInfo.InvariantCulture) : ValueType == typeof(CheckState) ? s : s == CheckState.Checked;
        }

        public virtual object EditingCellFormattedValue { get => GetEditingCellFormattedValue(DataGridViewDataErrorContexts.Formatting); set { _edited = StateOf(value); Again(); } }
        public virtual bool EditingCellValueChanged { get; set; }
        private CheckState Now => _edited ?? StateOf(Value) ?? CheckState.Unchecked;
        public virtual object GetEditingCellFormattedValue(DataGridViewDataErrorContexts context) => Of(Now);
        public virtual void PrepareEditingCellForEdit(bool selectAll) { }
        public override void DetachEditingControl() { base.DetachEditingControl(); (_edited, EditingCellValueChanged) = (null, false); }
        /// <summary>The user has clicked at it.</summary>
        internal void Toggle()
        {
            _edited = !ThreeState ? Now == CheckState.Checked ? CheckState.Unchecked : CheckState.Checked : Now switch { CheckState.Unchecked => CheckState.Checked, CheckState.Checked => CheckState.Indeterminate, _ => CheckState.Unchecked };
            EditingCellValueChanged = true;
            DataGridView?.NotifyCurrentCellDirty(true);
            Again();
        }
        internal override bool HasButton => true;
        internal override FrameworkElement Look(object? shown, DataGridViewCellStyle style)
        {
            var state = StateOf(shown) ?? CheckState.Unchecked;
            var c = new W.CheckBox { IsThreeState = ThreeState, IsChecked = state == CheckState.Indeterminate ? null : state == CheckState.Checked, Focusable = false, IsHitTestVisible = !ReadOnly, HorizontalAlignment = System.Windows.HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center, MinHeight = 0, MinWidth = 0 };
            System.Windows.Automation.AutomationProperties.SetName(c, OwningColumn?.HeaderText ?? "");
            // It shows what the table has made of the click, not what it would do itself.
            c.Click += (_, _) => { Again(); DataGridView?.Pressed(this); };
            return c;
        }
        private protected override void Draw(Graphics g, Rectangle at, object? shown, DataGridViewCellStyle style, Color fore)
        {
            var box = new Rectangle(at.X + (at.Width - 12) / 2, at.Y + (at.Height - 12) / 2, 12, 12);
            ControlPaint.DrawBorder(g, box, fore, ButtonBorderStyle.Solid);
            using var pen = new Pen(fore, 2);
            if (StateOf(shown) == CheckState.Checked) g.DrawLines(pen, [new(box.X + 2, box.Y + 6), new(box.X + 5, box.Y + 9), new(box.X + 10, box.Y + 3)]);
        }
        public override object Clone()
        {
            var c = (DataGridViewCheckBoxCell)base.Clone();
            (c.ThreeState, c.TrueValue, c.FalseValue, c.IndeterminateValue, c.FlatStyle) = (ThreeState, TrueValue, FalseValue, IndeterminateValue, FlatStyle);
            return c;
        }
    }

    public class DataGridViewComboBoxCell : DataGridViewCell
    {
        public DataGridViewComboBoxCell() { Items = new(this); Items.Text = TextOf; Items.Changed = () => { if (DataGridView == null) (OwningColumn as DataGridViewComboBoxColumn)?.ItemsChanged(); Again(); }; }
        public virtual ObjectCollection Items { get; }
        public virtual object? DataSource
        {
            get;
            set { field = value; if (((value as IListSource)?.GetList() ?? value as System.Collections.IEnumerable) is { } all) Items.Take(all.Cast<object>()); }
        }
        public virtual string DisplayMember { get; set => Set(ref field, value ?? ""); } = "";
        public virtual string ValueMember { get; set => Set(ref field, value ?? ""); } = "";
        public virtual bool Sorted { get => Items.IsSorted; set { Items.IsSorted = value; Items.Changed(); } }
        public DataGridViewComboBoxDisplayStyle DisplayStyle { get; set => Set(ref field, value); } = DataGridViewComboBoxDisplayStyle.DropDownButton;
        public bool DisplayStyleForCurrentCellOnly { get; set; }
        public FlatStyle FlatStyle { get; set; } = FlatStyle.Standard;
        public virtual bool AutoComplete { get; set; } = true;
        public virtual int DropDownWidth { get; set; } = 1;
        public virtual int MaxDropDownItems { get; set; } = 8;
        public override Type? EditType => typeof(DataGridViewComboBoxEditingControl);
        internal void TakeItems(DataGridViewComboBoxCell of) => Items.Take(of.Items.Cast<object>());

        private string TextOf(object item) => ListControl.Member(item, DisplayMember != "" ? DisplayMember : ValueMember)?.ToString() ?? "";
        private object? ValueOf(object item) => ListControl.Member(item, ValueMember != "" ? ValueMember : DisplayMember);
        private protected override object? Format(object? value, DataGridViewCellStyle style, DataGridViewDataErrorContexts context)
        {
            if (value is null or DBNull) return style.NullValue;
            foreach (var i in Items) if (Equals(ValueOf(i), value) || i is string s && value is string v && s == v) return TextOf(i);
            DataGridView?.Raise(new DataGridViewDataErrorEventArgs(new ArgumentException("DataGridViewComboBoxCell value is not valid."), ColumnIndex, RowIndex, context));
            return base.Format(value, style, context);
        }
        public override object? ParseFormattedValue(object? formattedValue, DataGridViewCellStyle cellStyle, TypeConverter? formattedValueTypeConverter, TypeConverter? valueTypeConverter)
        {
            ArgumentNullException.ThrowIfNull(cellStyle);
            if (formattedValue is null or "" && Items.Cast<object>().All(i => TextOf(i) != "")) return cellStyle.IsDataSourceNullValueDefault ? null : cellStyle.DataSourceNullValue;
            foreach (var i in Items) if (TextOf(i) == formattedValue as string) return ValueOf(i);
            throw new ArgumentException("DataGridViewComboBoxCell value is not valid.");
        }
        public override bool KeyEntersEditMode(KeyEventArgs e) => e.KeyCode is Keys.F4 or >= Keys.D0 and <= Keys.Z or >= Keys.NumPad0 and <= Keys.NumPad9 && e.Modifiers is Keys.None or Keys.Shift;
        public override void InitializeEditingControl(int rowIndex, object? initialFormattedValue, DataGridViewCellStyle dataGridViewCellStyle)
        {
            base.InitializeEditingControl(rowIndex, initialFormattedValue, dataGridViewCellStyle);
            if (DataGridView?.EditingControl is not ComboBox b) return;
            (b.DropDownStyle, b.MaxDropDownItems, b.SelectedIndex) = (ComboBoxStyle.DropDownList, MaxDropDownItems, -1);
            b.Items.Clear();
            (b.DisplayMember, b.ValueMember) = (DisplayMember, ValueMember);
            b.Items.Take(Items.Cast<object>());
            b.SelectedIndex = Items.Cast<object>().ToList().FindIndex(i => TextOf(i) == initialFormattedValue as string);
        }
        internal override FrameworkElement Look(object? shown, DataGridViewCellStyle style)
        {
            var text = TextOf(shown as string ?? "", style);
            if (DisplayStyle == DataGridViewComboBoxDisplayStyle.Nothing) return text;
            var arrow = new W.TextBlock { Text = "▾", VerticalAlignment = VerticalAlignment.Center, Margin = new(2, 0, 4, 0), Opacity = ReadOnly ? 0.4 : 1 };
            W.DockPanel.SetDock(arrow, W.Dock.Right);
            // It is open to clicks everywhere.
            return new W.DockPanel { Background = System.Windows.Media.Brushes.Transparent, Children = { arrow, text } };
        }
        private protected override void Draw(Graphics g, Rectangle at, object? shown, DataGridViewCellStyle style, Color fore)
        {
            if (DisplayStyle != DataGridViewComboBoxDisplayStyle.Nothing) TextRenderer.DrawText(g, "▾", style.Font, at, fore, TextFormatFlags.Right | TextFormatFlags.VerticalCenter);
            base.Draw(g, new(at.X, at.Y, Math.Max(0, at.Width - 14), at.Height), shown, style, fore);
        }
        public override object Clone()
        {
            var c = (DataGridViewComboBoxCell)base.Clone();
            (c.DisplayMember, c.ValueMember, c.DisplayStyle, c.DisplayStyleForCurrentCellOnly, c.FlatStyle, c.AutoComplete, c.DropDownWidth, c.MaxDropDownItems, c.Items.IsSorted) =
                (DisplayMember, ValueMember, DisplayStyle, DisplayStyleForCurrentCellOnly, FlatStyle, AutoComplete, DropDownWidth, MaxDropDownItems, Items.IsSorted);
            if (DataSource != null) c.DataSource = DataSource; else c.TakeItems(this);
            return c;
        }

        public class ObjectCollection(DataGridViewComboBoxCell owner) : ListControl.ItemList
        {
            private readonly DataGridViewComboBoxCell _owner = owner;
            public void AddRange(ObjectCollection value) { ArgumentNullException.ThrowIfNull(value); AddRange([.. value.Cast<object>()]); }
            public override string ToString() => $"{_owner}: {Count}";
        }
    }

    // What stands at the edges.

    public class DataGridViewHeaderCell : DataGridViewCell
    {
        public override Type? EditType => null;
        public override bool ReadOnly { get => true; set => throw new InvalidOperationException("A head is always read only."); }
        public override bool Selected { get => false; set => throw new InvalidOperationException("A head cannot be selected."); }
        public override bool Visible => DataGridView is not { } g || (RowIndex < 0 || g.RowHeadersVisible) && (ColumnIndex < 0 || g.ColumnHeadersVisible);
        public override DataGridViewElementStates State => States(Visible, false, false, Frozen, false, false);
    }
    public class DataGridViewColumnHeaderCell : DataGridViewHeaderCell
    {
        public SortOrder SortGlyphDirection { get; set { if (field == value) return; field = value; DataGridView?.Stale(); } }
        /// <summary>Without a text of its own it says the name of the column.</summary>
        protected override object? GetValue(int rowIndex) => base.GetValue(rowIndex) ?? (OwningColumn?.Name is { Length: > 0 } n ? n : null);
        public override object Clone() { var c = (DataGridViewColumnHeaderCell)base.Clone(); c.SortGlyphDirection = SortGlyphDirection; return c; }
    }
    public class DataGridViewTopLeftHeaderCell : DataGridViewColumnHeaderCell;
    public class DataGridViewRowHeaderCell : DataGridViewHeaderCell
    {
        /// <summary>It tells the row that the user stands in, and the empty one.</summary>
        internal override FrameworkElement Look(object? shown, DataGridViewCellStyle style)
        {
            var sign = OwningRow?.IsNewRow == true ? "*" : DataGridView?.CurrentRow == OwningRow ? "▸" : "";
            var t = TextOf(shown is string { Length: > 0 } s ? sign == "" ? s : $"{sign} {s}" : sign, style);
            if (OwningRow?.ErrorText is { Length: > 0 } wrong) (t.Text, t.ToolTip) = ($"{t.Text} !", wrong);
            return t;
        }
    }

    // The controls in which a value is edited.

    public class DataGridViewTextBoxEditingControl : TextBox, IDataGridViewEditingControl
    {
        public DataGridViewTextBoxEditingControl() => (TabStop, BorderStyle) = (false, BorderStyle.None);
        public virtual DataGridView? EditingControlDataGridView { get; set; }
        public virtual object EditingControlFormattedValue { get => GetEditingControlFormattedValue(DataGridViewDataErrorContexts.Formatting); set => Text = value as string ?? ""; }
        public virtual int EditingControlRowIndex { get; set; }
        public virtual bool EditingControlValueChanged { get; set; }
        public virtual Cursor EditingPanelCursor => Cursors.Default;
        public virtual bool RepositionEditingControlOnValueChange => false;
        public virtual void ApplyCellStyleToEditingControl(DataGridViewCellStyle dataGridViewCellStyle)
        {
            DataGridView.Dress(this, dataGridViewCellStyle);
            TextAlign = ((int)dataGridViewCellStyle.Alignment & 0x444) != 0 ? HorizontalAlignment.Right : ((int)dataGridViewCellStyle.Alignment & 0x222) != 0 ? HorizontalAlignment.Center : HorizontalAlignment.Left;
        }
        /// <summary>At the ends of the text the arrows lead out of it.</summary>
        public virtual bool EditingControlWantsInputKey(Keys keyData, bool dataGridViewWantsInputKey) => (keyData & Keys.KeyCode) switch
        {
            Keys.Left => SelectionLength > 0 || SelectionStart > 0,
            Keys.Right => SelectionLength > 0 || SelectionStart < TextLength,
            Keys.Home or Keys.End => SelectionLength < TextLength,
            Keys.Delete => true,
            Keys.Up or Keys.Down or Keys.Prior or Keys.Next => Multiline,
            Keys.Enter => Multiline && AcceptsReturn,
            _ => !dataGridViewWantsInputKey,
        };
        public virtual object GetEditingControlFormattedValue(DataGridViewDataErrorContexts context) => Text;
        public virtual void PrepareEditingControlForEdit(bool selectAll) { if (selectAll) SelectAll(); else Select(TextLength, 0); }
        protected override void OnTextChanged(EventArgs e) { base.OnTextChanged(e); EditingControlValueChanged = true; EditingControlDataGridView?.NotifyCurrentCellDirty(true); }
        internal override void Put() { base.Put(); if (Box is { } b) (b.MinHeight, b.MinWidth, b.Padding) = (0, 0, new(1, 0, 1, 0)); }
    }

    public class DataGridViewComboBoxEditingControl : ComboBox, IDataGridViewEditingControl
    {
        public DataGridViewComboBoxEditingControl() => TabStop = false;
        public virtual DataGridView? EditingControlDataGridView { get; set; }
        public virtual object EditingControlFormattedValue { get => GetEditingControlFormattedValue(DataGridViewDataErrorContexts.Formatting); set { Text = value as string ?? ""; if (value as string != Text) SelectedIndex = -1; } }
        public virtual int EditingControlRowIndex { get; set; }
        public virtual bool EditingControlValueChanged { get; set; }
        public virtual Cursor EditingPanelCursor => Cursors.Default;
        public virtual bool RepositionEditingControlOnValueChange => false;
        public virtual void ApplyCellStyleToEditingControl(DataGridViewCellStyle dataGridViewCellStyle) => DataGridView.Dress(this, dataGridViewCellStyle);
        public virtual bool EditingControlWantsInputKey(Keys keyData, bool dataGridViewWantsInputKey) => (keyData & Keys.KeyCode) is Keys.Down or Keys.Up || DroppedDown && (keyData & Keys.KeyCode) is Keys.Escape or Keys.Enter || !dataGridViewWantsInputKey;
        public virtual object GetEditingControlFormattedValue(DataGridViewDataErrorContexts context) => Text;
        public virtual void PrepareEditingControlForEdit(bool selectAll) { if (selectAll) SelectAll(); }
        protected override void OnSelectedIndexChanged(EventArgs e) { base.OnSelectedIndexChanged(e); if (SelectedIndex < 0) return; EditingControlValueChanged = true; EditingControlDataGridView?.NotifyCurrentCellDirty(true); }
        internal override void Put() { base.Put(); if (HasFace && Face.Inner is W.ComboBox b) (b.MinHeight, b.MinWidth, b.Padding) = (0, 0, new(2, 0, 2, 0)); }
    }
}

namespace System.Windows.Forms
{
    using System.ComponentModel;

    // What a table tells the app. The names are all there, but not everything happens here: nothing is bound to a source of data, and no row is shared.

    public partial class DataGridView
    {
        public event DataGridViewAutoSizeColumnModeEventHandler? AutoSizeColumnModeChanged;
        public event DataGridViewAutoSizeColumnsModeEventHandler? AutoSizeColumnsModeChanged;
        public event DataGridViewAutoSizeModeEventHandler? AutoSizeRowsModeChanged, ColumnHeadersHeightSizeModeChanged, RowHeadersWidthSizeModeChanged;
        public event DataGridViewBindingCompleteEventHandler? DataBindingComplete;
        public event DataGridViewCellCancelEventHandler? CellBeginEdit, RowValidating;
        public event DataGridViewCellContextMenuStripNeededEventHandler? CellContextMenuStripNeeded;
        public event DataGridViewCellErrorTextNeededEventHandler? CellErrorTextNeeded;
        public event DataGridViewCellEventHandler? CellClick, CellContentClick, CellContentDoubleClick, CellContextMenuStripChanged, CellDoubleClick, CellEndEdit, CellEnter, CellErrorTextChanged, CellLeave, CellMouseEnter,
            CellMouseLeave, CellStyleChanged, CellToolTipTextChanged, CellValidated, CellValueChanged, RowEnter, RowLeave, RowValidated;
        public event DataGridViewCellFormattingEventHandler? CellFormatting;
        public event DataGridViewCellMouseEventHandler? CellMouseClick, CellMouseDoubleClick, CellMouseDown, CellMouseMove, CellMouseUp, ColumnHeaderMouseClick, ColumnHeaderMouseDoubleClick, RowHeaderMouseClick,
            RowHeaderMouseDoubleClick;
        public event DataGridViewCellPaintingEventHandler? CellPainting;
        public event DataGridViewCellParsingEventHandler? CellParsing;
        public event DataGridViewCellStateChangedEventHandler? CellStateChanged;
        public event DataGridViewCellStyleContentChangedEventHandler? CellStyleContentChanged;
        public event DataGridViewCellToolTipTextNeededEventHandler? CellToolTipTextNeeded;
        public event DataGridViewCellValidatingEventHandler? CellValidating;
        public event DataGridViewCellValueEventHandler? CellValueNeeded, CellValuePushed;
        public event DataGridViewColumnDividerDoubleClickEventHandler? ColumnDividerDoubleClick;
        public event DataGridViewColumnEventHandler? ColumnAdded, ColumnContextMenuStripChanged, ColumnDataPropertyNameChanged, ColumnDefaultCellStyleChanged, ColumnDisplayIndexChanged, ColumnDividerWidthChanged,
            ColumnHeaderCellChanged, ColumnMinimumWidthChanged, ColumnNameChanged, ColumnRemoved, ColumnSortModeChanged, ColumnToolTipTextChanged, ColumnWidthChanged;
        public event DataGridViewColumnStateChangedEventHandler? ColumnStateChanged;
        public event DataGridViewDataErrorEventHandler? DataError;
        public event DataGridViewEditingControlShowingEventHandler? EditingControlShowing;
        public event DataGridViewRowCancelEventHandler? UserDeletingRow;
        public event DataGridViewRowContextMenuStripNeededEventHandler? RowContextMenuStripNeeded;
        public event DataGridViewRowDividerDoubleClickEventHandler? RowDividerDoubleClick;
        public event DataGridViewRowEventHandler? DefaultValuesNeeded, NewRowNeeded, RowContextMenuStripChanged, RowDefaultCellStyleChanged, RowDividerHeightChanged, RowErrorTextChanged, RowHeaderCellChanged,
            RowHeightChanged, RowMinimumHeightChanged, RowUnshared, UserAddedRow, UserDeletedRow;
        public event DataGridViewRowStateChangedEventHandler? RowStateChanged;
        public event DataGridViewRowsAddedEventHandler? RowsAdded;
        public event DataGridViewRowsRemovedEventHandler? RowsRemoved;
        public event DataGridViewSortCompareEventHandler? SortCompare;
        public event EventHandler? AllowUserToAddRowsChanged, AllowUserToDeleteRowsChanged, AllowUserToOrderColumnsChanged, AllowUserToResizeColumnsChanged, AllowUserToResizeRowsChanged,
            AlternatingRowsDefaultCellStyleChanged, AutoGenerateColumnsChanged, BackgroundColorChanged, BorderStyleChanged, CellBorderStyleChanged, ColumnHeadersBorderStyleChanged, ColumnHeadersDefaultCellStyleChanged,
            ColumnHeadersHeightChanged, DataMemberChanged, DataSourceChanged, DefaultCellStyleChanged, EditModeChanged, GridColorChanged, MultiSelectChanged, ReadOnlyChanged, RowHeadersBorderStyleChanged,
            RowHeadersDefaultCellStyleChanged, RowHeadersWidthChanged, RowsDefaultCellStyleChanged, CurrentCellChanged, CurrentCellDirtyStateChanged, SelectionChanged, Sorted;
        public event QuestionEventHandler? CancelRowEdit, RowDirtyStateNeeded;
        public event ScrollEventHandler? Scroll;

        protected virtual void OnAllowUserToAddRowsChanged(EventArgs e) => AllowUserToAddRowsChanged?.Invoke(this, e);
        protected virtual void OnAllowUserToDeleteRowsChanged(EventArgs e) => AllowUserToDeleteRowsChanged?.Invoke(this, e);
        protected virtual void OnAllowUserToOrderColumnsChanged(EventArgs e) => AllowUserToOrderColumnsChanged?.Invoke(this, e);
        protected virtual void OnAllowUserToResizeColumnsChanged(EventArgs e) => AllowUserToResizeColumnsChanged?.Invoke(this, e);
        protected virtual void OnAllowUserToResizeRowsChanged(EventArgs e) => AllowUserToResizeRowsChanged?.Invoke(this, e);
        protected virtual void OnAlternatingRowsDefaultCellStyleChanged(EventArgs e) => AlternatingRowsDefaultCellStyleChanged?.Invoke(this, e);
        protected virtual void OnAutoGenerateColumnsChanged(EventArgs e) => AutoGenerateColumnsChanged?.Invoke(this, e);
        protected virtual void OnAutoSizeColumnModeChanged(DataGridViewAutoSizeColumnModeEventArgs e) => AutoSizeColumnModeChanged?.Invoke(this, e);
        protected virtual void OnAutoSizeColumnsModeChanged(DataGridViewAutoSizeColumnsModeEventArgs e) => AutoSizeColumnsModeChanged?.Invoke(this, e);
        protected virtual void OnAutoSizeRowsModeChanged(DataGridViewAutoSizeModeEventArgs e) => AutoSizeRowsModeChanged?.Invoke(this, e);
        protected virtual void OnBackgroundColorChanged(EventArgs e) => BackgroundColorChanged?.Invoke(this, e);
        protected virtual void OnBorderStyleChanged(EventArgs e) => BorderStyleChanged?.Invoke(this, e);
        protected virtual void OnCancelRowEdit(QuestionEventArgs e) => CancelRowEdit?.Invoke(this, e);
        protected virtual void OnCellBeginEdit(DataGridViewCellCancelEventArgs e) => CellBeginEdit?.Invoke(this, e);
        protected virtual void OnCellBorderStyleChanged(EventArgs e) => CellBorderStyleChanged?.Invoke(this, e);
        protected virtual void OnCellClick(DataGridViewCellEventArgs e) => CellClick?.Invoke(this, e);
        protected virtual void OnCellContextMenuStripChanged(DataGridViewCellEventArgs e) => CellContextMenuStripChanged?.Invoke(this, e);
        protected virtual void OnCellContextMenuStripNeeded(DataGridViewCellContextMenuStripNeededEventArgs e) => CellContextMenuStripNeeded?.Invoke(this, e);
        protected virtual void OnCellDoubleClick(DataGridViewCellEventArgs e) => CellDoubleClick?.Invoke(this, e);
        protected virtual void OnCellEndEdit(DataGridViewCellEventArgs e) => CellEndEdit?.Invoke(this, e);
        protected virtual void OnCellEnter(DataGridViewCellEventArgs e) => CellEnter?.Invoke(this, e);
        protected virtual void OnCellErrorTextChanged(DataGridViewCellEventArgs e) => CellErrorTextChanged?.Invoke(this, e);
        protected virtual void OnCellErrorTextNeeded(DataGridViewCellErrorTextNeededEventArgs e) => CellErrorTextNeeded?.Invoke(this, e);
        protected virtual void OnCellFormatting(DataGridViewCellFormattingEventArgs e) => CellFormatting?.Invoke(this, e);
        protected virtual void OnCellLeave(DataGridViewCellEventArgs e) => CellLeave?.Invoke(this, e);
        protected virtual void OnCellMouseClick(DataGridViewCellMouseEventArgs e) => CellMouseClick?.Invoke(this, e);
        protected virtual void OnCellMouseDoubleClick(DataGridViewCellMouseEventArgs e) => CellMouseDoubleClick?.Invoke(this, e);
        protected virtual void OnCellMouseDown(DataGridViewCellMouseEventArgs e) => CellMouseDown?.Invoke(this, e);
        protected virtual void OnCellMouseEnter(DataGridViewCellEventArgs e) => CellMouseEnter?.Invoke(this, e);
        protected virtual void OnCellMouseLeave(DataGridViewCellEventArgs e) => CellMouseLeave?.Invoke(this, e);
        protected virtual void OnCellMouseMove(DataGridViewCellMouseEventArgs e) => CellMouseMove?.Invoke(this, e);
        protected virtual void OnCellMouseUp(DataGridViewCellMouseEventArgs e) => CellMouseUp?.Invoke(this, e);
        protected virtual void OnCellPainting(DataGridViewCellPaintingEventArgs e) => CellPainting?.Invoke(this, e);
        protected virtual void OnCellParsing(DataGridViewCellParsingEventArgs e) => CellParsing?.Invoke(this, e);
        protected virtual void OnCellStateChanged(DataGridViewCellStateChangedEventArgs e) => CellStateChanged?.Invoke(this, e);
        protected virtual void OnCellStyleChanged(DataGridViewCellEventArgs e) => CellStyleChanged?.Invoke(this, e);
        protected virtual void OnCellStyleContentChanged(DataGridViewCellStyleContentChangedEventArgs e) => CellStyleContentChanged?.Invoke(this, e);
        protected virtual void OnCellToolTipTextChanged(DataGridViewCellEventArgs e) => CellToolTipTextChanged?.Invoke(this, e);
        protected virtual void OnCellToolTipTextNeeded(DataGridViewCellToolTipTextNeededEventArgs e) => CellToolTipTextNeeded?.Invoke(this, e);
        protected virtual void OnCellValidated(DataGridViewCellEventArgs e) => CellValidated?.Invoke(this, e);
        protected virtual void OnCellValidating(DataGridViewCellValidatingEventArgs e) => CellValidating?.Invoke(this, e);
        protected virtual void OnCellValueChanged(DataGridViewCellEventArgs e) => CellValueChanged?.Invoke(this, e);
        protected virtual void OnCellValueNeeded(DataGridViewCellValueEventArgs e) => CellValueNeeded?.Invoke(this, e);
        protected virtual void OnCellValuePushed(DataGridViewCellValueEventArgs e) => CellValuePushed?.Invoke(this, e);
        protected virtual void OnColumnAdded(DataGridViewColumnEventArgs e) => ColumnAdded?.Invoke(this, e);
        protected virtual void OnColumnContextMenuStripChanged(DataGridViewColumnEventArgs e) => ColumnContextMenuStripChanged?.Invoke(this, e);
        protected virtual void OnColumnDataPropertyNameChanged(DataGridViewColumnEventArgs e) => ColumnDataPropertyNameChanged?.Invoke(this, e);
        protected virtual void OnColumnDefaultCellStyleChanged(DataGridViewColumnEventArgs e) => ColumnDefaultCellStyleChanged?.Invoke(this, e);
        protected virtual void OnColumnDisplayIndexChanged(DataGridViewColumnEventArgs e) => ColumnDisplayIndexChanged?.Invoke(this, e);
        protected virtual void OnColumnDividerDoubleClick(DataGridViewColumnDividerDoubleClickEventArgs e) => ColumnDividerDoubleClick?.Invoke(this, e);
        protected virtual void OnColumnDividerWidthChanged(DataGridViewColumnEventArgs e) => ColumnDividerWidthChanged?.Invoke(this, e);
        protected virtual void OnColumnHeaderCellChanged(DataGridViewColumnEventArgs e) => ColumnHeaderCellChanged?.Invoke(this, e);
        protected virtual void OnColumnHeaderMouseDoubleClick(DataGridViewCellMouseEventArgs e) => ColumnHeaderMouseDoubleClick?.Invoke(this, e);
        protected virtual void OnColumnHeadersBorderStyleChanged(EventArgs e) => ColumnHeadersBorderStyleChanged?.Invoke(this, e);
        protected virtual void OnColumnHeadersDefaultCellStyleChanged(EventArgs e) => ColumnHeadersDefaultCellStyleChanged?.Invoke(this, e);
        protected virtual void OnColumnHeadersHeightChanged(EventArgs e) => ColumnHeadersHeightChanged?.Invoke(this, e);
        protected virtual void OnColumnHeadersHeightSizeModeChanged(DataGridViewAutoSizeModeEventArgs e) => ColumnHeadersHeightSizeModeChanged?.Invoke(this, e);
        protected virtual void OnColumnMinimumWidthChanged(DataGridViewColumnEventArgs e) => ColumnMinimumWidthChanged?.Invoke(this, e);
        protected virtual void OnColumnNameChanged(DataGridViewColumnEventArgs e) => ColumnNameChanged?.Invoke(this, e);
        protected virtual void OnColumnRemoved(DataGridViewColumnEventArgs e) => ColumnRemoved?.Invoke(this, e);
        protected virtual void OnColumnSortModeChanged(DataGridViewColumnEventArgs e) => ColumnSortModeChanged?.Invoke(this, e);
        protected virtual void OnColumnStateChanged(DataGridViewColumnStateChangedEventArgs e) => ColumnStateChanged?.Invoke(this, e);
        protected virtual void OnColumnToolTipTextChanged(DataGridViewColumnEventArgs e) => ColumnToolTipTextChanged?.Invoke(this, e);
        protected virtual void OnColumnWidthChanged(DataGridViewColumnEventArgs e) => ColumnWidthChanged?.Invoke(this, e);
        protected virtual void OnCurrentCellChanged(EventArgs e) => CurrentCellChanged?.Invoke(this, e);
        protected virtual void OnCurrentCellDirtyStateChanged(EventArgs e) => CurrentCellDirtyStateChanged?.Invoke(this, e);
        protected virtual void OnDataBindingComplete(DataGridViewBindingCompleteEventArgs e) => DataBindingComplete?.Invoke(this, e);
        protected virtual void OnDataMemberChanged(EventArgs e) => DataMemberChanged?.Invoke(this, e);
        protected virtual void OnDataSourceChanged(EventArgs e) => DataSourceChanged?.Invoke(this, e);
        protected virtual void OnDefaultCellStyleChanged(EventArgs e) => DefaultCellStyleChanged?.Invoke(this, e);
        protected virtual void OnDefaultValuesNeeded(DataGridViewRowEventArgs e) => DefaultValuesNeeded?.Invoke(this, e);
        protected virtual void OnEditingControlShowing(DataGridViewEditingControlShowingEventArgs e) => EditingControlShowing?.Invoke(this, e);
        protected virtual void OnEditModeChanged(EventArgs e) => EditModeChanged?.Invoke(this, e);
        protected virtual void OnGridColorChanged(EventArgs e) => GridColorChanged?.Invoke(this, e);
        protected virtual void OnMultiSelectChanged(EventArgs e) => MultiSelectChanged?.Invoke(this, e);
        protected virtual void OnNewRowNeeded(DataGridViewRowEventArgs e) => NewRowNeeded?.Invoke(this, e);
        protected virtual void OnReadOnlyChanged(EventArgs e) => ReadOnlyChanged?.Invoke(this, e);
        protected virtual void OnRowContextMenuStripChanged(DataGridViewRowEventArgs e) => RowContextMenuStripChanged?.Invoke(this, e);
        protected virtual void OnRowContextMenuStripNeeded(DataGridViewRowContextMenuStripNeededEventArgs e) => RowContextMenuStripNeeded?.Invoke(this, e);
        protected virtual void OnRowDefaultCellStyleChanged(DataGridViewRowEventArgs e) => RowDefaultCellStyleChanged?.Invoke(this, e);
        protected virtual void OnRowDirtyStateNeeded(QuestionEventArgs e) => RowDirtyStateNeeded?.Invoke(this, e);
        protected virtual void OnRowDividerDoubleClick(DataGridViewRowDividerDoubleClickEventArgs e) => RowDividerDoubleClick?.Invoke(this, e);
        protected virtual void OnRowDividerHeightChanged(DataGridViewRowEventArgs e) => RowDividerHeightChanged?.Invoke(this, e);
        protected virtual void OnRowEnter(DataGridViewCellEventArgs e) => RowEnter?.Invoke(this, e);
        protected virtual void OnRowErrorTextChanged(DataGridViewRowEventArgs e) => RowErrorTextChanged?.Invoke(this, e);
        protected virtual void OnRowHeaderCellChanged(DataGridViewRowEventArgs e) => RowHeaderCellChanged?.Invoke(this, e);
        protected virtual void OnRowHeaderMouseClick(DataGridViewCellMouseEventArgs e) => RowHeaderMouseClick?.Invoke(this, e);
        protected virtual void OnRowHeaderMouseDoubleClick(DataGridViewCellMouseEventArgs e) => RowHeaderMouseDoubleClick?.Invoke(this, e);
        protected virtual void OnRowHeadersBorderStyleChanged(EventArgs e) => RowHeadersBorderStyleChanged?.Invoke(this, e);
        protected virtual void OnRowHeadersDefaultCellStyleChanged(EventArgs e) => RowHeadersDefaultCellStyleChanged?.Invoke(this, e);
        protected virtual void OnRowHeadersWidthChanged(EventArgs e) => RowHeadersWidthChanged?.Invoke(this, e);
        protected virtual void OnRowHeadersWidthSizeModeChanged(DataGridViewAutoSizeModeEventArgs e) => RowHeadersWidthSizeModeChanged?.Invoke(this, e);
        protected virtual void OnRowHeightChanged(DataGridViewRowEventArgs e) => RowHeightChanged?.Invoke(this, e);
        protected virtual void OnRowLeave(DataGridViewCellEventArgs e) => RowLeave?.Invoke(this, e);
        protected virtual void OnRowMinimumHeightChanged(DataGridViewRowEventArgs e) => RowMinimumHeightChanged?.Invoke(this, e);
        protected virtual void OnRowsAdded(DataGridViewRowsAddedEventArgs e) => RowsAdded?.Invoke(this, e);
        protected virtual void OnRowsDefaultCellStyleChanged(EventArgs e) => RowsDefaultCellStyleChanged?.Invoke(this, e);
        protected virtual void OnRowsRemoved(DataGridViewRowsRemovedEventArgs e) => RowsRemoved?.Invoke(this, e);
        protected virtual void OnRowUnshared(DataGridViewRowEventArgs e) => RowUnshared?.Invoke(this, e);
        protected virtual void OnRowValidating(DataGridViewCellCancelEventArgs e) => RowValidating?.Invoke(this, e);
        protected virtual void OnRowValidated(DataGridViewCellEventArgs e) => RowValidated?.Invoke(this, e);
        protected virtual void OnScroll(ScrollEventArgs e) => Scroll?.Invoke(this, e);
        protected virtual void OnSelectionChanged(EventArgs e) => SelectionChanged?.Invoke(this, e);
        protected virtual void OnSortCompare(DataGridViewSortCompareEventArgs e) => SortCompare?.Invoke(this, e);
        protected virtual void OnSorted(EventArgs e) => Sorted?.Invoke(this, e);
        protected virtual void OnUserAddedRow(DataGridViewRowEventArgs e) => UserAddedRow?.Invoke(this, e);
        protected virtual void OnUserDeletedRow(DataGridViewRowEventArgs e) => UserDeletedRow?.Invoke(this, e);
        protected virtual void OnUserDeletingRow(DataGridViewRowCancelEventArgs e) => UserDeletingRow?.Invoke(this, e);
        protected virtual void OnRowStateChanged(int rowIndex, DataGridViewRowStateChangedEventArgs e) => RowStateChanged?.Invoke(this, e);
    }
}

namespace System.Windows.Forms
{
    using System.Collections.ObjectModel;
    using System.Drawing;
    using System.Windows.Controls.Primitives;
    using System.Windows.Input;
    using System.Windows.Media;
    using System.Windows.Threading;
    using Brush = System.Windows.Media.Brush;
    using Color = System.Drawing.Color;
    using Point = System.Drawing.Point;
    using W = System.Windows.Controls;

    // What is seen of a table: one of WPF, which has the look of the program. It only shows, moves and chooses; what is written is written in a control
    // of Windows Forms, as the app expects it.

    public partial class DataGridView
    {
        private readonly ObservableCollection<DataGridViewRow> _shown = [];
        private readonly HashSet<CellView> _views = [];
        private readonly HashSet<W.DataGridRow> _rowsInSight = [];
        private bool _isStale, _isShowing, _isSettling;
        private Place? _editorPlace;
        private W.DataGrid Table => (W.DataGrid)Face.Inner!;
        internal override bool DrawsOver => true;

        internal override FrameworkElement Make()
        {
            var t = new W.DataGrid { AutoGenerateColumns = false, CanUserAddRows = false, CanUserDeleteRows = false, CanUserSortColumns = false, IsReadOnly = true, ItemsSource = _shown, RowHeaderTemplate = CellView.Template };
            t.CurrentCellChanged += (_, _) => Moved();
            t.SelectedCellsChanged += (_, _) => Chose();
            t.LoadingRow += (_, e) => { _rowsInSight.Add(e.Row); Dress(e.Row); DrawAgain(); };
            t.UnloadingRow += (_, e) => _rowsInSight.Remove(e.Row);
            t.ColumnReordered += (_, _) =>
            {
                var was = InOrder.ToArray();
                InOrder.Clear();
                InOrder.AddRange(t.Columns.OrderBy(c => c.DisplayIndex).Select(c => ((FaceColumn)c).Of));
                Moved(was);
            };
            t.GotKeyboardFocus += (_, e) => { if (e.NewFocus != t) return; First(withNew: true); FocusCurrent(); };
            t.LayoutUpdated += (_, _) => { if (!_isShowing && t is { IsArrangeValid: true, ActualWidth: > 0 }) foreach (var c in t.Columns.ToArray()) ((FaceColumn)c).Measured(); };
            t.AddHandler(W.ScrollViewer.ScrollChangedEvent, new W.ScrollChangedEventHandler((_, e) =>
            {
                if (e.VerticalChange != 0) OnScroll(new(ScrollEventType.ThumbPosition, (int)(e.VerticalOffset - e.VerticalChange), (int)e.VerticalOffset, ScrollOrientation.VerticalScroll));
                if (e.HorizontalChange != 0) OnScroll(new(ScrollEventType.ThumbPosition, (int)(e.HorizontalOffset - e.HorizontalChange), (int)e.HorizontalOffset, ScrollOrientation.HorizontalScroll));
                DrawAgain();
            }));
            return t;
        }
        protected override void OnHandleCreated(EventArgs e) { base.OnHandleCreated(e); First(); }

        // Changes are shown a moment later, all together.

        internal void Stale()
        {
            if (!HasFace || _isStale) return;
            _isStale = true;
            Face.Dispatcher.BeginInvoke(DispatcherPriority.DataBind, Fresh);
        }
        internal override void Put()
        {
            base.Put();
            if (!HasFace) return;
            _isStale = false;
            Stale();
        }
        internal override void Again() { if (HasFace) foreach (var v in _views.ToArray()) v.Later(); }
        /// <summary>Shows a cell again.</summary>
        internal void Show(DataGridViewCell c) { if (c.View is { } v) v.Later(); }
        /// <summary>What was changed is shown now, and everything has its place.</summary>
        internal void Settle()
        {
            if (!HasFace || _isSettling || !Face.Dispatcher.CheckAccess()) return;
            _isSettling = true;
            try { Fresh(); Face.UpdateLayout(); }
            finally { _isSettling = false; }
        }
        private void Fresh()
        {
            if (!_isStale) return;
            _isStale = false;
            var t = Table;
            _isShowing = true;
            try
            {
                t.HeadersVisibility = ColumnHeadersVisible ? RowHeadersVisible ? W.DataGridHeadersVisibility.All : W.DataGridHeadersVisibility.Column : RowHeadersVisible ? W.DataGridHeadersVisibility.Row : W.DataGridHeadersVisibility.None;
                var (right, below) = (AdvancedCellBorderStyle.Right != DataGridViewAdvancedCellBorderStyle.None, AdvancedCellBorderStyle.Bottom != DataGridViewAdvancedCellBorderStyle.None);
                t.GridLinesVisibility = right ? below ? W.DataGridGridLinesVisibility.All : W.DataGridGridLinesVisibility.Vertical : below ? W.DataGridGridLinesVisibility.Horizontal : W.DataGridGridLinesVisibility.None;
                Put(t, W.DataGrid.HorizontalGridLinesBrushProperty, GridColor);
                Put(t, W.DataGrid.VerticalGridLinesBrushProperty, GridColor);
                Put(t, W.Control.BackgroundProperty, BackgroundColor);
                if (BorderStyle == BorderStyle.None) t.BorderThickness = default; else t.ClearValue(W.Control.BorderThicknessProperty);
                t.SelectionMode = MultiSelect ? W.DataGridSelectionMode.Extended : W.DataGridSelectionMode.Single;
                t.SelectionUnit = SelectionMode switch { DataGridViewSelectionMode.FullRowSelect => W.DataGridSelectionUnit.FullRow, DataGridViewSelectionMode.RowHeaderSelect => W.DataGridSelectionUnit.CellOrRowHeader, _ => W.DataGridSelectionUnit.Cell };
                (t.CanUserReorderColumns, t.CanUserResizeColumns, t.CanUserResizeRows) = (AllowUserToOrderColumns, AllowUserToResizeColumns, AllowUserToResizeRows);
                t.RowHeaderWidth = RowHeadersWidth;
                t.HorizontalScrollBarVisibility = (ScrollBars & ScrollBars.Horizontal) != 0 ? W.ScrollBarVisibility.Auto : W.ScrollBarVisibility.Hidden;
                t.VerticalScrollBarVisibility = (ScrollBars & ScrollBars.Vertical) != 0 ? W.ScrollBarVisibility.Auto : W.ScrollBarVisibility.Hidden;

                if (!t.Columns.Select(c => ((FaceColumn)c).Of).SequenceEqual(InOrder))
                {
                    t.Columns.Clear();
                    foreach (var c in InOrder) { var f = new FaceColumn(c); f.Put(); t.Columns.Add(f); }
                }
                foreach (FaceColumn c in t.Columns) c.Put();
                t.FrozenColumnCount = InOrder.TakeWhile(c => c.Frozen).Count();

                DataGridViewRow[] now = [.. Rows.All.Where(r => r.Visible)];
                if (_shown.Count == 0 && now.Length > 100)
                {
                    t.ItemsSource = null;
                    foreach (var r in now) _shown.Add(r);
                    t.ItemsSource = _shown;
                }
                // Rows that stay are not touched.
                var (from, end, least) = (0, 0, Math.Min(now.Length, _shown.Count));
                while (from < least && now[from] == _shown[from]) from++;
                while (end < least - from && now[^(end + 1)] == _shown[^(end + 1)]) end++;
                for (var i = _shown.Count - end - 1; i >= from; i--) _shown.RemoveAt(i);
                for (var i = from; i < now.Length - end; i++) _shown.Insert(i, now[i]);
                foreach (var r in _rowsInSight) Dress(r);
                foreach (var v in _views.ToArray()) v.Take();
            }
            finally { _isShowing = false; }
            ShowCurrent();
            ShowChoice();
            DrawAgain();
        }
        private static void Put(DependencyObject to, DependencyProperty what, Color color) { if (IsGiven(color)) to.SetValue(what, Looks.Of(color)); else to.ClearValue(what); }
        /// <summary>The colours of the system are those of the program here.</summary>
        internal static bool IsGiven(Color c) => c is { IsEmpty: false, IsSystemColor: false };
        private void Dress(W.DataGridRow row)
        {
            if (row.Item is not DataGridViewRow r) return;
            if (!Portable.Windows.Cells.On) row.MinHeight = r.Height;
            if (row.Header != r.HeaderCell) row.Header = r.HeaderCell;
        }
        /// <summary>The font that the app has given to a cell, or to something around it.</summary>
        internal Font? FontOf(DataGridViewCellStyle style) => style.Font == Font ? GivenFont : style.Font;

        // Which cell is meant.

        private static DataGridViewCell? CellOf(W.DataGridCellInfo i) => i.IsValid && i is { Item: DataGridViewRow { DataGridView: not null } r, Column: FaceColumn { Of.Index: >= 0 and var at } } && at < r.Cells.Count ? r.Cells[at] : null;
        private W.DataGridCellInfo InfoOf(DataGridViewCell c) => new(c.OwningRow!, Table.Columns.First(i => ((FaceColumn)i).Of == c.OwningColumn));
        private static DependencyObject? Above(DependencyObject o) => (o is Visual ? VisualTreeHelper.GetParent(o) : null) ?? LogicalTreeHelper.GetParent(o);
        private DataGridViewCell? Under(int x, int y) => HitTest(x, y) is { Type: DataGridViewHitTestType.Cell or DataGridViewHitTestType.ColumnHeader or DataGridViewHitTestType.RowHeader or DataGridViewHitTestType.TopLeftHeader } h ? CellAt(h.ColumnIndex, h.RowIndex) : null;
        public HitTestInfo HitTest(int x, int y)
        {
            if (!HasFace) return HitTestInfo.Nowhere;
            Settle();
            HitTestInfo At(DataGridViewHitTestType type, int column, int row) => new(type, column, row, CellAt(column, row) is { } c ? WhereIs(c).Location : default);
            for (var o = Face.InputHitTest(new(x, y)) as DependencyObject; o != null && o != Face; o = Above(o))
                switch (o)
                {
                    case W.DataGridCell { Content: CellView { Cell: { } c } }: return At(DataGridViewHitTestType.Cell, c.ColumnIndex, c.RowIndex);
                    case DataGridColumnHeader { Column: FaceColumn f }: return At(DataGridViewHitTestType.ColumnHeader, f.Of.Index, -1);
                    case DataGridRowHeader { Content: DataGridViewRowHeaderCell c }: return At(DataGridViewHitTestType.RowHeader, -1, c.RowIndex);
                    case W.Button { Command: RoutedCommand { Name: "SelectAll" } }: return At(DataGridViewHitTestType.TopLeftHeader, -1, -1);
                    case W.Primitives.ScrollBar b: return At(b.Orientation == W.Orientation.Horizontal ? DataGridViewHitTestType.HorizontalScrollBar : DataGridViewHitTestType.VerticalScrollBar, -1, -1);
                }
            return HitTestInfo.Nowhere;
        }

        public sealed class HitTestInfo
        {
            internal HitTestInfo(DataGridViewHitTestType type, int column, int row, Point at) => (Type, ColumnIndex, RowIndex, ColumnX, RowY) = (type, column, row, at.X, at.Y);
            public static readonly HitTestInfo Nowhere = new(DataGridViewHitTestType.None, -1, -1, new(-1, -1));
            public int ColumnIndex { get; }
            public int RowIndex { get; }
            public int ColumnX { get; }
            public int RowY { get; }
            public DataGridViewHitTestType Type { get; }
            public override bool Equals(object? value) => value is HitTestInfo o && (Type, ColumnIndex, RowIndex) == (o.Type, o.ColumnIndex, o.RowIndex);
            public override int GetHashCode() => (Type, ColumnIndex, RowIndex).GetHashCode();
            public override string ToString() => $"{{ Type:{Type}, Column:{ColumnIndex}, Row:{RowIndex} }}";
        }

        // Where things are.

        internal Rectangle WhereIs(DataGridViewCell c, bool isCut = true)
        {
            Settle();
            if (!HasFace) return default;
            if (c is DataGridViewTopLeftHeaderCell) return ColumnHeadersVisible && RowHeadersVisible ? Rectangle.FromLTRB(0, 0, First(w => w.X), First(w => w.Y)) : default;
            return c.View?.Place is { } p ? Spot(p, isCut) : default;
            int First(Func<Point, int> of) => _views.Where(v => v.Place != null && v.Cell is not DataGridViewHeaderCell).Select(v => of(Spot(v.Place!, false).Location)).DefaultIfEmpty().Min();
        }
        /// <summary>Where an element is seen in the table, in whole dots.</summary>
        internal Rectangle Spot(FrameworkElement e, bool isCut)
        {
            if (!Face.IsAncestorOf(e) || e.Visibility == Visibility.Collapsed) return default;
            var r = e.TransformToAncestor(Face).TransformBounds(new(e.RenderSize));
            if (isCut) r.Intersect(new(Face.RenderSize));
            return r.IsEmpty || r.Width < 1 || r.Height < 1 ? default : Rectangle.FromLTRB((int)Math.Round(r.Left), (int)Math.Round(r.Top), (int)Math.Round(r.Right), (int)Math.Round(r.Bottom));
        }
        /// <summary>Where a part of a cell is, seen from the cell.</summary>
        internal Rectangle Within(DataGridViewCell c, FrameworkElement part)
        {
            if (c.View?.Place is not { } p || !p.IsAncestorOf(part)) return default;
            var r = part.TransformToAncestor(p).TransformBounds(new(part.RenderSize));
            return new((int)r.X, (int)r.Y, (int)Math.Ceiling(r.Width), (int)Math.Ceiling(r.Height));
        }
        public Rectangle GetCellDisplayRectangle(int columnIndex, int rowIndex, bool cutOverflow) => CellAt(columnIndex, rowIndex) is { } c ? WhereIs(c, cutOverflow) : throw new ArgumentOutOfRangeException(nameof(columnIndex));
        public Rectangle GetColumnDisplayRectangle(int columnIndex, bool cutOverflow)
        {
            var head = columnIndex < 0 ? Rows.Count > 0 ? WhereIs(Rows[Math.Max(0, FirstDisplayedScrollingRowIndex)].HeaderCell, cutOverflow) : default : WhereIs(Columns[columnIndex].HeaderCell, cutOverflow);
            if (head.IsEmpty && columnIndex >= 0) head = _views.Where(v => v.Cell?.OwningColumn == Columns[columnIndex] && v.Place != null).Select(v => Spot(v.Place!, cutOverflow)).FirstOrDefault(r => !r.IsEmpty);
            return head.IsEmpty ? default : new(head.X, 0, head.Width, Seen.Height);
        }
        public Rectangle GetRowDisplayRectangle(int rowIndex, bool cutOverflow)
        {
            Settle();
            var all = _views.Where(v => v.Cell?.OwningRow is { } r && r == Rows[rowIndex] && v.Place != null).Select(v => Spot(v.Place!, cutOverflow)).Where(r => !r.IsEmpty).ToList();
            return all.Count == 0 ? default : all.Aggregate(Rectangle.Union);
        }
        /// <summary>The room without the scroll bars.</summary>
        private System.Drawing.Size Seen => Scroller is { } s ? new((int)(s.ActualWidth - (s.ComputedVerticalScrollBarVisibility == Visibility.Visible ? SystemParameters.VerticalScrollBarWidth : 0)), (int)(s.ActualHeight - (s.ComputedHorizontalScrollBarVisibility == Visibility.Visible ? SystemParameters.HorizontalScrollBarHeight : 0))) : ClientSize;
        private W.ScrollViewer? Scroller
        {
            get
            {
                static W.ScrollViewer? Find(DependencyObject o)
                {
                    for (var i = 0; i < VisualTreeHelper.GetChildrenCount(o); i++) { var c = VisualTreeHelper.GetChild(o, i)!; if ((c as W.ScrollViewer ?? Find(c)) is { } s) return s; }
                    return null;
                }
                return HasFace ? field ??= Find(Table) : null;
            }
        }
        public int FirstDisplayedScrollingRowIndex
        {
            get { Settle(); return Scroller is { } s && _shown.Count > 0 ? _shown[Math.Clamp((int)s.VerticalOffset, 0, _shown.Count - 1)].Index : -1; }
            set { var r = Rows[value]; Settle(); if (_shown.IndexOf(r) is var at and >= 0) Scroller?.ScrollToVerticalOffset(at); }
        }
        public int FirstDisplayedScrollingColumnIndex
        {
            get { Settle(); return InOrder.Where(c => c.Visible && !c.Frozen).FirstOrDefault(c => !WhereIs(c.HeaderCell).IsEmpty)?.Index ?? -1; }
            set { var c = Columns[value]; Settle(); Scroller?.ScrollToHorizontalOffset(InOrder.TakeWhile(i => i != c).Where(i => i.Visible && !i.Frozen).Sum(i => i.Width)); }
        }
        public DataGridViewCell? FirstDisplayedCell
        {
            get => FirstDisplayedScrollingRowIndex is >= 0 and var r && FirstDisplayedScrollingColumnIndex is >= 0 and var c ? this[c, r] : null;
            set { if (value == null) return; (FirstDisplayedScrollingRowIndex, FirstDisplayedScrollingColumnIndex) = (value.RowIndex, value.ColumnIndex); }
        }
        public int HorizontalScrollingOffset { get => (int)(Scroller?.HorizontalOffset ?? 0); set => Scroller?.ScrollToHorizontalOffset(value); }
        public int VerticalScrollingOffset => _shown.Take((int)(Scroller?.VerticalOffset ?? 0)).Sum(r => r.Height);
        private int InSight(IEnumerable<DataGridViewCell> heads, bool withParts, Func<Rectangle, bool> isWhole) => heads.Select(h => WhereIs(h, isCut: false)).Count(r => !r.IsEmpty && r.IntersectsWith(new(default, Seen)) && (withParts || isWhole(r)));
        public int DisplayedRowCount(bool includePartialRow) => InSight(_views.Select(v => v.Cell).OfType<DataGridViewCell>().Where(c => c is not DataGridViewHeaderCell).DistinctBy(c => c.OwningRow).ToArray(), includePartialRow, r => r.Bottom <= Seen.Height);
        public int DisplayedColumnCount(bool includePartialColumns) => InSight(Columns.All.Where(c => c.Visible).Select(c => c.HeaderCell), includePartialColumns, r => r.Right <= Seen.Width);

        // Widths and heights that fit.

        /// <summary>As long as nothing is seen, a share of the room is worked out here.</summary>
        internal int? WidthOf(DataGridViewColumn c)
        {
            if (c is { Fitted: null, InheritedAutoSizeMode: DataGridViewAutoSizeColumnMode.None or DataGridViewAutoSizeColumnMode.NotSet }) return null;
            if (HasFace) { Settle(); return null; }
            if (c.InheritedAutoSizeMode != DataGridViewAutoSizeColumnMode.Fill || !c.Visible) return null;
            var (shares, others) = (0f, 2 + (RowHeadersVisible ? RowHeadersWidth : 0));
            foreach (var i in InOrder.Where(i => i.Visible)) if (i.InheritedAutoSizeMode == DataGridViewAutoSizeColumnMode.Fill) shares += i.FillWeight; else others += i.Taken;
            return Math.Max(c.MinimumWidth, (int)((Width - others) * c.FillWeight / shares));
        }
        internal int Needed(DataGridViewColumn c, DataGridViewAutoSizeColumnMode mode)
        {
            var width = c.MinimumWidth;
            if (mode is not (DataGridViewAutoSizeColumnMode.AllCellsExceptHeader or DataGridViewAutoSizeColumnMode.DisplayedCellsExceptHeader)) width = Math.Max(width, c.HeaderCell.PreferredSize.Width + 12);
            if (mode != DataGridViewAutoSizeColumnMode.ColumnHeader) foreach (var r in Rows.All) width = Math.Max(width, r.Cells[c.Index].PreferredSize.Width);
            return width;
        }
        public void AutoResizeColumns() => AutoResizeColumns(DataGridViewAutoSizeColumnsMode.AllCells);
        public void AutoResizeColumns(DataGridViewAutoSizeColumnsMode autoSizeColumnsMode) { foreach (var c in Columns.All) AutoResizeColumn(c.Index, (DataGridViewAutoSizeColumnMode)autoSizeColumnsMode); }
        protected void AutoResizeColumns(DataGridViewAutoSizeColumnsMode autoSizeColumnsMode, bool fixedHeight) => AutoResizeColumns(autoSizeColumnsMode);
        public void AutoResizeColumn(int columnIndex) => AutoResizeColumn(columnIndex, DataGridViewAutoSizeColumnMode.AllCells);
        public void AutoResizeColumn(int columnIndex, DataGridViewAutoSizeColumnMode autoSizeColumnMode)
        {
            var c = Columns[columnIndex];
            if (HasFace) { c.Fitted = autoSizeColumnMode; Stale(); } else c.Width = Needed(c, autoSizeColumnMode);
        }
        protected void AutoResizeColumn(int columnIndex, DataGridViewAutoSizeColumnMode autoSizeColumnMode, bool fixedHeight) => AutoResizeColumn(columnIndex, autoSizeColumnMode);
        // Rows and headings are never lower than what is in them.
        public void AutoResizeRows() => AutoResizeRows(DataGridViewAutoSizeRowsMode.AllCells);
        public void AutoResizeRows(DataGridViewAutoSizeRowsMode autoSizeRowsMode) { foreach (var r in Rows.All) AutoResizeRow(r.Index); }
        public void AutoResizeRow(int rowIndex) => AutoResizeRow(rowIndex, DataGridViewAutoSizeRowMode.AllCells);
        public void AutoResizeRow(int rowIndex, DataGridViewAutoSizeRowMode autoSizeRowMode) => Rows[rowIndex].Height = Rows[rowIndex].Cells.All.Select(c => c.PreferredSize.Height).Prepend(RowTemplate.Height).Max();
        public void AutoResizeColumnHeadersHeight() => Stale();
        public void AutoResizeColumnHeadersHeight(int columnIndex) => Stale();
        public void AutoResizeRowHeadersWidth(DataGridViewRowHeadersWidthSizeMode rowHeadersWidthSizeMode) => RowHeadersWidth = Rows.All.Select(r => r.HeaderCell.PreferredSize.Width + 16).Prepend(41).Max();
        public void AutoResizeRowHeadersWidth(int rowIndex, DataGridViewRowHeadersWidthSizeMode rowHeadersWidthSizeMode) => RowHeadersWidth = Math.Max(41, Rows[rowIndex].HeaderCell.PreferredSize.Width + 16);

        // The current cell and what is chosen, in both directions.

        private void Later(Action how) => Face.Dispatcher.BeginInvoke(DispatcherPriority.Input, how);
        private void ShowCurrent()
        {
            if (!HasFace || _isStale) return;
            foreach (var v in _views.Where(v => v.Cell is DataGridViewRowHeaderCell).ToArray()) v.Later();
            if (CellOf(Table.CurrentCell) == _current) return;
            _isShowing = true;
            try
            {
                Table.CurrentCell = _current == null ? default : InfoOf(_current);
                if (_current != null) Table.ScrollIntoView(_current.OwningRow!, Table.CurrentCell.Column);
            }
            finally { _isShowing = false; }
        }
        /// <summary>The user goes to another cell.</summary>
        private void Moved()
        {
            if (_isShowing || CellOf(Table.CurrentCell) is not { } c || c == _current) return;
            var isTab = Keyboard.IsKeyDown(Key.Tab);
            // What a heading or one of these keys chooses comes from the face.
            var isMore = _pressedAt is DataGridViewHeaderCell || !isTab && (Keyboard.Modifiers & (System.Windows.Input.ModifierKeys.Shift | System.Windows.Input.ModifierKeys.Control)) != 0;
            if (!Go(c, choose: !isMore, byUser: !isTab)) Later(() => { ShowCurrent(); ShowChoice(); FocusCurrent(); });
        }
        internal void FocusCurrent()
        {
            if (EditingControl != null) EditingControl.Focus(); else (_current?.View?.Place ?? (IInputElement)Table).Focus();
        }
        private void ShowChoice()
        {
            if (!HasFace || _isStale) return;
            foreach (var v in _views) v.Dress();
            var t = Table;
            List<DataGridViewRow> rows = [.. ChosenRows.Of.Where(r => r.Visible)];
            List<DataGridViewCell> cells = t.SelectionUnit == W.DataGridSelectionUnit.FullRow ? [] : [.. ChosenCells.Of.Concat(ChosenColumns.Of.SelectMany(c => Rows.All.Select(r => r.Cells[c.Index]))).Where(c => c.Visible)];
            var chosen = rows.ToHashSet();
            if (chosen.SetEquals(t.SelectedItems.OfType<DataGridViewRow>()) && (t.SelectionUnit == W.DataGridSelectionUnit.FullRow || cells.ToHashSet().SetEquals(Alone(chosen)))) return;
            _isShowing = true;
            try
            {
                if (t.SelectedItems.Count > 0 || t.SelectedCells.Count > 0) t.UnselectAllCells();
                if (rows.Count == _shown.Count && rows.Count > 1) t.SelectAll();
                else if (t.SelectionMode == W.DataGridSelectionMode.Single) { if (rows.Count > 0) t.SelectedItem = rows[^1]; }
                else foreach (var r in rows) t.SelectedItems.Add(r);
                foreach (var c in cells) t.SelectedCells.Add(InfoOf(c));
            }
            finally { _isShowing = false; }
        }
        /// <summary>The cells that are chosen in the face, but not with their whole row.</summary>
        private IEnumerable<DataGridViewCell> Alone(HashSet<DataGridViewRow> rows) => Table.SelectedCells.Select(CellOf).OfType<DataGridViewCell>().Where(c => !rows.Contains(c.OwningRow!));
        /// <summary>The user chooses.</summary>
        private void Chose()
        {
            if (_isShowing) return;
            Choosing(() =>
            {
                var rows = Table.SelectedItems.OfType<DataGridViewRow>().ToHashSet();
                var cells = Table.SelectionUnit == W.DataGridSelectionUnit.FullRow ? [] : Alone(rows).ToHashSet();
                if (ChosenColumns.Of.Count > 0) { if (cells.SetEquals(ChosenColumns.Of.SelectMany(c => Rows.All.Select(r => r.Cells[c.Index])))) return; ChosenColumns.Clear(); }
                foreach (var r in ChosenRows.Of.ToArray()) if (!rows.Contains(r)) ChosenRows.Remove(r);
                foreach (var r in rows) ChosenRows.Add(r);
                foreach (var c in ChosenCells.Of.ToArray()) if (!cells.Contains(c)) ChosenCells.Remove(c);
                foreach (var c in cells) ChosenCells.Add(c);
            }, isSeen: true);
            foreach (var v in _views) v.Dress();
        }

        // The control in which a value is written stands in the place of the cell.

        private void ShowEditor(DataGridViewCell c, Control control)
        {
            if (!HasFace) return;
            Settle();
            if (c.View == null) { Table.ScrollIntoView(c.OwningRow!, InfoOf(c).Column); Face.UpdateLayout(); }
            if (c.View is not { } v) return;
            v.Host(_editorPlace ??= new(EditingPanel));
            if (ContainsFocus) control.Focus();
        }
        private void HideEditor() { if (_editorPlace?.Parent is CellView v) v.Host(null); }
        /// <summary>A key is pressed in that control. Some of them are for the table.</summary>
        internal bool Edited(Keys key)
        {
            if (EditingControl is not IDataGridViewEditingControl e || _current is not { } c) return false;
            var code = key & Keys.KeyCode;
            if (code is not (Keys.Escape or Keys.Enter or Keys.Tab or Keys.Up or Keys.Down or Keys.Left or Keys.Right) || e.EditingControlWantsInputKey(key, true)) return false;
            switch (code)
            {
                case Keys.Escape: return ProcessEscapeKey(key);
                case Keys.Enter: return ProcessEnterKey(key);
                case Keys.Up or Keys.Down: return Step(c, 0, code == Keys.Up ? -1 : 1);
                default: return Step(c, code == Keys.Left || code == Keys.Tab && (key & Keys.Shift) != 0 ? -1 : 1, 0, wraps: code == Keys.Tab);
            }
        }
        private bool Step(DataGridViewCell from, int columns, int rows, bool wraps = false)
        {
            var across = InOrder.FindAll(c => c.Visible);
            var (x, y) = (across.IndexOf(from.OwningColumn!) + columns, _shown.IndexOf(from.OwningRow!) + rows);
            if (wraps && (x < 0 || x >= across.Count)) (x, y) = (x < 0 ? across.Count - 1 : 0, y + columns);
            if (x < 0 || y < 0 || x >= across.Count || y >= _shown.Count) return false;
            Go(_shown[y].Cells[across[x].Index], byUser: !wraps);
            FocusCurrent();
            return true;
        }

        // Cells that the app draws.

        private static readonly System.Collections.Concurrent.ConcurrentDictionary<(Type, string), bool> Own = [];
        /// <summary>Whether somebody else's class has its own way to do something.</summary>
        private static bool HasOwn(Type type, string method) => Own.GetOrAdd((type, method), static k =>
        {
            for (var t = k.Item1; t != null && t.Assembly != typeof(Control).Assembly; t = t.BaseType)
                if (t.GetMember(k.Item2, Reflection.MemberTypes.Method, Reflection.BindingFlags.Instance | Reflection.BindingFlags.Public | Reflection.BindingFlags.NonPublic | Reflection.BindingFlags.DeclaredOnly).Length > 0) return true;
            return false;
        });
        /// <summary>In a terminal the text is shown: a picture could not be read there.</summary>
        internal bool IsDrawn(DataGridViewCell c) => !Portable.Windows.Cells.On && (CellPainting != null || HasOwn(GetType(), nameof(OnCellPainting)) || HasOwn(c.GetType(), "Paint"));
        /// <summary>Lets the app draw a cell. It says whether it has done so.</summary>
        internal bool Draw(DataGridViewCell c, Graphics g, Rectangle bounds, Color ground, Color ink)
        {
            var style = c.InheritedStyle;
            var shown = c.GetEditedFormattedValue(c.RowIndex, DataGridViewDataErrorContexts.Formatting);
            if (!IsGiven(style.ForeColor)) style.ForeColor = IsGiven(style.BackColor) ? System.Drawing.SystemColors.ControlText : ink;
            if (!IsGiven(style.BackColor)) style.BackColor = ground;
            var lines = c is not DataGridViewHeaderCell ? AdvancedCellBorderStyle : c.RowIndex < 0 ? AdvancedColumnHeadersBorderStyle : AdvancedRowHeadersBorderStyle;
            var e = new DataGridViewCellPaintingEventArgs(this, g, bounds, bounds, c.RowIndex, c.ColumnIndex, c.State, c.Value, shown, c.ErrorText, style, lines, DataGridViewPaintParts.All);
            OnCellPainting(e);
            if (!e.Handled && HasOwn(c.GetType(), "Paint")) { c.PaintOn(e, bounds, DataGridViewPaintParts.All); e.Handled = true; }
            return e.Handled;
        }
        internal void Link(CellView v, bool isThere) { if (isThere) _views.Add(v); else _views.Remove(v); }
    }

    /// <summary>A column in the table of WPF.</summary>
    internal sealed class FaceColumn : W.DataGridColumn
    {
        public readonly DataGridViewColumn Of;
        private W.DataGridLength? _wanted;
        public FaceColumn(DataGridViewColumn of) => (Of, HeaderTemplate) = (of, CellView.Template);
        public void Put()
        {
            if (Header != Of.HeaderCell) Header = Of.HeaderCell;
            Visibility = Of.Visible ? Visibility.Visible : Visibility.Collapsed;
            CanUserResize = Of.Resizable != DataGridViewTriState.False;
            SortDirection = Of.HeaderCell.SortGlyphDirection switch { SortOrder.Ascending => ComponentModel.ListSortDirection.Ascending, SortOrder.Descending => ComponentModel.ListSortDirection.Descending, _ => null };
            MinWidth = Of.MinimumWidth;
            W.DataGridLength wanted = (Of.Fitted ?? Of.InheritedAutoSizeMode) switch
            {
                DataGridViewAutoSizeColumnMode.Fill => new(Of.FillWeight, W.DataGridLengthUnitType.Star),
                DataGridViewAutoSizeColumnMode.ColumnHeader => W.DataGridLength.SizeToHeader,
                DataGridViewAutoSizeColumnMode.AllCellsExceptHeader or DataGridViewAutoSizeColumnMode.DisplayedCellsExceptHeader => W.DataGridLength.SizeToCells,
                DataGridViewAutoSizeColumnMode.AllCells or DataGridViewAutoSizeColumnMode.DisplayedCells => W.DataGridLength.Auto,
                _ => new(Of.Taken),
            };
            // What the user has made of it stays until the app wants something else.
            if (_wanted != wanted) Width = (_wanted = wanted).Value;
        }
        /// <summary>Everything has its place now. Tells the width if it is another than before.</summary>
        public void Measured()
        {
            if (Visibility != Visibility.Visible || (int)Math.Round(ActualWidth) is not (> 0 and var now) || now == Of.Taken || Of.DataGridView is not { } grid) return;
            if (_wanted is { IsAbsolute: true }) _wanted = new(now);
            Of.Taken = now;
            grid.WidthChanged(Of);
        }
        protected override FrameworkElement GenerateElement(W.DataGridCell cell, object dataItem) => new CellView(this, cell);
        protected override FrameworkElement GenerateEditingElement(W.DataGridCell cell, object dataItem) => new CellView(this, cell);
        public override object? OnCopyingCellClipboardContent(object item) => item is DataGridViewRow { DataGridView: not null } r ? r.Cells[Of.Index].FormattedValue as string : null;
    }

    /// <summary>What is seen of one cell or heading: its value, what the app draws, or the control in which it is written.</summary>
    internal sealed class CellView : W.Grid
    {
        public static DataTemplate Template => field ??= new() { VisualTree = new(typeof(CellView)) };
        private readonly FaceColumn? _column;
        private bool _isStale;
        private object? _look;
        private DataGridView? _grid;
        private CellPicture? _drawn;
        private DataGridViewCellStyle? _style;
        /// <summary>The place in the table of WPF that it fills.</summary>
        public W.Control? Place { get; private set; }
        public DataGridViewCell? Cell { get; private set; }
        /// <summary>The element that shows the value.</summary>
        public FrameworkElement? Usual { get; private set; }
        /// <summary>Its button was pressed with the mouse, and the table does not know yet.</summary>
        public bool WasPressed;

        public CellView() : this(null, null) { }
        public CellView(FaceColumn? column, W.DataGridCell? place)
        {
            (_column, Place) = (column, place);
            DataContextChanged += (_, _) => Take();
            Loaded += (_, _) => Take();
            Unloaded += (_, _) => Leave();
            PreviewKeyDown += (_, e) => { if (IsHost && _grid?.Edited(Pressing.Of(e) | Pressing.Modifiers) == true) e.Handled = true; };
        }
        private void Leave()
        {
            if (Cell?.View == this) Cell.View = null;
            _grid?.Link(this, false);
        }
        public void Later()
        {
            if (_isStale) return;
            _isStale = true;
            Dispatcher.BeginInvoke(DispatcherPriority.DataBind, () => { if (_isStale) { _look = null; Take(); } });
        }

        /// <summary>Finds out which cell it shows now.</summary>
        public void Take()
        {
            _isStale = false;
            var now = DataContext switch
            {
                DataGridViewHeaderCell { DataGridView: not null } h => h,
                DataGridViewRow { DataGridView: not null } r when _column is { Of.Index: >= 0 and var at } && at < r.Cells.Count => r.Cells[at],
                _ => null,
            };
            if (now != Cell) { Leave(); (Cell, _look) = (now, null); }
            if (now == null) { Children.Clear(); return; }
            (now.View, _grid) = (this, now.DataGridView!);
            _grid.Link(this, true);
            if (Place == null) for (DependencyObject? o = this; o != null; o = VisualTreeHelper.GetParent(o)) if (o is DataGridColumnHeader or DataGridRowHeader) { Place = (W.Control)o; break; }
            Show(now, _grid);
        }
        private void Show(DataGridViewCell c, DataGridView grid)
        {
            if (IsHost) return;
            var style = c.InheritedStyle;
            var shown = grid.EditedValue(c, DataGridViewDataErrorContexts.Formatting) ?? c.Shown(ref style);
            var error = grid.ShowCellErrors ? c.ErrorText : "";
            var look = (shown, style, error, c.ReadOnly, grid.CurrentRow == c.OwningRow, grid.IsDrawn(c));
            if (!Equals(_look, look))
            {
                (_look, _style, WasPressed) = (look, style, false);
                Children.Clear();
                Children.Add(Usual = c.Look(shown, style));
                if (error != "") Children.Add(new W.TextBlock { Text = "!", FontWeight = FontWeights.Bold, Foreground = System.Windows.Media.Brushes.Firebrick, ToolTip = error, HorizontalAlignment = System.Windows.HorizontalAlignment.Right, VerticalAlignment = VerticalAlignment.Center });
                _drawn = look.Item6 ? new CellPicture(this) : null;
                if (_drawn != null) Children.Add(_drawn);
            }
            Dress();
        }

        /// <summary>Gives its place the colours and the font that the app wants. Without them it looks as everywhere in the program.</summary>
        public void Dress()
        {
            if (Place is not { } p || Cell is not { DataGridView: { } grid } c || _style is not { } s) return;
            var isHead = c is DataGridViewHeaderCell;
            var isLit = !isHead && grid.IsChosen(c);
            var (back, fore) = isHead && grid.EnableHeadersVisualStyles ? default : isLit ? (s.SelectionBackColor, s.SelectionForeColor) : (s.BackColor, s.ForeColor);
            if (DataGridView.IsGiven(back)) p.Background = Looks.Of(back); else p.ClearValue(W.Control.BackgroundProperty);
            // On a colour of the app stand the letters of Windows, not those of the program: they may be light.
            if (DataGridView.IsGiven(fore)) p.Foreground = Looks.Of(fore); else if (DataGridView.IsGiven(back)) p.Foreground = Looks.Of(isLit ? System.Drawing.SystemColors.HighlightText : System.Drawing.SystemColors.ControlText); else p.ClearValue(W.Control.ForegroundProperty);
            if (grid.FontOf(s) is { } font) Looks.Put(p, font); else foreach (var f in Fonts) p.ClearValue(f);
            if (!isHead) p.ToolTip = grid.ShowCellToolTips && c.ToolTipText != "" ? c.ToolTipText : null;
            else if (c.OwningColumn?.ToolTipText is { Length: > 0 } tip) p.ToolTip = tip;
            if (isHead && c.RowIndex < 0 && !Portable.Windows.Cells.On) p.MinHeight = grid.ColumnHeadersHeight;
            if ((c.ContextMenuStrip ?? c.OwningRow?.ContextMenuStrip ?? c.OwningColumn?.ContextMenuStrip) is { } menu) p.ContextMenu = menu.Menu; else p.ClearValue(ContextMenuProperty);
            System.Windows.Automation.AutomationProperties.SetName(p, (Usual as W.TextBlock)?.Text is { Length: > 0 } text ? text : c.FormattedValue as string ?? "");
            _drawn?.InvalidateVisual();
        }
        private static readonly DependencyProperty[] Fonts = [W.Control.FontFamilyProperty, W.Control.FontSizeProperty, W.Control.FontWeightProperty, W.Control.FontStyleProperty];

        public bool IsHost { get; private set; }
        /// <summary>The control in which the value is written stands here, or goes away again.</summary>
        public void Host(Place? editor)
        {
            IsHost = editor != null;
            var room = ActualHeight; // The row stays as high as it is.
            Children.Clear();
            if (editor == null) { _look = null; Margin = default; Take(); return; }
            (editor.Parent as W.Panel)?.Children.Remove(editor);
            // It fills the cell up to its edges.
            if (Place is { } p) Margin = new(-p.Padding.Left, 0, -p.Padding.Right, 0);
            (editor.HorizontalAlignment, editor.VerticalAlignment, editor.MaxHeight) = (System.Windows.HorizontalAlignment.Stretch, VerticalAlignment.Stretch, room > 1 ? room : 20);
            Children.Add(editor);
        }

        /// <summary>The colour of the page that it lies on.</summary>
        public Color Ground
        {
            get
            {
                for (DependencyObject? o = this; o != null; o = VisualTreeHelper.GetParent(o))
                {
                    var b = o switch { W.Control c => c.Background, W.Border c => c.Background, W.Panel c => c.Background, _ => null };
                    var c1 = b switch { System.Windows.Media.SolidColorBrush s => s.Color, GradientBrush { GradientStops: { Count: > 0 } g } => g[0].Color, _ => default };
                    if (c1.A > 200) return Color.FromArgb(c1.R, c1.G, c1.B);
                }
                return Color.White;
            }
        }
        public Color Ink => System.Windows.Documents.TextElement.GetForeground(this) is System.Windows.Media.SolidColorBrush { Color: var c } ? Color.FromArgb(c.R, c.G, c.B) : Color.Black;
    }

    /// <summary>What the app draws in a cell. It lies over the whole cell and needs no room itself. What it covers can still be used.</summary>
    internal sealed class CellPicture : FrameworkElement
    {
        private readonly CellView _of;
        public CellPicture(CellView of) => (_of, IsHitTestVisible) = (of, false);
        protected override System.Windows.Size MeasureOverride(System.Windows.Size availableSize) => default;
        protected override System.Windows.Size ArrangeOverride(System.Windows.Size finalSize) => finalSize;
        protected override void OnRender(DrawingContext drawingContext)
        {
            if (_of is not { Place: { } place, Cell: { DataGridView: { } grid } cell, Usual: { } usual } || !place.IsAncestorOf(this)) return;
            var bounds = grid.Spot(place, isCut: false);
            if (bounds is not { Width: > 0, Height: > 0 }) return;
            using var image = new Bitmap(bounds.Width, bounds.Height);
            bool isDrawn;
            using (var g = Graphics.FromImage(image))
            {
                g.TranslateTransform(-bounds.X, -bounds.Y);
                isDrawn = grid.Draw(cell, g, bounds, _of.Ground, _of.Ink);
            }
            usual.Opacity = isDrawn ? 0 : 1;
            var from = TransformToAncestor(place).Transform(default);
            if (isDrawn) drawingContext.DrawImage(Looks.Of(image), new(-from.X, -from.Y, bounds.Width, bounds.Height));
        }
    }
}

namespace System.Windows.Forms
{
    using System.ComponentModel;
    using System.Drawing;
    using Size = System.Drawing.Size;

    // What a table is made of: rows, columns, and lists of them. The cells and the table itself have their own files.

    /// <summary>A part of a table: a row, a column or a cell.</summary>
    public class DataGridViewElement
    {
        public virtual DataGridViewElementStates State => DataGridViewElementStates.Visible;
        public DataGridView? DataGridView { get; internal set { if (field == value) return; field = value; OnDataGridViewChanged(); } }
        protected virtual void OnDataGridViewChanged() { }
        protected void RaiseCellClick(DataGridViewCellEventArgs e) => DataGridView?.Raise(e, isContent: false);
        protected void RaiseCellContentClick(DataGridViewCellEventArgs e) => DataGridView?.Raise(e, isContent: true);
        protected void RaiseCellValueChanged(DataGridViewCellEventArgs e) { if (DataGridView?.CellAt(e.ColumnIndex, e.RowIndex) is { } c) DataGridView.ValueChanged(c); }
        protected void RaiseDataError(DataGridViewDataErrorEventArgs e) => DataGridView?.Raise(e);
        private protected static DataGridViewElementStates States(bool shown, bool readOnly, bool selected, bool frozen, bool sizes, bool seen) =>
            (shown ? DataGridViewElementStates.Visible : 0) | (readOnly ? DataGridViewElementStates.ReadOnly : 0) | (selected ? DataGridViewElementStates.Selected : 0) |
            (frozen ? DataGridViewElementStates.Frozen : 0) | (sizes ? DataGridViewElementStates.Resizable : 0) | (seen ? DataGridViewElementStates.Displayed : 0);
    }

    /// <summary>A row or a column.</summary>
    public class DataGridViewBand : DataGridViewElement, ICloneable, IDisposable
    {
        private DataGridViewCellStyle? _style;
        private bool _readOnly;
        internal DataGridViewBand() { }
        /// <summary>What is seen of it has changed.</summary>
        private protected void Again() => DataGridView?.Stale();
        private protected void Set<T>(ref T field, T value) { if (EqualityComparer<T>.Default.Equals(field, value)) return; field = value; Again(); }

        public int Index { get; internal set; } = -1;
        public object? Tag { get; set; }
        protected bool IsRow => this is DataGridViewRow;
        public Type DefaultHeaderCellType { get; set; } = typeof(DataGridViewHeaderCell);
        public virtual ContextMenuStrip? ContextMenuStrip { get; set; }
        public bool HasDefaultCellStyle => _style != null;
        public virtual DataGridViewCellStyle DefaultCellStyle
        {
            get { if (_style == null) (_style = new()).Changed += Again; return _style; }
            set { _style?.Changed -= Again; _style = value; value?.Changed += Again; Again(); }
        }
        public virtual DataGridViewCellStyle? InheritedStyle => null;
        /// <summary>All its cells are read only. What was said of one of them before does not count any more.</summary>
        internal bool IsReadOnly => _readOnly;
        public virtual bool ReadOnly { get => _readOnly || DataGridView?.ReadOnly == true; set { if (_readOnly == value) return; Set(ref _readOnly, value); if (value) foreach (var c in Mine) c.IsLocked = false; } }
        private protected virtual IEnumerable<DataGridViewCell> Mine => [];
        /// <summary>One of its cells can be written in. The others stay as they are.</summary>
        internal void Open(DataGridViewCell cell) { if (!_readOnly) return; ReadOnly = false; foreach (var c in Mine) c.IsLocked = c != cell; }
        public virtual bool Frozen { get; set => Set(ref field, value); }
        public virtual bool Visible { get; set { if (field == value) return; field = value; DataGridView?.ShownChanged(this); } } = true;
        public virtual DataGridViewTriState Resizable { get; set => Set(ref field, value); }
        public virtual bool Selected { get => DataGridView?.IsChosen(this) == true; set => DataGridView?.Choose(this, value); }
        public virtual bool Displayed => Visible && DataGridView?.IsHandleCreated == true;
        public override DataGridViewElementStates State => States(Visible, ReadOnly, Selected, Frozen, Resizable != DataGridViewTriState.False, Displayed);
        public virtual object Clone()
        {
            var b = (DataGridViewBand)Activator.CreateInstance(GetType())!;
            if (HasDefaultCellStyle) b.DefaultCellStyle = DefaultCellStyle.Clone();
            (b._readOnly, b.Frozen, b.Resizable, b.Tag, b.ContextMenuStrip) = (_readOnly, Frozen, Resizable, Tag, ContextMenuStrip);
            if (!Visible) b.Visible = false;
            return b;
        }
        public void Dispose() { Dispose(true); GC.SuppressFinalize(this); }
        protected virtual void Dispose(bool disposing) { }
        public override string ToString() => $"{GetType().Name} {{ Index={Index} }}";
    }

    public class DataGridViewColumn : DataGridViewBand, IComponent
    {
        private int _width = 100;
        public DataGridViewColumn() : this(null) { }
        public DataGridViewColumn(DataGridViewCell? cellTemplate) { CellTemplate = cellTemplate; HeaderCell = new(); }

        public virtual DataGridViewCell? CellTemplate { get; set { field = value; value?.OwningColumn = this; } }
        public Type? CellType => CellTemplate?.GetType();
        /// <summary>The cells of the rows that are there already.</summary>
        private protected IEnumerable<T> Cells<T>() where T : DataGridViewCell => DataGridView?.Rows.All.Select(r => r.Cells[Index]).OfType<T>() ?? [];
        private protected override IEnumerable<DataGridViewCell> Mine => Cells<DataGridViewCell>();
        internal DataGridViewCell NewCell() => (DataGridViewCell)(CellTemplate ?? throw new InvalidOperationException("A column needs a cell to make others like it.")).Clone();
        public DataGridViewColumnHeaderCell HeaderCell { get; set { field = value; value.OwningColumn = this; value.DataGridView = DataGridView; Again(); } }
        protected override void OnDataGridViewChanged() { base.OnDataGridViewChanged(); HeaderCell?.DataGridView = DataGridView; }
        public string Name { get; set { field = value ?? ""; Again(); } } = "";
        public string HeaderText { get => HeaderCell.Value as string ?? ""; set => HeaderCell.Value = value; }
        public string ToolTipText { get; set => Set(ref field, value ?? ""); } = "";
        public string DataPropertyName { get; set; } = "";
        public bool IsDataBound => false;
        public Type? ValueType { get; set; }
        public ISite? Site { get; set; }
        public event EventHandler? Disposed;

        /// <summary>One that has the width of what is in it, or a share of the room, is as wide as it is seen.</summary>
        public int Width { get => DataGridView?.WidthOf(this) ?? _width; set { value = Math.Max(value, MinimumWidth); if (_width == value && Fitted == null) return; (_width, Fitted) = (value, null); Again(); DataGridView?.WidthChanged(this); } }
        /// <summary>The width that it has in the table of WPF.</summary>
        internal int Taken { get => _width; set => _width = value; }
        /// <summary>It once got the width of what is in it.</summary>
        internal DataGridViewAutoSizeColumnMode? Fitted;
        public int MinimumWidth { get; set { ArgumentOutOfRangeException.ThrowIfLessThan(value, 2); Set(ref field, value); if (_width < value) Width = value; } } = 5;
        public float FillWeight { get; set { ArgumentOutOfRangeException.ThrowIfNegativeOrZero(value); Set(ref field, value); } } = 100;
        public DataGridViewAutoSizeColumnMode AutoSizeMode { get; set => Set(ref field, value); }
        public DataGridViewAutoSizeColumnMode InheritedAutoSizeMode => AutoSizeMode != DataGridViewAutoSizeColumnMode.NotSet ? AutoSizeMode : (DataGridViewAutoSizeColumnMode)(DataGridView?.AutoSizeColumnsMode ?? DataGridViewAutoSizeColumnsMode.None);
        public int DividerWidth { get; set; }
        internal int? AskedIndex;
        public int DisplayIndex { get => DataGridView?.InOrder.IndexOf(this) ?? AskedIndex ?? -1; set { AskedIndex = value; DataGridView?.MoveTo(this, value); } }
        /// <summary>What stands before a column that does not scroll does not scroll either.</summary>
        public override bool Frozen
        {
            get => base.Frozen;
            set
            {
                base.Frozen = value;
                if (DataGridView is not { } grid) return;
                var at = DisplayIndex;
                foreach (var c in value ? grid.InOrder.Take(at) : grid.InOrder.Skip(at + 1)) if (c.Frozen != value) c.Frozen = value;
            }
        }
        public DataGridViewColumnSortMode SortMode { get; set => Set(ref field, value); }
        public virtual int GetPreferredWidth(DataGridViewAutoSizeColumnMode autoSizeColumnMode, bool fixedHeight) => DataGridView?.Needed(this, autoSizeColumnMode) ?? _width;
        public override DataGridViewCellStyle? InheritedStyle => DataGridView?.StyleOf(this);
        protected override void Dispose(bool disposing) { base.Dispose(disposing); if (disposing) Disposed?.Invoke(this, EventArgs.Empty); }
        public override object Clone()
        {
            var c = (DataGridViewColumn)base.Clone();
            c.CellTemplate = (DataGridViewCell?)CellTemplate?.Clone();
            (c.Name, c.ToolTipText, c.DataPropertyName, c.ValueType) = (Name, ToolTipText, DataPropertyName, ValueType);
            (c._width, c.MinimumWidth, c.FillWeight, c.AutoSizeMode, c.SortMode, c.DividerWidth) = (_width, MinimumWidth, FillWeight, AutoSizeMode, SortMode, DividerWidth);
            c.HeaderCell = (DataGridViewColumnHeaderCell)HeaderCell.Clone();
            c.HeaderText = HeaderText;
            return c;
        }
        public override string ToString() => $"{GetType().Name} {{ Name={Name}, Index={Index} }}";
    }

    public class DataGridViewTextBoxColumn : DataGridViewColumn
    {
        public DataGridViewTextBoxColumn() : base(new DataGridViewTextBoxCell()) => SortMode = DataGridViewColumnSortMode.Automatic;
        private DataGridViewTextBoxCell Cell => (DataGridViewTextBoxCell)CellTemplate!;
        public int MaxInputLength { get => Cell.MaxInputLength; set { Cell.MaxInputLength = value; foreach (var c in Cells<DataGridViewTextBoxCell>()) c.MaxInputLength = value; } }
        public new DataGridViewColumnSortMode SortMode { get => base.SortMode; set => base.SortMode = value; }
    }

    public class DataGridViewButtonColumn : DataGridViewColumn
    {
        public DataGridViewButtonColumn() : base(new DataGridViewButtonCell()) { }
        private DataGridViewButtonCell Cell => (DataGridViewButtonCell)CellTemplate!;
        public string? Text { get; set => Set(ref field, value); }
        public FlatStyle FlatStyle { get => Cell.FlatStyle; set { Cell.FlatStyle = value; foreach (var c in Cells<DataGridViewButtonCell>()) c.FlatStyle = value; } }
        public bool UseColumnTextForButtonValue { get => Cell.UseColumnTextForButtonValue; set { Cell.UseColumnTextForButtonValue = value; foreach (var c in Cells<DataGridViewButtonCell>()) c.UseColumnTextForButtonValue = value; Again(); } }
        public override object Clone() { var c = (DataGridViewButtonColumn)base.Clone(); c.Text = Text; return c; }
    }

    public class DataGridViewLinkColumn : DataGridViewColumn
    {
        public DataGridViewLinkColumn() : base(new DataGridViewLinkCell()) { }
        private DataGridViewLinkCell Cell => (DataGridViewLinkCell)CellTemplate!;
        public string? Text { get; set => Set(ref field, value); }
        public LinkBehavior LinkBehavior { get => Cell.LinkBehavior; set { Cell.LinkBehavior = value; foreach (var c in Cells<DataGridViewLinkCell>()) c.LinkBehavior = value; } }
        public bool TrackVisitedState { get => Cell.TrackVisitedState; set { Cell.TrackVisitedState = value; foreach (var c in Cells<DataGridViewLinkCell>()) c.TrackVisitedState = value; } }
        public bool UseColumnTextForLinkValue { get => Cell.UseColumnTextForLinkValue; set { Cell.UseColumnTextForLinkValue = value; foreach (var c in Cells<DataGridViewLinkCell>()) c.UseColumnTextForLinkValue = value; Again(); } }
        public override object Clone() { var c = (DataGridViewLinkColumn)base.Clone(); c.Text = Text; return c; }
    }

    public class DataGridViewCheckBoxColumn : DataGridViewColumn
    {
        public DataGridViewCheckBoxColumn() : this(false) { }
        public DataGridViewCheckBoxColumn(bool threeState) : base(new DataGridViewCheckBoxCell(threeState)) { }
        private DataGridViewCheckBoxCell Cell => (DataGridViewCheckBoxCell)CellTemplate!;
        private void Each(Action<DataGridViewCheckBoxCell> how) { how(Cell); foreach (var c in Cells<DataGridViewCheckBoxCell>()) how(c); Again(); }
        public bool ThreeState { get => Cell.ThreeState; set => Each(c => c.ThreeState = value); }
        public object? TrueValue { get => Cell.TrueValue; set => Each(c => c.TrueValue = value); }
        public object? FalseValue { get => Cell.FalseValue; set => Each(c => c.FalseValue = value); }
        public object? IndeterminateValue { get => Cell.IndeterminateValue; set => Each(c => c.IndeterminateValue = value); }
        public FlatStyle FlatStyle { get => Cell.FlatStyle; set => Each(c => c.FlatStyle = value); }
    }

    public class DataGridViewImageColumn : DataGridViewColumn
    {
        public DataGridViewImageColumn() : this(false) { }
        public DataGridViewImageColumn(bool valuesAreIcons) : base(new DataGridViewImageCell(valuesAreIcons)) { }
        private DataGridViewImageCell Cell => (DataGridViewImageCell)CellTemplate!;
        /// <summary>What is seen in cells without a picture of their own.</summary>
        public Image? Image { get; set => Set(ref field, value); }
        public Icon? Icon { get; set => Set(ref field, value); }
        public string Description { get => Cell.Description; set => Cell.Description = value; }
        public bool ValuesAreIcons { get => Cell.ValueIsIcon; set => Cell.ValueIsIcon = value; }
        public DataGridViewImageCellLayout ImageLayout { get => Cell.ImageLayout; set { Cell.ImageLayout = value; foreach (var c in Cells<DataGridViewImageCell>()) c.ImageLayout = value; Again(); } }
        public override object Clone() { var c = (DataGridViewImageColumn)base.Clone(); (c.Image, c.Icon) = (Image, Icon); return c; }
    }

    public class DataGridViewComboBoxColumn : DataGridViewColumn
    {
        public DataGridViewComboBoxColumn() : base(new DataGridViewComboBoxCell()) { }
        private DataGridViewComboBoxCell Cell => (DataGridViewComboBoxCell)CellTemplate!;
        private void Each(Action<DataGridViewComboBoxCell> how) { how(Cell); foreach (var c in Cells<DataGridViewComboBoxCell>()) how(c); Again(); }
        public DataGridViewComboBoxCell.ObjectCollection Items => Cell.Items;
        /// <summary>What is in the list of the column is in those of its cells too.</summary>
        internal void ItemsChanged() { foreach (var c in Cells<DataGridViewComboBoxCell>()) c.TakeItems(Cell); Again(); }
        public object? DataSource { get => Cell.DataSource; set => Each(c => c.DataSource = value); }
        public string DisplayMember { get => Cell.DisplayMember; set => Each(c => c.DisplayMember = value); }
        public string ValueMember { get => Cell.ValueMember; set => Each(c => c.ValueMember = value); }
        public DataGridViewComboBoxDisplayStyle DisplayStyle { get => Cell.DisplayStyle; set => Each(c => c.DisplayStyle = value); }
        public bool DisplayStyleForCurrentCellOnly { get => Cell.DisplayStyleForCurrentCellOnly; set => Each(c => c.DisplayStyleForCurrentCellOnly = value); }
        public FlatStyle FlatStyle { get => Cell.FlatStyle; set => Each(c => c.FlatStyle = value); }
        public bool AutoComplete { get => Cell.AutoComplete; set => Each(c => c.AutoComplete = value); }
        public bool Sorted { get => Cell.Sorted; set => Each(c => c.Sorted = value); }
        public int DropDownWidth { get => Cell.DropDownWidth; set => Each(c => c.DropDownWidth = value); }
        public int MaxDropDownItems { get => Cell.MaxDropDownItems; set => Each(c => c.MaxDropDownItems = value); }
    }

    public class DataGridViewRow : DataGridViewBand
    {
        public DataGridViewRow() { Cells = CreateCellsInstance(); HeaderCell = new(); }
        public DataGridViewCellCollection Cells { get; }
        private protected override IEnumerable<DataGridViewCell> Mine => Cells.All;
        protected virtual DataGridViewCellCollection CreateCellsInstance() => new(this);
        public DataGridViewRowHeaderCell HeaderCell { get; set { field = value; value.OwningRow = this; value.DataGridView = DataGridView; Again(); } }
        protected override void OnDataGridViewChanged() { base.OnDataGridViewChanged(); HeaderCell?.DataGridView = DataGridView; Cells?.Own(); }
        public int Height { get; set { value = Math.Max(value, MinimumHeight); if (field == value) return; Set(ref field, value); DataGridView?.HeightChanged(this); } } = 22;
        public int MinimumHeight { get; set { ArgumentOutOfRangeException.ThrowIfLessThan(value, 2); Set(ref field, value); if (Height < value) Height = value; } } = 3;
        public int DividerHeight { get; set; }
        public string ErrorText { get; set => Set(ref field, value ?? ""); } = "";
        public string GetErrorText(int rowIndex) => ErrorText;
        public object? DataBoundItem => null;
        /// <summary>The empty row at the end, where the user begins another one.</summary>
        public bool IsNewRow => DataGridView is { } g && g.NewRow == this;
        public override bool Visible { get => base.Visible; set { if (!value && IsNewRow) throw new InvalidOperationException("Uncommitted new row cannot be made invisible."); base.Visible = value; } }
        public override DataGridViewCellStyle? InheritedStyle => DataGridView?.StyleOf(this);
        public virtual DataGridViewElementStates GetState(int rowIndex) => State;
        public void CreateCells(DataGridView dataGridView)
        {
            ArgumentNullException.ThrowIfNull(dataGridView);
            if (DataGridView != null) throw new InvalidOperationException("The row stands in a table already.");
            Cells.Clear();
            foreach (DataGridViewColumn c in dataGridView.Columns) Cells.Add(c.NewCell());
        }
        public void CreateCells(DataGridView dataGridView, params object?[] values) { CreateCells(dataGridView); SetValues(values); }
        public bool SetValues(params object?[] values)
        {
            ArgumentNullException.ThrowIfNull(values);
            for (var i = 0; i < Math.Min(values.Length, Cells.Count); i++) Cells[i].Value = values[i];
            return values.Length <= Cells.Count;
        }
        public override object Clone()
        {
            var r = (DataGridViewRow)base.Clone();
            (r.MinimumHeight, r.Height, r.ErrorText, r.DividerHeight) = (MinimumHeight, Height, ErrorText, DividerHeight);
            r.HeaderCell = (DataGridViewRowHeaderCell)HeaderCell.Clone();
            foreach (DataGridViewCell c in Cells) r.Cells.Add((DataGridViewCell)c.Clone());
            return r;
        }
    }

    // The lists.

    /// <summary>What the lists of a table have in common. What has the type of its things in its signature stands in the classes made of it.</summary>
    public abstract class TableItems<T> : BaseCollection, IList where T : class
    {
        private protected TableItems(IEnumerable<T> of) : base(new List<T>(of)) { }
        internal List<T> All => (List<T>)Inner;
        private protected virtual void Put(int index, T item) => throw new NotSupportedException();
        private protected virtual void Take(int index) => throw new NotSupportedException();
        private protected virtual void Change(int index, T item) => throw new NotSupportedException();
        public event CollectionChangeEventHandler? CollectionChanged;
        private protected void Say(CollectionChangeAction action, object? what) => CollectionChanged?.Invoke(this, new(action, what));
        bool IList.IsFixedSize => false;
        object? IList.this[int index] { get => All[index]; set => Change(index, (T)value!); }
        int IList.Add(object? value) { Put(All.Count, (T)value!); return All.IndexOf((T)value!); }
        void IList.Clear() { while (All.Count > 0) Take(All.Count - 1); }
        bool IList.Contains(object? value) => value is T i && All.Contains(i);
        int IList.IndexOf(object? value) => value is T i ? All.IndexOf(i) : -1;
        void IList.Insert(int index, object? value) => Put(index, (T)value!);
        void IList.Remove(object? value) { if (value is T i && All.IndexOf(i) is var at and >= 0) Take(at); }
        void IList.RemoveAt(int index) => Take(index);
    }

    public class DataGridViewCellCollection(DataGridViewRow dataGridViewRow) : TableItems<DataGridViewCell>([])
    {
        /// <summary>Tells each cell where it stands. A row that is in no table has no columns.</summary>
        internal void Own()
        {
            var grid = dataGridViewRow.DataGridView;
            for (var i = 0; i < All.Count; i++) (All[i].OwningRow, All[i].OwningColumn, All[i].DataGridView) = (dataGridViewRow, grid != null && i < grid.Columns.Count ? grid.Columns[i] : null, grid);
        }
        internal void Set(int index, DataGridViewCell cell) { All.Insert(index, cell); Own(); }
        internal void Drop(int index) { var c = All[index]; All.RemoveAt(index); (c.OwningRow, c.OwningColumn, c.DataGridView) = (null, null, null); Own(); }
        private void Free() { if (dataGridViewRow.DataGridView != null) throw new InvalidOperationException("The cells of a row that stands in a table come and go with its columns."); }
        private protected override void Put(int index, DataGridViewCell item)
        {
            Free();
            if (item.OwningRow != null) throw new InvalidOperationException("The cell stands in a row already.");
            Set(index, item);
            Say(CollectionChangeAction.Add, item);
        }
        private protected override void Take(int index) { Free(); var c = All[index]; Drop(index); Say(CollectionChangeAction.Remove, c); }
        private protected override void Change(int index, DataGridViewCell item)
        {
            ArgumentNullException.ThrowIfNull(item);
            var was = All[index];
            if (was == item) return;
            if (item.OwningRow != null) throw new InvalidOperationException("The cell stands in a row already.");
            All[index] = item;
            (was.OwningRow, was.OwningColumn) = (null, null);
            Own();
            dataGridViewRow.DataGridView?.Changed(was, item);
            was.DataGridView = null;
            Say(CollectionChangeAction.Refresh, item);
        }
        private int At(string name) => dataGridViewRow.DataGridView?.Columns.All.FindIndex(c => string.Equals(c.Name, name, StringComparison.OrdinalIgnoreCase)) is int i and >= 0 ? i : throw new ArgumentException($"Column named {name} cannot be found.", "columnName");
        public DataGridViewCell this[int index] { get => All[index]; set => Change(index, value); }
        public DataGridViewCell this[string columnName] { get => All[At(columnName)]; set => Change(At(columnName), value); }
        public virtual int Add(DataGridViewCell dataGridViewCell) { Put(Count, dataGridViewCell); return Count - 1; }
        public virtual void AddRange(params DataGridViewCell[] dataGridViewCells) { foreach (var c in dataGridViewCells) Add(c); }
        public virtual void Insert(int index, DataGridViewCell dataGridViewCell) => Put(index, dataGridViewCell);
        public virtual void Remove(DataGridViewCell cell) { if (IndexOf(cell) is var i and >= 0) Take(i); else throw new ArgumentException("The cell is not in this row.", nameof(cell)); }
        public virtual void RemoveAt(int index) => Take(index);
        public virtual void Clear() { Free(); while (All.Count > 0) Drop(All.Count - 1); }
        public virtual bool Contains(DataGridViewCell dataGridViewCell) => All.Contains(dataGridViewCell);
        public int IndexOf(DataGridViewCell dataGridViewCell) => All.IndexOf(dataGridViewCell);
        public void CopyTo(DataGridViewCell[] array, int index) => All.CopyTo(array, index);
    }

    public class DataGridViewColumnCollection(DataGridView dataGridView) : TableItems<DataGridViewColumn>([])
    {
        protected DataGridView DataGridView => dataGridView;
        private void Number() { for (var i = 0; i < All.Count; i++) All[i].Index = i; }
        private protected override void Put(int index, DataGridViewColumn item)
        {
            ArgumentNullException.ThrowIfNull(item);
            if (item.DataGridView != null) throw new InvalidOperationException("Provided column already belongs to the DataGridView control.");
            if (item.CellTemplate == null) throw new InvalidOperationException("Column cannot be added because its CellType property is null.");
            if (index < 0 || index > Count) throw new ArgumentOutOfRangeException(nameof(index), $"There is no place {index} for a column.");
            dataGridView.Came(item, index < Count, () => { All.Insert(index, item); Number(); item.DataGridView = dataGridView; });
            Say(CollectionChangeAction.Add, item);
        }
        private protected override void Take(int index)
        {
            var c = All[index];
            dataGridView.Goes(c, () => { All.RemoveAt(index); Number(); (c.Index, c.DataGridView) = (-1, null); });
            Say(CollectionChangeAction.Remove, c);
        }
        public DataGridViewColumn this[int index] => All[index];
        public DataGridViewColumn? this[string columnName] => All.Find(c => string.Equals(c.Name, columnName, StringComparison.OrdinalIgnoreCase));
        public virtual int Add(DataGridViewColumn dataGridViewColumn) { Put(Count, dataGridViewColumn); return dataGridViewColumn.Index; }
        public virtual int Add(string? columnName, string? headerText) => Add(new DataGridViewTextBoxColumn { Name = columnName ?? "", HeaderText = headerText ?? "" });
        public virtual void AddRange(params DataGridViewColumn[] dataGridViewColumns) { foreach (var c in dataGridViewColumns) Add(c); }
        public virtual void Insert(int columnIndex, DataGridViewColumn dataGridViewColumn) => Put(columnIndex, dataGridViewColumn);
        public virtual void Remove(DataGridViewColumn dataGridViewColumn) { if (IndexOf(dataGridViewColumn) is var i and >= 0) Take(i); else throw new ArgumentException("The column is not in this table.", nameof(dataGridViewColumn)); }
        public virtual void Remove(string columnName) => Remove(this[columnName] ?? throw new ArgumentException($"Column named {columnName} cannot be found.", nameof(columnName)));
        public virtual void RemoveAt(int index) => Take(index);
        public virtual void Clear()
        {
            if (Count == 0) return;
            DataGridViewColumn[] all = [.. All];
            dataGridView.AllGo(all, () => { All.Clear(); foreach (var c in all) (c.Index, c.DataGridView) = (-1, null); });
            Say(CollectionChangeAction.Refresh, null);
        }
        public virtual bool Contains(DataGridViewColumn dataGridViewColumn) => All.Contains(dataGridViewColumn);
        public virtual bool Contains(string columnName) => this[columnName] != null;
        public int IndexOf(DataGridViewColumn dataGridViewColumn) => All.IndexOf(dataGridViewColumn);
        public void CopyTo(DataGridViewColumn[] array, int index) => All.CopyTo(array, index);

        private IEnumerable<DataGridViewColumn> Like(DataGridViewElementStates with, DataGridViewElementStates without = 0) => dataGridView.InOrder.Where(c => (c.State & with) == with && (c.State & without) == 0);
        public int GetColumnCount(DataGridViewElementStates includeFilter) => Like(includeFilter).Count();
        public int GetColumnsWidth(DataGridViewElementStates includeFilter) => Like(includeFilter).Sum(c => c.Width);
        public DataGridViewColumn? GetFirstColumn(DataGridViewElementStates includeFilter) => Like(includeFilter).FirstOrDefault();
        public DataGridViewColumn? GetFirstColumn(DataGridViewElementStates includeFilter, DataGridViewElementStates excludeFilter) => Like(includeFilter, excludeFilter).FirstOrDefault();
        public DataGridViewColumn? GetLastColumn(DataGridViewElementStates includeFilter, DataGridViewElementStates excludeFilter) => Like(includeFilter, excludeFilter).LastOrDefault();
        public DataGridViewColumn? GetNextColumn(DataGridViewColumn dataGridViewColumnStart, DataGridViewElementStates includeFilter, DataGridViewElementStates excludeFilter) => Like(includeFilter, excludeFilter).FirstOrDefault(c => c.DisplayIndex > dataGridViewColumnStart.DisplayIndex);
        public DataGridViewColumn? GetPreviousColumn(DataGridViewColumn dataGridViewColumnStart, DataGridViewElementStates includeFilter, DataGridViewElementStates excludeFilter) => Like(includeFilter, excludeFilter).LastOrDefault(c => c.DisplayIndex < dataGridViewColumnStart.DisplayIndex);
    }

    public class DataGridViewRowCollection(DataGridView dataGridView) : IList
    {
        internal List<DataGridViewRow> All { get; } = [];
        protected DataGridView DataGridView => dataGridView;
        public event CollectionChangeEventHandler? CollectionChanged;
        protected virtual void OnCollectionChanged(CollectionChangeEventArgs e) => CollectionChanged?.Invoke(this, e);
        /// <summary>Behind the last row, but before the empty one of the user.</summary>
        private int End => dataGridView.NewRow is { } n ? n.Index : All.Count;
        private void Number() { for (var i = 0; i < All.Count; i++) All[i].Index = i; }

        internal void Put(int at, IReadOnlyCollection<DataGridViewRow> rows, bool isNew = false)
        {
            if (dataGridView.Columns.Count == 0) throw new InvalidOperationException("No row can be added to a DataGridView control that does not have columns. Columns must be added first.");
            if (at < 0 || at > All.Count) throw new ArgumentOutOfRangeException(nameof(at), $"There is no row {at}.");
            if (!isNew && at > End) throw new InvalidOperationException("No row can be inserted after the uncommitted new row.");
            foreach (var r in rows)
            {
                ArgumentNullException.ThrowIfNull(r, nameof(rows));
                if (r.DataGridView != null) throw new InvalidOperationException("Row provided already belongs to a DataGridView control.");
                if (r.Cells.Count > dataGridView.Columns.Count) throw new ArgumentException("The row has more cells than the table has columns.", nameof(rows));
                for (var i = r.Cells.Count; i < dataGridView.Columns.Count; i++) r.Cells.Add(dataGridView.Columns[i].NewCell());
            }
            dataGridView.Came(at, rows.Count, isNew, () =>
            {
                All.InsertRange(at, rows);
                Number();
                foreach (var r in rows) r.DataGridView = dataGridView;
            });
            OnCollectionChanged(new(rows.Count == 1 ? CollectionChangeAction.Add : CollectionChangeAction.Refresh, rows.Count == 1 ? rows.First() : null));
        }
        internal void Take(int at, int count)
        {
            var rows = All.GetRange(at, count);
            if (rows.Exists(r => r.IsNewRow)) throw new InvalidOperationException("Uncommitted new row cannot be deleted.");
            dataGridView.Goes(at, rows, () =>
            {
                All.RemoveRange(at, count);
                Number();
                foreach (var r in rows) (r.Index, r.DataGridView) = (-1, null);
            });
            OnCollectionChanged(new(count == 1 ? CollectionChangeAction.Remove : CollectionChangeAction.Refresh, count == 1 ? rows[0] : null));
        }
        /// <summary>Puts them in another order.</summary>
        internal void Order(IEnumerable<DataGridViewRow> rows) { DataGridViewRow[] now = [.. rows]; All.Clear(); All.AddRange(now); Number(); }

        public int Count => All.Count;
        public DataGridViewRow this[int index] => index >= 0 && index < All.Count ? All[index] : throw new ArgumentOutOfRangeException(nameof(index), $"There is no row {index}.");
        public DataGridViewRow SharedRow(int rowIndex) => this[rowIndex];
        public virtual int Add() => Add(1);
        public virtual int Add(int count) { ArgumentOutOfRangeException.ThrowIfNegativeOrZero(count); var at = End; Insert(at, count); return at + count - 1; }
        public virtual int Add(params object?[] values) { var at = End; Insert(at, values); return at; }
        public virtual int Add(DataGridViewRow dataGridViewRow) { var at = End; Insert(at, dataGridViewRow); return at; }
        public virtual int AddCopy(int indexSource) => AddCopies(indexSource, 1);
        public virtual int AddCopies(int indexSource, int count) { var at = End; InsertCopies(indexSource, at, count); return at + count - 1; }
        public virtual void AddRange(params DataGridViewRow[] dataGridViewRows) => Put(End, dataGridViewRows);
        public virtual void Insert(int rowIndex, int count) => Put(rowIndex, [.. Enumerable.Range(0, count).Select(_ => dataGridView.Another())]);
        public virtual void Insert(int rowIndex, params object?[] values) { ArgumentNullException.ThrowIfNull(values); var r = dataGridView.Another(); r.SetValues(values); Put(rowIndex, [r]); }
        public virtual void Insert(int rowIndex, DataGridViewRow dataGridViewRow) => Put(rowIndex, [dataGridViewRow]);
        public virtual void InsertCopy(int indexSource, int indexDestination) => InsertCopies(indexSource, indexDestination, 1);
        public virtual void InsertCopies(int indexSource, int indexDestination, int count) { var of = this[indexSource]; Put(indexDestination, [.. Enumerable.Range(0, count).Select(_ => (DataGridViewRow)of.Clone())]); }
        public virtual void InsertRange(int rowIndex, params DataGridViewRow[] dataGridViewRows) => Put(rowIndex, dataGridViewRows);
        public virtual void Remove(DataGridViewRow dataGridViewRow) => RemoveAt(IndexOf(dataGridViewRow) is var i and >= 0 ? i : throw new ArgumentException("The row is not in this table.", nameof(dataGridViewRow)));
        public virtual void RemoveAt(int index) { _ = this[index]; Take(index, 1); }
        /// <summary>If the user may add rows, there is an empty one again afterwards.</summary>
        public virtual void Clear() => dataGridView.ClearRows();
        public virtual bool Contains(DataGridViewRow dataGridViewRow) => All.Contains(dataGridViewRow);
        public int IndexOf(DataGridViewRow dataGridViewRow) => All.IndexOf(dataGridViewRow);
        public void CopyTo(DataGridViewRow[] array, int index) => All.CopyTo(array, index);
        public void CopyTo(Array array, int index) => ((ICollection)All).CopyTo(array, index);
        public IEnumerator GetEnumerator() => All.GetEnumerator();

        private int Find(int from, int step, DataGridViewElementStates with, DataGridViewElementStates without = 0)
        {
            for (var i = from; i >= 0 && i < All.Count; i += step) if (All[i].State is var s && (s & with) == with && (s & without) == 0) return i;
            return -1;
        }
        public int GetFirstRow(DataGridViewElementStates includeFilter) => Find(0, 1, includeFilter);
        public int GetFirstRow(DataGridViewElementStates includeFilter, DataGridViewElementStates excludeFilter) => Find(0, 1, includeFilter, excludeFilter);
        public int GetLastRow(DataGridViewElementStates includeFilter) => Find(All.Count - 1, -1, includeFilter);
        public int GetNextRow(int indexStart, DataGridViewElementStates includeFilter) => Find(indexStart + 1, 1, includeFilter);
        public int GetNextRow(int indexStart, DataGridViewElementStates includeFilter, DataGridViewElementStates excludeFilter) => Find(indexStart + 1, 1, includeFilter, excludeFilter);
        public int GetPreviousRow(int indexStart, DataGridViewElementStates includeFilter) => Find(indexStart - 1, -1, includeFilter);
        public int GetPreviousRow(int indexStart, DataGridViewElementStates includeFilter, DataGridViewElementStates excludeFilter) => Find(indexStart - 1, -1, includeFilter, excludeFilter);
        public int GetRowCount(DataGridViewElementStates includeFilter) => All.Count(r => (r.State & includeFilter) == includeFilter);
        public int GetRowsHeight(DataGridViewElementStates includeFilter) => All.Where(r => (r.State & includeFilter) == includeFilter).Sum(r => r.Height);
        public virtual DataGridViewElementStates GetRowState(int rowIndex) => this[rowIndex].State;

        bool ICollection.IsSynchronized => false;
        object ICollection.SyncRoot => this;
        bool IList.IsFixedSize => false;
        bool IList.IsReadOnly => false;
        object? IList.this[int index] { get => this[index]; set => throw new NotSupportedException(); }
        int IList.Add(object? value) => Add((DataGridViewRow)value!);
        bool IList.Contains(object? value) => value is DataGridViewRow r && Contains(r);
        int IList.IndexOf(object? value) => value is DataGridViewRow r ? IndexOf(r) : -1;
        void IList.Insert(int index, object? value) => Insert(index, (DataGridViewRow)value!);
        void IList.Remove(object? value) => Remove((DataGridViewRow)value!);
    }

    public class DataGridViewSelectedCellCollection : TableItems<DataGridViewCell>
    {
        internal DataGridViewSelectedCellCollection(IEnumerable<DataGridViewCell> all) : base(all) { }
        public DataGridViewCell this[int index] => All[index];
        public bool Contains(DataGridViewCell dataGridViewCell) => All.Contains(dataGridViewCell);
        public void CopyTo(DataGridViewCell[] array, int index) => All.CopyTo(array, index);
    }
    public class DataGridViewSelectedRowCollection : TableItems<DataGridViewRow>
    {
        internal DataGridViewSelectedRowCollection(IEnumerable<DataGridViewRow> all) : base(all) { }
        public DataGridViewRow this[int index] => All[index];
        public bool Contains(DataGridViewRow dataGridViewRow) => All.Contains(dataGridViewRow);
        public void CopyTo(DataGridViewRow[] array, int index) => All.CopyTo(array, index);
    }
    public class DataGridViewSelectedColumnCollection : TableItems<DataGridViewColumn>
    {
        internal DataGridViewSelectedColumnCollection(IEnumerable<DataGridViewColumn> all) : base(all) { }
        public DataGridViewColumn this[int index] => All[index];
        public bool Contains(DataGridViewColumn dataGridViewColumn) => All.Contains(dataGridViewColumn);
        public void CopyTo(DataGridViewColumn[] array, int index) => All.CopyTo(array, index);
    }
}

namespace System.Windows.Forms
{
    using System.ComponentModel;
    using System.Drawing;
    using Color = System.Drawing.Color;

    // The small things of the table, with the numbers that compiled code has for them.

    public enum DataGridViewAdvancedCellBorderStyle { NotSet = 0, None = 1, Single = 2, Inset = 3, InsetDouble = 4, Outset = 5, OutsetDouble = 6, OutsetPartial = 7 }
    public enum DataGridViewAutoSizeColumnMode { NotSet = 0, None = 1, ColumnHeader = 2, AllCellsExceptHeader = 4, AllCells = 6, DisplayedCellsExceptHeader = 8, DisplayedCells = 10, Fill = 16 }
    public enum DataGridViewAutoSizeColumnsMode { None = 1, ColumnHeader = 2, AllCellsExceptHeader = 4, AllCells = 6, DisplayedCellsExceptHeader = 8, DisplayedCells = 10, Fill = 16 }
    public enum DataGridViewAutoSizeRowMode { RowHeader = 1, AllCellsExceptHeader = 2, AllCells = 3 }
    public enum DataGridViewAutoSizeRowsMode { None = 0, AllHeaders = 5, AllCellsExceptHeaders = 6, AllCells = 7, DisplayedHeaders = 9, DisplayedCellsExceptHeaders = 10, DisplayedCells = 11 }
    public enum DataGridViewCellBorderStyle { Custom = 0, Single = 1, Raised = 2, Sunken = 3, None = 4, SingleVertical = 5, RaisedVertical = 6, SunkenVertical = 7, SingleHorizontal = 8, RaisedHorizontal = 9, SunkenHorizontal = 10 }
    [Flags] public enum DataGridViewCellStyleScopes { None = 0, Cell = 1, Column = 2, Row = 4, DataGridView = 8, ColumnHeaders = 16, RowHeaders = 32, Rows = 64, AlternatingRows = 128 }
    public enum DataGridViewClipboardCopyMode { Disable = 0, EnableWithAutoHeaderText = 1, EnableWithoutHeaderText = 2, EnableAlwaysIncludeHeaderText = 3 }
    public enum DataGridViewColumnHeadersHeightSizeMode { EnableResizing = 0, DisableResizing = 1, AutoSize = 2 }
    public enum DataGridViewColumnSortMode { NotSortable = 0, Automatic = 1, Programmatic = 2 }
    public enum DataGridViewComboBoxDisplayStyle { ComboBox = 0, DropDownButton = 1, Nothing = 2 }
    public enum DataGridViewContentAlignment { NotSet = 0, TopLeft = 1, TopCenter = 2, TopRight = 4, MiddleLeft = 16, MiddleCenter = 32, MiddleRight = 64, BottomLeft = 256, BottomCenter = 512, BottomRight = 1024 }
    [Flags] public enum DataGridViewDataErrorContexts { Formatting = 1, Display = 2, PreferredSize = 4, RowDeletion = 8, Parsing = 256, Commit = 512, InitialValueRestoration = 1024, LeaveControl = 2048, CurrentCellChange = 4096, Scroll = 8192, ClipboardContent = 16384 }
    public enum DataGridViewEditMode { EditOnEnter = 0, EditOnKeystroke = 1, EditOnKeystrokeOrF2 = 2, EditOnF2 = 3, EditProgrammatically = 4 }
    [Flags] public enum DataGridViewElementStates { None = 0, Displayed = 1, Frozen = 2, ReadOnly = 4, Resizable = 8, ResizableSet = 16, Selected = 32, Visible = 64 }
    public enum DataGridViewHeaderBorderStyle { Custom = 0, Single = 1, Raised = 2, Sunken = 3, None = 4 }
    public enum DataGridViewHitTestType { None = 0, Cell = 1, ColumnHeader = 2, RowHeader = 3, TopLeftHeader = 4, HorizontalScrollBar = 5, VerticalScrollBar = 6 }
    public enum DataGridViewImageCellLayout { NotSet = 0, Normal = 1, Stretch = 2, Zoom = 3 }
    [Flags] public enum DataGridViewPaintParts { None = 0, Background = 1, Border = 2, ContentBackground = 4, ContentForeground = 8, ErrorIcon = 16, Focus = 32, SelectionBackground = 64, All = 127 }
    public enum DataGridViewRowHeadersWidthSizeMode { EnableResizing = 0, DisableResizing = 1, AutoSizeToAllHeaders = 2, AutoSizeToDisplayedHeaders = 3, AutoSizeToFirstHeader = 4 }
    public enum DataGridViewSelectionMode { CellSelect = 0, FullRowSelect = 1, FullColumnSelect = 2, RowHeaderSelect = 3, ColumnHeaderSelect = 4 }
    public enum DataGridViewTriState { NotSet = 0, True = 1, False = 2 }
    public enum LinkBehavior { SystemDefault = 0, AlwaysUnderline = 1, HoverUnderline = 2, NeverUnderline = 3 }

    /// <summary>What lines the four edges of a cell have.</summary>
    public sealed class DataGridViewAdvancedBorderStyle : ICloneable
    {
        public DataGridViewAdvancedCellBorderStyle All { get => Top == Left && Top == Right && Top == Bottom ? Top : DataGridViewAdvancedCellBorderStyle.NotSet; set => Top = Left = Right = Bottom = value; }
        public DataGridViewAdvancedCellBorderStyle Top { get; set; } = DataGridViewAdvancedCellBorderStyle.None;
        public DataGridViewAdvancedCellBorderStyle Left { get; set; } = DataGridViewAdvancedCellBorderStyle.None;
        public DataGridViewAdvancedCellBorderStyle Right { get; set; } = DataGridViewAdvancedCellBorderStyle.None;
        public DataGridViewAdvancedCellBorderStyle Bottom { get; set; } = DataGridViewAdvancedCellBorderStyle.None;
        object ICloneable.Clone() => MemberwiseClone();
        public override bool Equals(object? other) => other is DataGridViewAdvancedBorderStyle o && (Top, Left, Right, Bottom) == (o.Top, o.Left, o.Right, o.Bottom);
        public override int GetHashCode() => (Top, Left, Right, Bottom).GetHashCode();
        public override string ToString() => $"DataGridViewAdvancedBorderStyle {{ All={All}, Left={Left}, Right={Right}, Top={Top}, Bottom={Bottom} }}";
    }

    /// <summary>How cells look. What is not given here comes from the row, the column or the table.</summary>
    public class DataGridViewCellStyle : ICloneable
    {
        private string? _format;
        private (bool IsGiven, object? Value) _null, _sourceNull;
        /// <summary>One style can stand in several places.</summary>
        internal event Action? Changed;

        public DataGridViewCellStyle() { }
        public DataGridViewCellStyle(DataGridViewCellStyle dataGridViewCellStyle) { ArgumentNullException.ThrowIfNull(dataGridViewCellStyle); ApplyStyle(dataGridViewCellStyle); Tag = dataGridViewCellStyle.Tag; }

        private void Set<T>(ref T field, T value) { if (EqualityComparer<T>.Default.Equals(field, value)) return; field = value; Changed?.Invoke(); }
        public DataGridViewContentAlignment Alignment { get; set => Set(ref field, value); }
        public Color BackColor { get; set => Set(ref field, value); }
        public Color ForeColor { get; set => Set(ref field, value); }
        public Color SelectionBackColor { get; set => Set(ref field, value); }
        public Color SelectionForeColor { get; set => Set(ref field, value); }
        public Font? Font { get; set => Set(ref field, value); }
        public string Format { get => _format ?? ""; set => Set(ref _format, value); }
        public IFormatProvider FormatProvider { get => field ?? CultureInfo.CurrentCulture; set { field = value; Changed?.Invoke(); } }
        public object? NullValue { get => _null.IsGiven ? _null.Value : ""; set => Set(ref _null, (true, value)); }
        public object? DataSourceNullValue { get => _sourceNull.IsGiven ? _sourceNull.Value : DBNull.Value; set => Set(ref _sourceNull, (true, value)); }
        public Padding Padding { get; set => Set(ref field, value); }
        public DataGridViewTriState WrapMode { get; set => Set(ref field, value); }
        public object? Tag { get; set; }
        public bool IsNullValueDefault => !_null.IsGiven || _null.Value is "";
        public bool IsDataSourceNullValueDefault => !_sourceNull.IsGiven || _sourceNull.Value == DBNull.Value;
        public bool IsFormatProviderDefault => ReferenceEquals(FormatProvider, CultureInfo.CurrentCulture);

        /// <summary>Takes from another style what is given there.</summary>
        public virtual void ApplyStyle(DataGridViewCellStyle dataGridViewCellStyle)
        {
            var s = dataGridViewCellStyle;
            ArgumentNullException.ThrowIfNull(s, nameof(dataGridViewCellStyle));
            if (s.Alignment != DataGridViewContentAlignment.NotSet) Alignment = s.Alignment;
            if (!s.BackColor.IsEmpty) BackColor = s.BackColor;
            if (!s.ForeColor.IsEmpty) ForeColor = s.ForeColor;
            if (!s.SelectionBackColor.IsEmpty) SelectionBackColor = s.SelectionBackColor;
            if (!s.SelectionForeColor.IsEmpty) SelectionForeColor = s.SelectionForeColor;
            if (s.Font != null) Font = s.Font;
            if (!string.IsNullOrEmpty(s._format)) Format = s._format;
            if (!s.IsFormatProviderDefault) FormatProvider = s.FormatProvider;
            if (s._null.IsGiven) NullValue = s.NullValue;
            if (s._sourceNull.IsGiven) DataSourceNullValue = s.DataSourceNullValue;
            if (s.Padding != Padding.Empty) Padding = s.Padding;
            if (s.WrapMode != DataGridViewTriState.NotSet) WrapMode = s.WrapMode;
            if (s.Tag != null) Tag = s.Tag;
        }
        public virtual DataGridViewCellStyle Clone() => new(this);
        object ICloneable.Clone() => Clone();
        private (object?, object?, object?, object?) All => ((Alignment, BackColor, ForeColor, SelectionBackColor, SelectionForeColor), (Font, Format), (NullValue, DataSourceNullValue), (Padding, WrapMode, Tag));
        public override bool Equals(object? o) => o is DataGridViewCellStyle s && All.Equals(s.All);
        public override int GetHashCode() => All.GetHashCode();
        public override string ToString() => $"DataGridViewCellStyle {{ BackColor={BackColor}, ForeColor={ForeColor}, Alignment={Alignment}, Format={Format} }}";
    }

    // What its events tell.

    public class ConvertEventArgs(object? value, Type? desiredType) : EventArgs
    {
        public object? Value { get; set; } = value;
        public Type? DesiredType => desiredType;
    }
    public class QuestionEventArgs(bool response) : EventArgs { public QuestionEventArgs() : this(false) { } public bool Response { get; set; } = response; }
    public class DataGridViewCellEventArgs(int columnIndex, int rowIndex) : EventArgs { public int ColumnIndex => columnIndex; public int RowIndex => rowIndex; }
    public class DataGridViewCellCancelEventArgs(int columnIndex, int rowIndex) : CancelEventArgs { public int ColumnIndex => columnIndex; public int RowIndex => rowIndex; }
    public class DataGridViewCellMouseEventArgs(int columnIndex, int rowIndex, int localX, int localY, MouseEventArgs e) : MouseEventArgs(e.Button, e.Clicks, localX, localY, e.Delta) { public int ColumnIndex => columnIndex; public int RowIndex => rowIndex; }
    public class DataGridViewCellValueEventArgs(int columnIndex, int rowIndex) : EventArgs { public int ColumnIndex => columnIndex; public int RowIndex => rowIndex; public object? Value { get; set; } }
    public class DataGridViewCellValidatingEventArgs : CancelEventArgs
    {
        internal DataGridViewCellValidatingEventArgs(int column, int row, object? shown) => (ColumnIndex, RowIndex, FormattedValue) = (column, row, shown);
        public int ColumnIndex { get; }
        public int RowIndex { get; }
        public object? FormattedValue { get; }
    }
    public class DataGridViewCellFormattingEventArgs(int columnIndex, int rowIndex, object? value, Type? desiredType, DataGridViewCellStyle? cellStyle) : ConvertEventArgs(value, desiredType)
    {
        public int ColumnIndex => columnIndex;
        public int RowIndex => rowIndex;
        public DataGridViewCellStyle? CellStyle { get; set; } = cellStyle;
        public bool FormattingApplied { get; set; }
    }
    public class DataGridViewCellParsingEventArgs(int rowIndex, int columnIndex, object? value, Type? desiredType, DataGridViewCellStyle? inheritedCellStyle) : ConvertEventArgs(value, desiredType)
    {
        public int RowIndex => rowIndex;
        public int ColumnIndex => columnIndex;
        public DataGridViewCellStyle? InheritedCellStyle { get; set; } = inheritedCellStyle;
        public bool ParsingApplied { get; set; }
    }
    public class DataGridViewCellPaintingEventArgs(DataGridView dataGridView, Graphics graphics, Rectangle clipBounds, Rectangle cellBounds, int rowIndex, int columnIndex, DataGridViewElementStates cellState, object? value, object? formattedValue,
        string? errorText, DataGridViewCellStyle cellStyle, DataGridViewAdvancedBorderStyle? advancedBorderStyle, DataGridViewPaintParts paintParts) : HandledEventArgs
    {
        public Graphics Graphics => graphics;
        public Rectangle ClipBounds => clipBounds;
        public Rectangle CellBounds => cellBounds;
        public int RowIndex => rowIndex;
        public int ColumnIndex => columnIndex;
        public DataGridViewElementStates State => cellState;
        public object? Value => value;
        public object? FormattedValue => formattedValue;
        public string? ErrorText => errorText;
        public DataGridViewCellStyle CellStyle => cellStyle;
        public DataGridViewAdvancedBorderStyle? AdvancedBorderStyle => advancedBorderStyle;
        public DataGridViewPaintParts PaintParts => paintParts;
        public void Paint(Rectangle clipBounds, DataGridViewPaintParts paintParts) => dataGridView.CellAt(columnIndex, rowIndex)?.PaintOn(this, clipBounds, paintParts);
        public void PaintBackground(Rectangle clipBounds, bool cellsPaintSelectionBackground) => Paint(clipBounds, DataGridViewPaintParts.Background | DataGridViewPaintParts.Border | (cellsPaintSelectionBackground ? DataGridViewPaintParts.SelectionBackground : 0));
        public void PaintContent(Rectangle clipBounds) => Paint(clipBounds, DataGridViewPaintParts.ContentBackground | DataGridViewPaintParts.ContentForeground | DataGridViewPaintParts.ErrorIcon);
    }
    public class DataGridViewCellStateChangedEventArgs(DataGridViewCell dataGridViewCell, DataGridViewElementStates stateChanged) : EventArgs { public DataGridViewCell Cell => dataGridViewCell; public DataGridViewElementStates StateChanged => stateChanged; }
    public class DataGridViewCellStyleContentChangedEventArgs : EventArgs
    {
        internal DataGridViewCellStyleContentChangedEventArgs(DataGridViewCellStyle style, DataGridViewCellStyleScopes where) => (CellStyle, CellStyleScope) = (style, where);
        public DataGridViewCellStyle CellStyle { get; }
        public DataGridViewCellStyleScopes CellStyleScope { get; }
    }
    public class DataGridViewCellErrorTextNeededEventArgs : DataGridViewCellEventArgs { internal DataGridViewCellErrorTextNeededEventArgs(int column, int row, string text) : base(column, row) => ErrorText = text; public string ErrorText { get; set; } }
    public class DataGridViewCellToolTipTextNeededEventArgs : DataGridViewCellEventArgs { internal DataGridViewCellToolTipTextNeededEventArgs(int column, int row, string text) : base(column, row) => ToolTipText = text; public string ToolTipText { get; set; } }
    public class DataGridViewCellContextMenuStripNeededEventArgs(int columnIndex, int rowIndex) : DataGridViewCellEventArgs(columnIndex, rowIndex) { public ContextMenuStrip? ContextMenuStrip { get; set; } }
    public class DataGridViewDataErrorEventArgs(Exception? exception, int columnIndex, int rowIndex, DataGridViewDataErrorContexts context) : DataGridViewCellCancelEventArgs(columnIndex, rowIndex)
    {
        public Exception? Exception => exception;
        public DataGridViewDataErrorContexts Context => context;
        public bool ThrowException { get; set; }
    }
    public class DataGridViewEditingControlShowingEventArgs(Control control, DataGridViewCellStyle cellStyle) : EventArgs { public Control Control => control; public DataGridViewCellStyle CellStyle { get; set; } = cellStyle; }
    public class DataGridViewColumnEventArgs(DataGridViewColumn dataGridViewColumn) : EventArgs { public DataGridViewColumn Column => dataGridViewColumn; }
    public class DataGridViewColumnStateChangedEventArgs(DataGridViewColumn dataGridViewColumn, DataGridViewElementStates stateChanged) : EventArgs { public DataGridViewColumn Column => dataGridViewColumn; public DataGridViewElementStates StateChanged => stateChanged; }
    public class DataGridViewColumnDividerDoubleClickEventArgs(int columnIndex, HandledMouseEventArgs e) : HandledMouseEventArgs(e.Button, e.Clicks, e.X, e.Y, e.Delta, e.Handled) { public int ColumnIndex => columnIndex; }
    public class DataGridViewAutoSizeColumnModeEventArgs(DataGridViewColumn? dataGridViewColumn, DataGridViewAutoSizeColumnMode previousMode) : EventArgs { public DataGridViewColumn? Column => dataGridViewColumn; public DataGridViewAutoSizeColumnMode PreviousMode => previousMode; }
    public class DataGridViewAutoSizeColumnsModeEventArgs(DataGridViewAutoSizeColumnMode[]? previousModes) : EventArgs { public DataGridViewAutoSizeColumnMode[]? PreviousModes => previousModes; }
    public class DataGridViewAutoSizeModeEventArgs(bool previousModeAutoSized) : EventArgs { public bool PreviousModeAutoSized => previousModeAutoSized; }
    public class DataGridViewBindingCompleteEventArgs(ListChangedType listChangedType) : EventArgs { public ListChangedType ListChangedType => listChangedType; }
    public class DataGridViewRowEventArgs(DataGridViewRow dataGridViewRow) : EventArgs { public DataGridViewRow Row => dataGridViewRow; }
    public class DataGridViewRowCancelEventArgs(DataGridViewRow? dataGridViewRow) : CancelEventArgs { public DataGridViewRow? Row => dataGridViewRow; }
    public class DataGridViewRowsAddedEventArgs(int rowIndex, int rowCount) : EventArgs { public int RowIndex => rowIndex; public int RowCount => rowCount; }
    public class DataGridViewRowsRemovedEventArgs(int rowIndex, int rowCount) : EventArgs { public int RowIndex => rowIndex; public int RowCount => rowCount; }
    public class DataGridViewRowStateChangedEventArgs(DataGridViewRow dataGridViewRow, DataGridViewElementStates stateChanged) : EventArgs { public DataGridViewRow Row => dataGridViewRow; public DataGridViewElementStates StateChanged => stateChanged; }
    public class DataGridViewRowDividerDoubleClickEventArgs(int rowIndex, HandledMouseEventArgs e) : HandledMouseEventArgs(e.Button, e.Clicks, e.X, e.Y, e.Delta, e.Handled) { public int RowIndex => rowIndex; }
    public class DataGridViewRowContextMenuStripNeededEventArgs(int rowIndex) : EventArgs { public int RowIndex => rowIndex; public ContextMenuStrip? ContextMenuStrip { get; set; } }
    public class DataGridViewSortCompareEventArgs(DataGridViewColumn dataGridViewColumn, object? cellValue1, object? cellValue2, int rowIndex1, int rowIndex2) : HandledEventArgs
    {
        public DataGridViewColumn Column => dataGridViewColumn;
        public object? CellValue1 => cellValue1;
        public object? CellValue2 => cellValue2;
        public int RowIndex1 => rowIndex1;
        public int RowIndex2 => rowIndex2;
        public int SortResult { get; set; }
    }

    public delegate void ConvertEventHandler(object? sender, ConvertEventArgs e);
    public delegate void QuestionEventHandler(object? sender, QuestionEventArgs e);
    public delegate void DataGridViewAutoSizeColumnModeEventHandler(object? sender, DataGridViewAutoSizeColumnModeEventArgs e);
    public delegate void DataGridViewAutoSizeColumnsModeEventHandler(object? sender, DataGridViewAutoSizeColumnsModeEventArgs e);
    public delegate void DataGridViewAutoSizeModeEventHandler(object? sender, DataGridViewAutoSizeModeEventArgs e);
    public delegate void DataGridViewBindingCompleteEventHandler(object? sender, DataGridViewBindingCompleteEventArgs e);
    public delegate void DataGridViewCellCancelEventHandler(object? sender, DataGridViewCellCancelEventArgs e);
    public delegate void DataGridViewCellContextMenuStripNeededEventHandler(object? sender, DataGridViewCellContextMenuStripNeededEventArgs e);
    public delegate void DataGridViewCellErrorTextNeededEventHandler(object? sender, DataGridViewCellErrorTextNeededEventArgs e);
    public delegate void DataGridViewCellEventHandler(object? sender, DataGridViewCellEventArgs e);
    public delegate void DataGridViewCellFormattingEventHandler(object? sender, DataGridViewCellFormattingEventArgs e);
    public delegate void DataGridViewCellMouseEventHandler(object? sender, DataGridViewCellMouseEventArgs e);
    public delegate void DataGridViewCellPaintingEventHandler(object? sender, DataGridViewCellPaintingEventArgs e);
    public delegate void DataGridViewCellParsingEventHandler(object? sender, DataGridViewCellParsingEventArgs e);
    public delegate void DataGridViewCellStateChangedEventHandler(object? sender, DataGridViewCellStateChangedEventArgs e);
    public delegate void DataGridViewCellStyleContentChangedEventHandler(object? sender, DataGridViewCellStyleContentChangedEventArgs e);
    public delegate void DataGridViewCellToolTipTextNeededEventHandler(object? sender, DataGridViewCellToolTipTextNeededEventArgs e);
    public delegate void DataGridViewCellValidatingEventHandler(object? sender, DataGridViewCellValidatingEventArgs e);
    public delegate void DataGridViewCellValueEventHandler(object? sender, DataGridViewCellValueEventArgs e);
    public delegate void DataGridViewColumnDividerDoubleClickEventHandler(object? sender, DataGridViewColumnDividerDoubleClickEventArgs e);
    public delegate void DataGridViewColumnEventHandler(object? sender, DataGridViewColumnEventArgs e);
    public delegate void DataGridViewColumnStateChangedEventHandler(object? sender, DataGridViewColumnStateChangedEventArgs e);
    public delegate void DataGridViewEditingControlShowingEventHandler(object? sender, DataGridViewEditingControlShowingEventArgs e);
    public delegate void DataGridViewDataErrorEventHandler(object? sender, DataGridViewDataErrorEventArgs e);
    public delegate void DataGridViewRowCancelEventHandler(object? sender, DataGridViewRowCancelEventArgs e);
    public delegate void DataGridViewRowContextMenuStripNeededEventHandler(object? sender, DataGridViewRowContextMenuStripNeededEventArgs e);
    public delegate void DataGridViewRowDividerDoubleClickEventHandler(object? sender, DataGridViewRowDividerDoubleClickEventArgs e);
    public delegate void DataGridViewRowEventHandler(object? sender, DataGridViewRowEventArgs e);
    public delegate void DataGridViewRowsAddedEventHandler(object? sender, DataGridViewRowsAddedEventArgs e);
    public delegate void DataGridViewRowsRemovedEventHandler(object? sender, DataGridViewRowsRemovedEventArgs e);
    public delegate void DataGridViewRowStateChangedEventHandler(object? sender, DataGridViewRowStateChangedEventArgs e);
    public delegate void DataGridViewSortCompareEventHandler(object? sender, DataGridViewSortCompareEventArgs e);
}

namespace System.Windows.Forms
{
    using System.ComponentModel;
    using System.Drawing;
    using System.Windows.Media;
    using Color = System.Drawing.Color;
    using Size = System.Drawing.Size;
    using W = System.Windows.Controls;

    public abstract class ListControl : Control
    {
        private object? _source;
        private protected ListControl() { }
        internal override bool HearsRight => false;
        private protected abstract ItemList Own { get; }
        public string DisplayMember { get; set { field = value; Fill(); } } = "";
        public string ValueMember { get; set { field = value; if (DisplayMember == "") DisplayMember = value; } } = "";
        public bool FormattingEnabled { get; set; }
        public string FormatString { get; set; } = "";
        public abstract int SelectedIndex { get; set; }
        public object? DataSource
        {
            get => _source;
            set
            {
                if (_source is IBindingList was) was.ListChanged -= Again;
                _source = value;
                if (value is IBindingList b) b.ListChanged += Again;
                Fill();
                DataSourceChanged?.Invoke(this, EventArgs.Empty);
            }
        }
        private void Again(object? sender, ListChangedEventArgs e) => Fill();
        private void Fill()
        {
            var all = (_source as IListSource)?.GetList() ?? _source as IEnumerable;
            if (all == null) { Put(); return; }
            var at = SelectedIndex;
            Own.Take(all.Cast<object>());
            SelectedIndex = Math.Min(Math.Max(at, 0), Own.Count - 1);
        }
        internal static object? Member(object? of, string name) => of == null || name == "" ? of : TypeDescriptor.GetProperties(of)[name] is { } p ? p.GetValue(of) : of;
        public object? SelectedValue
        {
            get => SelectedIndex < 0 ? null : Member(Own[SelectedIndex], ValueMember);
            set => SelectedIndex = Own.Cast<object>().ToList().FindIndex(i => Equals(Member(i, ValueMember), value));
        }
        public string GetItemText(object? item) => Member(item, DisplayMember)?.ToString() ?? "";
        public event EventHandler? SelectedIndexChanged, SelectedValueChanged, DataSourceChanged;
        protected virtual void OnSelectedIndexChanged(EventArgs e) { SelectedIndexChanged?.Invoke(this, e); OnSelectedValueChanged(e); }
        protected virtual void OnSelectedValueChanged(EventArgs e) => SelectedValueChanged?.Invoke(this, e);
        public void BeginUpdate() { }
        public void EndUpdate() { }
        internal IEnumerable<string> Texts => Own.Cast<object>().Select(GetItemText);

        // Some draw the things in it themselves. In a terminal their texts are shown: a picture could not be read there.
        private protected static bool Draws(DrawMode mode) => mode != DrawMode.Normal && !Portable.Windows.Cells.On;
        private protected Color OwnFore => GivenFore is { IsEmpty: false } c ? c : System.Drawing.SystemColors.WindowText;
        private protected Color OwnBack => GivenBack is { IsEmpty: false } c ? c : System.Drawing.SystemColors.Window;
        private protected static int Measured(int index, int height, Action<MeasureItemEventArgs> ask)
        {
            using var on = new Bitmap(1, 1);
            using var g = Graphics.FromImage(on);
            var e = new MeasureItemEventArgs(g, index, height);
            ask(e);
            return e.ItemHeight;
        }
        internal override void Again() { if (HasFace) DrawnItem.Again(Face); }

        /// <summary>The things in a list. Each change is told to who shows them.</summary>
        public abstract class ItemList : IList
        {
            private readonly List<object> _all = [];
            internal Action Changed = () => { };
            internal bool IsSorted;
            internal Func<object, string> Text = o => o.ToString() ?? "";
            private void Say() { if (IsSorted) _all.Sort((a, b) => string.Compare(Text(a), Text(b), StringComparison.CurrentCulture)); Changed(); }
            internal void Take(IEnumerable<object> all) { _all.Clear(); _all.AddRange(all); Say(); }
            public int Count => _all.Count;
            public bool IsReadOnly => false;
            public virtual object this[int index] { get => _all[index]; set { _all[index] = value; Say(); } }
            public int Add(object item) { _all.Add(item); Say(); return _all.IndexOf(item); }
            public void AddRange(params object[] items) { _all.AddRange(items); Say(); }
            public void Insert(int index, object item) { _all.Insert(index, item); Say(); }
            public void Remove(object value) { if (_all.Remove(value)) Say(); }
            public void RemoveAt(int index) { _all.RemoveAt(index); Say(); }
            public virtual void Clear() { _all.Clear(); Say(); }
            public bool Contains(object value) => _all.Contains(value);
            public int IndexOf(object value) => _all.IndexOf(value);
            public void CopyTo(object[] destination, int arrayIndex) => _all.CopyTo(destination, arrayIndex);
            public IEnumerator GetEnumerator() => _all.GetEnumerator();
            bool IList.IsFixedSize => false;
            bool ICollection.IsSynchronized => false;
            object ICollection.SyncRoot => this;
            object? IList.this[int index] { get => this[index]; set => this[index] = value!; }
            int IList.Add(object? value) => Add(value!);
            bool IList.Contains(object? value) => value != null && Contains(value);
            int IList.IndexOf(object? value) => value == null ? -1 : IndexOf(value);
            void IList.Insert(int index, object? value) => Insert(index, value!);
            void IList.Remove(object? value) => Remove(value!);
            void ICollection.CopyTo(Array array, int index) => ((ICollection)_all).CopyTo(array, index);
        }
    }

    public class ListBox : ListControl, IDrawsItems
    {
        private readonly SortedSet<int> _selected = [];
        private bool _putting;
        public ListBox() { Items = CreateItemCollection(); Items.Text = GetItemText; Items.Changed = () => { _selected.RemoveWhere(i => i >= Items.Count); Put(); }; }
        public virtual DrawMode DrawMode { get; set { field = value; Put(); } }
        public event DrawItemEventHandler? DrawItem;
        public event MeasureItemEventHandler? MeasureItem;
        protected virtual void OnDrawItem(DrawItemEventArgs e) => DrawItem?.Invoke(this, e);
        protected virtual void OnMeasureItem(MeasureItemEventArgs e) => MeasureItem?.Invoke(this, e);
        int IDrawsItems.HeightOf(int index) => DrawMode == DrawMode.OwnerDrawVariable ? Measured(index, ItemHeight, OnMeasureItem) : ItemHeight;
        void IDrawsItems.Draw(Graphics g, Rectangle bounds, int index, DrawItemState state) { if (index < Items.Count) OnDrawItem(new(g, Font, bounds, index, state & ~DrawItemState.ComboBoxEdit, OwnFore, OwnBack)); }
        protected override Size DefaultSize => new(120, 96);
        protected virtual ObjectCollection CreateItemCollection() => new(this);
        private protected override ItemList Own => Items;
        public ObjectCollection Items { get; }
        public bool Sorted { get => Items.IsSorted; set { Items.IsSorted = value; Items.Changed(); } }
        public int ItemHeight { get; set; } = 13;
        public bool IntegralHeight { get; set; } = true;
        public bool HorizontalScrollbar { get; set; }
        public BorderStyle BorderStyle { get; set; } = BorderStyle.Fixed3D;
        public virtual SelectionMode SelectionMode { get; set { field = value; Put(); } } = SelectionMode.One;
        public override int SelectedIndex { get => _selected.Count == 0 ? -1 : _selected.Min; set => Choose(value < 0 ? [] : [value]); }
        public object? SelectedItem { get => SelectedIndex < 0 ? null : Items[SelectedIndex]; set => SelectedIndex = value == null ? -1 : Items.IndexOf(value); }
        public SelectedIndexCollection SelectedIndices => field ??= new(this);
        public SelectedObjectCollection SelectedItems => field ??= new(this);
        public void SetSelected(int index, bool value) => Choose(value ? SelectionMode == SelectionMode.One ? [index] : [.. _selected, index] : [.. _selected.Where(i => i != index)]);
        public bool GetSelected(int index) => _selected.Contains(index);
        public void ClearSelected() => Choose([]);
        public int FindString(string s) => Texts.ToList().FindIndex(t => t.StartsWith(s, StringComparison.CurrentCultureIgnoreCase));
        public int FindStringExact(string s) => Texts.ToList().FindIndex(t => string.Equals(t, s, StringComparison.CurrentCultureIgnoreCase));
        private void Choose(ICollection<int> to)
        {
            if (_selected.SetEquals(to)) return;
            _selected.Clear();
            _selected.UnionWith(to);
            Put();
            OnSelectedIndexChanged(EventArgs.Empty);
        }

        internal override FrameworkElement Make()
        {
            var l = new W.ListBox();
            l.SelectionChanged += (_, _) => { if (!_putting) Choose([.. l.Items.Cast<W.ListBoxItem>().Select((c, i) => (c, i)).Where(p => p.c.IsSelected).Select(p => p.i)]); };
            return l;
        }
        internal virtual object Show(int index, string text) => Draws(DrawMode) ? new DrawnItem { DataContext = new ItemToDraw(this, index, text) } : text;
        internal override void Put()
        {
            base.Put();
            if (!HasFace || _putting) return;
            _putting = true;
            try
            {
                var l = (W.ListBox)Face.Inner!;
                l.SelectionMode = SelectionMode switch { SelectionMode.MultiSimple => W.SelectionMode.Multiple, SelectionMode.MultiExtended => W.SelectionMode.Extended, _ => W.SelectionMode.Single };
                var at = 0;
                foreach (var t in Texts)
                {
                    if (at == l.Items.Count) l.Items.Add(new W.ListBoxItem { Padding = new(2, 0, 2, 0) });
                    var c = (W.ListBoxItem)l.Items[at]!;
                    if (c.Tag as string != t) (c.Tag, c.Content) = (t, Show(at, t));
                    if (c.IsSelected != _selected.Contains(at)) c.IsSelected = !c.IsSelected;
                    at++;
                }
                while (l.Items.Count > at) l.Items.RemoveAt(at);
            }
            finally { _putting = false; }
        }

        public class ObjectCollection(ListBox owner) : ItemList
        {
            private protected ListBox Owner => owner;
            public void AddRange(ObjectCollection value) => AddRange([.. value.Cast<object>()]);
        }
        public class SelectedIndexCollection(ListBox owner) : ChosenItems<int>(() => [.. owner._selected]), IList
        {
            public int this[int index] => Now[index];
            public void Add(int index) => owner.SetSelected(index, true);
            public void Remove(int index) => owner.SetSelected(index, false);
            public void Clear() => owner.ClearSelected();
            public bool Contains(int selectedIndex) => Has(selectedIndex);
            public int IndexOf(int selectedIndex) => At(selectedIndex);
        }
        public class SelectedObjectCollection(ListBox owner) : ChosenItems<object>(() => [.. owner._selected.Select(i => owner.Items[i])]), IList
        {
            public object this[int index] => Now[index];
            public void Add(object value) { if (owner.Items.IndexOf(value) is var i and >= 0) owner.SetSelected(i, true); }
            public void Remove(object? value) { if (value != null && owner.Items.IndexOf(value) is var i and >= 0) owner.SetSelected(i, false); }
            public void Clear() => owner.ClearSelected();
            public bool Contains(object? selectedObject) => Has(selectedObject);
            public int IndexOf(object? selectedObject) => At(selectedObject);
        }
    }

    public class CheckedListBox : ListBox
    {
        private readonly HashSet<object> _checked = [];
        public bool CheckOnClick { get; set; }
        public new ObjectCollection Items => (ObjectCollection)base.Items;
        protected override ListBox.ObjectCollection CreateItemCollection() => new ObjectCollection(this);
        public event ItemCheckEventHandler? ItemCheck;
        protected virtual void OnItemCheck(ItemCheckEventArgs ice) => ItemCheck?.Invoke(this, ice);
        public bool GetItemChecked(int index) => _checked.Contains(Items[index]);
        public CheckState GetItemCheckState(int index) => GetItemChecked(index) ? CheckState.Checked : CheckState.Unchecked;
        public void SetItemCheckState(int index, CheckState value) => SetItemChecked(index, value != CheckState.Unchecked);
        public void SetItemChecked(int index, bool value)
        {
            if (GetItemChecked(index) != value)
            {
                var e = new ItemCheckEventArgs(index, value ? CheckState.Checked : CheckState.Unchecked, GetItemCheckState(index));
                OnItemCheck(e);
                if (e.NewValue != CheckState.Unchecked) _checked.Add(Items[index]); else _checked.Remove(Items[index]);
            }
            if (HasFace && ((W.ListBox)Face.Inner!).Items[index] is W.ListBoxItem { Content: W.CheckBox c }) c.IsChecked = GetItemChecked(index);
        }
        public CheckedItemCollection CheckedItems => field ??= new(this);
        public CheckedIndexCollection CheckedIndices => field ??= new(this);
        internal override object Show(int index, string text)
        {
            var c = new W.CheckBox { Content = text, IsChecked = GetItemChecked(index), Focusable = false };
            c.Click += (_, _) => SetItemChecked(((W.ListBox)Face.Inner!).Items.Cast<W.ListBoxItem>().ToList().FindIndex(i => i.Content == c), c.IsChecked == true);
            return c;
        }
        public new class ObjectCollection(CheckedListBox owner) : ListBox.ObjectCollection(owner)
        {
            public int Add(object item, bool isChecked) { var i = Add(item); ((CheckedListBox)Owner).SetItemChecked(i, isChecked); return i; }
            public int Add(object item, CheckState check) => Add(item, check != CheckState.Unchecked);
        }
        public class CheckedItemCollection : ChosenItems<object>, IList
        {
            internal CheckedItemCollection(CheckedListBox owner) : base(() => [.. owner.Items.Cast<object>().Where(owner._checked.Contains)]) { }
            public object? this[int index] => Now[index];
            public bool Contains(object? item) => Has(item);
            public int IndexOf(object? item) => At(item);
        }
        public class CheckedIndexCollection : ChosenItems<int>, IList
        {
            internal CheckedIndexCollection(CheckedListBox owner) : base(() => [.. Enumerable.Range(0, owner.Items.Count).Where(owner.GetItemChecked)]) { }
            public int this[int index] => Now[index];
            public bool Contains(int index) => Has(index);
            public int IndexOf(int index) => At(index);
        }
    }

    public class ComboBox : ListControl, IDrawsItems
    {
        private int _selected = -1;
        private bool _putting;
        public ComboBox() { Items = new(); Items.Text = GetItemText; Items.Changed = () => { if (_selected >= Items.Count) _selected = -1; Put(); }; }
        protected override Size DefaultSize => new(121, 21);
        private protected override ItemList Own => Items;
        public ObjectCollection Items { get; }
        public bool Sorted { get => Items.IsSorted; set { Items.IsSorted = value; Items.Changed(); } }
        public ComboBoxStyle DropDownStyle { get; set { field = value; Put(); } } = ComboBoxStyle.DropDown;
        public FlatStyle FlatStyle { get; set; } = FlatStyle.Standard;
        public int MaxDropDownItems { get; set; } = 8;
        public int DropDownWidth { get; set; } = 121;
        public int DropDownHeight { get; set; } = 106;
        private int? _itemHeight;
        /// <summary>Who draws the things themselves has two dots more for each.</summary>
        public int ItemHeight { get => _itemHeight ?? (DrawMode == DrawMode.Normal ? 13 : 15); set { ArgumentOutOfRangeException.ThrowIfLessThan(value, 1); _itemHeight = value; Put(); } }
        public DrawMode DrawMode { get; set { field = value; Put(); } }
        public event DrawItemEventHandler? DrawItem;
        public event MeasureItemEventHandler? MeasureItem;
        protected virtual void OnDrawItem(DrawItemEventArgs e) => DrawItem?.Invoke(this, e);
        protected virtual void OnMeasureItem(MeasureItemEventArgs e) => MeasureItem?.Invoke(this, e);
        int IDrawsItems.HeightOf(int index) => DrawMode == DrawMode.OwnerDrawVariable ? Measured(index, ItemHeight, OnMeasureItem) : ItemHeight;
        void IDrawsItems.Draw(Graphics g, Rectangle bounds, int index, DrawItemState state) { if (index < Items.Count) OnDrawItem(new(g, Font, bounds, index, state, OwnFore, OwnBack)); }
        public int MaxLength { get; set; }
        public bool IntegralHeight { get; set; } = true;
        public bool DroppedDown { get => HasFace && ((W.ComboBox)Face.Inner!).IsDropDownOpen; set { if (HasFace) ((W.ComboBox)Face.Inner!).IsDropDownOpen = value; } }
        public override int SelectedIndex
        {
            get => _selected;
            set
            {
                if (_selected == value) return;
                if (value < -1 || value >= Items.Count) throw new ArgumentOutOfRangeException(nameof(value));
                _selected = value;
                base.Text = value < 0 ? "" : GetItemText(Items[value]);
                Put();
                OnSelectedIndexChanged(EventArgs.Empty);
            }
        }
        public object? SelectedItem { get => _selected < 0 ? null : Items[_selected]; set => SelectedIndex = value == null ? -1 : Items.IndexOf(value); }
        public override string Text
        {
            get => base.Text;
            set { var at = FindStringExact(value ?? ""); if (at >= 0) SelectedIndex = at; if (at >= 0 || DropDownStyle != ComboBoxStyle.DropDownList) base.Text = value ?? ""; }
        }
        public int FindString(string s) => Texts.ToList().FindIndex(t => t.StartsWith(s, StringComparison.CurrentCultureIgnoreCase));
        public int FindStringExact(string s) => Texts.ToList().FindIndex(t => string.Equals(t, s, StringComparison.CurrentCultureIgnoreCase));
        public void SelectAll() { }
        public event EventHandler? SelectionChangeCommitted, DropDown, DropDownClosed;
        protected virtual void OnSelectionChangeCommitted(EventArgs e) => SelectionChangeCommitted?.Invoke(this, e);
        protected virtual void OnDropDown(EventArgs e) => DropDown?.Invoke(this, e);
        protected virtual void OnDropDownClosed(EventArgs e) => DropDownClosed?.Invoke(this, e);

        internal override FrameworkElement Make()
        {
            var b = new W.ComboBox { IsEditable = DropDownStyle != ComboBoxStyle.DropDownList, VerticalContentAlignment = VerticalAlignment.Center };
            b.SelectionChanged += (_, _) => { if (_putting || b.SelectedIndex < 0 || b.SelectedIndex == _selected) return; SelectedIndex = b.SelectedIndex; OnSelectionChangeCommitted(EventArgs.Empty); };
            b.AddHandler(W.Primitives.TextBoxBase.TextChangedEvent, new W.TextChangedEventHandler((_, _) =>
            {
                if (_putting || !b.IsEditable || b.Text == Text) return;
                if (b.SelectedIndex < 0) _selected = -1;
                base.Text = b.Text;
            }));
            b.DropDownOpened += (_, _) => OnDropDown(EventArgs.Empty);
            b.DropDownClosed += (_, _) => OnDropDownClosed(EventArgs.Empty);
            return b;
        }
        internal override void Put()
        {
            base.Put();
            if (!HasFace || _putting) return;
            _putting = true;
            try
            {
                var (b, texts) = ((W.ComboBox)Face.Inner!, Texts.ToList());
                b.IsEditable = DropDownStyle != ComboBoxStyle.DropDownList;
                b.ItemTemplate = Draws(DrawMode) ? DrawnItem.Template : null;
                object[] all = Draws(DrawMode) ? [.. texts.Select((t, i) => new ItemToDraw(this, i, t))] : [.. texts];
                if (!b.Items.Cast<object>().SequenceEqual(all)) { b.Items.Clear(); foreach (var t in all) b.Items.Add(t); }
                if (b.SelectedIndex != _selected) b.SelectedIndex = _selected;
                if (b.IsEditable && b.Text != Text) b.Text = Text;
            }
            finally { _putting = false; }
        }
        public class ObjectCollection : ItemList { internal ObjectCollection() { } }
    }

    // Trees.

    public class TreeNode
    {
        internal TreeNodeCollection? In;
        internal W.TreeViewItem? Item;
        public TreeNode() => Nodes = new(this, null);
        public TreeNode(string? text) : this() => Text = text ?? "";
        public TreeNode(string? text, TreeNode[] children) : this(text) => Nodes.AddRange(children);
        public TreeNodeCollection Nodes { get; }
        public string Text { get; set { field = value ?? ""; Put(); } } = "";
        public string Name { get; set; } = "";
        public object? Tag { get; set; }
        public string ToolTipText { get; set { field = value; Put(); } } = "";
        public int ImageIndex { get; set { field = value; Put(); } } = -1;
        public int SelectedImageIndex { get; set { field = value; Put(); } } = -1;
        public string ImageKey { get; set { field = value ?? ""; Put(); } } = "";
        public string SelectedImageKey { get; set { field = value ?? ""; Put(); } } = "";
        /// <summary>One without a picture of its own has that of the tree.</summary>
        private ImageList.Picture? Picture => TreeView is not { ImageList: { } all } t ? null
            : IsSelected ? all.Find(SelectedImageIndex, SelectedImageKey) ?? all.Find(t.SelectedImageIndex, t.SelectedImageKey) ?? all.Find(t.ImageIndex, t.ImageKey)
            : all.Find(ImageIndex, ImageKey) ?? all.Find(t.ImageIndex, t.ImageKey);
        public Color ForeColor { get; set { field = value; Put(); } }
        public Color BackColor { get; set { field = value; Put(); } }
        public Font? NodeFont { get; set { field = value; Put(); } }
        public bool Checked { get; set { if (field == value) return; field = value; Put(); TreeView?.Check(this); } }
        public TreeNode? Parent => In?.Node;
        public TreeView? TreeView => In?.View ?? Parent?.TreeView;
        public int Index => In?.IndexOf(this) ?? 0;
        public int Level => Parent == null ? 0 : Parent.Level + 1;
        public string FullPath => Parent == null ? Text : Parent.FullPath + (TreeView?.PathSeparator ?? "\\") + Text;
        public TreeNode? NextNode => In != null && Index + 1 < In.Count ? In[Index + 1] : null;
        public TreeNode? PrevNode => Index > 0 ? In![Index - 1] : null;
        public TreeNode? FirstNode => Nodes.Count > 0 ? Nodes[0] : null;
        public TreeNode? LastNode => Nodes.Count > 0 ? Nodes[^1] : null;
        public bool IsExpanded { get; private set; }
        public bool IsSelected => TreeView?.SelectedNode == this;
        public void Expand() => Open(true);
        public void Collapse() => Open(false);
        public void Toggle() => Open(!IsExpanded);
        public void ExpandAll() { Expand(); foreach (TreeNode n in Nodes) n.ExpandAll(); }
        public void EnsureVisible() { for (var p = Parent; p != null; p = p.Parent) p.Expand(); Item?.BringIntoView(); }
        public void Remove() => In?.Remove(this);
        public object Clone() { var c = new TreeNode(Text) { Name = Name, Tag = Tag, Checked = Checked }; foreach (TreeNode n in Nodes) c.Nodes.Add((TreeNode)n.Clone()); return c; }
        public override string ToString() => "TreeNode: " + Text;

        private void Open(bool open)
        {
            if (IsExpanded == open) return;
            if (TreeView?.Opens(this, open) == false) { if (Item != null) Item.IsExpanded = IsExpanded; return; }
            IsExpanded = open;
            if (Item != null && Item.IsExpanded != open) Item.IsExpanded = open;
            TreeView?.Opened(this, open);
        }

        internal W.TreeViewItem Make()
        {
            if (Item != null) return Item;
            Item = new() { Tag = this, IsExpanded = IsExpanded };
            Item.Expanded += (_, e) => { if (e.OriginalSource == Item) Open(true); };
            Item.Collapsed += (_, e) => { if (e.OriginalSource == Item) Open(false); };
            Item.Selected += (_, e) => { if (e.OriginalSource == Item) TreeView?.Choose(this); };
            Put();
            foreach (TreeNode n in Nodes) Item.Items.Add(n.Make());
            return Item;
        }
        internal void Put()
        {
            if (Item == null) return;
            var text = Looks.With(Picture, Text);
            if (TreeView?.CheckBoxes == true)
            {
                var c = new W.CheckBox { Content = text, IsChecked = Checked, Focusable = false };
                c.Click += (_, _) => Checked = c.IsChecked == true;
                Item.Header = c;
            }
            else Item.Header = text;
            if (!ForeColor.IsEmpty) Item.Foreground = Looks.Of(ForeColor);
            if (!BackColor.IsEmpty) Item.Background = Looks.Of(BackColor);
            if (NodeFont != null) Looks.Put(Item, NodeFont);
            Item.ToolTip = ToolTipText == "" ? null : ToolTipText;
        }
    }

    public class TreeNodeCollection : IList
    {
        private readonly List<TreeNode> _all = [];
        internal readonly TreeNode? Node;
        internal readonly TreeView? View;
        internal TreeNodeCollection(TreeNode? node, TreeView? view) => (Node, View) = (node, view);
        private W.ItemCollection? Shown => Node != null ? Node.Item?.Items : View is { HasFace: true } ? ((W.TreeView)View.Face.Inner!).Items : null;

        public int Count => _all.Count;
        public bool IsReadOnly => false;
        public virtual TreeNode this[int index] { get => _all[index]; set { RemoveAt(index); Insert(index, value); } }
        public virtual TreeNode? this[string? key] => _all.Find(n => string.Equals(n.Name, key, StringComparison.OrdinalIgnoreCase));
        public virtual TreeNode Add(string? text) { var n = new TreeNode(text); Add(n); return n; }
        public virtual TreeNode Add(string? key, string? text) { var n = new TreeNode(text) { Name = key ?? "" }; Add(n); return n; }
        public virtual TreeNode Add(string? key, string? text, int imageIndex) => Add(key, text, imageIndex, -1);
        public virtual TreeNode Add(string? key, string? text, string? imageKey) => Add(key, text, imageKey, null);
        public virtual TreeNode Add(string? key, string? text, int imageIndex, int selectedImageIndex) { var n = Add(key, text); (n.ImageIndex, n.SelectedImageIndex) = (imageIndex, selectedImageIndex); return n; }
        public virtual TreeNode Add(string? key, string? text, string? imageKey, string? selectedImageKey) { var n = Add(key, text); (n.ImageKey, n.SelectedImageKey) = (imageKey ?? "", selectedImageKey ?? ""); return n; }
        public virtual int Add(TreeNode node) { Insert(_all.Count, node); return _all.Count - 1; }
        public virtual void AddRange(params TreeNode[] nodes) { foreach (var n in nodes) Add(n); }
        public virtual TreeNode Insert(int index, string? text) { var n = new TreeNode(text); Insert(index, n); return n; }
        public virtual void Insert(int index, TreeNode node)
        {
            node.Remove();
            node.In = this;
            _all.Insert(index, node);
            Shown?.Insert(index, node.Make());
        }
        public void Remove(TreeNode node) { var i = _all.IndexOf(node); if (i >= 0) RemoveAt(i); }
        public virtual void RemoveAt(int index) { var n = _all[index]; _all.RemoveAt(index); Shown?.RemoveAt(index); n.In = null; n.Item = null; }
        public virtual void Clear() { while (_all.Count > 0) RemoveAt(_all.Count - 1); }
        public bool Contains(TreeNode node) => _all.Contains(node);
        public virtual bool ContainsKey(string? key) => this[key] != null;
        public int IndexOf(TreeNode node) => _all.IndexOf(node);
        public TreeNode[] Find(string key, bool searchAllChildren) => [.. _all.Where(n => string.Equals(n.Name, key, StringComparison.OrdinalIgnoreCase)), .. searchAllChildren ? _all.SelectMany(n => n.Nodes.Find(key, true)) : []];
        public IEnumerator GetEnumerator() => _all.GetEnumerator();
        public void CopyTo(Array dest, int index) => ((ICollection)_all).CopyTo(dest, index);
        bool IList.IsFixedSize => false;
        bool ICollection.IsSynchronized => false;
        object ICollection.SyncRoot => this;
        object? IList.this[int index] { get => this[index]; set => this[index] = (TreeNode)value!; }
        int IList.Add(object? value) => Add((TreeNode)value!);
        bool IList.Contains(object? value) => value is TreeNode n && Contains(n);
        int IList.IndexOf(object? value) => value is TreeNode n ? IndexOf(n) : -1;
        void IList.Insert(int index, object? value) => Insert(index, (TreeNode)value!);
        void IList.Remove(object? value) { if (value is TreeNode n) Remove(n); }
    }

    public class TreeView : Control
    {
        private TreeNode? _selected;
        public TreeView() => Nodes = new(null, this);
        protected override Size DefaultSize => new(121, 97);
        public TreeNodeCollection Nodes { get; }
        public string PathSeparator { get; set; } = "\\";
        public ImageList? ImageList { get; set { field = value; Put(); } }
        public int ImageIndex { get; set { field = value; Put(); } }
        public int SelectedImageIndex { get; set { field = value; Put(); } }
        public string ImageKey { get; set { field = value ?? ""; Put(); } } = "";
        public string SelectedImageKey { get; set { field = value ?? ""; Put(); } } = "";
        public bool CheckBoxes { get; set { field = value; Put(); } }
        public bool ShowLines { get; set; } = true;
        public bool ShowPlusMinus { get; set; } = true;
        public bool ShowRootLines { get; set; } = true;
        public bool ShowNodeToolTips { get; set; }
        public bool FullRowSelect { get; set; }
        public bool HideSelection { get; set; } = true;
        public bool HotTracking { get; set; }
        public bool LabelEdit { get; set; }
        public bool Scrollable { get; set; } = true;
        public int Indent { get; set; } = 19;
        public int ItemHeight { get; set; } = 16;
        public BorderStyle BorderStyle { get; set; } = BorderStyle.Fixed3D;
        public TreeNode? SelectedNode { get => _selected; set { if (value != null) value.EnsureVisible(); Choose(value); } }
        public event TreeViewEventHandler? AfterSelect, AfterExpand, AfterCollapse, AfterCheck;
        public event TreeViewCancelEventHandler? BeforeSelect, BeforeExpand, BeforeCollapse;
        protected virtual void OnAfterSelect(TreeViewEventArgs e) => AfterSelect?.Invoke(this, e);
        protected virtual void OnAfterExpand(TreeViewEventArgs e) => AfterExpand?.Invoke(this, e);
        protected virtual void OnAfterCollapse(TreeViewEventArgs e) => AfterCollapse?.Invoke(this, e);
        protected virtual void OnAfterCheck(TreeViewEventArgs e) => AfterCheck?.Invoke(this, e);
        protected virtual void OnBeforeSelect(TreeViewCancelEventArgs e) => BeforeSelect?.Invoke(this, e);
        protected virtual void OnBeforeExpand(TreeViewCancelEventArgs e) => BeforeExpand?.Invoke(this, e);
        protected virtual void OnBeforeCollapse(TreeViewCancelEventArgs e) => BeforeCollapse?.Invoke(this, e);
        public void ExpandAll() { foreach (TreeNode n in Nodes) n.ExpandAll(); }
        public void CollapseAll() { foreach (TreeNode n in Nodes) n.Collapse(); }
        public void BeginUpdate() { }
        public void EndUpdate() { }
        public int GetNodeCount(bool includeSubTrees) { static int All(TreeNodeCollection of) => of.Count + of.Cast<TreeNode>().Sum(n => All(n.Nodes)); return includeSubTrees ? All(Nodes) : Nodes.Count; }

        internal void Choose(TreeNode? to)
        {
            if (_selected == to) return;
            var e = new TreeViewCancelEventArgs(to, false, TreeViewAction.Unknown);
            OnBeforeSelect(e);
            if (e.Cancel) { if (to?.Item != null) to.Item.IsSelected = false; return; }
            var was = _selected;
            _selected = to;
            if (was?.Item != null) was.Item.IsSelected = false;
            if (to?.Item != null) to.Item.IsSelected = true;
            if (ImageList != null) { was?.Put(); to?.Put(); }
            OnAfterSelect(new(to, TreeViewAction.Unknown));
        }
        internal bool Opens(TreeNode n, bool open) { var e = new TreeViewCancelEventArgs(n, false, open ? TreeViewAction.Expand : TreeViewAction.Collapse); if (open) OnBeforeExpand(e); else OnBeforeCollapse(e); return !e.Cancel; }
        internal void Opened(TreeNode n, bool open) { if (open) OnAfterExpand(new(n, TreeViewAction.Expand)); else OnAfterCollapse(new(n, TreeViewAction.Collapse)); }
        internal void Check(TreeNode n) => OnAfterCheck(new(n, TreeViewAction.Unknown));

        internal override FrameworkElement Make()
        {
            var t = new W.TreeView();
            foreach (TreeNode n in Nodes) t.Items.Add(n.Make());
            if (_selected?.Item != null) _selected.Item.IsSelected = true;
            return t;
        }
        internal override void Put() { base.Put(); static void All(TreeNodeCollection of) { foreach (TreeNode n in of) { n.Put(); All(n.Nodes); } } if (HasFace) All(Nodes); }
    }

    // Rows with columns.

    public class ColumnHeader
    {
        internal ListView? Of;
        public ColumnHeader() { }
        public string Text { get; set { field = value ?? ""; Of?.Put(); } } = "ColumnHeader";
        public string Name { get; set; } = "";
        public object? Tag { get; set; }
        public int Width { get; set { field = value; Of?.Put(); } } = 60;
        public HorizontalAlignment TextAlign { get; set; }
        public int Index => Of?.Columns.IndexOf(this) ?? -1;
    }

    public class ListViewItem
    {
        internal ListView? Of;
        public ListViewItem() : this("") { }
        public ListViewItem(string? text) : this([text ?? ""]) { }
        public ListViewItem(string?[] items) { SubItems = new(this); foreach (var i in items) SubItems.Add(i); }
        public string Text { get => SubItems[0].Text; set => SubItems[0].Text = value; }
        public ListViewItem(string? text, int imageIndex) : this(text) => ImageIndex = imageIndex;
        public ListViewItem(string? text, string? imageKey) : this(text) => ImageKey = imageKey ?? "";
        public string Name { get; set; } = "";
        public object? Tag { get; set; }
        public int ImageIndex { get; set { field = value; Of?.Put(); } } = -1;
        public string ImageKey { get; set { field = value ?? ""; Of?.Put(); } } = "";
        public Color ForeColor { get; set { field = value; Of?.Put(); } }
        public Color BackColor { get; set { field = value; Of?.Put(); } }
        public Font? Font { get; set { field = value; Of?.Put(); } }
        public string ToolTipText { get; set { field = value ?? ""; Of?.Put(); } } = "";
        public bool Checked { get; set { if (field == value) return; field = value; Of?.Put(); } }
        public bool Selected { get => Of?.IsSelected(this) == true; set => Of?.Choose(this, value); }
        public int Index => Of?.Items.IndexOf(this) ?? -1;
        public ListView? ListView => Of;
        public ListViewSubItemCollection SubItems { get; }
        public void Remove() => Of?.Items.Remove(this);
        public void EnsureVisible() => Of?.EnsureVisible(Index);

        public class ListViewSubItem
        {
            internal ListViewItem? In;
            public ListViewSubItem() { }
            public ListViewSubItem(ListViewItem? owner, string? text) => (In, Text) = (owner, text ?? "");
            public string Text { get; set { field = value ?? ""; In?.Of?.Put(); } } = "";
            public string Name { get; set; } = "";
            public object? Tag { get; set; }
        }
        public class ListViewSubItemCollection(ListViewItem owner) : ShownItems<ListViewSubItem>, IList
        {
            public ListViewSubItem this[int index] { get => All[index]; set => Change(index, value); }
            public virtual ListViewSubItem? this[string key] => All.Find(s => string.Equals(s.Name, key, StringComparison.OrdinalIgnoreCase));
            public ListViewSubItem Add(ListViewSubItem item) { Put(Count, item); return item; }
            public ListViewSubItem Add(string? text) => Add(new ListViewSubItem(owner, text));
            public void AddRange(params ListViewSubItem[] items) { foreach (var i in items) Add(i); }
            public void AddRange(params string[] items) { foreach (var i in items) Add(i); }
            public void Insert(int index, ListViewSubItem item) => Put(index, item);
            public void Remove(ListViewSubItem? item) { if (item != null) TakeOut(item); }
            public bool Contains(ListViewSubItem? subItem) => subItem != null && All.Contains(subItem);
            public int IndexOf(ListViewSubItem? subItem) => subItem == null ? -1 : All.IndexOf(subItem);
            private protected override void Comes(ListViewSubItem item) => item.In = owner;
            private protected override void Changed() => owner.Of?.Put();
        }
    }

    public class ListView : Control
    {
        private readonly HashSet<ListViewItem> _selected = [];
        private bool _putting;
        public ListView() { Columns = new(this); Items = new(this); }
        protected override Size DefaultSize => new(121, 97);
        public ColumnHeaderCollection Columns { get; }
        public ListViewItemCollection Items { get; }
        public View View { get; set { field = value; Put(); } }
        public bool FullRowSelect { get; set; }
        public bool GridLines { get; set; }
        public bool MultiSelect { get; set { field = value; Put(); } } = true;
        public bool CheckBoxes { get; set; }
        public bool HideSelection { get; set; } = true;
        public bool LabelEdit { get; set; }
        public SortOrder Sorting { get; set; }
        public ColumnHeaderStyle HeaderStyle { get; set; } = ColumnHeaderStyle.Clickable;
        public bool UseCompatibleStateImageBehavior { get; set; } = true;
        public ImageList? SmallImageList { get; set { field = value; Put(); } }
        public ImageList? LargeImageList { get; set { field = value; Put(); } }
        public SelectedListViewItemCollection SelectedItems => field ??= new(this);
        public SelectedIndexCollection SelectedIndices => field ??= new(this);
        public CheckedListViewItemCollection CheckedItems => field ??= new(this);
        public CheckedIndexCollection CheckedIndices => field ??= new(this);
        public event EventHandler? SelectedIndexChanged, ItemActivate;
        protected virtual void OnSelectedIndexChanged(EventArgs e) => SelectedIndexChanged?.Invoke(this, e);
        protected virtual void OnItemActivate(EventArgs e) => ItemActivate?.Invoke(this, e);
        protected override void OnDoubleClick(EventArgs e) { base.OnDoubleClick(e); if (_selected.Count > 0) OnItemActivate(e); }
        public void BeginUpdate() { }
        public void EndUpdate() { }
        public void Clear() { Items.Clear(); Columns.Clear(); }
        public void EnsureVisible(int index) { if (HasFace && index >= 0) ((W.ListView)Face.Inner!).ScrollIntoView(((W.ListView)Face.Inner!).Items[index]!); }
        internal bool IsSelected(ListViewItem i) => _selected.Contains(i);
        internal void Choose(ListViewItem i, bool on) { if (on && !MultiSelect) _selected.Clear(); if (!(on ? _selected.Add(i) : _selected.Remove(i))) return; Put(); OnSelectedIndexChanged(EventArgs.Empty); }

        internal override FrameworkElement Make()
        {
            var l = new W.ListView();
            l.SelectionChanged += (_, _) =>
            {
                if (_putting) return;
                _selected.Clear();
                _selected.UnionWith(l.Items.Cast<W.ListViewItem>().Where(i => i.IsSelected).Select(i => (ListViewItem)i.Tag!));
                OnSelectedIndexChanged(EventArgs.Empty);
            };
            return l;
        }
        internal override void Put()
        {
            base.Put();
            if (!HasFace || _putting) return;
            _putting = true;
            try
            {
                var l = (W.ListView)Face.Inner!;
                l.SelectionMode = MultiSelect ? W.SelectionMode.Extended : W.SelectionMode.Single;
                if (View == View.Details)
                {
                    var g = l.View as W.GridView ?? new W.GridView();
                    while (g.Columns.Count > Columns.Count) g.Columns.RemoveAt(g.Columns.Count - 1);
                    // The first one may have a picture in it.
                    while (g.Columns.Count < Columns.Count) g.Columns.Add(g.Columns.Count == 0 ? new() { CellTemplate = InCell } : new() { DisplayMemberBinding = new System.Windows.Data.Binding($"[{g.Columns.Count}]") });
                    for (var i = 0; i < Columns.Count; i++) (g.Columns[i].Header, g.Columns[i].Width) = (Columns[i].Text, Columns[i].Width < 0 ? double.NaN : Columns[i].Width);
                    l.View = g;
                }
                else l.View = null;
                while (l.Items.Count > Items.Count) l.Items.RemoveAt(l.Items.Count - 1);
                while (l.Items.Count < Items.Count) l.Items.Add(new W.ListViewItem());
                for (var i = 0; i < Items.Count; i++)
                {
                    var (c, of) = ((W.ListViewItem)l.Items[i]!, Items[i]);
                    var pictures = View is View.LargeIcon or View.Tile ? LargeImageList ?? SmallImageList : SmallImageList ?? LargeImageList;
                    var first = Looks.With(pictures?.Find(of.ImageIndex, of.ImageKey), of.Text);
                    c.Tag = of;
                    c.Content = View == View.Details ? Enumerable.Range(0, Math.Max(Columns.Count, of.SubItems.Count)).Select(n => n == 0 ? first : n < of.SubItems.Count ? of.SubItems[n].Text : "").ToArray() : first;
                    c.IsSelected = _selected.Contains(of);
                    c.ToolTip = of.ToolTipText == "" ? null : of.ToolTipText;
                    if (!of.ForeColor.IsEmpty) c.Foreground = Looks.Of(of.ForeColor);
                    if (!of.BackColor.IsEmpty) c.Background = Looks.Of(of.BackColor);
                    if (of.Font != null) Looks.Put(c, of.Font);
                }
            }
            finally { _putting = false; }
        }
        /// <summary>Shows the first thing of a row, be it a text or a text with a picture.</summary>
        private static DataTemplate InCell
        {
            get
            {
                var shown = new FrameworkElementFactory(typeof(W.ContentPresenter));
                shown.SetBinding(W.ContentPresenter.ContentProperty, new System.Windows.Data.Binding("[0]"));
                return new() { VisualTree = shown };
            }
        }

        public class ColumnHeaderCollection(ListView owner) : ShownItems<ColumnHeader>, IList
        {
            public virtual ColumnHeader this[int index] => All[index];
            public virtual ColumnHeader? this[string? key] => All.Find(c => string.Equals(c.Name, key, StringComparison.OrdinalIgnoreCase));
            public virtual int Add(ColumnHeader value) { Put(Count, value); return Count - 1; }
            public virtual ColumnHeader Add(string? text) => Add(text, 60, HorizontalAlignment.Left);
            public virtual ColumnHeader Add(string? text, int width) => Add(text, width, HorizontalAlignment.Left);
            public virtual ColumnHeader Add(string? text, int width, HorizontalAlignment textAlign) { var c = new ColumnHeader { Text = text ?? "", Width = width, TextAlign = textAlign }; Add(c); return c; }
            public virtual ColumnHeader Add(string? key, string? text) => Add(key, text, 60);
            public virtual ColumnHeader Add(string? key, string? text, int width) { var c = new ColumnHeader { Name = key ?? "", Text = text ?? "", Width = width }; Add(c); return c; }
            public virtual void AddRange(params ColumnHeader[] values) { foreach (var v in values) Add(v); }
            public void Insert(int index, ColumnHeader value) => Put(index, value);
            public void Insert(int index, string? text) => Insert(index, new ColumnHeader { Text = text ?? "" });
            public virtual void Remove(ColumnHeader column) => TakeOut(column);
            public bool Contains(ColumnHeader? value) => value != null && All.Contains(value);
            public virtual bool ContainsKey(string? key) => this[key] != null;
            public int IndexOf(ColumnHeader? value) => value == null ? -1 : All.IndexOf(value);
            private protected override void Comes(ColumnHeader item) => item.Of = owner;
            private protected override void Goes(ColumnHeader item) => item.Of = null;
            private protected override void Changed() => owner.Put();
        }
        public class ListViewItemCollection(ListView owner) : ShownItems<ListViewItem>, IList
        {
            public virtual ListViewItem this[int index] { get => All[index]; set => Change(index, value); }
            public virtual ListViewItem? this[string key] => All.Find(i => string.Equals(i.Name, key, StringComparison.OrdinalIgnoreCase));
            public virtual ListViewItem Add(ListViewItem value) => Insert(Count, value);
            public virtual ListViewItem Add(string? text) => Add(new ListViewItem(text));
            public virtual ListViewItem Add(string? text, int imageIndex) => Add(new ListViewItem(text, imageIndex));
            public virtual ListViewItem Add(string? text, string? imageKey) => Add(new ListViewItem(text, imageKey));
            public virtual ListViewItem Add(string? key, string? text, int imageIndex) => Add(new ListViewItem(text, imageIndex) { Name = key ?? "" });
            public void AddRange(params ListViewItem[] items) { foreach (var i in items) Add(i); }
            public void AddRange(ListViewItemCollection items) { foreach (var i in items.All.ToArray()) Add(i); }
            public ListViewItem Insert(int index, ListViewItem item) { Put(index, item); return item; }
            public ListViewItem Insert(int index, string? text) => Insert(index, new ListViewItem(text));
            public virtual void Remove(ListViewItem item) => TakeOut(item);
            public virtual void RemoveByKey(string key) { if (this[key] is { } i) Remove(i); }
            public bool Contains(ListViewItem item) => All.Contains(item);
            public virtual bool ContainsKey(string? key) => key != null && this[key] != null;
            public int IndexOf(ListViewItem item) => All.IndexOf(item);
            public ListViewItem[] Find(string key, bool searchAllSubItems) => [.. All.Where(i => string.Equals(i.Name, key, StringComparison.OrdinalIgnoreCase) || searchAllSubItems && i.SubItems[key] != null)];
            internal IEnumerable<ListViewItem> Where(Func<ListViewItem, bool> which) => All.Where(which);
            private protected override void Comes(ListViewItem item)
            {
                if (item.Of != null) throw new ArgumentException($"Cannot add or insert the item '{item.Text}' in more than one place. You must first remove it from its current location or clone it.", nameof(item));
                item.Of = owner;
            }
            private protected override void Goes(ListViewItem item) { owner._selected.Remove(item); item.Of = null; }
            private protected override void Changed() => owner.Put();
        }

        public class SelectedListViewItemCollection(ListView owner) : ChosenItems<ListViewItem>(() => [.. owner.Items.Where(owner._selected.Contains)]), IList
        {
            public ListViewItem this[int index] => Now[index];
            public void Clear() { foreach (var i in Now) owner.Choose(i, false); }
            public bool Contains(ListViewItem? item) => Has(item);
            public int IndexOf(ListViewItem? item) => At(item);
        }
        public class SelectedIndexCollection(ListView owner) : ChosenItems<int>(() => [.. owner.Items.Where(owner._selected.Contains).Select(i => i.Index)]), IList
        {
            public int this[int index] => Now[index];
            public int Add(int itemIndex) { owner.Items[itemIndex].Selected = true; return Count; }
            public void Remove(int itemIndex) => owner.Items[itemIndex].Selected = false;
            public void Clear() => owner.SelectedItems.Clear();
            public bool Contains(int selectedIndex) => Has(selectedIndex);
            public int IndexOf(int selectedIndex) => At(selectedIndex);
        }
        public class CheckedListViewItemCollection(ListView owner) : ChosenItems<ListViewItem>(() => [.. owner.Items.Where(i => i.Checked)]), IList
        {
            public ListViewItem this[int index] => Now[index];
            public bool Contains(ListViewItem? item) => Has(item);
            public int IndexOf(ListViewItem? item) => At(item);
        }
        public class CheckedIndexCollection(ListView owner) : ChosenItems<int>(() => [.. owner.Items.Where(i => i.Checked).Select(i => i.Index)]), IList
        {
            public int this[int index] => Now[index];
            public bool Contains(int checkedIndex) => Has(checkedIndex);
            public int IndexOf(int checkedIndex) => At(checkedIndex);
        }
    }
}

namespace System.Windows.Forms
{
    using System.ComponentModel;
    using System.Drawing;
    using System.Windows.Input;
    using W = System.Windows.Controls;

    public class MaskInputRejectedEventArgs(int position, MaskedTextResultHint rejectionHint) : EventArgs
    {
        public int Position => position;
        public MaskedTextResultHint RejectionHint => rejectionHint;
    }
    public delegate void MaskInputRejectedEventHandler(object? sender, MaskInputRejectedEventArgs e);

    /// <summary>A field that takes only what fits a pattern. What the pattern means is known to .NET. Without one it is a usual field.</summary>
    public class MaskedTextBox : TextBoxBase
    {
        private MaskedTextProvider? _mask;
        public MaskedTextBox() { }
        public MaskedTextBox(string mask) => Mask = mask;
        public MaskedTextBox(MaskedTextProvider maskedTextProvider) => _mask = (MaskedTextProvider)maskedTextProvider.Clone();

        public string Mask
        {
            get => _mask?.Mask ?? "";
            set
            {
                if (Mask == (value ?? "")) return;
                var was = Text;
                _mask = string.IsNullOrEmpty(value) ? null : new(value) { PromptChar = PromptChar, PasswordChar = _hides };
                base.Text = "";
                Text = was;
                MaskChanged?.Invoke(this, EventArgs.Empty);
            }
        }
        public MaskedTextProvider? MaskedTextProvider => (MaskedTextProvider?)_mask?.Clone();
        public char PromptChar { get; set { field = value; _mask?.PromptChar = value; Put(); } } = '_';
        public MaskFormat TextMaskFormat { get; set; } = MaskFormat.IncludeLiterals;
        public MaskFormat CutCopyMaskFormat { get; set; } = MaskFormat.IncludeLiterals;
        public InsertKeyMode InsertKeyMode { get; set; }
        public bool AllowPromptAsInput { get; set; } = true;
        public bool AsciiOnly { get; set; }
        public bool BeepOnError { get; set; }
        public bool HidePromptOnLeave { get; set; }
        public bool RejectInputOnFirstFailure { get; set; }
        public bool ResetOnPrompt { get; set { field = value; _mask?.ResetOnPrompt = value; } } = true;
        public bool ResetOnSpace { get; set { field = value; _mask?.ResetOnSpace = value; } } = true;
        public bool SkipLiterals { get; set { field = value; _mask?.SkipLiterals = value; } } = true;
        public Type? ValidatingType { get; set; }
        public HorizontalAlignment TextAlign { get; set { field = value; Put(); } }
        public bool MaskFull => _mask?.MaskFull ?? true;
        public bool MaskCompleted => _mask?.MaskCompleted ?? true;
        public event EventHandler? MaskChanged;
        public event MaskInputRejectedEventHandler? MaskInputRejected;

        private char _hides => UseSystemPasswordChar ? '●' : PasswordChar;
        public char PasswordChar { get; set { field = value; _mask?.PasswordChar = _hides; Put(); } }
        public bool UseSystemPasswordChar { get; set { field = value; _mask?.PasswordChar = _hides; Put(); } }

        public override string Text
        {
            get => _mask is { } m ? m.ToString(true, TextMaskFormat is MaskFormat.IncludePrompt or MaskFormat.IncludePromptAndLiterals, TextMaskFormat is MaskFormat.IncludeLiterals or MaskFormat.IncludePromptAndLiterals, 0, m.Length) : base.Text;
            set
            {
                if (_mask is not { } m) { base.Text = value; return; }
                if (!m.Set(value ?? "", out var at, out var hint)) MaskInputRejected?.Invoke(this, new(at, hint));
                Told();
            }
        }
        /// <summary>The text in the pattern has changed.</summary>
        private void Told() { var now = Text; if (base.Text != now) base.Text = now; else Put(); }
        private protected override string Seen { get => _mask?.ToDisplayString() ?? Text; set => Text = value; }
        public override string ToString() => $"{GetType()}, Text: {Text}";

        internal override FrameworkElement Make()
        {
            if (_mask == null && _hides != 0) return NewSecret();
            var b = (W.TextBox)base.Make();
            b.PreviewTextInput += (_, e) =>
            {
                if (_mask == null || ReadOnly || e.Handled) return;
                e.Handled = true;
                foreach (var c in e.Text ?? "") Take(b, c);
            };
            b.PreviewKeyDown += (_, e) =>
            {
                if (_mask is not { } m || ReadOnly || e.Handled || e.Key is not (Key.Back or Key.Delete or Key.Space)) return;
                e.Handled = true;
                if (e.Key == Key.Space) { Take(b, ' '); return; }
                var (from, to) = (b.SelectionStart, b.SelectionStart + b.SelectionLength - 1);
                if (b.SelectionLength == 0) from = to = e.Key == Key.Back ? m.FindEditPositionFrom(from - 1, false) : m.FindEditPositionFrom(from, true);
                if (from < 0 || from == MaskedTextProvider.InvalidIndex || !m.RemoveAt(from, Math.Min(to, m.Length - 1))) return;
                Told();
                b.CaretIndex = from;
            };
            return b;
        }
        private void Take(W.TextBox b, char c)
        {
            if (_mask is not { } m) return;
            if (b.SelectionLength > 0 && m.RemoveAt(b.SelectionStart, Math.Min(b.SelectionStart + b.SelectionLength, m.Length) - 1)) { var at = b.SelectionStart; Told(); b.Select(at, 0); }
            var to = m.FindEditPositionFrom(b.CaretIndex, true);
            var hint = MaskedTextResultHint.UnavailableEditPosition;
            if (to == MaskedTextProvider.InvalidIndex || !(InsertKeyMode == InsertKeyMode.Overwrite ? m.Replace(c, to, out var put, out hint) : m.InsertAt(c, to, out put, out hint)))
            {
                MaskInputRejected?.Invoke(this, new(b.CaretIndex, hint));
                return;
            }
            Told();
            b.CaretIndex = m.FindEditPositionFrom(put + 1, true) is var next && next != MaskedTextProvider.InvalidIndex ? next : put + 1;
        }
        internal override void Put()
        {
            base.Put();
            if (Box is { } b) b.TextAlignment = TextAlign switch { HorizontalAlignment.Right => TextAlignment.Right, HorizontalAlignment.Center => TextAlignment.Center, _ => TextAlignment.Left };
        }
    }
}

namespace System.Windows.Forms
{
    public enum MessageBoxButtons { OK = 0, OKCancel = 1, AbortRetryIgnore = 2, YesNoCancel = 3, YesNo = 4, RetryCancel = 5, CancelTryContinue = 6 }
    public enum MessageBoxDefaultButton { Button1 = 0, Button2 = 0x100, Button3 = 0x200, Button4 = 0x300 }
    public enum MessageBoxIcon { None = 0, Hand = 16, Stop = 16, Error = 16, Question = 32, Exclamation = 48, Warning = 48, Asterisk = 64, Information = 64 }
    [Flags] public enum MessageBoxOptions { ServiceNotification = 0x200000, DefaultDesktopOnly = 0x20000, RightAlign = 0x80000, RtlReading = 0x100000 }

    public class MessageBox
    {
        private MessageBox() { }

        public static DialogResult Show(string? text) => Show((IWin32Window?)null, text);
        public static DialogResult Show(string? text, string? caption) => Show((IWin32Window?)null, text, caption);
        public static DialogResult Show(string? text, string? caption, MessageBoxButtons buttons) => Show((IWin32Window?)null, text, caption, buttons);
        public static DialogResult Show(string? text, string? caption, MessageBoxButtons buttons, MessageBoxIcon icon) => Show((IWin32Window?)null, text, caption, buttons, icon);
        public static DialogResult Show(string? text, string? caption, MessageBoxButtons buttons, MessageBoxIcon icon, MessageBoxDefaultButton defaultButton) => Show((IWin32Window?)null, text, caption, buttons, icon, defaultButton);
        public static DialogResult Show(string? text, string? caption, MessageBoxButtons buttons, MessageBoxIcon icon, MessageBoxDefaultButton defaultButton, MessageBoxOptions options) => Show((IWin32Window?)null, text, caption, buttons, icon, defaultButton);
        public static DialogResult Show(IWin32Window? owner, string? text) => Show(owner, text, "");
        public static DialogResult Show(IWin32Window? owner, string? text, string? caption) => Show(owner, text, caption, MessageBoxButtons.OK);
        public static DialogResult Show(IWin32Window? owner, string? text, string? caption, MessageBoxButtons buttons) => Show(owner, text, caption, buttons, MessageBoxIcon.None);
        public static DialogResult Show(IWin32Window? owner, string? text, string? caption, MessageBoxButtons buttons, MessageBoxIcon icon) => Show(owner, text, caption, buttons, icon, MessageBoxDefaultButton.Button1);

        public static DialogResult Show(IWin32Window? owner, string? text, string? caption, MessageBoxButtons buttons, MessageBoxIcon icon, MessageBoxDefaultButton defaultButton)
        {
            DialogResult[] choices = buttons switch
            {
                MessageBoxButtons.OKCancel => [DialogResult.OK, DialogResult.Cancel],
                MessageBoxButtons.YesNoCancel => [DialogResult.Yes, DialogResult.No, DialogResult.Cancel],
                MessageBoxButtons.YesNo => [DialogResult.Yes, DialogResult.No],
                // WPF has no such buttons: what comes closest has another text.
                MessageBoxButtons.AbortRetryIgnore => [DialogResult.Abort, DialogResult.Retry, DialogResult.Ignore],
                MessageBoxButtons.RetryCancel => [DialogResult.Retry, DialogResult.Cancel],
                MessageBoxButtons.CancelTryContinue => [DialogResult.Cancel, DialogResult.Retry, DialogResult.Ignore],
                _ => [DialogResult.OK],
            };
            var at = Math.Min((int)defaultButton >> 8, choices.Length - 1);
            return CommonDialog.OnUi(() => Ask(text ?? "", caption ?? "", choices, choices[at], (System.Windows.MessageBoxImage)icon));
        }

        private static DialogResult Ask(string text, string caption, DialogResult[] choices, DialogResult first, System.Windows.MessageBoxImage icon)
        {
            var front = CommonDialog.Front;
            MessageBoxButton? plain = choices switch
            {
                [DialogResult.OK] => MessageBoxButton.OK,
                [DialogResult.OK, DialogResult.Cancel] => MessageBoxButton.OKCancel,
                [DialogResult.Yes, DialogResult.No] => MessageBoxButton.YesNo,
                [DialogResult.Yes, DialogResult.No, DialogResult.Cancel] => MessageBoxButton.YesNoCancel,
                _ => null,
            };
            // The results have the same numbers there.
            if (plain is { } b) return (DialogResult)System.Windows.MessageBox.Show(front, text, caption, b, icon, (MessageBoxResult)first);
            var answer = choices.Contains(DialogResult.Cancel) ? DialogResult.Cancel : choices[0];
            var window = new Window { Title = caption, Owner = front, SizeToContent = SizeToContent.WidthAndHeight, ResizeMode = ResizeMode.NoResize, WindowStartupLocation = WindowStartupLocation.CenterOwner, ShowInTaskbar = false, MinWidth = 240, MaxWidth = 560 };
            var row = new Controls.StackPanel { Orientation = Controls.Orientation.Horizontal, HorizontalAlignment = System.Windows.HorizontalAlignment.Right, Margin = new Thickness(0, 16, 0, 0) };
            foreach (var c in choices)
            {
                var button = new Controls.Button { Content = "_" + (c == DialogResult.Retry && choices[0] == DialogResult.Cancel ? "Try again" : c == DialogResult.Ignore && choices[0] == DialogResult.Cancel ? "Continue" : c), IsDefault = c == first, IsCancel = c == DialogResult.Cancel, MinWidth = 72, Margin = new Thickness(8, 0, 0, 0) };
                button.Click += (_, _) => { answer = c; window.Close(); };
                row.Children.Add(button);
            }
            var all = new Controls.StackPanel { Margin = new Thickness(16) };
            all.Children.Add(new Controls.TextBlock { Text = text, TextWrapping = TextWrapping.Wrap });
            all.Children.Add(row);
            window.Content = all;
            window.ShowDialog();
            return answer;
        }
    }
}

namespace System.Windows.Forms
{
    using System.Buffers.Binary;
    using System.Collections.Specialized;
    using System.ComponentModel;
    using System.Drawing;
    using System.Drawing.Imaging;
    using System.Runtime.InteropServices;
    using System.Runtime.Serialization;
    using Color = System.Drawing.Color;
    using Point = System.Drawing.Point;
    using Size = System.Drawing.Size;

    /// <summary>Pictures of one size for those who show one beside each of their texts. One is found by its number or by its name.</summary>
    public sealed class ImageList : Component
    {
        private ImageListStreamer? _stream;
        public ImageList() => Images = new(this);
        public ImageList(IContainer container) : this() => container.Add(this);
        public ImageCollection Images { get; }
        public ColorDepth ColorDepth { get; set; } = ColorDepth.Depth8Bit;
        public Size ImageSize { get; set { if (value.Width is <= 0 or > 256 || value.Height is <= 0 or > 256) throw new ArgumentOutOfRangeException(nameof(value)); field = value; Again(); } } = new(16, 16);
        /// <summary>What has this color in a picture is not seen.</summary>
        public Color TransparentColor { get; set { field = value; Again(); } } = Color.Transparent;
        public object? Tag { get; set; }
        public ImageListStreamer? ImageStream
        {
            get => _stream;
            set
            {
                _stream = value;
                Images.Clear();
                if (value == null) return;
                ImageSize = value.Size;
                foreach (var p in value.Pictures) Images.Add(p);
            }
        }
        public event EventHandler? RecreateHandle;
        private void Again() { if (Images == null) return; Images.Again(); RecreateHandle?.Invoke(this, EventArgs.Empty); }
        public void Draw(Graphics g, Point pt, int index) => Draw(g, pt.X, pt.Y, index);
        public void Draw(Graphics g, int x, int y, int index) => Draw(g, x, y, ImageSize.Width, ImageSize.Height, index);
        public void Draw(Graphics g, int x, int y, int width, int height, int index) => g.DrawImage(Images.At(index).Ready, x, y, width, height);
        public override string ToString() => $"{GetType()} Images.Count: {Images.Count}, ImageSize: {ImageSize}";

        /// <summary>The picture with this name or, when there is no name, with this number.</summary>
        internal Picture? Find(int index, string key) => key != "" ? Images.Of(key) : index >= 0 && index < Images.Count ? Images.At(index) : null;

        /// <summary>One picture as it was given, and as it is shown.</summary>
        internal sealed class Picture(ImageList of, Image its)
        {
            private Bitmap? _ready;
            private Media.ImageSource? _source;
            public string Key = "";
            public Bitmap Ready => _ready ??= Prepare();
            public Media.ImageSource Source => _source ??= Looks.Of(Ready)!;
            public void Again() => (_ready, _source) = (null, null);
            private Bitmap Prepare()
            {
                var to = new Bitmap(of.ImageSize.Width, of.ImageSize.Height, PixelFormat.Format32bppArgb);
                using var from = new Bitmap(its);
                if (of.TransparentColor is { IsEmpty: false, A: > 0 } c) from.MakeTransparent(c);
                using var g = Graphics.FromImage(to);
                g.DrawImage(from, new Rectangle(default, to.Size), 0, 0, from.Width, from.Height, GraphicsUnit.Pixel);
                return to;
            }
        }

        public sealed class ImageCollection : IList
        {
            private readonly ImageList _of;
            private readonly List<Picture> _all = [];
            internal ImageCollection(ImageList of) => _of = of;
            internal Picture At(int index) => _all[index];
            internal Picture? Of(string? key) => IndexOfKey(key) is var i and >= 0 ? _all[i] : null;
            internal void Again() => _all.ForEach(p => p.Again());
            public int Count => _all.Count;
            public bool Empty => Count == 0;
            public bool IsReadOnly => false;
            public StringCollection Keys { get { var k = new StringCollection(); k.AddRange([.. _all.Select(p => p.Key)]); return k; } }
            public Image this[int index] { get => new Bitmap(At(index).Ready); set => _all[index] = new(_of, value) { Key = _all[index].Key }; }
            public Image? this[string key] => Of(key) is { } p ? new Bitmap(p.Ready) : null;
            public void Add(Image value) => _all.Add(new(_of, value));
            public void Add(Icon value) => Add(value.ToBitmap());
            public void Add(string? key, Image image) => _all.Add(new(_of, image) { Key = key ?? "" });
            public void Add(string? key, Icon icon) => Add(key, icon.ToBitmap());
            public int Add(Image value, Color transparentColor) { var b = new Bitmap(value); b.MakeTransparent(transparentColor); Add(b); return Count - 1; }
            public void AddRange(params Image[] images) { foreach (var i in images) Add(i); }
            /// <summary>One wide picture that has all of them side by side.</summary>
            public int AddStrip(Image value)
            {
                var size = _of.ImageSize;
                if (value.Width == 0 || value.Width % size.Width != 0 || value.Height != size.Height) throw new ArgumentException("The strip does not hold pictures of the size of this list.", nameof(value));
                var first = Count;
                using var all = new Bitmap(value);
                for (var x = 0; x < value.Width; x += size.Width) Add(all.Clone(new Rectangle(x, 0, size.Width, size.Height), PixelFormat.Format32bppArgb));
                return first;
            }
            public void Clear() => _all.Clear();
            public bool ContainsKey(string? key) => IndexOfKey(key) >= 0;
            public int IndexOfKey(string? key) => string.IsNullOrEmpty(key) ? -1 : _all.FindIndex(p => string.Equals(p.Key, key, StringComparison.OrdinalIgnoreCase));
            public void SetKeyName(int index, string? name) => _all[index].Key = name ?? "";
            public void RemoveAt(int index) => _all.RemoveAt(index);
            public void RemoveByKey(string? key) { if (IndexOfKey(key) is var i and >= 0) RemoveAt(i); }
            public IEnumerator GetEnumerator() => Enumerable.Range(0, Count).Select(i => this[i]).ToArray().GetEnumerator();
            // What is given out is a copy: none of them can be found again.
            public bool Contains(Image image) => throw new NotSupportedException();
            public int IndexOf(Image image) => throw new NotSupportedException();
            public void Remove(Image image) => throw new NotSupportedException();
            bool IList.IsFixedSize => false;
            bool ICollection.IsSynchronized => false;
            object ICollection.SyncRoot => this;
            object? IList.this[int index] { get => this[index]; set => this[index] = (Image)value!; }
            int IList.Add(object? value) { Add((Image)value!); return Count - 1; }
            bool IList.Contains(object? value) => throw new NotSupportedException();
            int IList.IndexOf(object? value) => throw new NotSupportedException();
            void IList.Insert(int index, object? value) => throw new NotSupportedException();
            void IList.Remove(object? value) => throw new NotSupportedException();
            void ICollection.CopyTo(Array array, int index) { for (var i = 0; i < Count; i++) array.SetValue(this[i], index + i); }
        }
    }

    /// <summary>
    /// The pictures of a list, the way they lie in the resources of an app: after a mark pairs of how often and what byte,
    /// and in them a short head, a bitmap with all pictures, and one that says where they are not seen.
    /// </summary>
    [Serializable]
    public sealed class ImageListStreamer : ISerializable, IDisposable
    {
        private readonly byte[] _data;
        internal Size Size { get; }
        internal List<Bitmap> Pictures { get; } = [];

        private ImageListStreamer(SerializationInfo info, StreamingContext context)
        {
            _data = (byte[]?)info.GetValue("Data", typeof(byte[])) ?? [];
            var d = Unpack(_data);
            if (d is not [(byte)'I', (byte)'L', ..] || d.Length < 28) throw new InvalidDataException("This is no list of pictures.");
            int Word(int at) => BinaryPrimitives.ReadUInt16LittleEndian(d.AsSpan(at));
            var (count, flags) = (Word(4), Word(18));
            Size = new(Word(10), Word(12));
            var at = 28;
            var colors = new Dots(d, ref at);
            var hidden = (flags & 1) != 0 && at < d.Length ? new Dots(d, ref at) : null;
            var (w, h, across) = (Size.Width, Size.Height, Math.Max(1, colors.Width / Size.Width));
            for (var i = 0; i < count; i++)
            {
                var (x, y, to) = (i % across * w, i / across * h, new int[w * h]);
                for (var n = 0; n < to.Length; n++) to[n] = colors[x + n % w, y + n / w];
                // Where the colors do not say themselves how much is seen of them, the second bitmap does.
                if (colors.Bits != 32 || Array.TrueForAll(to, c => c >>> 24 == 0))
                    for (var n = 0; n < to.Length; n++) to[n] = hidden != null && (hidden[x + n % w, y + n / w] & 0xFFFFFF) != 0 ? 0 : to[n] | unchecked((int)0xFF000000);
                var picture = new Bitmap(w, h, PixelFormat.Format32bppArgb);
                var all = picture.LockBits(new(0, 0, w, h), ImageLockMode.WriteOnly, PixelFormat.Format32bppArgb);
                for (var row = 0; row < h; row++) Marshal.Copy(to, row * w, all.Scan0 + row * all.Stride, w);
                picture.UnlockBits(all);
                Pictures.Add(picture);
            }
        }

        private static byte[] Unpack(byte[] d)
        {
            if (!d.AsSpan().StartsWith("MSFt"u8)) return d;
            var to = new MemoryStream();
            for (var i = 4; i + 1 < d.Length; i += 2) for (var n = d[i]; n > 0; n--) to.WriteByte(d[i + 1]);
            return to.ToArray();
        }

        public void GetObjectData(SerializationInfo si, StreamingContext context) => si.AddValue("Data", _data);
        public void Dispose() { }

        /// <summary>A bitmap as it lies in a file. Its rows go from below to above.</summary>
        private sealed class Dots
        {
            private readonly byte[] _in;
            private readonly int _palette, _bits, _row;
            private readonly bool _isDown;
            public readonly int Width, Height, Bits;

            public Dots(byte[] d, ref int at)
            {
                int Int(int from) => BinaryPrimitives.ReadInt32LittleEndian(d.AsSpan(from));
                if (d[at] != 'B' || d[at + 1] != 'M') throw new InvalidDataException("There is no bitmap where one should be.");
                (_in, _palette, _bits) = (d, at + 14 + Int(at + 14), at + Int(at + 10));
                (Width, Height, Bits) = (Int(at + 18), Math.Abs(Int(at + 22)), BinaryPrimitives.ReadUInt16LittleEndian(d.AsSpan(at + 28)));
                _isDown = Int(at + 22) < 0;
                if (Int(at + 30) != 0 || Bits is not (1 or 4 or 8 or 16 or 24 or 32)) throw new NotSupportedException($"Pictures with {Bits} bits for each dot, written in the way {Int(at + 30)}, are not read.");
                _row = (Width * Bits + 31) / 32 * 4;
                at = _bits + _row * Height;
            }

            /// <summary>The color of a dot. What stands in its highest byte counts with 32 bits only.</summary>
            public int this[int x, int y]
            {
                get
                {
                    var row = _bits + (_isDown ? y : Height - 1 - y) * _row;
                    var at = row + x * Bits / 8;
                    if (Bits <= 8) return BinaryPrimitives.ReadInt32LittleEndian(_in.AsSpan(_palette + 4 * (_in[at] >> 8 - Bits - x * Bits % 8 & (1 << Bits) - 1))) & 0xFFFFFF;
                    if (Bits == 32) return BinaryPrimitives.ReadInt32LittleEndian(_in.AsSpan(at));
                    if (Bits == 24) return _in[at] | _in[at + 1] << 8 | _in[at + 2] << 16;
                    var c = BinaryPrimitives.ReadUInt16LittleEndian(_in.AsSpan(at));
                    static int Whole(int five) => five << 3 | five >> 2;
                    return Whole(c & 31) | Whole(c >> 5 & 31) << 8 | Whole(c >> 10 & 31) << 16;
                }
            }
        }
    }
}

namespace System.Windows.Forms
{
    using System.Drawing.Printing;
    using System.Printing;
    using Portable.Printing;
    using W = System.Windows.Controls;

    /// <summary>Asks for a printer with the dialog of WPF, and hands the answer to System.Drawing.</summary>
    public sealed class PrintDialog : CommonDialog
    {
        private PrinterSettings? _settings;

        public PrintDocument? Document
        {
            get;
            set { field = value; _settings = value?.PrinterSettings; }
        }
        public PrinterSettings PrinterSettings
        {
            get => _settings ??= new();
            set => _settings = value == Document?.PrinterSettings ? value : value ?? new();
        }
        public bool AllowSomePages { get; set; }
        public bool AllowCurrentPage { get; set; }
        public bool AllowSelection { get; set; }
        public bool AllowPrintToFile { get; set; } = true;
        public bool PrintToFile { get; set; }
        public bool UseEXDialog { get; set; }
        public bool ShowHelp { get; set; }
        public bool ShowNetwork { get; set; } = true;

        public override void Reset()
        {
            (Document, _settings) = (null, null);
            (AllowSomePages, AllowCurrentPage, AllowSelection, AllowPrintToFile, PrintToFile, ShowHelp, ShowNetwork) = (false, false, false, true, false, false, true);
        }

        protected override bool RunDialog(IntPtr hwndOwner) => OnUi(() =>
        {
            var s = PrinterSettings;
            // On Windows what prints afterwards knows nothing of our printer that writes files.
            var known = PrinterSettings.InstalledPrinters.Cast<string>().ToHashSet();
            Printers.Only = p => known.Contains(p.Name);
            try
            {
                var d = new W.PrintDialog { UserPageRangeEnabled = AllowSomePages, CurrentPageEnabled = AllowCurrentPage, SelectedPagesEnabled = AllowSelection };
                if (AllowSomePages)
                {
                    d.MaxPage = (uint)Math.Max(1, s.MaximumPage);
                    d.MinPage = (uint)Math.Clamp(s.MinimumPage, 1, (int)d.MaxPage);
                    if (s is { FromPage: > 0 } && s.ToPage >= s.FromPage) d.PageRange = new(s.FromPage, s.ToPage);
                }
                d.PageRangeSelection = s.PrintRange switch
                {
                    PrintRange.SomePages when AllowSomePages => W.PageRangeSelection.UserPages,
                    PrintRange.CurrentPage when AllowCurrentPage => W.PageRangeSelection.CurrentPage,
                    PrintRange.Selection when AllowSelection => W.PageRangeSelection.SelectedPages,
                    _ => W.PageRangeSelection.AllPages,
                };
                if (Printers.Find(s.PrinterName) is { } now) d.PrintQueue = new LocalPrintServer().GetPrintQueue(now.Name);
                d.PrintTicket = TicketOf(s);
                if (d.ShowDialog() != true) return false;
                Take(d, s);
                // It looks again at what its pages are like.
                if (Document is { } document) document.PrinterSettings = s;
                return true;
            }
            finally { Printers.Only = null; }
        });

        // System.Drawing measures paper in hundredths of an inch.

        private static PrintTicket TicketOf(PrinterSettings s)
        {
            var t = new PrintTicket { CopyCount = Math.Max((short)1, s.Copies), Collation = s.Collate ? Collation.Collated : Collation.Uncollated };
            if (s.Duplex is Duplex.Simplex or Duplex.Horizontal or Duplex.Vertical) t.Duplexing = s.Duplex switch { Duplex.Vertical => Duplexing.TwoSidedLongEdge, Duplex.Horizontal => Duplexing.TwoSidedShortEdge, _ => Duplexing.OneSided };
            if (!s.IsValid) return t;
            var page = s.DefaultPageSettings;
            t.PageOrientation = page.Landscape ? PageOrientation.Landscape : PageOrientation.Portrait;
            if (page.PaperSize is { Width: > 0, Height: > 0 } size) t.PageMediaSize = new(size.Width * .96, size.Height * .96);
            if (!page.Color) t.OutputColor = OutputColor.Monochrome;
            return t;
        }

        private static void Take(W.PrintDialog d, PrinterSettings s)
        {
            var t = d.PrintTicket;
            s.PrinterName = d.PrintQueue.FullName;
            s.Copies = (short)Math.Clamp(t.CopyCount ?? 1, 1, short.MaxValue);
            s.Collate = t.Collation != Collation.Uncollated;
            if (s.CanDuplex) s.Duplex = t.Duplexing switch { Duplexing.TwoSidedLongEdge => Duplex.Vertical, Duplexing.TwoSidedShortEdge => Duplex.Horizontal, _ => Duplex.Simplex };
            var page = s.DefaultPageSettings;
            page.Landscape = t.PageOrientation is PageOrientation.Landscape or PageOrientation.ReverseLandscape;
            page.Color = t.OutputColor is not (OutputColor.Monochrome or OutputColor.Grayscale);
            if (t.PageMediaSize is { Width: { } w, Height: { } h })
            {
                var (across, down) = ((int)Math.Round(w / .96), (int)Math.Round(h / .96));
                page.PaperSize = s.PaperSizes.Cast<PaperSize>().FirstOrDefault(p => Math.Abs(p.Width - across) <= 4 && Math.Abs(p.Height - down) <= 4) ?? new("Custom", across, down);
            }
            s.PrintRange = d.PageRangeSelection switch
            {
                W.PageRangeSelection.UserPages => PrintRange.SomePages,
                W.PageRangeSelection.CurrentPage => PrintRange.CurrentPage,
                W.PageRangeSelection.SelectedPages => PrintRange.Selection,
                _ => PrintRange.AllPages,
            };
            if (s.PrintRange == PrintRange.SomePages) (s.FromPage, s.ToPage) = (d.PageRange.PageFrom, d.PageRange.PageTo);
        }
    }
}

namespace System.Windows.Forms
{
    using System.ComponentModel;
    using System.Drawing;
    using Point = System.Drawing.Point;
    using Size = System.Drawing.Size;

    // The small things that controls are told, with the numbers that compiled code has for them.

    [Flags] public enum AnchorStyles { None = 0, Top = 1, Bottom = 2, Left = 4, Right = 8 }
    public enum DockStyle { None = 0, Top = 1, Bottom = 2, Left = 3, Right = 4, Fill = 5 }
    public enum AutoScaleMode { None = 0, Font = 1, Dpi = 2, Inherit = 3 }
    public enum AutoSizeMode { GrowAndShrink = 0, GrowOnly = 1 }
    public enum BorderStyle { None = 0, FixedSingle = 1, Fixed3D = 2 }
    public enum CharacterCasing { Normal = 0, Upper = 1, Lower = 2 }
    public enum CheckState { Unchecked = 0, Checked = 1, Indeterminate = 2 }
    public enum CloseReason { None = 0, WindowsShutDown = 1, MdiFormClosing = 2, UserClosing = 3, TaskManagerClosing = 4, FormOwnerClosing = 5, ApplicationExitCall = 6 }
    public enum ColumnHeaderStyle { None = 0, Nonclickable = 1, Clickable = 2 }
    public enum ComboBoxStyle { Simple = 0, DropDown = 1, DropDownList = 2 }
    public enum DateTimePickerFormat { Long = 1, Short = 2, Time = 4, Custom = 8 }
    public enum FixedPanel { None = 0, Panel1 = 1, Panel2 = 2 }
    public enum FlatStyle { Flat = 0, Popup = 1, Standard = 2, System = 3 }
    public enum FlowDirection { LeftToRight = 0, TopDown = 1, RightToLeft = 2, BottomUp = 3 }
    public enum FormBorderStyle { None = 0, FixedSingle = 1, Fixed3D = 2, FixedDialog = 3, Sizable = 4, FixedToolWindow = 5, SizableToolWindow = 6 }
    public enum FormStartPosition { Manual = 0, CenterScreen = 1, WindowsDefaultLocation = 2, WindowsDefaultBounds = 3, CenterParent = 4 }
    public enum FormWindowState { Normal = 0, Minimized = 1, Maximized = 2 }
    public enum HorizontalAlignment { Left = 0, Right = 1, Center = 2 }
    public enum ImageLayout { None = 0, Tile = 1, Center = 2, Stretch = 3, Zoom = 4 }
    public enum Orientation { Horizontal = 0, Vertical = 1 }
    public enum PictureBoxSizeMode { Normal = 0, StretchImage = 1, AutoSize = 2, CenterImage = 3, Zoom = 4 }
    public enum ProgressBarStyle { Blocks = 0, Continuous = 1, Marquee = 2 }
    public enum RightToLeft { No = 0, Yes = 1, Inherit = 2 }
    public enum ScrollBars { None = 0, Horizontal = 1, Vertical = 2, Both = 3 }
    public enum ScrollEventType { SmallDecrement = 0, SmallIncrement = 1, LargeDecrement = 2, LargeIncrement = 3, ThumbPosition = 4, ThumbTrack = 5, First = 6, Last = 7, EndScroll = 8 }
    public enum ScrollOrientation { HorizontalScroll = 0, VerticalScroll = 1 }
    public enum SelectionMode { None = 0, One = 1, MultiSimple = 2, MultiExtended = 3 }
    public enum SizeType { AutoSize = 0, Absolute = 1, Percent = 2 }
    public enum SortOrder { None = 0, Ascending = 1, Descending = 2 }
    public enum TextImageRelation { Overlay = 0, ImageAboveText = 1, TextAboveImage = 2, ImageBeforeText = 4, TextBeforeImage = 8 }
    public enum TickStyle { None = 0, TopLeft = 1, BottomRight = 2, Both = 3 }
    public enum ToolStripGripStyle { Hidden = 0, Visible = 1 }
    public enum ToolStripItemAlignment { Left = 0, Right = 1 }
    public enum ToolStripItemDisplayStyle { None = 0, Text = 1, Image = 2, ImageAndText = 3 }
    public enum TreeViewAction { Unknown = 0, ByKeyboard = 1, ByMouse = 2, Collapse = 3, Expand = 4 }
    public enum View { LargeIcon = 0, Details = 1, SmallIcon = 2, List = 3, Tile = 4 }
    public enum ImeMode { Inherit = -1, NoControl = 0, On = 1, Off = 2, Disable = 3, Hiragana = 4, Katakana = 5, KatakanaHalf = 6, AlphaFull = 7, Alpha = 8, HangulFull = 9, Hangul = 10, Close = 11, OnHalf = 12 }
    public enum DrawMode { Normal = 0, OwnerDrawFixed = 1, OwnerDrawVariable = 2 }
    public enum ColorDepth { Depth4Bit = 4, Depth8Bit = 8, Depth16Bit = 16, Depth24Bit = 24, Depth32Bit = 32 }
    public enum HelpNavigator { Topic = -2147483647, TableOfContents = -2147483646, Index = -2147483645, Find = -2147483644, AssociateIndex = -2147483643, KeywordIndex = -2147483642, TopicId = -2147483641 }
    public enum ErrorIconAlignment { TopLeft = 0, TopRight = 1, MiddleLeft = 2, MiddleRight = 3, BottomLeft = 4, BottomRight = 5 }
    public enum ErrorBlinkStyle { BlinkIfDifferentError = 0, AlwaysBlink = 1, NeverBlink = 2 }
    public enum MaskFormat { ExcludePromptAndLiterals = 0, IncludePrompt = 1, IncludeLiterals = 2, IncludePromptAndLiterals = 3 }
    public enum InsertKeyMode { Default = 0, Insert = 1, Overwrite = 2 }
    public enum StatusBarPanelAutoSize { None = 1, Spring = 2, Contents = 3 }
    public enum StatusBarPanelBorderStyle { None = 1, Raised = 2, Sunken = 3 }
    public enum StatusBarPanelStyle { Text = 1, OwnerDraw = 2 }
    public enum TableLayoutPanelCellBorderStyle { None = 0, Single = 1, Inset = 2, InsetDouble = 3, Outset = 4, OutsetDouble = 5, OutsetPartial = 6 }
    public enum ToolStripDropDownCloseReason { AppFocusChange = 0, AppClicked = 1, ItemClicked = 2, Keyboard = 3, CloseCalled = 4 }
    public enum ButtonBorderStyle { None = 0, Dotted = 1, Dashed = 2, Solid = 3, Inset = 4, Outset = 5 }
    [Flags] public enum BoundsSpecified { None = 0, X = 1, Y = 2, Location = 3, Width = 4, Height = 8, Size = 12, All = 15 }
    [Flags]
    public enum DrawItemState { None = 0, Selected = 1, Grayed = 2, Disabled = 4, Checked = 8, Focus = 16, Default = 32, HotLight = 64, Inactive = 128, NoAccelerator = 256, NoFocusRect = 512, ComboBoxEdit = 4096 }
    [Flags]
    public enum TextFormatFlags
    {
        Default = 0, GlyphOverhangPadding = 0, Left = 0, Top = 0, HorizontalCenter = 1, Right = 2, VerticalCenter = 4, Bottom = 8, WordBreak = 0x10, SingleLine = 0x20, ExpandTabs = 0x40, NoClipping = 0x100, ExternalLeading = 0x200,
        NoPrefix = 0x800, Internal = 0x1000, TextBoxControl = 0x2000, PathEllipsis = 0x4000, EndEllipsis = 0x8000, ModifyString = 0x10000, RightToLeft = 0x20000, WordEllipsis = 0x40000, NoFullWidthCharacterBreak = 0x80000,
        HidePrefix = 0x100000, PrefixOnly = 0x200000, PreserveGraphicsClipping = 0x1000000, PreserveGraphicsTranslateTransform = 0x2000000, NoPadding = 0x10000000, LeftAndRightPadding = 0x20000000,
    }
    [Flags] public enum MouseButtons { None = 0, Left = 0x100000, Right = 0x200000, Middle = 0x400000, XButton1 = 0x800000, XButton2 = 0x1000000 }
    [Flags] public enum DragDropEffects { None = 0, Copy = 1, Move = 2, Link = 4, Scroll = int.MinValue, All = Copy | Move | Scroll }
    [Flags]
    public enum ControlStyles
    {
        ContainerControl = 1, UserPaint = 2, Opaque = 4, ResizeRedraw = 0x10, FixedWidth = 0x20, FixedHeight = 0x40, StandardClick = 0x100, Selectable = 0x200, UserMouse = 0x400,
        SupportsTransparentBackColor = 0x800, StandardDoubleClick = 0x1000, AllPaintingInWmPaint = 0x2000, CacheText = 0x4000, EnableNotifyMessage = 0x8000, DoubleBuffer = 0x10000,
        OptimizedDoubleBuffer = 0x20000, UseTextForAccessibility = 0x40000,
    }

    /// <summary>The keys, with the numbers that Windows has for them.</summary>
    [Flags]
    public enum Keys
    {
        None = 0, LButton = 1, RButton = 2, Cancel = 3, MButton = 4, Back = 8, Tab = 9, LineFeed = 10, Clear = 12, Return = 13, Enter = 13, ShiftKey = 16, ControlKey = 17, Menu = 18, Pause = 19, Capital = 20, CapsLock = 20,
        Escape = 27, Space = 32, Prior = 33, PageUp = 33, Next = 34, PageDown = 34, End = 35, Home = 36, Left = 37, Up = 38, Right = 39, Down = 40, Select = 41, Print = 42, Execute = 43, Snapshot = 44, PrintScreen = 44,
        Insert = 45, Delete = 46, Help = 47, D0 = 48, D1, D2, D3, D4, D5, D6, D7, D8, D9, A = 65, B, C, D, E, F, G, H, I, J, K, L, M, N, O, P, Q, R, S, T, U, V, W, X, Y, Z, LWin = 91, RWin = 92, Apps = 93, Sleep = 95,
        NumPad0 = 96, NumPad1, NumPad2, NumPad3, NumPad4, NumPad5, NumPad6, NumPad7, NumPad8, NumPad9, Multiply = 106, Add = 107, Separator = 108, Subtract = 109, Decimal = 110, Divide = 111,
        F1 = 112, F2, F3, F4, F5, F6, F7, F8, F9, F10, F11, F12, F13, F14, F15, F16, F17, F18, F19, F20, F21, F22, F23, F24, NumLock = 144, Scroll = 145, LShiftKey = 160, RShiftKey = 161, LControlKey = 162, RControlKey = 163,
        LMenu = 164, RMenu = 165, OemSemicolon = 186, Oem1 = 186, Oemplus = 187, Oemcomma = 188, OemMinus = 189, OemPeriod = 190, OemQuestion = 191, Oem2 = 191, Oemtilde = 192, Oem3 = 192, OemOpenBrackets = 219, Oem4 = 219,
        OemPipe = 220, Oem5 = 220, OemCloseBrackets = 221, Oem6 = 221, OemQuotes = 222, Oem7 = 222, Oem8 = 223, OemBackslash = 226, Oem102 = 226, ProcessKey = 229, Packet = 231,
        KeyCode = 0xFFFF, Shift = 0x10000, Control = 0x20000, Alt = 0x40000, Modifiers = unchecked((int)0xFFFF0000),
    }

    [Serializable]
    public struct Padding : IEquatable<Padding>
    {
        // The resources of a form that can be translated keep such values under the names of these fields.
        private bool _all;
        private int _top, _left, _right, _bottom;

        public static readonly Padding Empty = new(0);
        public Padding(int all) : this(all, all, all, all) { }
        public Padding(int left, int top, int right, int bottom) => (_left, _top, _right, _bottom, _all) = (left, top, right, bottom, left == top && left == right && left == bottom);
        public int Left { readonly get => _left; set => this = new(value, _top, _right, _bottom); }
        public int Top { readonly get => _top; set => this = new(_left, value, _right, _bottom); }
        public int Right { readonly get => _right; set => this = new(_left, _top, value, _bottom); }
        public int Bottom { readonly get => _bottom; set => this = new(_left, _top, _right, value); }
        public int All { readonly get => _all ? _top : -1; set => this = new(value); }
        public readonly int Horizontal => Left + Right;
        public readonly int Vertical => Top + Bottom;
        public readonly Size Size => new(Horizontal, Vertical);
        public readonly bool Equals(Padding other) => (Left, Top, Right, Bottom) == (other.Left, other.Top, other.Right, other.Bottom);
        public override readonly bool Equals(object? other) => other is Padding p && Equals(p);
        public override readonly int GetHashCode() => (Left, Top, Right, Bottom).GetHashCode();
        public static bool operator ==(Padding a, Padding b) => a.Equals(b);
        public static bool operator !=(Padding a, Padding b) => !a.Equals(b);
        public static Padding Add(Padding a, Padding b) => a + b;
        public static Padding operator +(Padding a, Padding b) => new(a.Left + b.Left, a.Top + b.Top, a.Right + b.Right, a.Bottom + b.Bottom);
        public static Padding operator -(Padding a, Padding b) => new(a.Left - b.Left, a.Top - b.Top, a.Right - b.Right, a.Bottom - b.Bottom);
        public override readonly string ToString() => $"{{Left={Left},Top={Top},Right={Right},Bottom={Bottom}}}";
        internal readonly Thickness Thick => new(Left, Top, Right, Bottom);
    }

    /// <summary>A message of a window. None come here: no control has a window of its own.</summary>
    public struct Message
    {
        public IntPtr HWnd { get; set; }
        public int Msg { get; set; }
        public IntPtr WParam { get; set; }
        public IntPtr LParam { get; set; }
        public IntPtr Result { get; set; }
        public static Message Create(IntPtr hWnd, int msg, IntPtr wparam, IntPtr lparam) => new() { HWnd = hWnd, Msg = msg, WParam = wparam, LParam = lparam };
    }

    public interface IMessageFilter { bool PreFilterMessage(ref Message m); }

    public class CreateParams
    {
        public string? Caption { get; set; }
        public string? ClassName { get; set; }
        public int ClassStyle { get; set; }
        public int Style { get; set; }
        public int ExStyle { get; set; }
        public int X { get; set; }
        public int Y { get; set; }
        public int Width { get; set; }
        public int Height { get; set; }
        public IntPtr Parent { get; set; }
        public object? Param { get; set; }
    }

    // What events tell.

    public class MouseEventArgs(MouseButtons button, int clicks, int x, int y, int delta) : EventArgs
    {
        public MouseButtons Button => button;
        public int Clicks => clicks;
        public int X => x;
        public int Y => y;
        public int Delta => delta;
        public Point Location => new(x, y);
    }

    public class HandledMouseEventArgs(MouseButtons button, int clicks, int x, int y, int delta, bool defaultHandledValue) : MouseEventArgs(button, clicks, x, y, delta)
    {
        public HandledMouseEventArgs(MouseButtons button, int clicks, int x, int y, int delta) : this(button, clicks, x, y, delta, false) { }
        public bool Handled { get; set; } = defaultHandledValue;
    }

    public class KeyEventArgs(Keys keyData) : EventArgs
    {
        private bool _suppress;
        public Keys KeyData => keyData;
        public Keys KeyCode => keyData & Keys.KeyCode;
        public int KeyValue => (int)KeyCode;
        public Keys Modifiers => keyData & Keys.Modifiers;
        public bool Alt => (keyData & Keys.Alt) != 0;
        public bool Control => (keyData & Keys.Control) != 0;
        public virtual bool Shift => (keyData & Keys.Shift) != 0;
        public bool Handled { get; set; }
        public bool SuppressKeyPress { get => _suppress; set => _suppress = Handled = value; }
    }

    public class KeyPressEventArgs(char keyChar) : EventArgs
    {
        public char KeyChar { get; set; } = keyChar;
        public bool Handled { get; set; }
    }

    public class PreviewKeyDownEventArgs(Keys keyData) : EventArgs
    {
        public Keys KeyData => keyData;
        public Keys KeyCode => keyData & Keys.KeyCode;
        public Keys Modifiers => keyData & Keys.Modifiers;
        public bool IsInputKey { get; set; }
    }

    public class PaintEventArgs(Graphics graphics, Rectangle clipRect) : EventArgs, IDisposable
    {
        public Graphics Graphics => graphics;
        public Rectangle ClipRectangle => clipRect;
        public void Dispose() { Dispose(true); GC.SuppressFinalize(this); }
        protected virtual void Dispose(bool disposing) { }
    }

    public sealed class LayoutEventArgs(IComponent? affectedComponent, string? affectedProperty) : EventArgs
    {
        public LayoutEventArgs(Control? affectedControl, string? affectedProperty) : this((IComponent?)affectedControl, affectedProperty) { }
        public IComponent? AffectedComponent => affectedComponent;
        public Control? AffectedControl => affectedComponent as Control;
        public string? AffectedProperty => affectedProperty;
    }

    public class ControlEventArgs(Control? control) : EventArgs { public Control? Control => control; }
    public class FormClosingEventArgs(CloseReason closeReason, bool cancel) : CancelEventArgs(cancel) { public CloseReason CloseReason => closeReason; }
    public class FormClosedEventArgs(CloseReason closeReason) : EventArgs { public CloseReason CloseReason => closeReason; }
    public class LinkLabelLinkClickedEventArgs(MouseButtons button) : EventArgs { public MouseButtons Button => button; }
    public class SplitterEventArgs(int x, int y, int splitX, int splitY) : EventArgs
    {
        public int X => x;
        public int Y => y;
        public int SplitX { get; set; } = splitX;
        public int SplitY { get; set; } = splitY;
    }
    public class ScrollEventArgs(ScrollEventType type, int oldValue, int newValue, ScrollOrientation scroll) : EventArgs
    {
        public ScrollEventArgs(ScrollEventType type, int newValue) : this(type, -1, newValue, ScrollOrientation.HorizontalScroll) { }
        public ScrollEventArgs(ScrollEventType type, int newValue, ScrollOrientation scroll) : this(type, -1, newValue, scroll) { }
        public ScrollEventArgs(ScrollEventType type, int oldValue, int newValue) : this(type, oldValue, newValue, ScrollOrientation.HorizontalScroll) { }
        public ScrollEventType Type => type;
        public int OldValue => oldValue;
        public int NewValue { get; set; } = newValue;
        public ScrollOrientation ScrollOrientation => scroll;
    }
    public class ItemCheckEventArgs(int index, CheckState newCheckValue, CheckState currentValue) : EventArgs
    {
        public int Index => index;
        public CheckState NewValue { get; set; } = newCheckValue;
        public CheckState CurrentValue => currentValue;
    }
    public class TreeViewEventArgs(TreeNode? node, TreeViewAction action) : EventArgs
    {
        public TreeViewEventArgs(TreeNode? node) : this(node, TreeViewAction.Unknown) { }
        public TreeNode? Node => node;
        public TreeViewAction Action => action;
    }
    public class TreeViewCancelEventArgs(TreeNode? node, bool cancel, TreeViewAction action) : CancelEventArgs(cancel)
    {
        public TreeNode? Node => node;
        public TreeViewAction Action => action;
    }
    public class ToolStripDropDownClosedEventArgs(ToolStripDropDownCloseReason reason) : EventArgs { public ToolStripDropDownCloseReason CloseReason => reason; }
    public class StatusBarPanelClickEventArgs(StatusBarPanel statusBarPanel, MouseButtons button, int clicks, int x, int y) : MouseEventArgs(button, clicks, x, y, 0) { public StatusBarPanel StatusBarPanel => statusBarPanel; }
    public class ToolStripItemClickedEventArgs(ToolStripItem clickedItem) : EventArgs { public ToolStripItem ClickedItem => clickedItem; }

    public delegate void MouseEventHandler(object? sender, MouseEventArgs e);
    public delegate void KeyEventHandler(object? sender, KeyEventArgs e);
    public delegate void KeyPressEventHandler(object? sender, KeyPressEventArgs e);
    public delegate void PreviewKeyDownEventHandler(object? sender, PreviewKeyDownEventArgs e);
    public delegate void PaintEventHandler(object? sender, PaintEventArgs e);
    public delegate void LayoutEventHandler(object? sender, LayoutEventArgs e);
    public delegate void ControlEventHandler(object? sender, ControlEventArgs e);
    public delegate void FormClosingEventHandler(object? sender, FormClosingEventArgs e);
    public delegate void FormClosedEventHandler(object? sender, FormClosedEventArgs e);
    public delegate void LinkLabelLinkClickedEventHandler(object? sender, LinkLabelLinkClickedEventArgs e);
    public delegate void SplitterEventHandler(object? sender, SplitterEventArgs e);
    public delegate void ScrollEventHandler(object? sender, ScrollEventArgs e);
    public delegate void ItemCheckEventHandler(object? sender, ItemCheckEventArgs e);
    public delegate void TreeViewEventHandler(object? sender, TreeViewEventArgs e);
    public delegate void TreeViewCancelEventHandler(object? sender, TreeViewCancelEventArgs e);
    public delegate void ToolStripItemClickedEventHandler(object? sender, ToolStripItemClickedEventArgs e);
    public delegate void ToolStripDropDownClosedEventHandler(object? sender, ToolStripDropDownClosedEventArgs e);
    public delegate void StatusBarPanelClickEventHandler(object? sender, StatusBarPanelClickEventArgs e);
}
#endif

#if BUILD_WINDOWSFORMSINTEGRATION
using Documents = System.Windows.Documents;
using System.Collections;
using System.ComponentModel;
using System.Windows.Input;
using System.Windows.Markup;
using System.Windows.Media;
using W = System.Windows.Controls;
[assembly: XmlnsDefinition("http://schemas.microsoft.com/winfx/2006/xaml/presentation", "System.Windows.Forms.Integration")]

namespace System.Windows.Forms.Integration
{
    public class ChildChangedEventArgs(object? previousChild) : EventArgs { public object? PreviousChild => previousChild; }

    public class IntegrationExceptionEventArgs(bool throwException, Exception exception) : EventArgs
    {
        public Exception Exception => exception;
        public bool ThrowException { get; set; } = throwException;
    }
    public class LayoutExceptionEventArgs(Exception exception) : IntegrationExceptionEventArgs(true, exception);
    public class PropertyMappingExceptionEventArgs(Exception exception, string propertyName, object? propertyValue) : IntegrationExceptionEventArgs(true, exception)
    {
        public string PropertyName => propertyName;
        public object? PropertyValue => propertyValue;
    }

    public delegate void PropertyTranslator(object host, string propertyName, object value);

    /// <summary>Who hears of a property of the host, to tell the one that is in it.</summary>
    public class PropertyMap(object? source)
    {
        private readonly Dictionary<string, PropertyTranslator?> _all = [];
        private readonly Dictionary<string, PropertyTranslator> _usual = [];
        public PropertyMap() : this(null) { }
        protected object? SourceObject => source;
        internal void Usually(string name, PropertyTranslator how) => _usual[name] = _all.TryAdd(name, how) ? how : how;

        public PropertyTranslator? this[string propertyName] { get => _all.GetValueOrDefault(propertyName); set => _all[propertyName] = value; }
        public ICollection Keys => _all.Keys;
        public ICollection Values => _all.Values;
        public event EventHandler<PropertyMappingExceptionEventArgs>? PropertyMappingError;
        public void Add(string propertyName, PropertyTranslator translator) { if (Contains(propertyName)) throw new ArgumentException($"There is one for {propertyName} already.", nameof(propertyName)); _all[propertyName] = translator; }
        public bool Contains(string propertyName) => _all.ContainsKey(propertyName);
        public void Remove(string propertyName) => _all.Remove(propertyName);
        public void Clear() => _all.Clear();
        public void Reset(string propertyName) { if (_usual.TryGetValue(propertyName, out var t)) { _all[propertyName] = t; Apply(propertyName); } else Remove(propertyName); }
        public void ResetAll() { _all.Clear(); foreach (var (name, _) in _usual) Reset(name); }
        public void ApplyAll() { foreach (var name in _all.Keys.ToArray()) Apply(name); }
        public void Apply(string propertyName)
        {
            if (source == null || !_all.TryGetValue(propertyName, out var t) || t == null) return;
            var value = TypeDescriptor.GetProperties(source)[propertyName]?.GetValue(source);
            try { t(source, propertyName, value!); }
            catch (Exception e)
            {
                var args = new PropertyMappingExceptionEventArgs(e, propertyName, value);
                PropertyMappingError?.Invoke(source, args);
                if (args.ThrowException) throw;
            }
        }
    }

    /// <summary>
    /// A control of Windows Forms in a page of WPF. There it has a window of its own; here it is made of elements of WPF itself,
    /// and simply lies in the page like everything else.
    /// </summary>
    [ContentProperty(nameof(Child))]
    public class WindowsFormsHost : FrameworkElement, IDisposable
    {
        public static readonly DependencyProperty BackgroundProperty = W.Control.BackgroundProperty.AddOwner(typeof(WindowsFormsHost), Told());
        public static readonly DependencyProperty ForegroundProperty = Documents.TextElement.ForegroundProperty.AddOwner(typeof(WindowsFormsHost), Told());
        public static readonly DependencyProperty FontFamilyProperty = Documents.TextElement.FontFamilyProperty.AddOwner(typeof(WindowsFormsHost), Told());
        public static readonly DependencyProperty FontSizeProperty = Documents.TextElement.FontSizeProperty.AddOwner(typeof(WindowsFormsHost), Told());
        public static readonly DependencyProperty FontStyleProperty = Documents.TextElement.FontStyleProperty.AddOwner(typeof(WindowsFormsHost), Told());
        public static readonly DependencyProperty FontWeightProperty = Documents.TextElement.FontWeightProperty.AddOwner(typeof(WindowsFormsHost), Told());
        public static readonly DependencyProperty PaddingProperty = W.Control.PaddingProperty.AddOwner(typeof(WindowsFormsHost), Told());
        public static readonly DependencyProperty TabIndexProperty = W.Control.TabIndexProperty.AddOwner(typeof(WindowsFormsHost), Told());
        private static FrameworkPropertyMetadata Told() => new((o, e) => ((WindowsFormsHost)o).PropertyMap.Apply(e.Property.Name));

        private Place? _place;

        public WindowsFormsHost()
        {
            PropertyMap = new(this);
            PropertyMap.Usually(nameof(Background), (_, _, v) => { if (Child != null && v is SolidColorBrush { Color: var c }) Child.BackColor = System.Drawing.Color.FromArgb(c.A, c.R, c.G, c.B); });
            PropertyMap.Usually(nameof(Foreground), (_, _, v) => { if (Child != null && v is SolidColorBrush { Color: var c } && ReadLocalValue(ForegroundProperty) != DependencyProperty.UnsetValue) Child.ForeColor = System.Drawing.Color.FromArgb(c.A, c.R, c.G, c.B); });
            PropertyMap.Usually(nameof(Padding), (_, _, v) => { if (Child != null && v is Thickness t && t != default) Child.Padding = new((int)t.Left, (int)t.Top, (int)t.Right, (int)t.Bottom); });
            // The font comes to it by itself: it lies in the same tree.
        }

        public PropertyMap PropertyMap { get; }
        public Brush? Background { get => (Brush?)GetValue(BackgroundProperty); set => SetValue(BackgroundProperty, value); }
        public Brush? Foreground { get => (Brush?)GetValue(ForegroundProperty); set => SetValue(ForegroundProperty, value); }
        public FontFamily FontFamily { get => (FontFamily)GetValue(FontFamilyProperty)!; set => SetValue(FontFamilyProperty, value); }
        public double FontSize { get => (double)GetValue(FontSizeProperty)!; set => SetValue(FontSizeProperty, value); }
        public FontStyle FontStyle { get => (FontStyle)GetValue(FontStyleProperty)!; set => SetValue(FontStyleProperty, value); }
        public FontWeight FontWeight { get => (FontWeight)GetValue(FontWeightProperty)!; set => SetValue(FontWeightProperty, value); }
        public Thickness Padding { get => (Thickness)GetValue(PaddingProperty)!; set => SetValue(PaddingProperty, value); }
        public int TabIndex { get => (int)GetValue(TabIndexProperty)!; set => SetValue(TabIndexProperty, value); }
        public IntPtr Handle => Child?.Handle ?? IntPtr.Zero;

        public event EventHandler<ChildChangedEventArgs>? ChildChanged;
    #pragma warning disable CS0067 // Their layout is ours, and does not fail by itself.
        public event EventHandler<LayoutExceptionEventArgs>? LayoutError;
    #pragma warning restore CS0067

        public Control? Child
        {
            get;
            set
            {
                if (field == value) return;
                if (value is Form form)
                {
                    if (form.TopLevel) throw new ArgumentException("The child control cannot be a top-level form.", nameof(value));
                    form.ControlBox = false;
                }
                var was = field;
                if (_place != null) { RemoveVisualChild(_place); RemoveLogicalChild(_place); _place.Child = null; _place = null; }
                field = value;
                if (value != null) { _place = new(value); AddLogicalChild(_place); AddVisualChild(_place); value.Visible = true; }
                PropertyMap.ApplyAll();
                InvalidateMeasure();
                ChildChanged?.Invoke(this, new(was));
            }
        }

        protected override int VisualChildrenCount => _place == null ? 0 : 1;
        protected override Visual GetVisualChild(int index) => _place ?? throw new ArgumentOutOfRangeException(nameof(index));
        protected override IEnumerator LogicalChildren => _place == null ? Array.Empty<object>().GetEnumerator() : new[] { _place }.GetEnumerator();
        protected override Size MeasureOverride(Size constraint) { if (_place == null) return default; _place.Measure(constraint); return _place.DesiredSize; }
        protected override Size ArrangeOverride(Size finalSize) { _place?.Arrange(new(finalSize)); return finalSize; }

        public virtual bool TabInto(TraversalRequest request) => _place?.MoveFocus(request) == true;
        public static void EnableWindowsFormsInterop() { }
        public void Dispose() { Dispose(true); GC.SuppressFinalize(this); }
        protected virtual void Dispose(bool disposing) { if (disposing) Child?.Dispose(); }
    }

    /// <summary>Something of WPF among controls of Windows Forms.</summary>
    [ContentProperty(nameof(Child))]
    public class ElementHost : Control
    {
        private W.Grid? _container;
        public ElementHost() => PropertyMap = new(this);
        protected override System.Drawing.Size DefaultSize => new(200, 100);
        public PropertyMap PropertyMap { get; }
        public bool BackColorTransparent { get; set; }
        public override bool Focused => ContainsFocus;
        public W.Panel HostContainer => _container ??= new W.Grid();
        public event EventHandler<ChildChangedEventArgs>? ChildChanged;
        public UIElement? Child
        {
            get;
            set
            {
                if (field == value) return;
                var was = field;
                HostContainer.Children.Clear();
                field = value;
                if (value != null) HostContainer.Children.Add(value);
                if (AutoSize) Parent?.PerformLayout();
                ChildChanged?.Invoke(this, new(was));
            }
        }
        internal override FrameworkElement Make() => (FrameworkElement)HostContainer;
        public static void EnableModelessKeyboardInterop(Window window) { }
    }
}

#pragma warning restore
#endif

#if BUILD_MSCORLIB
extern alias real;
using System.Collections.Generic;
using System.Threading.Tasks;
using System.Threading;

#nullable enable
namespace System
{
    /// <summary>Framework apps can test for a ClickOnce identity even in a domain without one.</summary>
    public sealed class ActivationContext
    {
        private ActivationContext(ApplicationIdentity identity) => Identity = identity;
        public ApplicationIdentity Identity { get; }
    }
}

#nullable restore

#nullable enable

namespace System.Runtime.Remoting.Messaging
{
    using System.Reflection;
    using System.Runtime.ExceptionServices;

    /// <summary>
    /// What BeginInvoke of a delegate gives back. The delegates of .NET have that method still, but it only says that it does
    /// nothing any more, so the calls in an app are sent here instead.
    /// </summary>
    public class AsyncResult : IAsyncResult
    {
        private readonly Lock _lock = new();
        private ManualResetEvent? _done;
        private object?[] _arguments = [];
        private object? _result;
        private ExceptionDispatchInfo? _error;

        internal AsyncResult(Delegate what, object? state) => (AsyncDelegate, AsyncState) = (what, state);

        public virtual object AsyncDelegate { get; }
        public virtual object? AsyncState { get; }
        public virtual bool CompletedSynchronously => false;
        public virtual bool IsCompleted { get; private set; }
        public bool EndInvokeCalled { get; set; }
        public virtual WaitHandle AsyncWaitHandle { get { lock (_lock) return _done ??= new ManualResetEvent(IsCompleted); } }

        private void Run(AsyncCallback? callback)
        {
            try { _result = ((Delegate)AsyncDelegate).DynamicInvoke(_arguments); }
            // Whoever asks for the end gets it.
            catch (TargetInvocationException e) when (e.InnerException != null) { _error = ExceptionDispatchInfo.Capture(e.InnerException); }
            catch (Exception e) { _error = ExceptionDispatchInfo.Capture(e); }
            lock (_lock)
            {
                IsCompleted = true;
                _done?.Set();
            }
            callback?.Invoke(this);
        }

        /// <summary>Calls a delegate on another thread.</summary>
        public static IAsyncResult Begin(Delegate what, object?[] arguments, AsyncCallback? callback, object? state)
        {
            if (what == null) throw new NullReferenceException();
            if (what.GetInvocationList().Length > 1) throw new ArgumentException("The delegate must have only one target.");
            var r = new AsyncResult(what, state) { _arguments = arguments };
            ThreadPool.QueueUserWorkItem(_ => r.Run(callback));
            return r;
        }

        /// <summary>Waits for the end of the call.</summary>
        /// <param name="arguments">Those that the delegate may change, as they are now.</param>
        public static object? End(Delegate what, IAsyncResult result, out object?[] arguments)
        {
            if (what == null) throw new NullReferenceException();
            if (result is not AsyncResult r || !Equals(r.AsyncDelegate, what)) throw new InvalidOperationException("The IAsyncResult object provided does not match this delegate.");
            lock (r._lock)
            {
                if (r.EndInvokeCalled) throw new InvalidOperationException("EndInvoke can only be called once for each asynchronous operation.");
                r.EndInvokeCalled = true;
            }
            r.AsyncWaitHandle.WaitOne();
            r._error?.Throw();
            arguments = [.. Changed(what, r._arguments)];
            return r._result;
        }

        private static System.Collections.Generic.IEnumerable<object?> Changed(Delegate what, object?[] all)
        {
            foreach (var p in what.GetType().GetMethod("Invoke")!.GetParameters()) if (p.ParameterType.IsByRef) yield return all[p.Position];
        }
    }
}

#nullable restore

#nullable enable

namespace System.Runtime.Remoting.Messaging
{
    /// <summary>Values that go along with a call: the logical ones into other threads too, the others stay in this one.</summary>
    public sealed class CallContext
    {
        private static readonly AsyncLocal<Dictionary<string, object?>?> Logical = new();
        [ThreadStatic] private static Dictionary<string, object?>? _here;

        private CallContext() { }

        public static object? LogicalGetData(string name) => Logical.Value?.GetValueOrDefault(name);
        // A new one each time: a call that has gone its own way keeps what it had.
        public static void LogicalSetData(string name, object? data) => Logical.Value = new(Logical.Value ?? []) { [name] = data };
        public static object? GetData(string name) => _here != null && _here.TryGetValue(name, out var v) ? v : LogicalGetData(name);

        public static void SetData(string name, object? data)
        {
            if (data is ILogicalThreadAffinative) { LogicalSetData(name, data); return; }
            (_here ??= [])[name] = data;
        }

        public static void FreeNamedDataSlot(string name)
        {
            _here?.Remove(name);
            if (Logical.Value is not { } all || !all.ContainsKey(name)) return;
            var left = new Dictionary<string, object?>(all);
            left.Remove(name);
            Logical.Value = left;
        }
    }

    public interface ILogicalThreadAffinative;
}

#nullable restore

namespace System.IO
{
    using System.Security.AccessControl;

    // Who may do what with a file: in .NET these are methods of FileInfo and DirectoryInfo.
    public static partial class Directory
    {
        public static DirectorySecurity GetAccessControl(string path) => new DirectoryInfo(path).GetAccessControl();
        public static DirectorySecurity GetAccessControl(string path, AccessControlSections includeSections) => new DirectoryInfo(path).GetAccessControl(includeSections);
        public static void SetAccessControl(string path, DirectorySecurity directorySecurity) => new DirectoryInfo(path).SetAccessControl(directorySecurity);
        public static DirectoryInfo CreateDirectory(string path, DirectorySecurity directorySecurity) => directorySecurity.CreateDirectory(path);
    }

    public static partial class File
    {
        public static FileSecurity GetAccessControl(string path) => new FileInfo(path).GetAccessControl();
        public static FileSecurity GetAccessControl(string path, AccessControlSections includeSections) => new FileInfo(path).GetAccessControl(includeSections);
        public static void SetAccessControl(string path, FileSecurity fileSecurity) => new FileInfo(path).SetAccessControl(fileSecurity);
    }
}

namespace System.Runtime.InteropServices
{
    using System.Security.AccessControl;

    public static partial class Marshal
    {
        /// <summary>The description of a type for COM, which .NET no longer makes.</summary>
        public static IntPtr GetITypeInfoForType(Type t) => throw new PlatformNotSupportedException("Marshal.GetITypeInfoForType: .NET makes no type libraries any more.");

        /// <summary>
        /// Where the image of a library begins in memory. .NET says it only on Windows; elsewhere it is there when .NET has laid the library out by
        /// its sections.
        /// </summary>
        public static IntPtr GetHINSTANCE(System.Reflection.Module m) => global::Portable.Memory.ImageOf(m);
    }
}
#endif
