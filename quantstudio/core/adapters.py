"""P0 CLI/GUI/Web 适配接口与兼容层（不改变既有入口行为）。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping

from .artifact_manifest import ManifestStore
from .confirm import ConfirmError, ConfirmLevel, assert_production_writable, require_cli, require_gui, require_web
from .job_contract import JobResult, cli_exit, error_doc, gui_label, http_status
from .path_policy import PathPolicy, operator_policy, web_policy


@dataclass
class CliAdapter:
    policy: PathPolicy
    manifest_store: ManifestStore
    yes: bool = False
    is_tty: bool | None = None
    input_fn: Callable[[str], str] | None = None

    def confirm(self, level: ConfirmLevel, message: str,
                expected_typed: str | None = None) -> bool:
        return require_cli(level, message, yes=self.yes, is_tty=self.is_tty,
                           input_fn=self.input_fn, expected_typed=expected_typed)

    def error(self, code: str, message: str | None = None, *, detail=None) -> dict:
        return {"ok": False, "code": code, "exit_code": cli_exit(code),
                "message": message or gui_label(code), "detail": detail}

    def job_view(self, job: JobResult) -> dict:
        return {**job.to_dict(), "exit_code": job.cli_exit()}


@dataclass
class GuiAdapter:
    policy: PathPolicy
    manifest_store: ManifestStore
    ask: Callable[[str], bool]

    def confirm(self, level: ConfirmLevel, message: str) -> bool:
        return require_gui(level, message, self.ask)

    def error(self, code: str, message: str | None = None, *, detail=None) -> dict:
        return {"ok": False, "code": code, "label": gui_label(code),
                "message": message or gui_label(code), "detail": detail}

    def job_view(self, job: JobResult) -> dict:
        return {**job.to_dict(), "label": gui_label(job.error["code"]) if job.error else "完成"}


@dataclass
class WebAdapter:
    policy: PathPolicy
    manifest_store: ManifestStore
    production_readonly: bool = False

    def confirm(self, level: ConfirmLevel, headers: Mapping[str, str] | None,
                ack: Mapping[str, object] | None, *, required_ack: Iterable[str] = (),
                typed: str | None = None, expected_typed: str | None = None) -> None:
        assert_production_writable(self.production_readonly, write=level >= ConfirmLevel.L2)
        require_web(level, headers, ack, required_ack=required_ack,
                    typed=typed, expected_typed=expected_typed)

    def error(self, code: str, message: str | None = None, *, detail=None) -> dict:
        return {"error": error_doc(code, message, detail=detail),
                "http_status": http_status(code)}

    def job_view(self, job: JobResult) -> dict:
        return {**job.to_dict(), "http_status": job.http_status()}


def cli_adapter(lock_root: Path, *, policy: PathPolicy | None = None,
                manifest_path: Path | None = None, **kwargs) -> CliAdapter:
    manifest_path = manifest_path or (Path(lock_root) / "job-manifest.json")
    return CliAdapter(policy=policy or operator_policy(source_roots=(Path(lock_root),),
                                                       output_roots=(Path(lock_root),)),
                      manifest_store=ManifestStore(manifest_path), **kwargs)


def gui_adapter(lock_root: Path, ask: Callable[[str], bool], *,
                policy: PathPolicy | None = None,
                manifest_path: Path | None = None) -> GuiAdapter:
    manifest_path = manifest_path or (Path(lock_root) / "job-manifest.json")
    return GuiAdapter(policy=policy or operator_policy(source_roots=(Path(lock_root),),
                                                       output_roots=(Path(lock_root),)),
                      manifest_store=ManifestStore(manifest_path), ask=ask)


def web_adapter(lock_root: Path, *, production_readonly: bool = False,
                policy: PathPolicy | None = None,
                manifest_path: Path | None = None) -> WebAdapter:
    manifest_path = manifest_path or (Path(lock_root) / "job-manifest.json")
    return WebAdapter(policy=policy or web_policy(source_roots=(Path(lock_root),),
                                                  output_roots=(Path(lock_root),)),
                      manifest_store=ManifestStore(manifest_path),
                      production_readonly=production_readonly)
