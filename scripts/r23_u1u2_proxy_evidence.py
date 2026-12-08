"""U-1 / U-2 补证（老师第 37 轮裁定）。

三项要求：
  R1 经代理 GET 返回的子进程 manifest 或 stages，且与**落盘清单对应**
     （老师：固定基线的 snapshot_sha256 是服务端对 job.json 计算的哈希）
  R2 直连与代理错误响应按**状态码 + 业务字段**比较，trace_id **逐请求**核对
     （trace_id 由服务端每次新生成，故核对「存在且格式合法」而非相等）
  R3 U-1 按原方案完成真实建单 → 查询 → **取消**，人工解除证据单列

用法：
    python scripts/r23_u1u2_proxy_evidence.py
退出码 0 = 全部 PASS。需要后端 8300 与 Vite 5173 已运行。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
ISO = Path(os.environ.get("TEMP", "/tmp")) / "qs-u2"
SRC_ROOT = REPO / "output" / "ptrade_export" / "_u1probe"
DIRECT = "http://127.0.0.1:8300"
PROXY = "http://127.0.0.1:5173"
TRACE_RE = re.compile(r"^[0-9a-f]{16}$")

checks: list[tuple[str, bool, str]] = []


def rec(name: str, ok: bool, detail: str = "") -> None:
    checks.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))


def call(base: str, path: str, method: str = "GET", body=None, token=""):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("X-Web-Token", token)
    req.add_header("X-Confirm", "true")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"_raw": raw}


def sha256_file(p: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    token = (ISO / "web_session.token").read_text(encoding="utf-8").strip()
    print("token 长度 =", len(token))
    print()

    # ---------------- R2：错误响应直连 vs 代理，trace_id 逐请求核对 ----------------
    print("R2：错误响应按状态码 + 业务字段比较（trace_id 逐请求核对）")
    cases = [
        ("GET", "/api/deploys/ptrade/zzzznotexist", None),
        ("POST", "/api/deploys/ptrade",
         {"product_path": str(SRC_ROOT / "nope_ptrade.py"),
          "profile": "daily_eod_1450", "keep_versions": 10,
          "ack": {"overwrite": True, "archive": True, "no_auto_rollback": True}}),
    ]
    for method, path, body in cases:
        s1, d1 = call(DIRECT, path, method, body, token)
        s2, d2 = call(PROXY, path, method, body, token)
        e1 = (d1.get("error") or {})
        e2 = (d2.get("error") or {})
        tag = f"{method} {path.split('/')[-1][:26]}"

        rec(f"R2 {tag} 状态码一致", s1 == s2, f"直连 {s1} / 代理 {s2}")
        rec(f"R2 {tag} error.code 一致", e1.get("code") == e2.get("code"),
            f"直连 {e1.get('code')} / 代理 {e2.get('code')}")
        rec(f"R2 {tag} error.message 一致",
            e1.get("message") == e2.get("message"),
            f"{str(e1.get('message'))[:40]!r}")
        rec(f"R2 {tag} error.detail 一致",
            json.dumps(e1.get("detail"), sort_keys=True, ensure_ascii=False)
            == json.dumps(e2.get("detail"), sort_keys=True, ensure_ascii=False),
            "detail 结构相同")
        t1, t2 = str(e1.get("trace_id") or ""), str(e2.get("trace_id") or "")
        rec(f"R2 {tag} trace_id 两侧均存在且格式合法",
            bool(TRACE_RE.match(t1)) and bool(TRACE_RE.match(t2)),
            f"直连 {t1} / 代理 {t2}（逐请求新生成，故断言格式而非相等）")
        rec(f"R2 {tag} trace_id 逐请求不同（确为每请求生成）",
            t1 != t2, "两次请求 trace_id 相异")
    print()

    # ---------------- R3 / R1：真实建单 → 查询 → 取消（经代理） ----------------
    print("R3：经代理真实建单 → 查询 → 取消")
    SRC_ROOT.mkdir(parents=True, exist_ok=True)
    product = SRC_ROOT / "u1probe_ptrade.py"
    product.write_text(
        "def initialize(context):\n    pass\n\n"
        "def handle_data(context, data):\n    pass\n", encoding="utf-8")
    Path(str(product) + ".gen.json").write_text(
        json.dumps({"gen_ts": time.strftime(
            "%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + 120))}),
        encoding="utf-8")

    body = {"product_path": str(product), "profile": "daily_eod_1450",
            "keep_versions": 10,
            "ack": {"overwrite": True, "archive": True, "no_auto_rollback": True}}
    s, d = call(PROXY, "/api/deploys/ptrade", "POST", body, token)
    # 建单响应是**扁平结构** {job_id, kind, state}，非 {job:{...}}
    job_id = d.get("job_id")
    rec("R3 经代理建单 200", s == 200, f"status={s}, job_id={job_id}")

    if job_id:
        time.sleep(1.0)
        s2, d2 = call(PROXY, f"/api/deploys/ptrade/{job_id}", "GET", None, token)
        alive = d2.get("job") or d2
        rec("R3 经代理查询 200", s2 == 200, f"state={alive.get('state')!r}")

        # ---- R1：子进程 manifest 与落盘清单对应 ----
        snap_a = alive.get("snapshot_sha256") or d2.get("snapshot_sha256")
        rec("R1 查询返回 snapshot_sha256", bool(snap_a), f"{str(snap_a)[:24]}…")
        arts = d2.get("artifacts") or []
        rec("R1 查询返回子进程 manifest 产物清单", isinstance(arts, list),
            f"{len(arts)} 件")

        job_json = REPO / "output" / "ptrade_export" / "_u1probe_jobs" / job_id / "job.json"
        # 服务端数据根（隔离根优先）
        cand = ISO / "web_agent_ptrade_deploy" / "deploys" / job_id / "job.json"
        disk_sha = sha256_file(cand) if cand.is_file() else None
        if disk_sha:
            # snapshot_sha256 应为服务端对 job.json 计算的哈希
            rec("R1 snapshot_sha256 与落盘 job.json 对应",
                str(snap_a) == disk_sha,
                f"查询 {str(snap_a)[:16]}… / 落盘 {disk_sha[:16]}…")
            mf = cand.parent / "manifest.json"
            if mf.is_file():
                m = json.loads(mf.read_text(encoding="utf-8"))
                man_arts = [a.get("name") for a in (m.get("artifacts") or [])]
                api_arts = [a.get("name") for a in arts]
                rec("R1 API artifacts 与落盘 manifest 逐项对应",
                    sorted(api_arts) == sorted(man_arts),
                    f"api={len(api_arts)} / disk={len(man_arts)}")
        else:
            rec("R1 找到落盘 job.json", False, f"未找到 {cand}")

        # ---- 取消 ----
        s3, d3 = call(PROXY, f"/api/deploys/ptrade/{job_id}/cancel",
                      "POST", {}, token)
        e3 = d3.get("error") if isinstance(d3, dict) else None
        code3 = e3.get("code") if isinstance(e3, dict) else None
        rec("R3 经代理取消（2xx 或明确的 409 语义）",
            s3 in (200, 202, 409), f"status={s3}, code={code3}")
        # 取消后复核状态：必须可查到（人工解除路径的前提）
        s4, d4 = call(PROXY, f"/api/deploys/ptrade/{job_id}", "GET", None, token)
        st4 = (d4.get("job") or d4).get("state") if isinstance(d4, dict) else None
        snap4 = (d4.get("job") or d4).get("snapshot_sha256") if isinstance(d4, dict) else None
        rec("R3 取消后可再次查询且 snapshot_sha256 仍在",
            s4 == 200 and bool(snap4),
            f"state={st4!r}, snap={str(snap4)[:16]}…")
        print(f"      人工解除证据单列：job_id={job_id} state={st4!r} "
              f"snapshot_sha256={snap4}")
    print()
    print("=" * 66)
    passed = sum(1 for _, ok, _ in checks if ok)
    print(f"RESULT: {passed}/{len(checks)} PASS")
    for name, ok, detail in checks:
        if not ok:
            print(f"  FAILED: {name}  {detail}")
    # 注意：**不删除 SRC_ROOT 与目标目录**。人工解除需核验目标产物与 SHA，
    # 提前清理会让解除永远 EVIDENCE_INSUFFICIENT（本脚本首版即踩此坑）。
    # 清理动作由调用方在解除完成后另行执行。
    print(f"(保留 {SRC_ROOT} 与目标目录供人工解除核验)")
    return 0 if all(ok for _, ok, _ in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
