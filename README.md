# 经典控制实验室（ControlLab）

> 本地 Python/Tkinter 控制系统实验台：把 **采集 → 处理 → 辨识 → 控制 → 复盘** 串成有记录、可复查的调试闭环；没有硬件时，纯仿真也能独立使用。

ControlLab is a local, offline workbench for control experiments: acquire data, process signals, identify models, simulate and tune controllers, then review the recorded response. Simulation works without hardware; acquisition expects a device that streams `CL1` frames over a Windows COM port (USB serial or Bluetooth SPP). This is a source-run project, not a hardware-validated or packaged release.

Gitee：<https://gitee.com/apracity/control-theroy>

## 界面截图

以下为 1460×940 实际运行截图（只截取应用客户区，不含系统标题栏与桌面）：

| 采集验证 | 数据处理 |
| --- | --- |
| ![采集验证](docs/screenshots/debug.png) | ![数据处理](docs/screenshots/signal.png) |

| 建模辨识 | 控制调试 |
| --- | --- |
| ![建模辨识](docs/screenshots/data.png) | ![控制调试](docs/screenshots/sim.png) |

| 实测复盘 |
| --- |
| ![实测复盘](docs/screenshots/review.png) |

截图来自 `python verification\run_full_tests.py` 的真实窗口捕获，不使用示意图或生成图；图标见 `assets/control_lab_black_yellow.ico`。

## 功能概览

| 环节 | 主要能力 | 边界 |
| --- | --- | --- |
| 01 采集验证 | 模拟采集、CSV 导入与列映射、Windows COM / 蓝牙 SPP 接收；保留设备序号与原始时间 | 需要设备按 [CL1 协议](protocol.md) 发送数据；软件只接收，不向设备下发参数 |
| 02 数据处理 | 查看时间、原始 `y`、实际输入 `u`、目标 `r`；滤波前后与残差对比 | `r` 不是测量真值，滤波更平滑也不等于更准确 |
| 03 建模辨识 | 一阶惯性、二阶振荡、积分惯性、双积分对象自动比较；验证误差与候选差异 | 激励不足或候选难区分时会限制应用，模型不代表真实对象全部动态 |
| 04 控制调试 | PID（含 b/c 设定值加权与积分分离）、串级、LQR、MPC；LQR/MPC 可选 Luenberger/Kalman 速度估计；一阶对象参数推荐；频域裕度、带宽与零极点；单文件 HTML 报告 | 建议受模型质量、目标、`Ts`、限幅与观测窗口约束，不代表全局或实机最优；b/c/ε 属参考通路或非线性设置，不进入频域裕度结论；观测器保留一拍估计延迟，Q/R 需按实测噪声标定 |
| 05 实测复盘 | 实测与仿真对照、局部微调建议、采集体检与证据诊断 | “登记/采用”不会把参数写入设备；诊断是待验证假设，不是故障概率 |
| 06 使用说明 | F1 / “怎么使用”引导卡片，可直接跳转到对应操作 | 引导只描述软件操作，不替代实验设计与安全评估 |

其他：顶部“保存实验 / 打开实验”保存数据、处理系数、模型与控制设置、复盘设置及采样元数据；“恢复默认”可撤销；支持导出 CSV、响应图 SVG、C 控制器代码与实验报告。

## 下载（Windows 安装包）

- 下载页：<http://54.66.15.119/>
- 直接下载：<http://54.66.15.119/downloads/ControlLab-0.1.0-Setup.exe>（37.6 MB）
- SHA-256：`5dc6742cc7dc4c7173b479720dbdbb435437a9b0b116242cb616e9733eacd2e2`

安装到当前用户，不需要管理员权限，也不需要本机 Python。安装包未做商业代码签名，SmartScreen 可能提示“未知发布者”，请先核对 SHA-256。

## 快速开始（源码运行）

环境要求：**Windows 10/11 + Python 3.10 及以上（含 Tkinter）**。当前交付回归在 Python 3.11.7 上完成。

```bat
python -m pip install -r requirements.txt
python app.py
```

也可以直接双击项目根目录的 `启动实验室.cmd`。该脚本依次尝试 `pyw -3` 和 `pythonw`；两者都不可用时提示改用 `python app.py`。脚本不绑定任何固定安装路径。

Windows 注意事项：

- 安装 Python 时需包含 **Tcl/Tk**；可用 `python -m tkinter` 打开官方示例窗口自检。
- `启动实验室.cmd` / `launch.pyw` 使用无控制台的 `pythonw`；启动失败时错误会写入项目目录的 `startup_error.log`（已被 `.gitignore` 忽略）。
- 排查启动问题建议先用 `python app.py` 在控制台运行，以便直接看到异常信息。
- 串口功能依赖 Windows COM 端口；蓝牙 SPP 设备需先在 Windows 中配对并确认其传出端口。

## 依赖与硬件边界

| 用途 | 依赖 | 说明 |
| --- | --- | --- |
| 运行 | `numpy`、`scipy`、`pyserial` | 数值计算、频域/优化、串口接收；Tkinter 随 Python 提供 |
| 测试（Windows） | `pillow`、`pywin32` | 截图、窗口与桌面快捷方式检查；可通过 `python -m pip install "pillow>=10" "pywin32>=305"` 安装 |
| 测试（可选） | `gcc` | 编译 `exports/telemetry/clab_telemetry.c`，核对 C 发送端与 Python 解析一致；缺失时该测试显式跳过 |

**硬件边界：**

- **无硬件可用**：模拟采集、数据处理、建模辨识、控制仿真、频域分析、复盘对照和报告导出都可离线完成。
- **采集需要设备**：设备按 [CL1 协议](protocol.md) 通过 USB 串口或蓝牙 SPP（Windows COM）发送 `t/u/y/r/seq`。默认 115200 baud、8N1、无流控；`seq` 与 `t_ms` 为 uint32，`u` 为实际输入，`y` 为测量输出，`r` 为目标，CRC-16/CCITT-FALSE。
- 本仓库**没有完成真实设备 COM/蓝牙闭环联调，也没有硬件验收记录**；软件只接收采样数据，不发送命令、不修改设备参数。当前也没有独立 EXE、安装包或已发布版本。

## 测试

在项目根目录执行：

```bat
python verification\run_full_tests.py
```

该命令运行全部本地测试，包括两档窗口尺寸的原生截图与工具栏/视口检查。截图在独立子进程中用 BitBlt 截取本应用客户区，父进程有 8 秒硬超时；超时或空白会明确 skip，而不是挂起或静默通过。

**最近一次记录（阶段性结果）**：共运行 **494 项，494 项通过，0 跳过、0 失败、0 错误**，耗时约 **300 秒**。`verification/all_tests.json` 保存逐项测试 ID、跳过原因、结果与运行时的源码 SHA-256；若在此之后源码又有改动，应以重新运行的结果为准。这是**软件回归**，不是硬件验收。

补充说明：

- 不需要再加 `--skip-native-capture`；该项已在 2026-10-23 修复并有界化。若在最小化/离屏/DWM 不可用的会话中运行，截图项会明确 skip，并写入 `verification/native_capture_status.json`。
- 在没有 `gcc` 的机器上，C 发送端一致性测试会显式跳过 1 项，通过数相应减少；其余测试不受影响。
- `verification/` 下的 JSON、PNG 与日志属于本机证据，默认不纳入版本库（测试入口与辅助脚本除外）；需要证据时请在本机重新运行上述命令生成。

本地 `data/`、`backups/` 以及 `exports/` 下的生成内容可能包含会话数据、机器路径或第三方工具日志，默认被 `.gitignore` 排除。发布或打包前请勿直接打包这些目录，并再次检查待发布内容是否含账号、设备或本机路径信息。

## 目录结构

```text
ControlLab/
├─ app.py                    # Tkinter 主界面与页面装配
├─ launch.pyw                # Windows 无控制台启动入口
├─ 启动实验室.cmd             # 双击启动脚本
├─ control_core.py           # 对象模型、控制器、仿真与指标
├─ serial_transport.py       # COM/蓝牙 SPP 接收，CL1/CSV 解析
├─ acquisition_health.py     # 采样间隔、序号与时间来源体检
├─ data_analysis.py          # 滤波与信号处理
├─ model_identification.py   # 模型参数辨识
├─ model_selection.py        # 四类对象模型比较
├─ frequency_analysis.py     # 频响、裕度、带宽与极点
├─ advanced_control.py       # LQR / MPC
├─ diagnosis.py              # 基于证据的待验证假设
├─ observer.py               # Luenberger / Kalman 状态观测器（已接入 LQR/MPC）
├─ impairments.py            # 量化/抖动/测量滤波/抗混叠后端（尚未接入 UI）
├─ native_capture.py         # 有界、仅本窗口的原生截图辅助
├─ response_review.py        # 实测与仿真的对照复盘
├─ experiment_report.py      # 单文件 HTML 实验报告
├─ protocol.md               # CL1 采集协议与例帧
├─ examples/                 # 示例 CSV
├─ assets/                   # 应用图标与图标说明
├─ exports/telemetry/        # C 发送端模板；其余导出文件默认忽略
├─ test_*.py                 # unittest 回归
├─ verification/             # 本地回归证据与测试入口
└─ requirements.txt
```

## 实验报告导出

在 **04 控制调试** 页面底部工具栏点击 **“导出 ▾ → 导出报告”**，选择保存位置，即可生成一个默认名为 `实验报告_YYYYMMDD_HHMMSS.html` 的**单文件 HTML**。导出前需先在控制页运行一次仿真，报告以当前仿真轨迹作为时域基线；频域按当前参数计算，若没有采集体检或复盘快照，对应章节会提示缺失，而不会用其他数据补齐。报告内联 SVG 图表与样式，不依赖外部图片、脚本或网络，可直接归档、打印或附在实验记录中。

报告包含：

- 控制参数与数据来源元数据；
- 时域指标（超调、上升时间、调节时间、末段误差、RMSE、IAE、峰值 `|u|`、饱和占比）与目标/输出、控制量曲线；
- 频域结果：名义稳定性、增益/相位裕度、带宽、交越、灵敏度、开环与闭环零极点（按采样实现与执行时延计算）；
- 采集 / 时序体检快照：有效采样率、间隔统计、抖动量级、序号缺失、重复/倒序时间戳等；
- 诊断假设及其证据、验证方法、下一轮实验；
- 实测复盘对照、局部微调建议（若已做复盘）；
- “证据边界”与可复现数据（不含原始波形）。

**边界：** 报告是本地证据快照，**不访问设备、不下发参数**；频域结论是名义线性模型的结果，不包含饱和、抗积分饱和、噪声与未建模动态；体检结果是固定快照，继续采集或改参数后需要重新体检；有实测数据时仍需自行核对单位、时间来源、执行器限幅与固件实际参数。报告不能替代真实设备联调或硬件验收。

## 构建 Windows 安装包

需要 Windows、Python 3.10+ 与 [Inno Setup 6](https://jrsoftware.org/isinfo.php)。

```bat
python -m pip install -r requirements.txt pyinstaller
powershell -ExecutionPolicy Bypass -File build_windows.ps1
```

脚本先用 PyInstaller（`ControlLab.spec`）生成 `dist\ControlLab`，再由 Inno Setup（`ControlLab.iss`）生成 `dist\installer\ControlLab-*-Setup.exe`。安装到当前用户目录，运行数据写入 `%LOCALAPPDATA%\ControlLab`，因此安装在 `Program Files` 下也能保存设置。

## 许可证与非硬件验证免责声明

本项目以 **MIT License** 发布，版权人为 **ControlLab contributors**，年份 **2026**。完整文本见 [LICENSE](LICENSE)。第三方依赖（NumPy、SciPy、pyserial、Pillow、pywin32 等）遵循各自许可证；再分发时请一并核对。

**非硬件验证免责声明：** 本仓库是阶段性软件成果。当前的全量回归是**软件测试**，覆盖算法、界面装配与数据通路，但没有完成真实设备 COM/蓝牙闭环联调，也没有形成 EXE、安装包或已发布版本，**不能据此声称硬件已经验收**。仿真结果、单元测试、频域名义分析和 HTML 报告都不能替代实机参数核对、单位与时间来源检查、执行器限幅验证以及现场安全评估。将本软件用于真实设备时，请自行确认设备安全、参数范围与实验风险。

---

交付背景、验证记录与剩余工作见 [交付说明.md](交付说明.md)。
