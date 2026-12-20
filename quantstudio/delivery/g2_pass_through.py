# -*- coding: utf-8 -*-
"""RFP-M2-007 (M2-S6): 卡 01 G2 消费层只读适配与双字段透传契约模块。

严格遵循 /decisions/239 与用户选 A 裁定：
- 零修改、零重定义 quantstudio/delivery/stats.py 核心枚举与 diagnose_sync 行为；
- 纯只读、零 I/O 副作用、零可变输入修改、重复调用结果确定；
- 显式接收权威 cloud_applicable 规则（严禁由源比较/原因码/健康态反推），缺失或冲突一律 Fail-Closed 为 UNKNOWN。
"""
from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from typing import Any

CONTRACT_VERSION = "m2-s6-g2-pass-through.v1"

VALID_RAW_CLOUD_COMPARISONS = frozenset({"UNKNOWN", "EQUAL", "NEWER", "OLDER"})
VALID_APPLICABILITY_STATUSES = frozenset({"APPLICABLE", "NOT_APPLICABLE", "UNKNOWN"})
VALID_DISPLAY_CLOUD_COMPARISONS = frozenset(
    {"EQUAL", "NEWER", "OLDER", "UNKNOWN", "NOT_APPLICABLE", "CONFLICT"}
)
VALID_VERSION_CONSISTENCIES = frozenset({"UNIFORM", "PARTIAL", "MIXED", "UNSPECIFIED"})

_TRUTH_TABLE_APPLICABLE: dict[str, tuple[str, str, str | None, str | None]] = {
    "EQUAL": ("EQUAL", "云端与本地一致", None, None),
    "NEWER": ("NEWER", "云端存在更新数据", None, None),
    "OLDER": ("OLDER", "云端落后于本地上界", None, None),
    "UNKNOWN": (
        "UNKNOWN",
        "云端比较未知",
        "CLOUD_COMPARISON_UNKNOWN_WHILE_APPLICABLE",
        '规则声明适用云端比较，但本次未能取得可证云端比较结论（raw_cloud_comparison="UNKNOWN"），请按未知态待核。',
    ),
}


def _validate_version_arg(version: str | None) -> str | None:
    if version is None:
        return None
    if not isinstance(version, str) or not version.strip():
        raise ValueError("rule_snapshot_version must be a non-empty string or None")
    return version.strip()


def _extract_entry_versions(
    mapping: Mapping[str, Any],
) -> tuple[list[str], bool, bool]:
    """从规则映射中提取可选版本，返回 (versions, invalid_type, internal_conflict)。"""
    raw_candidates: list[str] = []
    for k in ("rule_snapshot_version", "version"):
        if k in mapping and mapping[k] is not None:
            v = mapping[k]
            if not isinstance(v, str) or not v.strip():
                return [], True, False
            raw_candidates.append(v.strip())
    uniq = sorted(set(raw_candidates))
    if len(uniq) > 1:
        return uniq, False, True
    return uniq, False, False


def _eval_policy_source(
    policy: Mapping[str, Any] | None,
    table: str,
) -> tuple[str, bool | None, list[str], bool, bool, list[str]]:
    """评估 policy 载体，返回 (state, value, versions, invalid_ver, ver_conflict, notes)。"""
    if policy is None:
        return "ABSENT", None, [], False, False, []
    if not isinstance(policy, Mapping):
        return "INVALID", None, [], False, False, ["INVALID_POLICY_TYPE"]

    top_vers, top_inv_ver, top_ver_conf = _extract_entry_versions(policy)
    if "tables" not in policy or policy["tables"] is None:
        return "MISSING", None, top_vers, top_inv_ver, top_ver_conf, ["POLICY_RULE_MISSING"]

    tables = policy["tables"]
    if not isinstance(tables, Mapping):
        return "INVALID", None, top_vers, top_inv_ver, top_ver_conf, ["INVALID_POLICY_TABLES"]

    if table not in tables:
        return "MISSING", None, top_vers, top_inv_ver, top_ver_conf, ["POLICY_RULE_MISSING"]

    entry = tables[table]
    if not isinstance(entry, Mapping):
        return "INVALID", None, top_vers, top_inv_ver, top_ver_conf, ["INVALID_POLICY_RULE_ENTRY"]

    ent_vers, ent_inv_ver, ent_ver_conf = _extract_entry_versions(entry)
    all_vers = sorted(set(top_vers) | set(ent_vers))
    inv_ver = top_inv_ver or ent_inv_ver
    ver_conf = top_ver_conf or ent_ver_conf or (len(all_vers) > 1)
    if inv_ver or ver_conf:
        notes = []
        if inv_ver:
            notes.append("INVALID_RULE_VERSION")
        if ver_conf:
            notes.append("RULE_VERSION_CONFLICT")
        return "INVALID", None, all_vers, inv_ver, ver_conf, notes

    if "cloud_applicable" not in entry:
        return "INCOMPLETE", None, all_vers, False, False, ["POLICY_APPLICABILITY_KEY_MISSING"]

    val = entry["cloud_applicable"]
    if type(val) is not bool:
        return "INVALID", None, all_vers, False, False, ["INVALID_APPLICABILITY_TYPE"]

    return "VALID", val, all_vers, False, False, []


def _parse_single_rule_entry(
    raw_entry: Any,
    missing_key_note: str,
) -> tuple[str, bool | None, list[str], bool, bool, list[str]]:
    if type(raw_entry) is bool:
        return "VALID", raw_entry, [], False, False, []
    if isinstance(raw_entry, Mapping):
        vers, inv_ver, ver_conf = _extract_entry_versions(raw_entry)
        if inv_ver or ver_conf:
            notes = []
            if inv_ver:
                notes.append("INVALID_RULE_VERSION")
            if ver_conf:
                notes.append("RULE_VERSION_CONFLICT")
            return "INVALID", None, vers, inv_ver, ver_conf, notes
        if "cloud_applicable" not in raw_entry:
            return "INCOMPLETE", None, vers, False, False, [missing_key_note]
        val = raw_entry["cloud_applicable"]
        if type(val) is not bool:
            return "INVALID", None, vers, False, False, ["INVALID_APPLICABILITY_TYPE"]
        return "VALID", val, vers, False, False, []
    return "INVALID", None, [], False, False, ["INVALID_APPLICABILITY_TYPE"]


def _eval_applicability_rules_source(
    rules: Mapping[Any, Any] | None,
    norm_key: tuple[Any, ...],
    table: str,
) -> tuple[str, bool | None, list[str], bool, bool, list[str]]:
    """评估 applicability_rules 载体（支持 7 元组键与表名键及自冲突检测）。"""
    if rules is None:
        return "ABSENT", None, [], False, False, []
    if not isinstance(rules, Mapping):
        return "INVALID", None, [], False, False, ["INVALID_APPLICABILITY_RULES_TYPE"]

    has_key = norm_key in rules
    has_table = table in rules
    if not has_key and not has_table:
        return "MISSING", None, [], False, False, ["APPLICABILITY_RULES_MISSING"]

    candidates: list[tuple[str, bool | None, list[str], bool, bool, list[str]]] = []
    if has_key:
        candidates.append(
            _parse_single_rule_entry(rules[norm_key], "APPLICABILITY_RULES_KEY_MISSING")
        )
    if has_table:
        candidates.append(
            _parse_single_rule_entry(rules[table], "APPLICABILITY_RULES_KEY_MISSING")
        )

    if len(candidates) == 1:
        return candidates[0]

    c1, c2 = candidates
    all_vers = sorted(set(c1[2]) | set(c2[2]))
    inv_ver = c1[3] or c2[3]
    ver_conf = c1[4] or c2[4] or (len(all_vers) > 1)
    notes: list[str] = []
    for n in c1[5] + c2[5]:
        if n not in notes:
            notes.append(n)
    if inv_ver and "INVALID_RULE_VERSION" not in notes:
        notes.append("INVALID_RULE_VERSION")
    if ver_conf and "RULE_VERSION_CONFLICT" not in notes:
        notes.append("RULE_VERSION_CONFLICT")

    if c1[0] == "INVALID" or c2[0] == "INVALID" or inv_ver or ver_conf:
        return "INVALID", None, all_vers, inv_ver, ver_conf, notes
    if c1[0] == "VALID" and c2[0] == "VALID":
        if c1[1] != c2[1]:
            if "RULE_CONFLICT" not in notes:
                notes.append("RULE_CONFLICT")
            return "INVALID", None, all_vers, inv_ver, ver_conf, notes
        return "VALID", c1[1], all_vers, False, False, notes
    return "INCOMPLETE", None, all_vers, False, False, notes


def _dedupe_preserve(items: Sequence[str]) -> list[str]:
    out: list[str] = []
    for it in items:
        if it not in out:
            out.append(it)
    return out


def _resolve_applicability(
    norm_key: tuple[Any, ...] | Any,
    key_valid: bool,
    table: str | None,
    policy: Mapping[str, Any] | None,
    applicability_rules: Mapping[Any, Any] | None,
    v_arg: str | None,
) -> tuple[bool | None, str, str, str | None, list[str]]:
    """综合双源与跨源版本解析适用性，返回 (applicable, status, rule_source, snap_ver, notes)。"""
    if not key_valid or table is None or not isinstance(norm_key, tuple):
        return None, "UNKNOWN", "unresolved", v_arg, ["INVALID_ITEM_KEY"]

    p_state, p_val, p_vers, p_inv_ver, p_ver_conf, p_notes = _eval_policy_source(policy, table)
    r_state, r_val, r_vers, r_inv_ver, r_ver_conf, r_notes = _eval_applicability_rules_source(
        applicability_rules, norm_key, table
    )

    all_vers = set(p_vers) | set(r_vers)
    if v_arg is not None:
        all_vers.add(v_arg)
    cross_ver_conflict = p_ver_conf or r_ver_conf or (len(all_vers) > 1)
    any_inv_ver = p_inv_ver or r_inv_ver
    resolved_ver: str | None = next(iter(all_vers)) if (len(all_vers) == 1 and not any_inv_ver and not cross_ver_conflict) else None

    if p_state == "INVALID" or r_state == "INVALID" or any_inv_ver or cross_ver_conflict:
        notes = _dedupe_preserve(p_notes + r_notes)
        if any_inv_ver and "INVALID_RULE_VERSION" not in notes:
            notes.append("INVALID_RULE_VERSION")
        if cross_ver_conflict and "RULE_VERSION_CONFLICT" not in notes:
            notes.append("RULE_VERSION_CONFLICT")
        if any(n in ("RULE_CONFLICT", "RULE_VERSION_CONFLICT") for n in notes):
            rs = "conflict"
        else:
            rs = "invalid"
        return None, "UNKNOWN", rs, None if cross_ver_conflict or any_inv_ver else resolved_ver, notes

    if p_state == "ABSENT" and r_state == "ABSENT":
        return None, "UNKNOWN", "missing", resolved_ver, ["RULE_SOURCE_MISSING"]

    if p_state == "VALID" and r_state == "VALID":
        if p_val != r_val:
            return None, "UNKNOWN", "conflict", resolved_ver, ["RULE_CONFLICT"]
        status = "APPLICABLE" if p_val else "NOT_APPLICABLE"
        return p_val, status, "policy+applicability_rules", resolved_ver, []

    if p_state == "VALID":
        status = "APPLICABLE" if p_val else "NOT_APPLICABLE"
        notes = _dedupe_preserve(r_notes) if r_state != "ABSENT" else []
        return p_val, status, "policy", resolved_ver, notes

    if r_state == "VALID":
        status = "APPLICABLE" if r_val else "NOT_APPLICABLE"
        notes = _dedupe_preserve(p_notes) if p_state != "ABSENT" else []
        return r_val, status, "applicability_rules", resolved_ver, notes

    # 双源均未产出 VALID(bool)（缺失或缺少 cloud_applicable 键）
    notes = _dedupe_preserve(p_notes + r_notes)
    if p_state == "INCOMPLETE" or r_state == "INCOMPLETE":
        if "APPLICABILITY_KEY_MISSING" not in notes:
            notes.append("APPLICABILITY_KEY_MISSING")
        return None, "UNKNOWN", "incomplete", resolved_ver, notes

    if "RULE_MISSING" not in notes:
        notes.append("RULE_MISSING")
    return None, "UNKNOWN", "missing", resolved_ver, notes


def _derive_display(
    applicable: bool | None,
    raw_cloud_comparison: Any,
    notes: list[str],
) -> tuple[str, str, str | None, str | None]:
    raw_valid = isinstance(raw_cloud_comparison, str) and raw_cloud_comparison in VALID_RAW_CLOUD_COMPARISONS
    if not raw_valid and "RAW_CLOUD_COMPARISON_INVALID" not in notes:
        notes.append("RAW_CLOUD_COMPARISON_INVALID")

    if applicable is False:
        if raw_cloud_comparison == "UNKNOWN":
            return (
                "NOT_APPLICABLE",
                "不适用云端比较",
                "G2_NOT_APPLICABLE_RAW_UNKNOWN",
                '本表规则声明不适用云端比较（cloud_applicable=False）；源 diagnose_sync 返回 raw_cloud_comparison="UNKNOWN" 已原样保留，不视为云端缺失或异常。',
            )
        if raw_valid:
            return (
                "CONFLICT",
                "规则不适用但存在云端比较值（待核）",
                "G2_NOT_APPLICABLE_RAW_COMPARED_CONFLICT",
                "规则声明不适用云端比较，但源 raw_cloud_comparison 为已比较状态；已保留原值，请核对配置或事实来源。",
            )
        return (
            "NOT_APPLICABLE",
            "不适用云端比较（源字段异常）",
            "G2_NOT_APPLICABLE_RAW_INVALID",
            "规则声明不适用云端比较，但源 raw_cloud_comparison 缺失或不在合法枚举内；已原样保留。",
        )

    if applicable is True:
        if raw_valid:
            return _TRUTH_TABLE_APPLICABLE[raw_cloud_comparison]
        return (
            "UNKNOWN",
            "云端比较未知（源字段异常）",
            "CLOUD_COMPARISON_INVALID_RAW",
            "规则声明适用云端比较，但源 raw_cloud_comparison 缺失或不在合法枚举内；已原样保留并按未知态处理。",
        )

    return (
        "UNKNOWN",
        "云端适用性未知（待核规则）",
        "APPLICABILITY_RULE_UNRESOLVED",
        "权威 cloud_applicable 规则缺失、未显式声明或存在冲突，禁止反推适用性；已原样保留 raw_cloud_comparison 并按未知态待核。",
    )


def project_cloud_comparison_item(
    item: Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    applicability_rules: Mapping[Any, Any] | None = None,
    rule_snapshot_version: str | None = None,
) -> dict[str, Any]:
    """对单条 diagnose_sync item 执行只读 G2 双字段透传投影（纯函数、无副作用）。"""
    if not isinstance(item, Mapping):
        raise TypeError("item must be a Mapping")
    v_arg = _validate_version_arg(rule_snapshot_version)

    raw_key = item.get("key")
    key_valid = False
    table: str | None = None
    if isinstance(raw_key, (tuple, list)) and len(raw_key) == 7:
        norm_key: Any = tuple(copy.deepcopy(x) for x in raw_key)
        cand_table = norm_key[2]
        if isinstance(cand_table, str) and cand_table.strip() != "":
            key_valid = True
            table = cand_table
    else:
        norm_key = copy.deepcopy(raw_key)

    applicable, status, rule_source, snap_ver, notes = _resolve_applicability(
        norm_key=norm_key,
        key_valid=key_valid,
        table=table,
        policy=policy,
        applicability_rules=applicability_rules,
        v_arg=v_arg,
    )

    raw_cloud = copy.deepcopy(item.get("cloud_comparison"))
    display_cmp, display_zh, fn_code, fn_zh = _derive_display(applicable, raw_cloud, notes)

    return {
        "contract_version": CONTRACT_VERSION,
        "task": copy.deepcopy(item.get("task")),
        "key": norm_key,
        "raw_cloud_comparison": raw_cloud,
        "cloud_applicable": applicable,
        "cloud_applicability_status": status,
        "display_cloud_comparison": display_cmp,
        "display_label_zh": display_zh,
        "footnote_code": fn_code,
        "footnote_zh": fn_zh,
        "rule_source": rule_source,
        "rule_snapshot_version": snap_ver,
        "diagnostic_notes": tuple(_dedupe_preserve(notes)),
    }


def project_diagnose_sync_result(
    diagnosis: Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    applicability_rules: Mapping[Any, Any] | None = None,
    rule_snapshot_version: str | None = None,
) -> dict[str, Any]:
    """对 diagnose_sync 完整返回字典执行批量只读投影，在 items[*]['cloud_g2'] 挂载投影结果。"""
    if not isinstance(diagnosis, Mapping):
        raise TypeError("diagnosis must be a Mapping")
    if "items" not in diagnosis:
        raise ValueError("diagnosis must contain an 'items' key")
    items = diagnosis["items"]
    if isinstance(items, (str, bytes, bytearray, Mapping)) or not isinstance(items, Sequence):
        raise TypeError("diagnosis['items'] must be a non-string Sequence of Mappings")
    for idx, it in enumerate(items):
        if not isinstance(it, Mapping):
            raise TypeError(f"diagnosis['items'][{idx}] must be a Mapping")

    v_arg = _validate_version_arg(rule_snapshot_version)

    out: dict[str, Any] = {}
    for k, v in diagnosis.items():
        if k == "items":
            continue
        out[k] = copy.deepcopy(v)

    by_app = {"APPLICABLE": 0, "NOT_APPLICABLE": 0, "UNKNOWN": 0}
    by_disp = {
        "EQUAL": 0,
        "NEWER": 0,
        "OLDER": 0,
        "UNKNOWN": 0,
        "NOT_APPLICABLE": 0,
        "CONFLICT": 0,
    }
    resolved_versions: set[str] = set()
    has_none_version = False

    out_items: list[dict[str, Any]] = []
    for it in items:
        item_copy = dict(copy.deepcopy(it))
        proj = project_cloud_comparison_item(
            it,
            policy=policy,
            applicability_rules=applicability_rules,
            rule_snapshot_version=v_arg,
        )
        item_copy["cloud_g2"] = proj
        out_items.append(item_copy)

        by_app[proj["cloud_applicability_status"]] += 1
        by_disp[proj["display_cloud_comparison"]] += 1
        ver = proj["rule_snapshot_version"]
        if ver is None:
            has_none_version = True
        else:
            resolved_versions.add(ver)

    sorted_versions = sorted(resolved_versions)
    if len(out_items) == 0:
        if v_arg is not None:
            ver_consistency = "UNIFORM"
            top_ver: str | None = v_arg
            sorted_versions = [v_arg]
        else:
            ver_consistency = "UNSPECIFIED"
            top_ver = None
    elif len(sorted_versions) == 0:
        ver_consistency = "UNSPECIFIED"
        top_ver = None
    elif len(sorted_versions) == 1 and not has_none_version:
        ver_consistency = "UNIFORM"
        top_ver = sorted_versions[0]
    elif len(sorted_versions) == 1 and has_none_version:
        ver_consistency = "PARTIAL"
        top_ver = None
    else:
        ver_consistency = "MIXED"
        top_ver = None

    out["items"] = out_items
    out["cloud_g2_summary"] = {
        "contract_version": CONTRACT_VERSION,
        "total_items": len(out_items),
        "by_applicability": by_app,
        "by_display": by_disp,
        "rule_snapshot_version": top_ver,
        "rule_snapshot_versions": sorted_versions,
        "version_consistency": ver_consistency,
    }
    return out
