# 架构与依赖

app.py / launch.pyw → controllab.app.App → Tk 主循环。app 负责跨页协调。ui 组织控件、图形和后台任务，core 持有 Config、Trace 与纯数值算法，io 校验实验 JSON、生成报告、处理串口和 CP1。paths 隔离源码与冻结程序的数据路径。

## 2.0 的所有权和更新顺序

- core/configuration.py 唯一定义 Config、预设和通用数值范围。control_core 继续导出原符号。observer 直接导入配置，切断与仿真入口的互依。控制器实现、对象推进和图表各自独立。
- application/workspace.py 管理明确保存的记录和选中对照索引。每份记录有 UUID、类型、名称、UTC 时间、来源、版本、单位。resources() 以记录 UUID 和资源类别构造稳定标识，并使用 refs 反向引用同一份记录。数据、模型、控制器、设置、仿真、分析与实验记录通过投影视图复用底层内容。模型和控制器可从配置单独取用，不重复序列化计算数组。
- 当前采样缓冲属于 DebugPanel。SignalLab 持有当前分析数据，显式发布时给辨识传递固定输入、原始与处理后输出。复盘保留采集时配置和实测记录，防止主控制器变化改写历史。保存的记录是快照，恢复数据集会重新计算并清理旧辨识。当前编辑器只通过 get_config 生成经过验证的 Config。历史模型签名由类型、增益、有效动态参数、时延和 Ts 构成。
- io/experiment_state.py 延用 v1 必填字段，扩展可选 workspace 和 baseline.config。校验 ID、引用、单位、单调时间、维数、数值、时间网格和参考信号，校验后才改变工作台。文件先写同目录临时文件并 fsync，再原子替换。旧程序对未知字段有严格限制，升级文件需保留原件。
- ui/shell.py 负责共用框架，ui/control_workspace.py 按工具栏、编辑区、曲线和分析页组合，ui/workspace_ui.py 处理历史操作。对照前在应用层核对工况，选中结果仍以原曲线叠加，无插值。指标从各自原始曲线计算。
- Tk 负责显示、输入和应用结果。仿真线程接收配置快照与取消事件，编辑即作废运行代号。完成后在 Tk 轮询中再核对代号与配置。最近一次待计算请求覆盖中间排队项。导航只在 idle 处理最后一次请求。离开工作台保留控件，销毁窗口时统一结束任务。
- CP1 只从实机页的明确确认进入。先校验参数和占用，确认后再核对快照。CAPS、GET、SET、ACK、GET 全字段一致后才能登记。恢复历史或载入工程不会发送参数。实机连接、线程、串口句柄不写入实验。

## 最终静态依赖

93efda7 的 76 个模块包含函数内绝对 import，按项目模块全名建图，深度遍历未发现环，也没有 core 到 ui 的引用。辨识结果、数组验证、采样与误差评分下沉至 identification_data，原入口继续导出 IdentificationResult。表内省略 controllab 前缀。

| 模块 | 内部依赖 |
|---|---|
| __init__ |  |
| app | application.workspace, core.control_core, core.data_analysis, core.frequency_analysis, core.parameter_adjust, io.experiment_report, io.experiment_state, paths, ui.control_settings, ui.control_workspace, ui.debug_ui, ui.design_theme, ui.health_ui, ui.identification_ui, ui.modern_lab, ui.pid_inspector, ui.plot_widget, ui.review_ui, ui.shell, ui.signal_lab, ui.usage_guide, ui.workspace_ui |
| application.__init__ |  |
| application.workspace | core.control_core |
| core.__init__ |  |
| core.acquisition_health | core.control_core |
| core.advanced_control |  |
| core.algorithm_audit | core.acquisition_health, core.advanced_control, core.auto_tuning, core.control_core, core.data_analysis, core.diagnosis, core.frequency_analysis, core.model_identification |
| core.auto_tuning | core.control_core |
| core.channel_calibration |  |
| core.classical_design | core.auto_tuning, core.control_core, core.frequency_analysis |
| core.configuration |  |
| core.control_core | core.advanced_control, core.configuration, core.impairments, core.observer |
| core.data_analysis |  |
| core.diagnosis | core.acquisition_health, core.control_core |
| core.experiment_design |  |
| core.filter_lab | core.data_analysis, core.fourier_lab |
| core.fourier_lab |  |
| core.frequency_analysis | core.advanced_control, core.control_core, core.observer |
| core.identification_data |  |
| core.impairments |  |
| core.model_identification | core.control_core, core.identification_data, core.model_selection, core.textbook_identification |
| core.model_selection | core.control_core, core.identification_data |
| core.model_validation | core.model_identification, core.model_selection |
| core.modern_lab | core.advanced_control, core.control_core, core.motion_profile, core.observer |
| core.motion_profile |  |
| core.observer | core.advanced_control, core.configuration |
| core.parameter_adjust |  |
| core.pid_diagnostics | core.control_core |
| core.response_review | core.advanced_control, core.auto_tuning, core.control_core, core.model_identification, core.observer |
| core.sample_metadata |  |
| core.spectral_analysis | core.fourier_lab |
| core.textbook_identification | core.control_core, core.experiment_design, core.identification_data, core.model_selection |
| io.__init__ |  |
| io.experiment_report | core.control_core |
| io.experiment_state | application.workspace, core.channel_calibration, core.control_core, core.sample_metadata |
| io.parameter_transfer | core.control_core, io.serial_transport |
| io.serial_transport | core.channel_calibration |
| paths |  |
| ui.__init__ |  |
| ui.cached_notebook | ui.navigation_focus |
| ui.control_design_ui | core.classical_design, ui.cached_notebook, ui.frequency_plot, ui.parameter_slider |
| ui.control_settings | core.configuration, core.parameter_adjust, ui.design_theme, ui.parameter_slider |
| ui.control_workspace | core.configuration, ui.control_design_ui, ui.control_settings, ui.deployment_ui, ui.design_theme, ui.frequency_ui, ui.loading, ui.plot_widget, ui.shell, ui.tuning_ui |
| ui.debug_ui | core.algorithm_audit, core.channel_calibration, core.sample_metadata, io.serial_transport, paths, ui.cached_notebook, ui.parameter_slider |
| ui.deployment_ui | core.control_core, io.parameter_transfer, io.serial_transport, paths |
| ui.design_theme |  |
| ui.fourier_decomposition |  |
| ui.fourier_filter | core.filter_lab, ui.parameter_slider, ui.plot_widget |
| ui.fourier_path_view | core.fourier_lab |
| ui.fourier_principle | core.fourier_lab, ui.fourier_decomposition, ui.parameter_slider, ui.plot_widget |
| ui.fourier_synthesis_view |  |
| ui.fourier_ui | core.fourier_lab, ui.cached_notebook, ui.fourier_filter, ui.fourier_path_view, ui.fourier_principle, ui.fourier_synthesis_view, ui.parameter_slider |
| ui.frequency_plot | ui.design_theme |
| ui.frequency_ui | core.control_core, core.frequency_analysis, ui.cached_notebook, ui.frequency_plot |
| ui.health_ui | core.acquisition_health, core.control_core, core.diagnosis, ui.cached_notebook, ui.parameter_slider |
| ui.identification_ui | core.control_core, core.experiment_design, core.model_identification, core.model_validation, core.textbook_identification, ui.cached_notebook, ui.parameter_slider, ui.textbook_identification_ui |
| ui.learning_notes |  |
| ui.loading | ui.design_theme |
| ui.modern_diagrams | ui.design_theme |
| ui.modern_experiments | core.modern_lab, ui.design_theme, ui.parameter_slider |
| ui.modern_lab | core.modern_lab, ui.design_theme, ui.loading, ui.modern_diagrams, ui.modern_experiments, ui.modern_lessons, ui.parameter_slider |
| ui.modern_lessons |  |
| ui.navigation_focus |  |
| ui.page_viewport |  |
| ui.parameter_slider |  |
| ui.pid_inspector | core.pid_diagnostics, ui.design_theme, ui.plot_widget |
| ui.plot_widget | ui.design_theme |
| ui.review_ui | core.control_core, core.response_review, core.sample_metadata, ui.cached_notebook, ui.parameter_slider |
| ui.shell | ui.design_theme, ui.page_viewport |
| ui.signal_lab | core.channel_calibration, core.control_core, core.data_analysis, core.parameter_adjust, core.sample_metadata, ui.cached_notebook, ui.fourier_ui, ui.loading, ui.navigation_focus, ui.parameter_slider, ui.spectral_lab |
| ui.spectral_lab | core.spectral_analysis, ui.cached_notebook, ui.parameter_slider |
| ui.textbook_identification_ui | core.textbook_identification, ui.frequency_plot, ui.loading, ui.parameter_slider |
| ui.tuning_ui | core.auto_tuning, core.control_core, ui.cached_notebook, ui.parameter_slider |
| ui.usage_guide |  |
| ui.workspace_ui | application.workspace, core.control_core, core.data_analysis, io.experiment_state, ui.design_theme |

## 基线依赖表

仅列静态项目内绝对 import，包含函数内导入。回调与动态加载需结合数据流阅读。

| 模块 | 依赖 |
|---|---|
| controllab.__init__ |  |
| controllab.app | controllab.core.control_core, controllab.core.data_analysis, controllab.core.frequency_analysis, controllab.core.parameter_adjust, controllab.io.experiment_report, controllab.io.experiment_state, controllab.paths, controllab.ui.control_design_ui, controllab.ui.control_settings, controllab.ui.debug_ui, controllab.ui.deployment_ui, controllab.ui.design_theme, controllab.ui.frequency_ui, controllab.ui.health_ui, controllab.ui.identification_ui, controllab.ui.loading, controllab.ui.modern_lab, controllab.ui.page_viewport, controllab.ui.pid_inspector, controllab.ui.plot_widget, controllab.ui.review_ui, controllab.ui.signal_lab, controllab.ui.tuning_ui, controllab.ui.usage_guide |
| controllab.core.__init__ |  |
| controllab.core.acquisition_health | controllab.core.control_core |
| controllab.core.advanced_control |  |
| controllab.core.algorithm_audit | controllab.core.acquisition_health, controllab.core.advanced_control, controllab.core.auto_tuning, controllab.core.control_core, controllab.core.data_analysis, controllab.core.diagnosis, controllab.core.frequency_analysis, controllab.core.model_identification |
| controllab.core.auto_tuning | controllab.core.control_core |
| controllab.core.channel_calibration |  |
| controllab.core.classical_design | controllab.core.auto_tuning, controllab.core.control_core, controllab.core.frequency_analysis |
| controllab.core.control_core | controllab.core.advanced_control, controllab.core.impairments, controllab.core.observer |
| controllab.core.data_analysis |  |
| controllab.core.diagnosis | controllab.core.acquisition_health, controllab.core.control_core |
| controllab.core.experiment_design |  |
| controllab.core.filter_lab | controllab.core.data_analysis, controllab.core.fourier_lab |
| controllab.core.fourier_lab |  |
| controllab.core.frequency_analysis | controllab.core.advanced_control, controllab.core.control_core, controllab.core.observer |
| controllab.core.impairments |  |
| controllab.core.model_identification | controllab.core.control_core, controllab.core.model_selection, controllab.core.textbook_identification |
| controllab.core.model_selection | controllab.core.control_core, controllab.core.model_identification |
| controllab.core.model_validation | controllab.core.model_identification, controllab.core.model_selection |
| controllab.core.modern_lab | controllab.core.advanced_control, controllab.core.control_core, controllab.core.motion_profile, controllab.core.observer |
| controllab.core.motion_profile |  |
| controllab.core.observer | controllab.core.advanced_control, controllab.core.control_core |
| controllab.core.parameter_adjust |  |
| controllab.core.pid_diagnostics | controllab.core.control_core |
| controllab.core.response_review | controllab.core.advanced_control, controllab.core.auto_tuning, controllab.core.control_core, controllab.core.model_identification, controllab.core.observer |
| controllab.core.sample_metadata |  |
| controllab.core.spectral_analysis | controllab.core.fourier_lab |
| controllab.core.textbook_identification | controllab.core.control_core, controllab.core.experiment_design, controllab.core.model_identification, controllab.core.model_selection |
| controllab.io.__init__ |  |
| controllab.io.experiment_report | controllab.core.control_core |
| controllab.io.experiment_state | controllab.core.channel_calibration, controllab.core.control_core, controllab.core.sample_metadata |
| controllab.io.parameter_transfer | controllab.core.control_core, controllab.io.serial_transport |
| controllab.io.serial_transport | controllab.core.channel_calibration |
| controllab.paths |  |
| controllab.ui.__init__ |  |
| controllab.ui.cached_notebook | controllab.ui.navigation_focus |
| controllab.ui.control_design_ui | controllab.core.classical_design, controllab.ui.cached_notebook, controllab.ui.frequency_plot, controllab.ui.parameter_slider |
| controllab.ui.control_settings | controllab.core.control_core, controllab.core.parameter_adjust, controllab.ui.design_theme, controllab.ui.parameter_slider |
| controllab.ui.debug_ui | controllab.core.algorithm_audit, controllab.core.channel_calibration, controllab.core.sample_metadata, controllab.io.serial_transport, controllab.paths, controllab.ui.cached_notebook, controllab.ui.parameter_slider |
| controllab.ui.deployment_ui | controllab.core.control_core, controllab.io.parameter_transfer, controllab.io.serial_transport, controllab.paths |
| controllab.ui.design_theme |  |
| controllab.ui.fourier_decomposition |  |
| controllab.ui.fourier_filter | controllab.core.filter_lab, controllab.ui.parameter_slider, controllab.ui.plot_widget |
| controllab.ui.fourier_path_view | controllab.core.fourier_lab |
| controllab.ui.fourier_principle | controllab.core.fourier_lab, controllab.ui.fourier_decomposition, controllab.ui.parameter_slider, controllab.ui.plot_widget |
| controllab.ui.fourier_synthesis_view |  |
| controllab.ui.fourier_ui | controllab.core.fourier_lab, controllab.ui.cached_notebook, controllab.ui.fourier_filter, controllab.ui.fourier_path_view, controllab.ui.fourier_principle, controllab.ui.fourier_synthesis_view, controllab.ui.parameter_slider |
| controllab.ui.frequency_plot | controllab.ui.design_theme |
| controllab.ui.frequency_ui | controllab.core.control_core, controllab.core.frequency_analysis, controllab.ui.cached_notebook, controllab.ui.frequency_plot |
| controllab.ui.health_ui | controllab.core.acquisition_health, controllab.core.control_core, controllab.core.diagnosis, controllab.ui.cached_notebook, controllab.ui.parameter_slider |
| controllab.ui.identification_ui | controllab.core.control_core, controllab.core.experiment_design, controllab.core.model_identification, controllab.core.model_validation, controllab.core.textbook_identification, controllab.ui.cached_notebook, controllab.ui.parameter_slider, controllab.ui.textbook_identification_ui |
| controllab.ui.learning_notes |  |
| controllab.ui.loading | controllab.ui.design_theme |
| controllab.ui.modern_diagrams | controllab.ui.design_theme |
| controllab.ui.modern_experiments | controllab.core.modern_lab, controllab.ui.design_theme, controllab.ui.parameter_slider |
| controllab.ui.modern_lab | controllab.core.modern_lab, controllab.ui.design_theme, controllab.ui.loading, controllab.ui.modern_diagrams, controllab.ui.modern_experiments, controllab.ui.modern_lessons, controllab.ui.parameter_slider |
| controllab.ui.modern_lessons |  |
| controllab.ui.navigation_focus |  |
| controllab.ui.page_viewport | controllab.ui.loading, controllab.ui.navigation_focus |
| controllab.ui.parameter_slider |  |
| controllab.ui.pid_inspector | controllab.core.pid_diagnostics, controllab.ui.design_theme, controllab.ui.plot_widget |
| controllab.ui.plot_widget | controllab.ui.design_theme |
| controllab.ui.review_ui | controllab.core.control_core, controllab.core.response_review, controllab.core.sample_metadata, controllab.ui.cached_notebook, controllab.ui.parameter_slider |
| controllab.ui.signal_lab | controllab.core.channel_calibration, controllab.core.control_core, controllab.core.data_analysis, controllab.core.parameter_adjust, controllab.core.sample_metadata, controllab.ui.cached_notebook, controllab.ui.fourier_ui, controllab.ui.loading, controllab.ui.navigation_focus, controllab.ui.parameter_slider, controllab.ui.spectral_lab |
| controllab.ui.spectral_lab | controllab.core.spectral_analysis, controllab.ui.cached_notebook, controllab.ui.parameter_slider |
| controllab.ui.textbook_identification_ui | controllab.core.textbook_identification, controllab.ui.frequency_plot, controllab.ui.loading, controllab.ui.parameter_slider |
| controllab.ui.tuning_ui | controllab.core.auto_tuning, controllab.core.control_core, controllab.ui.cached_notebook, controllab.ui.parameter_slider |
| controllab.ui.usage_guide |  |
