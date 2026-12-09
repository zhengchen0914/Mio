"""shot_gui.py — 真实平台渲染截图，供设计评审（design-doctrine 闸门）。

运行：python shot_gui.py
产出：design/shot_main.png（默认搜索态）、design/shot_filtered.png（过滤态）
"""
import sys
from pathlib import Path

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

import app as appmod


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
    a = QApplication(sys.argv)
    appmod.apply_theme(a)
    w = appmod.MainWindow()
    w.resize(1180, 760)
    w.show()

    out = Path(__file__).parent / "design"
    out.mkdir(exist_ok=True)

    # 状态 1：默认搜索态（主搜索框焦点 + 满页结果）
    w.search_edit.setText("ext:pdf")
    ok = wait_until(lambda: w.model.rowCount() > 100)
    assert ok, w.model.rowCount()
    w.table.selectRow(2)
    w.search_edit.setFocus()
    ok = wait_until(lambda: w.grab().save(str(out / "shot_main.png")))
    print("saved shot_main.png")

    # 状态 2：过滤态（仅 E 盘 + 视频大类 + 结果内搜索）
    for letter, cb in w.drive_checks.items():
        cb.setChecked(letter == "E")
    w.search_edit.setText("")
    w.type_combo.setCurrentText("视频")
    ok = wait_until(lambda: w.model.rowCount() > 0)
    assert ok
    w.refine_edit.setText("mp4")
    ok = wait_until(
        lambda: w.model.rowCount() > 0
        and all("mp4" in w.model.result_at(i).name.lower() for i in range(w.model.rowCount()))
    )
    assert ok
    ok = wait_until(lambda: w.grab().save(str(out / "shot_filtered.png")))
    print("saved shot_filtered.png")

    w.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
