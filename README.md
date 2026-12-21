# A 股盯盘

## 项目介绍

A 股盯盘是面向 Windows 的桌面工具，用于监控沪、深、北 A 股自选列表。程序读取公开行情，按内置公式计算分时和日线信号，并通过应用内弹窗、系统通知、提示音或语音提醒。信号和运行记录可按股票及类型筛选。

- 支持按股票代码、名称或拼音首字母添加股票，也可一键导入通达信自选。
- 多只股票并行轮询。同一只股票上一轮仍在处理时，跳过本轮。
- 日线提醒使用 `金牛副.txt`，包含金牛爆起、低买、高卖、分批买卖、分批出货、主力进场、资金入场、散户和短线出击。
- 可从股票列表打开大单雷达，查看大单分布和龙虎榜。

## 使用方式

### Android

安装 `dist/android/AShareWatch-Android.apk`。应用支持 Android 8.0（API 26）及以上的 ARM 和 x86-64 设备。

- **自选**支持按代码、名称或拼音搜索。也可从系统文件选择器导入通达信 `ZXG.blk` 或股票代码 TXT。点击卡片查看分时、支撑阻力和大单雷达，长按编辑自选、标签和启停状态。
- **信号**可启用内置、抓板或 TXT 导入公式。股票与信号使用同一个标签时才触发提醒。**记录**可按股票或信号搜索，保留最近 72 小时、最多 500 条。
- **设置**可编辑自定义标签、轮询和提醒方式。启动盯盘会显示 Android 常驻通知，可从应用或通知停止。Android 13 及以上需授予通知权限才能收到系统提醒。语音使用手机的文字转语音引擎。
- 熄屏盯盘时，在应用的 **设置 → 熄屏盯盘 · 电池设置** 中为 A 股盯盘关闭电池优化，并在系统通知设置中允许股票信号在锁屏显示。休市期间会释放 CPU 唤醒锁，开市后恢复轮询。
- Android 版使用应用私有存储。本机 Windows 安装目录探测、桌面通达信切股联动和 Windows 托盘仅适用于桌面版。

构建需 JDK 11 和 Android SDK Platform 34。设置 `JAVA_HOME` 和 `ANDROID_HOME` 后，在项目根目录运行以下命令。Gradle 首次运行需联网下载构建依赖及 [Chaquopy](https://chaquo.com/chaquopy/doc/current/android.html) Python 运行时，生成的是供直接安装测试的调试签名 APK。

```powershell
.\build-android.ps1 -Lint
```

也可用 `-Gradle` 指定本机已安装的 Gradle 7.5 或 7.5.1 可执行文件。

### 运行发布版

1. 在 64 位 Windows 10 或 11 上，打开 `dist` 下对应的发布目录，双击 `A股盯盘.exe`。程序内置 Python、Tk、指标公式和股票目录。
2. 在「盯盘设置」中添加股票，或点击「导入通达信自选」。程序会自动查找通达信。也可点击「设置通达信目录」，选择包含 `T0002/blocknew/ZXG.blk` 的安装根目录。重复导入会保留已有股票的备注和启停状态。
3. 在「信号」页勾选所需信号。在「盯盘设置」页设置轮询间隔和提醒方式，再点击「开始盯盘」。可用「测试弹窗」检查提醒设置。「日志」可查看最近 72 小时的记录。
4. 点击股票代码或名称可打开大单雷达。雷达需要 Microsoft Edge WebView2 Runtime。公开行情、雷达查询及目录外的股票检索需要联网。

Windows 数据目录为 `D:\AShareWatch`，可通过「打开数据目录」查看。从旧版升级时，先完整退出旧版。新目录尚未建立时，新版首次启动会从原用户目录复制设置、盯盘列表和历史记录。请确认 D 盘存在且当前用户可以写入该目录。

在「盯盘设置」勾选「开机自动启动」，应用会在当前 Windows 用户登录后打开。移动 EXE 后，可在新位置启动应用并重新勾选以更新启动路径。

### 导入公式

在「信号」页点击「导入日线」或「导入分时」，然后选择后缀为 `.txt` 的公式文件。表格列出信号、来源文件和周期。导入器识别文字、图标、柱线和命名条件，支持的信号默认启用。使用了当前行情缺少的数据或不受支持函数的条件会在导入时列出。导入内容保存在应用设置中。内置信号可取消勾选，导入信号还可逐条删除。

### 运行源码版

在项目根目录打开 PowerShell，使用带 Tkinter 的 64 位 Python 3.13。也可以在同一 Python 环境装好依赖后双击 `start.cmd`。

```powershell
py -3.13 -m pip install -r requirements.txt
py -3.13 app.py
```



## 验证

在本目录运行：

```powershell
python -m compileall -q app.py windows_shell.py daily.py engine.py market_http.py public_market.py history_store.py stock_search.py stock_picker.py app_paths.py runtime_check.py tests
python -m unittest discover -s tests -v
python tests/smoke_ui.py
python tests/smoke_element_ui.py
python tests/smoke_element_checkbox.py
python tests/smoke_layout.py
python tests/smoke_tray.py
python tests/smoke_history.py
python tests/smoke_history_search.py
python tests/smoke_sources.py
python tests/smoke_stock_search.py
python tests/smoke_stock_columns.py
python tests/smoke_sparkline.py
python tests/smoke_select_all.py
python tests/smoke_window_size.py
python tests/smoke_radar.py
python tests/smoke_daily.py
python tests/smoke_refresh.py
python tests/smoke_baidu.py
```

## 打包方式

使用带 Tkinter 的 64 位 Python 3.13。本项目发布包使用 Python 3.13.17 构建。在项目根目录运行以下 PowerShell 命令。

```powershell
py -3.13 -m venv .build-venv313
.\.build-venv313\Scripts\python.exe -m pip install -r requirements-build.txt
.\build.cmd
.\.build-venv313\Scripts\python.exe tests/smoke_exe.py
```

本机的 `build.cmd` 从 `.build\<计算机名>-affinity.txt` 读取已验证的能效核心掩码，应用于构建进程和生成的 EXE。没有此文件时使用默认处理器调度。也可以在同一台电脑上显式指定掩码。其他机器的逻辑核心编号可能不同。

```powershell
.\build.cmd --cpu-affinity 0xffff0000
```

每次打包新建当前时间命名的目录，输出为 `dist/YYYYMMDD-HHMMSS/A股盯盘.exe`，例如 `dist/20261118-153000/A股盯盘.exe`。程序名始终为 `A股盯盘.exe`；同秒重复导出时目录追加 `-2`、`-3` 等序号，保留此前导出的版本。同目录的 `build-manifest.json` 记录构建时间、文件大小、SHA-256、构建版本和内置雷达页面的 SHA-256。`smoke_exe.py` 默认验证最新成功打包的版本，也可通过 `--exe <路径>` 指定。内置公式位于源码的 `resources/formulas`，修改它们后重新构建即可更新内置版本。

`smoke_exe.py` 只复制 EXE 到临时目录，使用空用户目录、无效的 Python/Tcl 环境变量和仅含系统目录的 PATH 运行，检查内置运行库、公式、缓存股票检索、公开行情适配、并行轮询、日志持久化、配置及 Windows 通知。随后实际移动 EXE 到项目磁盘上的中文及空格目录，移除原临时位置的 EXE，再次检查内嵌图标及运行图标。详细报告保存在 `.test-output/frozen-report.json`。

该隔离测试还会从单个 EXE 打开真实 WebView2 窗口，用确定的接口样本检查内置 HTML 渲染、代码自动填入、原查询按钮只触发一次、成交解析、调整尺寸、最大化／最小化保护和再次启动后的尺寸恢复，并核对页面哈希与构建清单一致。它不依赖桌面 HTML，也不会修改真实用户的设置。

来源说明和 Apache 2.0 许可证位于 `resources/licenses`，会随 EXE 打包。
