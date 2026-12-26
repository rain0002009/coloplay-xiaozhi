"""默认用户脚本：获取电脑当前本地日期、时间和星期（极简 Runner 写法）。"""

import datetime

WEEKDAYS = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]


def run(args):
    include_seconds = args.get("include_seconds", True)
    now = datetime.datetime.now()
    fmt = "%Y年%m月%d日 %H:%M:%S" if include_seconds else "%Y年%m月%d日 %H:%M"
    return f"当前电脑时间：{now.strftime(fmt)} {WEEKDAYS[now.weekday()]}"
