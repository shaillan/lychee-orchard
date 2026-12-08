"""手动清理当前租户的过期数据。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import tenancy  # noqa: E402
from backend.maintenance import cleanup  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant", default="default")
    args = parser.parse_args()
    token = tenancy.use_tenant(args.tenant)
    try:
        print(cleanup())
    finally:
        tenancy.reset_tenant(token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
