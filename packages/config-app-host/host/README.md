# ETSApp host

This is XKNX Editor's own implementation of the public interface that
manufacturer apps are built against. It started from
[six-seven](https://github.com/shabunin/six-seven) under the MIT licence.
[LICENSE](LICENSE) preserves Vladimir Shabunin's copyright.

The host does not include the original SDK. Only the names and signatures
that apps bind to are the same. It contains no code from the original
program or from any device manufacturer. The host provides no bus connection.

CI fetches [dotnet/wpf](https://github.com/dotnet/wpf) under the MIT licence.
From the repository root, run
`uv run python scripts/build_config_app_host.py osx-arm64 /tmp/host-dev --test-app`
with the local runtime identifier and an empty output directory. The script
generates all build projects under `artifacts/projects`. For a cross-build,
`--cross` defers `config-app-host --check` to the target machine.

A job with a `pipe` handle runs without a desktop window. The host reads
input and panel commands on stdin and writes panel replies on stdout.
Each record on the inherited pipe starts with a little-endian 32-bit byte
count and that many bytes of UTF-8 JSON. A `rect` record gives the view
width and height, x, y, width and height of the update, followed by its
RGBA pixels in row order. The editor acknowledges it with `painted` so
the host can combine changes while a picture is in transit.
