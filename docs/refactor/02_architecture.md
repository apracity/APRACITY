# 架构与依赖

app.py / launch.pyw → controllab.app.App → Tk 主循环。app 负责跨页协调。ui 组织控件、图形和后台任务，core 持有 Config、Trace 与纯数值算法，io 校验实验 JSON、生成报告、处理串口和 CP1。paths 隔离源码与冻结程序的数据路径。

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
