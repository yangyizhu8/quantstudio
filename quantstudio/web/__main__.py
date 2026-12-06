"""Web 启动入口（唯一受控入口）。

模式必须显式指定：
- ``--mode fixture``：隔离根必须为系统临时目录专用子目录（批次 0 Rev.4 语义不变）；
- ``--mode production-readonly --ack-production-readonly``：独立生产只读入口，
  禁止 fixture 隔离根、禁止 token 轮换/取值，路径来自 mcp_only/data_config.json。

缺任一显式参数 → 退出码 2（不启动服务）。
"""
from __future__ import annotations

import argparse
import logging
import sys

from .core.config import (ProductionReadOnlySettings, Settings, parse_host)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="quantstudio-web")
    parser.add_argument("--mode", required=True,
                        choices=["fixture", "production-readonly"])
    parser.add_argument("--ack-production-readonly", action="store_true")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8300)
    parser.add_argument("--print-token", action="store_true",
                        help="打印本机 token（仅 fixture 模式；输出一次）")
    parser.add_argument("--rotate-token", action="store_true",
                        help="离线轮换 token（须停服务、重启生效；仅 fixture 模式）")
    parser.add_argument("--token-file", default=None,
                        help="生产模式必填：token 文件（必须在生产数据根之外）")
    parser.add_argument("--jobs-dir", default=None,
                        help="生产模式必填：jobs 目录（必须在生产数据根之外）")
    parser.add_argument("--data-config", default=None,
                        help="生产模式可选：data_config.json 副本（默认 mcp_only 正式配置）")
    return parser


def build_settings(argv: list[str] | None = None):
    args = build_parser().parse_args(argv)

    if args.mode == "fixture":
        if args.ack_production_readonly:
            raise ValueError("fixture 模式不接受 --ack-production-readonly")
        host = parse_host(args.host)
        settings = Settings.from_env(host=host, port=args.port)
        settings.assert_isolation()
        return args, settings

    if not args.ack_production_readonly:
        raise ValueError("生产只读模式必须显式给出 --ack-production-readonly")
    if args.print_token or args.rotate_token:
        raise ValueError("生产只读模式禁止 --print-token / --rotate-token")
    settings = ProductionReadOnlySettings.from_cli(
        token_file=args.token_file, jobs_dir=args.jobs_dir,
        host=args.host, port=args.port, data_config=args.data_config)
    settings.assert_isolation()
    return args, settings


def main(argv: list[str] | None = None) -> int:
    try:
        args, settings = build_settings(argv)
    except SystemExit as exc:  # argparse：缺参数/非法值
        return int(exc.code or 2)
    except Exception as exc:  # noqa: BLE001 - 启动前置失败：拒绝启动
        print(f"[quantstudio.web] 启动前检查失败：{exc}", file=sys.stderr)
        return 2

    if args.print_token or args.rotate_token:
        from .core.trust import TokenStore

        store = TokenStore(settings.token_path)
        token = store.rotate() if args.rotate_token else store.token
        print(token)
        if args.rotate_token:
            print("[quantstudio.web] 已完成离线轮换；须重启 Web 服务，新 token 方才生效",
                  file=sys.stderr)
        return 0

    import uvicorn

    from .app import create_app

    logging.basicConfig(level=logging.INFO,
                        format="%(levelname)s %(name)s %(message)s")
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port,
                access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
