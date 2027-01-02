# XKNX Editor web UI as a container:
#   --target web  -> ghcr.io/xknx/xknx-editor-web  (plain image: docker run / compose)
#
# Build context is the repository root:  docker build -f docker/Dockerfile --target web -t ... .
#
# Signing/trace-key extraction runs our own reflection programs against the KNX authoring assembly
# the user provides. They are precompiled in the dotnet-build stage and shipped as framework-dependent
# assemblies, so the image carries only the .NET runtime (not the SDK). The ETS assembly itself is
# never shipped — the user puts their own assemblies in the mounted file folder (see the web target).

# ---- builder: resolve the locked workspace into a virtualenv -------------------------------------
FROM python:3.13-slim-bookworm AS builder

# UV_COMPILE_BYTECODE: ship the bytecode of the dependencies. The editor started with PUID can't write
# below /app, so without it every start would compile all modules again.
ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1

# build-essential: some wheels (e.g. dukpy's duktape) build from source on arm64.
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir uv==0.14.0

WORKDIR /app
COPY --exclude=packages/config-app-host/host . /app
# Install every workspace member (the GUI plus the MCP server it can launch) from the lock file.
# The first sync has Babel for the translations, the second one takes it out again.
RUN uv sync --frozen --no-dev --group translations --all-packages \
    && .venv/bin/python scripts/translations.py compile \
    && uv sync --frozen --no-dev --all-packages
# The workspace members are installed editable, so uv does not compile them (their tests never run here).
RUN .venv/bin/python -m compileall -q -j 0 -x '/tests/' packages apps

# ---- dotnet-build: precompile our key-extraction helpers (ships no SDK) --------------------------
# Compiles OUR reflection programs (not ETS code) to framework-dependent assemblies. At runtime only
# the .NET runtime runs them; the ETS assembly is still provided by the user. The trace helper bundles
# its ConfigurationManager dependency, so no NuGet restore is needed at runtime.
FROM --platform=$BUILDPLATFORM mcr.microsoft.com/dotnet/sdk:10.0.405 AS dotnet-build
ENV DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1
WORKDIR /x
COPY packages/proj/src/xknxeditor/proj/core/_extract.cs       sign/_extract.cs
COPY packages/proj/src/xknxeditor/proj/core/_extract_trace.cs trace/_extract_trace.cs
COPY packages/proj/src/xknxeditor/proj/core/_extract_oauth.cs oauth/_extract_oauth.cs
RUN set -eux; \
    gen() { \
      d="$1"; cs="$2"; pkg="$3"; \
      { echo '<Project Sdk="Microsoft.NET.Sdk">'; \
        echo '  <PropertyGroup>'; \
        echo '    <OutputType>Exe</OutputType>'; \
        echo '    <TargetFramework>net10.0</TargetFramework>'; \
        echo '    <Nullable>disable</Nullable>'; \
        echo '    <ImplicitUsings>disable</ImplicitUsings>'; \
        echo '    <AssemblyName>xknxkeyx</AssemblyName>'; \
        echo '    <EnableDefaultCompileItems>false</EnableDefaultCompileItems>'; \
        echo '  </PropertyGroup>'; \
        echo '  <ItemGroup>'; \
        echo "    <Compile Include=\"$cs\" />"; \
        if [ -n "$pkg" ]; then echo "    $pkg"; fi; \
        echo '  </ItemGroup>'; \
        echo '</Project>'; } > "$d/xknxkeyx.csproj"; \
      dotnet publish "$d/xknxkeyx.csproj" -c Release -o "/opt/xknx-keyextract/$d"; \
    }; \
    gen sign _extract.cs ''; \
    gen trace _extract_trace.cs '<PackageReference Include="System.Configuration.ConfigurationManager" Version="10.0.14" />'; \
    gen oauth _extract_oauth.cs ''

# Compile on the builder's CPU. The target image checks its own native runtime.
FROM --platform=$BUILDPLATFORM ghcr.io/astral-sh/uv:0.14.0 AS uv
FROM dotnet-build AS config-host
COPY --from=uv /uv /usr/local/bin/uv
COPY scripts/build_config_app_host.py scripts/
COPY packages/config-app-host/host packages/config-app-host/host
ARG TARGETARCH
RUN set -eu; \
    case "$TARGETARCH" in amd64) rid=linux-x64;; arm64) rid=linux-arm64;; *) exit 1;; esac; \
    uv run --no-project --python 3.13 python scripts/build_config_app_host.py "$rid" "/host/$rid" --cross --shared

# ---- app: the runtime image of the final target --------------------------------------------------
FROM python:3.13-slim-bookworm AS app

# X11 client libs (libx11/libxext, pulling libxcb/libXau/libXdmcp): imgui_bundle's native extension
# link-needs them at import, even on the windowless Null backend — but no display or GL context is
# created, so no libGL/mesa is needed. ca-certificates: the master-data fetch (update.knx.org) and the
# .NET install script use TLS. curl: that script and the container healthcheck. tini: a real PID 1.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libx11-6 libxext6 libglib2.0-0 ca-certificates curl tini \
        libicu72 libfontconfig1 fonts-dejavu-core fonts-liberation2 \
    && rm -rf /var/lib/apt/lists/*

# The helpers and the ETSApp host share the runtime. The host bundles
# Skia and HarfBuzz and uses system fonts and ICU data.
ENV DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    DOTNET_NOLOGO=1 \
    DOTNET_ROOT=/usr/share/dotnet
# The install script (https://dot.net/v1/dotnet-install.sh) in a fixed version, from its repository.
RUN curl -fsSL https://raw.githubusercontent.com/dotnet/install-scripts/5147e32300a8e908f5d737c8cff63a76b4b63531/src/dotnet-install.sh -o /tmp/dotnet-install.sh \
    && echo "082f7685e156738a1b2e2ed8381a621870d4ce8e8c59278034556f05c186eb2e  /tmp/dotnet-install.sh" | sha256sum -c - \
    && bash /tmp/dotnet-install.sh --version 10.0.16 --runtime dotnet --install-dir /usr/share/dotnet \
    && ln -s /usr/share/dotnet/dotnet /usr/local/bin/dotnet \
    && rm /tmp/dotnet-install.sh

WORKDIR /app
COPY --from=builder /app /app
COPY --from=config-host /host/ /app/packages/config-app-host/src/xknxeditor/config_app_host/_prebuilt/
USER 1000:1000
RUN host_dir=/app/packages/config-app-host/src/xknxeditor/config_app_host/_prebuilt; \
    HOME=/tmp "$host_dir"/*/etsapp-host --check-render
USER root
# Our precompiled key-extraction helpers (our code, no ETS content); run with the .NET runtime.
COPY --from=dotnet-build /opt/xknx-keyextract /opt/xknx-keyextract
# uv stays on PATH so the editor can launch the bundled MCP server (`uv run`) against the baked venv.
RUN pip install --no-cache-dir uv==0.14.0

# The venv on PATH (so `python` is the project interpreter); config, catalog and the browser's files
# land under /data (platformdirs reads XDG_DATA_HOME); never re-resolve the locked env at runtime;
# XKNX_KEYEXTRACT_DIR points key_extract at the prebuilt helpers (so the runtime suffices, no SDK).
ENV PATH="/app/.venv/bin:$PATH" \
    XDG_DATA_HOME=/data \
    XKNX_KEYEXTRACT_DIR=/opt/xknx-keyextract \
    UV_FROZEN=1 \
    UV_NO_SYNC=1
RUN mkdir -p /data
VOLUME /data
EXPOSE 8080

# tini as PID 1: reap the short-lived subprocesses the app spawns (the .NET key-extraction run, the
# MCP server) and forward signals to the app. This gives the image its own init, so a plain
# `docker run` needs no `--init`.
ENTRYPOINT ["/usr/bin/tini", "--"]

# ---- web: plain image ----------------------------------------------------------------------------
# Binds every interface, so the editor requires a sign-in password (XKNX_WEB_PASSWORD) unless a
# trusted reverse proxy signs users in. Two volumes: /data keeps app settings and the catalog;
# /projects is the browser's file folder — the projects you open and save, exported .knxproj files
# (including signed ones), and any ETS assemblies you drop in for signing-key extraction. Bind-mount
# a host folder at /projects to put files in and take exports out.
#
# web-run.sh starts the editor as root, or as PUID/PGID when they are set (see the script). The
# product data cache and the logs live under /data too, so an image update keeps them and a
# non-root user can write them.
FROM app AS web
ENV XDG_CACHE_HOME=/data/cache \
    XDG_STATE_HOME=/data/state
COPY docker/web-run.sh /web-run.sh
RUN chmod +x /web-run.sh
ENTRYPOINT ["/usr/bin/tini", "--", "/web-run.sh"]
VOLUME /projects
# Serve on XKNX_WEB_PORT (default 8080). On a bridge network remap with `-p <host>:8080`; set
# XKNX_WEB_PORT for a different in-container bind (e.g. --network host, where there is no `-p`).
# web-run.sh requires XKNX_WEB_PASSWORD unless XKNX_WEB_TRUST_PROXY=1 (behind an authenticating
# reverse proxy); XKNX_WEB_PROXY_IP then restricts answering to that proxy's address.
ENV XKNX_WEB_PORT=8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD code=$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:${XKNX_WEB_PORT:-8080}/" || true); case "$code" in 200|403) exit 0;; *) exit 1;; esac
