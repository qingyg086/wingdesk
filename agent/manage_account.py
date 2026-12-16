"""Provision an existing passenger profile from a trusted terminal."""
import argparse
from getpass import getpass

from core.identity import provision


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("user_id")
    parser.add_argument("--disable", action="store_true")
    args = parser.parse_args()
    password = None
    if not args.disable:
        password = getpass("新密码（15 至 128 个字符）: ")
        if password != getpass("再次输入: "):
            parser.error("两次输入不一致")
    try:
        provision(args.user_id, password)
    except ValueError as exc:
        parser.error(str(exc))
    print("账户已更新，原会话均已撤销。")


if __name__ == "__main__":
    main()
