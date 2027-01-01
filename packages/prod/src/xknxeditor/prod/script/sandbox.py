from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from typing import TYPE_CHECKING, Any, cast

from ..regex_guard import (
    SearchCancelled,
    SearchTooLong,
    SearchUnavailable,
    harmless_length,
    scan,
)
from .errors import (
    E_FAIL,
    AbortRequested,
    HostError,
    ScriptAborted,
    ScriptCompileError,
    ScriptError,
)

if TYPE_CHECKING:
    from .compat.runtime import JScriptEnv

HostFunction = Callable[..., Any]


class AbortToken:
    """Thread-safe force-stop flag shared by a run and its nested contexts."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def request(self) -> None:
        self._event.set()

    @property
    def requested(self) -> bool:
        return self._event.is_set()


@cache
def interpreter_class() -> type[Any]:
    from dukpy.evaljs import JSInterpreter  # pyright: ignore[reportMissingTypeStubs]

    class Interpreter(JSInterpreter):  # pyright: ignore[reportUntypedBaseClass]
        """dukpy interpreter without process, require or console globals."""

        def _init_process(self) -> None:
            pass

        def _init_require(self) -> None:
            pass

        def _init_console(self) -> None:
            pass

    return Interpreter


@cache
def _asset(name: str) -> str:
    return (
        resources.files("xknxeditor.prod.script")
        .joinpath(name)
        .read_text(encoding="utf-8")
    )


def host_prelude() -> str:
    return _asset("host.js")


@dataclass
class InvokeResult:
    value: Any
    readback: list[Any] = field(default_factory=list[Any])


def _decode(v: Any) -> Any:
    if isinstance(v, dict):
        d = cast(dict[str, Any], v)
        if "$num" in d and len(d) == 1:
            return float(d["$num"])
        return {k: _decode(x) for k, x in d.items()}
    if isinstance(v, list):
        return [_decode(x) for x in cast(list[Any], v)]
    return v


def _encode(v: Any) -> Any:
    if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
        return {"$num": "NaN" if v != v else ("Infinity" if v > 0 else "-Infinity")}
    if isinstance(v, dict):
        return {k: _encode(x) for k, x in cast(dict[str, Any], v).items()}
    if isinstance(v, (list, tuple)):
        return [_encode(x) for x in cast(Sequence[Any], v)]
    return v


class ScriptContext:
    """One isolated script engine instance; create and use it on a single thread."""

    def __init__(
        self,
        *,
        host: Mapping[str, HostFunction] | None = None,
        abort: AbortToken | None = None,
        preludes: Sequence[str] = (),
        script: str | None = None,
        get_message: bool = False,
        on_log: Callable[[str, str], None] | None = None,
        jscript: JScriptEnv | bool = True,
        deadline: float | None = None,
        values: Mapping[str, str] | None = None,
        prefix: str = "",
    ) -> None:
        """``values`` become global variables ahead of ``script`` (which may redefine them);
        ``prefix`` is evaluated with ``script`` as one text, ahead of it (see :meth:`load`)."""
        from .compat import runtime

        self._abort = abort or AbortToken()
        self._on_log = on_log
        # Wall-clock limit enforced from the loop-abort hook. The hook is immutable (see host.js),
        # so a runaway loop in a calculation or validation (which the user cannot cancel) still stops.
        self._deadline = deadline
        self._start = time.monotonic()
        env = runtime.JScriptEnv() if jscript is True else jscript or None
        self._jscript = env is not None
        # Of the scripts loaded since a function was last turned into text.
        self._source_texts: list[Mapping[str, str]] = []
        self._interp: Any = interpreter_class()()
        self._interp.export_function("__tick", self._wrap(self._tick))
        self._interp.export_function("log", self._wrap(self._log))
        functions: dict[str, HostFunction] = {}
        if env is not None:
            functions.update(runtime.host_functions(env))
            functions["fe.texts"] = self._take_source_texts
            functions["re.limit"] = harmless_length
            functions["re.scan"] = self._scan
        functions.update(host or {})
        for name, fn in functions.items():
            self._interp.export_function(name, self._wrap(fn))
        self._eval(host_prelude())
        self._eval(
            f"__xknx__.install({{getMessage: {'true' if get_message else 'false'}}});"
        )
        if env is not None:
            self._eval(runtime.prelude() + "\n;void 0;")
        for prelude in preludes:
            self._eval(prelude)
        if values:
            self._eval(
                "".join(
                    f"this[{json.dumps(name)}] = {json.dumps(text)};"
                    for name, text in values.items()
                )
                + "void 0;"
            )
        if script:
            self.load(script, prefix)

    @property
    def abort_token(self) -> AbortToken:
        return self._abort

    def _tick(self) -> None:
        self._check_deadline()
        time.sleep(0.0005)

    def _check_deadline(self) -> None:
        if (
            self._deadline is not None
            and time.monotonic() - self._start > self._deadline
        ):
            self._abort.request()
            raise AbortRequested()

    def _scan(self, source: str, flags: str, text: str, at: float) -> list[int]:
        """Try a search of the script that could take long (see searchable in jscript.js)."""
        try:
            return scan(source, flags, text, int(at), lambda: self._abort.requested)
        except SearchCancelled:
            raise AbortRequested() from None
        except SearchUnavailable:
            raise HostError(
                "The search with the regular expression cannot be checked"
            ) from None
        except SearchTooLong:
            self._check_deadline()
            raise HostError(
                "The search with the regular expression takes too long"
            ) from None

    def _log(self, level: str, message: str) -> None:
        if self._on_log is not None:
            self._on_log(level, message)

    def _take_source_texts(self, *_: Any) -> list[Mapping[str, str]]:
        # Takes no argument, but gets some if a script defined Array.prototype.toJSON.
        texts, self._source_texts = self._source_texts, []
        return texts

    def _wrap(self, fn: HostFunction) -> HostFunction:
        def call(*args: Any) -> dict[str, Any]:
            if self._abort.requested:
                return {"a": 1}
            try:
                return {"v": _encode(fn(*(_decode(a) for a in args)))}
            except AbortRequested:
                return {"a": 1}
            except HostError as exc:
                return {"e": {"message": exc.message, "number": exc.number}}
            except Exception as exc:
                # An error without a text (such as a timeout) is told by its name.
                message = str(exc) or type(exc).__name__
                return {"e": {"message": message, "number": E_FAIL}}

        return call

    def _eval(self, code: str, **kwargs: Any) -> Any:
        try:
            return self._interp.evaljs(code, **kwargs)
        except Exception:
            # Stopped while it ran (a host call answers an abort, which fails the code
            # that called it): the abort, not a script error.
            if self._abort.requested:
                raise ScriptAborted() from None
            raise

    def load(self, script: str, prefix: str = "") -> None:
        """Evaluate script text in the global scope. ``prefix``, code the JScript front end
        need not check or rewrite (declarations of literal values), goes ahead of ``script`` in
        the same text without passing through it, so the front end's rewrite of a ``script``
        run with other values is reused."""
        if self._jscript:
            from .compat.frontend import transform

            result = transform(script)
            if result.fnmap:
                # Handing over the texts takes long for a large script, and few scripts turn a
                # function into text: they are fetched then (see sourceText in jscript.js).
                self._eval("__xk.texts()")
                self._source_texts.append(result.fnmap)
            script = result.code
        try:
            self._eval(prefix + script + "\n;void 0;")
        except ScriptAborted:
            raise
        except Exception as exc:
            message = str(exc)
            if message.startswith("SyntaxError"):
                raise ScriptCompileError(
                    _first_line(message), name="SyntaxError"
                ) from exc
            raise ScriptError(_first_line(message)) from exc

    def invoke(
        self, func: str, args: Sequence[Any], *, readback: Sequence[int] = ()
    ) -> InvokeResult:
        """Call a global function; ``readback`` returns arguments after the call."""
        if self._abort.requested:
            raise ScriptAborted()
        try:
            out = self._eval(
                "__xknx__.invoke(dukpy.f, dukpy.a, dukpy.b)",
                f=func,
                a=_encode(list(args)),
                b=list(readback),
            )
        except ScriptAborted:
            raise
        except Exception as exc:
            raise ScriptError(_first_line(str(exc))) from exc
        result = cast(dict[str, Any], out)
        if result.get("a"):
            raise ScriptAborted()
        if "x" in result:
            x = cast(dict[str, Any], result["x"])
            raise ScriptError(
                str(x.get("message", "")),
                name=str(x.get("name", "Error")),
                number=cast(int | None, x.get("number")),
            )
        return InvokeResult(
            _decode(result.get("r")),
            [_decode(v) for v in cast(list[Any], result.get("b") or [])],
        )

    def eval(self, code: str) -> Any:
        """Evaluate an expression in the global scope and return its JSON value."""
        return _decode(self._eval(code))


def _first_line(message: str) -> str:
    return message.strip().splitlines()[0] if message.strip() else message
