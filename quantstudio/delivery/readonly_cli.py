"""[SDD-SYNC: v1.3 SPEC-W3-DISPLAY-001] 单次只读诊断。"""
import argparse
import json
import sys

from .readonly_diagnosis import describe, diagnose


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "参数无效，请使用 --help 查看只读选项。\n")


def context_factory():
    """由受信宿主绑定。未装配时绝不尝试打开生产库。"""
    return None


def main(argv=None):
    parser = _Parser(prog="qs-sync-diagnose", allow_abbrev=False,
                                     description="只读检查任务水位、业务止点和证据")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    try:
        view = diagnose(context_factory())
        if args.format == "json":
            output = json.dumps(view, ensure_ascii=False, allow_nan=False)
        else:
            lines = [f"{view['state']} {view['reason'] or ''} {view['as_of'] or ''}"]
            lines.extend(describe(row) for row in view["items"])
            lines.append("读取与范围 " + json.dumps([view["reads"], view["scope"]], ensure_ascii=False))
            output = "\n".join(lines)
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        print(output)
        return 0 if view["state"] == "OK" else 3
    except Exception:
        print("诊断发生内部错误", file=sys.stderr)
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
