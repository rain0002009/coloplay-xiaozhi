#!/usr/bin/env python3
import datetime
import json
import sys

WEEKDAYS = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]


def main():
    raw = sys.stdin.read().strip()
    payload = json.loads(raw) if raw else {}
    args = payload.get("arguments") or {}
    include_seconds = args.get("include_seconds", True)

    now = datetime.datetime.now()
    fmt = "%Y年%m月%d日 %H:%M:%S" if include_seconds else "%Y年%m月%d日 %H:%M"
    print(f"当前电脑时间：{now.strftime(fmt)} {WEEKDAYS[now.weekday()]}")


if __name__ == "__main__":
    main()
