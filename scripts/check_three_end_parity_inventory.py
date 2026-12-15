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
REQUIRED_W1_W5_GAP_IDS = ("W1_CONVERT_BEHAVIOR_EXEMPT", "W5_CONVERT_BEHAVIOR_EXEMPT")
REQUIRED_GAP_FIELDS = ("reason", "owner", "trigger_condition", "target_milestone")
REQUIRED_BEHAVIOR_DOMAINS = (
    "deploy_and_handoff",
    "manual_resolve",
    "delivery_verify",
    "shared_gates_and_inventory_guard",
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
    for gid in REQUIRED_W1_W5_GAP_IDS:
        g = gaps_by_id.get(gid)
        if not g:
            hygiene_errors.append(f"known_gaps missing {gid}")
            continue
        for fld in REQUIRED_GAP_FIELDS:
            if not str(g.get(fld, "")).strip():
                hygiene_errors.append(f"known_gaps[{gid}] missing non-empty {fld}")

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

    covered_in_inv = sum(
        len(set(discovered[cat]) & inv_sets[cat]) for cat in discovered
    )
    uncovered_count = sum(
        len(set(discovered[cat]) - inv_sets[cat]) for cat in discovered
    )
    if strict and (inv.get("schema_version") != "1.0" or not inv.get("meta", {}).get("spec_ref")):
        hygiene_errors.append("Strict metadata check failed")

    all_errors = diff_errors + registry_errors + gate_errors + hygiene_errors
    return {
        "source_mode": source_mode,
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
