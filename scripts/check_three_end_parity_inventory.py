# -*- coding: utf-8 -*-
"""RFP-M2-003 (M2-S2 / OI-07 / T2): CLI / PyQt / Web 三端一致性清单静态抽取机检脚本。

特点：
1. 纯 Python 标准库只读静态抽取（AST / tomllib / 目录或 git tree 枚举），零运行时导入 quantstudio.*；
2. 支持 `--source worktree|head`（默认 worktree，CI 与本地验收一致；head 作基线对照）；
3. 执行四项硬门禁：
   - 检查 1：全量三端入口（scripts/子命令/resolve_cli/skill/PyQt tabs/db_helper/Web api+routes+services+jobs_child/Vue pages+AgentDrawer）与清单双向零差集；
   - 检查 2：shared_contract_registries 与源码枚举/常量/字面量一致，且校验 OI-08 / D-04 边界状态；
   - 检查 3：A 档安全门接线检查（runner.default_policy 三端调用、Web _guard + ack 三键、delivery verify-only、app.py 全路由与 X-Web-Token）；
   - 检查 4：OPS-2026-0003 覆盖度统计（uncovered_count == 0）、反占位扫描（禁 TBD/TODO/待补充）、A 档安全门非空、W1/W5 豁免与逐域 >=3 门槛核验。
"""
from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

PLACEHOLDER_TOKENS = ("待补充", "TBD", "TODO", "FIXME")
REQUIRED_CONVERT_EXEMPT_GAP_IDS = ("W1_CONVERT_BEHAVIOR_EXEMPT",)
W5_DOMAIN_ID = "w5_ptrade_convert"
W5_EXEMPT_GAP_ID = "W5_CONVERT_BEHAVIOR_EXEMPT"
REQUIRED_GAP_FIELDS = ("reason", "owner", "trigger_condition", "target_milestone")
REQUIRED_BEHAVIOR_DOMAINS = (
    "deploy_and_handoff",
    "manual_resolve",
    "delivery_verify",
    "shared_gates_and_inventory_guard",
    "w5_ptrade_convert",
)


class SourceReader:
    """只读双源读取器：支持 worktree 磁盘或 git HEAD 树。"""

    def __init__(self, repo: Path, source_mode: str):
        self.repo = repo.resolve()
        self.mode = source_mode
        self._head_files: set[str] | None = None

    def _load_head_files(self) -> set[str]:
        if self._head_files is None:
            out = subprocess.check_output(
                ["git", "-C", str(self.repo), "ls-tree", "-r", "--name-only", "HEAD"],
                text=True,
                encoding="utf-8",
            )
            self._head_files = {line.strip() for line in out.splitlines() if line.strip()}
        return self._head_files

    def exists_file(self, rel_path: str) -> bool:
        rel = rel_path.replace("\\", "/").lstrip("/")
        if self.mode == "worktree":
            return (self.repo / rel).is_file()
        return rel in self._load_head_files()

    def exists_dir(self, rel_path: str) -> bool:
        rel = rel_path.replace("\\", "/").strip("/")
        if self.mode == "worktree":
            return (self.repo / rel).is_dir()
        prefix = rel + "/"
        return any(f.startswith(prefix) for f in self._load_head_files())

    def read_text(self, rel_path: str) -> str:
        rel = rel_path.replace("\\", "/").lstrip("/")
        if self.mode == "worktree":
            return (self.repo / rel).read_text(encoding="utf-8")
        return subprocess.check_output(
            ["git", "-C", str(self.repo), "show", f"HEAD:{rel}"],
            text=True,
            encoding="utf-8",
        )

    def list_direct_files(self, rel_dir: str, suffix: str) -> list[str]:
        prefix = rel_dir.replace("\\", "/").strip("/")
        if self.mode == "worktree":
            d = self.repo / prefix
            if not d.is_dir():
                return []
            return sorted(
                f"{prefix}/{p.name}"
                for p in d.iterdir()
                if p.is_file() and p.name.endswith(suffix)
            )
        head_files = self._load_head_files()
        out = []
        p_prefix = prefix + "/"
        for f in head_files:
            if f.startswith(p_prefix):
                rest = f[len(p_prefix) :]
                if "/" not in rest and rest.endswith(suffix):
                    out.append(f)
        return sorted(out)


def _eval_string_consts(tree: ast.Module) -> dict[str, str]:
    consts: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                consts[node.targets[0].id] = node.value.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                consts[node.target.id] = node.value.value
    return consts


def _extract_assign_node(tree: ast.Module, target_name: str) -> ast.AST | None:
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == target_name:
                    return node.value
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == target_name:
                return node.value
    return None


def _eval_literal_sequence(node: ast.AST | None) -> list[Any]:
    if node is None:
        raise ValueError("Missing AST node")
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("frozenset", "set"):
        if len(node.args) == 1:
            return sorted(ast.literal_eval(node.args[0]))
    val = ast.literal_eval(node)
    if isinstance(val, (tuple, list)):
        return list(val)
    if isinstance(val, (set, frozenset)):
        return sorted(val)
    raise ValueError(f"Unsupported sequence AST: {ast.dump(node)}")


def _extract_enum_members(tree: ast.Module, class_name: str) -> dict[str, Any]:
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            members: dict[str, Any] = {}
            for stmt in node.body:
                if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                    members[stmt.targets[0].id] = ast.literal_eval(stmt.value)
            return members
    raise ValueError(f"Enum class not found: {class_name}")


def _extract_add_parsers(reader: SourceReader, rel_path: str, prefix: str) -> list[str]:
    tree = ast.parse(reader.read_text(rel_path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_parser":
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                found.add(f"{prefix}:{node.args[0].value}")
    return sorted(found)


def _discover_source_inventory(reader: SourceReader) -> dict[str, Any]:
    pyproj = tomllib.loads(reader.read_text("pyproject.toml"))
    scripts = pyproj.get("project", {}).get("scripts", {})
    cli_scripts = sorted(scripts.keys())

    cli_subcommands = sorted(
        _extract_add_parsers(reader, "quantstudio/strategy_compiler/cli.py", "qs-compile")
        + _extract_add_parsers(reader, "quantstudio/delivery/cli.py", "qs-deliver")
    )
    cli_modules = (
        ["quantstudio/ptrade_deploy/resolve_cli.py"]
        if reader.exists_file("quantstudio/ptrade_deploy/resolve_cli.py")
        else []
    )
    cli_only_skills = (
        ["skills/quantstudio-strategy-compiler"]
        if reader.exists_dir("skills/quantstudio-strategy-compiler")
        else []
    )

    pyqt_tabs = [
        p for p in reader.list_direct_files("quantstudio/gui/tabs", ".py") if not p.endswith("/__init__.py")
    ]
    gui_helpers = (
        ["quantstudio/gui/db_helper.py"] if reader.exists_file("quantstudio/gui/db_helper.py") else []
    )

    web_api_modules = [
        p for p in reader.list_direct_files("quantstudio/web/api", ".py") if not p.endswith("/__init__.py")
    ]
    web_service_modules = [
        p for p in reader.list_direct_files("quantstudio/web/services", ".py") if not p.endswith("/__init__.py")
    ]
    web_job_modules = [
        p
        for p in reader.list_direct_files("quantstudio/web/jobs", ".py")
        if p.endswith("_child.py")
    ]

    logbus_consts = _eval_string_consts(ast.parse(reader.read_text("quantstudio/web/core/logbus.py")))
    web_routes: list[str] = []
    for mod_path in web_api_modules:
        mod_tree = ast.parse(reader.read_text(mod_path))
        mod_consts = dict(logbus_consts)
        # Resolve direct aliases such as SSE_PATH = EVENTS_PATH
        for node in mod_tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                t_name = node.targets[0].id
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    mod_consts[t_name] = node.value.value
                elif isinstance(node.value, ast.Name) and node.value.id in mod_consts:
                    mod_consts[t_name] = mod_consts[node.value.id]
        for node in ast.walk(mod_tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute):
                        if (
                            isinstance(dec.func.value, ast.Name)
                            and dec.func.value.id == "router"
                            and dec.func.attr in ("get", "post", "put", "delete", "patch")
                            and dec.args
                        ):
                            a0 = dec.args[0]
                            if isinstance(a0, ast.Constant) and isinstance(a0.value, str):
                                route_path = a0.value
                            elif isinstance(a0, ast.Name) and a0.id in mod_consts:
                                route_path = mod_consts[a0.id]
                            else:
                                route_path = ast.unparse(a0)
                            web_routes.append(f"{dec.func.attr.upper()} {route_path}")

    webapp_pages = reader.list_direct_files("webapp/src/pages", ".vue")
    webapp_exempt_components = (
        ["webapp/src/components/AgentDrawer.vue"]
        if reader.exists_file("webapp/src/components/AgentDrawer.vue")
        else []
    )

    return {
        "cli_scripts": sorted(cli_scripts),
        "cli_subcommands": sorted(cli_subcommands),
        "cli_modules": sorted(cli_modules),
        "cli_only_skills": sorted(cli_only_skills),
        "pyqt_tabs": sorted(pyqt_tabs),
        "gui_helpers": sorted(gui_helpers),
        "web_api_modules": sorted(web_api_modules),
        "web_routes": sorted(web_routes),
        "web_service_modules": sorted(web_service_modules),
        "web_job_modules": sorted(web_job_modules),
        "webapp_pages": sorted(webapp_pages),
        "webapp_exempt_components": sorted(webapp_exempt_components),
    }


def _collect_inventory_sets(inv: dict[str, Any]) -> dict[str, set[str]]:
    domains = inv.get("domains", [])
    exemptions = inv.get("scope_exemptions", [])
    sets: dict[str, set[str]] = {
        "cli_scripts": set(),
        "cli_subcommands": set(),
        "cli_modules": set(),
        "cli_only_skills": set(),
        "pyqt_tabs": set(),
        "gui_helpers": set(),
        "web_api_modules": set(),
        "web_routes": set(),
        "web_service_modules": set(),
        "web_job_modules": set(),
        "webapp_pages": set(),
        "webapp_exempt_components": set(),
    }
    for d in domains:
        for key in (
            "cli_scripts",
            "cli_subcommands",
            "cli_modules",
            "pyqt_tabs",
            "gui_helpers",
            "web_api_modules",
            "web_routes",
            "web_service_modules",
            "web_job_modules",
            "webapp_pages",
        ):
            sets[key].update(d.get(key, []))
    for ex in exemptions:
        if ex.get("repo") != "QuantStudio":
            continue
        p = str(ex.get("path", ""))
        cat = ex.get("category")
        if cat == "cli_only_skill":
            sets["cli_only_skills"].add(p)
        elif p.startswith("webapp/src/pages/") and p.endswith(".vue"):
            sets["webapp_pages"].add(p)
        elif p.startswith("webapp/src/components/"):
            sets["webapp_exempt_components"].add(p)
    return sets


def _check_shared_registries(reader: SourceReader, inv: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    reg = inv.get("shared_contract_registries", {})

    cfg_tree = ast.parse(reader.read_text("quantstudio/ptrade_deploy/config.py"))
    src_profiles = _eval_literal_sequence(_extract_assign_node(cfg_tree, "PROFILES"))
    if src_profiles != reg.get("ptrade_deploy.config.PROFILES"):
        errors.append(f"PROFILES mismatch: src={src_profiles} inv={reg.get('ptrade_deploy.config.PROFILES')}")

    hm_tree = ast.parse(reader.read_text("quantstudio/ptrade_deploy/handoff_manifest.py"))
    for key, sym in (
        ("ptrade_deploy.handoff_manifest.ALLOWED_VERDICTS", "ALLOWED_VERDICTS"),
        ("ptrade_deploy.handoff_manifest.BLOCKED_VERDICTS", "BLOCKED_VERDICTS"),
        ("ptrade_deploy.handoff_manifest.ALLOWED_DB_FALLBACK_REASONS", "ALLOWED_DB_FALLBACK_REASONS"),
    ):
        val = sorted(_eval_literal_sequence(_extract_assign_node(hm_tree, sym)))
        if val != sorted(reg.get(key, [])):
            errors.append(f"{key} mismatch: src={val} inv={reg.get(key)}")

    pp_tree = ast.parse(reader.read_text("quantstudio/core/path_policy.py"))
    path_modes = sorted(_extract_enum_members(pp_tree, "PathMode").values())
    if path_modes != sorted(reg.get("core.path_policy.PathMode", [])):
        errors.append(f"PathMode mismatch: src={path_modes} inv={reg.get('core.path_policy.PathMode')}")

    cf_tree = ast.parse(reader.read_text("quantstudio/core/confirm.py"))
    confirm_levels = _extract_enum_members(cf_tree, "ConfirmLevel")
    if confirm_levels != reg.get("core.confirm.ConfirmLevel"):
        errors.append(f"ConfirmLevel mismatch: src={confirm_levels} inv={reg.get('core.confirm.ConfirmLevel')}")

    jc_tree = ast.parse(reader.read_text("quantstudio/core/job_contract.py"))
    job_states = sorted(_extract_enum_members(jc_tree, "JobState").values())
    if job_states != sorted(reg.get("core.job_contract.JobState", [])):
        errors.append(f"JobState mismatch: src={job_states} inv={reg.get('core.job_contract.JobState')}")
    rep_states = sorted(_extract_enum_members(jc_tree, "ReportStatus").values())
    if rep_states != sorted(reg.get("core.job_contract.ReportStatus", [])):
        errors.append(f"ReportStatus mismatch: src={rep_states} inv={reg.get('core.job_contract.ReportStatus')}")
    err_map_node = _extract_assign_node(jc_tree, "ERROR_MAP")
    err_keys = sorted(ast.literal_eval(err_map_node).keys())
    if err_keys != sorted(reg.get("core.job_contract.ERROR_MAP_KEYS", [])):
        errors.append(f"ERROR_MAP keys mismatch: src_len={len(err_keys)} inv_len={len(reg.get('core.job_contract.ERROR_MAP_KEYS', []))}")

    dm_tree = ast.parse(reader.read_text("quantstudio/strategy_compiler/design_metadata.py"))
    valid_profiles = sorted(_eval_literal_sequence(_extract_assign_node(dm_tree, "VALID_PROFILES")))
    if valid_profiles != sorted(reg.get("strategy_compiler.design_metadata.VALID_PROFILES", [])):
        errors.append(f"VALID_PROFILES mismatch: src={valid_profiles}")

    rd_tree = ast.parse(reader.read_text("quantstudio/strategy_compiler/render.py"))
    tpl_map_node = _extract_assign_node(rd_tree, "_PROFILE_TEMPLATE_MAP")
    tpl_keys = sorted(ast.literal_eval(tpl_map_node).keys())
    if tpl_keys != sorted(reg.get("strategy_compiler.render._PROFILE_TEMPLATE_MAP_KEYS", [])):
        errors.append(f"_PROFILE_TEMPLATE_MAP keys mismatch: src={tpl_keys}")

    # Verify deploy_tab.QUICK_PROFILES matches config.PROFILES
    dt_tree = ast.parse(reader.read_text("quantstudio/gui/tabs/deploy_tab.py"))
    quick_profiles = _eval_literal_sequence(_extract_assign_node(dt_tree, "QUICK_PROFILES"))
    if quick_profiles != src_profiles:
        errors.append(f"deploy_tab.QUICK_PROFILES mismatch: {quick_profiles} != {src_profiles}")

    # Verify D-04 ghost entry still absent & OI-08 resolve_cli not in scripts
    if reader.exists_dir("quantstudio/engine"):
        errors.append("D-04 drift: quantstudio/engine unexpectedly exists; update known_gaps")
    pyproj = tomllib.loads(reader.read_text("pyproject.toml"))
    if "qs-resolve" in pyproj.get("project", {}).get("scripts", {}):
        errors.append("OI-08 drift: qs-resolve registered in pyproject.toml; update known_gaps")

    # Verify runner.default_policy module grouping & callers
    dp_reg = reg.get("ptrade_deploy.runner.default_policy", {})
    if dp_reg.get("module") != "quantstudio/ptrade_deploy/runner.py" or dp_reg.get("symbol") != "default_policy":
        errors.append("ptrade_deploy.runner.default_policy registry metadata mismatch")

    return errors


def _ast_calls_func(tree: ast.Module, name: str) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == name:
                return True
            if isinstance(node.func, ast.Attribute) and node.func.attr == name:
                return True
    return False


def _ast_imports_from(tree: ast.Module, module_substr: str, symbol: str) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and module_substr in node.module:
            if any(alias.name == symbol for alias in node.names):
                return True
    return False


def _check_security_gates(reader: SourceReader, discovered: dict[str, Any]) -> list[str]:
    errors: list[str] = []

    runner_tree = ast.parse(reader.read_text("quantstudio/ptrade_deploy/runner.py"))
    if not any(isinstance(n, ast.FunctionDef) and n.name == "default_policy" for n in runner_tree.body):
        errors.append("quantstudio/ptrade_deploy/runner.py missing def default_policy()")

    for shell_path in (
        "quantstudio/strategy_compiler/cli.py",
        "quantstudio/gui/tabs/deploy_tab.py",
        "quantstudio/web/jobs/ptrade_deploy_child.py",
    ):
        t = ast.parse(reader.read_text(shell_path))
        if not (_ast_imports_from(t, "ptrade_deploy.runner", "default_policy") and _ast_calls_func(t, "default_policy")):
            errors.append(f"{shell_path} missing import/call of ptrade_deploy.runner.default_policy()")

    # Web ptrade_deploy API: create/resolve/cancel must call _guard(..., confirm=True), create checks ack 3 keys
    pd_api_text = reader.read_text("quantstudio/web/api/ptrade_deploy.py")
    pd_api_tree = ast.parse(pd_api_text)
    for fn_name in ("create", "resolve", "cancel"):
        fn_node = next(
            (n for n in pd_api_tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == fn_name),
            None,
        )
        if fn_node is None:
            errors.append(f"web/api/ptrade_deploy.py missing {fn_name}")
            continue
        has_confirm_guard = any(
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "_guard"
            and any(
                kw.arg == "confirm" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                for kw in n.keywords
            )
            for n in ast.walk(fn_node)
        )
        if not has_confirm_guard:
            errors.append(f"web/api/ptrade_deploy.py:{fn_name} missing _guard(..., confirm=True)")
    for ack_key in ("overwrite", "archive", "no_auto_rollback"):
        if f'"{ack_key}"' not in pd_api_text:
            errors.append(f"web/api/ptrade_deploy.py missing ack key {ack_key}")

    # R1-2: web/api/delivery.py must stay verify-only (no export/import endpoints)
    deliv_routes = [r for r in discovered["web_routes"] if "/api/deliveries" in r]
    bad_deliv = [r for r in deliv_routes if "export" in r or "import" in r]
    if bad_deliv:
        errors.append(f"web/api/delivery.py violated verify-only boundary: {bad_deliv}")

    # Web app.py mounts all api/*.py modules and enforces x-web-token
    app_text = reader.read_text("quantstudio/web/app.py")
    app_tree = ast.parse(app_text)
    api_aliases: dict[str, str] = {}
    for node in ast.walk(app_tree):
        if isinstance(node, ast.ImportFrom) and node.module == "api" and node.level == 1:
            for alias in node.names:
                api_aliases[alias.asname or alias.name] = f"quantstudio/web/api/{alias.name}.py"
    mounted: set[str] = set()
    for node in ast.walk(app_tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "include_router":
            if node.args and isinstance(node.args[0], ast.Attribute) and isinstance(node.args[0].value, ast.Name):
                alias_name = node.args[0].value.id
                if alias_name in api_aliases:
                    mounted.add(api_aliases[alias_name])
    unmounted = sorted(set(discovered["web_api_modules"]) - mounted)
    if unmounted:
        errors.append(f"web/app.py failed to mount api modules: {unmounted}")
    if "x-web-token" not in app_text:
        errors.append("web/app.py missing x-web-token enforcement")

    return errors


def _scan_placeholders(obj: Any, path: str = "$") -> list[str]:
    hits: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            hits.extend(_scan_placeholders(v, f"{path}.{k}"))
    elif isinstance(obj, list):
        for idx, v in enumerate(obj):
            hits.extend(_scan_placeholders(v, f"{path}[{idx}]"))
    elif isinstance(obj, str):
        for tok in PLACEHOLDER_TOKENS:
            if tok in obj:
                hits.append(f"{path} contains placeholder {tok!r}")
    return hits


# [SDD-SYNC: v1.3 SPEC-W3-DISPLAY-001]
_BASE = "98ff5921e1ef9426e3c82ed8034d1976bed741ec"
_BLOB = "db4dac9ac1415cfcd4ba4e259814abdf8b05b01a"
_SPEC = "SPEC-W3-DISPLAY-001"
_W3_REFS = {
    "tests/test_w3_readonly_parity.py::test_three_end_matrix",
    "tests/test_w3_readonly_limits.py::test_cancel_and_busy",
    "tests/test_w3_readonly_entries.py::test_cli_readonly",
    "tests/test_w3_readonly_entries.py::test_web_full_auth",
    "tests/test_w3_readonly_entries.py::test_pyqt_display",
    "tests/test_w3_inventory_negative.py::test_inventory_mutants",
}


def _history(mode, explicit, commit, blob, domain):
    return (mode == "head" and not explicit and commit == _BASE and blob == _BLOB
            and "spec_id" not in domain)


def _reachable(tree, starts):
    """只遍历实际调用及连接的回调，忽略死分支与返回后的语句。"""
    functions = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    aliases = {a.asname or a.name: a.name for n in tree.body
               if isinstance(n, ast.ImportFrom) for a in n.names}
    queue, done, calls = list(starts), set(), set()

    def visit(n):
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            return
        if isinstance(n, ast.If) and isinstance(n.test, ast.Constant):
            for child in n.body if n.test.value else n.orelse:
                visit(child)
            return
        if isinstance(n, ast.Call):
            name = ast.unparse(n.func).split(".")[-1]
            name = aliases.get(name, name)
            calls.add(name)
            queue.append(name)
            if name in ("connect", "singleShot") and n.args:
                queue.append(ast.unparse(n.args[-1]).split(".")[-1])
        for child in ast.iter_child_nodes(n):
            visit(child)
            if isinstance(child, (ast.Return, ast.Raise)):
                break

    while queue:
        name = queue.pop()
        if name in done or name not in functions:
            continue
        done.add(name)
        for stmt in functions[name].body:
            visit(stmt)
            if isinstance(stmt, (ast.Return, ast.Raise)):
                break
    return calls, done


_FRONTEND_CHECK = r"""
const fs = require('fs'), ts = require('typescript'), vue = require('@vue/compiler-sfc')
const [client, page] = JSON.parse(fs.readFileSync(0, 'utf8'))
const {descriptor, errors} = vue.parse(page)
if (errors.length || !descriptor.scriptSetup || !descriptor.template) throw Error('Vue SFC')
function parse(src, kind=ts.ScriptKind.TS) {
  const f=ts.createSourceFile('input.ts',src,ts.ScriptTarget.Latest,true,kind)
  if(f.parseDiagnostics.length) throw Error('TypeScript syntax')
  return f
}
function walk(n,fn) {
  if(ts.isIfStatement(n) && n.expression.kind===ts.SyntaxKind.FalseKeyword) return
  fn(n)
  ts.forEachChild(n,c=>{walk(c,fn)})
}
function func(src, name) {
  const f=parse(src).statements.find(n=>ts.isFunctionDeclaration(n)&&n.name?.text===name)
  if(!f?.body) throw Error(name)
  return f.body
}
let request=false, query=false, bind=false
walk(func(client,'syncDiagnosis'),n=>{
  if(ts.isCallExpression(n)&&n.expression.getText()==='request'&&
     n.arguments[0]?.text==='/api/sync/diagnosis'&&ts.isAwaitExpression(n.parent)
     &&ts.isReturnStatement(n.parent.parent)) request=true
})
walk(func(descriptor.scriptSetup.content,'refreshDiagnosis'),n=>{
  if(ts.isCallExpression(n)&&n.expression.getText()==='api.syncDiagnosis'&&
     n.parent.parent.name?.text==='view') query=true
  if(ts.isBinaryExpression(n)&&n.left.getText()==='diagnosis.value'&&n.right.getText()==='view'
     &&n.operatorToken.kind===ts.SyntaxKind.EqualsToken) bind=true
})
if(!request||!query||!bind) throw Error('syncDiagnosis request -> diagnosis.value')
const result=vue.compileTemplate({source:descriptor.template.content,filename:'TasksPage.vue',id:'w3'})
if(result.errors.length)throw Error('template')
const fields=new Set()
let loop=false, refresh=false
walk(parse(result.code,ts.ScriptKind.JS),n=>{
  if(ts.isPropertyAccessExpression(n)){
    if(n.expression.getText()==='row'||n.expression.getText()==='row.cloud_g2')fields.add(n.name.text)
    if(n.name.text==='refreshDiagnosis')refresh=true
  }
  if(ts.isCallExpression(n)&&n.arguments[0]?.getText()==='_ctx.diagnosis.items'&&
     n.arguments[1]?.parameters?.[0]?.name?.text==='row')loop=true
})
if(!loop||!refresh)throw Error('diagnosis.items -> row / refresh')
for(const k of 'task key committed_watermark session_max db_max_raw observed_at comparison freshness cloud_comparison coverage quality_gate evidence_state raw_cloud_comparison display_cloud_comparison footnote_code footnote_zh'.split(' '))
  if(!fields.has(k))throw Error('missing '+k)
"""


def _w3_check(reader, domain):
    errors = []
    def need(ok, path, symbol):
        if not ok:
            errors.append(f"W3 {path}: {symbol}")

    need(domain.get("spec_id") == _SPEC, "inventory", _SPEC)
    for field, name in (("cli_scripts", "qs-sync-diagnose"),
                        ("web_api_modules", "quantstudio/web/api/sync_diagnosis.py"),
                        ("web_routes", "GET /api/sync/diagnosis"),
                        ("security_gates", "w3_readonly_diagnose_sync_contract"),
                        ("security_gates", "web_token_auth")):
        need(name in domain.get(field, []), "inventory", name)
    refs = domain.get("behavior_test_refs", [])
    need(isinstance(refs, list) and set(refs) == _W3_REFS and len(refs) == len(_W3_REFS),
         "inventory", "behavior_test_refs")
    for ref in sorted(_W3_REFS):
        path, symbol = ref.split("::")
        tree = ast.parse(reader.read_text(path))
        need(any(isinstance(n, ast.FunctionDef) and n.name == symbol and
                 any(isinstance(s, ast.Assert) for s in ast.walk(n)) for n in tree.body), path, symbol)
    cli = tomllib.loads(reader.read_text("pyproject.toml"))["project"]["scripts"]
    need(cli.get("qs-sync-diagnose") == "quantstudio.delivery.readonly_cli:main",
         "pyproject.toml", "qs-sync-diagnose")
    for path, entry, required in (
        ("quantstudio/delivery/readonly_cli.py", "main", {"diagnose", "describe", "print", "dumps"}),
        ("quantstudio/web/api/sync_diagnosis.py", "sync_diagnosis", {"diagnose", "JSONResponse"}),
        ("quantstudio/delivery/readonly_diagnosis.py", "diagnose",
         {"diagnose_sync", "project_diagnose_sync_result", "_row"}),
    ):
        tree = ast.parse(reader.read_text(path))
        calls, _ = _reachable(tree, [entry])
        for name in required:
            need(name in calls, path, f"{entry} -> {name}")
        code = ast.unparse(tree)
        if entry == "main":
            need("json.dumps(view," in code and "describe(row)" in code and "print(output)" in code,
                 path, "view -> stdout")
        elif entry == "sync_diagnosis":
            need("@router.get('/api/sync/diagnosis')" in code and "JSONResponse(view," in code,
                 path, "GET /api/sync/diagnosis -> view")
        else:
            need("read_facts=source" in code and "budget=ctx.budget" in code and "policy=ctx.policy" in code
                 and "project_diagnose_sync_result(result," in code and "projection['items']" in code
                 and "rows.append(row)" in code and "items=rows" in code, path, "diagnose_sync -> G2 -> items")
            for k in ("committed_watermark", "session_max", "db_max_raw", "observed_at", "comparison",
                      "freshness", "coverage", "quality_gate", "evidence_state", "cloud_comparison",
                      "raw_cloud_comparison", "display_cloud_comparison", "footnote_code", "footnote_zh"):
                need(code.count(repr(k)) >= (2 if k.startswith("footnote") else 1), path, k)
    app = ast.parse(reader.read_text("quantstudio/web/app.py"))
    need("app.include_router(sync_diagnosis_api.router)" in ast.unparse(app), "app.py", "include_router")
    need("/api/sync/diagnosis" not in ast.unparse(_extract_assign_node(app, "PUBLIC_PATHS")),
         "app.py", "PUBLIC_PATHS")
    path = "quantstudio/gui/tabs/task_tab.py"
    gui = ast.parse(reader.read_text(path))
    calls, reached = _reachable(gui, ["refresh", "_deferred_first_render", "_render_tasks", "_accept_diagnosis"])
    for forbidden in ("_resolve_watermark_cached", "_format_data_bound", "_format_gate_status",
                      "_busy_placeholder", "_busy_hint", "get_watermarks", "get_data_bounds", "get_watermark_gate_status"):
        need(forbidden not in calls, path, "bypass " + forbidden)
    need({"_request_diagnosis", "_diagnosis_cells", "_load_tasks"} <= reached and
         {"describe", "_DiagnosisWorker", "start"} <= calls, path, "refresh -> diagnosis")
    code = ast.unparse(gui)
    for link in ("self._diagnosis_ready.connect(self._accept_diagnosis)", "diagnose(self.factory())",
                 "self.ready.emit(self.generation, view)", "cell('session_max')", "cell('committed_watermark')",
                 "cell('quality_gate')", "item.setToolTip(tip)"):
        need(link in code, path, link)
    need("db_max_raw" not in code, path, "raw fallback")
    try:
        result = subprocess.run(
            ["node", "-e", _FRONTEND_CHECK], cwd=reader.repo / "webapp", timeout=20,
            input=json.dumps([reader.read_text("webapp/src/api/client.ts"),
                              reader.read_text("webapp/src/pages/TasksPage.vue")]),
            capture_output=True, text=True, encoding="utf8", errors="replace")
        need(result.returncode == 0, "TasksPage.vue", "Vue/TypeScript " + result.stderr[:700])
    except (OSError, subprocess.TimeoutExpired) as exc:
        errors.append(f"W3 TasksPage.vue: parser unavailable ({type(exc).__name__})")
    return errors



_W2_FRONTEND = r"""
const ts = require('typescript'), vue = require('@vue/compiler-sfc')
const [client, page, follow] = JSON.parse(require('fs').readFileSync(0,'utf8'))
const {descriptor,errors}=vue.parse(page)
if(errors.length) throw Error('Vue')
function parse(s) {
  const f=ts.createSourceFile('w2.ts',s,ts.ScriptTarget.Latest,true)
  if(f.parseDiagnostics.length) throw Error('TS')
  return f
}
function has(n,fn) {
  if (ts.isIfStatement(n)&&n.expression.kind===ts.SyntaxKind.FalseKeyword) return false
  return !!fn(n)||!!ts.forEachChild(n,c=>has(c,fn))
}
const script=parse(descriptor.scriptSetup.content)
const fun=(s,name)=>s.statements.find(n=>ts.isFunctionDeclaration(n)&&n.name?.text===name).body
const manage=fun(script,'manage')
const call=(n,k)=>ts.isCallExpression(n)&&n.expression.getText()===k
const compiled=vue.compileTemplate({source:descriptor.template.content,id:'w2',filename:'deploy.vue'})
if (compiled.errors.length) throw Error('template')
const view=parse(compiled.code)
const diagnostic=fun(parse(follow),'deriveDiagnostic')
console.log(JSON.stringify({
  request:has(parse(client),n=>ts.isPropertyAssignment(n)&&n.name.getText()==='managedPtrade'
    &&has(n.initializer,x=>call(x,'danger')&&x.arguments[0]?.text==='/api/deploys/ptrade')),
  manage:has(manage,n=>call(n,'api.managedPtrade'))&&has(manage,n=>call(n,'deriveDiagnostic')),
  confirm:has(fun(script,'confirmRun'),n=>call(n,'manage')&&n.arguments[0]?.text==='deploy')
    &&['ackOverwrite.value','ackArchive.value','ackNoRollback.value'].every(k=>has(manage,n=>n.getText()===k)),
  display:['inspect','ack_degraded'].every(k=>has(view,n=>ts.isCallExpression(n)&&n.expression.getText().endsWith('.manage')&&n.arguments[0]?.text===k))
    &&has(view,n=>n.getText().endsWith('diagnostic.ack')),
  diagnostic:has(diagnostic,n=>n.getText()==='e?.detail?.error?.detail')
    &&has(diagnostic,n=>n.text==='HANDOFF_DEGRADED_BLOCKED')&&has(diagnostic,n=>n.text==='NOT_RUN')
}))
"""


def _managed_checks(reader, inv):
    """受管子契约独立计数。静态检查不代替行为和实机。"""
    domain = next(d for d in inv["domains"] if d["domain_id"] == "w2_ptrade_deploy")
    reg = domain["managed_contract"]
    checks = {"registration": reg == {
        "spec_id": "SPEC-W2-CONSUME-001",
        "cli": ["@registered", "--managed-task", "--confirm-managed", "--ack-degraded"],
        "web": ["inspect", "ack_degraded", "deploy"],
        "confirm": ["overwrite", "archive", "no_auto_rollback"],
        "blocked": ["HANDOFF_DEGRADED_BLOCKED", 409, 3, "NOT_RUN"],
        "ack_state": ["absent", "recorded", "write_failed"],
        "view": "webapp/src/pages/deployFollow.ts#deriveDiagnostic",
        "tests": ["tests/test_m3_w2_consumer.py", "tests/test_m3_w2_real_e2e.py"]}}
    for name, path, entry, calls, fragments in (
        ("cli", "strategy_compiler/cli", "cmd_deploy", ["inspect_task", "isatty", "run_deploy"],
         ["'@registered'", "return v['exit_code']", "v['detail']['event_id']"]),
        ("gui", "gui/tabs/deploy_tab", "_setup_ui", ["inspect_task", "_require_l2", "_start", "_confirm"],
         ["self.ack_btn.setEnabled(False)", "QMessageBox.StandardButton.No", "self.managed_result = result"]),
        ("worker", "gui/tabs/deploy_tab", "run", ["run_deploy_kernel", "deploy_options"], []),
        ("api", "web/api/ptrade_deploy", "create", ["inspect_task", "http_status", "create"],
         ["'ack_degraded'", "body['confirm_managed'] is not True", "value is True", "extra=result['detail']"]),
        ("parent", "web/services/ptrade_deploy_svc", "create", ["recheck", "guard_history", "spawn"],
         ["'--snapshot-sha'", "'--managed-task'"]),
        ("child", "web/jobs/ptrade_deploy_child", "main", ["verify", "recheck", "_run_deploy"],
         ["job['job_id'] != args.job_id", "verified.config"]),
        ("runner", "ptrade_deploy/runner", "run_deploy", ["guard_history", "inspect_task", "recheck", "deliver"],
         ["require_handoff_manifest = True", "if verified:", "else:\n            _cfg_hm_raw"]),
        ("consumer", "ptrade_deploy/managed_consumer", "inspect_task", ["verify", "_audit", "_commit", "validate_handoff_manifest"],
         ["'write_failed'", "'recorded'", "'absent'", "strict_gate=True", "expected_spec_version='v1.5'"]),
    ):
        tree = ast.parse(reader.read_text("quantstudio/" + path + ".py"))
        code = ast.unparse(tree)
        reachable, _ = _reachable(tree, [entry])
        checks[name] = set(calls) <= reachable and all(x in code for x in fragments)
        if name == "cli":
            checks["flags"] = all(repr(k) in code for k in reg["cli"]) and "add_mutually_exclusive_group" in code
        if name == "consumer":
            checks["readonly"] = not ({"verify_w5_receipt", "_managed_w5", "_freeze_w5", "publish_managed_w5"} & reachable)
    tree = ast.parse(reader.read_text("quantstudio/core/job_contract.py"))
    codes = ast.literal_eval(_extract_assign_node(tree, "ERROR_MAP"))
    checks["errors"] = (codes["HANDOFF_DEGRADED_BLOCKED"] == (409, 3, "降级仅可知悉")
                        and codes["ARTIFACT_INTEGRITY_FAILED"][:2] == (409, 9))
    result = subprocess.run(["node", "-e", _W2_FRONTEND], cwd=reader.repo / "webapp", timeout=20,
        input=json.dumps([reader.read_text("webapp/src/" + p)
                          for p in ("api/client.ts", "pages/DeployPage.vue", "pages/deployFollow.ts")]),
        text=True, encoding="utf8", capture_output=True, check=True)
    checks.update(json.loads(result.stdout))
    return checks


def run_check(
    repo: Path,
    inventory_path: Path,
    source_mode: str,
    strict: bool,
    *,
    explicit_inventory: bool = False,
) -> dict[str, Any]:
    reader = SourceReader(repo, source_mode)
    rel_inv = "config/three_end_parity_inventory.json"
    if explicit_inventory:
        if not inventory_path.is_file():
            raise FileNotFoundError(f"Inventory file not found: {inventory_path}")
        inv = json.loads(inventory_path.read_text(encoding="utf-8"))
        inventory_source = "explicit_path"
    elif source_mode == "head" and reader.exists_file(rel_inv):
        inv = json.loads(reader.read_text(rel_inv))
        inventory_source = "head"
    elif inventory_path.is_file():
        inv = json.loads(inventory_path.read_text(encoding="utf-8"))
        inventory_source = "worktree" if source_mode == "worktree" else "worktree_fallback"
    elif source_mode == "head":
        try:
            rel_custom = str(inventory_path.relative_to(repo)).replace("\\", "/")
        except ValueError:
            rel_custom = rel_inv
        inv = json.loads(reader.read_text(rel_custom))
        inventory_source = "head"
    else:
        raise FileNotFoundError(f"Inventory file not found: {inventory_path}")

    commit = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    blob = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD:" + rel_inv], text=True).strip()
    domain = next((d for d in inv.get("domains", []) if d.get("domain_id") == "w3_watermark_and_tasks"), {})
    historical = _history(source_mode, explicit_inventory, commit, blob, domain)
    if inventory_source == "worktree_fallback":
        raise ValueError("HEAD inventory missing")
    discovered = _discover_source_inventory(reader)
    inv_sets = _collect_inventory_sets(inv)

    # Check 1: bidirectional zero diff
    diff_details: dict[str, dict[str, list[str]]] = {}
    diff_errors: list[str] = []
    total_discovered = 0
    for cat, src_list in discovered.items():
        src_set = set(src_list)
        inv_set = inv_sets[cat]
        total_discovered += len(src_set)
        missing_in_inv = sorted(src_set - inv_set)
        extra_in_inv = sorted(inv_set - src_set)
        if missing_in_inv or extra_in_inv:
            diff_details[cat] = {
                "missing_from_inventory": missing_in_inv,
                "extra_in_inventory": extra_in_inv,
            }
            diff_errors.append(
                f"{cat}: missing_from_inventory={missing_in_inv}, extra_in_inventory={extra_in_inv}"
            )

    # Check 2: shared registries
    registry_errors = _check_shared_registries(reader, inv)

    # Check 3: security gates
    gate_errors = _check_security_gates(reader, discovered)

    # Check 4: anti-placeholder, exemptions, W1/W5 known_gaps, coverage count, >=3 behavior targets
    hygiene_errors = _scan_placeholders(inv)
    exemptions = inv.get("scope_exemptions", [])
    exempt_repo_items = 0
    for ex in exemptions:
        if not str(ex.get("reason", "")).strip():
            hygiene_errors.append(f"Empty exemption reason for {ex.get('id')}")
        if ex.get("repo") == "QuantStudio":
            p = str(ex.get("path", ""))
            # Count discovered items covered via scope_exemptions
            for cat in ("cli_only_skills", "webapp_pages", "webapp_exempt_components"):
                if p in discovered[cat]:
                    exempt_repo_items += 1

    gaps_by_id = {g.get("gap_id"): g for g in inv.get("known_gaps", [])}
    for gid in REQUIRED_CONVERT_EXEMPT_GAP_IDS:
        g = gaps_by_id.get(gid)
        if not g:
            hygiene_errors.append(f"known_gaps missing {gid}")
            continue
        for fld in REQUIRED_GAP_FIELDS:
            if not str(g.get(fld, "")).strip():
                hygiene_errors.append(f"known_gaps[{gid}] missing non-empty {fld}")
    if W5_EXEMPT_GAP_ID in json.dumps(inv, ensure_ascii=False):
        hygiene_errors.append(
            f"{W5_EXEMPT_GAP_ID} must remain removed (no W5 exemption backfill)"
        )

    for d in inv.get("domains", []):
        if d.get("tier") == "A" and not d.get("security_gates"):
            hygiene_errors.append(f"Tier A domain {d.get('domain_id')} has empty security_gates")

    targets = inv.get("behavior_parity_targets", {})
    min_per = int(targets.get("min_per_domain", 0))
    if min_per < 3:
        hygiene_errors.append(f"behavior_parity_targets.min_per_domain={min_per} < 3")
    dom_targets = targets.get("domains")
    if not isinstance(dom_targets, dict) or not dom_targets:
        hygiene_errors.append("behavior_parity_targets.domains must be a non-empty dict")
    else:
        for req_dom in REQUIRED_BEHAVIOR_DOMAINS:
            if req_dom not in dom_targets:
                hygiene_errors.append(f"behavior_parity_targets.domains missing required domain: {req_dom}")
            elif int(dom_targets[req_dom]) < 3:
                hygiene_errors.append(f"behavior_parity_targets[{req_dom}]={dom_targets[req_dom]} < 3")
        for dom, cnt in dom_targets.items():
            if int(cnt) < 3:
                hygiene_errors.append(f"behavior_parity_targets[{dom}]={cnt} < 3")

    # W5 behavior parity denominator: domain refs must be unique, real,
    # collectable and count-consistent with the target; no W5 exemption.
    w5_domain = next(
        (d for d in inv.get("domains", []) if d.get("domain_id") == W5_DOMAIN_ID),
        None,
    )
    if w5_domain is None:
        hygiene_errors.append(f"domains missing required {W5_DOMAIN_ID}")
    else:
        if w5_domain.get("known_gaps"):
            hygiene_errors.append(
                f"{W5_DOMAIN_ID} known_gaps must be empty (exemption removed)"
            )
        w5_refs = w5_domain.get("behavior_test_refs", [])
        if not isinstance(w5_refs, list):
            hygiene_errors.append(f"{W5_DOMAIN_ID} behavior_test_refs must be a list")
            w5_refs = []
        if len(w5_refs) != len(set(w5_refs)):
            hygiene_errors.append(f"{W5_DOMAIN_ID} behavior_test_refs has duplicates")
        target_w5 = (
            int(dom_targets.get(W5_DOMAIN_ID, 0))
            if isinstance(dom_targets, dict)
            else 0
        )
        min_refs = max(3, min_per)
        if len(w5_refs) < min_refs:
            hygiene_errors.append(
                f"{W5_DOMAIN_ID} behavior_test_refs count {len(w5_refs)} < {min_refs}"
            )
        if len(w5_refs) != target_w5:
            hygiene_errors.append(
                f"{W5_DOMAIN_ID} behavior_test_refs count {len(w5_refs)} "
                f"!= target {target_w5}"
            )
        for ref in sorted(set(map(str, w5_refs))):
            if "::" not in ref:
                hygiene_errors.append(
                    f"{W5_DOMAIN_ID} malformed behavior ref (expected path::func): {ref!r}"
                )
                continue
            path_part, _, func_part = ref.partition("::")
            if (
                not path_part.endswith(".py")
                or not func_part.isidentifier()
                or "::" in func_part
            ):
                hygiene_errors.append(
                    f"{W5_DOMAIN_ID} malformed behavior ref: {ref}"
                )
                continue
            if not reader.exists_file(path_part):
                hygiene_errors.append(
                    f"{W5_DOMAIN_ID} behavior ref file missing: {path_part}"
                )
                continue
            try:
                ref_tree = ast.parse(reader.read_text(path_part))
            except (OSError, SyntaxError) as exc:
                hygiene_errors.append(
                    f"{W5_DOMAIN_ID} behavior ref parse failed {path_part}: {exc}"
                )
                continue
            fn = next(
                (
                    n
                    for n in ref_tree.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and n.name == func_part
                ),
                None,
            )
            if fn is None or not func_part.startswith("test_"):
                hygiene_errors.append(
                    f"{W5_DOMAIN_ID} behavior ref function not collectable: {ref}"
                )
            elif not any(isinstance(s, ast.Assert) for s in ast.walk(fn)):
                hygiene_errors.append(
                    f"{W5_DOMAIN_ID} behavior ref has no assertion: {ref}"
                )

    covered_in_inv = sum(
        len(set(discovered[cat]) & inv_sets[cat]) for cat in discovered
    )
    uncovered_count = sum(
        len(set(discovered[cat]) - inv_sets[cat]) for cat in discovered
    )
    if strict and (inv.get("schema_version") != "1.0" or not inv.get("meta", {}).get("spec_ref")):
        hygiene_errors.append("Strict metadata check failed")

    w3_errors = []
    if not historical:
        try:
            w3_errors = _w3_check(reader, domain)
        except (OSError, ValueError, SyntaxError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
            w3_errors = [f"W3 validation failed: {exc}"]
    expected = 144 if historical else 147
    if total_discovered != expected:
        w3_errors.append(f"inventory size: expected {expected}, got {total_discovered}")
    # C2 的 HEAD 视图只含合流时的 147 个入口，严禁让工作树或外置登记借此跳过受管核验。
    c2_head = (source_mode == "head" and not explicit_inventory
               and commit == "f9deba3caff36bf80b6c08db21e4bd0dec582d65"
               and blob == "25335c80a159d39e02813b0a2f187605d163ee34"
               and not reader.exists_file("quantstudio/ptrade_deploy/managed_consumer.py"))
    managed_checks = {}
    if not historical and not c2_head:
        try:
            managed_checks = _managed_checks(reader, inv)
        except (OSError, ValueError, SyntaxError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
            managed_checks = {"managed_source_or_parser": False}
    missing = [key for key, ok in managed_checks.items() if not ok]
    all_errors = diff_errors + registry_errors + gate_errors + hygiene_errors + w3_errors
    all_errors.extend("W2 managed: " + key for key in missing)
    return {
        "source_mode": source_mode,
        "managed_status": ("not_in_head_baseline" if historical or c2_head else
                           "failed" if missing else "static_passed"),
        "managed_coverage": {"total": len(managed_checks), "missing": missing,
                             "covered": len(managed_checks) - len(missing)},
        "commit": commit,
        "w3_readonly_check_status": ("not_in_head_baseline" if historical else
                                     "failed" if w3_errors else "static_passed"),
        "behavior_status": "requires_separate_execution_evidence",
        "inventory_source": inventory_source,
        "all_passed": len(all_errors) == 0,
        "coverage": {
            "total_discovered": total_discovered,
            "covered_count": covered_in_inv,
            "exempt_count": exempt_repo_items,
            "uncovered_count": uncovered_count,
        },
        "discovered_counts": {k: len(v) for k, v in discovered.items()},
        "checks": {
            "check1_bidirectional_diff": {"passed": len(diff_errors) == 0, "diffs": diff_details},
            "check2_shared_registries": {"passed": len(registry_errors) == 0, "errors": registry_errors},
            "check3_security_gates": {"passed": len(gate_errors) == 0, "errors": gate_errors},
            "check4_ops_2026_0003_hygiene": {"passed": len(hygiene_errors) == 0, "errors": hygiene_errors},
        },
        "errors": all_errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="RFP-M2-003 (M2-S2) 三端一致性对照清单只读静态抽取机检脚本"
    )
    default_repo = Path(__file__).resolve().parents[1]
    parser.add_argument("--repo", default=str(default_repo), help="仓库根目录")
    parser.add_argument(
        "--inventory",
        default=None,
        help="清单 JSON 路径（默认 <repo>/config/three_end_parity_inventory.json）",
    )
    parser.add_argument(
        "--source",
        choices=("worktree", "head"),
        default="worktree",
        help="只读静态抽取来源：worktree（默认，CI 与本地验收口径）或 head（基线对照）",
    )
    parser.add_argument("--json", action="store_true", help="输出结构化 JSON 结果")
    parser.add_argument("--strict", action="store_true", help="启用严格元数据断言")
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve()
    explicit = args.inventory is not None
    inv_path = Path(args.inventory).resolve() if explicit else (repo / "config" / "three_end_parity_inventory.json")
    result = run_check(repo, inv_path, args.source, args.strict, explicit_inventory=explicit)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        cov = result["coverage"]
        print(
            f"[three-end-parity] source={result['source_mode']} "
            f"total_discovered={cov['total_discovered']} "
            f"covered_count={cov['covered_count']} "
            f"exempt_count={cov['exempt_count']} "
            f"uncovered_count={cov['uncovered_count']} "
            f"verdict={'PASS' if result['all_passed'] else 'FAIL'}"
        )
        for err in result["errors"]:
            print(f"  ERROR: {err}", file=sys.stderr)
    return 0 if result["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
