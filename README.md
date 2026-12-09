# Mio — 基于 Everything SDK 的桌面文件搜索

用 Python ctypes 封装 voidtools Everything SDK，实现毫秒级全盘文件搜索。
**最终形态：PySide6 桌面软件 `app.py`（Mio）**，SDK 封装与 CLI 示例作为底层保留。
工作目录沿用 `E:\filetool`。

## 设计

界面遵循 [DESIGN.md](DESIGN.md) 设计合约：**Linear 式工程极简**——
1 个强调色 `#2F5FE3` + 中性灰阶、8pt 栅格、两种圆角（8/4）、三级字号（14/13/12）、
过滤项收进单一白色面板、盘符 chip 化、表格软底选中。
评审截图：`design/shot_main.png`、`design/shot_filtered.png`（`python shot_gui.py` 重渲）。
5 维评审：哲学 8 · 层级 8 · 细节 7 · 功能 8 · 创新 5（均值 7.2，无短板）。

应用图标：本地 ComfyUI（Qwen-Image 2.1）生成，定稿原图 `design/mio_icon_raw.png`；
`python design/make_icon.py` 重生成 `mio_icon.png`（圆角外透明）与
`mio_icon.ico`（16–256 七尺寸，打包 exe 时用）。工作流存档 `design/mio_icon_workflow.json`。

## 目录结构

```
E:\filetool\
├── app.py                   # ★ 桌面软件主程序（PySide6 GUI）
├── bootstrap.py             # 零配置引擎就绪（自动启动/内置便携版释放）
├── test_gui.py              # GUI 离屏冒烟测试（python test_gui.py）
├── everything.py            # SDK 的 ctypes 封装（核心模块，可直接 import 复用）
├── demo.py                  # 命令行示例
├── README.md
└── vendor\
    ├── Everything-SDK.zip   # 官方 SDK 原始包（voidtools.com/Everything-SDK.zip）
    ├── everything-portable\ # 内置便携版 Everything（零配置引擎，MIT 式许可）
    └── everything-sdk\      # 解压后的 SDK
        ├── dll\             # Everything32/64/ARM/ARM64.dll
        ├── include\         # Everything.h（API 声明）
        ├── ipc\             # everything_ipc.h（底层 IPC 协议）
        ├── src\             # Everything.c（SDK 源码，可参考）
        └── example\         # 官方 C/C++/C# 示例
```

## 桌面软件（app.py）

```powershell
pip install PySide6-Essentials   # 已安装 6.12.1
python app.py
```

功能：
- 即时搜索：输入防抖 250ms，查询在独立线程执行，UI 不卡顿
- **在结果中搜索**：主搜索框下方的二次过滤框，把原查询用 `<>` 包裹后
  AND 二次关键词，对**全部命中**生效（不只是已加载页）；多个词空格分隔 = 同时包含；
  与盘符/类型过滤自由叠加；正则模式下禁用
- **盘符快捷栏**：自动枚举本机盘符（C/D/E/F/G…），默认全选 = 所有盘，
  可勾选多个盘缩小范围；「全选」一键恢复；全部取消时给出提示；
  正则模式下自动禁用（见踩坑 7）
- **文件类型过滤**（两种模式）：
  - 大类泛选：下拉选择 图片/视频/音频/文档/文本/代码/压缩包/程序，
    内置常用后缀集合（`TYPE_CATEGORIES`，可自行增改）
  - 精确后缀：输入框填 `pdf,docx` 或 `.mp4;.mkv`（逗号/分号/空格分隔，
    可带点、大小写不敏感、自动去重）；**后缀优先**，填写时大类下拉禁用
  - 类型过滤自动排除文件夹（`file:` 修饰符）；正则模式下同样禁用
- 结果表：名称/大小/修改时间/所在路径，点击表头用 SDK 侧快速排序
- 选项：区分大小写 / 匹配路径 / 全词匹配 / 正则表达式
- 分页：每次加载 1000 条，「加载更多」追加（实测 9.7 万命中流畅）
- 右键菜单：打开、资源管理器中定位、复制完整路径/文件名/所在路径（支持多选）
- 导出：已加载结果 → CSV（utf-8-sig，Excel 直开）/ JSON
- 双击打开文件/文件夹；Ctrl+F 聚焦搜索框，F5 刷新
- Everything 未运行时显示横幅提示，可一键启动客户端并自动重试

架构要点：SDK 查询状态是 DLL 级全局的，同进程必须串行查询，
因此所有搜索由唯一的 `SearchWorker` 线程执行（最新请求优先，过期结果按 seq 丢弃）。

## 快速开始

**前提：无（零配置）。** Mio 自动让搜索引擎就绪，全程不弹引擎窗口：
已安装 Everything → 以官方 `-startup` 开关后台静默启动；未安装 → 释放内置便携版
Everything（MIT 式许可，版权见 `vendor/everything-portable/License.txt`）到
`%LOCALAPPDATA%\Mio\everything`，静默托盘配置 + `-startup` 运行。
首次运行需建立索引（实测冷启动约 30 秒），之后毫秒级。

```powershell
python demo.py "ext:pdf dm:today" --max 20 --sort date-modified-desc
python demo.py "filetool" --match-path --max 10
python demo.py "^report.*\.xlsx$" --regex --max 10
python demo.py "微信" --max 5 --no-meta
```

作为模块集成到自己的代码：

```python
from everything import Everything, SORT_SIZE_DESCENDING

ev = Everything()                      # 自动按 Python 位数选 DLL
qr = ev.search("ext:log size:>10mb", max_results=100, sort=SORT_SIZE_DESCENDING)
print(qr.total_results, f"{qr.elapsed_ms:.1f}ms")
for r in qr.results:
    print(r.full_path, r.size, r.date_modified)
```

## 工作原理

SDK 不做索引，它通过 `WM_COPYDATA` IPC 向**正在运行的 Everything 客户端**
（窗口类 `EVERYTHING_TASKBAR_NOTIFICATION`）发查询，读回结果。
所以快（实测热查询 20~100ms），但依赖客户端存活。

## 已验证环境

- Everything 1.4.1.1024 (x64)，本机同时装有 Everything 服务（`-svc`，Session 0）
- Python 3.12 (x64) + ctypes，无第三方依赖

## 踩坑记录（重要）

1. **只有服务在跑 ≠ SDK 可用。** 本机 Everything 服务（LocalSystem，Session 0）
   常驻，但 SDK 找不到用户会话的客户端窗口，报错误 2（IPC）。
   解决：`Start-Process 'C:\Program Files\Everything\Everything.exe'`
   启动客户端即可，它会自动连服务取索引。开机自启客户端可在
   Everything 设置 → 常规 里勾选"开机启动"。
2. **DLL 位数必须与 Everything 客户端一致**（x64 客户端 → Everything64.dll），
   且 Python 位数要与 DLL 一致。封装按 Python 位数自动选 DLL。
3. **首次查询可能很慢**：客户端刚启动时索引未加载完（`is_db_loaded()` 为 False），
   实测首查 24s，加载完后 20ms。生产代码建议先检查 `ev.is_db_loaded()`。
4. **文件/文件夹分类总数不可用**：设置 RequestFlags（读大小/日期必需）时走
   1.4.1 的 LIST2 协议，`GetTotFileResults/GetTotFolderResults` 恒为 0。
   封装改为统计返回页内的 `returned_files/returned_folders`。
5. **正则 + match_path 的语义**：开 `match_path` 后正则匹配完整路径，
   `^Everything.*\.dll$` 这类只匹配文件名的写法要去掉 `--match-path`。
6. 按大小/日期排序要求 Everything 已索引对应信息（默认 NTFS 卷都有）；
   未索引时 `size`/`date_modified` 为 None，不会报错。
7. **Everything 分组用尖括号 `< >`，圆括号是字面字符！**
   `(path:E:\)` 会 0 结果；正确写法 `<path:"E:\" | path:"C:\">`。
   路径词建议用双引号包裹，避免反斜杠转义空格/尖括号。
   另外 Everything 1.4 不支持 `regex:` 修饰符，正则模式无法与盘符过滤叠加，
   GUI 在正则模式下禁用盘符栏。
8. PowerShell 向原生 exe 传参时，结尾的 `\"` 会被当成转义引号吞掉参数，
   末尾反斜杠要写成 `\\`（仅命令行测试时注意，GUI 内部无此问题）。

## 二次开发方向

- **打包分发**：功能稳定后用 PyInstaller 打成单文件 exe（`--windowed`），
  注意把 `vendor/everything-sdk/dll/Everything64.dll` 一并打包并修正 DLL 查找路径
- **全量导出**：当前导出仅含已加载页；可循环 offset 分页拉全部命中再导出
- **更多字段**：创建时间/访问时间/属性列（封装已支持 REQUEST_DATE_CREATED 等）
- **文件操作**：批量重命名/移动/删除（谨慎，需确认对话框）
- **异步查询**：`Everything_QueryW(0)` + `Everything_IsQueryReply` 消息循环
  （本封装用同步模式 + 工作线程，简单可靠）
- **管理操作**：封装已带 `rebuild_db() / save_db() / update_all_folder_indexes()`
  （需 Everything 以管理员运行）
- 升级到 Everything 1.5a 时注意：窗口类/实例机制有变化，需换用对应新版 SDK

## 参考

- SDK 文档: https://www.voidtools.com/support/everything/sdk/
- 搜索语法: https://www.voidtools.com/support/everything/searching/
- 本地头文件: `vendor/everything-sdk/include/Everything.h`
