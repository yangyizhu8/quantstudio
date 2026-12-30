# -*- coding: utf-8 -*-
"""py35_syntax：PTrade 转换产物 Python 3.5 语法降级（Item172 e6294 C3-FOLLOWUP）。

背景：PTrade 校验器 validate_ptrade_portability 以 ast.parse(feature_version=(3, 5))
与 (3, 11) 双轨检查转换产物；Python 3.6+ 才支持的数字下划线与 f-string 会使转换
产物在 3.5 语法轨道上 BLOCK。本模块在转换流水线末尾对“已改写/已注入”的产物做
确定性降级，使 3.5 语法轨道合法且运行时语义与宿主 f-string 等价：

1. 数字下划线（PY35-NUMERIC-UNDERSCORE）：仅对 tokenize 产出的 NUMBER token
   去除 `_`（十进制/浮点/十六进制/二进制/八进制/科学计数/虚数均覆盖），绝不触碰
   字符串、注释、标识符；剥离后经 ast.parse 校验为数值字面量，失败即 fail-closed。
2. f-string（PY35-FSTRING）：仅处理 tokenize 产出的真实 STRING token（前缀含 f），
   用 ast.parse(mode='eval') 解析为 JoinedStr/FormattedValue 结构后逐字段降级为
   `'{}'.format((expr))` / `'{!r:{}}'.format((expr), (spec))` 加号拼接：
   - 无格式说明符/转换符：`'{}'.format((expr))`（走 format(x, '') 语义，等价
     f-string，与 str(x) 对自定义 __format__ 不等价）；
   - 转换符 !r/!s/!a：保留在 format 模板中（不依赖可能被策略遮蔽的内建全局名）；
   - 格式说明符（含嵌套动态宽度）：经 `'{:{}}'.format(expr, spec_expr)` 传入，
     文案值由 AST JoinedStr 递归生成，避免二次解析大括号；
   - 字面量段（含 `{{`/`}}` 转义、原始 f-string、调试 `=` 常量）：AST 已还原为
     运行期字符串，按 repr 输出为普通字符串常量，不做大括号二次转义；
   - 相邻字符串隐式拼接（含普通字符串 + 多行 f-string）：整组以 `+` 连接并加括号，
     保持从左到右求值/格式化顺序；仅含普通字符串的组逐字节不变；
   - 表达式内的嵌套 f-string：递归降级后 ast.unparse 生成 3.5 合法表达式。
3. 无目标语法时返回原字符串（逐字节不变，保证既有策略输出零漂移）。
4. tokenize/AST 解析失败或遇到无法安全降级的形态：抛 Py35SyntaxDowngradeError
   （调用方记 error → BLOCK，fail-closed，不静默产出错误代码）。
"""

from __future__ import annotations

import ast
import copy
import io
import re
import tokenize
from dataclasses import dataclass, field

_STRING_PREFIX_RE = re.compile(r"^([A-Za-z]*)(\"\"\"|'''|\"|')", re.DOTALL)


class Py35SyntaxDowngradeError(Exception):
    """Python 3.5 语法降级失败（fail-closed）。"""


@dataclass
class Py35DowngradeStats:
    """降级统计（供 coverage 追溯）。"""

    changed: bool = False
    numeric_literals: int = 0
    fstrings: int = 0
    adjacent_string_groups: int = 0
    rules: list[str] = field(default_factory=list)


def _line_offsets(code: str) -> list[int]:
    """每行起始字符偏移（1-based 行号 → offsets[line - 1]）。"""
    offsets: list[int] = []
    pos = 0
    for ln in code.splitlines(keepends=True):
        offsets.append(pos)
        pos += len(ln)
    # 末尾无换行时 splitlines 仍包含最后一行；空串时兜底
    if not offsets:
        offsets.append(0)
    return offsets


def _abs_pos(offsets: list[int], row: int, col: int) -> int:
    return offsets[row - 1] + col


def _is_fstring_token(text: str) -> bool:
    m = _STRING_PREFIX_RE.match(text)
    if not m:
        return False
    return "f" in m.group(1).lower()


def _contains_joined_str(node: ast.AST) -> bool:
    return any(isinstance(n, ast.JoinedStr) for n in ast.walk(node))


class _NestedJoinedStrRewriter(ast.NodeTransformer):
    """把表达式 AST 内嵌的 JoinedStr 递归替换为 3.5 合法调用表达式。"""

    def __init__(self, token_src: str) -> None:
        self._token_src = token_src

    def visit_JoinedStr(self, node: ast.JoinedStr) -> ast.AST:  # noqa: N802
        expr = _joined_str_expr(node, self._token_src)
        try:
            return ast.parse(expr, mode="eval").body
        except SyntaxError as exc:  # pragma: no cover - 生成表达式自身应合法
            raise Py35SyntaxDowngradeError(
                "嵌套 f-string 降级表达式无法解析: %s" % exc) from exc


def _strip_numeric_underscores_in_source(src: str) -> str:
    """对表达式源码片段做 NUMBER token 级数字下划线剥离（不碰字符串/注释）。"""
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError) as exc:
        raise Py35SyntaxDowngradeError(
            "f-string 表达式 tokenize 失败: %s" % exc) from exc
    offsets = _line_offsets(src)
    edits: list[tuple[int, int, str]] = []
    for tok in toks:
        if tok.type == tokenize.NUMBER and "_" in tok.string:
            s = _abs_pos(offsets, tok.start[0], tok.start[1])
            e = _abs_pos(offsets, tok.end[0], tok.end[1])
            edits.append((s, e, _strip_numeric_underscores(tok.string)))
    if not edits:
        return src
    out = src
    for s, e, repl in reversed(edits):
        out = out[:s] + repl + out[e:]
    return out


def _expression_source(node: ast.AST, token_src: str) -> str:
    """取 f-string 内表达式源码：统一经 AST 反解析（不使用 get_source_segment）。

    CPython 3.11 的 f-string 内部节点位置可能覆盖 `{...}` 花括号/转换符边界
    （如无括号 tuple `f'{a, b}'` 的 get_source_segment 返回 `'{a, b}'`，被外层
    括号包裹后会静默变成 set `{a, b}`；带 `!r` 时甚至截断为 `'{a, b!'`）。
    统一 ast.unparse 得到规范化 3.5 合法表达式：含嵌套 JoinedStr 时先递归重写
    再 unparse，否则直接 unparse；数字下划线经 token 级兜底剥离；空串/异常
    fail-closed 抛 Py35SyntaxDowngradeError。
    """
    if _contains_joined_str(node):
        target = _NestedJoinedStrRewriter(token_src).visit(copy.deepcopy(node))
    else:
        target = node
    try:
        src = ast.unparse(target)
    except Exception as exc:  # noqa: BLE001 - fail-closed
        raise Py35SyntaxDowngradeError(
            "f-string 表达式反解析失败: %s" % exc) from exc
    if not src or not src.strip():
        raise Py35SyntaxDowngradeError("f-string 内表达式为空，无法安全降级")
    # 防御兜底：f-string 表达式内的数字下划线同样属于 3.6+ 语法（ast.unparse
    # 通常已规范化；保留 token 级剥离以防任何残余下划线形态）。
    return _strip_numeric_underscores_in_source(src.strip())


def _formatted_value_expr(fv: ast.FormattedValue, token_src: str) -> str:
    """单个替换字段降级为 `'{}'.format(...)` / `'{!r:{}}'.format(...)`。"""
    expr_src = _expression_source(fv.value, token_src)
    conv = fv.conversion
    if conv == -1:
        flag = ""
    elif conv == ord("s"):
        flag = "!s"
    elif conv == ord("r"):
        flag = "!r"
    elif conv == ord("a"):
        flag = "!a"
    else:
        raise Py35SyntaxDowngradeError(
            "未知 f-string 转换符 conversion=%r" % (conv,))
    if fv.format_spec is None:
        return "'{%s}'.format((%s))" % (flag, expr_src)
    spec_expr = _joined_str_expr(fv.format_spec, token_src)
    return "'{%s:{}}'.format((%s), (%s))" % (flag, expr_src, spec_expr)


def _joined_str_expr(node: ast.JoinedStr, token_src: str) -> str:
    """JoinedStr 降级为返回等价字符串的 3.5 表达式（从左到右逐段求值）。"""
    parts: list[str] = []
    for value in node.values:
        if isinstance(value, ast.Constant):
            if not isinstance(value.value, str):
                raise Py35SyntaxDowngradeError(
                    "f-string 字面量段非字符串: %r" % (value.value,))
            if value.value:
                parts.append(repr(value.value))
        elif isinstance(value, ast.FormattedValue):
            parts.append(_formatted_value_expr(value, token_src))
        else:
            raise Py35SyntaxDowngradeError(
                "f-string 含未知节点: %s" % type(value).__name__)
    if not parts:
        return "''"
    if len(parts) == 1:
        return parts[0]
    return "(" + " + ".join(parts) + ")"


def _convert_fstring_token(token_text: str) -> str:
    """真实 f-string token → Python 3.5 合法表达式（含整体括号由调用方添加）。"""
    try:
        parsed = ast.parse(token_text, mode="eval")
    except SyntaxError as exc:
        raise Py35SyntaxDowngradeError(
            "f-string token 解析失败: %s" % exc) from exc
    body = parsed.body
    if not isinstance(body, ast.JoinedStr):
        raise Py35SyntaxDowngradeError(
            "STR token 前缀含 f 但 AST 非 JoinedStr: %s" % type(body).__name__)
    return _joined_str_expr(body, token_text)


def _strip_numeric_underscores(token_text: str) -> str:
    """去除 NUMBER token 中的下划线并校验仍为合法数值字面量。"""
    stripped = token_text.replace("_", "")
    try:
        node = ast.parse(stripped, mode="eval").body
    except SyntaxError as exc:
        raise Py35SyntaxDowngradeError(
            "数字下划线剥离后非法: %r → %r (%s)" % (token_text, stripped, exc)
        ) from exc
    if not (isinstance(node, ast.Constant)
            and isinstance(node.value, (int, float, complex))
            and not isinstance(node.value, bool)):
        raise Py35SyntaxDowngradeError(
            "数字下划线剥离后非数值字面量: %r → %r" % (token_text, stripped))
    return stripped


def downgrade_py35_syntax(code: str) -> tuple[str, Py35DowngradeStats]:
    """对 Python 源码做确定性 3.5 语法降级；无目标语法时逐字节返回原串。

    仅使用 tokenize 定位 NUMBER/STRING token 与 AST JoinedStr 结构，禁止正则
    全文替换，确保普通字符串/注释中的 `1_000`、`f'{x}'` 文本不受影响。
    """
    stats = Py35DowngradeStats()
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(code).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError) as exc:
        raise Py35SyntaxDowngradeError(
            "tokenize 词法分析失败（fail-closed）: %s" % exc) from exc

    # 宿主 >=3.12 的 tokenizer 以 FSTRING_START/MIDDLE/END 拆分 f-string，
    # 本模块基于 3.11 宿主整体 STRING token 语义实现；遇到即 fail-closed，
    # 绝不静默放过未降级的 f-string。
    _fstring_start = getattr(tokenize, "FSTRING_START", None)
    if _fstring_start is not None and any(t.type == _fstring_start for t in tokens):
        raise Py35SyntaxDowngradeError(
            "宿主 tokenizer 以 FSTRING_START 切分 f-string（需 CPython 3.11 宿主，"
            "fail-closed）")

    # 词法错误（如未闭合字符串被切成 ERRORTOKEN）：fail-closed，绝不静默放过
    if any(t.type == tokenize.ERRORTOKEN for t in tokens):
        raise Py35SyntaxDowngradeError(
            "tokenize 产出 ERRORTOKEN（词法错误，fail-closed）")

    offsets = _line_offsets(code)
    edits: list[tuple[int, int, str]] = []  # (start_abs, end_abs, replacement)

    def tok_span(tok: tokenize.TokenInfo) -> tuple[int, int]:
        return (_abs_pos(offsets, tok.start[0], tok.start[1]),
                _abs_pos(offsets, tok.end[0], tok.end[1]))

    # 1) 数字下划线：仅 NUMBER token
    for tok in tokens:
        if tok.type == tokenize.NUMBER and "_" in tok.string:
            s, e = tok_span(tok)
            edits.append((s, e, _strip_numeric_underscores(tok.string)))
            stats.numeric_literals += 1

    # 2) f-string：按隐式拼接分组（组内可能混有普通字符串 token）
    i = 0
    n_tokens = len(tokens)
    while i < n_tokens:
        tok = tokens[i]
        if tok.type != tokenize.STRING:
            i += 1
            continue
        group = [tok]
        j = i
        while True:
            k = j + 1
            # 仅有 NL / COMMENT 可出现在同一隐式拼接组之间；
            # NEWLINE/INDENT/DEDENT 等为逻辑行边界，终止分组。
            while k < n_tokens and tokens[k].type in (tokenize.NL, tokenize.COMMENT):
                k += 1
            if k < n_tokens and tokens[k].type == tokenize.STRING:
                group.append(tokens[k])
                j = k
            else:
                break
        fstring_count = sum(1 for t in group if _is_fstring_token(t.string))
        if fstring_count:
            pieces: list[str] = []
            for t in group:
                if _is_fstring_token(t.string):
                    pieces.append(_convert_fstring_token(t.string))
                    stats.fstrings += 1
                else:
                    # 普通字符串保持原字面量文本（含前缀/转义逐字节不变）
                    pieces.append(t.string)
            if len(group) == 1:
                replacement = "(" + pieces[0] + ")"
            else:
                stats.adjacent_string_groups += 1
                g_start, _ = tok_span(group[0])
                _, g_end = tok_span(group[-1])
                out = "(" + pieces[0]
                for idx in range(1, len(group)):
                    _, prev_end = tok_span(group[idx - 1])
                    cur_start, _ = tok_span(group[idx])
                    gap = code[prev_end:cur_start]
                    out += " +" + gap + pieces[idx]
                out += ")"
                replacement = out
                edits.append((g_start, g_end, replacement))
                i = j + 1
                continue
            s, e = tok_span(group[0])
            edits.append((s, e, replacement))
        i = j + 1

    if not edits:
        return code, stats

    # 校验编辑区间互不重叠，再从后往前应用
    edits.sort(key=lambda item: (item[0], item[1]))
    for prev, cur in zip(edits, edits[1:]):
        if prev[1] > cur[0]:
            raise Py35SyntaxDowngradeError(
                "降级编辑区间重叠: %r 与 %r" % (prev[:2], cur[:2]))
    new_code = code
    for s, e, repl in reversed(edits):
        new_code = new_code[:s] + repl + new_code[e:]

    stats.changed = True
    if stats.numeric_literals:
        stats.rules.append("PY35-NUMERIC-UNDERSCORE")
    if stats.fstrings:
        stats.rules.append("PY35-FSTRING")
    return new_code, stats
