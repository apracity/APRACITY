# 数值验收

在源码测试环境 Python 3.11.7、NumPy 1.26.4、SciPy 1.11.4 和隔离构建环境 Python 3.12.13、NumPy 2.5.4、SciPy 1.18.1 下，run_audit 均通过 27/27。详细数字和适用条件见 [源码环境测量](math.json)。

## 先复现再修复

新增 tests/test_refactor_math.py。初次四项运行有两项失败。末点才进入 ±2% 带的六点样例返回 5 s。时间常数 100 s、窗口 0.1 s 的慢响应返回 0% 超调。现在调节至少需要末端连续两点在带内，归一化峰值低于 0.98 时超调为 None。末 10% 平均误差作为描述量保留。非阶跃配置不展示阶跃专用量。

另两项独立参考保持原容差。负阶跃上升时间与 0.5 ln(9) 比较，容差 10⁻⁶ s。调节时间与 0.5 ln(50) 比较，容差一个采样周期。二阶对象用 SciPy 增广矩阵指数对照非零初始状态，阻尼比分别为 0、0.35、1 和 2.5，rtol 10⁻¹²，atol 10⁻¹³。

## 检查范围

采样频率以 Hz 表示，角频率以 rad/s 表示。ZOH 按秒推进连续对象。控制器只在采样点更新，串级内外环共用 Ts。频域测试覆盖 Nyquist 端点、采样极点、隐藏交越、裕度、执行时延和观测器更新顺序。LQR 对照 Riccati 残差，MPC 对照独立滚动计划。教材辨识另测一阶时间常数、二阶阻尼比和自然频率。模型验证与训练数据分离。频域名义稳定结论不包含饱和或未建模动态，有限窗口也无法证明渐近稳定。

| 自检项 | 结果 | 实测摘录 |
|---|---|---|
|原始数据|通过|identity_max_error = 0，known_bias_rmse = 0.25|
|滑动平均|通过|impulse_max_error = 0|
|中值去尖峰|通过|background_max_error = 0|
|一阶低通|通过|expected_gain = 0.10636，measured_gain = 0.10636，irregular_time_max_error = 1.11022e-16|
|二阶 Butterworth|通过|gain_1hz = 0.999207，expected_gain_1hz = 0.999207，gain_40hz = 0.0117332|
|陷波滤波|通过|center_amplitude_after_transient = 2.33233e-14，low_frequency_gain = 0.999997，expected_low_frequency_gain = 0.999997|
|局部多项式平滑|通过|polynomial_max_error = 1.1724e-13|
|一维卡尔曼估计|通过|q_variance_per_second = 0.2，r_measurement_variance = 0.3，state_max_error = 0|
|多项式去趋势|通过|polynomial_residual_max = 2.66454e-15，normalized_normal_equation_residual = 2.17523e-14|
|单边幅度谱|通过|amplitude_max_error = 2.22045e-15，dc_amplitude = 3，sinusoid_amplitude = 2|
|PID 与抗积分饱和|通过|pi_sequence_max_error = 4.44089e-16，antiwindup_reverse_output = 0.9|
|位置／速度串级 PID|通过|first_eight_commands_max_error = 0，outer_limited_first_actuator_input = 0.4|
|LQR 状态反馈|通过|maximum_normalized_riccati_residual = 6.65751e-16，maximum_unsaturated_design_pole_radius = 0.953479，scalar_gain_error = 0|
|MPC 预测控制|通过|maximum_unconstrained_first_move_difference = 3.28626e-14，independent_plan_max_difference = 5.32907e-15，plan_peak_input = 0.7|
|开环一阶时延辨识|通过|gain = 1.39999，tau = 0.449996，delay = 0.120001|
|一阶惯性对象 ZOH|通过|checked_cases = 3，matrix_exponential_max_error = 8.32667e-17|
|二阶振荡对象 ZOH|通过|checked_cases = 15，matrix_exponential_max_error = 4.44089e-16|
|积分惯性对象 ZOH|通过|checked_cases = 3，matrix_exponential_max_error = 1.11022e-16|
|双积分对象 ZOH|通过|checked_cases = 3，matrix_exponential_max_error = 0|
|阶跃响应指标|通过|maximum_rise_time_error = 6.09873e-09|
|非整数采样执行时延|通过|delay_seconds = 0.015，sample_period_seconds = 0.01，first_effect_max_error = 0|
|ARX 动态最小二乘辨识|通过|parameter_max_error = 1.26565e-14，nonzero_transport_delay_seconds = 0.06|
|ARX 验证与时延选择|通过|train_samples = 336，validation_samples = 144，unmodelled_offset_validation_rmse = 2.5|
|一阶模型 PI／PID 自动推荐|通过|balanced_before_score = 2.59128，balanced_after_score = 0.191082，balanced_tested_candidates = 82|
|采样实现的频域与名义极点体检|通过|zoh_a = 0.947381，zoh_b = 0.0736667，expected_sampled_pole = 0.777947|
|原始采样时序与序号体检|通过|effective_fs_hz = 100，median_dt_s = 0.01，window_missing_sequences = 2|
|原始记录证据与下一次实验|通过|saturation_fraction = 1，longest_saturation_s = 3.99，normal_holding_diagnosis_count = 0|

复现命令为 python -m controllab.core.algorithm_audit 和 python -m unittest tests.test_refactor_math tests.test_frequency_analysis tests.test_textbook_identification tests.test_observer。完整算法边界、公式与残差参考各测试源码。
