# 功能和接口索引 · b3b3f06

以下按源码列出公开类、函数和方法。模块名省略 controllab。内部回调未列出。工作台对照见文末。

| 模块 | 行数 | 职责或模块说明 | 接口 |
|---|---:|---|---|
| __init__ | 1 | controllab package. |  |
| app | 1386 |  | model_signature, ScrollPanel, App, wheel, styles, build_shell, reveal, startup_simulation, navigate_page, show_page, clean_step_preferences, load_step_preferences, save_step_preferences, build_usage, usage_context, poll_usage, show_usage, guide_action, run_guided_example, tuning_source, open_auto_tuning, adopt_tuning, undo_tuning, build_simulation, adopt_robust_candidate, deployment_verified, open_pid_inspector, open_modern_lab, open_time_domain, open_frequency, build_health_panels, open_capture, toggle_debug_intake, open_capture_health, open_review_health, matching_frequency, health_source, capture_health_source, imported_health_source, health_config, inspect_import_mapping, review_health_source, fit_metric, control_method_changed, selection_changed, cascade_changed, step_key, adjust_field, update_fields, set_config, get_config, schedule, run, start_simulation, poll_simulation, cancel_simulation, ensure_trace, apply_simulation, draw_simulation, apply_preset, pin_baseline, clear_baseline, guarded, save_config, load_config, export_csv, export_svg, export_report, export_controller, receive_recording, send_identification, apply_identified_model, import_review_recording, register_deployed_config, adopt_refinement, project_payload, save_experiment, restore_experiment, open_experiment, reset_defaults, undo_reset, destroy, close, work, action, action, action, action |
| core.__init__ | 1 | controllab.core package. |  |
| core.acquisition_health | 286 | Evidence from original acquisition timestamps; no resampling or device I/O. | AcquisitionHealth, analyze_acquisition, row |
| core.advanced_control | 210 | Small, observable state-feedback controllers for the local control laboratory. | state_matrices, LQRController, MPCController, make_controller, step, describe, step, describe, objective |
| core.algorithm_audit | 638 | 可重复的逐算法数值检查；不把有限测试当作一般证明或硬件验收。 | run_audit, main, direct_rollout |
| core.auto_tuning | 247 | 基于已辨识一阶对象的有限 PI/PID 参数搜索，不宣称全局或硬件最优。 | TuningResult, score_trace, recommend_controller, notify |
| core.channel_calibration | 133 | Explicit static-reference calibration; raw samples are never modified. | validate_channel_metadata, estimate_static_offsets, apply_offsets |
| core.classical_design | 175 | Discrete P + lead/lag design and finite uncertainty experiments. | design_compensator, uncertainty_scan, recommend_under_variation, closed |
| core.control_core | 621 |  | Config, PID, pid_loops, advance, Trace, MeasurementChain, SimulationCancelled, simulate, metrics, csv_text, read_csv, trace_from_rows, step_onset, open_loop_step_levels, step_crossing, identify_first_order, export_c, validate, from_dict, step, update, cf |
| core.data_analysis | 269 | Small, inspectable signal experiments; no truth is inferred from the input. | AnalysisResult, process_signal, demo_data |
| core.diagnosis | 201 | Small, auditable hypotheses from raw recordings; no probability or tuning. | DiagnosisItem, DiagnosisResult, diagnose_recording, add |
| core.experiment_design | 86 | Bounded excitation previews; these are commands, never measured responses. | excitation_plan |
| core.filter_lab | 136 | Applied causal filtering and its separate steady-state frequency response. | FilterExperiment, response_at, filter_experiment |
| core.fourier_lab | 289 | Fourier experiments. Real spectra use cosine amplitudes; paths use complex DFT coefficients. | Component, synthesize, preset_components, alias_frequency, decompose, reconstruct, reconstruct_band, reconstruct_selected, ranked_reconstruction, frequency_probe, projection_frame, resample_path, path_spectrum, path_vectors, path_reconstruct, preset_path, component |
| core.frequency_analysis | 810 | Frequency checks for the *implemented* sampled-data laboratory. | FrequencyResult, sampled_plant_response, sampled_measurement_response, sampled_loop_response, continuous_margins, analyze_frequency, scaled_imag, response, origin_count, numerator, evaluate, tracking_response, evaluated |
| core.impairments | 329 | 可选的非理想因素模型（纯后端，默认不参与现有仿真）。 | Quantizer, JitterSchedule, SensorFilter, AntiAliasFilter, apply, apply_array, intervals, mean_dt, max_relative_jitter, reset, update, phase_lag_deg, reset, update, attenuation_db |
| core.model_identification | 353 | Small, validated input/output identification for the local laboratory. | IdentificationResult, identify_model, simulate_fitted |
| core.model_selection | 501 | Conservative comparison of the four physical models used by the simulator. | identify_candidates, replay_model, check, residual |
| core.model_validation | 99 | Independent free-run checks with fixed identified parameters; no refitting. | validate_independent |
| core.modern_lab | 251 | Sample-synchronous teaching experiments in SI units, independent of device sessions. | Run, spring, feedback, trajectory_tracking, modal_structure, compare_observers, pendulum, derivatives |
| core.motion_profile | 66 | Rest-to-rest reference motion of one linear axis in SI units. | MotionReference, plan_motion |
| core.observer | 342 | Discrete state observers for the local control laboratory. | StateObserver, reset, predicted_state, update, info |
| core.parameter_adjust | 69 | Exact, additive parameter steps shared by the desktop editing controls. | validate_numeric_step, adjust_numeric_text, validate |
| core.pid_diagnostics | 41 | Replay only the PID recurrence against one completed simulator trace. | pid_breakdown, diagnostic_csv, record |
| core.response_review | 558 | 实测闭环复核与有限局部微调；只产生预测，不连接或修改设备。 | ReviewResult, RefinementResult, compare_recording, refine_from_recording, blocked, notify, blocked, notify, add |
| core.sample_metadata | 42 | Validate optional acquisition metadata without changing sample values. | validate_sequence, validate_transport_stats |
| core.spectral_analysis | 57 | Finite-record amplitude, noise power and time-frequency views in SI units. | analyze_spectrum, band_power |
| core.textbook_identification | 194 | Motor models and direct measurements for Control Theory Guide §3.4 and §4.7. | identify_textbook_step, measured_bode, motor_response, step_demo, sweep_demo |
| io.__init__ | 1 | controllab.io package. |  |
| io.experiment_report | 888 | Self-contained HTML evidence report for the local control laboratory. | report_filename, build_report, render_html, write_report, px, py, px, py, heading |
| io.experiment_state | 281 | 完整实验的纯 JSON 保存与读取；数值检查采用标准库，不反序列化运行对象。 | validate_project, save_project, load_project, visit |
| io.parameter_transfer | 254 | Explicit, cancellable CP1 parameter transactions; never opens a port on import. | TransferError, TransferCancelled, TransferResult, parameter_values, encode_frame, decode_frame, values_payload, parse_values, preview_frames, TransferClient, deploy, exchange |
| io.serial_transport | 375 | Read-only COM / Bluetooth SPP acquisition and the CL1 telemetry protocol. | Frame, crc16_ccitt_false, encode_frame, encode_imu_frame, ProtocolParser, list_ports, SerialReceiver, t_seconds, feed, status, error, stats, start, drain, stop |
| paths | 38 | Filesystem locations that work both from source and from a frozen build. | bundle_dir, resource_path, data_dir |
| ui.__init__ | 1 | controllab.ui package. |  |
| ui.cached_notebook | 256 | Native notebook tabs with cached real panes to avoid remapping on selection. | CachedNotebook, add, insert, select, tabs, tab, index, hide, forget, destroy |
| ui.control_design_ui | 217 | Independent classical compensator design and finite model variation checks. | ControlDesignPanel, start, start_design, start_scan, poll, adopt, display_design, display_scan, export_design, shutdown, work |
| ui.control_settings | 291 | Control configuration editor for the native simulation workspace. | ControlSettings, select_group, toggle_steps, combo, field, step_key, adjust_field, cascade_changed, selection_changed, update_fields, set_config, get_config |
| ui.debug_ui | 703 |  | DebugPanel, build_calibration, available_channels, selected_values, channel_changed, calibrate_channel, clear_calibration, toggle_health_layout, refresh_ports, reset_capture, return_to_connection, toggle_port_settings, connect, disconnect, start_demo, start_imu_demo, tick, refresh_live, update_live_note, draw_live, recording, publish, export_capture, log, load_protocol, export_protocol, run_audit, display_audit, audit_selected, shutdown, work |
| ui.deployment_ui | 206 | Manual CP1 transfer with explicit capability/ACK/readback evidence. | DeploymentPanel, refresh_ports, preview, start, cancel, export_sdk, shutdown, run |
| ui.design_theme | 64 | Industrial terminal presentation; numerical routines do not depend on this module. | apply_styles |
| ui.fourier_decomposition | 198 | Draw a record -> reference products -> additive reconstruction workflow. | draw_decomposition, draw_decomposition_cursor |
| ui.fourier_filter | 388 | A sampled, causal filter experiment with synchronized time and frequency views. | FilterPlot, FourierFilter, geometry_data, redraw, resize, parameters_changed, parameters, load_source, apply_filter, commit, inspect_frequency, focus_spectrum, draw_response, set_progress, draw_cursor, drag_time, place_filter, probe_at, cancel_pending, set_active, synthetic_changed, export_rows, reset, shutdown |
| ui.fourier_path_view | 136 | Annotated complex Fourier circles, sharing one fixed camera with the trace. | draw_path_view, text, xy, line, select_circle |
| ui.fourier_principle | 701 | One record, one frequency: winding, projection and additive reconstruction. | FourierPrinciple, button, update_controls, stage_changed, next_stage, view_changed, seek_to, time_changed, step_sample, quarter_turn, drag_mapping, drag_decomposition, set_spectrum, strongest, offset, probe_entered, choose, mean_changed, add, remove, clear_selection, apply_count, next_component, previous_component, keep_everything, rebuild, update_caption, send, schedule, wheel, minimum_height, draw, draw_mapping, draw_mapping_motion, set_progress, shutdown |
| ui.fourier_synthesis_view | 187 | Synchronized phasors, projections and time traces for the applied components. | SynthesisAnimation, color, set_data, text, draw, set_progress, drag |
| ui.fourier_ui | 888 | Embedded, offline Fourier playground. No acquisition or controller side effects. | FourierLab, show_principle, pause_principle, seek_principle, known_frequency_example, get_filter_synthetic, filter_example, apply_component_selection, guard, refresh_components, select_component, edit_component, apply_wave, calculate_synthesis, send_synthetic, load_analysis, recording_changed, update_analysis, select_bin, keep_all, send_reconstructed, restore_source, apply_shape, update_path, set_path_count, select_path_circle, seek_animation, update_timeline, enable_drawing, stroke_start, stroke_move, stroke_end, draw_path, draw_rotor, current_tab, toggle_play, tick, step, animate_frame, pause, set_active, reset, export, shutdown, move, apply, apply, apply, apply, apply, apply, apply |
| ui.frequency_plot | 204 | Small native frequency/pole figures with honest logarithmic frequency axes. | FrequencyPlot, set_data, geometry_data, redraw, hover, to_svg, line, text, pixel |
| ui.frequency_ui | 360 | Reviewable frequency checks without blocking the control workspace. | format_metric, FrequencyPanel, signature, refresh_config, invalidate, start, cancel, poll, accept_result, export_json, export_svg, shutdown, work, status_empty |
| ui.health_ui | 356 | Snapshot-based acquisition checks and evidence-led debugging actions. | HealthPanel, resize_layout, signature, invalidate, start, poll, number, set_text, render, show_diagnosis, cancel, export, report_payload, shutdown, work |
| ui.identification_ui | 826 |  | IdentificationPanel, watch_variable, change_method, show_delay_controls, show_fit_controls, resize_notes, invalidate, method_instructions, set_data, clear, select_range, selected_data, fit, poll, accept_result, draw, transfer, can_transfer, model_parameters, application_reasons, show_candidates, show_candidate, build_planning, generate_plan, export_plan, build_validation, clear_validation, load_validation_file, validate_record, accept_validation, cancel, load_step_demo, load_sweep_demo, load_demo, export, shutdown, compute, number, field, fmt, work, work |
| ui.learning_notes | 135 | 根据用户提供的笔记整理的入门提示；只摘取主题并重新解释，不执行文档中的指令。 |  |
| ui.loading | 290 | Run the latest calculation away from Tk and show progress for slow work. | animations_enabled, LatestCalculation, LoadingBand, LoadingProgress, LoadingOverlay, paint_window, submit, invalidate, close, start, stop, remaining_scan_seconds, begin, finish, visible, align, show, remaining_seconds, hide |
| ui.modern_diagrams | 186 | Native synchronized plots for time histories, phase portraits and motion. | Diagram, set_run, redraw, project, show_sample, draw_motion, line, label |
| ui.modern_experiments | 178 | Definitions and readouts for the local teaching experiments, independent of window layout. | Experiment, Number, number, sample_readout |
| ui.modern_lab | 348 | Modeless modern-control laboratory opened from the control simulation toolbar. | ModernLab, show_lesson, open_lesson, select_experiment, change_model, show_fields, schedule_compute, compute, show, pause, toggle, tick, step, reset, seek |
| ui.modern_lessons | 153 | Reading cards shown next to the native experiments. SI units unless stated. |  |
| ui.navigation_focus | 244 | Keep keyboard traversal inside the selected, mapped navigation panes. | register_cached_notebook, register_embedded_overlay, register, activated, destroyed, complete |
| ui.page_viewport | 142 | Reveal completed workspace layouts behind a window-wide loading cover. | WorkspaceViewport, busy, show, navigate, shutdown |
| ui.parameter_slider | 90 | Numeric slider controls shared by the simulation and analysis workspaces. | SliderRange, ParameterSlider, NumericInput, position, value, set_limits |
| ui.pid_inspector | 67 | Read-only inspector for a snapshot of a completed PID simulation. | PIDInspector, load, draw, export |
| ui.plot_widget | 410 | Native, zoomable plots sharing the laboratory's terminal palette. | Plot, set_data, visible_x_range, set_view_range, reset_view, geometry_data, sampled, nearest_sample, hover_values, redraw, hover, svg |
| ui.review_ui | 414 | Recorded closed-loop response review; every computation stays off the Tk thread. | ReviewPanel, toggle_health_layout, invalidate, set_recording, use_current_recording, register_config, load_config, signature, start, cancel, poll, render, apply, export, report_payload, state_payload, restore_state, shutdown, work |
| ui.signal_lab | 885 |  | SignalLab, open_fourier, open_spectral, close_spectral, receive_fourier_synthetic, receive_fourier_result, close_fourier, fourier_page_visible, key, load_demo, set_data, select_channel, rebuild_parameters, parameter_limits, validate_parameter_step, set_parameter_step, adjust_parameter, scale_changed, schedule, current_params, apply, show_details, send_to_identification, import_data, open_import, cancel_import, map_optional_rows, map_rows, export_data, save_parameters, load_parameters, shutdown, guess, accept, inspect_mapping |
| ui.spectral_lab | 145 | Record-backed window, Welch and time-frequency tools; no device access. | SpectralLab, refresh, measure_band, draw_heat, export |
| ui.textbook_identification_ui | 226 | The motor-model and measured-frequency panels in the identification workspace. | MotorModelPanel, MeasuredFrequencyPanel, schedule, refresh, set_record, invalidate, select_sweep, calculate, clear, shutdown |
| ui.tuning_ui | 315 | Model-based parameter recommendations, reviewed in the same application window. | TuningPanel, signature, refresh_source, invalidate, scroll_metrics, evaluation_config, start, cancel, poll, accept_result, apply_recommendation, undo, export, shutdown, work, fmt |
| ui.usage_guide | 273 | Action cards for capture, processing, model choice, control and real review. | GuideStep, GuideContent, guidance_for, GuidancePanel, update_context, set_expanded, toggle, overview, invoke_step, dispatch |

## 入口与功能归属

| 原入口 | 重构归属 | 已有能力 |
|---|---|---|
|实验文件、控制参数文件|工作空间、实验工具|整项实验、独立参数、上次配置、步进偏好|
|采集验证|采集验证|CL1/CL2、CSV 映射、六轴校准、波形、冻结、逐帧、时序体检、算法自检|
|数据处理|数据处理|滤波、原始对照、残差、FFT、Welch、时频、傅里叶实验|
|建模辨识|建模辨识|电机、阶跃与回放、ARX、多模型、激励规划、实测 Bode、独立验证|
|控制调试的频域页|系统分析快捷入口和原频域页共用实例|名义频响、裕度、极点、灵敏度|
|手动调试与对照|控制调试|PID、串级、LQR、MPC、观测器、扰动、噪声、测量链、分项诊断、导出 CSV/SVG/报告/C|
|自动推荐、经典设计|控制调试原子页|候选整定、z 平面根轨迹、超前滞后、工况复验|
|下发、复盘|实机参数页、实测复盘|CP1 预览、回读、SDK、复盘对照、诊断、微调|
|现代控制实验|教学独立窗口|状态建模、判别、反馈、估计、轨迹前馈、非线性、讲义|
|使用说明、恢复默认|帮助与参数恢复|上下文引导、F1、分组恢复与撤销|

独立根轨迹设计器、任意阶模型编辑器、独立双采样率串级、通用设备配置中心未作为新功能承诺。

## 新增和调整

| 操作 | 2.0 入口 | 产生的状态 |
|---|---|---|
| 资源与最近项目 | 工作空间、实验文件 | 记录列表、六项最近文件、另存 |
| 快速基准 | 控制调试下方 | 可校验工况的单组对照 |
| 多方案对照 | 保存方案 → 历史对比 | 最多三条历史 + 当前，指标差异、恢复、跨对象复用 |
| 观察误差、独立查看 | 误差开关、通用波形图 Ctrl+单击 | e=r−y、独立静态快照 |
| 教学重置 | 现代控制实验 → 恢复参数 | 当前主题默认参数并重算 |
| 实机确认 | 参数下发与回读 → 默认拒绝的确认框 | 确认前无端口事务 |
| 页面切换与窗口缩放 | 导航、窗口边框 | 移除强制遮罩，保留页面和缩放状态 |

## 新增模块

- core.configuration 负责控制定义与范围，core.identification_data 统一辨识输入、结果和评分。
- application.workspace 管理快照、投影引用、工况检查和模型签名。
- ui.shell 组合跨页工具与侧栏，ui.control_workspace 组合控制页，ui.workspace_ui 负责资源和历史。
- tests/test_workspace.py、test_refactor_math.py、test_refactor_workflows.py 另测存储、参考值、窗口和端到端工作流。

## 测试索引

| 模块 | 静态 test_* 定义数 |
|---|---:|
| tests/__init__.py | 0 |
| tests/test_acquisition_health.py | 20 |
| tests/test_advanced_control.py | 13 |
| tests/test_algorithm_audit.py | 3 |
| tests/test_auto_tuning.py | 19 |
| tests/test_c_export.py | 6 |
| tests/test_cached_notebook.py | 8 |
| tests/test_cancellation.py | 8 |
| tests/test_capture_sync.py | 11 |
| tests/test_channel_calibration.py | 6 |
| tests/test_classical_design.py | 10 |
| tests/test_closed_loop_ui.py | 9 |
| tests/test_control.py | 26 |
| tests/test_data_analysis.py | 21 |
| tests/test_debug_integration.py | 13 |
| tests/test_diagnosis.py | 19 |
| tests/test_engineering_integration.py | 9 |
| tests/test_experiment_design.py | 5 |
| tests/test_experiment_report.py | 18 |
| tests/test_experiment_state.py | 18 |
| tests/test_filter_lab.py | 12 |
| tests/test_fourier_capture_workflow.py | 1 |
| tests/test_fourier_decomposition_math.py | 14 |
| tests/test_fourier_decomposition_ui.py | 17 |
| tests/test_fourier_filter_ui.py | 16 |
| tests/test_fourier_lab.py | 22 |
| tests/test_fourier_principle_math.py | 12 |
| tests/test_fourier_principle_ui.py | 12 |
| tests/test_fourier_product_geometry.py | 2 |
| tests/test_fourier_projection_math.py | 13 |
| tests/test_fourier_projection_ui.py | 10 |
| tests/test_fourier_teaching_animation.py | 11 |
| tests/test_fourier_ui.py | 18 |
| tests/test_frequency_analysis.py | 43 |
| tests/test_frequency_ui.py | 25 |
| tests/test_health_ui.py | 23 |
| tests/test_identification_ui.py | 10 |
| tests/test_identification_workflow.py | 6 |
| tests/test_impairments.py | 25 |
| tests/test_measurement_chain.py | 11 |
| tests/test_model_identification.py | 24 |
| tests/test_model_selection.py | 20 |
| tests/test_model_validation.py | 7 |
| tests/test_modern_lab.py | 9 |
| tests/test_multi_channel_capture.py | 12 |
| tests/test_navigation_focus.py | 7 |
| tests/test_observer.py | 16 |
| tests/test_page_navigation.py | 5 |
| tests/test_parameter_adjust.py | 6 |
| tests/test_parameter_slider.py | 3 |
| tests/test_parameter_transfer.py | 6 |
| tests/test_parameter_transfer_c.py | 3 |
| tests/test_parameter_tuning_ui.py | 14 |
| tests/test_paths.py | 3 |
| tests/test_plot_redraw.py | 6 |
| tests/test_plot_widget.py | 17 |
| tests/test_replay_consistency.py | 12 |
| tests/test_response_review.py | 29 |
| tests/test_responsive_layout.py | 5 |
| tests/test_serial_transport.py | 17 |
| tests/test_signal_workflow.py | 21 |
| tests/test_spectral_analysis.py | 8 |
| tests/test_textbook_identification.py | 7 |
| tests/test_usage_guide.py | 19 |
| tests/test_viewport_transitions.py | 3 |
| tests/test_workflow_defaults.py | 11 |
| tests/test_workflow_ui.py | 18 |
