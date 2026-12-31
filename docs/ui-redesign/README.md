# ControlLab 工作台视觉优化记录

基线为 refactor/controllab-2 的 4fc13e8。新分支 ui/controllab-visual-redesign 使用原有 Tk、算法、配置和通信协议。图片均为本机窗口客户区。未连接设备，源码验收截图隔离串口枚举，便携包启动保留系统端口列表，波形来自程序示例或默认仿真。

## 任务与验收

| 检查 | 依据 | 结果 |
|---|---|---|
| 信息架构 | [基线](before/measure.json) · [第一轮](round1/measure.json) | 统一图标和页头，按工作台读取状态。第一轮信号来源仍重复，品牌在窄栏被裁切 |
| 字体、间距与波形 | [第二轮](round2/measure.json) | 缩小品牌，移除重复来源，合并菜单，右移控制器。发现信号标题超宽、频域页仍有时域运行按钮、上下图面积失衡 |
| 操作与一致性 | [第三轮](round3/measure.json) · [补拍](manual150/measure.json) | 改用精简来源与实际时间跨度，隐藏非手动页的运行条。上下图重新分配空间，弱化单位。复核光标、切页、恢复与方案对比 |
| 缩放与窗口 | [100%](100/measure.json) · [125%](125/measure.json) · [150%](round3/measure.json) | 三种客户区尺寸下六个工作台，另含独立窗口。模拟 Tk 缩放，未切换 Windows 系统设置 |

## 修改前后

| 工作台 | 修改前 | 第一轮 | 第二轮 | 第三轮与修正 |
|---|---|---|---|---|
| 数据采集 | [查看](before/debug.png) | [查看](round1/debug.png) | [查看](round2/debug.png) | [查看](after/debug.png) |
| 信号处理 | [查看](before/signal.png) | [查看](round1/signal.png) | [查看](round2/signal.png) | [查看](after/signal.png) |
| 系统建模 | [查看](before/data.png) | [查看](round1/data.png) | [查看](round2/data.png) | [查看](after/data.png) |
| 控制设计 | [查看](before/sim.png) | [查看](round1/sim.png) | [查看](round2/sim.png) | [查看](manual150/1366-sim.png) |
| 实测复盘 | [查看](before/review.png) | [查看](round1/review.png) | [查看](round2/review.png) | [查看](after/review.png) |
| 使用帮助 | [查看](before/help.png) | [查看](round1/help.png) | [查看](round2/help.png) | [查看](after/help.png) |
| 系统分析 | [查看](before/analysis.png) | — | [查看](round2/analysis.png) | [查看](after/analysis.png) |
| 教学实验 | [查看](before/lab.png) | — | [查看](round2/lab.png) | [查看](after/lab.png) |
| 工作空间 | [查看](before/workspace.png) | — | [查看](round2/workspace.png) | [查看](after/workspace.png) |
| 设置 | — | — | [查看](round2/settings.png) | [查看](after/settings.png) |

第一轮只拍了六个根页面。原版没有单独设置窗口。第三轮在 1366 宽时进入系统分析，之后的 1920 和 2560 宽原始 sim 截图实际保留频域标签，保留原图供追溯。已修正脚本，手动整定的九张独立截图以 [100%](manual100/measure.json)、[125%](manual125/measure.json)、[150%](manual150/measure.json) 为准。上表第三轮链接使用修订后的 1366 客户区或独立窗口截图。缩放矩阵的其他工作台在最后一次刻度与联动修订前采集。

## 设计规范

- 侧栏宽 162 px，可拖动，折叠为 58 px。深色 #1C211D 为导航和底部状态栏，#E4EB21 表示当前位置或主要动作。图标用同一网格描绘，保留文字和键盘焦点。
- 画布用白色，主背景 #EFF1EF，主文字 #202420，辅助文字 #626862。间距以 4 px 为基准。正文用微软雅黑 UI 10 pt，次要信息 9 pt，数值使用 Consolas。标题只在工作台级别强调。
- 全局栏展示位置、项目、工作状态与文件操作。第二行保留当前任务命令。工作空间、教学和设置保持独立窗口。系统分析与频域分析共享一个实例，避免参数分叉。
- 调参页右侧初宽 324 px。原始值和离焦显示分离，默认最多六位有效数字。按需展开步进、更多指标和高级参数。末段平均误差不能证明已达到稳态。
- 参考信号用橙色虚线，输出用蓝色，控制输入用绿色。历史对比沿用紫色、青色与砖红色。横轴刻度按可用宽度调整，光标按时间匹配，超出记录用横线。双击通用图打开独立快照。
- 操作提示在底栏，数值无效时查看悬停提示及更多指标。复盘中的八位标识由软件登记参数生成，用于辨认配置，不能替代固件回读。

## 复测

在项目根目录运行以下 PowerShell 命令。截图使用 Windows 的原生窗口 DC，需可交互桌面和 pywin32。每轮使用独立的临时会话，不修改系统 DPI。

~~~powershell
python tools/run_full_tests.py
python tools/refactor_visual.py check
foreach ($scale in 100,125,150) {
    python tools/refactor_visual.py "check$scale" --matrix --tk-percent $scale
}
~~~

另在 Windows 显示设置下逐档重启应用，检查字体回退、跨显示器移动、任务栏与标题栏占用。尤其检查长项目名、超长图例、串口下拉、自动整定、确认对话框和窄窗口滚动。现有截图无法覆盖全部弹窗、最大数据集或实机运行。


## 性能前后对比

同机 Windows 客户区 1366×768，系统 150%，跳过串口枚举，取消自动启动仿真后手动运行一次。启动从构造 App 到第一次 update 返回，排除解释器、导入和仿真。导航从调用 navigate_page 到 Tk 更新且视口空闲。依次进入信号、建模、控制、复盘、帮助、采集，重复三轮。每个版本一次启动，速度会受系统负荷影响。

| 指标 | [基线](before/measure.json) | [同尺寸缓存](round1/measure.json) | [按需初始化](intermediate.json) | [最终](after/measure.json) |
|---|---:|---:|---:|---:|
| 启动 / ms | 7184.60 | 6560.06 | 3561.24 | 2950.47 |
| 18 次切换中位数 / ms | 842.84 | 699.82 | 193.93 | 160.13 |
| 后两轮中位数 / ms | 717.78 | 630.19 | 139.53 | 139.94 |
| 最慢一次 / ms | 2549.72 | 5156.82 | 2572.48 | 2328.50 |
| 首轮 Plot 重绘 | 17.00 | 17.00 | 18.00 | 18.00 |
| 后两轮 Plot 重绘 | 0.00 | 0.00 | 0.00 | 0.00 |

分阶段的数据表明，缓存切页没有通用图重绘时，原先仍有较大开销。保留同尺寸页面并用 tkraise 切换，缩放时再取消隐藏页的布局。沿用 navigation_focus 过滤被覆盖控件，避免逐控件重写绑定。将信号处理、建模、复盘、帮助和控制子任务改为首次使用再构建。采样体检和微调按钮同样按需创建。指标提示只绑定一次，避免每次计算增加 Tcl 回调。

仍需改进的地方包括以下几项。

- 首次使用有明显等待。最终首轮信号处理 1435 ms，建模 1812 ms，控制设计 2329 ms，复盘 1566 ms，帮助 925 ms。后两轮 12 次均在 250 ms 内，其中 8 次低于 150 ms。中位数达标不代表每次达标。
- 首轮重绘从 17 次增到 18 次，建模 8 次、控制设计 4 次。数字只统计通用 Plot，不含专用画布。后续可把建模的隐藏子图分开初始化。保留缓存也会增加已访问页面的常驻控件数。
- 1366×768 下响应图由 822×215 增至 844×237，控制量图由 822×126 增至 844×191。大型屏幕下帮助页仍有可用余量。少数特殊图表有独立操作约定。未穷举长标签、极窄窗口、多条历史记录叠加和全部对话框，无法保证这些组合没有遮挡。
- 高级参数使用原有分组按需展示。设置为当前会话选项。未做多小时压力试验、实机连接或真实的多屏切换。大文件读写仍可能占用 UI 线程。


## 自动化与 Windows 交付

- 第二阶段 8735e31 运行 [866 项全量回归](tests-8735e31.json)，全部通过，无跳过。随后在按需初始化版本发现一次 F1 总览覆盖当前任务的问题，已改为先打开帮助再定位主题。中间一次并发截图超时，后续完成原生截图复验。
- 最终源码 5f2cfeb 运行 [66 项针对性回归](tests-5f2cfeb.txt)，全部通过，无跳过。覆盖焦点与导航、采样体检、光标、参数步进、使用帮助、自动整定、文件恢复和原生截图。[1180×760 与 1460×940 的工具栏检查](layout-findings.json)未报告越界。两轮测试有重叠，最终版本未再运行整套测试。

~~~powershell
python -m unittest -v tests.test_visual_redesign tests.test_plot_widget tests.test_page_navigation tests.test_viewport_transitions tests.test_parameter_tuning_ui tests.test_refactor_workflows tests.test_workflow_ui
~~~

本地便携包位于 `verification/ui-portable/ControlLab-2.0-visual-preview-win64.zip`，同目录提供 SHA-256 文件。解压后运行 ControlLab/ControlLab.exe，保留 _internal 目录。使用原打包规范和独立 Python 3.12 环境，未改动正式发布目录。压缩包通过完整性检查，不含本机实验和会话。实测从启动冻结进程至可见窗口约 7.16 秒，含运行时和依赖加载，与源码构造计时口径不同。已核验正常退出及临时会话写入。[启动画面](portable.png) · [校验值与启动记录](portable.json)

构建仍提示 scipy.special._cdflib 隐式依赖缺失，参见[上轮构建说明](../refactor/09_build.md)。未对冻结程序重复全部算法测试。此包未签名，未对外发布。
