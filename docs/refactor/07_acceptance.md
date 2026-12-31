# Windows 与端到端验收

## 回归结论

- 93efda7 全量运行 866 项，866 项通过，0 失败、0 错误、0 跳过。含原生截图和 C 一致性，耗时 633.782 秒。测试开始与结束的源码散列一致。
- 最终源码 1d396b9 修改两处历史界面和对应测试。重跑全部引用主窗口的用例、历史存储、绘图与截图，首轮 163 项耗时 297.383 秒。162 项通过，1 项 Windows BitBlt 超时跳过。用相同测试和超时设置单独重试原生截图，测试通过，共 163 项通过。已逐文件核对隔离验收副本与工作区的应用、测试、工具 Python 源码一致。最后一次改动后没有再次全量运行，以上两批有重叠，不相加。
- 两次原生 1460×940 与 1180×760 工作流检查的 layout_findings 均为空。最终包使用的 Python 环境另通过 141 项数值测试。详见 [机器可读清单](tests.json)。

## 业务流程

| 流程 | 实际路径与断言 | 可复跑用例 |
|---|---|---|
| A | 内置开环记录 → ARX → 传入增量坐标 → 调整 Kp → 保存两组 → 同时与当前曲线比较 → 恢复第一组。检查曲线数、参数和偏置 0.35 | tests.test_refactor_workflows.DesktopFlows.test_a_example_to_two_comparisons_and_restore |
| B | 将内置记录写为临时 CSV，通过导入对话区映射 t、u、y。低通后同时保留原始列，ARX 用原始输出辨识，独立生成的记录做固定模型复验，要求 RMSE 小于 10⁻¹⁰。恢复数据集后处理结果一致 | tests.test_refactor_workflows.DesktopFlows.test_b_csv_processing_identification_and_independent_replay |
| C | 二阶对象 → 频域体检 → PID 设计 → 保存快照、设基准、写盘 → 重开并核对完整精度和基准条件 → 改时长暂停对照 | tests.test_refactor_workflows.DesktopFlows.test_c_frequency_design_project_reopen_and_exact_edit |
| D | 模拟串口检查占用、拒绝确认不打开端口、明确同意、CP1 能力、当前值、SET、ACK、回读一致及端口关闭。另有超时、畸形帧、回读不符与 C 处理器测试 | tests.test_engineering_integration、tests.test_parameter_transfer、tests.test_parameter_transfer_c、tests.test_serial_transport |
| E | 现代控制实验 → 修改数值 → 计算新结果 → 恢复参数 → 等待后台结果替换 → 检查默认值 | tests.test_refactor_workflows.DesktopFlows.test_e_teaching_edit_compute_and_reset |

另测取消关闭、另存失败保留工作空间、文件名竞争不覆盖原件、非法历史引用和旧工程。D 使用测试替身，未接 COM 实机。B 使用可重复的数值测试记录，未拿真实采集数据替代独立性检查。

## 原生窗口与缩放

测试机 Windows 桌面为 2560×1600、约 144 DPI。下表为客户区尺寸。通过修改本测试进程的 Tk 字体缩放模拟 96、120 DPI，未改 Windows 全局显示设置。

| 客户区 | 100% 模拟 | 125% 模拟 | 150% 原生 |
|---|---|---|---|
| 1366×768 | 266 / 149 | 246 / 133 | 215 / 126 |
| 1536×864 | 320 / 191 | 300 / 175 | 279 / 158 |
| 1920×1080 | 439 / 288 | 419 / 272 | 398 / 255 |
| 2560×1440 | 639 / 448 | 619 / 432 | 598 / 415 |

数字为响应图 / 控制量图的控件高度，单位 px。每档遍历采集、数据、建模、控制、复盘、帮助六个一级页面，共 72 次。标题栏模型状态文本、运行按钮、三项 PID 输入框、常用工具栏边界与按钮宽度检查通过。调用 zoomed 与 normal 后状态正常。独立脚本另测左右栏开关、放大、历史清单和连续修改。

[原生窗口数据](after.json) · [100% 模拟](tk100.json) · [125% 模拟](tk125.json) · [控件检查](layout.json)

## 前后截图

均在隔离会话中启动实际 App，以 Windows 客户区 BitBlt 采集。空数据页未填入虚构采样。对照双方采用相同窗口尺寸与 DPI。

| 页面 | 原版 | 重构后 |
|---|---|---|
|采集验证|[原图](screens/before-debug.png)|[新图](screens/after-debug.png)|
|数据处理|[原图](screens/before-signal.png)|[新图](screens/after-signal.png)|
|建模辨识|[原图](screens/before-data.png)|[新图](screens/after-data.png)|
|控制调试|[原图](screens/before-sim.png)|[新图](screens/after-sim.png)|
|实测复盘|[原图](screens/before-review.png)|[新图](screens/after-review.png)|
|使用说明|[原图](screens/before-help.png)|[新图](screens/after-help.png)|

另见 [模拟 100% 控制页](screens/tk100-sim.png)、[模拟 125% 控制页](screens/tk125-sim.png)、[历史与差值](screens/history.png)、[多曲线比较](screens/comparison.png)、[独立查看](screens/expanded.png)。

## 复跑

在仓库根目录用带 Tk、Pillow、pywin32 和项目依赖的 Python 运行。测试脚本只截取应用自身窗口。

~~~powershell
python tools/run_full_tests.py
python -m controllab.core.algorithm_audit
python tools/refactor_visual.py local --matrix
python tools/refactor_visual.py local100 --matrix --tk-percent 100
python tools/refactor_visual.py local125 --matrix --tk-percent 125
python docs/refactor/check_windows.py
python docs/refactor/benchmarks.py
~~~

## 本地人工复验清单

- 在 Windows 设置中分别选择原生 100%、125%、150%，每次重启程序再测试。检查四档分辨率与任务栏可用高度，特别是最小化、还原、跨屏和多显示器。
- 在六个工作台逐项展开高级页、异常说明和长文件名。检查组合框选中项、步进、Tab 顺序、禁用态、滚动边界和帮助卡片。
- 缩放或框选后换页，检查时间轴和游标。保存三条长名称方案，核对图例、指标与导出 SVG。
- 先用测试替身验证取消，再在具备独立保护的设备上由工程人员核验单位、实际固件能力与回读。真实设备未在本次验证中使用。
