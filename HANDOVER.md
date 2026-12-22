# 交接文档 — LiveDebug（嵌入式实时变量调试与 3D 姿态可视化）

> 本文记录 LiveDebug 的工程约定、64 项路线图和验证结果。当前 #30 已接入可选 Rust 扩展，性能数据与真机验证范围见[第 6 节](#rust-bench)。

---

## 1. 项目概况与当前位置

- **仓库目录**：`/home/oxide/live_debug_app`（远端：`https://github.com/Oxideeee/LiveDebug.git`）
- **版本与架构**：`v0.2.2`（已从早期的 Tkinter 单窗口原型全面演进为 **PySide6 + NumPy/SciPy + OpenGL** 多窗口桌面级调试工作区，已完整适配 **Linux** 与 **Windows 10/11 64-bit**）
- **当前代码基线**：`main`，#1–#8、#10–#13、#15–#18、#23、#24、#26 已完成。#30 已接入 Rust 核心，实验性 probe-rs 直连仍待真机验证。
- **默认运行与测试环境**：
  - 核心依赖（见 [pyproject.toml](pyproject.toml)）：`PySide6>=6.5`、`numpy>=1.24`、`scipy>=1.10`、`pyelftools>=0.30`；可选依赖 `[jlink]` 与 `[app]`（PyInstaller 打包）
  - 启动入口：`live_debug.app:main`（`python -m live_debug` 或安装后的 CLI 脚本，详见 [app.py](live_debug/app.py) 与 [pyproject.toml](pyproject.toml)）
  - 常用构建命令（见 [Makefile](Makefile)）：`make install`、`make install-jlink`、`make app`（`pyinstaller packaging/live_debug.spec`）、`make desktop`、`make uninstall-desktop`
  - 本机验证环境：`/home/oxide/anaconda3/bin/python3`（无头测试需加 `QT_QPA_PLATFORM=offscreen`）
  - 持久化配置版本：`build_initial_config()` 使用 `cfg_version=7`（含主题、采样与 `bg_*` 桌面背景及窗口画布透明度设置）

---

## 2. 项目专属开发、UI 与硬件规则（接手必守）

> 以下规则汇总自项目所有者在多轮开发迭代中确立的工程规范、UI/交互审美标准与嵌入式硬件底线，后续任何改动均需遵守：

### 2.1 文档联动与版本管理规则

1. **简体中文提交与及时推送（防遗漏）**：所有 Git commit message 统一使用**简体中文**精准描述修改内容；每次功能开发或修复并在本地测试通过后，按「`unittest` 全量通过 → 检查 `git status` → 核对 [AGENTS.md](AGENTS.md) 署名与 `git log -1 --format=full` → 推送 `origin/main`」闭环执行，不攒未推送改动。
2. **推送前联动更新双文档**：
   - 改动涉及安装方式、系统适配、启动命令、面向用户的说明或新增 AI 协作者时，推送前必须同步更新 [README.md](README.md) 与 [README_zh.md](README_zh.md)（保持中英双语同步完整，暂未适配的系统明确写「暂无」）；
   - 改动涉及功能实现、模块架构、技术坑位、性能优化或测试基准时，推送前必须同步更新本文档（[HANDOVER.md](HANDOVER.md)）。
3. **保护本地调试工程目录**：[project/](project) 与 `*.livedebug` 等本地个人调试工程（如 `UserCtl.livedebug`）已纳入 `.gitignore`，切勿强制暂存或提交到公共仓库。
4. **优先跨领域参考成熟开源项目并先征询意见**：面对新功能、交互/架构重设计、图标视觉或对外展示（README/GitHub 简介与标签等）改版时，优先调研不同领域高星开源项目的成熟范式并附可查证仓库网址，整理多套方案供用户挑选确认后再实施。

### 2.2 UI 视觉、文案与交互铁律

1. **Material Design 成套主题与低刺激观感**：
   - 配色严格遵循 Material Design 体系（参考项目主题预设，删除零散单独配色项、统一走成套主题）；
   - 主背景必须柔和低变化，桌面与浅色模式亮度克制，整体略暗于内容子窗口，绝不抢走波形和 3D 模型的视觉注意力。
2. **大圆角控件、同主题渐变毛玻璃与二次防重影模糊**：
   - 按钮及交互组件优先采用大圆角风格，减少生硬直角；
   - 侧栏、悬浮 HUD 胶囊、设置弹窗、右键面板统一采用**与当前主题色匹配的渐变染色透明毛玻璃**（禁止渐变到纯灰或纯黑）；
   - 下拉弹窗与二级悬浮菜单需叠加二次背景模糊遮罩，确保不透出底层文字导致重影。
3. **平滑动效与窗口/变量生命周期隔离**：
   - 窗口展开、贴靠、折叠、抽屉及弹窗均保持平滑缓动（禁止瞬移或僵硬跳变），同时保障动画与高刷采样不掉帧；
   - **全新启动与空白新建原则**：默认桌面仅保留核心波形窗，不从上次退出状态继承遗留窗口和旧变量；非预设打开新组件窗口时必须保持纯空白（如纯空白 3D 坐标网格），绝不自动塞入旧内容；
   - **窗口编号复用与设置确认隔离**：关闭窗口后新开窗口复用最小空闲序号 `1..N`（不无限递增）；设置选项修改须在点击「应用/确定」后再统一持久化与刷新界面；切换 ELF 时自动清理旧工程变量，同 ELF 重载时保留变量与历史。
4. **界面文案极简、专业化**：
   - 统一采用精准嵌入式/仪器术语（例如统一称「变量」而非「监视」），删除多余计数数字与冗余提示文案。

### 2.3 嵌入式调试语义与实机测试底线

1. **真实硬件语义与严格状态机（拒绝“假实现”）**：
   - **暂停（Pause）**：必须是真正的 MCU 内核级停机（如 `halt` / `restart` 配合时间基准无缝重锚定，或 Mock 时钟冻结），而非仅在上位机停读；
   - **启停状态机**：**停止**后仅冻结画面与统计、不断开探针连接；**运行**前先清零旧曲线/缓存与时钟基准再重启采集；**断开**时先恢复运行处于停核状态的 MCU，再释放探针并清空画布。
2. **真机高刷实测与探针释放原则**：
   - 涉及采样率、掉帧、跳拍、Waveform/3D 并发渲染卡顿或探针通讯的问题，必须结合真实目标板与探针在真实桌面（如 `DISPLAY=:1`）做 Profiling 和实物验证，不可仅以 Mock 通过代替；
   - 任何自动化/脚本真机验证结束后必须在 `finally` 中调用断开清理并确认无残留 `openocd` / `JLink` 占位进程。

---

## 3. 功能与优化路线图（#1–#64）

原 30 项中 19 项已完成，#30 已实现并进入验证阶段，其他 10 项待开发。新增 #31–#64 共 34 项，按方向单列。

### 原路线图（#1–#30）

> 对照此前整理的 30 项规划表，目前已彻底完成 **P0 全部 5 项（`#1`–`#5`）**、**P1 中的 `#6`、`#7`（含扩展拟合与频谱分析）、`#8`（示波器触发与后窗冻结）、`#10`、`#11`、`#12`、`#13`、`#15`、`#16`、`#17`**、**P2 独占特性 `#18`、`#23`** 以及 **P3 协议与探针扩展 `#24`、`#26`**；并在路线图之外额外完成了**多窗口桌面工作区、3D 姿态渲染加速与异步加载、整体帧率深度优化、自定义桌面背景与毛玻璃实时透视同步、完整采集生命周期与全新启动/切换 ELF 隔离、启动自动检查更新、Windows 10/11 全链路适配与图形安装向导**。

|     编号     | 类别      | 功能 / 优化项                                                  |          状态          | 说明与对应 Commit / 模块                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| :-----------: | :-------- | :------------------------------------------------------------- | :---------------------: | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **#1** | 采样引擎  | 连续地址块合并读 + 32 位对齐                                   |    **已完成**    | `ReadRegion` + `coalesce_read_regions` + `JLinkBackend` `ReadMemEx`（`89e2647`）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| **#2** | 采样引擎  | 接入 `JLINK_HSS_*` 硬件高速采样                              |    **已完成**    | 探针支持时启用硬件缓冲批量回传，不支持自动回退 `#1`（`89e2647`）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| **#3** | 采样引擎  | 突破 1 ms 周期限制 + 真实采样率/丢帧监控                       |    **已完成**    | 支持目标 Hz / 亚毫秒周期 pacing，记录精确采样时间戳与真实速率监控（`89e2647`）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| **#4** | 波形渲染  | 连续 NumPy 存储 + `O(log N)` 二分切窗 + 向量化极值抽稀       |    **已完成**    | `WatchItem` 环形缓冲+归档+多级 Min/Max 金字塔，`decimate_watch_item`（`2ea6572`、`b6aefbf`、`016e58e`）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| **#5** | 历史精度  | 无损原始采样导出与历史缓存策略修复                             |    **已完成**    | CSV/历史保留完整原始时间戳与全精度浮点；标尺高精度自适应 `fmt_dt_interval`（`2ea6572`）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| **#6** | 波形分析  | 多子图分栏（1–4 图联动）+ 单通道归一化（0–1）                |    **已完成**    | 支持 1–4 联动子图、加减快捷按钮、空画布多子图网格预览与右键子图管理（`512670b`、`8ed4c4e`）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| **#7** | 波形分析  | A/B 双标尺区间测量 & 统计栏                                    | **已完成 + 扩展** | 支持 `Δt`、`1/Δt Hz`、`B - A`、`RMS/均值/峰峰值`（`dd4625c`）；并扩展了 **8 模型时间函数拟合** `CurveFitDialog`（`89dac4f`、`3510dcc`）与 **A/B 区间频谱分析** `IntervalSpectrumDialog`（`dff3474`）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| **#8** | 波形分析  | 示波器 Trigger 触发与 Pre-Trigger 预触发冻结                   |    **已完成**    | [trigger.py](live_debug/trigger.py) `TriggerConfig`/`compile_trigger`/`TriggerEngine`（上升沿/下降沿/高电平/低电平/安全条件表达式状态机，单次/正常模式，前窗占比+后窗时长）；[qt_trigger.py](live_debug/qt_trigger.py) 非模态 `TriggerDialog`；[qt_wave.py](live_debug/qt_wave.py) `set_trigger_marker`/`_trigger_view` 橙色 `⚡T` 触发零点叠加与自动取景（拖拽/缩放即释放取景锁定）；[qt_app.py](live_debug/qt_app.py) 顶栏 `⚡ 触发`、`Ctrl+T`、命令面板三项、命中后自动暂停 MCU 冻结现场并在恢复运行后按模式清标记或自动重新武装（见 [5.11](#trigger-engine)） |
| **#9** | 波形分析  | 虚拟数学通道（Math Channels）                                  |    **未开始**    | 计划支持上位机公式派生曲线（如 `a - b`、`atan2(y, x)`、`sqrt(id^2+iq^2)` 等）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| **#10** | 波形分析  | 实时 FFT 频谱图 + XY 相平面图                                  |    **已完成**    | `FFTView`（多高点自动居中、手动频段）与 `XYPlotView`（支持变量索引直接选通道）（`928e71e`、`def447f`、`54d06a1`）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| **#11** | 符号内存  | 多级指针解引用（Pointer Chasing）                              |    **已完成**    | [elfsyms.py](live_debug/elfsyms.py) 环保护解析 `DW_TAG_pointer_type`；[core.py](live_debug/core.py) 展开 `p->m`/`*p`/`**pp`/`p[i]`；[qt_app.py](live_debug/qt_app.py) 每周期 `resolve_pointer_var_addr` 安全防野指针 + 合并读动态地址，自动退/复 HSS                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| **#12** | 符号内存  | 位域（Bitfield）& 枚举名（Enum）解码                           |    **已完成**    | [elfsyms.py](live_debug/elfsyms.py) 解析 `DW_TAG_enumeration_type` 与 DWARF2–5 位域偏移；[backend.py](live_debug/backend.py) 符号扩展解包与 `apply_bitfield_write` RMW 安全写回；[qt_hud.py](live_debug/qt_hud.py) 右键快选枚举                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| **#13** | 符号内存  | 多进制与特殊格式显示（Hex / Bin / ASCII / Q-format）           |    **已完成**    | [backend.py](live_debug/backend.py) `format_var_values` / `parse_formatted_value`；[core.py](live_debug/core.py) `WatchItem.set_display_format` 无损保留原始值并缩放曲线；HUD / 历史表 / 写回全链路联动                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| **#14** | 调参交互  | 安全调参面板（滑块 / `+/-` 步进 / Toggle / 硬限幅）          |    **未开始**    | 替代双击文本改写，支持上下限保护与参数回滚                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| **#15** | 底层调试  | 内核控制（Halt / Run / Reset）+ HardFault 诊断                 |    **已完成**    | **1) Halt / Resume**：`jlink.halt()`/`restart()` 与 Mock 仿真时钟冻结无缝续采（`0e5b941`）；**2) Reset (Run / Halt)**：[backend.py](live_debug/backend.py) `JLinkBackend.reset_core` / `MockBackend.reset_core` 与 [qt_app.py](live_debug/qt_app.py) 顶栏 `复位 ▾`；**3) HardFault 一键诊断**：[backend.py](live_debug/backend.py) `read_fault_context` 瞬停读取 Cortex-M 别名寄存器 + SCB `0xE000ED00..0xE000ED3F` + `EXC_RETURN`/`MSP`/`PSP`/FPU/`STKALIGN` 自动展开栈帧（健康则自动恢复）、[elfsyms.py](live_debug/elfsyms.py) `CodeResolver` 函数符号与 DWARF2–5 `.debug_line` 行表反解、[fault.py](live_debug/fault.py) 异常解码与建议生成、[qt_dialogs.py](live_debug/qt_dialogs.py) `FaultDiagnosisDialog` 三标签页诊断弹窗与 Mock 故障模拟场景 |
| **#16** | 底层调试  | CMSIS-SVD 外设寄存器视图 & 原始 Memory Hex Dump                |    **已完成**    | [svd.py](live_debug/svd.py) 完整 XML 解析（`derivedFrom`、`<dim>` 数组与簇、3 种位域语法、`readAction` 标识与 `build_mock_svd_device()`）；[qt_mem_svd.py](live_debug/qt_mem_svd.py) `SvdPeripheralView`（逐寄存器安全读、跳过 `WO`/`readAction` 副作用寄存器、RMW 写回、跳转到内存）与 `MemoryHexView`（`8/16/32-bit` LE、`128B–4KB` 分页、符号/`*ptr` 定位、变动字节高亮、原地写入、`.bin`/`.txt` 导出）；[backend.py](live_debug/backend.py) Mock 外设模型（`RCC`/`GPIOA`/`TIM1`/`USART1`）与重叠写入修复；[qt_hud.py](live_debug/qt_hud.py)/[qt_app.py](live_debug/qt_app.py) HUD 右键直达内存视图                                                                                                                                                               |
| **#17** | 工程效率  | ELF 自动监听热重载 + 多工程 Profile + 离线回放                 |    **已完成**    | **1) ELF 自动热重载**：[core.py](live_debug/core.py) `refine_vars_with_dwarf` 与 [qt_app.py](live_debug/qt_app.py) 防抖监听 `_poll_elf_watch`/`reload_elf_symbols`，重编译后按变量名无缝迁移动态观测地址及结构体/指针偏移并保留样本历史与显示格式，符号移除时设 `_missing_sym` 自动避开脏地址读取；**2) 便携多工程 `.livedebug`**：`save_project_file`/`load_project_file` 相对路径序列化 `.elf`/`.svd`/`.3mf`，[qt_dialogs.py](live_debug/qt_dialogs.py) `TargetPopover`、`SettingsDialog` 与 `+` 菜单提供打开/保存/最近工程/`--project` 启动及 HUD 展开树恢复；**3) CSV 离线回放**：`import_watch_csv` + 三端入口 + `_offline` 全视图时光机回放（`07d7632`）                                                                                    |
| **#18** | 独家壁垒  | 波形 ↔ 3D 姿态「时间轴双向同步回放（时光机）」                |    **已完成**    | [core.py](live_debug/core.py) 精确历史取值与轨迹切片 `values_at`/`watch_time_bounds`/`trail_points_at`；[qt_app.py](live_debug/qt_app.py) 暂停/停止自动弹出全局回放栏、恢复/运行自动收起（顶栏 `make_play_icon`/`make_pause_icon`/`make_step_icon` 矢量胶囊控制与单「收起」键）；[qt_wave.py](live_debug/qt_wave.py) `⏱` 游标与 `Alt+左键`/中键菜单同步拖放；[qt_pose.py](live_debug/qt_pose.py) 历史轨迹点悬停时间戳徽章与点击/`Alt+左键`反向定位波形；[qt_plots.py](live_debug/qt_plots.py) XY 相图回放游标点与 HUD 同步读数                                                                                                                                                                                                                                                       |
| **#19** | 独家壁垒  | 免 ROS「URDF 多连杆关节树」DWARF 直驱数字孪生                  |    **未开始**    | 扩展 [qt_pose.py](live_debug/qt_pose.py) 多关节运动学链                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| **#20** | 独家壁垒  | 3D 目标幽灵对照体 + 物理矢量动态箭头                           |    **未开始**    | 扩展 [qt_pose.py](live_debug/qt_pose.py) 半透明幽灵体与力/推力箭头渲染                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| **#21** | 独家壁垒  | 控制回路阶跃自动评测 + 幽灵对比曲线（Tuning Studio）           |    **未开始**    | 结合写入与 [qt_wave.py](live_debug/qt_wave.py) 自动计算上升时间/超调量/稳态误差及历史幽灵对比                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| **#22** | 独家壁垒  | 异常黑匣子 + Fault 自动写保护停机 + 一键诊断报告               |    **未开始**    | 依赖 `#8` 触发器 + `#10` FFT + `#15` Fault 捕获                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| **#23** | 协同生态  | DWARF 源码行直达 + 本地 AI / MCP 调试与闭环控制接口          |    **已完成**    | **1) DWARF 变量定义位置**：[elfsyms.py](live_debug/elfsyms.py) 提取 `DW_AT_decl_file`/`DW_AT_decl_line`（结合 `DW_AT_comp_dir` 归一化与 `specification`/`abstract_origin` 回溯），`TypeNode`/`Var` 传递、`SymbolPaletteDialog` 悬浮提示展示源码位置；**2) 双支持闭环引擎**：[ai_engine.py](live_debug/ai_engine.py) 内建 `sine`/`square`/`triangle`/`step`/`chirp`/`const`、AST 白名单安全 `expr`、矩阵 `lqr` 与 `.json`/`.npz` 多层 `mlp`，并支持外部 PyTorch/ONNX 进程通过单次往返 `/controller/step` 注册 `ExternalPolicyBinding`；**3) 本地 HTTP + MCP 双模网桥**：[ai_bridge.py](live_debug/ai_bridge.py)（仅监听 `127.0.0.1`）与 [mcp.py](live_debug/mcp.py) 零依赖 stdio 网桥提供 18 个 `ld_*` 工具（读态/符号/FFT统计/SVD/HardFault/RTT/界面与3D编排/变量改写/注入与策略）；**4) 方案 X 安全体制**：默认只读+`shadow` 虚拟曲线（`ai.*`/`nn.*`），显式解锁「允许 AI 写入目标内存」后开放写入，配 `[min,max]` 硬限幅、看门狗超时自动降级与一键急停；**5) 4 卡片接口窗**：[qt_ai_dialog.py](live_debug/qt_ai_dialog.py) `AiBridgeDialog` |
| **#24** | 探针/协议 | 接入 SEGGER RTT 双向日志 & 高速二进制帧流                      |    **已完成**    | 双栈全探针方案落地（`rtt.py` + `qt_rtt.py`）：1) **`JLinkRttTransport`**：复用 `JLinkBackend` 硬件原生 `JLINK_RTTERMINAL_*`；2) **`SwdRttTransport`**：通过任意探针 `read/write` 直接扫描/解析 `_SEGGER_RTT` 控制块与环形 `WrOff`/`RdOff` 指针（兼容 `ST-Link` / `CMSIS-DAP` / `OpenOCD` / `pyOCD` / `probe-rs` / `MockBackend`）；3) 工作区 `RTT 终端` 子窗提供 ANSI 16/256/RGB 彩色渲染、关键字过滤、上下行命令行历史与 HEX 发送，以及 **JustFloat** / **Fixed** 二进制帧流自动解码成 `rtt.ch*` 虚拟通道直入波形/FFT/XY/时光机                                                                                                                                                                                                       |
| **#25** | 探针/协议 | 接入 SWO / ITM 硬件追踪（Trace Viewer）                        |    **未开始**    | 启用 `pylink` `swo_*` 接口                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| **#26** | 探针/协议 | 多探针扩展（`probe-rs` / CMSIS-DAP / ST-Link / OpenOCD）     |    **已完成**    | [probes.py](live_debug/probes.py)：支持 `SEGGER J-Link`、`CMSIS-DAP`、`ST-Link`、`probe-rs`、`OpenOCD`（Tcl RPC 批量 `read_memory` 与 0.11 `mdw`/`mdb` 回退）、`pyOCD` 与远程 `GDB Server`（RLE / `NoAck` / `target.xml`），内建 Cortex-M CoreDebug 兜底支持 `Attach`/`Reset`/HardFault 诊断，并在 [qt_dialogs.py](live_debug/qt_dialogs.py) `TargetPopover` 提供一键「扫描」与驱动智能路由                                                                                                                                                                                                                                                                                                                                                                            |
| **#27** | 探针/协议 | 接入 `XRDAP` 后端（`xrdap-ffi`）支持高采与真无线           |    **未开始**    | 绑定 `xrdap-ffi` 与硬件探针                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| **#28** | 探针/协议 | 串口 / CAN / TCP / UDP 流式协议后端                            |    **未开始**    | 新增流式协议后端                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| **#29** | 固件配合  | 可选固件侧环形录制器（Recorder `c/h` 模块）                  |    **未开始**    | 面向无 SWO 芯片或电流环的超高速本地录制读出                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| **#30** | 底层重构 | 采集与计算内核下沉 Rust（PyO3、gimli、probe-rs） | **已实现，部分验证待补** | ELF/DWARF、采样解码和波形抽稀已实测。可选 probe-rs 直连仅离线验证，见第 6 节。 |

### 扩展路线图（#31–#64）

以下 34 项均为待开发建议。★ 表示优先推荐，编号用于追踪需求，实施顺序见第 7 节。长期方向是联通 LiveDebug、HeavyEngineer_RUA 和 MuJoCo，将实机观测、仿真对照、控制分析与经授权的实验放在同一工作区。

| 编号 | 方向 | 功能 | 预期能力 |
| --- | --- | --- | --- |
| #31 ★ | 波形分析 | 波特图与系统辨识 | 对输入与反馈做扫频分析，估计幅频和相频响应。 |
| #32 | 波形分析 | 时频瀑布图 | 展示频谱随时间的变化，定位机械振动。 |
| #33 ★ | 波形分析 | 信号延迟分析 | 估算目标与反馈的时延和相关性。 |
| #34 | 波形分析 | 在线数字滤波器设计 | 配置低通、高通和陷波器，对照滤波前后的波形。 |
| #35 | 波形分析 | 状态机时间轴 | 展示枚举跳转、各状态驻留时间及事件顺序。 |
| #36 | 波形分析 | 多次实验叠加 | 对齐多组历史数据的时间轴并叠加比较。 |
| #37 ★ | 控制与电机 | PID 自动整定 | 基于实验数据推荐 PID 参数。 |
| #38 ★ | 控制与电机 | FOC 分析面板 | 展示 Clarke/Park 变换、电流矢量和 d/q 轴分量。 |
| #39 | 控制与电机 | 电机参数辨识 | 估计电阻、电感、转动惯量与摩擦系数。 |
| #40 | 控制与电机 | 控制器参数版本管理 | 保存参数组及对应实验结果，支持比较和回滚。 |
| #41 | 控制与电机 | 卡尔曼滤波分析 | 对比原始量、预测值、融合值与残差。 |
| #42 | 控制与电机 | 在线算法原型验证 | 在上位机运行控制算法，与 MCU 的实际输出对比。 |
| #43 ★ | 机器人 | 多板同步调试 | 同时连接底盘、云台和机械臂等主控，对齐采样时间。 |
| #44 ★ | 机器人 | 机械臂运动学分析 | 分析正逆运动学、末端轨迹、工作空间与奇异点。 |
| #45 | 机器人 | 实时坐标系可视化 | 显示各关节坐标系和坐标变换关系。 |
| #46 | 机器人 | 轨迹跟踪精度评估 | 对照目标和实测轨迹，统计位置及姿态误差。 |
| #47 ★ | 机器人 | MuJoCo 仿真联动 | 同步仿真与实机的机器人状态。 |
| #48 | 机器人 | 碰撞与关节限位预警 | 检测模型干涉、关节越界和危险姿态。 |
| #49 | 机器人 | 相机画面同步 | 在统一时间轴上回放视频、波形和 3D 模型。 |
| #50 ★ | 底层调试 | FreeRTOS 任务监视 | 查看任务状态、优先级、栈余量和 CPU 占用率。 |
| #51 ★ | 底层调试 | 中断与任务时序分析 | 显示中断嵌套、任务抢占及执行耗时。 |
| #52 | 底层调试 | ELF 与固件一致性检测 | 核对版本或可读固件片段，预防符号地址错配。 |
| #53 | 底层调试 | CAN 总线分析器 | 基于 #28 解码 DBC、统计总线负载和诊断节点掉线。 |
| #54 | 底层调试 | 内存使用分析 | 展示堆栈布局、内存变化，提供栈溢出预警。 |
| #55 | 底层调试 | 固件烧录管理 | 串联编译、烧录、复位和 ELF 重载。 |
| #56 | 底层调试 | 调试操作记录 | 记录变量修改、寄存器写入及操作时间。 |
| #57 ★ | AI 与 RUA | AI 自动故障分析 | 结合源码、波形、寄存器与历史记录定位异常。 |
| #58 ★ | AI 与 RUA | AI 自动调参 | 在明确授权的参数范围内运行实验、评估并迭代。 |
| #59 | AI 与 RUA | AI 实验编排 | 从自然语言生成多步测试与分析流程。 |
| #60 ★ | AI 与 RUA | 神经网络策略对比 | 用相同历史输入比较各版本输出与推理耗时。 |
| #61 | AI 与 RUA | 强化学习数据集采集 | 记录观测、动作和奖励等训练数据。 |
| #62 | AI 与 RUA | Sim2Real 差异分析 | 量化仿真和实机的动态响应差异。 |
| #63 | AI 与 RUA | 自动化回归测试 | 固件更新后自动检验控制精度与性能退化。 |
| #64 ★ | AI 与 RUA | RUA 实验工作区 | 集成视觉、机器人状态、AI 决策与实测执行反馈。 |

### 路线图之外已完成的重要工作

1. **桌面多窗口工作区重构**（`928e71e`、`def447f`、`54d06a1`）：从固定分栏升级为 `WorkspaceStage` + `WorkspaceSubWindow` 桌面系统，支持顶部窗口总栏、8 向拖放缩放、屏幕边缘贴靠分屏、几何动效、空白 3D 窗口、`TargetPopover` 目标工作区预设，以及 `HudWatchOverlay` 浮动观察胶囊（拖拽排序、行内写入、姿态绑定）。
2. **整体渲染帧率深度优化**（`b6aefbf`、`2339a86`、`016e58e`、`b3589c2`、`c204d8d`）：
   - 波形从 `QPainterPath` 切换至 `QLineF` 批量绘制，并新增 OpenGL GLSL 4x MSAA 实例化渲染 `_GLWaveRenderer`；
   - 修复采样线程 GIL 自旋饥饿、消除冗余双重毛玻璃截图与 `O(N)` 表格重建；
   - 3D 模型改为多进程异步解析与 `.npz` 磁盘缓存、`O(N)` 顶点聚类抽稀、单次合批渲染，并修复暂停时历史轨迹迁移异常；
   - 整体降低浅色模式与桌面毛玻璃过度亮度，统一 Material 3 视觉体系。
3. **主背景无条纹渲染与自定义背景设置 + 采集生命周期重塑**（`0e5b941`）：
   - 解决深色放射渐变 8-bit 色阶条纹问题，引入向量化 `float32` + 交错梯度噪声（IGN）抖动算法；
   - 在设置中新增 **「桌面背景」第 3 标签页**（图片导入、cover/contain/stretch/center 适应模式、模糊半径 `0–40 px`、背景透明与暗角蒙版、`bg_win_opacity` 子窗画布透明）；
   - 彻底理顺采集按钮状态机与 MCU 内核级暂停语义。
4. **启动自动检查更新、Windows 10/11 适配与图形安装向导**（`6129138`、`3899003`、`c30b9e9`）：
   - 新增 [updater.py](live_debug/updater.py) 与 `UpdateDialog`，启动静默检查 `Oxideeee/LiveDebug` 更新，最新版不弹窗、发现新版支持一键升级/跳过，并兼容旧个人/旧组织地址迁移及 GitHub API 限流降级；
   - Windows 适配注册表/多盘符/PATH/STM32CubeIDE J-Link DLL 搜索、64/32 位位数误配提示、`%APPDATA%` 配置路径、高分屏/`OpenGL` 安全回退与不截断 `show_message_box`；
   - 提供零依赖 PowerShell WinForms 安装器 [installer/Install-LiveDebug.ps1](installer/Install-LiveDebug.ps1)、[Install-LiveDebug.bat](Install-LiveDebug.bat)、跨平台 [install_wizard.py](install_wizard.py) 与 Inno Setup 脚本 [packaging/windows_installer.iss](packaging/windows_installer.iss)。
5. **全新启动隔离、交互修复、毛玻璃实时透视同步与全链路流畅动效**（`4bff7c5`、`c37d651`）：
   - 启动/退出不继承上次遗留窗口与旧变量，切换 ELF 自动清理旧观测并在同工程保留变量；
   - 窗口编号 `1..N` 复用已关闭最小空闲序号；设置修改统一点击「应用/确定」才写入持久化并刷新；
   - `BackdropRefreshWatcher` + `backdrop_sig()` 在移动波浪下动态同步毛玻璃背景，`DialogOpenAnimator` 为全部弹窗增加 `OutCubic` 渐显动效；
   - 修复 HUD 内联改值框左移覆盖变量名/窗口标签及底字透出（[qt_hud.py](live_debug/qt_hud.py) `_inline_edit_rect` + `retainSizeWhenHidden`）；
   - 优化动画期间每帧缓存/FBO/NumPy 渐变重建（[qt_theme.py](live_debug/qt_theme.py) LRU 缓存淘汰、`paint_cached_canvas_frame`、抽屉单次毛玻璃切片复用、单驱动 `QVariantAnimation` 与轻量过渡底图），显著降低掉帧。
6. **高刷采集节拍稳定性与 DAPLink / J-Link 全链路调优**（`e9bf55e`–`1ca5c5f`）：
   - OpenOCD 子进程防 `stdout` 管道写满卡死、零拷贝 `eval_raw`、`_ld_p` 6 字节裸过程缓存与 `PollPacer` 闭环追赶/自适应休眠补偿；
   - 波形局部叠层曝光复用 `_frame_pix` 避免 30 Hz HUD 触发 80+ FPS 冗余 OpenGL 读回；
   - 修复 `JLinkBackend.connect()` 后 `pylink` 重置时钟至 `2000 kHz` 的隐患，支持超限 HSS 动态旁路切换 SWD 并降低主/采线程 GIL 抢占，实物 `CMSIS-DAP` 与 `J-Link V9` 均达 `2000 Hz` 满频稳采。
7. **Windows 波形渲染加速与平台测试适配**（2026-12-21，`7f6eed6`，见 [5.9](#wave-raster) 与第 6 节）：新增 Rust 软件光栅器 `wave_raster`（预映射 + 多线程条带 + 预乘 RGBA8888，零拷贝 `QImage`）替代 Windows 上昂贵的离屏 GL FBO 回读；拆分静态网格缓存与动态坐标轴；过滤 app-wide `PopupPolishFilter` 热路径；修复 5 个测试文件的 Windows 平台兼容问题，全量 165 项在真实 Windows 平台通过。
8. **可用性/易用性层（引导面板 · 一键演示 · 命令面板 · 快捷键速查）**（2026-12-22，见 [5.10](#usability-layer) 与第 6 节）：新增 `live_debug/qt_studio.py`——空画布内嵌**欢迎引导面板**（纯函数布局 + 命中测试 + 自绘毛玻璃卡片，支持跳过）；4 个数据驱动的离线 **Mock 演示场景**（`foc` 电机 FOC 电流环 / `dsp` 混合信号与 FFT / `pose` 3D 姿态与欧拉角 / `waves` 经典测试波形），`Ctrl+Shift+D`、顶栏 `✦ 演示` 按钮或 `+` 菜单一键启动；**演示场景库** `DemoHubDialog`；覆盖 30+ 操作的 **命令面板** `CommandPaletteDialog`（`Ctrl+Shift+P`，多关键词过滤、↑↓ 选择、Enter 执行）；`F1` **快捷键与操作说明** `ShortcutsDialog`。
9. **示波器触发引擎 #8（触发设置 · 后窗冻结 · 触发零点）**（2026-12-22，见 [5.11](#trigger-engine) 与第 6 节）：新增 `live_debug/trigger.py`（`TriggerConfig`、`compile_trigger`、`TriggerEngine`、`condition_env`、`format_trigger_short/summary`）与 `live_debug/qt_trigger.py`（非模态 `TriggerDialog`），支持上升沿/下降沿/高电平/低电平/安全条件表达式（复用 `compile_safe_expr` 白名单）与单次/正常双模式；命中后继续采集后窗再自动冻结画面并暂停 MCU 内核，画布以橙色 `⚡T` 标出触发零点并自动取景；顶栏新增 `⚡ 触发` 状态按钮、`Ctrl+T` 快捷键、命令面板「触发设置 / 重新武装触发 / 解除触发」三项。

---

## 4. 代码库全貌与近期已修改文件清单

核心包与测试代码分别位于 `live_debug/` 和 `tests/`。Rust 扩展见 [native/src/](native/src/)，性能对照脚本见 [benchmarks/](benchmarks/)。

### 4.1 核心包模块地图（`live_debug/`）

| 文件                                                                                |  行数  | 核心职责与主要类/符号                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| :---------------------------------------------------------------------------------- | :----: | :---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [native.py](live_debug/native.py) | 45 | 可选扩展加载、API 检查和静态采样计划。 |
| [core.py](live_debug/core.py)                                                        |  3162  | 主题预设与配置持久化（`cfg_version=7`、`AppData`/`XDG` 兼容、含 `default_probe`/`default_probe_target`/`recent_svds`/`recent_projects`/`auto_reload_elf`/`adaptive_poll_pace`）；双环闭环节拍与自适应 `sleep` 过冲校准 `PollPacer`（`0.85 ms` 最小休眠门限，解耦跳拍遥测与 `max(15 ms, min(50 ms, 40 周期))` 追赶窗口）；DWARF 展开 `children_of`/`resolve_var` 与共用精炼 `refine_vars_with_dwarf`（保留 `decl_file`/`decl_line`）；`WatchItem`（含 `_offline`/`_missing_sym` 标记、环形+归档+金字塔+`set_display_format`）；`decimate_watch_item`；时光机历史查找 `values_at`/`watch_time_bounds`/`trail_points_at`；A/B 统计与 8 模型拟合；CSV 导出/导入与 `.livedebug` 便携工程读写 `save_project_file`/`load_project_file` |
| [backend.py](live_debug/backend.py)                                                  |  2299  | `Var`（含 `decl_file`/`decl_line`）、`resolve_pointer_var_addr`（动态防野指针）、`apply_bitfield_write`（RMW 安全写入）、`format_var_values`/`parse_formatted_value`（Dec/Hex/Bin/ASCII/Enum/Q15..Q31）；`ReadRegion`/`coalesce_read_regions`；`MockBackend`（含可重入 `_io_lock`、真实 32 位 `_SEGGER_RTT` 控制块与 Up0 ANSI 日志/Up1 JustFloat 3 通道流/Down0 命令回显、`demo_ptr`/`demo_state`/`demo_flags`/`demo_q15`、`trigger_mock_fault`/`reset_core` 与 `_seed_demo_peripherals()`）与 Windows/Linux `JLinkBackend`（HSS + `ReadMemEx` 缓存 + 线程安全 `rtt_start`/`rtt_stop`/`rtt_list_buffers`/`rtt_read`/`rtt_write` + 断连自动 `rtt_stop` + 重设 SWD 时钟/MMIO 保护/`halt_core`/`resume_core`/`reset_core`/`read_fault_context`）  |
| [probes.py](live_debug/probes.py)                                                    |  2836  | `#26` 多探针抽象与扩展层：`PROBE_DEFS` / `normalize_probe_id` / `create_probe_backend` / `discover_connected_probes`（融合 `pyocd`、`probe-rs list`、`ST-LINK_gdbserver -q`（带 `-cp` 与 `ST-LINK:<SN>`）与 Linux USB sysfs）；`_PipeTailDrainer` 持续管道排水；`OpenOCDTclClient`（零拷贝接收）+ `OpenOCDBackend`（`_ld_p` 6 字节裸调用、0.11 回退）；`GdbRspClient`（`NoAck`、RLE、`target.xml`）+ `GdbServerBackend` / `ProbeRsBackend` / `STLinkGdbServerBackend`（路由器首位兼健康自动恢复运行）/ `PyOCDBackend` / `MultiProbeRouterBackend` 与 `_CoreDebugMixin`                                                                                                                                  |
| [elfsyms.py](live_debug/elfsyms.py)                                                  |  797  | `Symbol`、`TypeNode`、`CodeLocation`、`CodeResolver`、`list_symbols`、`load_dwarf_types`（含 `(cu, die)` 环保护指针、DWARF2–5 Bitfield/Enum 与 `DW_AT_decl_file`/`DW_AT_decl_line` + `comp_dir` 归一化提取）、`load_dwarf_decl_locations`、`load_code_resolver`/`resolve_code_addresses`（`SHF_EXECINSTR` + Thumb 位掩码 + DWARF2–5 行号）、`infer_dtype`                                                                                                                                                                                                                                                                                                                                                                                           |
| [fault.py](live_debug/fault.py)                                                      |  520  | `#15` Cortex-M HardFault 一键诊断核心：`MOCK_FAULT_SCENARIOS`、`FaultFinding`、`FaultReport`、`analyze_fault_snapshot()`、`format_fault_report()`，解码 `HFSR`/`MMFSR`/`BFSR`/`UFSR`、`MMFAR`/`BFAR` 地址区段与邻近变量匹配、堆叠 `PC`/`LR` 及栈回溯候选地址源码定位                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| [rtt.py](live_debug/rtt.py)                                                          |  845  | `#24` SEGGER RTT 跨探针传输与协议层：`RttBufferDesc`/`RttControlBlock`/`parse_rtt_cb`/`scan_rtt_cb`/`resolve_rtt_symbol_addr`、`JLinkRttTransport`（原生 `JLINK_RTTERMINAL_*`）与 `SwdRttTransport`（跨探针环形队列绕回安全读写 + 写屏屏障顺序提交指针）、`create_rtt_transport`、`AnsiStyleState`/`parse_ansi_segments`（流式 16/256/RGB ANSI SGR 解码）、`RttStreamDecoder`（JustFloat 自动检测通道与半包重同步 + Fixed 定长多类型可选帧头解码）                                                                                                                                                                                                                                                                          |
| [svd.py](live_debug/svd.py)                                                          |  881  | 标准 CMSIS-SVD XML 解析器（`SvdDevice`/`SvdPeripheral`/`SvdRegister`/`SvdField`/`parse_svd_xml`/`load_svd_file`，支持 `derivedFrom`、`<dim>` 数组与簇、3 种位域语法、`readAction` 与枚举解码）、`discover_svd_files` 本机 STM32CubeIDE/Ozone 自动发现（跳过 `<256B` 内核占位符、按最近使用与芯片型号排序）、位域 RMW 编解码及内置 `build_mock_svd_device()`                                                                                                                                                                                                                                                                                                                                                                   |
| [mesh3mf.py](live_debug/mesh3mf.py)                                                  |  423  | 3MF/STL 解析、`O(N)` 顶点聚类抽稀、`.npz` 磁盘缓存                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| [ai_engine.py](live_debug/ai_engine.py)                                              |  595  | `#23` 闭环控制与遥测分析引擎：AST 白名单安全公式求值 `compile_safe_expr`/`eval_safe_expr`、硬限幅 `OutputMapping`、`InternalInjectorBinding`（`sine`/`square`/`triangle`/`step`/`chirp`/`const`/`lqr`/`expr`/`mlp` JSON/NPZ）、`ExternalPolicyBinding`、`ClosedLoopControllerHub`（看门狗降级与急停）及 FFT 波形统计 `summarize_watch_waveform` |
| [ai_bridge.py](live_debug/ai_bridge.py)                                              |  712  | `#23` 本地 HTTP + MCP 协议服务端：`AI_TOOL_SPECS`（18 个 `ld_*` 工具及别名规范化）、`build_schema_payload`、`build_mcp_config_snippet`、`build_ai_system_prompt`、`handle_mcp_jsonrpc` 与仅监听 `127.0.0.1` 的 `AiBridgeServer`（`/health`、`/schema`、`/state`、`/command`、`/controller/step`、`/mcp` Streamable-HTTP） |
| [ai_handlers.py](live_debug/ai_handlers.py)                                          |  1620 | `#23` 工具分发与外置策略快路径：`execute_ai_tool` 完整实现 18 个 `ld_*` 工具（DWARF 源码查询、波形统计/FFT、SVD 寄存器与 HardFault 诊断、RTT 读写、多窗口/Watch/波形/3D/XY/FFT 编排、方案 X 写入锁检查）与线程安全 `step_external_policy`（外部神经网络闭环单次往返写入+回采+虚拟通道入队） |
| [mcp.py](live_debug/mcp.py)                                                          |  182  | `#23` 零依赖 MCP `stdio` 网桥（`python -m live_debug.mcp --url http://127.0.0.1:8770`），同时兼容 NDJSON 与 `Content-Length` 帧并在离线时回退返回内置完整工具目录 |
| [qt_ai_dialog.py](live_debug/qt_ai_dialog.py)                                        |  559  | `#23` M3 透明毛玻璃 4 卡片「AI 调试接口」对话框：`AiBridgeDialog`（卡片 A 本地闭环脚本与一键影子正弦演示、卡片 B 127.0.0.1 端口启停/方案 X 写入解锁/急停按钮/MCP JSON 与启动命令复制/实时调用日志、卡片 C HTTP 脚本示例、卡片 D 动态系统提示词生成） |
| [qt_app.py](live_debug/qt_app.py)                                                    |  5309  | `LiveDebugMainWindow` 主控台：动态指针合并读 `_poll_dynamic_vars`、`PollPacer` 闭环追赶/GIL 优化/`>= 1000 Hz` 4 帧批入队、`#15` `复位▾`/`故障诊断`、`#16` SVD/Memory、`#17` CSV 导入/热重载/`.livedebug`、`#18` 时光机、`#23` AI 接口顶栏/`+` 入口、跨线程 `QEvent` 安全调度、`_poll_loop`/独立 50Hz 注入定时器与 `ai.*`/`nn.*` 虚拟流统一隔离、`#24` 工作区 `RTT 终端` 与 `_ingest_rtt_stream_frames`、`#26` 多探针 `create_probe_backend` 与共用 `_render_dirty_views` 帧率门控；可用性层：`run_demo` / `_open_demo_hub` / `_open_command_palette` / `_open_shortcuts_help` / `_welcome_should_show` / `_on_welcome_action` / `_refresh_welcome`、顶栏 `✦ 演示` 按钮与右键场景菜单、`Ctrl+Shift+D` / `Ctrl+Shift+P` / `F1` 快捷键；`#8` 触发：顶栏 `⚡ 触发`（`_sync_trigger_btn`）、`_open_trigger_dialog` / `apply_trigger` / `disarm_trigger` / `_rearm_trigger`、`_prepare_trigger_for_run`、`_drain_queue` 逐帧 `TriggerEngine.feed`、`_handle_trigger_fired`（命中自动暂停 MCU + 标记）、`_after_trigger_resume`、命令面板触发三项 |
| [qt_workspace.py](live_debug/qt_workspace.py)                                        |  1195  | `WorkspaceStage`（`WA_OpaquePaintEvent=True`、主题签名全同步 `backdrop_sig`、无残影 `_SnapPreviewOverlay`/`_TopSnapBar`、`_geom_anim_active`/`_bulk_anim_active` 快照过渡调度）与 `WorkspaceSubWindow`（壳体保持非不透明及分离时即时 `_restack_overlays()` 防止标题栏/边距残影）                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| [qt_wave.py](live_debug/qt_wave.py)                                                  |  2939  | `WaveView`、`WaveCanvasWidget`、OpenGL `_GLWaveRenderer`；1–4 联动子图、归一化、A/B 双标尺、时光机紫色 `⏱` 游标/`Alt+左键`拖放与中键菜单启动回放、动画过渡复用与同级 HUD/叠层局部重绘快速复用缓存帧 `_frame_pix`（`_explicit_dirty` + 局部脏区判断避免冗余 OpenGL 读回）、拟合/频谱叠加；空态欢迎面板绘制与鼠标命中（`welcome_allowed` / `on_welcome_action` / `_welcome_model` / `_welcome_layout` / `_welcome_hover`）；`#8` 触发叠加：`_trigger_view` / `trigger_marker_t` / `set_trigger_marker` / `clear_trigger_marker` / `_release_trigger_view`（橙色 `⚡T` 零点游标与自动取景，拖拽/缩放即释放取景锁定） |
| [qt_plots.py](live_debug/qt_plots.py)                                                |  1418  | `XYPlotView`（含时光机回放游标高亮与时间戳读数）、`FFTView`、`compute_fft_spectrum`、`extract_significant_peaks`、`compute_fft_auto_range`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| [qt_pose.py](live_debug/qt_pose.py)                                                  |  2173  | `PoseView`、`PoseCanvasWidget`；多进程模型加载、GPU OpenGL/CPU 回退 3D 渲染、轨迹跟踪、时光机历史轨迹切片渲染与鼠标悬停/点击反向定位波形，及平滑透视缓存                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| [qt_mem_svd.py](live_debug/qt_mem_svd.py)                                            |  1160  | `#16` 工作区组件：`SvdPeripheralView`（SVD 下拉自动发现/最近记录/导入、双行自适应工具栏、外设筛选、MMIO 逐寄存器安全读与 `WO`/`readAction` 跳过、1-bit 翻转/枚举/RMW 写入与差异高亮、跳转内存）与 `MemoryHexView`（双行工具栏、`8/16/32-bit` LE、`128B–4KB` 分页、符号/`*ptr` 跳转、ASCII 列、delta 高亮、双击写回与 `.bin`/`.txt` 导出）                                                                                                                                                                                                                                                                                                                                                                                        |
| [qt_rtt.py](live_debug/qt_rtt.py)                                                    |  906  | `#24` 工作区组件：`RttTerminalView`（M3 半透明画布 backdrop、控制块地址自动定位/SRAM 扫描、独立后台轮询线程与 UTF-8 增量解码防中文拆字节乱码、ANSI SGR 彩色日志视窗、关键字实时过滤、上下行历史命令/HEX/CRLF 发送、以及二进制帧流开关及实时 `Hz / KB/s` 速率展示）                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| [qt_hud.py](live_debug/qt_hud.py)                                                    |  1197  | `HudWatchOverlay` 悬浮观察胶囊（多级指针/结构体展开、`expanded_names`/`refresh_expanded_children`、缺失符号提示、`retainSizeWhenHidden` 防遮挡行内写入、底栏「导入/导出」入口、右键格式/枚举/3D 绑定/内存跳转、单驱动折叠动画）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| [qt_dialogs.py](live_debug/qt_dialogs.py)                                            |  3318  | `TargetPopover`（含 `#26` 多探针下拉选择/序列号地址、`扫描` 自动识别探针、`mock_chk` 双向同步、`adaptive_chk` 超限极速自适应开关，以及 `.livedebug` 工程档案、最近工程与 ELF 热重载）、`SymbolPaletteDialog`（含 DWARF 源码定义位置悬浮提示）、`HistoryDialog`、`SettingsDialog`、`CurveFitDialog`、`IntervalSpectrumDialog`、`FaultDiagnosisDialog`、`UpdateDialog`                                                                                                                                                                                                                                                                                                                                                                                         |
| [qt_theme.py](live_debug/qt_theme.py)                                                |  2321  | `build_qss`、M3 `QPalette`、`FrostedMenu`、`RightDrawerController`、`BackdropRefreshWatcher`、全链路 `_FROST_EPOCH`/同窗零递归安全 `_fast_copy_canvas_backdrop`（直接合成非画布子窗及侧栏而不触发 `grab()`）、自动换行防裁切 `show_message_box`、`make_pause_icon`/`make_play_icon`/`make_step_icon`、LRU 底图缓存与 `paint_cached_canvas_frame`、`weakref` 生命周期安全事件过滤；触发相关 QSS：`QPushButton#trigBtn`（`[trig="armed"/"fired"]`）、`QLabel#triggerState`、`QLabel#errorLabel`                                                                                                                                                                                                                                                                                                                                          |
| [trigger.py](live_debug/trigger.py)                                                  |   328  | `#8` 触发纯逻辑：`TriggerConfig`（`to_dict`/`from_dict` 清洗）、`TRIGGER_KINDS`（rising/falling/above/below/condition）、`TRIGGER_MODES`（single/normal）、`trigger_expr_ident`、`compile_trigger`（校验 + 条件表达式复用 `compile_safe_expr`）、`condition_env`、`format_trigger_short`/`format_trigger_summary`、`TriggerEvent`、`TriggerEngine`（IDLE/ARMED/HIT/FIRED 状态机、`arm`/`disarm`/`feed`/`post_progress`） |
| [qt_trigger.py](live_debug/qt_trigger.py)                                            |   355  | `#8` 非模态触发设置对话框 `TriggerDialog`：信号源（可编辑下拉）、触发类型、电平、条件表达式、前窗占比、后窗时长、单次/正常模式、实时状态卡与配置预览、错误提示、`收集 / 应用并武装 / 解除触发 / 关闭` 按钮、`refresh`/`refresh_state`/`collect`/`apply`/`disarm`/`sync_theme` |
| [qt_studio.py](live_debug/qt_studio.py)                                              |   721  | 可用性层：`DemoChannel` / `DemoScenario` / `DEMO_SCENARIOS`（`foc` / `dsp` / `pose` / `waves`）+ `get_demo_scenario`；欢迎面板纯函数 `welcome_layout` / `welcome_hit` / `welcome_point_in_panel` / `paint_welcome_panel`；`ScenarioCard` / `DemoHubDialog`（场景库）；`CommandItem` / `CommandPaletteDialog`（命令面板）；`SHORTCUT_ROWS` / `ShortcutsDialog`（快捷键速查，含 `Ctrl+T` 触发设置） |
| [updater.py](live_debug/updater.py)                                                  |  573  | GitHub Release/Commit 更新检测、Git/源码包自动升级、`git` 旧组织地址自动迁移、图标缓存覆盖刷新 `sync_installed_icons()` 与限流降级                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| [app.py](live_debug/app.py)                                                          |   76   | `LiveDebugApp` 兼容导出与 `main()` 入口封装                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| [filedialog_theme.py](live_debug/filedialog_theme.py)                                |  289  | 历史 Tk 风格化文件对话框（保留兼容；Qt 端统一使用 `ask_open_file` / `ask_save_file`）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| [\_\_init\_\_.py](live_debug/__init__.py) / [\_\_main\_\_.py](live_debug/__main__.py) | 19 / 6 | 版本号 `__version__ = "0.2.2"`、内置 `vendor/` 回退路径配置、`python -m live_debug` 入口                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |

### 4.2 自动化测试模块（`tests/`）

| 文件                                                                        | 行数 | 覆盖范围                                                                                                                                                                                                                                                                                                                                   |
| :-------------------------------------------------------------------------- | :--: | :----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [test_ai_bridge_and_mcp.py](tests/test_ai_bridge_and_mcp.py)             | 623  | `#23` GCC DWARF-4 `DW_AT_decl_file`/`line` 提取与 `SymbolPaletteDialog` 悬浮提示、AST 安全公式、LQR/`.npz` MLP/波形与 `[min,max]` 限幅、看门狗降级与急停、`AiBridgeServer` HTTP/MCP、`live_debug.mcp` `stdio` 帧兼容及离线回退，以及主窗端到端 `AiBridgeDialog`/方案 X 锁/外置神经网络闭环/SVD/Fault/3D 与多子图编排集成测试              |
| [test_backend.py](tests/test_backend.py)                                     |  78  | `pack`/`unpack`、Mock 后台读取与变量写入基础校验                                                                                                                                                                                                                                                                                       |
| [test_csv_import.py](tests/test_csv_import.py)                               | 204 | 离线 CSV/TSV 导入（`import_watch_csv` 往返向量重组、BOM/`gb18030`、单位与 Unix 时间戳、100 Hz 无时间列、Hex/Enum）及主窗时光机联动与 `_offline` 硬件防护                                                                                                                                                                             |
| [test_dwarf.py](tests/test_dwarf.py)                                         | 100 | DWARF 类型解析与结构体成员推导                                                                                                                                                                                                                                                                                                             |
| [test_filedialog.py](tests/test_filedialog.py)                               |  22  | 历史文件对话框基础校验                                                                                                                                                                                                                                                                                                                     |
| [test_mesh3mf.py](tests/test_mesh3mf.py)                                     | 129 | 3MF 解析与顶点聚类抽稀、缓存逻辑                                                                                                                                                                                                                                                                                                           |
| [test_multiprobes.py](tests/test_multiprobes.py)                             | 1153 | `#26` 多探针识别归一化/脚本映射、OpenOCD Tcl 0.12 批量与 `_ld_p` 6 字节裸过程缓存复用/失效及 0.11 `mdw`/`mdb` 回退、`GdbRspClient`（`NoAck`/RLE/`target.xml`+`xi:include`/`M` 写入/CoreDebug）、`PyOCDBackend`、`ProbeRsBackend`、路由失效转移、子进程管道排水/超时恢复、有界日志/队列防卡死及主窗实时采集与工程恢复 |
| [test_native_elf.py](tests/test_native_elf.py) | 117 | 原生与 Python 的 ELF、DWARF 2/4/5、递归类型及行表差分。 |
| [test_native_probe.py](tests/test_native_probe.py) | 121 | 直连路由、会话释放、批读和内核控制模拟。 |
| [test_native_sampling.py](tests/test_native_sampling.py) | 83 | 加载与禁用、整数精度、位域、短读和读计划切换。 |
| [test_native_wave.py](tests/test_native_wave.py) | 93 | 包络极值、归档、非连续视图及小窗口回退。 |
| [test_pose.py](tests/test_pose.py)                                           |  84  | 欧拉角/四元数矩阵转换与姿态绑定                                                                                                                                                                                                                                                                                                            |
| [test_project_and_elf_reload.py](tests/test_project_and_elf_reload.py)       | 409 | `#17` 真实 GCC DWARF-4 ELF 防抖自动热重载（地址搬迁、结构体成员偏移变化、缺失符号停止读取、恢复重新挂接）与 `.livedebug` 相对路径移植/Profile 切换集成测试                                                                                                                                                                             |
| [test_reset_and_hardfault.py](tests/test_reset_and_hardfault.py)             | 378 | `#15` 真实 GCC DWARF-4/DWARF-5 ELF 代码行号解析（含 Thumb 位掩码）、J-Link `Reset & Run`/`Reset & Halt`、`read_fault_context` 栈帧展开与健康自动恢复、全异常位解码、STM32 型号后缀归一化及失败释放 USB 句柄回归验证                                                                                                                |
| [test_rtt.py](tests/test_rtt.py)                                             | 350 | `#24` SEGGER RTT 控制块扫描与描述符解析、环形队列跨界绕回读写与满缓冲背压、ANSI SGR 增量解析、JustFloat 自动通道检测/半包重同步与 Fixed 帧头对齐解码、`JLinkRttTransport` 启停与断连清理、`MockBackend` RTT 指令回路及 `RttTerminalView` ↔ 主窗 `rtt.ch*` 虚拟流波形入图与 SWD 轮询隔离集成测试                                 |
| [test_sampling_engine.py](tests/test_sampling_engine.py)                     | 631 | 连续地址块合并读 `coalesce_read_regions`、HSS 描述符与 Mock 时钟暂停/恢复语义、`PollPacer` 休眠抖动/USB 1ms 帧惩罚与周期性 GUI 卡顿 (`6.5 ms`) 追赶恢复、Waveform 同级叠层局部曝光零 GL 重绘缓存校验、`JLinkBackend` 连线/复位重设 SWD 时钟、HSS 超限动态旁路切换 SWD 及 `adaptive_poll_pace` 全链路测试                         |
| [test_svd_and_mem.py](tests/test_svd_and_mem.py)                             | 554 | `#16` SVD 解析（`derivedFrom`/`<dim>`/`cluster`/3 种位域/`readAction`）、`discover_svd_files` 发现与匹配优先级、下拉切换与取消回滚、`SvdPeripheralView` MMIO 安全读与 RMW 写回、`MemoryHexView` 多位宽/delta 高亮/单元写回/`.bin`&`.txt` 导出，及主窗集成测试                                                          |
| [test_wave_history_perf.py](tests/test_wave_history_perf.py)                 | 318 | `WatchItem` 存储/归档/Min-Max 金字塔抽稀、CSV 无损导出与性能基准                                                                                                                                                                                                                                                                         |
| [test_symbols_formats_and_anims.py](tests/test_symbols_formats_and_anims.py) | 362 | GCC DWARF-4/2 真实 ELF 指针环/位域/枚举解析、动态指针追踪与防野指针、RMW 位域写入、多进制/Q15 曲线缩放及 `DialogOpenAnimator`                                                                                                                                                                                                            |
| [test_time_machine.py](tests/test_time_machine.py)                           | 250 | `#18` 时光机：向量历史查找、`px/py/pz` 与 `m4` 历史轨迹切片、Wave↔3D 姿态↔XY↔HUD 双向同步、暂停/停止自动弹出与恢复/收起及矢量图标校验                                                                                                                                                                                             |
| [test_studio_usability.py](tests/test_studio_usability.py)                   | 382 | 可用性层：欢迎面板布局/命中/绘制像素、演示场景数据完整性、`CommandItem` 多关键词匹配、`ScenarioCard` 点击信号、`ShortcutsDialog`；主窗集成：欢迎面板点击直达 Mock FOC 演示并采到样本、跳过引导与动作分发、`run_demo("dsp"/"pose")` 联动 FFT/3D 绑定、演示场景库 `choose`、命令面板过滤与执行（分屏/演示场景）、顶栏 `✦ 演示` 按钮 |
| [test_trigger.py](tests/test_trigger.py)                                     | 722 | `#8` 触发引擎：`TriggerConfig` 校验/清洗往返、条件表达式白名单拒绝注入、`TriggerEngine` 上升/下降沿/高电平/低电平/条件求值、首帧基准与缺源忽略、后窗采样 `hit→HIT→fired` 仅一次、`post=0` 立即触发、解除与重新武装、`condition_env`/`trigger_expr_ident`、摘要文案；`WaveCanvasWidget.set_trigger_marker` 取景与 `_release_trigger_view`/clear/reset 及非法值忽略；`TriggerDialog` 默认值/收集/应用/错误提示/解除/预载；主窗端到端 FOC 演示触发 → 自动暂停 MCU 与冻结画面 → 面板状态/日志/样本/取景，恢复后单次清标记与 normal 自动重新武装二次命中，命令面板触发三项、快捷键 `Ctrl+T`、新 demo 重置与断开清理 |
| [test_updater_and_windows.py](tests/test_updater_and_windows.py)             | 692 | 更新检测、Git/ZIP 升级路径安全、Windows 注册表/盘符 J-Link 查找、`APPDATA`/字体适配、PEP 639 构建配置、图标缓存同步与安装向导（含 Windows 直接 `pythonw.exe` 启动快捷方式、`qt_app.main()` 无控制台防护与启动错误日志）                                                                                                   |
| [test_ux_fixes.py](tests/test_ux_fixes.py)                                   | 477 | 全新启动、切换 ELF 清理、窗口序号复用、设置点击「应用」隔离与 12 主题切换实时同步、顶边分屏选框零残影、非画布子窗零递归 `grab()` 与最大化窗口壳体无残影、内联改值不重叠及动效快速通道                                                                                                                                                    |
| [test_qt_app.py](tests/test_qt_app.py)                                       | 2439 | 主窗口全流程 UI 测试：多子图/归一化、桌面工作区、XY/FFT 视图、A/B 标尺、8 模型拟合、区间频谱、自定义桌面背景与停核暂停                                                                                                                                                                                                                     |

### 4.3 近期核心 Commit 脉络

- **近期关键里程碑（`47f048c`–`00fe5c2`）**：

28. `47f048c`：ST-Link 全链路优化与三探针标准化真机基准测试——(1) 修复 [probes.py](live_debug/probes.py) `_parse_host_port` 将 6 位以上纯数字 USB 序列号误判为 `127.0.0.1:65535` 端口的 Bug；(2) 修复 `ST-LINK_gdbserver -q` 漏传 `-cp` 与未匹配 `ST-LINK:<SN>` 导致 ST-Link 克隆版序列号在 sysfs 退化成 `'w'` 的问题；(3) 将 `STLinkGdbServerBackend` 调至 `stlink` 路由首位（1ch `2498 -> 3554 Hz` +42%、连接 `0.56s -> 0.11s`、4ch `2000 Hz` 零跳拍），并修复 `ST-LINK_gdbserver` `Attach`/`monitor reset` 默认停核问题（健康目标自动 `resume_core()`、Fault 现场保留停机）；(4) 完成 `Horco CMSIS-DAP`、`ST-Link V2`、`SEGGER J-Link V9.70` 三探针标准化实测并将基准表写入双语 README 与交接文档
29. `1f57ec0`：完成 **`#24` SEGGER RTT 全探针双向日志与高速二进制帧流**——(1) 新增 [rtt.py](live_debug/rtt.py) 实现双栈 RTT 传输：`JLinkRttTransport`（原生 `JLINK_RTTERMINAL_*`）与通用 `SwdRttTransport`（通过任意探针 `read/write` 直接扫描/解析 `_SEGGER_RTT` 控制块与绕回环形指针，兼顾 `ST-Link` / `CMSIS-DAP` / `OpenOCD` / `pyOCD` / `probe-rs` / `MockBackend`）；(2) 内置增量 ANSI SGR 16/256/RGB 解析与 **JustFloat**（含动态通道检测与半包重同步）/ **Fixed** 定长二进制解码；(3) [backend.py](live_debug/backend.py) 扩充 `JLinkBackend` 线程安全 `rtt_*` 生命周期方法与断连自动停止，以及 `MockBackend` 完整模拟 `_SEGGER_RTT` 上下行/波形流；(4) 新增 [qt_rtt.py](live_debug/qt_rtt.py) `RttTerminalView` 并在 [qt_app.py](live_debug/qt_app.py) 接入工作区 `+ -> RTT 终端` 与 `rtt.ch*` 虚拟流通道（直入波形/FFT/XY/3D/HUD 且豁免 SWD RAM 轮询）；(5) 新增 [test_rtt.py](tests/test_rtt.py)（8 项全通过，全库 130 项回归通过）
30. `e0281f1`：修复 Windows 安装后双击桌面快捷方式无反应的问题——(1) [install_wizard.py](install_wizard.py) `_setup_windows_launchers` 将 `Launch-LiveDebug.vbs` 改为 `utf-16`（UTF-16LE BOM）编码并在 `LiveDebug.bat` 增加 `chcp 65001 >nul`，桌面/开始菜单 `.lnk` 改为通过 PowerShell `-EncodedCommand`（UTF-16LE Base64）创建且在存在 `pythonw.exe` 时直接指向 `pythonw.exe` 启动 `main.py`（绕过 `.vbs` 文件关联劫持/WSH 策略拦截及中文路径乱码）；同步更新 [Install-LiveDebug.ps1](installer/Install-LiveDebug.ps1) 安装后直接启动路径；(2) [main.py](main.py) 与 [qt_app.py](live_debug/qt_app.py) `main()` 为 `pythonw.exe` 保护 `sys.stdout`/`sys.stderr` 为 `None` 的场景，并将启动阶段未捕获异常写入 `%LOCALAPPDATA%\live_debug\startup_error.log` 兼调用 Win32 `MessageBoxW` 弹窗提示（含缺少 VC++ 运行库诊断）；(3) [test_updater_and_windows.py](tests/test_updater_and_windows.py) 新增 Windows 启动器编码与无控制台异常日志单测（全库 131 项回归通过）
31. `e1dce68`：完成 **`#23` DWARF 源码行直达 + 本地 AI / MCP 调试与闭环控制接口（双支持 + 方案 X + 4 卡片对话框）**——(1) [elfsyms.py](live_debug/elfsyms.py) / [core.py](live_debug/core.py) / [backend.py](live_debug/backend.py) 提取 `DW_AT_decl_file`/`DW_AT_decl_line`（规范化相对路径与 `specification`/`abstract_origin` 回溯）并在 `SymbolPaletteDialog` 悬浮提示展示源码位置；(2) 新增 [ai_engine.py](live_debug/ai_engine.py) 提供正弦/方波/三角/阶跃/扫频/常数/AST 安全表达式/LQR/`.npz` MLP 内置引擎、`ExternalPolicyBinding` 看门狗、硬限幅与 FFT 波形统计；(3) 新增 [ai_bridge.py](live_debug/ai_bridge.py)、[mcp.py](live_debug/mcp.py) 与 [ai_handlers.py](live_debug/ai_handlers.py) 提供严格 `127.0.0.1` 的 HTTP + MCP 双模协议（18 个 `ld_*` 工具及 `/controller/step` 外置策略闭环快路径），落实 **方案 X**（默认只读 + `shadow` 虚拟曲线、显式解锁写权限、硬限幅、看门狗降级与急停）；(4) 新增 [qt_ai_dialog.py](live_debug/qt_ai_dialog.py) 4 卡片 M3 半透明「AI 调试接口」弹窗并接入 [qt_app.py](live_debug/qt_app.py) 主窗、`MockBackend._io_lock` 与统一虚拟流隔离；(5) 新增 [test_ai_bridge_and_mcp.py](tests/test_ai_bridge_and_mcp.py)（全库 139 项测试全通过）
32. `ea37c6a`：定位并根治 `qt_app.py` `main()` 无法启动回归（`UnboundLocalError: cannot access local variable 'sys'`）——`e0281f1` 在 `main()` 首部加入 `sys.stdout is None` 保护，而末尾 `main()` 体中遗留局部 `import sys` 将 `sys` 绑定为局部变量，导致桌面快捷方式与直接启动必现崩溃并记录至 `~/.config/live_debug/startup_error.log`；删除冗余局部 `import sys`、AST 全量扫描 `live_debug/` 无其余遮蔽，并在 `test_updater_and_windows.py` 增加 `qt_app.main()` 无控制台单测及 `DISPLAY=:1` 实机启动验证（全库 140 项回归全通过）
33. `055e9ca` / `842b846` / `00fe5c2`：引入 [AGENTS.md](AGENTS.md) AI 协作与署名规范；将官方仓库与自动更新/安装地址统一迁至 `Oxideeee/LiveDebug`——(1) [updater.py](live_debug/updater.py) `GITHUB_OWNER` 切换为 `"Oxideeee"`，并将 `github.com/sut-dts/livedebug` 与 `github.com:sut-dts/livedebug` 纳入 `_LEGACY_REPO_FRAGMENTS` 以兼容旧克隆在自动更新时自动迁回新地址；(2) 同步更新 [Install-LiveDebug.ps1](installer/Install-LiveDebug.ps1)（保持 UTF-8 BOM + CRLF）、[windows_installer.iss](packaging/windows_installer.iss)、[qt_app.py](live_debug/qt_app.py) `AppUserModelID`（`"Oxideeee.LiveDebug"`）与中英双语 README（含贡献者名单），并在 [test_updater_and_windows.py](tests/test_updater_and_windows.py) 增补 `SUT-DTS` 旧地址迁移单测（全库 141 项回归全通过）

34. **Windows 波形软件光栅加速（`7f6eed6`）与可用性层（`323ea1e`）**：`7f6eed6` 新增 Rust `wave_raster` 软件光栅器、静态网格缓存拆分与 `PopupPolishFilter` 快速拒绝并完成 Windows 测试适配（详见 5.9 与第 6 节）；`323ea1e` 新增 [qt_studio.py](live_debug/qt_studio.py) 与 [test_studio_usability.py](tests/test_studio_usability.py)，在 [qt_wave.py](live_debug/qt_wave.py) 空画布分支接入自绘欢迎面板及命中/悬停，在 [qt_app.py](live_debug/qt_app.py) 接入 `run_demo`、演示场景库、命令面板、快捷键速查、顶栏 `✦ 演示` 按钮及 `Ctrl+Shift+D` / `Ctrl+Shift+P` / `F1` 快捷键，并在中英 README 显著标注复刻自原作者 CHY 的 [Oxideeee/LiveDebug](https://github.com/Oxideeee/LiveDebug)（保留 MIT 许可与上游提交）。

35. **示波器触发引擎（`#8`，本次提交）**：新增 [trigger.py](live_debug/trigger.py)（`TriggerConfig`/`compile_trigger`/`TriggerEngine`/`condition_env`/摘要格式化）与 [qt_trigger.py](live_debug/qt_trigger.py)（非模态 `TriggerDialog`）；[qt_wave.py](live_debug/qt_wave.py) 新增 `set_trigger_marker`/`clear_trigger_marker`/`_release_trigger_view` 与橙色 `⚡T` 触发零点叠加/自动取景；[qt_theme.py](live_debug/qt_theme.py) 增加 `warn`/`danger` 令牌与 `trigBtn`/`triggerState`/`errorLabel` 样式；[qt_app.py](live_debug/qt_app.py) 接入顶栏 `⚡ 触发` 按钮、`Ctrl+T`、命令面板三项、逐帧 feed、命中后自动暂停 MCU 并冻结现场、恢复运行按 single/normal 清标记或重新武装、会话重置；[qt_studio.py](live_debug/qt_studio.py) 快捷键速查加入 `Ctrl+T`；新增 [test_trigger.py](tests/test_trigger.py) 15 项（全库 191 项通过，详见 5.11 与第 6 节）

<details>
<summary>展开早期迭代明细（PySide6 落地至 v0.2.2 门面升级，提交 1–27）</summary>

1. `9f6512d` / `255a9e1`：PySide6 HUD + 3D 姿态初始版本及 README 文档更新
2. `2ea6572` / `89e2647`：P0 组合落地（`#1` 合并读、`#2` HSS、`#3` 亚毫秒 Hz、`#4` NumPy 金字塔、`#5` 无损历史导出）
3. `b6aefbf` / `2339a86` / `016e58e` / `b3589c2`：波形 `QLineF`/GLSL 实例化渲染、消除 GIL 自旋与双重截图、多进程 3D 加载与 `.npz` 缓存
4. `512670b` / `8ed4c4e`：`#6` 1–4 联动多子图分栏 + 单通道 0–1 归一化 + 空画布网格管理
5. `928e71e` / `def447f` / `54d06a1` / `c204d8d`：桌面多窗口工作区、`#10` XY 相图 + FFT 频谱、暗夜微光背景与整体帧率大幅优化
6. `dd4625c`：`#7` 波形 A/B 双标尺区间测量与底部统计栏
7. `89dac4f` / `dff3474` / `3510dcc`：A/B 区间 8 模型拟合、区间 FFT 频谱、多子图下拉防抖与拟合叠加过滤
8. `0e5b941` / `9c8c4a3`：主背景无条纹抖动与缩放接缝修复、桌面背景页、`#15` Halt/Resume 内核暂停
9. `6129138` / `3899003` / `c30b9e9`：自动检查更新、Windows 10/11 适配、图形安装器与 Inno Setup 脚本
10. `4bff7c5` / `c37d651` / `e959890`：全新启动与切换 ELF 隔离、窗口序号复用、设置点击「应用」生效、毛玻璃动态透视同步、弹窗平滑动效、`#11`–`#13` 符号/格式增强、HUD 内联改值不遮挡与动效帧率全链路优化
11. `3387587` / `239a0d4`：完成 **`#18` 波形 ↔ 3D 姿态「时间轴双向同步回放（时光机）」**，随后重塑为暂停/停止自动弹收矢量回放栏、修复顶边选框拖影残留与 12 套主题切换下 HUD 胶囊/设置窗毛玻璃同步问题
12. `c009385` / `549c496`：完成 **`#16` CMSIS-SVD 外设寄存器视图 & 原始 Memory Hex Dump**；随后将 SVD 升级为自动扫描本机 STM32CubeIDE/Ozone `.svd` + 最近记录 + 型号匹配的下拉/导入选择与双行工具栏，并根治非画布子窗引发的同窗 `stage.grab()` 递归重绘及 `WorkspaceSubWindow` `snap_zone="full"` 设置 `WA_OpaquePaintEvent=True` 导致的标题栏/边距残影花屏问题
13. `07d7632` / `2fb598e`：完整交付 **`#17`（CSV 离线导入与全视图时光机回放 + ELF 自动防抖热重载 + 便携 `.livedebug` 多工程配置）**，支持重编译后自动迁移动态观测地址/DWARF 子成员、跨目录相对路径工程分享与 `--project` 启动恢复
14. `0bde58d`：完成 **`#15`（MCU Reset Run/Halt + ARM Cortex-M HardFault 一键诊断与 ELF/DWARF 源码定位）**，并根治关闭主窗缺少 `WA_DeleteOnClose` 时后台采集线程触发 Python GC 跨线程析构 C++ `QWidget` 导致的 `SIGSEGV` 竞态问题
15. `6d02d14`：修复 `TargetPopover` 预置型号与 SEGGER 芯片库命名不匹配问题（`STM32H723VG`/`STM32H743VI`），并在 `JLinkBackend` 增加 STM32 封装后缀自动归一化及连接失败时自动释放 USB 句柄，避免反复报错锁定探针
16. `62a3c98`：完成 **`#26` 多探针扩展（`CMSIS-DAP` / `ST-Link` / `probe-rs` / `OpenOCD` / `pyOCD` / `GDB Server`）**，新增 [probes.py](live_debug/probes.py) 与 `TargetPopover` 探针切换/自动扫描界面，并通过本地真实 TCP OpenOCD/GDB 服务集成验证全链路 Attach 采样、Reset 与 HardFault 诊断
17. `e9bf55e`：修复长期运行 OpenOCD / GDB 子进程因 `stdout` 管道 64 KB 写满触发内核 `pipe_write` 阻塞卡死与 Tcl/GDB 超时脏流级联阻塞问题；同步限制日志块上限 (`1500`)、`250 Hz` 定时器与时间片排空防高刷 UI 假死，并修复错误弹窗换行裁切
18. `9b83458`：优化高频 SWD 轮询与修复跨探针持续「跳拍」——修正 `_poll_loop` 未按 `skip_inc` 推进 `next_t` 引发的 `1+2+3+4` 级联虚增计数，改用 `advance_poll_pacing` 重锚定与 OS 唤醒抖动容错；新增 OpenOCD Jim Tcl 编译过程缓存 `proc _ld_p` 降包耗时；新增「超限自动按探针极速采样」配置 (`adaptive_poll_pace`) 与状态栏实测/目标频率悬停诊断提示
19. `3c99cc6`：修复 `adaptive` 模式在 GUI/OS 瞬间抖动后丢弃相位导致 1000 Hz 实测掉至 ~677 Hz 的问题，改为保留 1 周期追赶窗口；采集期间降低 Python GIL 切换间隔至 `0.5 ms`、`_drain_timer` 调整为 `8 ms` (`125 Hz`) 并跳过 `< 120 us` 易触发 USB/OS 抖动的微睡眠；同步隔离 `test_multiprobes.py` OpenOCD 失败测试避免接触本机在连硬件探针
20. `2f94e27`：将波形 `gate_w` 屏幕重绘上限封顶至 `125 FPS` (`>= 8 ms`)，防止用户误设 `wave_hz = 1000` 触发 333 次/秒 OpenGL FBO 读回占用 ~77% CPU 抢占 SWD 轮询，并在设置及波形参数框补充显示帧率与真实采样率分离说明
21. `d28e83a`：解决设置 `2000 Hz`/`1000 Hz` 反掉速为 `1000 Hz`/`600 Hz` 的问题——新增 `PollPacer` 将跳拍计数时钟与节拍追赶时钟彻底分离（保留 10 周期追赶信用，不再因 `skip_inc` 丢弃相位陷入反复睡眠-失帧循环）并加入 EWMA `sleep_bias` 唤醒过冲自适应抵消；将 `_ld_p` 升级为自包 `catch` 的 6 字节裸调用；`>= 500 Hz` 采集中将波形/3D 界面刷新动态降载至 `~66/31 FPS`，实测 CPU 由 ~80% 降至 ~46%
22. `c813bf6`：进一步优化 2000 Hz 链路瓶颈——将 `PollPacer.compute_sleep_s` 最小休眠门限提高至 `0.85 ms` 以避免在 2000 Hz (`0.5 ms`) USB 突发中误入微休眠打断 `1 ms` USB 流水线；新增 `OpenOCDTclClient.eval_raw` 零拷贝接收快路径与 `_PACK_U32`/`struct.pack` 单次编解码；在 `>= 1000 Hz` 非 Mock 采集中启用 4 帧/`2 ms` 批入队，降 4 倍线程锁唤醒开销
23. `acbd643`：基于实物 `Horco CMSIS-DAP` + `STM32F407IG`（`UserCtl.livedebug`，`SWD×2 @ 4000 kHz`）在真实 `DISPLAY=:1` X11 环境下的 Profiling 验证与根治——(1) 将 `PollPacer` 追赶欠债窗口由 `10 * p`（5 ms）放宽至 `max(15 ms, min(50 ms, 40 * p))` 并限定 `sleep_bias` 上限 `min(2.0 ms, 0.8 * p)`；(2) `WaveCanvasWidget` 新增 `_explicit_dirty` 并在非显式脏置且局部叠层曝光时直接复用缓存 `_frame_pix`，消除 30 Hz `HUD` 触发的 81–85 FPS 冗余 OpenGL 读回；真机 X11 实测稳跑 `2000/1000 Hz`
24. `1ca5c5f`：基于实物 `SEGGER J-Link V9.70`（`SN 29734569`、`USB 12 Mbps` + `STM32F407IG`）定位并根治 J-Link 最高被锁死在 `1000 Hz` 的两大原因与界面 GIL 抢占——(1) 修复 `JLinkBackend.connect()` 调用 `pylink.JLink.connect()` 默认 `speed='auto'` 把用户 `4000/8000/12000 kHz` 覆盖重置为 `2000 kHz`（实测 `863–1007 Hz`）的隐藏 Bug，`connect()` / `reset()` 后立即重设并支持连接态 `set_speed()` 热更新，同时缓存 `JLINKARM_ReadMemEx` 原型与复用 ctypes 读缓冲 (`ctypes.string_at`)；(2) `_poll_loop` 在目标频率高于探针 `hss_caps["max_freq"] * 1.05`（V9.70 为 `1000 Hz`）时自动动态旁路 HSS 切换 SWD 块合并轮询（降频回 `<= max_freq` 自动恢复 HSS）；(3) 非 Mock 轮询期将 Python GIL 切换间隔降至 `0.1 ms`，并在 `>= 1000 Hz` 实机采集中将界面限帧收紧至 `31 FPS` 波 / `22 FPS` 3D 释放 GIL；`12000 kHz` 下真机 `DISPLAY=:1` 实测单变量最高达 `4109–4361 Hz`（`2000 Hz` 稳定）、`UserCtl` 双变量全屏/分屏稳达 `1996–2052 Hz`（`skip=1`）
25. `704fe8f`：修复 Windows 安装卡死与 `BuildBackendWarning`——(1) [pyproject.toml](pyproject.toml) 迁移至 PEP 639 `license = "MIT"` / `license-files = ["LICENSE"]` 并声明 `requires = ["setuptools>=77.0.0", "packaging>=24.2"]`，消除 `setuptools>=77` 隔离构建弃用警告及 `packaging<24.2` 缺依赖报错；(2) [Install-LiveDebug.ps1](installer/Install-LiveDebug.ps1)（保持 UTF-8 BOM）与 [install_wizard.py](install_wizard.py) 改为子进程异步流式日志（避免 WinForms 主线程冻结、控制台 QuickEdit 误触挂起及全量缓冲无输出），新增默认勾选的清华 PyPI 镜像加速与失败自动回退官方源机制、`pip < 22.0` 按需升级与 64 位 Python 校验
26. `294f500`：门面与图标全面升级——(1) 新增 `7C` 极简几何矢量图标（`L` 字样过渡示波脉冲曲线，更新 [assets/icon.svg](assets/icon.svg)、[assets/icon.png](assets/icon.png)、[assets/icon.ico](assets/icon.ico)）；(2) 参考 Cherry Studio 排版重写中英双语 [README.md](README.md) 与 [README_zh.md](README_zh.md)，同步更新 [pyproject.toml](pyproject.toml) 包描述，并将「优先跨领域参考成熟开源项目并先征询意见」沉淀入第 2.1 节协作规则
27. `71f4476`：升级版本号至 `0.2.2` 并完善图标缓存刷新与进程图标绑定——(1) [qt_app.py](live_debug/qt_app.py) 启动设置 Windows `SetCurrentProcessExplicitAppUserModelID("SUT-DTS.LiveDebug")`（已于 `00fe5c2` 迁为 `"Oxideeee.LiveDebug"`）与 `QApplication.setWindowIcon`；(2) [updater.py](live_debug/updater.py) 新增 `sync_installed_icons()`，更新后自动覆盖 `~/.local/share/icons/hicolor/` 并刷新 `gtk-update-icon-cache`（Windows 下调用 `SHChangeNotify`/`ie4uinit.exe`）；(3) [install_wizard.py](install_wizard.py) 兼容 OneDrive 重定向桌面路径与自动刷新图标缓存；同步完成 GitHub About 简介与 14 个 Topics 设置

</details>

---

## 5. 关键技术决策与已解决的重要坑位

### 5.1 渲染、图像与合成体系

1. **无条纹背景合成（Band-Free Backdrop）**：
   - 原 `QRadialGradient` 8-bit 渲染在深色暗夜背景上会出现明显同心圆色阶条纹。
   - 改为在 `paint_desktop_backdrop` / `paint_canvas_backdrop` 中采用 **向量化 `float32` 光晕计算 + 交错梯度噪声（Interleaved Gradient Noise, IGN）抖动** 后量化，彻底消除色阶环；
   - 背景图与透明度/暗角蒙版分离缓存（`invalidate_backdrop_caches` / `_BG_IMG_CACHE`），拖动滑块时无需重复执行耗时的图片高斯模糊与重采样。
2. **子窗画布半透明合成（`bg_win_opacity < 100`）**：
   - 子窗画布半透明时，必须关闭 `WA_OpaquePaintEvent`，将离屏帧缓存 `_frame_pix` 以 `Qt.transparent` 填充，并在 `paint_canvas_backdrop` 中使用 `QPainter.CompositionMode_Source` 清透底色，否则残影会逐帧叠加；
   - `WorkspaceStage` 对非矩形圆角子窗使用 **区域差集环形投影**（仅在窗口外围绘制阴影而不渗入半透明画布内部）；
   - `HudWatchOverlay` 作为工作区悬浮胶囊，参考背景已修正为指向父级 `WorkspaceStage`，避免与底层子窗透明冲突。
3. **高帧率保障要点**：
   - 波形绘制在 CPU 端采用 `QLineF` 批量提交，GPU 端通过 `_GLWaveRenderer` 使用 4x MSAA 与 GLSL 实例化渲染；
   - `WatchItem` 存储分层为 **高精度最近环形缓冲 + 历史归档段 + 多级 Min/Max 金字塔**，绘图与 A/B 截取均为 `O(log N)`；
   - 3D 网格通过多进程预处理与 `.npz` 缓存落盘，彻底避免大 3MF/STL 解析阻塞主 UI 线程。

### 5.2 Qt / PySide6 / Shiboken 坑位记录（后续修改务必注意）

1. **`QMenu.addAction` Lambda 默认参数陷阱（`dff3474`）**：
   - Qt 的 `QAction.triggered(bool checked = False)` 会向 Python lambda 传入第 1 个位置参数 `bool`。
   - **规范**：所有菜单动作 lambda 若需绑定循环变量或默认参数，必须显式保留首位布尔占位（如 `lambda _chk=False, key=k: ...`），否则 `checked` 会覆盖第一个默认参数导致点击毫无反应（此前高斯拟合菜单无响应即由此引发）。
2. **高频定时刷新冲毁下拉弹窗（`3510dcc`）**：
   - `_on_cursor_stats` 以约 15 Hz 周期性执行，若直接调用 `var_cb.clear()` 重建选项，会在用户展开下拉菜单或切换通道的瞬间强行关闭弹出列表并重置索引。
   - **规范**：使用 `_ChannelComboBox`、`view().isVisible()` 检测弹窗展开状态、`_sync_combo_items` 原地同步，并通过 `_last_ab_key` / `_last_ab_vars` 做变更差分门控；多子图叠加拟合线也按当前子图通道列表 `ov_name in sp_items` 过滤显示。
3. **QSS 无选择器通配覆盖子控件（`0e5b941`）**：
   - 在容器上写裸 `setStyleSheet("background: transparent;")` 会无差别继承并破坏内部的 `QPushButton#primary` 等控件样式；必须严格使用对象选择器限定作用域（例如 `QWidget#settingsTab { background: transparent; }`）。
4. **测试补丁虚函数分派（`FrostedMenu.exec`）**：
   - 由于 Shiboken 对 C++ 虚函数的分派机制，测试中不要去 monkeypatch 基类 `QMenu.exec`，而应直接 patch `FrostedMenu.exec`。
5. **PySide6 多线程与 C++ `QWidget` 关闭生命周期（必守）**：
   - 顶层 `LiveDebugMainWindow` 必须启用 `Qt.WA_DeleteOnClose` 并在 `closeEvent()` 中停表、关闭附属弹窗与菜单、终止后台线程；否则带有循环引用的未删主窗可能在后续窗口/测试开启 `_poll_loop` 后台线程触发 Python 周期性 GC 时，从非 GUI 线程调用 C++ `~QWidget()`，与主线程 Qt `PolishRequest`/事件分发竞态诱发 `SIGSEGV`。
   - 所有依赖 Qt 控件存活的延迟 `QTimer.singleShot`（例如状态/按钮恢复、异步 `update()`/`reposition()`）必须传入 `QObject` 接收者上下文或使用 `weakref` / 父子 `QTimer`，且事件过滤器（`_ComboGlassFilter`、`BackdropRefreshWatcher`、`DialogOpenAnimator`）统一使用 `weakref`，防止 `WA_DeleteOnClose` 提前析构后触发 `Internal C++ object already deleted` 或 `destroyed` lambda 循环引用。

### 5.3 数学拟合与频谱分析精度

1. **A/B 区间 8 模型时间函数拟合（`core.py` `fit_interval_curve`）**：
   - 统一以相对区间起点时间 `Δt = t - t_A` 建模，支持 `linear`、`poly`、`sine`、`damped_sine`、`exp`、`log`、`power`、`gaussian` 共 8 类模型；
   - 针对 `sine` / `damped_sine` / `gaussian` / `exp` / `power` 等对初值敏感的非线性模型，引入**基于线性最小二乘或 FFT 主频的多种子预条件初始化 + 有界 `scipy.optimize.curve_fit`**，并在 `CurveFitDialog` 中做了参数调节防抖自动拟合。
2. **A/B 区间频谱分析（`qt_dialogs.py` `IntervalSpectrumDialog`）**：
   - 严格切片 `[t_a, t_b]` 区间内真实采样时间与数值执行去直流、加窗与高零填充 FFT，仅针对当下选中窗口片段识别显著频率峰值，不混入区间外历史波形。

### 5.4 采集生命周期与 MCU 内核级暂停语义（`0e5b941`）

- **停止（`■ 停止`）**：停止采集循环并冻结当前画面与统计数据，**保持探针/Mock 连接不断开**，方便随时查看历史或准备下一次重测。
- **运行（`▶ 运行`）**：运行前先清零各视图旧曲线/历史缓存与时钟基准，再立即开始全新一轮采集。
- **断开（`断开`）**：若 MCU 当前处于 Halt 停核状态则先自动恢复运行（`resume_core()`），随后关闭探针连接并清空绘图界面。
- **暂停（`Space` / 暂停按钮）—— 真内核级停机**：
  - `JLinkBackend` 调用 `jlink.halt()` 真正挂起单片机内核，记录当前 `R15 PC`；恢复时调用 `jlink.restart()`；
  - `MockBackend` 冻结内部仿真时钟；
  - 恢复采集时，以 `_t0 = now - _last_sample_t` 重新锚定时间基准，使得时间轴在暂停期间**零断层、零跳变**无缝衔接。

### 5.5 指针追踪、位域 RMW、Q-format 缩放与动效坑位

1. **多级指针防环与动态地址安全**：

   - `elfsyms._parse_type` 采用 `(cu.cu_offset, die.offset)` 预注册环保护，使 `struct Node *next;` 自引用结构体零死循环；
   - 运行期 `_poll_dynamic_vars` 先从本帧静态变量读取结果预填充 `ptr_cache`，再通过 `is_valid_pointer_addr` 过滤 `NULL` 及外设 MMIO 地址（`>= 0x40000000`），仅合并有效目标 RAM 读块；指针为 `NULL` 时不向 `_y_buf` 写入假 `0.0` 或 `NaN`，避免污染极值与 FFT；存在动态指针监视时自动暂停 HSS 并回退 SWD，全部移除后自动恢复 HSS。
2. **Q-format 波形无损重缩放与位域安全写回**：

   - `WatchItem._v_buf` 始终保留原始解码整数，`WatchItem.set_display_format()` 按幂比重算 `_y_buf`/`_arch`/`_pend`/`_mip_*`，因此在 `Dec`/`Hex`/`Bin`/`Q15`/`Q24`/`Q31` 之间反复切换零浮点累计漂移；
   - `apply_bitfield_write()` 严格执行读-改-写，保证写入某位域时不破坏同字内其它控制位或相邻标志（且修复了 `MockBackend.write` 按包含段偏移写入结构体内部成员的问题）。
3. **动效流畅度与内联编辑坑位注意**：

   - `DialogOpenAnimator` 需跳过 Qt `offscreen` 平台的 `setWindowOpacity` 调用（避免无头插件告警刷屏），并在 `eventFilter` 与 `_stop_and_restore` 通过 `getattr(self, "_w", None)` 防护 C++/Python 析构竞态。
   - **动画不得重算全尺寸 NumPy 底图或每帧重建子画布 FBO**：`paint_cached_canvas_frame` 与 `_geom_anim_active`/`_bulk_anim_active` 让子窗口几何动画和日志抽屉滑动期间仅拉伸现有 `_frame_pix`，动画结束 `on_done` 再触发 `update()` 落回全分辨率；`RightDrawerController` 和 `HudWatchOverlay.toggle_collapse` 在折叠/展开期间复用预模糊玻璃贴图并抑制 QSS 样式表每帧重解析。
   - **行内编辑与 `QHBoxLayout` 占位**：`WatchRowWidget.val_lbl` 已启用 `setRetainSizeWhenHidden(True)`，否则隐藏 `val_lbl` 会使前置的 `波1` 标签右移撞进编辑框；输入框需配置主题不透明 `entry_bg` 底色并从变量名/标签右侧起始、悬停图标左侧结束。
   - **配置持久化注意点**：老窗口进程退出时会在 `closeEvent` 写回内存中的 `cfg`，修改源码或外部重置 `config.json`（如 `"animations": true`）前需确保旧 GUI 实例已关闭。
4. **时光机双向同步、顶边选框零残影与主题实时同步注意**：

   - 后台采集运行期间进入时光机后，`_drain_queue` 仅继续写入 `WatchItem` 与波形缓冲而不直接覆盖正在回放的 HUD/3D 状态；暂停/停止时如有记录即自动显示回放栏，恢复/运行或点击「收起」则退出回放并收起工具栏；多窗口联动回放建议并排平铺（若被上层大窗口完全遮挡导致 `visibleRegion()` 为空，Qt 会跳过被完全遮挡画布的 `paintEvent`）。
   - `_SnapPreviewOverlay` 与 `_TopSnapBar` 均限制在 `WorkspaceStage` 可见坐标内并主动失效旧矩形脏区，且预览层置于拖动子窗口下方（`stackUnder(sub)`），避免 X11 分数缩放下触发顶边选框产生拖影。
   - `repolish_widget_tree` 中必须显式调用 `QWidget.update(w)` 而非 `w.update()`（因为 `QComboBox` 下拉使用的 `QListView` / `QAbstractItemView` 将 `update()` 重载为接收 `QModelIndex`）。
5. **CMSIS-SVD 外设 MMIO 安全防护与 Memory Hex 联动注意**：

   - `SvdPeripheralView.refresh_registers()` 逐寄存器独立按 exact 宽度调用 `_read_mem(reg.addr, reg.size_bytes)`，绝不跨越外设地址空洞合并读块，并默认跳过 `WO`/`WO1` 只写及带有 SVD `readAction`（如 `USART1->DR` 读清零/出队 FIFO）的寄存器，避免自动轮询破坏硬件状态；开启「含读副作用」或右键「单次读取」方可执行明确单读。
   - `LiveDebugMainWindow._resolve_ptr_safe()` 同时区分已解引用动态成员（`var.is_dynamic_ptr`，走 `resolve_pointer_var_addr`）与顶层指针变量本身（`var.is_ptr`，读取 4B 指针槽位并经 `is_valid_pointer_addr` 校验），从而在 `MemoryHexView` 下拉与 HUD 右键「在内存监视中查看」中准确跳转至 `*demo_ptr` 指向的 RAM 结构体地址（`0x2000_03C0`），并提供「查看指针自身地址」直达 `0x2000_0800`。
   - `MockBackend.write()` 已支持跨现有稀疏块边界的区间写回；`LiveDebugMainWindow._stop_session()` 与 `_apply_workspace_preset()` 切换/断开时显式调用开放中 `SvdPeripheralView` / `MemoryHexView` 的 `cleanup()` 并关闭 `auto_chk`，杜绝残留轮询定时器。
   - **渲染稳定性坑位（必守）**：
     - `WorkspaceSubWindow` 外壳 (`QFrame#workspaceSubWin`) 包含透明标题栏与外圈握持边距，**绝不能在 `snap_zone="full"` 时设置 `Qt.WA_OpaquePaintEvent = True`**（保持 `False` 并将不透明优化限定在 `WorkspaceStage` 与实际全画满 `paintEvent` 的子画布控件内），否则覆盖其上的 `_TopSnapBar`、`_SnapPreviewOverlay` 或浮动子窗移走/隐藏时 Qt 不会擦除标题栏/边距像素，会直接在最大化子窗上残留鬼影或出现 `win.grab()` 随机花屏；同时 `detach_from_snap()` 须立即调用 `_restack_overlays()` 唤醒下方被遮挡窗口的 `updatesEnabled`。
     - 同一顶层窗体内部件的 `paint_frosted_glass()`（如 `HudWatchOverlay`）**严禁**调用 `backdrop.grab()`（否则会触发 `QWidget::repaint: Recursive repaint detected`）；`_fast_copy_canvas_backdrop()` 对无 `.canvas` 的子窗（`SvdPeripheralView`/`MemoryHexView`）及展开抽屉统一按主题底色块合成模糊底图，完全消除同窗 `grab()` 回退，且 `Qt.WA_OpaquePaintEvent` 必须在 `__init__`/`apply_theme()` 中设置而不得在 `paintEvent()` 内修改。

### 5.6 高频采样节拍、多探针通讯与并发渲染坑位（`9b83458`–`1ca5c5f`）

1. **双时钟节拍与 USB 最小休眠门限（[core.py](live_debug/core.py) `PollPacer`）**：
   - 跳拍计数时钟 `_stat_dl` 与节拍追赶时钟 `_pace_dl` 必须保持分离；`max_debt = max(0.015, min(0.050, 40 * p))` 可跨过 X11/OpenGL 偶发 `> 5 ms` 卡顿而不清空追赶相位；
   - `compute_sleep_s` 保持 `0.85 ms` 最小休眠门限，避免在 `2000 Hz`（`0.5 ms`）轮询中触发操作系统短休眠并打断 `1 ms` USB 流水线；`record_sleep` 对超过 `min(2.0 ms, 0.8 * p)` 的极值做限幅避免污染 `sleep_bias`。
2. **`JLinkBackend` 时钟重置与 HSS 上限旁路（[backend.py](live_debug/backend.py) / [qt_app.py](live_debug/qt_app.py)）**：
   - `pylink.JLink.connect()` 缺省 `speed='auto'` 会把此前设定的 `speed_khz` 覆盖重置回 `2000 kHz`，因此**必须在 `connect()` 与 `reset()` 之后重新调用 `_apply_speed_unlocked()`**；
   - 对类似 J-Link V9.70（`hss_caps["max_freq"] == 1000`）的低频 HSS 探针，当 `target_hz > max_freq * 1.05` 时不可启用 HSS，须动态停用 HSS 切换直接 SWD 块合并轮询（调回低频可自动恢复 HSS）；
   - `_ensure_read_protos_and_buf` 设置 `argtypes`/`restype` 时需保留 `AttributeError`/`TypeError` 异常保护，兼容单元测试里的 `ctypes.CDLL` Python 子类桩对象。
3. **OpenGL 读回与 Python GIL 并发限流（[qt_wave.py](live_debug/qt_wave.py) / [qt_app.py](live_debug/qt_app.py)）**：
   - `WaveCanvasWidget.paintEvent` 通过 `_explicit_dirty` 与 `_event.rect() != self.rect()` 区分同级 HUD 局部曝光与完整 `grab()` / 显式 `update()`，既防止 `30 Hz` HUD 刷出 `80+ FPS` 冗余 OpenGL 读回，又不破坏离屏属性修改后的 `canvas.grab()` 单测；
   - 高频非 Mock 轮询期间 `_poll_loop` 将 `sys.setswitchinterval(0.0001)` 放行多线程并发并在退出时恢复原值；`_drain_queue` 在 `>= 1000 Hz` 实机采集中将波形/3D 上限收紧至约 `31 FPS` / `22 FPS` 释放主线程 GIL。

### 5.7 本地 AI / MCP 桥接、双支持闭环与方案 X 坑位（`#23`）

1. **Qt 跨线程调度与非重入状态锁（[qt_app.py](live_debug/qt_app.py) / [ai_handlers.py](live_debug/ai_handlers.py)）**：
   - `self._state_lock` 为非重入 `threading.Lock()`，严禁在持有锁时调用 `_ensure_watch_var()`；所有 MCP / `/command` 工具调用经 `_AiDispatchEvent` 投递至 Qt 主线程执行（带 `4.0 s` 超时与 `_closing` 防护），**注意同进程 GUI 单测调用 `/command` 时必须在工作线程发起 HTTP 请求并持续 `processEvents()`**，否则会自锁触发 `DISPATCH_TIMEOUT`；
   - 高频外置闭环 `/controller/step` 在 HTTP 线程直接执行线程安全 `backend.read`/`write`（依赖 `JLinkBackend`/`OpenOCDBackend`/`MockBackend._io_lock`），虚拟波形 `ai.*`/`nn.*` 通过无锁 `SimpleQueue` 回传主线程 `_drain_ai_virtual_queue` 绘制，兼顾低延迟与 Qt 线程安全。
2. **`WatchItem`、DWARF 与模块接口约定（[core.py](live_debug/core.py) / [elfsyms.py](live_debug/elfsyms.py) / [svd.py](live_debug/svd.py)）**：
   - `WatchItem` 存储时间采用 `sample_count`、`times_view()`、`disp_view()` 而非 `.times` 属性，且 NumPy 视图不可直接做布尔真值判断；
   - `DW_AT_decl_file` 常为编译目录相对路径（如 `../Thread/Src/Thread.c`），必须结合 CU `DW_AT_comp_dir` 按 Windows/POSIX 分隔符规范化；符号表代码定位请调用 `load_code_resolver(elf)` + `resolver.resolve(addr)`，结果 `CodeLocation` 函数字段名为 `.func`；`SvdPeripheral` 基址属性为 `.base_address`。

### 5.8 可选 Rust 核心（#30）

- [native/](native/) 是独立的 `livedebug-native` 扩展，使用 [PyO3](https://github.com/PyO3/pyo3) 的 CPython 3.9+ 稳定 ABI 和 [maturin](https://github.com/PyO3/maturin) 构建。主包安装、源码更新和 Python 启动均不要求 Rust。在完整仓库根目录运行 `make native` 或 `make native-probe`，对应的 pip 命令见 [README_zh.md](README_zh.md)。[加载器](live_debug/native.py) 检查 API 版本和入口，启动前设置 `LIVEDEBUG_NATIVE=0` 可禁用扩展。接口不兼容时须同步调整 Rust 和 Python 版本检查。更新应用源码不会自动重编扩展。
- [elf.rs](native/src/elf.rs) 使用 [object](https://github.com/gimli-rs/object) 和 [gimli](https://github.com/gimli-rs/gimli) 在释放 GIL 后读取符号、索引 DWARF 类型和声明位置、解码函数及行表。[elfsyms.py](live_debug/elfsyms.py) 复用原有 TypeNode 递归构造。遇到可重定位对象、跨编译单元类型引用或外部调试文件等情况，相关解析退回 pyelftools。两条路径均修复 DWARF 2 成员位置中单条 `DW_OP_plus_uconst` 的解析，以 GCC 编译的 300 字节偏移为回归样例。
- [sampling.rs](native/src/sampling.rs) 将静态读计划编译为块索引、偏移、类型、数组长度和位域描述，批量解码 SWD / J-Link HSS 的只读字节，保留原始数据和 64 位整数。观察布局或根/子通道归属变化会重建计划。动态指针仍逐轮安全解引用，重复名称或不支持的格式走 Python。解码回退复用已读数据。J-Link、ST-Link 等现有驱动、采集节拍与启停状态机继续由 Python 管理。
- [wave.rs](native/src/wave.rs) 在已有时间切窗和 L1 金字塔之后执行像素分桶，先复制当前窗口，再释放 GIL，按时间顺序保留折线极值。小窗口直接显示原始样本。阶跃/散点在切窗压缩后超过 16,384 点时沿用 NumPy，避免快照开销。
- [probe.rs](native/src/probe.rs) 和 [probes.py](live_debug/probes.py) 提供实验性 [probe-rs](https://github.com/probe-rs/probe-rs) USB 直连。需要 `probe-rs` 构建特性、环境变量 `LIVEDEBUG_PROBE_RS=native` 以及用户选择本地 probe-rs。支持 SWD、Cortex-M 内核 0，单批次最多 64 MiB。会话加锁，批量读取与 USB 操作释放 GIL。远程地址继续走 GDB，显式直连失败时不会改用其他驱动。直连可能短暂停核并清除硬件断点，不能与其他调试器共用。**本次仅离线验证直连**，实机测试采用原有 J-Link 驱动。

<a id="wave-raster"></a>
### 5.9 Windows 波形渲染加速：Rust 软件光栅器 `wave_raster`（2026-12-21）

- **动机**：Windows 上原 `_GLWaveRenderer` 每帧走离屏 4× MSAA FBO → `toImage()` 回读，实测 `gl_render` 中位 8–12 ms（16 通道 `paintEvent` 达 20 ms+），是 Windows 端明显比 Linux 慢、帧率低的主因；同时 `paintEvent` 的静态网格缓存签名混入了随自动缩放每帧变化的 `ymin/ymax/y_ticks/tag`，导致网格底图几乎每帧重建。
- **新路径**：`native/src/raster.rs` 提供 `wave_raster(buffer, width, height, sx, sy, style, line_w, lo, inv_t, batches, threads=1)`，把抽稀后的像素包络直接画进可复用的 `np.zeros((rh, rw, 4), uint8)`（预乘 RGBA8888、自上而下行）。`qt_wave._GLWaveRenderer.render_subplot_batches` 优先调用它，把 NumPy buffer 零拷贝包成 `QImage(Format_RGBA8888_Premultiplied)`；仅当扩展缺失（如 `LIVEDEBUG_NATIVE=0`）或光栅抛异常时回退原 OpenGL 路径（`_raster_error` 记录首次异常并永久降级到 GL）。
- **内核要点**：
  - `style`：0 阶跃、1 折线、2 散点；每批 `(sy0, sy1, series, ymax, inv_y, y_off_logical)`，series 项 `(r,g,b,t,mn,mx,ls)`；`sx/sy` 是逻辑坐标到设备像素的缩放（DPR/布局独立）。
  - **预映射**：`Series::prepare` 在 GIL 外一次性把全部点映射到设备空间（`xs / y_ls / y_mn / y_mx / pts`、`hw`），条带只填充，不再对每 24 行条带重复 `map_x/map_y`；`StyleParams`/`Batch::prepare` 派生每帧绘制常量。
  - **多线程**：`threads>1` 使用进程级持久线程池（`OnceLock<Arc<Pool>>` + `Condvar`，`catch_unwind` 保护），按 `STRIP_ROWS = 24` 行条带动态领取任务，主线程也参与领条带；`th=1` 与 `th=8` 像素哈希逐位一致（折线 `fe41c52ff08b`、阶跃 `2cfdf3ec2e95`、散点 `a4f2c3c137f7`）。`STRIP_ROWS=12` 实测无收益，保持 24。
  - **预乘不变量**：`blend_partial`/`draw_vbar` 内层混合统一 `al = min(al, 255)` 且 `r/g/b ≤ al`，否则独立四舍五入会出现 `r = al + 1` 导致 `QImage` 预乘格式断言/色偏。
  - 斜段 quad + 面积覆盖抗锯齿；`|dx| ≤ 2.5 且 |dy| > 2` 的陡段走 `draw_vbar` 垂直条。
- **网格缓存拆分**（`qt_wave.paintEvent`）：`_build_grid_tags_sig()` 的 rows 只保留 `(idx, sub_top, sub_h)`，与 y 范围无关；静态网格线/背景缓存到 `_grid_base_pix`（`_paint_static_grid`），零线、y 刻度文本、子图 tag 每帧重画（`_paint_dynamic_axis`）。`_grid_rebuilds` 在实时会话中稳定为 0。
- **事件过滤**（`qt_theme.PopupPolishFilter.eventFilter`）：该过滤器 app-wide 安装，原先对每个事件都解析 `QEvent.Polish` 枚举；现开头 `if not isinstance(obj, (QMenu, QComboBox)): return False` 快速拒绝，实时会话 3 秒内约 1.6 万次调用几乎零成本。
- **线程数**：`_raster_threads = max(1, min(16, os.cpu_count() or 4))`；在 32 逻辑核机器上交替 A/B 实测中位数 `th16` 光栅仍最快（16ch 实时窗口 2.39 ms，`th1` 3.0 ms / `th8` 2.68 ms），但机器外部负载大时差异会被噪声淹没。
- **验证**：`tests/test_native_wave.py::TestNativeRaster` 覆盖多线程逐位一致与旧像素清零、非法 buffer/长度/shape 拒绝、`render_subplot_batches` 优先走原生光栅且 `th=4` 与 `th=1` 字节一致。

<a id="usability-layer"></a>
### 5.10 可用性层：欢迎引导面板 / 一键演示 / 命令面板 / 快捷键（2026-12-22）

- **数据驱动演示场景**：`DEMO_SCENARIOS` 定义 `foc`（`sin_5hz/cos_15hz` 子图 1、`step_damped` 子图 2、`am_mod` 子图 3，3 s 窗、2 ms 轮询、3 子图）、`dsp`（`mix_triple/am_mod/white_noise` 3 子图 + 右侧 `fft` 视图绑定 `mix_triple`，4 s 窗，横向分屏）、`pose`（`rpy_x/y/z` 3 子图 + 右侧 `pose` 视图，绑定 `q_single←imu_quat`、`pos_x/y/z←pos_x/y/z`，4 s 窗，横向分屏）、`waves`（`square_wave/triangle_wave/sawtooth_wave/pwm_pulse` 4 子图，阶跃样式，3 s 窗）。`DemoScenario.wave_state()` 直接生成 `WaveView.load_state` 可用的 state dict；场景窗时长缩短到 3–4 s 使演示在 1 秒左右即填满大半画布。`get_demo_scenario(None)` 回退到 `DEFAULT_DEMO_ID="foc"`。
- **`run_demo` 同步重置坑位**：`WorkspaceStage.close_window` 在 `animations=True` 时会播放 125 ms 关闭动画后才把窗口从 `stage.windows` 移除；若先 `stage.close_window` 再清空 `watch`，随后 `_toggle_connect("download")` → `_load_symbols_from_backend()` → `_sync_view_watches()` 会把尚未移除的旧窗口 `watched_names()` 重新加回 `watch`（实测旧场景变量泄漏到新场景）。修复：先清空 `watch/_color_idx/_child_*`，再对每个旧窗口 `sw.hide(); _close_component_window(sw.win_id)` 强制走同步收尾分支，最后 `_sync_hud_and_views()`；同时连 Mock 前后刷新欢迎面板。演示结束不会移除观测变量（`_clear_plots` 只清样本），因此欢迎面板不会在断开后意外重现。
- **欢迎面板接入 `paintEvent` 空分支**：`WaveCanvasWidget._welcome_model()` 仅在 `welcome_allowed()` 为真且 `_filtered_items(visible_only=True, with_data=True)` 为空时返回 `welcome_layout(w,h)`；`welcome_layout` 在 `w < 620 或 h < 470` 返回 `None`（避免 600 px 面板溢出窄画布），布局包括 `panel/title_pos/sub_pos/skip_rect/cards[(id,QRectF)]/footer_rect`；`welcome_hit` 先判 `skip_rect` 再判卡片，`paint_welcome_panel` 自绘圆角壳、primary 渐变卡、2×2 功能卡与页脚快捷键（hover 高亮由 `_welcome_hover` 驱动）。
  - `paintEvent` 中空分支先清空 `_marker_badges`、更新 `_welcome_layout`，按既有网格/提示逻辑绘制完后调用 `paint_welcome_panel`；一旦 `items` 非空立即清空 `_welcome_layout/_welcome_hover`（防止有数据时仍命中透明热区）。
  - 鼠标：`mousePressEvent` 左键最前判 `welcome_hit`，命中即 `on_welcome_action(id)` 并 `return`（不进入拖拽/标尺逻辑）；`mouseMoveEvent` 末尾更新 `_welcome_hover` 并在面板内切换 `PointingHandCursor`；`leaveEvent` 清空 hover。`_welcome_layout` 每次空态绘制才更新，`grab()` 测试需先绘制后读取布局。
  - 测试兼容：`welcome_allowed/on_welcome_action` 默认为 `None`，直接构造 `WaveCanvasWidget`/`WaveView` 的既有测试不显示面板；主窗口仅 `_spawn_component("wave")` 注入 `self._welcome_should_show` / `self._on_welcome_action`。
- **`_welcome_should_show` 条件**：`not self._welcome_dismissed and not self.watch and not self._running and not self._paused and not self._backend_connected()`；`_welcome_dismissed` 为会话级（不写入配置，避免测试/下次启动被静默跳过）。`_sync_hud_and_views` 末尾与 `_toggle_connect` 连接成功后调用 `_refresh_welcome()`：仅当已有布局或当前 `_welcome_model()` 非空时 `canvas.update()`，运行期有样本时零额外重绘。
- **欢迎卡片动作**：`demo→run_demo()`、`hub→_open_demo_hub()`、`palette→_open_symbol_palette()`、`open→_open_project_dialog()`（原生文件对话框，测试避开）、`skip→_dismiss_welcome()`；`connect→_open_target_popover()` 为既有 **模态** `pop.exec()`（与点击目标胶囊一致），因此在测试中不可直接触发 `_on_welcome_action("connect")` 否则会阻塞事件循环——本轮测试曾因此挂起 6 分钟。
- **非模态弹窗缓存**：`_demo_dlg` / `_cmd_dlg` / `_shortcuts_dlg` 与既有 `_palette_dlg` 等一致按需创建、`show/raise_/activateWindow`、`closeEvent` 统一关闭；`_open_command_palette` 再次打开时 `refresh()` 并 `search_edit.selectAll()`。`CommandPaletteDialog` 用 `QTreeWidget` 三列（命令/快捷键/分类）+ `CommandItem.matches` 多 token 全包含匹配（空查询全通过），`eventFilter` 拦截搜索框 ↑↓ 移动选中行，`Enter`/双击调用 `run_current()`（先 `hide()` 再执行回调，回调可安全打开其他弹窗或 `run_demo`）。
- **快捷键/按钮**：`Ctrl+Shift+D` → `run_demo()`；`Ctrl+Shift+P` → `_open_command_palette()`；`F1` → `_open_shortcuts_help()`；顶栏 `demo_btn`（`tonalFab`，`✦ 演示`）左键默认 FOC 演示、右键 `_open_demo_button_menu` 列出 4 个场景 + 场景库/命令面板/快捷键；`+` 菜单顶部同步加入 4 个可用性入口。
- **主题/文案**：`QFrame#scenarioCard` 常规/`[hover="true"]`、`QLabel#chip`、`QLabel#goLabel` 追加在 `build_qss`（f-string 双花括号）；`paint_welcome_panel` 颜色全部取自 `cfg`，`_mix_hex` 参数必须传十六进制字符串（`fg.name()`），传 `QColor` 会抛 `AttributeError: 'QColor' object has no attribute 'lstrip'`（本轮首次运行即遇到）。
- **验证脚本**：工作区外 `.perf/smoke_studio.py`、`.perf/diag_matrix.py`、`.perf/shot_studio.py`（真实 `windows` 平台截图 `.perf/studio_*.png` 与 `studio_light_*.png`，检查深/浅色欢迎面板、FOC 实时波形、DSP+FFT 分屏、Pose+3D 分屏、场景库、命令面板、快捷键）。

<a id="trigger-engine"></a>
### 5.11 示波器触发引擎：沿/电平/条件触发 · 后窗采集 · 触发零点（2026-12-22）

- **配置模型（`trigger.py`）**：`TriggerConfig(enabled, source, kind="rising", level, cond, pre_pct=30.0, post_ms=100.0, mode="single")`。`kind ∈ rising / falling / above / below / condition`，`mode ∈ single / normal`；`from_dict` 清洗非法值（非有限 `level`/`post_ms` 回默认，`pre_pct` 夹 0–90，`post_ms` 夹 0–60000，`source`/`cond` strip），`to_dict` 与 `from_dict` 可往返。条件表达式直接复用 `ai_engine.compile_safe_expr` 白名单（`SyntaxError`/越界变量/危险调用均转中文 `ValueError`），未配置时 `compile_trigger` 视为合法。
- **条件求值环境**：`condition_env(by_name)` 从 `{name: (vals, raw)}` 取首标量（跳过非有限/空），env 同时注入原始标识符名与 `trigger_expr_ident(name)` 别名（`rtt.ch0`→`rtt_ch0`，数字开头加 `_`），因此点号 RTT 通道也可写进条件。`compile_trigger(cfg)` 返回编译后的 AST（非 condition 返回 `None`），并校验 source 非空、level 有限、`pre_pct`/`post_ms` 范围。
- **状态机 `TriggerEngine`**：`IDLE → ARMED → HIT → FIRED`。`arm()` 重新校验配置并清空基准/命中时刻；`feed(t, by_name) -> TriggerEvent | None`：
  - `ARMED`：condition 求值异常 → 返回 `error` 事件并回 `IDLE`；边沿/电平比较需要首帧建立 `prev` 基准（首帧不触发），`rising` 用 `prev < lvl <= val`、`falling` 用 `prev > lvl >= val`、`above` 用 `val >= lvl`、`below` 用 `val <= lvl`；`HIT` 记录 `hit_t/hit_value` 与 `_deadline = hit_t + post_ms/1000`，`post_ms == 0` 直接进入 `FIRED` 并返回 `fired`，否则返回 `hit`；
  - `HIT`：持续返回 `None` 直到 `t >= _deadline`，返回一次 `fired` 并进入终态（单次模式需手动 `arm()` 再次等待）；
  - `FIRED`/`IDLE`：恒返回 `None`。`post_progress(now_t)` 返回 0–1 的后窗采集进度。
  - `TriggerEvent(kind: "hit"|"fired"|"error", t, value, hit_t, message)`；`format_trigger_short(cfg)` 生成如 `↑ 穿越 sin_5hz 电平 0.3`、`sin_5hz ≥ 0.3`、条件文本，`format_trigger_summary(cfg)` 附加 `前 N% · 后窗 N ms · 单次/正常`。
- **采集接入（`qt_app.py`）**：会话级触发配置保存在 `self._trigger_cfg`（不写入持久化配置），`_start_polling()` 末尾 `_prepare_trigger_for_run()` 新建 `TriggerEngine(clean).arm()`；`_drain_queue()` 每帧样本入 `watch` 后立即 `trig.feed(t, by_name)`——`hit` 只记 `_trigger_hit_t`/日志/刷新按钮与对话框，`fired` 跳出排空循环后调用 `_handle_trigger_fired(ev)`。**注意**：后窗采样依赖 `_drain_queue` 按帧继续运行，不能在 `hit` 时停线程；`_handle_trigger_fired` 才执行 `_toggle_pause()` 冻结画面并暂停 MCU 内核（`Pause` 仍是内核级 halt 语义），再为每个 `WaveView` 调 `canvas.set_trigger_marker(hit_t, pre_ratio=pre, post_sec=post_sec)`。若此时已不处于运行状态（用户手动暂停/停止）则不再切换。
- **单次 / 正常与恢复**：`_toggle_pause()` 恢复分支在 `_paused = False` 后调用 `_after_trigger_resume()`——清除 `_trigger_hit_t` 与 `⚡T` marker（`reset_pan=True` 恢复正常取景），normal 模式且 `enabled` 时重新 `arm()` 并写日志 "触发已重新武装"；`_stop_session()` 重置触发配置、引擎与 marker；`_clear_plots()` 开头清 `_trigger_hit_t`；断开/新 demo 同步清理。`_trigger_state()` 汇总未配置/已武装/已命中/已触发文案并附规则摘要，`_sync_trigger_btn()` 同步顶栏文案（`⚡ 触发 / ⚡ 等待 / ⚡ 后窗 / ⚡ 已触发`）与 `trig` 属性（`off/armed/fired`），`property` 变化后需 `unpolish/polish` 才会刷新 QSS。
- **触发零点叠加与取景（`qt_wave.py`）**：`set_trigger_marker(t, pre_ratio, post_sec)` 校验有限值后设置 `trigger_marker_t`；若 `fit_width` 则不锁定视图，否则按 `span = post_s/(1-pre)`（`post_s>0`，否则 `win_secs`）计算 `want_lo = t - pre*span` 并夹在数据边界内写入 `_trigger_view`，paintEvent 优先使用 `_trigger_view` 作为可视时间窗，使触发零点稳定落在窗口 `pre_ratio` 处。marker 用 `_draw_time_probe(..., role_label="⚡T", role_color=...)` 绘制并加入 `pinned_xs`（深色 `#F59E0B` / 浅色 `#B45309`）。**坑位**：`_trigger_view` 是显示锁，不是数据锁——用户左键拖拽或滚轮缩放前调用 `_release_trigger_view()` 把当前取景换算为 `win_secs` 与 `_pan_off` 并触发 `on_win_changed`，保留 `⚡T` 标线但交还平移/缩放控制；`reset_view()`/`clear_trigger_marker(reset_pan=True)` 一并清理，避免新会话继承旧取景。
- **`TriggerDialog`（`qt_trigger.py`）**：非模态 560×520，`DialogOpenAnimator` 渐显；`source_cb` 可编辑下拉（`NoInsert`，`_populate_sources` 保证当前 source 在列）、`kind_cb` 切换 condition 时禁用 `level_spin` 并启用 `cond_edit`、`pre_spin`（0–90 %）、`post_spin`（0–60000 ms）、`mode_cb`、状态卡（`objectName="triggerState"`，`trig` 属性 armed/fired/off）、预览与错误提示（`errorLabel`）。`apply()` 先本地 `compile_trigger` 校验，再 `on_apply(cfg)` 返回 `(ok, msg)`，失败不关闭并显示错误、成功 `hide()`；`disarm()` 调 `on_disarm()` 后刷新状态；`_loading` 标志用于 `refresh()` 重载时防信号环路。
- **测试与截图验证**：`tests/test_trigger.py` 15 项覆盖纯逻辑、叠加取景、对话框与主窗端到端（含 `post=0` 立即 fired、`feed(0.109)` 未到 deadline 仍返回 `None`、`0.111` 才 `fired`、恢复后 normal 二次命中、命令面板过滤执行、非法条件注入拒绝等）；真实 `windows` 平台截图脚本（工作区外 `.perf/shot_trigger.py`）输出 `.perf/trig_{dark,light}_{dialog,frozen,dialog_fired}.png`，确认深/浅色对话框、冻结画面橙色 `⚡T` 零点（约 `t=1.7500s`，可视窗 `1.723–1.830 s`，hit 位于 25% 处）、顶栏按钮与状态卡文案。


---

## 6. 当前验证状态

自动化全量测试命令：

```bash
QT_QPA_PLATFORM=offscreen /home/oxide/anaconda3/bin/python3 -m unittest discover -s tests -v
```

<a id="rust-bench"></a>
### #30 加速验证（2026-12-19）

Linux x86_64、CPython 3.13.9、Rust 1.100.1、release 构建。含 probe-rs 的扩展通过全部 **162 项** Python 测试；`LIVEDEBUG_NATIVE=0` 时 152 项通过，10 项原生专用测试跳过。基础 wheel 的专项测试 20 项通过，跳过 1 项 probe-rs 专用测试。Rust 格式、Clippy 和 CoreDump 稀疏/非对齐批读单测均通过。真实 `UserCtl.elf` 和 `HeavyEngineer_6DOFARM.elf` 的符号、递归类型、函数和行表与 Python 路径逐项对照一致。

在仓库根目录运行 [benchmarks/bench_native.py](benchmarks/bench_native.py)，两条路径交替执行 7 轮，取中位数。默认离线，`--elf` 和 `--render` 可单独省略。

```bash
python -m benchmarks.bench_native --elf /path/to/UserCtl.elf --render
LIVEDEBUG_NATIVE=0 QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests
cargo test --manifest-path native/Cargo.toml --locked --all-features
```

| 项目 | Python | Rust 扩展 | 耗时比 |
| --- | ---: | ---: | ---: |
| UserCtl.elf 符号（1,693,616 字节） | 23.072 ms | 0.358 ms | 64.4× |
| DWARF 类型 | 178.404 ms | 21.552 ms | 8.3× |
| 函数及源码行索引 | 167.473 ms | 4.529 ms | 37.0× |
| 100 万点折线抽稀，1200 px，L1 已预热 | 2.435 ms | 0.081 ms | 30.2× |
| 同条件阶跃抽稀 | 0.095 ms | 0.074 ms | 1.3× |
| Qt 画布重绘及取图，X11，1200 × 640，4 条百万点折线 | 13.069 ms | 4.416 ms | 3.0× |
| 64 个连续 u32 解码，不含硬件 I/O | 32.705 µs | 4.007 µs | 8.2× |

Qt 对照先检查两张画面像素一致。上述重绘耗时仅覆盖波形画布，整机帧率还受窗口合成和其他视图影响。

**真机只读对照**。仅在允许读取的空闲 STM32F407IG 测试板上使用 `--jlink-f407`。本次以 J-Link V9.70、SWD 4 MHz、原有 `JLinkBackend` 的 attach 模式读取 `0x20000000` 起的连续 SRAM，每轮每种路径读取并解码 500 次，共 7 轮，未写入变量、复位或主动停核。脚本在 `finally` 中断开，实测结束已确认探针释放。

| 通道数 | Python 读取及解码（次/秒） | Rust 解码配合相同驱动（次/秒） | 变化 |
| ---: | ---: | ---: | ---: |
| 1 | 4,249.5 | 4,264.7 | +0.4% |
| 4 | 3,561.3 | 3,555.2 | −0.2% |
| 16 | 1,746.2 | 1,784.8 | +2.2% |
| 64 | 635.2 | 652.1 | +2.7% |

小通道数差异很小。连续块的总耗时主要受传输限制。表中计入了解码，不能与下方仅测原始读取的历史峰值直接比较。

**HSS 补测**。同一块板使用原有 J-Link 驱动，设定 1 kHz，每组连续采集 3 秒。直接读取 HSS 批次，对同一份数据分别执行 Rust 与 Python 解码。单通道 2,994 帧、四通道 2,998 帧均逐帧一致。单通道未记录时间戳异常，四通道记录 281 次异常。复测时读取出现停顿，驱动提示 `CPU could not be halted`，随后 USB 探针重新枚举。测试脚本使用 attach，未请求停核、复位或写入。四通道 HSS 的稳定性和异常根因仍待复查，不能由解码一致性推断链路稳定。

应用保留累计 5 次时间戳异常后回退 SWD 的阈值，并将判断提前到批次解码和入队之前。触发阈值的整批样本会被丢弃，避免污染历史数据及后续时间基准。已在启用和禁用扩展两种模式下用模拟 DLL 验证这一行为。

### Windows 渲染优化验证（2026-12-21）

Windows 11 x64、CPython 3.12.10、PySide6 `windows` 平台、Rust release 扩展（`livedebug_native`，API 1）、32 逻辑核、窗口 1366×718 逻辑 / 2049×1077 物理（DPR 1.5），`MockBackend` 采样。

- **自动化测试**：`PYTHONPATH=. python -m unittest discover -s tests`（真实 Windows 平台，非 offscreen）→ `Ran 165 tests in 181.1s / OK (skipped=15)`。跳过项为：无 `gcc` 时依赖编译 ELF 固件的测试（`test_project_and_elf_reload` 3 项、`test_reset_and_hardfault` 4 项）、Linux 专属桌面图标测试及其它探针/环境依赖项。此前为适配 Windows 测试环境修改了：`test_mesh3mf`（`/tmp` → `TemporaryDirectory`）、`test_multiprobes`（假探针脚本在 Windows 写 `.cmd` 包装）、`test_updater_and_windows`（按平台断言 desktop entry/hicolor 图标）、`test_sampling_engine`/`test_qt_app`（HSS 流式等待条件放宽为事件驱动、`try/finally` 收尾）。
- **对比方法**：交替 A/B 进程（`LIVEDEBUG_NATIVE=0` 基线 vs 当前，即 Python+离屏 OpenGL 回读 vs Rust 抽稀+软件光栅），每场景 3 轮取中位数，见 `.perf/ab_driver.py`（工作区外临时脚本，未入库）。机器存在 10–30% 的外部 CPU 负载，单次数据波动明显，故只用交替中位数比较。

| 实时场景（Mock，4 s） | wave_fps | paint 中位 (ms) | 光栅/GL (ms) | 采样率 (Hz) | drain_lag p95 (ms) |
| --- | --- | --- | --- | --- | --- |
| 4ch 折线 1 ms | 37.9 → 52.4 | 13.96 → 4.63（3.0×） | 8.20 → 0.63（13.0×） | 1036 → 1002 | 36 → 6 |
| 4ch 阶跃 1 ms | 45.2 → 50.3 | 12.60 → 4.66（2.7×） | 7.83 → 0.62（12.6×） | 968 → 1002 | 22 → 21 |
| 16ch 折线 1 ms | 20.2 → 35.2 | 19.10 → 9.41（2.0×） | 10.19 → 2.03（5.0×） | 983 → 982 | 68 → 37 |
| 16ch 阶跃 1 ms | 20.2 → 31.3 | 20.82 → 8.37（2.5×） | 11.54 → 1.69（6.8×） | 1034 → 996 | 68 → 37 |
| 16ch 折线 0.5 ms | 23.2 → 28.3 | 17.21 → 9.49（1.8×） | 8.95 → 1.66（5.4×） | 848 → 1562（1.8×） | 53 → 37 |
| 4ch 折线 1 ms + 3D 姿态 | 38.5 → 58.8 | 14.08 → 3.65（3.9×） | 8.48 → 0.64（13.3×） | 1002 → 1024 | 36 → 21（pose_fps 28.4 → 41.6） |

| 离屏重绘 4×100 万点，1200×640@1.5 | grab 总耗时 (ms) | render 总耗时 (ms) | 抽稀/次 (ms) |
| --- | --- | --- | --- |
| 折线 | 29.9 → 9.22（3.2×） | 11.72 → 3.18（3.7×） | 2.93 → 0.20（14.7×） |
| 阶跃 | 14.42 → 9.40（1.5×） | 10.28 → 3.45（3.0×） | 0.15 → 0.21 |
| 散点 | 10.72 → 5.75（1.9×） | 5.69 → 0.64（8.9×） | 0.14 → 0.18 |

- **结论与边界**：渲染计算本身（原 GL FBO + 回读）在 Windows 上提速 5–13×，100 万点折线抽稀提速约 15×，离屏合帧耗时降为 1/3 左右；整帧 `paintEvent` 剩余约 3.5–4 ms 已几乎全是 Qt 位图合成与 backing-store 提交（`drawPixmap` 整帧 ~0.9–1.3 ms ×2 + `drawImage` ~0.5 ms，微基准验证 `toImage()`/`QPixmap→QImage` 转换反而更慢），端到端帧率上限受 60 Hz 显示刷新与 8 ms drain 定时器/15 ms 渲染门控约束。若需继续下探，方向是绕开 `_frame_pix` 二次整帧拷贝或改用 GPU 合成呈现，而不是继续优化光栅内核。
- **`benchmarks/bench_native.py --render` 说明**：软件光栅由 `_native_core` 在渲染器构造时绑定，`bench_render` 中 `patch(core, "native_core", None)` 只切换 Python 抽稀回退与 GL 回退，不关闭原生光栅；两条路径耗时差因此主要来自抽稀与回退逻辑。

### 可用性层验证（2026-12-22）

Windows 11 x64、CPython 3.12.10、PySide6 `windows` 平台（真实窗口，非 offscreen）、Rust release 扩展，`MockBackend` 采样。

- **自动化测试**：`PYTHONPATH=. ./.venv/Scripts/python.exe -u -m unittest discover -s tests -v` → **`Ran 176 tests in 198.981s / OK (skipped=15)`**（165 项既有 + 11 项新增 [test_studio_usability.py](tests/test_studio_usability.py)，0 失败 0 错误；跳过项与上一轮相同：无 `gcc` 的 ELF 编译用例、Linux 专属图标用例等）。
  - 新增 11 项：`TestStudioPureLogic` 6 项（欢迎面板布局/命中/边界、面板绘制像素非空且主卡与背景可区分、4 场景 `wave_state` 完整性、`CommandItem` 多关键词/大小写匹配、快捷键速查覆盖核心键、`ScenarioCard` 点击发信号）；`TestStudioMainWindow` 5 项（空画布绘制欢迎面板 → 模拟鼠标点击主卡 → 直接启动 FOC 演示并采到样本且面板消失、跳过引导 + palette/hub 动作与弹窗缓存、`run_demo("dsp"/"pose")` 视图/绑定/窗口替换、场景库 `choose("waves")` + 命令面板过滤执行分屏/演示场景、顶栏 `demo_btn.click()`）。
- **真实界面截图检查**：`.perf/shot_studio.py`（真实 `windows` 平台）输出 `.perf/studio_{welcome,foc,dsp,pose,hub,palette,shortcuts}.png` 与 `.perf/studio_light_*.png`，逐张检查深/浅色欢迎面板排版、FOC 三子图（3 s 窗 ~1 s 填满大半画布）、DSP 波形+FFT 频谱双窗分屏（峰值标注 5.0/8.9/20.1 Hz）、3D 姿态+欧拉角分屏、演示场景库四卡片、命令面板搜索「分屏」、快捷键表。
- **冷启动首帧阻塞（环境现象，非本次改动）**：在本机冷进程中 `LiveDebugMainWindow.show()` 后的第一次 `QApplication.processEvents()` 约阻塞 `0.44–0.52 s`（首次字体/样式/绘制初始化；`7f6eed6` 基线同样复现 `0.44 s`）。因此只跑包含紧等待窗口（0.25–0.35 s）用例的子集会偶发超时失败（如 `test_real_mcu_halt_and_resume_pause_mode`、`test_mainwindow_hss_streaming_and_swd_fallback`、组合框弹窗 `isVisible()` 用例）；用 `git worktree` 检出 `7f6eed6` 基线单独运行得到完全相同的 4 项失败。按完整套件顺序执行时前序模块已预热 Qt，176 项全部通过。若后续单独调试这些用例，可先同步 `grab()`/`processEvents()` 或增大等待窗口；不要误判为可用性层回归。

### 触发功能验证（2026-12-22）

Windows 11 x64、CPython 3.12.10、PySide6 `windows` 平台（真实窗口）、Rust release 扩展，`MockBackend` 采样，`LIVE_DEBUG_DISABLE_AUTO_UPDATE=1` 与临时 `XDG_CONFIG_HOME`（测试隔离）。

- **自动化测试**：`PYTHONPATH=. ./.venv/Scripts/python.exe -u -m unittest discover -s tests -v` → **`Ran 191 tests in 271.802s / OK (skipped=15)`**（既有 176 项 + 新增 [test_trigger.py](tests/test_trigger.py) 15 项，0 失败 0 错误；跳过项与上一轮相同）。
  - 新增 15 项：`TestTriggerEnginePure` 8 项（配置校验/清洗往返/危险表达式拒绝、上升沿首帧基准+缺源忽略+`hit→HIT→fired` 仅一次+再 arm、下降沿 `post=0` 立即 fired、高/低电平任意帧命中、条件表达式点号别名求值/缺失变量 error 回 IDLE、`condition_env`/`trigger_expr_ident`、摘要格式与解除）；`TestTriggerOverlayPure` 2 项（400 点 sin 波形 `set_trigger_marker` 取景比例/绘制/`_release_trigger_view`/clear/reset、空数据与 NaN 忽略）；`TestTriggerDialog` 1 项（默认值、collect/apply 保存、条件缺表达式/空源/回调拒绝时报错、解除回调、refresh 预载配置）；`TestTriggerMainWindow` 4 项（FOC 演示端到端：`apply_trigger` → 自动暂停 MCU 与冻结画面 → 按钮"已触发"/fired、日志含"⚡ 触发命中"与"已冻结并暂停 MCU 内核"、样本尾超 `hit_t ≥ 59 ms`、canvas `_trigger_view` 为 0.06/0.75 跨度且 hit 在 25%、`grab()` 后 `_view` 一致；恢复后清 marker 不 re-arm 且继续采样；normal 模式恢复自动重新武装并二次命中；命令面板"触发"过滤与解除、应用缺失源报错、快捷键 `Ctrl+T`；新 demo 重置触发与 disconnect 清理）。
- **真实界面截图检查**：工作区外 `.perf/shot_trigger.py`（真实 `windows` 平台）输出 `.perf/trig_{dark,light}_{dialog,frozen,dialog_fired}.png`，逐张核查：深/浅色触发设置对话框排版、冻结画面橙色 `⚡T` 触发零点线（徽标 `⚡ T t = 1.7500s`，时间窗约 `1.72–1.83 s`，hit 距左 25%）、顶栏 `⚡ 已触发` 按钮与状态卡"MCU 已暂停 / 已触发 @ t=1.7500s · 画面已冻结（MCU 已暂停）"。
- **冷启动首帧阻塞（环境现象）**：完整套件顺序执行时前序模块已预热 Qt，191 项全部通过；单独运行包含紧等待窗口的子集仍可能受 `show()` 首帧 ~0.44–0.52 s 阻塞影响（与 5.10 记录相同，非触发功能回归）。
- **测试隔离修复（2026-12-22）**：全量回归时发现两个用例会污染真实用户环境——[test_updater_and_windows.py](tests/test_updater_and_windows.py) `test_custom_directory_install_and_artifacts` 以 `create_desktop=True` 调用 `install_to_directory()`，把真实桌面与开始菜单的 `Live Debug.lnk` 改写到 `%TEMP%\tmp*\CustomPath\MyLiveDebug`；`test_windows_launchers_encoding_direct_pythonw_and_startup_log` 的 `_report_startup_error` 用例未隔离 `LOCALAPPDATA`，在 `%LOCALAPPDATA%\live_debug\startup_error.log` 留下伪造的 `ImportError: DLL load failed while importing QtWidgets`。已改为 `create_desktop=False, create_start_menu=False`、临时 `APPDATA`/`LOCALAPPDATA` 并断言不创建真实快捷方式、日志落在临时目录内；同时重建了指向工作区最新代码的桌面与开始菜单快捷方式（`pythonw.exe` + `main.py`，图标 `assets/icon.ico`）并清理上述伪造日志。单独运行 `test_qt_app_main_handles_none_stdio_without_sys_shadowing` 时因无真实 `QApplication` 而 `QIcon` 构造失败退出（全量顺序执行不受影响），仅影响单测隔离运行。

### 既有真机验证记录

- 仓库迁移时已确认全部 **141 项** 自动化测试通过（0 失败，0 跳过；其中 `ea37c6a` 基线 140 项通过 + 迁移时新增 1 项 `SUT-DTS` 旧地址自动迁移与安装资产校验单测；另在高强度 GC 阈值 `gc.set_threshold(150, 3, 3)` 下加跑过 26 项关键并发/生命周期集成测试）；另在 `DISPLAY=:1` 实窗桌面完成真实启动、Reset Run/Halt 与 HardFault 一键诊断弹窗验证，以及**三款真实硬件探针在 `STM32F407IG` 上的标准化基准测试**（`1 / 4 / 16 / 64` 通道连续/分散、`1000 / 2000 Hz` 闭环及 `HSS`，全程 `err=0`）：
  - **`Horco CMSIS-DAP`**（`OpenOCDBackend`，`4 MHz / 8 MHz`）：`1ch` 最高 **`3,358.7 / 4,717.8 Hz`**（RTT p50 `0.28 / 0.20 ms`）；`4ch 合并` **`2,137.7 / 3,555.9 Hz`**；`16ch 合并` **`982.5 / 1,466.8 Hz`**；`64ch 合并` **`309.2 / 511.3 Hz`**（`127.8 KiB/s`）；`4ch/16ch 分散`（8 MHz）`1,259.5 / 332.8 Hz`；8 MHz 下 `1000/2000 Hz`（1ch & 4ch）均 `skips=0`；
  - **`ST-Link V2`**（`4 MHz`）：优化后路由首选 `STLinkGdbServerBackend`（连接 `0.11 s`），`1ch` **`3,554.3 Hz`**（RTT p50 `0.26 ms`，对比 OpenOCD `2,498.4 Hz` 提升 +42%）、`4ch 合并` **`2,818.6 Hz`**、`16ch 合并` **`1,506.4 Hz`**、`64ch 合并` **`553.7 Hz`**（`138.4 KiB/s`）、`4ch/16ch 分散` `897.8 / 223.1 Hz`、`1000/2000 Hz`（1ch & 4ch）均 `skips=0`；实测验证 GDB 流水线发送 `m` 包会导致 `ST-LINK_gdbserver` 跌至 `24.2 Hz`，已确认必须保持顺序 `NoAck` 收发；
  - **`SEGGER J-Link V9.70`**（`SN 29734569`，`4 MHz / 12 MHz`）：`1ch` **`4,281.3 / 5,369.4 Hz`**（RTT p50 `0.22 / 0.17 ms`）、`4ch 合并` **`3,568.3 / 4,485.6 Hz`**、`16ch 合并` **`1,822.8 / 2,549.4 Hz`**、`64ch 合并` **`677.2 / 1,016.9 Hz`**（`254.2 KiB/s`）、`4ch/16ch 分散`（12 MHz）`1,369.4 / 342.7 Hz`、`1000/2000 Hz`（1ch & 4ch）均 `skips=0`、`HSS @ 1000 Hz` 实测 `995.1–996.4 Hz`（`glitch=0`）；此前在 `DISPLAY=:1` 实窗 `UserCtl`（波形+3D双窗）亦稳跑 `2000 Hz`（`1996 Hz`, `skip=1`）。

**尚未在真实硬件 / 打包环境执行的验证项**：

1. **其余真机链路与 RTT/在线写入联调**：挂载真实含 `SEGGER_RTT.c` 固件板卡的 `J-Link` / `ST-Link` / `CMSIS-DAP` 上下行 RTT 与高刷 `JustFloat` 实测、`probe-rs` / `pyOCD` 高刷采样、J-Link/OpenOCD 的 `#15` 真机 HardFault 现场读取、真机 `.svd` 外设寄存器读写以及多级指针/位域在线写回表现。
2. **#30 补测**：在适合短暂停核的板卡上单独验证新 probe-rs USB 直连，补测 Windows 扩展构建、J-Link 多通道 HSS 稳定性和其他探针的持续采集。
3. **跨平台打包验证**：`make app`（PyInstaller）与 `packaging/windows_installer.iss`（Inno Setup）成品在实体 Windows / Linux 桌面环境的安装、自更新与运行时验证。

---

## 7. 剩余待办事项（按推荐优先级排序）

### 当前优先项与后续阶段

按最新要求，先实施 **#30**。后续保留原建议的五个阶段及长期优化方向，表中只列各阶段重点，其他选项见第 3 节。重点关注 #19、#31、#43、#47、#64。

| 阶段 | 重点编号 | 目标 |
| --- | --- | --- |
| 当前 | #30 | Rust 扩展已接入，继续补测直连驱动和跨平台打包。 |
| 第一阶段 | #9、#14、#52 | 完善日常观测、虚拟通道分析和安全调参。 |
| 第二阶段 | #21、#31、#33、#40 | 评测控制性能并对比实验与参数版本。 |
| 第三阶段 | #19、#20、#44、#46 | 建立机械臂数字孪生并量化跟踪误差。 |
| 第四阶段 | #28、#43、#50、#53 | 联调整车多板、多协议和实时任务。 |
| 第五阶段 | #47、#57、#58、#60、#64 | 联通仿真、AI 与机器人实机实验。 |
| 长期优化 | #29、#30 | 结合固件录制和实测瓶颈持续优化采集与计算。 |

### 待补验证

1. **真机 RTT 固件与其余探针/写入回归验证**：在烧录 `SEGGER_RTT.c` 的实体板卡上验证 J-Link 原生与 ST-Link/CMSIS-DAP 通用 SWD RTT 上下行与高刷帧流吞吐，并补齐 `probe-rs` / `pyOCD` 高刷采集、J-Link/OpenOCD/ST-Link 的 `#11`–`#13`、`#15` 与 `#16` SVD 外设寄存器真机稳定性回归，以及 `#8` 触发命中后自动停核冻结现场在实体探针上的验证。

2. **跨平台打包**：在 Windows 和 Linux 实体桌面验证安装、自更新和启动，分别覆盖纯 Python 与可选 Rust 版本。

### 中期高价值 P1 功能补齐（建议顺序）

1. **`#9` 虚拟数学通道（Math Channels）**：基于安全 AST 表达式求值支持多变量运算、滤波与微积分，并直接参与波形绘制、XY 相图、FFT 与 A/B 统计拟合。
2. **`#14` 安全调参面板**：提供步进微调、硬限幅上下限防飞车与一键回滚。

### 长期壁垒 P2 & 架构扩展 P3

1. **P2 波形+3D 独家协同功能**：
   - `#19` URDF 多连杆关节树、`#20` 3D 目标幽灵对照体 + 物理矢量动态箭头
   - `#21` 阶跃响应自动评测与幽灵对比曲线
   - `#22` 异常黑匣子 + Fault 写保护停机 + 一键诊断报告
2. **P3 多协议后端与内核重构**：
   - `#25` SWO/ITM Trace、`#27` XRDAP、`#28` 串口/CAN/TCP/UDP 流式协议、`#29` 固件录制器。`#30` Rust 核心下沉已提前实施。（`#23` AI/MCP 调试与闭环控制、`#24` SEGGER RTT、`#26` 多探针扩展已完成）

### 来自 GIMBAL 的建议功能 · BMI088 陀螺仪一键全温标定

**状态为待评估，尚未集成。** 需求来自 DTS2027-HeavyEngineer 的 HeavyEngineer_Gimbal。目标是让换板后的开发者在 LiveDebug 内完成温度循环、拟合、验证和参数导出。

- **准备与权限**。从 ELF 映射温度、温控目标、原始三轴角速度、加速度、采样间隔、故障码及电机状态。默认只读，确认电机失能、板子静止且获得写入授权后才调整温控目标。保存原目标和连接状态。
- **采集与保护**。支持板端环形缓冲和帧序号检查，区分板端采样率与界面刷新率。按可配置的稳定条件自然降温、分级升温。遇到移动、掉电、过温、漏帧或断连时暂停并标记无效区段。结束或取消时恢复原目标并读回核验，断连时明确提示恢复未确认。
- **拟合与交付**。逐轴对比分段线性和一至三次多项式，分开训练与独立验证循环。显示实测温区、升降温差异、残差及补偿前后航向曲线。导出含板卡标识、单位和适用范围的 JSON、C 头文件及报告，默认不自动烧录。
- **参考验收**。用 GIMBAL 的两轮实测数据回放，确认能排除断电段、复现三轴模型并防止启动零偏重复扣除。参考工程中的 `HeavyEngineer_Gimbal/HANDOVER.md` 和 `HeavyEngineer_Param/Gimbal/data/bmi088_temp_20261220.json`。
