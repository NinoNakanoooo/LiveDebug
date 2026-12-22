<h1 align="center">
  <a href="https://github.com/Oxideeee/LiveDebug/releases">
    <img src="assets/icon.png" width="144" height="144" alt="LiveDebug Logo" /><br>
  </a>
</h1>

<p align="center">
  <a href="README.md">English</a> |
  <b>简体中文</b> |
  <a href="#-快速安装">快速安装</a> |
  <a href="#-界面预览">界面预览</a> |
  <a href="#-核心特性">核心特性</a> |
  <a href="https://github.com/Oxideeee/LiveDebug/issues">问题反馈</a>
</p>

<div align="center">

[![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![PySide6](https://img.shields.io/badge/UI-PySide6%20M3%20Glass-41CD52?style=flat-square&logo=qt&logoColor=white)](pyproject.toml)
[![OpenGL](https://img.shields.io/badge/3D-OpenGL%203.3%20MSAA-5586A4?style=flat-square&logo=opengl&logoColor=white)](live_debug/qt_pose.py)
[![Platform](https://img.shields.io/badge/Platform-Linux%20%7C%20Windows%20x64-2563EB?style=flat-square)](#-快速安装)

</div>
<div align="center">

[![Version](https://img.shields.io/badge/Version-v0.2.2-0EA5E9?style=flat-square)](https://github.com/Oxideeee/LiveDebug/releases)
[![Probes](https://img.shields.io/badge/Probes-J--Link%20%C2%B7%20CMSIS--DAP%20%C2%B7%20ST--Link%20%C2%B7%20probe--rs%20%C2%B7%20OpenOCD-14B8A6?style=flat-square)](#-多探针与工程工作区)
[![GitHub Stars](https://img.shields.io/github/stars/Oxideeee/LiveDebug?style=flat-square&logo=github&color=F59E0B)](https://github.com/Oxideeee/LiveDebug/stargazers)
[![License](https://img.shields.io/badge/License-MIT-6366F1?style=flat-square)](LICENSE)

</div>

# LiveDebug

**LiveDebug**（包名 `live-debug`）是一款适配 **Linux** 与 **Windows** 的嵌入式免改固件实时变量调试器、高频示波器与 GPU 加速 3D 姿态可视化桌面工具。直接解析 `.elf` / `.axf` 的 DWARF 符号布局，通过 SWD 探针（`J-Link`、`CMSIS-DAP`、`ST-Link`、`probe-rs`、`OpenOCD`、`pyOCD`、`GDB Server`）实时读写芯片 RAM；无真机时亦可启用内置 `MockBackend` 完整体验。

**[快速安装](#-快速安装)** · **[操作速查](#%EF%B8%8F-操作速查)** · **[目录与测试](#-目录结构与测试)**

> **复刻声明**：本项目复刻自原作者 **CHY** 的开源项目 **[Oxideeee/LiveDebug](https://github.com/Oxideeee/LiveDebug)**。本仓库在其上游版本基础上继续开发了 Windows 端波形软件光栅渲染加速、Windows 平台测试适配、示波器触发引擎，以及可用性改进（引导面板、一键演示场景库、命令面板、快捷键速查）。原作者及上游全部贡献者的著作权与 **MIT** 许可证完整保留（见 [LICENSE](LICENSE)），上游原始快照提交保留在 Git 历史中以追溯来源。

觉得好用的话，欢迎点亮右上角 Star 支持持续更新！

---

# 🌠 界面预览

**实时波形示波器 & 悬浮毛玻璃胶囊 — 支持多级结构体/指针展开、就地改写 RAM 与中键固定时间标尺。**

![Waveform and HUD Showcase](media/showcase_wave.png)

**GPU 加速 3D 姿态与模型联动 — OpenGL 3.3 Core + 4× MSAA 渲染 `.3mf` / `.stl` 模型、轨迹跟踪与暂停检查。**

![3D Pose Showcase](media/showcase_pose.png)

**Material Design 3 渐变毛玻璃工作区 — 内置 12 套深浅主题、自定义桌面背景与实时同步模糊透视。**

![Settings and Theme Showcase](media/showcase_settings.png)

---

# 🌟 核心特性

## 免改固件 ELF / DWARF 变量调试

- 🔍 **符号模糊检索与无限展开**：`Ctrl+K` 检索 `.symtab` / DWARF 符号，支持结构体、联合体、数组及**多级指针动态追踪**（`p->member`、`*p`、`**pp`、`p[i]`，内置循环引用与空指针/外设地址防护）。
- 🧩 **位域、枚举与多进制缩放**：兼容 DWARF2–5 位域与枚举解码；右键切换 `自动 / Dec / Hex / Bin / ASCII / Q15 / Q24 / Q31`，波形纵轴与历史表同步无损缩放。
- ✏️ **行内安全改写 RAM**：双击变量数值即可原地写入十进制、`0x`、`0b`、枚举名或向量；位域字段自动执行 Read-Modify-Write 不误伤同字其它控制位。
- 🔄 **ELF 自动热重载与源码定义定位**：监听固件重编译防抖重载，按变量名无缝迁移动态地址与结构体偏移并保留采样历史；同时解析 DWARF 变量声明源文件与行号（`DW_AT_decl_file` / `DW_AT_decl_line`），在变量索引悬浮提示及 AI 查询中直达源码定义。

## 高频实时示波器与分析

- ⚡ **2000+ Hz 稳定采集**：支持 `0.10–5000 ms` 周期调度，自动适配 `J-Link HSS` 硬件缓冲与连续地址块合并 SWD 轮询，状态栏实时反馈实测采样率与跳拍诊断。
- 📈 **百万点流畅渲染**：NumPy 环形缓冲 + 多级 Min/Max 金字塔实现 `O(log N)` 切窗抽稀，支持 `阶跃 / 折线 / 散点`、`1–4` 联动子图与单通道 `0–1` 归一化。
- 📐 **A/B 双标尺、拟合与频谱**：测量 `Δt`、`1/Δt`、`B - A`、`RMS / 均值 / 峰峰值`，支持 8 模型时间函数拟合、区间 FFT 频谱与实时 `XY` 相平面图。
- 🎯 **示波器触发与后窗冻结**：`Ctrl+T` 或顶栏 `⚡ 触发` 打开触发设置，支持上升沿 / 下降沿 / 高电平 / 低电平 / 安全条件表达式（如 `sin_5hz > 0.3`，可引用任意已观测变量或 `rtt.ch0` 别名），可设定预触发占比与后窗长度；命中后自动采满后窗、冻结画面并暂停 MCU 内核，波形以橙色 `⚡T` 标出触发零点并自动取景；支持单次与正常（恢复运行后自动重新武装）双模式，并可随时解除或重新武装。
- 📁 **无损导出与离线回放**：导出微秒级原始时间戳 CSV，或导入外部 `.csv` / `.tsv` 日志直接进入时光机回放。

## 3D 姿态与时光机双向回放

- 🧊 **最多 10 个独立 3D 物体**：支持内置几何体与 `.3mf` / `.stl` 模型（自动解析材质与多色分色），可绑定四元数、欧拉角或 `3×3` / `4×4` 矩阵与视角跟随。
- ⏱️ **波形 ↔ 3D 时光机同步**：按 `Space` 或点击暂停执行真 MCU 内核停机并弹出回放栏；拖动时间轴同步驱动 3D / XY / HUD 历史值，或点击 / `Alt+左键` 拖拽 3D 轨迹反向定位波形时刻。

## CMSIS-SVD、内存监视与 HardFault 诊断

- 📟 **CMSIS-SVD 外设寄存器视图**：自动扫描本机 STM32CubeIDE / Ozone `.svd` 并匹配芯片型号，默认跳过 `WO` 与带 `readAction` 读副作用寄存器，支持差异高亮与位域 RMW 写入。
- 🧱 **原始 Memory Hex Dump**：支持 `8 / 16 / 32-bit` 小端查看、符号/`*ptr` 快速跳转、ASCII 对照、变动高亮、双击写回及 `.bin` / `.txt` 导出。
- 🩺 **Cortex-M HardFault 一键诊断**：瞬停读取 `CFSR` / `HFSR` / `MMFAR` / `BFAR` 与 `MSP`/`PSP` 异常栈帧（自动识别 FPU 与 `STKALIGN`），结合 DWARF `.debug_line` 精准反解出错源码行。

## 多探针、SEGGER RTT 与工作区

- 🔌 **多探针统一调度**：支持 `SEGGER J-Link`、`CMSIS-DAP / DAPLink`、`ST-Link`、`probe-rs`、`OpenOCD`、`pyOCD` 与远程 `GDB Server`，一键扫描接入探针与便携式 `.livedebug` 多工程档案。
- 📡 **全探针兼容 SEGGER RTT**：双栈自动适配 **J-Link 原生硬件 RTT** 与 **SWD 通用 `_SEGGER_RTT` 环形缓冲区**（`ST-Link` / `CMSIS-DAP` / `OpenOCD` / `pyOCD` 无需 J-Link 亦可运行），提供 ANSI 彩色终端、历史命令下行交互，并支持 **JustFloat** / **定长二进制帧流**直接入图（`rtt.ch*`）。
- 🤖 **本地 AI / MCP 调试接口与闭环控制引擎**：提供严格仅监听 `127.0.0.1` 的 HTTP + MCP 双模网桥（支持 `python -m live_debug.mcp` stdio 与 Streamable HTTP `/mcp`），内置 18 个 `ld_*` 工具，支持 AI 查询变量/源码位置/FFT 统计/SVD 外设/HardFault 现场、编排波形与 3D 视图、注入内建正弦/方波/AST 安全表达式/LQR/`.npz` MLP，并通过单次往返端点 **`POST /controller/step`** 对接外部 PyTorch/ONNX 神经网络；采用 **方案 X** 安全策略（默认仅只读与 `shadow` 虚拟影子曲线对比，显式解锁写入后方允许写 RAM/控制内核，并带 `[min, max]` 硬限幅、看门狗超时自动降级与一键急停）。
- 🪟 **多窗口 M3 桌面**：支持边缘贴靠分屏、12 套精选主题、自定义模糊桌面背景与启动静默检查更新。
- ✨ **零门槛上手与一键演示**：首次启动的空画布直接呈现引导面板（一键体验 / 场景库 / 连接探针 / 变量索引 / 打开工程，均可跳过）；`Ctrl+Shift+D` 或顶栏 `✦ 演示` 无需探针与 ELF 即可在离线 Mock 上启动 4 个精选场景（电机 FOC 电流环、混合信号与 FFT 频谱、3D 姿态与欧拉角、方波/三角/锯齿/PWM 测试波形）；`✦ 演示` 右键或 `+` 菜单打开**演示场景库**；`Ctrl+Shift+P` 打开**命令面板**（搜索并执行运行/停止、分屏、新建各类视图、触发设置/重新武装/解除、工程导入导出、主题设置等 30+ 操作）；`F1` 随时查看完整快捷键与鼠标手势速查。

---

# 📊 实机性能基准

测试平台：**`STM32F407IG`**（`Linux x86_64`，USB 12 Mbps 全速，`PollPacer` + 连续地址块 32 位合并读，全程零误码）：

| 实测指标 | `Horco CMSIS-DAP` (`OpenOCD`)<br>4 MHz / **8 MHz** | `ST-Link V2` (`ST-LINK_gdbserver`)<br>**4 MHz** *(OpenOCD 4 MHz)* | `SEGGER J-Link V9.70` (`JLinkBackend`)<br>4 MHz / **12 MHz** |
| :--- | :--- | :--- | :--- |
| **连接耗时** | `0.05 s` | **`0.11 s`** *(0.56 s)* | `0.10 s` / **`0.09 s`** |
| **1ch 4B 单次读极限** | `3,359 Hz` / **`4,718 Hz`** | **`3,554 Hz`** *(2,498 Hz)* | `4,281 Hz` / **`5,369 Hz`** |
| **1ch 延迟 (`p50` / `p99`)** | `0.28 / 0.45` / **`0.20 / 0.35 ms`** | **`0.26 / 0.47 ms`** | `0.22 / 0.34` / **`0.17 / 0.29 ms`** |
| **4ch 16B 连续合并** | `2,138 Hz` / **`3,556 Hz`** (`55.6 KiB/s`) | **`2,819 Hz`** (`44.0 KiB/s`) | `3,568 Hz` / **`4,486 Hz`** (`70.1 KiB/s`) |
| **16ch 64B 连续合并** | `983 Hz` / **`1,467 Hz`** (`91.7 KiB/s`) | **`1,506 Hz`** (`94.2 KiB/s`) | `1,823 Hz` / **`2,549 Hz`** (`159.3 KiB/s`) |
| **64ch 256B 连续合并** | `309 Hz` / **`511 Hz`** (`127.8 KiB/s`) | **`554 Hz`** (`138.4 KiB/s`) | `677 Hz` / **`1,017 Hz`** (`254.2 KiB/s`) |
| **4ch / 16ch 分散块** *(4 / 16 独立块)* | **`1,260`** / **`333 Hz`** *(8 MHz)* | **`898`** / **`223 Hz`** | **`1,369`** / **`343 Hz`** *(12 MHz)* |
| **1000 / 2000 Hz 闭环稳采** *(4ch 合并)* | **`1000 / 2000 Hz`** (`skips=0`, 8 MHz) | **`1000 / 2000 Hz`** (`skips=0`) | **`1000 / 2000 Hz`** (`skips=0`) |
| **硬件 HSS** | — | — | `996 Hz` (`glitch=0`, V9.70 硬件上限 `1 kHz`) |

表中 HSS 数据来自单通道测试。后续四通道实测出现时间戳跳变，同一 HSS 会话累计异常达到 5 次时，LiveDebug 会丢弃触发回退的批次并切换到 SWD 轮询。详见[实测记录](HANDOVER.md#rust-bench)。

> **块合并优化收益**：相邻结构体/数组合并为单次 SWD 读取后，三款探针的 4 通道与 16 通道采集频率相比分散块均提升 **2.8×–4.4×**；J-Link V9.70 在目标频率超过 `1050 Hz` 时会自动旁路 `HSS` 切换 SWD 块合并轮询。

---

# 📦 快速安装

## 系统适配状态

| 操作系统 | 适配状态 | 支持的安装方式 |
| :--- | :---: | :--- |
| **Linux (x86_64 / ARM64)** | 已适配 | 图形/终端安装向导、`pip`、应用菜单快捷方式、PyInstaller 单文件 |
| **Windows 10 / 11 (64 位)** | 已适配 | 零依赖 WinForms 图形向导、Python 安装向导、`pip`、PyInstaller / Inno Setup |
| **macOS (Apple Silicon / Intel)** | 暂无 | **暂无**（暂未做适配） |
| **其他系统（FreeBSD 等）** | 暂无 | **暂无**（暂未做适配） |

<details>
<summary><b>基础依赖与真机驱动说明</b></summary>

- **Python**：`>= 3.9`（需 64 位）；核心依赖：`PySide6>=6.5`、`numpy>=1.24`、`scipy>=1.10`、`pyelftools>=0.30`。
- **SEGGER J-Link**：连接 J-Link 真机前需安装官方 [J-Link Software Pack](https://www.segger.com/downloads/jlink/)（提供 `JLink_x64.dll` / `libjlinkarm.so`）并安装 `pylink-square`（`pip install -e ".[jlink]"`）；程序会自动检索注册表、`PATH`、各盘符与 STM32CubeIDE 目录，也可通过环境变量 `JLINK_LIB_PATH` 指定。
- **CMSIS-DAP / ST-Link / OpenOCD / probe-rs**：可选 `pyocd>=0.36`（`pip install -e ".[probes]"`），或直接复用本机/STM32CubeIDE 的 `openocd`、`ST-LINK_gdbserver`、`probe-rs` CLI。

</details>

## Windows（Windows 10 / 11 64 位）

**方式 A：图形安装向导（推荐，免预装 Git / Python）**

在 PowerShell 中执行以下一行命令即可启动图形安装器（自动检测/通过 `winget` 安装 64 位 Python 3.12、**默认启用清华 PyPI 镜像加速且失败自动回退官方源**、实时流式显示下载日志并创建桌面快捷方式与卸载脚本）：

```powershell
irm https://raw.githubusercontent.com/Oxideeee/LiveDebug/main/installer/Install-LiveDebug.ps1 | iex
```

若已下载仓库压缩包，解压后直接双击根目录 **`Install-LiveDebug.bat`** 即可。

**方式 B：Python 向导 / 命令行安装**

```powershell
# 图形向导（默认勾选国内镜像，支持 --no-mirror 或 --index-url）
python install_wizard.py

# 静默安装到 D:\LiveDebug
python install_wizard.py --prefix D:\LiveDebug --yes

# 手动克隆安装
git clone https://github.com/Oxideeee/LiveDebug.git
cd LiveDebug
pip install -e ".[jlink]"
python main.py
```

<details>
<summary><b>打包独立 .exe 或 Inno Setup 安装包（Windows）</b></summary>

```powershell
pip install -e ".[jlink,app]"

# 便携单文件 -> dist\live-debug.exe
pyinstaller packaging/live_debug.spec

# 目录版 + Inno Setup 6 安装包 -> dist\installer\
$env:LIVE_DEBUG_ONEDIR = "1"
pyinstaller --noconfirm packaging/live_debug.spec
iscc packaging/windows_installer.iss
```

</details>

## Linux（x86_64 / ARM64）

```bash
git clone https://github.com/Oxideeee/LiveDebug.git
cd LiveDebug

# 方式 A：图形/终端安装向导（自选目录、创建独立 .venv 与桌面菜单）
python3 install_wizard.py
# 或非交互安装：python3 install_wizard.py --prefix ~/Apps/LiveDebug --yes

# 方式 B：直接 pip 安装
pip install -e ".[all]"    # 完整 J-Link + pyOCD 多探针支持（或按需 ".[jlink]" / "."）
live-debug                 # 或 python3 main.py

# 方式 C：应用菜单快捷方式与单文件打包
make desktop               # 卸载：make uninstall-desktop
make app                   # PyInstaller 输出 dist/live-debug
```

## 可选 Rust 加速

常规安装无需 Rust。使用 LiveDebug 所在的 Python 环境，在完整源码仓库根目录安装扩展后重启应用。源码构建需要 Rust 工具链（含 Cargo）和本地链接器。已验证 Linux x86_64 与 Windows 11 x64。

```bash
python -m pip install ./native --config-settings="build-args=--locked"
python -c "from live_debug.native import status; print(status)"
```

输出 `native` 表示扩展已加载。它加速 ELF/DWARF 解析、静态采样解码、密集波形抽稀，并提供波形软件光栅器 `wave_raster`（预乘 RGBA8888、多线程条带），默认绘制波形并替代原先的离屏 OpenGL FBO + 回读路径，仅在扩展不可用或光栅出错时回退 OpenGL。未安装、接口不兼容或启动前设置 `LIVEDEBUG_NATIVE=0` 时自动使用 Python。应用自更新不会重新编译扩展，必要时重新执行安装命令。可运行 `python -m benchmarks.bench_native --elf firmware.elf --render` 比较两条路径的耗时，详见[实测记录](HANDOVER.md#rust-bench)。

<details>
<summary>实验性 probe-rs USB 直连</summary>

常规探针驱动不变。要启用直连，请安装含 `probe-rs` 的扩展（Linux 构建还需要 `pkg-config` 和 libudev 开发包）。

```bash
python -m pip install ./native --config-settings="build-args=--features=probe-rs --locked"
```

启动前设置 `LIVEDEBUG_PROBE_RS=native` 并选择 **probe-rs**。支持 SWD、Cortex-M 内核 0。单探针可留空，多探针使用 `VID:PID:SERIAL` 指定，远程 `host:port` 仍走 GDB。直连失败时不会自动改用其他驱动。取消该环境变量即可恢复默认路径。

**注意**：probe-rs 连接或释放会话时可能短暂停核、清除硬件断点。请勿与其他调试器共用，也请勿用于要求持续运行的目标。当前直连仅通过离线验证。

</details>

## 软件更新

- **内置自动更新**：每次启动后台静默检测 `Oxideeee/LiveDebug`，仅发现新版时弹窗提示一键升级；也可在 `⚙ 设置 -> 采集与存储 -> 立即检查更新` 手动触发。
- **Git 手动更新**：`git pull --ff-only origin main`

---

# ⌨️ 操作速查

| 区域 | 操作 | 作用 |
| :--- | :--- | :--- |
| **全局快捷键** | `Ctrl+K` / `Ctrl+L` / `Space` / `Ctrl+T` / `Ctrl+Shift+D` / `Ctrl+Shift+P` / `F1` | 打开变量索引 / 展开收起日志抽屉 / 内核级暂停或恢复 / 打开触发设置 / 一键体验离线演示 / 打开命令面板 / 快捷键与操作说明 |
| **顶栏控制区** | 目标胶囊 / `+` / `✦ 演示` / `⚡ 触发` / `复位 ▾` / `故障诊断` / `AI 接口` | 切换探针与工程、增删组件、一键演示（右键选场景）、示波器触发设置（悬停看当前规则与命中状态）、Reset Run/Halt、HardFault 诊断或开启本地 AI/MCP 网桥 |
| **空画布引导** | 点击卡片 / `跳过引导 ✕` | 一键演示、演示场景库、连接探针/选择 ELF、变量索引、打开工程/导入 CSV，或关闭本会话引导 |
| **变量胶囊** | 拖动 `⋮⋮` / 双击标题栏 | 移动胶囊位置 / 恢复默认左上角 |
| **变量胶囊** | 拖行排序 / 双击数值 / 右键菜单 | 调整顺序 / 就地写入 / 切换进制与 Q-format、跳转内存、3D 绑定 |
| **波形画布** | 左拖 / 滚轮 / 中键 / `Alt+左键` | 平移 / 缩放 / 固定时间标尺 / 拖动时光机游标同步全视图 |
| **触发状态** | 顶栏 `⚡ 触发` / `Ctrl+T` / 命令面板 | 配置沿/电平/条件表达式触发；命中后自动冻结并暂停 MCU，画布以 `⚡T` 标出触发零点；恢复运行后单次模式清标记、正常模式自动重新武装 |
| **3D 画布** | 左拖 / 右拖 / 滚轮 / 点击轨迹 | 旋转 / 平移 / 缩放 / 反向定位波形至该轨迹点精准时刻 |

---

# 📁 目录结构与测试

```text
LiveDebug/
├── main.py                  # 免安装直接启动入口（自动检测 PySide6 环境）
├── install_wizard.py        # 跨平台图形/终端安装向导
├── Install-LiveDebug.bat    # Windows 一键启动图形安装器入口
├── installer/               # Windows 零依赖 PowerShell WinForms 安装器
├── live_debug/              # 核心源码包（PySide6、DWARF、多探针、OpenGL、SVD、Fault）
├── native/                  # 可选 Rust 扩展（PyO3、gimli、probe-rs）
├── packaging/               # PyInstaller .spec、Inno Setup .iss 与发布工作流模板
├── assets/                  # 应用图标 (svg / png / ico) 与矢量控件资源
└── tests/                   # 单元测试与无头 PySide6 集成测试
```

运行完整自动化测试套件（自动启用 Mock 模式，无需连接真实硬件）：

```bash
QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests -v
```

---

# 贡献者

CHY 维护 LiveDebug，Codex 协助开发了 Rust 扩展并编写了 [AI 协作规范](AGENTS.md)，Gemini 协助完成了仓库迁移与相关维护，WorkBuddy（DeepSeek）协助完成了 Windows 端波形渲染加速、平台测试适配、示波器触发引擎，以及引导面板/一键演示/命令面板/快捷键速查等可用性改进。

---

# 📄 开源许可

本项目采用 [MIT License](LICENSE) 开源。`live_debug/vendor/` 中内置的纯 Python 回退库保留各自原始许可证：[LICENSE.pyelftools](live_debug/vendor/LICENSE.pyelftools)（Public Domain / Unlicense）与 [LICENSE.pylink.md](live_debug/vendor/LICENSE.pylink.md)（Apache License 2.0）。
