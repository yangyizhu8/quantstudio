# -*- coding: utf-8 -*-
"""Item172 e6294 C3-FOLLOWUP：PTrade 转换器 Python 3.5 语法降级回归测试。

覆盖：
- 数字下划线（十进制/浮点/十六进制/二进制/八进制/科学计数/虚数）token 级剥离，
  字符串/注释/标识符不误改；
- f-string 格式说明符、转换符 !r/!s/!a、大括号转义、多表达式、嵌套/无插值、
  多行隐式拼接、raw/rf/fr、调试 `=`、动态宽度/精度、表达式副作用与求值顺序；
- 降级产物 ast.parse(feature_version=(3, 5)) 通过且运行时 100% 等价；
- 反例（普通字符串/注释中的 `1_000`、`f'{x}'`）零误改；
- fail-closed 与转换器端到端（validate_ptrade_portability 无语法阻断）；
- canslim 真实 15 处形态回归、weekly_smallcap/tech_etf 零触发。
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from quantstudio.strategy_compiler import py35_syntax as py35_syntax_mod
from quantstudio.strategy_compiler.py35_syntax import (
    Py35DowngradeStats,
    Py35SyntaxDowngradeError,
    downgrade_py35_syntax,
)
from quantstudio.strategy_compiler.source_import import SourceConverter, convert_source
from quantstudio.strategy_compiler.validators.validate_ptrade_portability import (
    validate_ptrade_portability,
)

REPO = Path(__file__).resolve().parents[2]
STRATEGIES_DIR = REPO / "quantstudio" / "backtest" / "strategies"


def _assert_py35_parse(code: str) -> None:
    ast.parse(code, feature_version=(3, 5))
    ast.parse(code, feature_version=(3, 11))


def _no_joined_str(code: str) -> bool:
    tree = ast.parse(code)
    return not any(
        isinstance(n, (ast.JoinedStr, ast.FormattedValue)) for n in ast.walk(tree)
    )


def test_numeric_underscores_downgrade_forms_and_preserve_non_numeric():
    src = (
        "a = 1_000\n"
        "b = 30_000_000.0\n"
        "c = 0xff_ff\n"
        "d = 0x_ff\n"
        "e = 0b1010_0101\n"
        "f = 0o7_7\n"
        "g = 1_000.5_0e1_0\n"
        "h = 1_0j\n"
        "ident_1_0 = 7\n"
        "s = \"1_000 f'{a}'\"\n"
        "# comment 1_000 f'{a}'\n"
    )
    out, stats = downgrade_py35_syntax(src)
    assert stats.changed is True
    assert stats.numeric_literals == 8
    assert stats.rules == ["PY35-NUMERIC-UNDERSCORE"]
    assert out != src
    assert "a = 1000\n" in out
    assert "b = 30000000.0\n" in out
    assert "c = 0xffff\n" in out
    assert "d = 0xff\n" in out
    assert "e = 0b10100101\n" in out
    assert "f = 0o77\n" in out
    assert "g = 1000.50e10\n" in out
    assert "h = 10j\n" in out
    assert "ident_1_0 = 7" in out
    assert "s = \"1_000 f'{a}'\"" in out
    assert "# comment 1_000 f'{a}'" in out
    _assert_py35_parse(out)
    ns_old, ns_new = {}, {}
    exec(compile(src, "<old>", "exec"), ns_old)
    exec(compile(out, "<new>", "exec"), ns_new)
    for key in "abcdefgh":
        assert ns_old[key] == ns_new[key], key
    assert ns_old["ident_1_0"] == ns_new["ident_1_0"] == 7
    assert ns_old["s"] == ns_new["s"] == "1_000 f'{a}'"


def test_no_target_syntax_returns_byte_identical_string():
    src = (
        "# plain comment: 1_000 and f'{x}'\n"
        "MSG = \"literal 1_000 f'{x}' {{brace}}\"\n"
        "out = '{}'.format(42)\n"
        "def handle(context, data):\n"
        "    return MSG\n"
    )
    out, stats = downgrade_py35_syntax(src)
    assert out == src
    assert out is src
    assert stats.changed is False
    assert stats.numeric_literals == 0
    assert stats.fstrings == 0
    assert stats.rules == []


def test_numeric_underscore_in_fstring_expression_is_downgraded():
    src = "out = f'{1_000 + 2_0}'\n"
    out, stats = downgrade_py35_syntax(src)
    assert stats.fstrings == 1
    _assert_py35_parse(out)
    assert "1_000" not in out and "2_0" not in out
    ns_old, ns_new = {}, {}
    exec(compile(src, "<old>", "exec"), ns_old)
    exec(compile(out, "<new>", "exec"), ns_new)
    assert ns_old["out"] == ns_new["out"] == "1020"


_RUN_PREAMBLE = r'''
trace = []
class Rec:
    def __init__(self, tag):
        self.tag = tag
    def __format__(self, spec):
        trace.append(('format', self.tag, spec))
        return self.tag + '|' + spec
    def __str__(self):
        trace.append(('str', self.tag))
        return 'S' + self.tag
    def __repr__(self):
        trace.append(('repr', self.tag))
        return 'R' + self.tag

def side(tag, val):
    trace.append(('eval', tag, val))
    return val

a = 7
b = 3
x = 3.1415926
ratio = 0.12345
prec = 2
width = 10
flag = 1
name = '张三'
values = [1, 2, 3]
d = {'k': 'v', 'n': 5}
inner = 'deep'
'''


def _run_expr(expr_src: str):
    ns: dict = {}
    exec(compile(_RUN_PREAMBLE, "<pre>", "exec"), ns)
    exec(compile("out = " + expr_src, "<expr>", "exec"), ns)
    return ns["out"], ns["trace"]


def _run_code_out(code: str):
    ns: dict = {}
    exec(compile(_RUN_PREAMBLE, "<pre>", "exec"), ns)
    exec(compile(code, "<case>", "exec"), ns)
    return ns["out"], ns["trace"]


_FSTRING_EXPR_CASES = [
    "f'hello'",
    "f''",
    "f'{{literal}} {a} {b}'",
    "f'{{{a}}}'",
    "f'{a:.4f}'",
    "f'{x:.4f}'",
    "f'{ratio:.4%}'",
    "f'{x!r} {x!s} {x!a}'",
    "f'{name!a}'",
    "f'{x!r:>12}'",
    "f'{x!s:>12}'",
    "f'{x!a:>12}'",
    "f'{flag:d}'",
    "f'{a + b} {len(values)} {d[\"k\"]}'",
    "f'{x=}'",
    "f'{x = }'",
    "f'{x=:>12}'",
    "f'{x=:.2f}'",
    "f'{x:.{prec}f}'",
    "f'{x:{width}.{prec}f}'",
    "f'{a:{width}d}'",
    "rf'\\n{x}\\t'",
    "fr'raw {x}'",
    "F'{x}'",
    "f'{f\"{inner}\"}'",
    "f'{f\"{x:.2f}\"}'",
    "f'{side(\"a\", 1)}{side(\"b\", 2)}'",
    "f'{side(\"a\", 1)}x{side(\"b\", 2)}'",
    "f'{Rec(\"p1\")}{Rec(\"p2\")}'",
    "f'{Rec(\"p3\")!r:>15}'",
    "f'{x if flag else 0}'",
    "f'{(lambda y: y + 1)(a)}'",
    "f'{ {\"k\": a}[\"k\"] }'",
    "f'''line1\n{{lit}} {a!r}\nline3'''",
]


@pytest.mark.parametrize("expr_src", _FSTRING_EXPR_CASES)
def test_fstring_runtime_equivalence_and_py35_parse(expr_src):
    src = "out = " + expr_src + "\n"
    out, stats = downgrade_py35_syntax(src)
    assert stats.changed is True
    assert stats.fstrings >= 1
    _assert_py35_parse(out)
    assert _no_joined_str(out)
    old_val, old_trace = _run_expr(expr_src)
    new_val, new_trace = _run_expr(out[len("out = "):].rstrip("\n"))
    assert new_val == old_val, (expr_src, new_val, old_val)
    assert new_trace == old_trace, (expr_src, new_trace, old_trace)


# r2 独审 REJECT 返修（BLK-1：fstring-source-segment-tuple-to-set）对抗用例：
# 1A 无括号/单元素/含列表/下划线/条件/比较/星号解包 tuple
# 1B `=`/`!r`/`!s`/`!a`/`:` 转换符/格式说明符与元组组合
# 1C 多行非单调缩进括弧表达式（含数字下划线/多行 tuple/list）
# 1D 嵌套 f-string / 多表达式组合
_TUPLE_1A_CASES = [
    "f'{a, b}'",
    "f'{a,}'",
    "f'{[1, 2], [3, 4]}'",
    "f'{1_000, 2_000}'",
    "f'{1 if True else 2, 3}'",
    "f'{(1 if True else 2), 3}'",
    "f'{a == b, b == a}'",
    "f'{*[1, 2],}'",
]

_TUPLE_ADVERSARIAL_CASES = _TUPLE_1A_CASES + [
    "f'{a, b = }'",
    "f'{a, b!r}'",
    "f'{a, b!s}'",
    "f'{a, b!a}'",
    "f'{a, b:}'",
    "f'{a, b!r:>12}'",
    "f'''{(\n"
    "    1_000,\n"
    "        2_000,\n"
    "  3_000\n"
    ")}'''",
    "f'''{(\n"
    "    a,\n"
    "        b\n"
    ")}'''",
    "f'''{[\n"
    "    1_000,\n"
    "        2_000,\n"
    "  3_000,\n"
    "]}'''",
    "f'{f\"{a, b}\"}'",
    "f'{(a, b)} {f\"{a,}\"}'",
    "f'{a, b}{a,}'",
    "f'{f\"{(a, b)}\"} {a, b!r}'",
    "f'{a, b!r}{f\"{a, b}\"}'",
]


@pytest.mark.parametrize("expr_src", _TUPLE_ADVERSARIAL_CASES)
def test_fstring_tuple_and_multiline_adversarial_equivalence(expr_src):
    src = "out = " + expr_src + "\n"
    out, stats = downgrade_py35_syntax(src)
    assert stats.changed is True
    assert stats.fstrings >= 1
    _assert_py35_parse(out)
    assert _no_joined_str(out)
    old_val, old_trace = _run_code_out(src)
    new_val, new_trace = _run_code_out(out)
    assert new_val == old_val, (expr_src, new_val, old_val)
    assert repr(new_val) == repr(old_val), (expr_src, repr(new_val), repr(old_val))
    assert type(new_val) is type(old_val), (expr_src, type(new_val), type(old_val))
    assert new_trace == old_trace, (expr_src, new_trace, old_trace)


@pytest.mark.parametrize("expr_src", _TUPLE_1A_CASES)
def test_fstring_tuple_not_silently_tampered_to_set(expr_src):
    """专门断言：1A 无括号 tuple f-string 不得因源码片段含 `{...}` 被静默改成 set。"""
    src = "out = " + expr_src + "\n"
    out, _stats = downgrade_py35_syntax(src)
    tree = ast.parse(out)
    assert not any(isinstance(n, ast.Set) for n in ast.walk(tree)), (expr_src, out)
    fmt_calls = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
        and n.func.attr == "format"
    ]
    assert fmt_calls, out
    assert any(isinstance(a, ast.Tuple) for call in fmt_calls for a in call.args), out
    old_val, _ = _run_code_out(src)
    new_val, _ = _run_code_out(out)
    assert repr(new_val) == repr(old_val), (expr_src, repr(new_val), repr(old_val))
    assert new_val.startswith("(") and not new_val.startswith("{")


def test_multiline_implicit_concat_and_mixed_literals_equivalent():
    src = (
        "def build(today_str, code, pre_close, ratio, g):\n"
        "    log = []\n"
        "    log.append(\n"
        "        f'STOPDBG d={today_str[-4:]} {code} pre={pre_close:.4f} '\n"
        "        f'basis={g.get(code, 0):.4f} '\n"
        "        f'ratio={ratio:.4%} dates={[1, 2]}'\n"
        "    )\n"
        "    log.append(\n"
        "        'plain {brace} 1_000 ' f'[{today_str}] {code!r} '\n"
        "        f'n={g.get(code, 0)}'\n"
        "    )\n"
        "    return log\n"
    )
    out, stats = downgrade_py35_syntax(src)
    assert stats.fstrings == 5
    assert stats.adjacent_string_groups == 2
    assert out.count("\n") == src.count("\n")
    _assert_py35_parse(out)
    assert _no_joined_str(out)
    ns_old, ns_new = {}, {}
    exec(compile(src, "<old>", "exec"), ns_old)
    exec(compile(out, "<new>", "exec"), ns_new)
    args = ("20260701", "600000.SS", 12.3456, 0.05678, {"600000.SS": 9.87})
    assert ns_new["build"](*args) == ns_old["build"](*args)
    # 纯普通字符串隐式拼接（无 f-string）不触碰
    plain = "x = (\n    'a'  # c\n    'b'\n)\n"
    out_plain, stats_plain = downgrade_py35_syntax(plain)
    assert out_plain == plain and stats_plain.changed is False


def test_counterexamples_plain_strings_and_comments_untouched_with_real_fstring():
    src = (
        "S1 = \"f'{y}' 1_000\"\n"
        "# f'{y}' 1_000\n"
        "S2 = '''multi\nf'{y}'\n1_000\n'''\n"
        "out = f'{x}'\n"
        "x = 1\n"
    )
    out, stats = downgrade_py35_syntax(src)
    assert stats.fstrings == 1
    assert stats.numeric_literals == 0
    assert "S1 = \"f'{y}' 1_000\"\n" in out
    assert "# f'{y}' 1_000\n" in out
    assert "S2 = '''multi\nf'{y}'\n1_000\n'''\n" in out
    assert "out = ('{}'.format((x)))" in out
    _assert_py35_parse(out)


def test_downgrade_is_idempotent():
    src = "a = 1_000\nb = f'{a!r:>8} {a:.2f}'\n"
    once, stats1 = downgrade_py35_syntax(src)
    assert stats1.changed is True
    twice, stats2 = downgrade_py35_syntax(once)
    assert twice == once
    assert stats2.changed is False
    _assert_py35_parse(once)


def test_fail_closed_on_invalid_or_unsupported_input():
    with pytest.raises(Py35SyntaxDowngradeError):
        downgrade_py35_syntax("x = f'{1 +}'\n")
    with pytest.raises(Py35SyntaxDowngradeError):
        downgrade_py35_syntax("x = 'unterminated\n")


def test_converter_fail_closed_records_error_and_blocks(monkeypatch):
    def boom(_code):
        raise Py35SyntaxDowngradeError("synthetic test failure")

    monkeypatch.setattr(py35_syntax_mod, "downgrade_py35_syntax", boom)
    src = (
        "def initialize(context):\n"
        "    log.info(f'hello {1}')\n"
        "def handle_data(context, data):\n"
        "    pass\n"
    )
    conv = SourceConverter(strategy_id="fail_closed_demo", inject_helpers=False)
    res = conv.convert(src, source_path="fail_closed_demo.py")
    assert any("Python 3.5 语法降级失败" in e for e in res.errors)


def test_end_to_end_converter_synthetic_py35_and_runtime_equivalence():
    src = (
        "# counterexample comment 1_000 f'{x}'\n"
        "LIQUIDITY_FLOOR = 30_000_000.0\n"
        "TARGET_HOLDINGS = 10\n"
        "INITIAL_STOP = 0.08\n"
        "TRAILING_STOP = 0.20\n"
        "STRATEGY_ID = 'DEMO'\n"
        "\n"
        "def initialize(context):\n"
        "    log.info(f'[{STRATEGY_ID}] initialize done: target={TARGET_HOLDINGS}, "
        "stop={INITIAL_STOP:.1%}/{TRAILING_STOP:.1%}')\n"
        "\n"
        "def handle_data(context, data):\n"
        "    today_str = '20260701'\n"
        "    code = '600000.SS'\n"
        "    pre_close = 12.3456\n"
        "    ratio = 0.05678\n"
        "    log.warning(\n"
        "        f'STOPDBG d={today_str[-4:]} {code} pre={pre_close:.4f} '\n"
        "        f'ratio={ratio:.4%} label={code!r} '\n"
        "        'plain 1_000 {brace} '\n"
        "        f'floor={LIQUIDITY_FLOOR:.1f}'\n"
        "    )\n"
    )
    conv = SourceConverter(strategy_id="demo", inject_helpers=True)
    res = conv.convert(src, source_path="demo.py")
    assert res.errors == [], res.errors
    assert res.coverage["py35_syntax_downgrade"]["numeric_underscores"] == 1
    assert res.coverage["py35_syntax_downgrade"]["fstrings"] == 4
    code = res.converted_code
    _assert_py35_parse(code)
    assert _no_joined_str(code)
    assert "LIQUIDITY_FLOOR = 30000000.0" in code
    assert "# counterexample comment 1_000 f'{x}'" in code
    ok, violations, _warnings = validate_ptrade_portability(code)
    assert ok is True
    assert [v for v in violations if v.rule_id == "PORTABILITY-SYNTAX"] == []
    # 运行时等价：抽取转换产物中的 initialize/handle_data 执行（注入 helper 仅定义不执行）
    logs = []
    ns = {"np": pytest.importorskip("numpy"), "pd": pytest.importorskip("pandas")}

    class _Log:
        def info(self, msg):
            logs.append(("info", msg))

        def warning(self, msg):
            logs.append(("warning", msg))

    ns["log"] = _Log()
    # 注入的 PTrade wrapper 在模块加载时会保存原始平台 API 引用，测试替身即可
    ns["get_history"] = lambda *a, **k: None
    ns["get_fundamentals"] = lambda *a, **k: None
    exec(compile(code, "<converted>", "exec"), ns)
    ns["initialize"](None)
    ns["handle_data"](None, None)
    assert logs == [
        ("info", "[DEMO] initialize done: target=10, stop=8.0%/20.0%"),
        (
            "warning",
            "STOPDBG d=0701 600000.SS pre=12.3456 ratio=5.6780% label='600000.SS' "
            "plain 1_000 {brace} floor=30000000.0",
        ),
    ]


def test_canslim_real_strategy_py35_syntax_regression():
    src_path = STRATEGIES_DIR / "CANSLIM突破成长选股策略.py"
    assert src_path.exists()
    res = convert_source(src_path)
    assert res.errors == [], res.errors
    assert res.coverage["py35_syntax_downgrade"]["numeric_underscores"] == 1
    assert res.coverage["py35_syntax_downgrade"]["fstrings"] == 17
    _assert_py35_parse(res.converted_code)
    assert _no_joined_str(res.converted_code)
    assert "LIQUIDITY_FLOOR = 30000000.0" in res.converted_code
    ok, violations, _warnings = validate_ptrade_portability(res.converted_code)
    assert ok is True
    assert [v for v in violations if v.rule_id == "PORTABILITY-SYNTAX"] == []


@pytest.mark.parametrize(
    "rel_path",
    [
        "周频小市值成长动量（三层止损）.py",
        "tech_etf_mvo_rotation_quantstudio.py",
    ],
)
def test_golden_weekly_smallcap_and_tech_etf_no_py35_trigger(rel_path):
    src_path = STRATEGIES_DIR / rel_path
    assert src_path.exists()
    res = convert_source(src_path)
    assert res.errors == [], res.errors
    assert "py35_syntax_downgrade" not in res.coverage
    same, stats = downgrade_py35_syntax(res.converted_code)
    assert same == res.converted_code
    assert stats.changed is False
    assert isinstance(stats, Py35DowngradeStats)
