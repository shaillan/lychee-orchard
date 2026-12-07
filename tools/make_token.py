"""生成演示/联调用 JWT。需要 .env 或环境变量里配置 JWT_SECRET。

    E:/python.exe tools/make_token.py --tenant farm-a --role farmer
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import config  # noqa: E402
from backend.auth import create_token  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant", default="default")
    parser.add_argument("--subject", default="demo")
    parser.add_argument("--role", default="farmer", choices=["farmer", "admin"])
    parser.add_argument("--expires", type=int, default=None, help="有效期（分钟）")
    args = parser.parse_args()
    if not config.JWT_SECRET:
        print("未配置 JWT_SECRET，请先在 .env 或环境变量中设置", file=sys.stderr)
        return 1
    print(create_token(
        args.tenant, subject=args.subject, role=args.role,
        expires_minutes=args.expires,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
