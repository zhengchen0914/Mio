"""everything.py — voidtools Everything SDK 的 Python ctypes 封装。

前提条件
--------
1. Everything 搜索客户端必须已安装并正在运行（SDK 通过 IPC 向它查询，
   本身不做索引）。
2. SDK DLL 的位数必须与 Everything 客户端一致：
   64 位 Everything -> Everything64.dll，32 位 -> Everything32.dll。
   本模块按 Python 解释器位数自动选择，因此请用与 Everything
   位数一致的 Python 运行。

已验证环境：Everything 1.4.1.1024 (x64) + Python 3.12 (x64)。

基本用法
--------
    from everything import Everything, SORT_DATE_MODIFIED_DESCENDING

    ev = Everything()
    qr = ev.search("ext:pdf dm:today", max_results=50,
                   sort=SORT_DATE_MODIFIED_DESCENDING)
    print(qr.total_results, qr.elapsed_ms)
    for r in qr.results:
        print(r.full_path, r.size, r.date_modified)
"""
from __future__ import annotations

import ctypes as C
import struct
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# 常量（对应 include/Everything.h）
# ---------------------------------------------------------------------------

EVERYTHING_OK = 0
ERROR_MESSAGES = {
    0: "OK",
    1: "内存不足 (EVERYTHING_ERROR_MEMORY)",
    2: "Everything 客户端未运行或 IPC 失败 (EVERYTHING_ERROR_IPC)",
    3: "无法注册窗口类 (EVERYTHING_ERROR_REGISTERCLASSEX)",
    4: "无法创建监听窗口 (EVERYTHING_ERROR_CREATEWINDOW)",
    5: "无法创建监听线程 (EVERYTHING_ERROR_CREATETHREAD)",
    6: "无效索引 (EVERYTHING_ERROR_INVALIDINDEX)",
    7: "无效调用 (EVERYTHING_ERROR_INVALIDCALL)",
    8: "无效请求数据 (EVERYTHING_ERROR_INVALIDREQUEST)",
    9: "无效参数 (EVERYTHING_ERROR_INVALIDPARAMETER)",
}

# 排序方式
SORT_NAME_ASCENDING = 1
SORT_NAME_DESCENDING = 2
SORT_PATH_ASCENDING = 3
SORT_PATH_DESCENDING = 4
SORT_SIZE_ASCENDING = 5
SORT_SIZE_DESCENDING = 6
SORT_EXTENSION_ASCENDING = 7
SORT_EXTENSION_DESCENDING = 8
SORT_DATE_CREATED_ASCENDING = 11
SORT_DATE_CREATED_DESCENDING = 12
SORT_DATE_MODIFIED_ASCENDING = 13
SORT_DATE_MODIFIED_DESCENDING = 14
SORT_DATE_ACCESSED_ASCENDING = 23
SORT_DATE_ACCESSED_DESCENDING = 24

# 请求标志：查询前设置，决定能读回哪些字段
REQUEST_FILE_NAME = 0x00000001
REQUEST_PATH = 0x00000002
REQUEST_FULL_PATH_AND_FILE_NAME = 0x00000004
REQUEST_EXTENSION = 0x00000008
REQUEST_SIZE = 0x00000010
REQUEST_DATE_CREATED = 0x00000020
REQUEST_DATE_MODIFIED = 0x00000040
REQUEST_DATE_ACCESSED = 0x00000080
REQUEST_ATTRIBUTES = 0x00000100
REQUEST_RUN_COUNT = 0x00000400

DEFAULT_FLAGS = (
    REQUEST_FILE_NAME
    | REQUEST_PATH
    | REQUEST_FULL_PATH_AND_FILE_NAME
    | REQUEST_EXTENSION
    | REQUEST_SIZE
    | REQUEST_DATE_MODIFIED
    | REQUEST_ATTRIBUTES
)

MAX_ALL = 0xFFFFFFFF  # Everything_SetMax(MAX_ALL) 返回全部结果


class EverythingError(RuntimeError):
    """SDK 调用失败，code 对应 EVERYTHING_ERROR_*。"""

    def __init__(self, code: int):
        self.code = code
        super().__init__(f"Everything SDK 错误 {code}: {ERROR_MESSAGES.get(code, '未知错误')}")


class _FILETIME(C.Structure):
    _fields_ = [
        ("dwLowDateTime", C.c_uint32),
        ("dwHighDateTime", C.c_uint32),
    ]


def _filetime_to_datetime(ft: _FILETIME) -> datetime | None:
    """FILETIME（1601-01-01 起的 100ns 计数，UTC）-> 本地时间 datetime。"""
    value = (ft.dwHighDateTime << 32) | ft.dwLowDateTime
    if value in (0, 0xFFFFFFFFFFFFFFFF):
        return None
    dt = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=value // 10)
    return dt.astimezone()


def _default_dll_path() -> Path:
    bits = struct.calcsize("P") * 8
    name = "Everything64.dll" if bits == 64 else "Everything32.dll"
    return Path(__file__).resolve().parent / "vendor" / "everything-sdk" / "dll" / name


@dataclass
class Result:
    """单条搜索结果。未请求或未索引的字段为 None。"""

    index: int
    name: str
    path: str
    full_path: str
    is_folder: bool
    extension: str | None = None
    size: int | None = None
    date_modified: datetime | None = None
    attributes: int | None = None


@dataclass
class QueryResult:
    total_results: int          # 命中总数（不受 max_results 限制）
    results: list[Result] = field(default_factory=list)
    elapsed_ms: float = 0.0     # 查询耗时（含 IPC 往返）

    # 注意：设置 RequestFlags 时走 1.4.1 的 LIST2 协议，SDK 不提供
    # 全局的文件/文件夹分类计数（GetTotFileResults/GetTotFolderResults
    # 恒为 0），因此这里只统计本次返回页内的数量。
    @property
    def returned(self) -> int:
        return len(self.results)

    @property
    def returned_files(self) -> int:
        return sum(1 for r in self.results if not r.is_folder)

    @property
    def returned_folders(self) -> int:
        return sum(1 for r in self.results if r.is_folder)


class Everything:
    """Everything SDK 客户端封装（同步查询模式）。"""

    def __init__(self, dll_path: str | Path | None = None):
        path = Path(dll_path) if dll_path else _default_dll_path()
        if not path.is_file():
            raise FileNotFoundError(
                f"找不到 SDK DLL: {path}\n"
                "请确认已下载官方 Everything-SDK.zip 并解压到 vendor/everything-sdk/，"
                "且 DLL 位数与 Everything 客户端一致。"
            )
        # __stdcall 在 x64 上即默认约定；WinDLL 亦兼容 x86 的 stdcall
        self._dll = C.WinDLL(str(path))
        self._bind()

    # -- 内部：函数签名绑定 -------------------------------------------------

    def _bind(self) -> None:
        d = self._dll
        void, bool_, dword = None, C.c_int, C.c_uint32

        def sig(name, argtypes, restype):
            f = getattr(d, name)
            f.argtypes = argtypes
            f.restype = restype

        # 写搜索状态
        sig("Everything_SetSearchW", [C.c_wchar_p], void)
        sig("Everything_SetMatchPath", [bool_], void)
        sig("Everything_SetMatchCase", [bool_], void)
        sig("Everything_SetMatchWholeWord", [bool_], void)
        sig("Everything_SetRegex", [bool_], void)
        sig("Everything_SetMax", [dword], void)
        sig("Everything_SetOffset", [dword], void)
        sig("Everything_SetSort", [dword], void)
        sig("Everything_SetRequestFlags", [dword], void)
        # 执行查询 / 错误
        sig("Everything_QueryW", [bool_], bool_)
        sig("Everything_GetLastError", [], dword)
        # 结果统计
        for name in (
            "Everything_GetNumResults",
            "Everything_GetNumFileResults",
            "Everything_GetNumFolderResults",
            "Everything_GetTotResults",
            "Everything_GetTotFileResults",
            "Everything_GetTotFolderResults",
        ):
            sig(name, [], dword)
        # 单条结果
        sig("Everything_IsFolderResult", [dword], bool_)
        sig("Everything_IsFileResult", [dword], bool_)
        sig("Everything_GetResultFileNameW", [dword], C.c_wchar_p)
        sig("Everything_GetResultPathW", [dword], C.c_wchar_p)
        sig("Everything_GetResultFullPathNameW", [dword, C.c_wchar_p, dword], dword)
        sig("Everything_GetResultExtensionW", [dword], C.c_wchar_p)
        sig("Everything_GetResultSize", [dword, C.POINTER(C.c_int64)], bool_)
        sig("Everything_GetResultDateModified", [dword, C.POINTER(_FILETIME)], bool_)
        sig("Everything_GetResultDateCreated", [dword, C.POINTER(_FILETIME)], bool_)
        sig("Everything_GetResultAttributes", [dword], dword)
        # 客户端信息 / 管理
        for name in (
            "Everything_GetMajorVersion",
            "Everything_GetMinorVersion",
            "Everything_GetRevision",
            "Everything_GetBuildNumber",
            "Everything_GetTargetMachine",
        ):
            sig(name, [], dword)
        for name in (
            "Everything_IsDBLoaded",
            "Everything_IsAdmin",
            "Everything_RebuildDB",
            "Everything_SaveDB",
            "Everything_UpdateAllFolderIndexes",
        ):
            sig(name, [], bool_)
        # 清理
        sig("Everything_Reset", [], void)
        sig("Everything_CleanUp", [], void)

    def _check(self, ok: int) -> None:
        if not ok:
            raise EverythingError(self._dll.Everything_GetLastError())

    # -- 客户端信息 ----------------------------------------------------------

    def version(self) -> str:
        d = self._dll
        return (
            f"{d.Everything_GetMajorVersion()}.{d.Everything_GetMinorVersion()}"
            f".{d.Everything_GetRevision()}.{d.Everything_GetBuildNumber()}"
        )

    def is_db_loaded(self) -> bool:
        return bool(self._dll.Everything_IsDBLoaded())

    def is_admin(self) -> bool:
        return bool(self._dll.Everything_IsAdmin())

    def target_machine(self) -> int:
        """1=x86, 2=x64, 3=ARM（Everything 客户端的位数）。"""
        return self._dll.Everything_GetTargetMachine()

    # -- 管理操作（需要 Everything 以管理员运行时才有效） ---------------------

    def rebuild_db(self) -> bool:
        return bool(self._dll.Everything_RebuildDB())

    def save_db(self) -> bool:
        return bool(self._dll.Everything_SaveDB())

    def update_all_folder_indexes(self) -> bool:
        return bool(self._dll.Everything_UpdateAllFolderIndexes())

    # -- 核心：搜索 ----------------------------------------------------------

    def search(
        self,
        query: str,
        *,
        max_results: int = 100,
        offset: int = 0,
        match_path: bool = False,
        match_case: bool = False,
        whole_word: bool = False,
        regex: bool = False,
        sort: int = SORT_NAME_ASCENDING,
        flags: int = DEFAULT_FLAGS,
    ) -> QueryResult:
        """执行一次同步搜索。

        query        Everything 搜索语法，如 "ext:pdf;docx dm:today size:>1mb"
        max_results  本次返回条数上限；MAX_ALL(0xFFFFFFFF) 返回全部
        offset       结果偏移，配合 max_results 分页
        sort         SORT_* 常量（按大小/日期排序需 Everything 已索引该信息）
        flags        REQUEST_* 位或，决定读回哪些字段
        """
        d = self._dll
        d.Everything_Reset()
        d.Everything_SetSearchW(query)
        d.Everything_SetMatchPath(int(match_path))
        d.Everything_SetMatchCase(int(match_case))
        d.Everything_SetMatchWholeWord(int(whole_word))
        d.Everything_SetRegex(int(regex))
        d.Everything_SetMax(max_results)
        d.Everything_SetOffset(offset)
        d.Everything_SetSort(sort)
        d.Everything_SetRequestFlags(flags)

        t0 = time.perf_counter()
        self._check(d.Everything_QueryW(1))  # 1 = 等待结果
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        qr = QueryResult(
            total_results=d.Everything_GetTotResults(),
            elapsed_ms=elapsed_ms,
        )

        want_ext = bool(flags & REQUEST_EXTENSION)
        want_size = bool(flags & REQUEST_SIZE)
        want_mtime = bool(flags & REQUEST_DATE_MODIFIED)
        want_attr = bool(flags & REQUEST_ATTRIBUTES)
        buf = C.create_unicode_buffer(32768)
        size_out = C.c_int64()
        ft = _FILETIME()

        for i in range(d.Everything_GetNumResults()):
            d.Everything_GetResultFullPathNameW(i, buf, len(buf))
            r = Result(
                index=i,
                name=d.Everything_GetResultFileNameW(i) or "",
                path=d.Everything_GetResultPathW(i) or "",
                full_path=buf.value,
                is_folder=bool(d.Everything_IsFolderResult(i)),
            )
            if want_ext:
                r.extension = d.Everything_GetResultExtensionW(i) or None
            if want_size and d.Everything_GetResultSize(i, C.byref(size_out)):
                r.size = size_out.value
            if want_mtime and d.Everything_GetResultDateModified(i, C.byref(ft)):
                r.date_modified = _filetime_to_datetime(ft)
            if want_attr:
                r.attributes = d.Everything_GetResultAttributes(i)
            qr.results.append(r)

        return qr

    # -- 清理 ----------------------------------------------------------------

    def reset(self) -> None:
        """重置搜索状态并释放结果内存。"""
        self._dll.Everything_Reset()

    def cleanup(self) -> None:
        """释放 SDK 内部资源（进程退出前可调用）。"""
        self._dll.Everything_CleanUp()
