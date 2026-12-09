"""app.py — Mio：基于 Everything SDK 的桌面文件搜索工具（PySide6）。

运行：python app.py
前提：Everything 客户端正在运行（未运行时界面会提示并可一键启动）。

架构说明：
- SDK 的查询状态是 DLL 级全局的，同一进程内必须串行查询，
  因此所有搜索都交给唯一的 SearchWorker 线程执行（最新请求优先）。
- 主线程只负责 UI；输入防抖 250ms，查询热态约 20ms，体验接近即时。
"""
from __future__ import annotations

import csv
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import (
    QMutex,
    QMutexLocker,
    Qt,
    QThread,
    QTimer,
    QWaitCondition,
    Signal,
    QStorageInfo,
    QPointF,
)
from PySide6.QtGui import QAction, QIcon, QKeySequence, QColor, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStyle,
    QStatusBar,
    QTableView,
    QVBoxLayout,
    QWidget,
    QAbstractItemView,
)
from PySide6.QtCore import QAbstractTableModel, QModelIndex

from everything import (
    DEFAULT_FLAGS,
    Everything,
    EverythingError,
    Result,
    SORT_DATE_MODIFIED_ASCENDING,
    SORT_DATE_MODIFIED_DESCENDING,
    SORT_NAME_ASCENDING,
    SORT_NAME_DESCENDING,
    SORT_PATH_ASCENDING,
    SORT_PATH_DESCENDING,
    SORT_SIZE_ASCENDING,
    SORT_SIZE_DESCENDING,
)
import bootstrap

PAGE_SIZE = 1000          # 每次查询/追加的条数
DEBOUNCE_MS = 250         # 输入防抖

# 文件大类 → 后缀集合（Everything ext: 语法，分号分隔）
TYPE_CATEGORIES: dict[str, str] = {
    "图片": "jpg;jpeg;png;gif;bmp;webp;svg;ico;tif;tiff;heic;avif;psd",
    "视频": "mp4;mkv;avi;mov;wmv;flv;webm;m4v;mpg;mpeg;3gp;ts;rmvb;rm;vob",
    "音频": "mp3;flac;wav;aac;m4a;ogg;wma;ape;opus;mid;midi;aiff",
    "文档": "pdf;doc;docx;xls;xlsx;ppt;pptx;wps;et;dps;odt;ods;odp;rtf",
    "文本": "txt;md;log;ini;cfg;conf;json;xml;yaml;yml;csv;html;htm",
    "代码": "py;js;ts;c;cpp;h;hpp;java;go;rs;cs;php;rb;sh;bat;cmd;ps1;sql;vue;jsx;tsx",
    "压缩包": "zip;rar;7z;tar;gz;bz2;xz;iso;cab",
    "程序": "exe;msi;apk;appx;msix",
}

# 列定义：(表头, SDK 升序常量, SDK 降序常量)
COLUMNS = [
    ("名称", SORT_NAME_ASCENDING, SORT_NAME_DESCENDING),
    ("大小", SORT_SIZE_ASCENDING, SORT_SIZE_DESCENDING),
    ("修改时间", SORT_DATE_MODIFIED_ASCENDING, SORT_DATE_MODIFIED_DESCENDING),
    ("所在路径", SORT_PATH_ASCENDING, SORT_PATH_DESCENDING),
]


def human_size(n: int | None) -> str:
    if n is None or n < 0:
        return "-"
    if n < 1024:
        return f"{n} B"
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}"
    return f"{n} B"


def find_everything_exe() -> str | None:
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Everything" / "Everything.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Everything" / "Everything.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Everything" / "Everything.exe",
    ]
    for p in candidates:
        if p.is_file():
            return str(p)
    return None


# ---------------------------------------------------------------------------
# 主题（见 DESIGN.md 设计合约：Linear 式工程极简，1 强调色 + 中性阶，8pt 栅格）
# ---------------------------------------------------------------------------

def _ensure_assets() -> Path:
    """生成 QSS 所需小图标（白色勾选 / 灰色下拉箭头），不用 emoji。"""
    d = Path(__file__).resolve().parent / "design" / "assets"
    d.mkdir(parents=True, exist_ok=True)
    check = d / "check.png"
    if not check.exists():
        pm = QPixmap(14, 14)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor("#FFFFFF"))
        pen.setWidthF(2.0)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.drawPolyline([QPointF(3.0, 7.5), QPointF(6.0, 10.5), QPointF(11.0, 3.5)])
        p.end()
        pm.save(str(check))
    chevron = d / "chevron.png"
    if not chevron.exists():
        pm = QPixmap(10, 10)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor("#5B6472"))
        pen.setWidthF(1.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.drawPolyline([QPointF(1.5, 3.5), QPointF(5.0, 7.0), QPointF(8.5, 3.5)])
        p.end()
        pm.save(str(chevron))
    return d


def build_qss(assets: Path) -> str:
    check = (assets / "check.png").as_posix()
    chevron = (assets / "chevron.png").as_posix()
    return f"""
QWidget {{ font-family: "Microsoft YaHei UI","Segoe UI",sans-serif; font-size: 13px; color: #1B1F27; }}
QMainWindow {{ background: #F6F7F9; }}
QWidget#central {{ background: #F6F7F9; }}
QLabel {{ background: transparent; }}
QLabel[role="caption"] {{ color: #5B6472; font-size: 12px; }}
QLabel[role="hint"] {{ color: #5B6472; font-size: 12px; }}
QToolTip {{ background: #1B1F27; color: #FFFFFF; border: none; padding: 6px 8px; font-size: 12px; }}

QLineEdit {{ background: #FFFFFF; border: 1px solid #E4E7EC; border-radius: 8px;
    padding: 0 12px; min-height: 32px; selection-background-color: #2F5FE3; selection-color: #FFFFFF; }}
QLineEdit:focus {{ border-color: #2F5FE3; }}
QLineEdit:disabled {{ background: #F1F3F6; color: #9AA1AC; }}
QLineEdit#searchEdit {{ font-size: 14px; min-height: 40px; }}

QCheckBox {{ background: transparent; color: #5B6472; font-size: 12px; spacing: 6px; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid #C6CBD4; border-radius: 4px; background: #FFFFFF; }}
QCheckBox::indicator:checked {{ background: #2F5FE3; border-color: #2F5FE3; image: url({check}); }}
QCheckBox::indicator:disabled {{ background: #F1F3F6; border-color: #DDE1E7; }}
QCheckBox::indicator:checked:disabled {{ background: #B9CBF5; border-color: #B9CBF5; }}
QCheckBox[chip="true"] {{ background: #F1F3F6; border: 1px solid #E4E7EC; border-radius: 4px; padding: 4px 10px; }}
QCheckBox[chip="true"]:checked {{ background: #EDF2FE; border-color: #B9CBF5; color: #24429E; }}
QCheckBox[chip="true"]:disabled {{ background: #F6F7F9; color: #9AA1AC; }}

QComboBox {{ background: #FFFFFF; border: 1px solid #E4E7EC; border-radius: 8px; padding: 0 12px; min-height: 32px; }}
QComboBox:focus {{ border-color: #2F5FE3; }}
QComboBox:disabled {{ background: #F1F3F6; color: #9AA1AC; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url({chevron}); width: 10px; height: 10px; }}
QComboBox QAbstractItemView {{ background: #FFFFFF; border: 1px solid #E4E7EC;
    selection-background-color: #EDF2FE; selection-color: #1B1F27; outline: none; padding: 4px; }}

QPushButton {{ background: #FFFFFF; border: 1px solid #E4E7EC; border-radius: 8px; padding: 0 16px; min-height: 32px; }}
QPushButton:hover {{ background: #F6F8FB; border-color: #C6CBD4; }}
QPushButton:pressed {{ background: #EDF2FE; }}
QPushButton:disabled {{ background: #F6F7F9; color: #9AA1AC; }}
QPushButton#btnAllDrives {{ min-height: 26px; padding: 0 12px; font-size: 12px; border-radius: 4px; }}

QFrame#filterPanel {{ background: #FFFFFF; border: 1px solid #E4E7EC; border-radius: 8px; }}
QWidget#banner {{ background: #FDF3F2; border: 1px solid #EBC9C4; border-radius: 4px; }}
QWidget#banner QLabel {{ color: #8C3A32; font-size: 12px; }}
QWidget#banner QPushButton {{ min-height: 26px; font-size: 12px; border-radius: 4px; }}

QTableView {{ background: #FFFFFF; border: 1px solid #E4E7EC; border-radius: 8px;
    gridline-color: transparent; selection-background-color: #EDF2FE; selection-color: #1B1F27; }}
QTableView::item {{ padding: 0 8px; border-bottom: 1px solid #F0F2F5; }}
QTableView::item:hover {{ background: #F8FAFC; }}
QTableView::item:selected {{ background: #EDF2FE; color: #1B1F27; }}
QHeaderView {{ background: #FFFFFF; border: none; }}
QHeaderView::section {{ background: #FFFFFF; color: #5B6472; font-size: 12px;
    padding: 8px; border: none; border-bottom: 1px solid #E4E7EC; }}
QTableCornerButton::section {{ background: #FFFFFF; border: none; border-bottom: 1px solid #E4E7EC; }}

QStatusBar {{ background: #F6F7F9; color: #5B6472; font-size: 12px; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ color: #5B6472; font-size: 12px; }}

QMenu {{ background: #FFFFFF; border: 1px solid #E4E7EC; padding: 4px; }}
QMenu::item {{ padding: 6px 24px 6px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background: #EDF2FE; }}
QMenu::separator {{ height: 1px; background: #E4E7EC; margin: 4px 8px; }}

QScrollBar:vertical {{ background: #FFFFFF; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #D3D8E0; border-radius: 4px; min-height: 32px; }}
QScrollBar::handle:vertical:hover {{ background: #B9C0CC; }}
QScrollBar:horizontal {{ background: #FFFFFF; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: #D3D8E0; border-radius: 4px; min-width: 32px; }}
QScrollBar::handle:horizontal:hover {{ background: #B9C0CC; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
"""


def apply_theme(app: QApplication) -> None:
    app.setStyleSheet(build_qss(_ensure_assets()))
    pal = app.palette()
    pal.setColor(QPalette.PlaceholderText, QColor("#6B7280"))
    app.setPalette(pal)


# ---------------------------------------------------------------------------
# 搜索工作线程：串行执行 SDK 查询，最新请求优先
# ---------------------------------------------------------------------------

class SearchWorker(QThread):
    # seq, {"result": QueryResult|None, "error": Exception|None, "info": dict|None}
    query_done = Signal(int, object)
    bootstrap_started = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mutex = QMutex()
        self._wake = QWaitCondition()
        self._pending: tuple[int, dict] | None = None
        self._stop = False
        self._ev: Everything | None = None

    def request(self, seq: int, params: dict) -> None:
        with QMutexLocker(self._mutex):
            self._pending = (seq, params)   # 覆盖旧请求：只保留最新
            self._wake.wakeOne()

    def stop(self) -> None:
        with QMutexLocker(self._mutex):
            self._stop = True
            self._wake.wakeOne()
        self.wait(5000)

    def run(self) -> None:
        try:
            self._ev = Everything()
        except Exception as e:
            self.query_done.emit(-1, {"result": None, "error": e, "info": None})
            return
        try:
            while True:
                with QMutexLocker(self._mutex):
                    while self._pending is None and not self._stop:
                        self._wake.wait(self._mutex)
                    if self._stop:
                        return
                    seq, params = self._pending
                    self._pending = None
                self.query_done.emit(seq, self._execute(params))
        finally:
            if self._ev is not None:
                self._ev.cleanup()

    def _execute(self, params: dict) -> dict:
        try:
            qr = self._ev.search(**params)
        except EverythingError as e:
            # 引擎未就绪：零配置自动拉起（安装版或内置便携版），再重试一次
            if e.code == 2:
                self.bootstrap_started.emit()
                if bootstrap.ensure_ready():
                    try:
                        qr = self._ev.search(**params)
                    except Exception as e2:
                        return {"result": None, "error": e2, "info": None}
                else:
                    return {"result": None, "error": e, "info": None}
            else:
                return {"result": None, "error": e, "info": None}
        except Exception as e:
            return {"result": None, "error": e, "info": None}
        info = {
            "version": self._ev.version(),
            "db_loaded": self._ev.is_db_loaded(),
            "machine": self._ev.target_machine(),
        }
        return {"result": qr, "error": None, "info": info}


# ---------------------------------------------------------------------------
# 结果表模型
# ---------------------------------------------------------------------------

class ResultModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[Result] = []
        self._sort_col = 0
        self._sort_desc = False
        style = QApplication.style()
        self._dir_icon = style.standardIcon(QStyle.SP_DirIcon)
        self._file_icon = style.standardIcon(QStyle.SP_FileIcon)

    def set_sort(self, col: int, desc: bool) -> None:
        old = self._sort_col
        self._sort_col, self._sort_desc = col, desc
        for section in {old, col}:
            self.headerDataChanged.emit(Qt.Horizontal, section, section)

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(COLUMNS)

    def set_results(self, rows: list[Result]) -> None:
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def append_results(self, rows: list[Result]) -> None:
        if not rows:
            return
        first = len(self._rows)
        self.beginInsertRows(QModelIndex(), first, first + len(rows) - 1)
        self._rows.extend(rows)
        self.endInsertRows()

    def clear(self) -> None:
        self.set_results([])

    def result_at(self, row: int) -> Result | None:
        return self._rows[row] if 0 <= row < len(self._rows) else None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal:
            if role == Qt.DisplayRole:
                text = COLUMNS[section][0]
                if section == self._sort_col:
                    text += " ▼" if self._sort_desc else " ▲"
                return text
            if role == Qt.TextAlignmentRole:
                # 表头与单元格对齐：大小列右对齐，其余左对齐
                if section == 1:
                    return int(Qt.AlignRight | Qt.AlignVCenter)
                return int(Qt.AlignLeft | Qt.AlignVCenter)
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        r = self._rows[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            if col == 0:
                return r.name
            if col == 1:
                return "-" if r.is_folder else human_size(r.size)
            if col == 2:
                return r.date_modified.strftime("%Y-%m-%d %H:%M") if r.date_modified else "-"
            if col == 3:
                return r.path
        elif role == Qt.DecorationRole and col == 0:
            return self._dir_icon if r.is_folder else self._file_icon
        elif role == Qt.TextAlignmentRole and col == 1:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        elif role == Qt.ToolTipRole and col in (0, 3):
            return r.full_path
        return None

    def flags(self, index):
        return Qt.ItemIsSelectable | Qt.ItemIsEnabled


# ---------------------------------------------------------------------------
# 主窗口
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Mio · 文件搜索")
        self.resize(1080, 680)
        self.setMinimumSize(860, 520)

        self._seq = 0
        self._pending_append = False
        self._sort_col = 0
        self._sort_desc = False
        self._total = 0

        self._build_ui()

        self.worker = SearchWorker(self)
        self.worker.query_done.connect(self._on_query_done)
        self.worker.bootstrap_started.connect(
            lambda: self.statusBar().showMessage(
                "正在准备搜索引擎（首次运行需建立索引，可能几十秒）…"
            )
        )
        self.worker.start()

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(DEBOUNCE_MS)
        self._debounce.timeout.connect(lambda: self.do_search())

        self.search_edit.setFocus()
        self.statusBar().showMessage("输入关键词开始搜索（支持 Everything 语法，如 ext:pdf dm:today）")

    # -- UI 搭建 -------------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("central")
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 16, 16, 8)
        root.setSpacing(12)

        # 搜索框（全屏唯一视觉焦点，见 DESIGN.md §6）
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("searchEdit")
        self.search_edit.setPlaceholderText("搜索文件名…  支持语法：ext:pdf;docx   size:>100mb   dm:today   path:E:\\")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._on_text_changed)
        self.search_edit.returnPressed.connect(lambda: self.do_search())
        root.addWidget(self.search_edit)

        # 过滤面板：所有过滤项收进一个白色表面，标签列 84px 右对齐
        self.filter_panel = QFrame()
        self.filter_panel.setObjectName("filterPanel")
        self.filter_panel.setAttribute(Qt.WA_StyledBackground, True)
        panel = QVBoxLayout(self.filter_panel)
        panel.setContentsMargins(12, 12, 12, 12)
        panel.setSpacing(8)
        root.addWidget(self.filter_panel)

        def caption(text: str) -> QLabel:
            lb = QLabel(text)
            lb.setProperty("role", "caption")
            lb.setFixedWidth(84)
            lb.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            return lb

        # 在结果中搜索：对全部命中二次过滤（不只是已加载页）
        refine_row = QHBoxLayout()
        refine_row.setSpacing(8)
        refine_row.addWidget(caption("在结果中搜索"))
        self.refine_edit = QLineEdit()
        self.refine_edit.setObjectName("refineEdit")
        self.refine_edit.setPlaceholderText("可选：在上面搜索结果的范围内再过滤，对全部命中生效")
        self.refine_edit.setClearButtonEnabled(True)
        self.refine_edit.setToolTip("把结果再缩小一圈；多个词用空格分隔表示同时包含")
        self.refine_edit.textChanged.connect(lambda _=None: self._debounce.start())
        self.refine_edit.returnPressed.connect(lambda: self.do_search())
        refine_row.addWidget(self.refine_edit, 1)
        panel.addLayout(refine_row)

        # 盘符快捷栏：默认全选（= 所有盘），可勾选多个盘缩小范围
        drive_row = QHBoxLayout()
        drive_row.setSpacing(8)
        drive_row.addWidget(caption("盘符"))
        self.drive_checks: dict[str, QCheckBox] = {}
        letters = sorted({
            v.rootPath()[0].upper()
            for v in QStorageInfo.mountedVolumes()
            if v.isReady() and len(v.rootPath()) >= 2 and v.rootPath()[1] == ":"
        })
        for letter in letters:
            cb = QCheckBox(f"{letter}:")
            cb.setProperty("chip", True)
            cb.setChecked(True)
            cb.setToolTip(f"只在 {letter}: 盘中搜索")
            cb.toggled.connect(lambda _=False: self.do_search())
            self.drive_checks[letter] = cb
            drive_row.addWidget(cb)
        self.btn_all_drives = QPushButton("全选")
        self.btn_all_drives.setObjectName("btnAllDrives")
        self.btn_all_drives.setFixedWidth(56)
        self.btn_all_drives.setToolTip("选中所有盘（等于不限盘符）")
        self.btn_all_drives.clicked.connect(self._select_all_drives)
        drive_row.addWidget(self.btn_all_drives)
        drive_row.addStretch(1)
        panel.addLayout(drive_row)

        # 文件类型行：大类泛选 + 精确后缀（后缀优先，填写时禁用大类）
        type_row = QHBoxLayout()
        type_row.setSpacing(8)
        type_row.addWidget(caption("类型"))
        self.type_combo = QComboBox()
        self.type_combo.setObjectName("typeCombo")
        self.type_combo.addItem("全部类型")
        self.type_combo.addItems(TYPE_CATEGORIES.keys())
        self.type_combo.setFixedWidth(110)
        self.type_combo.setToolTip("按大类过滤：图片 / 视频 / 音频 / 文档 / 文本 / 代码 / 压缩包 / 程序")
        self.type_combo.currentIndexChanged.connect(lambda _=0: self.do_search())
        type_row.addWidget(self.type_combo)
        self.ext_edit = QLineEdit()
        self.ext_edit.setObjectName("extEdit")
        self.ext_edit.setPlaceholderText("精确后缀（可选，优先于左侧大类）：如 pdf,docx 或 .mp4;.mkv")
        self.ext_edit.setClearButtonEnabled(True)
        self.ext_edit.setToolTip("逗号/分号/空格分隔多个后缀，可带点；填写后按后缀精确过滤")
        self.ext_edit.textChanged.connect(self._on_ext_changed)
        type_row.addWidget(self.ext_edit, 1)
        panel.addLayout(type_row)

        # 选项行（与上方输入控件左缘对齐）
        opts = QHBoxLayout()
        opts.setSpacing(8)
        opts.addWidget(caption(""))
        self.cb_case = QCheckBox("区分大小写")
        self.cb_path = QCheckBox("匹配路径")
        self.cb_word = QCheckBox("全词匹配")
        self.cb_regex = QCheckBox("正则表达式")
        for cb in (self.cb_case, self.cb_path, self.cb_word, self.cb_regex):
            cb.toggled.connect(lambda _=False: self.do_search())
            opts.addWidget(cb)
        self.cb_regex.setToolTip("高级选项：正则模式下盘符/类型/结果内过滤暂不可用")
        self.cb_regex.toggled.connect(self._update_drive_bar_enabled)
        opts.addStretch(1)
        self.hint_label = QLabel("")
        self.hint_label.setProperty("role", "hint")
        opts.addWidget(self.hint_label)
        panel.addLayout(opts)

        # 错误横幅（Everything 未运行等）
        self.banner = QWidget()
        self.banner.setObjectName("banner")
        self.banner.setAttribute(Qt.WA_StyledBackground, True)
        banner_layout = QHBoxLayout(self.banner)
        banner_layout.setContentsMargins(12, 8, 12, 8)
        banner_layout.setSpacing(8)
        self.banner_label = QLabel("")
        self.banner_label.setWordWrap(True)
        banner_layout.addWidget(self.banner_label, 1)
        self.btn_launch = QPushButton("启动 Everything")
        self.btn_launch.clicked.connect(self._launch_everything)
        banner_layout.addWidget(self.btn_launch)
        self.btn_retry = QPushButton("重试")
        self.btn_retry.clicked.connect(lambda: self.do_search())
        banner_layout.addWidget(self.btn_retry)
        self.banner.hide()
        root.addWidget(self.banner)

        # 结果表
        self.model = ResultModel(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(False)
        self.table.setWordWrap(False)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.viewport().setMouseTracking(True)  # 行 hover 效果
        self.table.doubleClicked.connect(self._open_index)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)

        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        # 排序箭头用表头文字内的排版符号（▲▼），不用 Qt 内置指示器
        # （内置指示器会悬在表头顶部中央，像贴错的胶带）
        header.setSortIndicatorShown(False)
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.sectionClicked.connect(self._on_header_clicked)
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        header.setSectionResizeMode(2, QHeaderView.Interactive)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 340)
        self.table.setColumnWidth(1, 90)
        self.table.setColumnWidth(2, 140)
        root.addWidget(self.table, 1)

        # 底部：统计 + 加载更多 + 导出
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.stats_label = QLabel("就绪")
        self.stats_label.setProperty("role", "hint")
        bottom.addWidget(self.stats_label, 1)
        self.btn_more = QPushButton("加载更多")
        self.btn_more.setObjectName("btnMore")
        self.btn_more.setEnabled(False)
        self.btn_more.clicked.connect(lambda: self.do_search(append=True))
        bottom.addWidget(self.btn_more)
        self.btn_export = QPushButton("导出结果")
        self.btn_export.setObjectName("btnExport")
        self.btn_export.setEnabled(False)
        export_menu = QMenu(self)
        act_csv = QAction("导出为 CSV（Excel 可直接打开）", self)
        act_csv.triggered.connect(lambda: self._export("csv"))
        act_json = QAction("导出为 JSON", self)
        act_json.triggered.connect(lambda: self._export("json"))
        export_menu.addAction(act_csv)
        export_menu.addAction(act_json)
        self.btn_export.setMenu(export_menu)
        bottom.addWidget(self.btn_export)
        root.addLayout(bottom)

        self.setCentralWidget(central)

        # 状态栏
        self.setStatusBar(QStatusBar())
        self.client_label = QLabel("Everything: 连接中…")
        self.client_label.setProperty("role", "caption")
        self.statusBar().addPermanentWidget(self.client_label)

        # 快捷键
        sc_find = QAction(self)
        sc_find.setShortcut(QKeySequence("Ctrl+F"))
        sc_find.triggered.connect(lambda: (self.search_edit.setFocus(), self.search_edit.selectAll()))
        self.addAction(sc_find)
        sc_refresh = QAction(self)
        sc_refresh.setShortcut(QKeySequence("F5"))
        sc_refresh.triggered.connect(lambda: self.do_search())
        self.addAction(sc_refresh)

    # -- 搜索调度 -------------------------------------------------------------

    def _on_text_changed(self, _text: str) -> None:
        self._debounce.start()

    def _select_all_drives(self) -> None:
        for cb in self.drive_checks.values():
            cb.blockSignals(True)
            cb.setChecked(True)
            cb.blockSignals(False)
        self.do_search()

    def _update_drive_bar_enabled(self) -> None:
        # Everything 1.4 不支持 regex: 修饰符，正则模式下无法叠加盘符/类型过滤，
        # 为避免“勾了却不生效”的误导，直接禁用并提示。
        enabled = not self.cb_regex.isChecked()
        for cb in self.drive_checks.values():
            cb.setEnabled(enabled)
        self.btn_all_drives.setEnabled(enabled)
        self.ext_edit.setEnabled(enabled)
        self.refine_edit.setEnabled(enabled)
        self._update_type_combo_enabled()

    def _update_type_combo_enabled(self) -> None:
        # 精确后缀优先：填写后缀时禁用大类下拉，避免两个过滤叠加造成困惑
        exts_active = bool(self._parse_extensions(self.ext_edit.text()))
        enabled = not self.cb_regex.isChecked() and not exts_active
        self.type_combo.setEnabled(enabled)
        self.type_combo.setToolTip(
            "已按精确后缀过滤，清空右侧后缀框可恢复大类选择"
            if exts_active
            else "按大类过滤：图片 / 视频 / 音频 / 文档 / 文本 / 代码 / 压缩包 / 程序"
        )

    def _on_ext_changed(self, _text: str) -> None:
        self._update_type_combo_enabled()
        self._debounce.start()

    @staticmethod
    def _parse_extensions(text: str) -> list[str]:
        """解析后缀输入：支持逗号/分号/空格分隔，可带前导点，去重。"""
        exts: list[str] = []
        for token in re.split(r"[,;，；\s]+", text.strip()):
            token = token.lstrip(".").lower()
            if token and re.fullmatch(r"[a-z0-9]+", token) and token not in exts:
                exts.append(token)
        return exts

    def _type_filter(self) -> str:
        """生成类型过滤子句：精确后缀优先，其次大类；都未选则为空。"""
        exts = self._parse_extensions(self.ext_edit.text())
        if exts:
            return "file: ext:" + ";".join(exts)
        category = self.type_combo.currentText()
        if category in TYPE_CATEGORIES:
            return "file: ext:" + TYPE_CATEGORIES[category]
        return ""

    def _checked_drives(self) -> list[str]:
        return [l for l, cb in self.drive_checks.items() if cb.isChecked()]

    def _current_sort(self) -> int:
        _, asc, desc = COLUMNS[self._sort_col]
        return desc if self._sort_desc else asc

    def do_search(self, append: bool = False) -> None:
        raw = self.search_edit.text().strip()
        regex_on = self.cb_regex.isChecked()
        checked = self._checked_drives()
        if not regex_on and self.drive_checks and not checked:
            self._seq += 1
            self.model.clear()
            self._total = 0
            self._update_stats()
            self.banner.hide()
            self.statusBar().showMessage("请至少勾选一个盘符，或点「全选」搜索所有盘")
            return
        # 全选 = 不限盘符；部分勾选 = 追加 <path:"X:\" | path:"Y:\"> 过滤
        # 注意：Everything 分组用尖括号 <>（圆括号是字面字符），
        # 路径词用双引号包裹避免反斜杠转义问题。
        # 正则模式下盘符栏已禁用，不叠加过滤（Everything 1.4 无 regex: 修饰符）
        drive_filter = ""
        if not regex_on and checked and len(checked) < len(self.drive_checks):
            drive_filter = "<" + " | ".join(f'path:"{l}:\\"' for l in checked) + ">"
        type_filter = "" if regex_on else self._type_filter()
        base = " ".join(p for p in (raw, type_filter, drive_filter) if p)
        # 在结果中搜索：原查询整体用 <> 包裹后 AND 二次关键词，
        # 保证对全部命中生效（而非仅已加载页），且不破坏原查询里的 | 分组
        refine = "" if regex_on else self.refine_edit.text().strip()
        if refine:
            query = f"<{base}> {refine}" if base else refine
        else:
            query = base
        if not query:
            self._seq += 1
            self.model.clear()
            self._total = 0
            self._update_stats()
            self.banner.hide()
            self.statusBar().showMessage("输入关键词开始搜索")
            return
        self._seq += 1
        self._pending_append = append
        offset = len(self.model._rows) if append else 0
        params = {
            "query": query,
            "max_results": PAGE_SIZE,
            "offset": offset,
            "match_path": self.cb_path.isChecked(),
            "match_case": self.cb_case.isChecked(),
            "whole_word": self.cb_word.isChecked(),
            "regex": self.cb_regex.isChecked(),
            "sort": self._current_sort(),
            "flags": DEFAULT_FLAGS,
        }
        self.worker.request(self._seq, params)
        if not append:
            self.statusBar().showMessage("搜索中…")

    def _on_query_done(self, seq: int, outcome: dict) -> None:
        if seq == -1:  # worker 初始化失败（如缺 DLL）
            self._show_banner(f"SDK 初始化失败：{outcome['error']}")
            return
        if seq != self._seq:
            return  # 过期结果，丢弃
        info = outcome.get("info")
        if info:
            bits = "x64" if info["machine"] == 2 else "x86"
            db = "索引就绪" if info["db_loaded"] else "索引加载中…"
            self.client_label.setText(f"Everything {info['version']} ({bits}) · {db}")
        err = outcome.get("error")
        if err is not None:
            if isinstance(err, EverythingError) and err.code == 2:
                self._show_banner(
                    "搜索引擎自动启动失败。请手动启动 Everything 后点重试，"
                    "或检查 %LOCALAPPDATA%\\Mio\\everything 下的便携版引擎。"
                )
                self.btn_launch.setVisible(find_everything_exe() is not None)
            else:
                self._show_banner(f"查询失败：{err}")
            self.statusBar().showMessage("查询失败")
            return
        self.banner.hide()
        qr = outcome["result"]
        self._total = qr.total_results
        if self._pending_append:
            self.model.append_results(qr.results)
        else:
            self.model.set_results(qr.results)
        self._pending_append = False
        self._update_stats(qr.elapsed_ms)
        if not qr.results and qr.total_results == 0:
            self.statusBar().showMessage("无结果")
        elif info and not info["db_loaded"]:
            self.statusBar().showMessage("索引仍在加载，结果可能不完整，稍后按 F5 刷新")
        else:
            self.statusBar().showMessage("搜索完成")

    def _update_stats(self, elapsed_ms: float | None = None) -> None:
        loaded = self.model.rowCount()
        text = f"命中 {self._total:,} 条 · 已加载 {loaded:,} 条"
        if elapsed_ms is not None:
            text += f" · 耗时 {elapsed_ms:.0f} ms"
        self.stats_label.setText(text)
        self.btn_more.setEnabled(loaded < self._total)
        self.btn_export.setEnabled(loaded > 0)
        self.hint_label.setText(
            f"还有 {self._total - loaded:,} 条未加载" if loaded < self._total else ""
        )

    def _show_banner(self, text: str) -> None:
        self.banner_label.setText(text)
        self.banner.show()

    def _launch_everything(self) -> None:
        exe = find_everything_exe()
        if not exe:
            QMessageBox.warning(self, "未找到 Everything", "请先安装 Everything（voidtools.com）。")
            return
        try:
            subprocess.Popen([exe, "-startup"])
            self.statusBar().showMessage("正在启动 Everything，3 秒后自动重试…")
            QTimer.singleShot(3000, lambda: self.do_search())
        except Exception as e:
            QMessageBox.warning(self, "启动失败", str(e))

    # -- 排序 -----------------------------------------------------------------

    def _on_header_clicked(self, col: int) -> None:
        if col == self._sort_col:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col = col
            self._sort_desc = False
        self.model.set_sort(col, self._sort_desc)
        self.do_search()

    # -- 打开 / 右键菜单 --------------------------------------------------------

    def _open_index(self, index: QModelIndex) -> None:
        r = self.model.result_at(index.row())
        if r:
            self._open_result(r)

    def _open_result(self, r: Result) -> None:
        try:
            os.startfile(r.full_path)  # noqa: S606 — Windows  ShellExecute
        except OSError as e:
            self.statusBar().showMessage(f"打开失败：{e}")

    def _selected_results(self) -> list[Result]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [r for row in rows if (r := self.model.result_at(row))]

    def _show_context_menu(self, pos) -> None:
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        r = self.model.result_at(index.row())
        if r is None:
            return
        selected = self._selected_results() or [r]
        menu = QMenu(self)

        act_open = QAction(f"打开（{len(selected)} 项）" if len(selected) > 1 else "打开", self)
        act_open.triggered.connect(lambda: [self._open_result(x) for x in selected[:10]])
        menu.addAction(act_open)

        act_locate = QAction("打开所在文件夹并选中", self)
        act_locate.triggered.connect(lambda: self._locate(r))
        menu.addAction(act_locate)
        menu.addSeparator()

        act_copy_full = QAction("复制完整路径", self)
        act_copy_full.triggered.connect(lambda: self._copy("\n".join(x.full_path for x in selected)))
        menu.addAction(act_copy_full)
        act_copy_name = QAction("复制文件名", self)
        act_copy_name.triggered.connect(lambda: self._copy("\n".join(x.name for x in selected)))
        menu.addAction(act_copy_name)
        act_copy_dir = QAction("复制所在路径", self)
        act_copy_dir.triggered.connect(lambda: self._copy(r.path))
        menu.addAction(act_copy_dir)
        menu.addSeparator()

        act_csv = QAction("导出已加载结果为 CSV", self)
        act_csv.triggered.connect(lambda: self._export("csv"))
        menu.addAction(act_csv)
        act_json = QAction("导出已加载结果为 JSON", self)
        act_json.triggered.connect(lambda: self._export("json"))
        menu.addAction(act_json)

        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _locate(self, r: Result) -> None:
        try:
            subprocess.Popen(["explorer.exe", "/select,", r.full_path])
        except OSError as e:
            self.statusBar().showMessage(f"定位失败：{e}")

    def _copy(self, text: str) -> None:
        QApplication.clipboard().setText(text)
        self.statusBar().showMessage("已复制到剪贴板", 2000)

    # -- 导出 -----------------------------------------------------------------

    def _export(self, fmt: str) -> None:
        rows = self.model._rows
        if not rows:
            return
        default_name = f"mio_results.{fmt}"
        if fmt == "csv":
            path, _ = QFileDialog.getSaveFileName(self, "导出 CSV", default_name, "CSV 文件 (*.csv)")
        else:
            path, _ = QFileDialog.getSaveFileName(self, "导出 JSON", default_name, "JSON 文件 (*.json)")
        if not path:
            return
        try:
            if fmt == "csv":
                with open(path, "w", newline="", encoding="utf-8-sig") as f:
                    w = csv.writer(f)
                    w.writerow(["名称", "完整路径", "所在路径", "类型", "大小(字节)", "修改时间"])
                    for r in rows:
                        w.writerow([
                            r.name, r.full_path, r.path,
                            "文件夹" if r.is_folder else "文件",
                            r.size if r.size is not None else "",
                            r.date_modified.strftime("%Y-%m-%d %H:%M:%S") if r.date_modified else "",
                        ])
            else:
                data = [
                    {
                        "name": r.name,
                        "full_path": r.full_path,
                        "path": r.path,
                        "is_folder": r.is_folder,
                        "size": r.size,
                        "date_modified": r.date_modified.isoformat() if r.date_modified else None,
                    }
                    for r in rows
                ]
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
            self.statusBar().showMessage(f"已导出 {len(rows):,} 条 → {path}", 5000)
        except OSError as e:
            QMessageBox.warning(self, "导出失败", str(e))

    # -- 退出 -----------------------------------------------------------------

    def closeEvent(self, event) -> None:
        self.worker.stop()
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Mio")
    apply_theme(app)
    icon_path = Path(__file__).resolve().parent / "design" / "mio_icon.png"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    win = MainWindow()
    win.show()
    return app.exec()


def _selftest() -> int:
    """打包自检：MIO_SELFTEST=1 时离屏跑一次真实搜索，退出码 0=通过。

    用于验证 PyInstaller frozen 环境下 SDK DLL / 图标资产路径正确。
    """
    from PySide6.QtCore import QEventLoop, QTimer

    app = QApplication([])
    apply_theme(app)
    win = MainWindow()
    win.show()
    win.search_edit.setText("ext:dll path:E:\\filetool")
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(50)
    timer.timeout.connect(
        lambda: loop.quit() if win.model.rowCount() > 0 or win.banner.isVisible() else None
    )
    timer.start()
    QTimer.singleShot(90000, loop.quit)
    loop.exec()
    timer.stop()
    ok = win.model.rowCount() == 4 and not win.banner.isVisible()
    win.worker.stop()
    return 0 if ok else 1


if __name__ == "__main__":
    if os.environ.get("MIO_SELFTEST"):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        raise SystemExit(_selftest())
    raise SystemExit(main())
