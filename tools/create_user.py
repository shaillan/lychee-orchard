"""创建租户用户。

    E:/python.exe tools/create_user.py --tenant default --username farmer --role farmer

不传 --password 时交互输入，避免密码进 shell history。
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.services import users as user_service  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant", default="default")
    parser.add_argument("--username", required=True)
    parser.add_argument("--role", default="farmer", choices=["farmer", "admin"])
    parser.add_argument("--display-name", default="")
    parser.add_argument("--password", default="")
    args = parser.parse_args()
    password = args.password or getpass.getpass("密码（至少 6 位）：")
    try:
        user = user_service.create_user(
            args.tenant, args.username, password,
            role=args.role, display_name=args.display_name,
        )
    except (ValueError, user_service.UserExistsError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"已创建：{args.tenant}/{user['username']}（{user['role']}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
