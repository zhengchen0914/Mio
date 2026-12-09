"""test_gui.py — 离屏冒烟测试：不弹窗验证 GUI 搜索/排序/分页链路。

运行：python test_gui.py
"""
import os
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import app as appmod  # noqa: E402


def wait_until(cond, timeout_ms=20000):
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(50)
    timer.timeout.connect(lambda: loop.quit() if cond() else None)
    timer.start()
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()
    timer.stop()
    return cond()


def main() -> int:
    a = QApplication([])
    w = appmod.MainWindow()
    w.show()

    # 1) 基本搜索
    w.search_edit.setText("ext:dll path:E:\\filetool")
    ok = wait_until(lambda: w.model.rowCount() > 0 or w.banner.isVisible())
    if w.banner.isVisible():
        print("FAIL banner:", w.banner_label.text())
        return 1
    assert ok and w.model.rowCount() == 4, w.model.rowCount()
    print(f"PASS 基本搜索: 4 行, 命中 {w._total}, 客户端 {w.client_label.text()}")

    # 2) 点击表头按大小降序（SDK 侧排序）
    w._on_header_clicked(1)
    w._on_header_clicked(1)
    ok = wait_until(
        lambda: w.model.rowCount() == 4
        and w.model.result_at(0) is not None
        and w.model.result_at(0).name == "Everything64.dll"
    )
    assert ok, [w.model.result_at(i).name for i in range(w.model.rowCount())]
    print("PASS 表头排序: 大小降序，Everything64.dll 居首")

    # 3) 宽查询 + 加载更多（分页追加）
    w.search_edit.setText("ext:dll")
    ok = wait_until(lambda: w._total > 100 and w.model.rowCount() > 0)
    assert ok, (w._total, w.model.rowCount())
    first_page = w.model.rowCount()
    total = w._total
    assert first_page == appmod.PAGE_SIZE, first_page
    w.do_search(append=True)
    ok = wait_until(lambda: w.model.rowCount() > first_page)
    assert ok, w.model.rowCount()
    print(f"PASS 分页追加: {first_page} -> {w.model.rowCount()} 行（总命中 {total:,}）")

    # 4) 清空查询应清空结果
    w.search_edit.setText("")
    ok = wait_until(lambda: w.model.rowCount() == 0)
    assert ok
    print("PASS 清空查询")

    # 5) 盘符快捷栏：默认全选
    assert w.drive_checks, "未枚举到任何盘符"
    assert all(cb.isChecked() for cb in w.drive_checks.values())
    print(f"PASS 盘符栏默认全选: {', '.join(w.drive_checks)}")

    # 6) 只勾 E 盘 → 结果必须全部在 E 盘
    for letter, cb in w.drive_checks.items():
        cb.setChecked(letter == "E")
    w.search_edit.setText("everything-sdk")
    ok = wait_until(
        lambda: w.model.rowCount() > 0
        and all(
            w.model.result_at(i).full_path.startswith("E:\\")
            and "everything-sdk" in w.model.result_at(i).full_path.lower()
            for i in range(w.model.rowCount())
        )
    )
    assert ok, [w.model.result_at(i).full_path for i in range(w.model.rowCount())]
    print(f"PASS 盘符过滤: 仅 E 盘, {w.model.rowCount()} 行全部位于 E:\\")

    # 7) 全部取消勾选 → 清空并提示
    for cb in w.drive_checks.values():
        cb.setChecked(False)
    ok = wait_until(lambda: w.model.rowCount() == 0 and "盘符" in w.statusBar().currentMessage())
    assert ok, w.statusBar().currentMessage()
    print("PASS 零盘符提示")

    # 8) 「全选」恢复所有盘
    w.btn_all_drives.click()
    assert all(cb.isChecked() for cb in w.drive_checks.values())
    ok = wait_until(lambda: w.model.rowCount() > 0)
    assert ok
    print("PASS 全选恢复搜索")

    # 9) 正则模式下盘符栏/类型栏/结果内搜索禁用
    w.cb_regex.setChecked(True)
    assert all(not cb.isEnabled() for cb in w.drive_checks.values())
    assert not w.type_combo.isEnabled() and not w.ext_edit.isEnabled()
    assert not w.refine_edit.isEnabled()
    w.cb_regex.setChecked(False)
    assert all(cb.isEnabled() for cb in w.drive_checks.values())
    assert w.type_combo.isEnabled() and w.ext_edit.isEnabled()
    assert w.refine_edit.isEnabled()
    print("PASS 正则模式禁用盘符栏/类型栏/结果内搜索")

    # 10) 大类泛选：视频 → 结果全部是视频后缀的文件
    w.search_edit.setText("")
    w.type_combo.setCurrentText("视频")
    video_exts = set(appmod.TYPE_CATEGORIES["视频"].split(";"))
    ok = wait_until(
        lambda: w.model.rowCount() > 0
        and all(
            (r := w.model.result_at(i)) is not None
            and not r.is_folder
            and (r.extension or "").lower() in video_exts
            for i in range(w.model.rowCount())
        )
    )
    assert ok, [(w.model.result_at(i).name, w.model.result_at(i).extension) for i in range(min(5, w.model.rowCount()))]
    print(f"PASS 大类过滤(视频): {w.model.rowCount()} 行, 命中 {w._total:,}")

    # 11) 精确后缀优先：填 dll → 大类禁用，结果全部 .dll
    w.ext_edit.setText(".PDF, docx")   # 顺带验证带点/大小写/空格解析
    assert w._parse_extensions(w.ext_edit.text()) == ["pdf", "docx"]
    assert not w.type_combo.isEnabled()
    w.type_combo.setCurrentText("全部类型") if w.type_combo.isEnabled() else None
    w.search_edit.setText("everything")
    w.ext_edit.setText("dll")
    ok = wait_until(
        lambda: w.model.rowCount() > 0
        and all((w.model.result_at(i).extension or "").lower() == "dll" for i in range(w.model.rowCount()))
    )
    assert ok, [w.model.result_at(i).name for i in range(w.model.rowCount())]
    print(f"PASS 精确后缀(dll): {w.model.rowCount()} 行全部为 .dll, 大类下拉已禁用")

    # 12) 清空后缀 → 大类恢复可用
    w.ext_edit.setText("")
    assert w.type_combo.isEnabled()
    print("PASS 清空后缀恢复大类")

    # 13) 在结果中搜索：ext:dll（9.7万）+ everything → 大幅缩小
    w.type_combo.setCurrentText("全部类型")
    w.search_edit.setText("ext:dll")
    ok = wait_until(lambda: w._total > 90000 and w.model.rowCount() > 0)
    assert ok, w._total
    base_total = w._total
    w.refine_edit.setText("everything")
    ok = wait_until(
        lambda: 0 < w._total < base_total
        and w.model.rowCount() > 0
        and all(
            "everything" in w.model.result_at(i).name.lower()
            for i in range(w.model.rowCount())
        )
    )
    assert ok, (w._total, [w.model.result_at(i).name for i in range(min(5, w.model.rowCount()))])
    print(f"PASS 在结果中搜索: {base_total:,} -> {w._total} 条")

    # 14) 清空二次过滤 → 恢复基础命中数
    w.refine_edit.setText("")
    ok = wait_until(lambda: w._total == base_total)
    assert ok, w._total
    print("PASS 清空二次过滤恢复基础结果")

    w.close()
    print("ALL TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
