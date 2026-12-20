"""Compare the local QuantStudio skill with an installation, without running either.

Exit 0 for byte equality, 1 for differences and 2 for missing or unsafe inputs.
"""
import argparse
import hashlib
import json
from pathlib import Path
import stat
import sys


NAME = "quantstudio-strategy-compiler"
SOURCE = Path(__file__).resolve().parents[1] / "skills" / NAME
INSTALLED = Path.home() / ".agents" / "skills" / NAME
SUFFIXES = {".py", ".md", ".json", ".yaml", ".yml", ".j2"}


def regular_path(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("不跟随链接或重解析点")
    return info.st_mode


def inventory(root):
    """Only compare packaged sources, never caches, credentials or arbitrary extras."""
    files = {}
    if not stat.S_ISDIR(regular_path(root)):
        raise ValueError("技能根路径必须是目录")
    for path in root.iterdir():
        if path.name in {"__pycache__", ".git", ".pytest_cache", ".ruff_cache"}:
            continue
        mode = regular_path(path)
        if stat.S_ISDIR(mode):
            if path.name not in {"agents", "scripts", "references", "schemas", "templates"}:
                raise ValueError("发现未登记目录，需核实技能文件范围")
            for item in path.iterdir():
                if item.name == "__pycache__":
                    continue
                if not stat.S_ISREG(regular_path(item)):
                    raise ValueError("出现未登记的嵌套目录或特殊文件")
                files[item.relative_to(root).as_posix()] = item
        elif stat.S_ISREG(mode):
            files[path.name] = path
        else:
            raise ValueError("发现特殊文件")
    if "SKILL.md" not in files:
        raise ValueError("缺少 SKILL.md")
    for path in files.values():
        name = path.name.lower()
        if path.suffix.lower() not in SUFFIXES or name.startswith(".") or any(
            part in name for part in ("secret", "credential", "token", "password", "private_key", ".env")
        ):
            raise ValueError("发现不属于技能源文件范围的内容，未读取")
    return files


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compare(source, installed):
    left, right = inventory(source), inventory(installed)
    differences = []
    for name in sorted(left.keys() | right.keys()):
        if name not in left or name not in right:
            differences.append({"path": name, "status": "installed_only" if name in right else "source_only"})
            continue
        a, b = digest(left[name]), digest(right[name])
        if a != b:
            differences.append({"path": name, "status": "changed", "source_sha256": a, "installed_sha256": b})
    return {"source_files": len(left), "installed_files": len(right),
            "identical": len(left.keys() | right.keys()) - len(differences), "differences": differences}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installed", type=Path, default=INSTALLED)
    args = parser.parse_args()
    try:
        result = compare(SOURCE, args.installed)
    except (OSError, ValueError) as exc:
        print(str(exc) if isinstance(exc, ValueError) else "技能路径缺失或无法读取", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return int(bool(result["differences"]))


if __name__ == "__main__":
    raise SystemExit(main())
