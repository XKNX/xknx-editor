from __future__ import annotations

import pytest

from xknxeditor.prod.script import ScriptCompileError
from xknxeditor.prod.script.compat.frontend import preprocess_cc, transform


def test_rewrites_keep_line_numbers() -> None:
    src = "var a = 'x' + 1.5;\nfunction f(o) {\n  return o.m(1) + o[k];\n}\n"
    out = transform(src).code
    assert out.split("\n")[0].startswith("__xk.dn(f);")
    assert out.count("\n") >= src.count("\n")
    assert "__xk.add(" in out
    assert '__xk.call(o,__xk.mth(o,"m"),"m",1)' in out
    assert "__xk.get(o,k)" in out


def test_long_condition_chains() -> None:
    # A product's condition can chain well over a hundred terms; each nests one level to the left.
    terms = " || ".join(f"(p{i} == 1 && q{i} == 0)" for i in range(170))
    out = transform(f"if ({terms}) {{ x = 1; }}").code
    assert out.count("&&") == 170
    assert out.count("||") == 169


def test_catch_parameter_is_function_scoped() -> None:
    out = transform("function f() { try { x(); } catch (e) { return e; } }").code
    assert "catch (__xk_e" in out
    assert "var e;" in out


def test_block_functions_and_named_expressions_are_hoisted() -> None:
    out = transform(
        "function f() { if (a) { function g() {} } var h = function k() {}; }"
    ).code
    assert out.count("function g() {}") == 1
    assert "function k() {}" in out.split("var h =")[1]
    assert "__xk.dn(g,k);" in out


def test_function_text_is_mapped_to_original() -> None:
    result = transform("function f(a) { return a + 1; }")
    assert "function f(a) { return a + 1; }" in result.fnmap.values()


@pytest.mark.parametrize(
    "src",
    [
        "let a = 1;",
        "var o = {class: 1};",
        "var o = {a: 1,};",
        "var o = {get x() { return 1; }};",
        "<!-- x\nvar a;",
        "var s = `a`;",
        "var f = x => x;",
    ],
)
def test_rejects_what_jscript_rejects(src: str) -> None:
    with pytest.raises(ScriptCompileError):
        transform(src)


@pytest.mark.parametrize(
    "src",
    [
        "var int = 1;",
        "var r = /a/gg;",
        "var a = [1,];",
        "debugger;",
        "var s = 'a\\u2028b';",
        "'use strict';",
    ],
)
def test_accepts_what_jscript_accepts(src: str) -> None:
    transform(src)


def test_compile_error_messages() -> None:
    with pytest.raises(ScriptCompileError) as err:
        transform("var =")
    assert (err.value.message, err.value.number) == ("Expected identifier", -2146827278)
    with pytest.raises(ScriptCompileError) as err:
        transform("function f() {")
    assert err.value.message == "Expected '}'"


@pytest.mark.parametrize(
    "expression", ["myreturn", "a.return", "a . return", "$return"]
)
def test_division_before_conditional_comment(expression: str) -> None:
    source = f"/*@cc_on @*/ var n = {expression} / 2; /*@ n++; @*/"
    result = preprocess_cc(source)
    assert f"{expression} / 2;" in result
    assert result.strip().endswith("n++;")


@pytest.mark.parametrize(
    "prefix",
    [
        "case",
        "delete",
        "key in",
        "x instanceof",
        "new",
        "return",
        "throw",
        "typeof",
        "void",
    ],
)
def test_regex_after_expression_keyword(prefix: str) -> None:
    source = f"/*@cc_on @if (false) @*/ {prefix} /[/*]/; /*@end @*/ run();"
    assert preprocess_cc(source).strip() == "run();"


def test_conditional_compilation() -> None:
    assert preprocess_cc("var r = 0; /*@ r = 1; @*/") == "var r = 0; /*@ r = 1; @*/"
    out = preprocess_cc(
        "/*@cc_on @*/ /*@if (@_jscript_version >= 5) r = 'new'; @else r = 'old'; @end @*/"
    )
    assert "r = 'new'" in out
    assert "old" not in out
    assert "r = 3" in preprocess_cc("/*@cc_on @set @v = 1 + 2 r = @v; @*/")
    assert "true, true" in preprocess_cc("/*@cc_on f(@_win32, @_x86); @*/")


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("~0", "-1"),
        ("~0xffffffff", "0"),
        ("0x80000000 | 1", "-2147483647"),
        ("0xffffffff ^ 1", "-2"),
        ("@undefined_flag & 1", "0"),
        ("-3.75 & 0xff", "253"),
        ("~2.9", "-3"),
        ("-4294967297 | 0", "-1"),
    ],
)
def test_conditional_bitwise_operators_use_signed_int32(
    expr: str, expected: str
) -> None:
    src = f"/*@cc_on @set @mask = ({expr}) var mask = @mask; @*/"
    assert preprocess_cc(src).strip() == f"var mask = {expected};"


def test_conditional_comments_inside_literals_are_inert() -> None:
    source = r"""
    /*@cc_on @*/
    // ordinary comment
    /* ordinary comment */
    var text = "quoted \" /*@ @set @flag = 1 @*/";
    var pattern = /[/*]@flag\//gi;
    var ratio = 6 / 2;
    /*@ var flag = @flag; @*/
    """
    result = preprocess_cc(source)
    assert r'"quoted \" /*@ @set @flag = 1 @*/"' in result
    assert r"/[/*]@flag\//gi" in result
    assert "6 / 2" in result
    assert "var flag = NaN;" in result


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("!false && (2 + 3 * 4 == 14)", "first"),
        ("+4 / 2 - 3 <= -1", "first"),
        ("7 % 4 > 3 || 2 < 2", "second"),
        ("@missing != @missing", "first"),
        ("false", "second"),
    ],
)
def test_conditional_branches_select_first_match(expr: str, expected: str) -> None:
    source = f"""/*@cc_on
        @if ({expr}) choose("first");
        @elif (@_win32) choose("second");
        @else choose("fallback");
        @end @*/"""
    assert preprocess_cc(source).strip() == f'choose("{expected}");'


@pytest.mark.parametrize(
    ("outer", "inner", "expected"),
    [
        ("true", "true", "both(); outer();"),
        ("true", "false", "only(); outer();"),
        ("false", "true", "fallback();"),
    ],
)
def test_nested_line_directives_restore_outer_branch(
    outer: str, inner: str, expected: str
) -> None:
    source = f"""
    //@cc_on
    //@if ({outer})
        //@if ({inner})
        both();
        //@else
        only();
        //@end
        outer();
    //@else
        fallback();
    //@end
    finish();
    """
    assert " ".join(preprocess_cc(source).split()) == f"{expected} finish();"


def test_inactive_text_keeps_line_breaks() -> None:
    source = "/*@cc_on @if (false) @*/a();\r\nb();\nc();\rd();\u2028e();\u2029/*@end@*/run();"
    assert preprocess_cc(source).strip(" ") == "\r\n\n\r\u2028\u2029run();"
