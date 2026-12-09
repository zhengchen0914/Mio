"""demo.py — Everything SDK 最小可运行示例（命令行搜索）。

用法示例：
    python demo.py "ext:pdf" --max 10
    python demo.py "ext:pdf;docx dm:today" --max 20 --sort date-modified-desc
    python demo.py "filetool" --match-path --max 10
    python demo.py "^report.*\\.xlsx$" --regex --max 10

前提：Everything 客户端正在运行，且位数与 Python 一致（本机均为 x64）。
"""
from __future__ import annotations

import argparse
import sys

from everything import (
    DEFAULT_FLAGS,
    REQUEST_FILE_NAME,
    REQUEST_FULL_PATH_AND_FILE_NAME,
    REQUEST_PATH,
    Everything,
    EverythingError,
    SORT_DATE_MODIFIED_DESCENDING,
    SORT_NAME_ASCENDING,
    SORT_PATH_ASCENDING,
    SORT_SIZE_ASCENDING,
    SORT_SIZE_DESCENDING,
)

SORT_CHOICES = {
    "name-asc": SORT_NAME_ASCENDING,
    "path-asc": SORT_PATH_ASCENDING,
    "size-asc": SORT_SIZE_ASCENDING,
    "size-desc": SORT_SIZE_DESCENDING,
    "date-modified-desc": SORT_DATE_MODIFIED_DESCENDING,
}


def human_size(n: int | None) -> str:
    if n is None:
        return "-"
    if n < 0:  # 文件夹等未知大小
        return "-"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{n}B"
        n /= 1024
    return f"{n}B"


def main() -> int:
    p = argparse.ArgumentParser(description="Everything SDK 最小搜索示例")
    p.add_argument("query", help='Everything 搜索语法，如 "ext:pdf dm:today"')
    p.add_argument("--max", type=int, default=20, help="返回条数上限（默认 20）")
    p.add_argument("--offset", type=int, default=0, help="结果偏移（分页用）")
    p.add_argument("--sort", choices=SORT_CHOICES, default="name-asc")
    p.add_argument("--match-path", action="store_true", help="匹配完整路径")
    p.add_argument("--match-case", action="store_true", help="区分大小写")
    p.add_argument("--whole-word", action="store_true", help="全词匹配")
    p.add_argument("--regex", action="store_true", help="正则表达式模式")
    p.add_argument("--no-meta", action="store_true", help="不读取大小/日期/属性（更快）")
    args = p.parse_args()

    try:
        ev = Everything()
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        return 1

    print(f"Everything 客户端版本: {ev.version()}  "
          f"(x{64 if ev.target_machine() == 2 else 86}, "
          f"DB已加载: {ev.is_db_loaded()}, 管理员: {ev.is_admin()})")

    flags = DEFAULT_FLAGS
    if args.no_meta:
        flags = REQUEST_FILE_NAME | REQUEST_PATH | REQUEST_FULL_PATH_AND_FILE_NAME

    try:
        qr = ev.search(
            args.query,
            max_results=args.max,
            offset=args.offset,
            match_path=args.match_path,
            match_case=args.match_case,
            whole_word=args.whole_word,
            regex=args.regex,
            sort=SORT_CHOICES[args.sort],
            flags=flags,
        )
    except EverythingError as e:
        print(f"查询失败: {e}", file=sys.stderr)
        if e.code == 2:
            print("请先启动 Everything 客户端（托盘图标常驻）。", file=sys.stderr)
        return 2

    print(f"命中 {qr.total_results} 条，本次返回 {qr.returned} 条"
          f"（文件 {qr.returned_files} / 文件夹 {qr.returned_folders}），"
          f"耗时 {qr.elapsed_ms:.1f} ms\n")

    if not qr.results:
        print("（无结果）")
        return 0

    print(f"{'类型':<4} {'大小':>9}  {'修改时间':<19} 完整路径")
    print("-" * 100)
    for r in qr.results:
        kind = "DIR" if r.is_folder else "FILE"
        mtime = r.date_modified.strftime("%Y-%m-%d %H:%M:%S") if r.date_modified else "-"
        print(f"{kind:<4} {human_size(r.size):>9}  {mtime:<19} {r.full_path}")

    ev.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
