# 重构前审计 · main b3b3f06

扫描 170 份受版本管理的源码、构建脚本和说明，解析 153 份 Python、启动和 spec 语法树。排除本地实验、缓存、发布包和第三方环境。深度遍历所有入口有 265 次返回路径中已有模块，重复路径合并后涉及两组互依模块。静态扫描不覆盖运行期回调环。

## 风险与顺序

1. P0　CP1 的 start 校验配置、采集占用与串口，随即开线程，缺少独立确认。回读已逐字段比对。禁止自动重发。检查取消、离页与异常。
2. P0　实验 v1 严格字段校验、100 MB 限制、同目录临时文件原子替换可保留。基准只有标签和数组，辨识保存摘要但打开后需重算。打开项目需清理旧撤销与异步结果。上次会话仅恢复控制参数。
3. P1　App 同时拼装全部页面、管理编辑器别名、跨页回调、任务轮询、导出与恢复。控制调试选项散在四组，主栏和标题占用高度。对照未核对输入或模型。识别结果通过 Config 送入手动页，频域和部署继续读取编辑器。
4. P1　WorkspaceViewport 为切页和 resize 设置 26/115 ms 等待并强制遮罩最短时间。Plot 已防抖且缓存实例，保留缩放、游标、抽点与 SVG。关注隐藏页轮询和过期仿真。
5. P2　核对 core 和 UI 重复范围、长方法、串口队列终止路径。大文件验证、处理和序列化仍在 UI 线程。全局 Tk 绑定、样式、预设、磁盘偏好是共享状态。测试需隔离 data。
6. 发布沿用 packaging 下 PyInstaller 与 Windows 安装脚本。本轮不覆盖 dist、安装包或远程标签。测试基线、性能与截图分开留证。

## 最长定义

| 行数 | 文件 | 类型 | 名称 |
|---:|---|---|---|
|1300|controllab/app.py|ClassDef|App|
|864|controllab/ui/fourier_ui.py|ClassDef|FourierLab|
|837|controllab/ui/signal_lab.py|ClassDef|SignalLab|
|801|controllab/ui/identification_ui.py|ClassDef|IdentificationPanel|
|685|controllab/ui/fourier_principle.py|ClassDef|FourierPrinciple|
|680|controllab/ui/debug_ui.py|ClassDef|DebugPanel|
|394|controllab/ui/review_ui.py|ClassDef|ReviewPanel|
|393|controllab/ui/plot_widget.py|ClassDef|Plot|
|337|controllab/ui/health_ui.py|ClassDef|HealthPanel|
|337|controllab/ui/fourier_filter.py|ClassDef|FourierFilter|
|334|controllab/ui/frequency_ui.py|ClassDef|FrequencyPanel|
|313|controllab/ui/modern_lab.py|ClassDef|ModernLab|
|296|controllab/ui/tuning_ui.py|ClassDef|TuningPanel|
|262|controllab/ui/control_settings.py|ClassDef|ControlSettings|
|244|controllab/ui/cached_notebook.py|ClassDef|CachedNotebook|
|210|controllab/io/experiment_report.py|FunctionDef|render_html|
|201|controllab/ui/navigation_focus.py|ClassDef|_FocusRegistry|
|201|controllab/ui/control_design_ui.py|ClassDef|ControlDesignPanel|
|194|controllab/ui/frequency_plot.py|ClassDef|FrequencyPlot|
|190|controllab/ui/deployment_ui.py|ClassDef|DeploymentPanel|
|178|controllab/ui/fourier_synthesis_view.py|ClassDef|SynthesisAnimation|
|178|controllab/core/frequency_analysis.py|FunctionDef|analyze_frequency|
|171|controllab/core/observer.py|ClassDef|StateObserver|
|159|controllab/core/data_analysis.py|FunctionDef|process_signal|
|158|controllab/ui/modern_diagrams.py|ClassDef|Diagram|
|157|controllab/ui/debug_ui.py|FunctionDef|__init__|
|144|controllab/core/diagnosis.py|FunctionDef|diagnose_recording|
|142|controllab/ui/identification_ui.py|FunctionDef|__init__|
|140|controllab/core/acquisition_health.py|FunctionDef|analyze_acquisition|
|139|controllab/io/serial_transport.py|ClassDef|ProtocolParser|
|135|controllab/ui/textbook_identification_ui.py|ClassDef|MeasuredFrequencyPanel|
|133|controllab/ui/spectral_lab.py|ClassDef|SpectralLab|
|133|controllab/ui/page_viewport.py|ClassDef|WorkspaceViewport|
|129|controllab/io/serial_transport.py|ClassDef|SerialReceiver|
|128|controllab/ui/fourier_path_view.py|FunctionDef|draw_path_view|

## 重复与环路

长度至少八行的函数体没有完全相同的 AST。语义重复仍有两个典型例子。ControlSettings 与 Config 分别维护范围，close 与 destroy 重复取消同一批任务。前者已提取共享范围，后者集中到 destroy。

基线的仿真与观测器通过 Config 互相依赖。辨识分派器延迟调用多模型与教材路径，后两者反向读取结果类型、输入验证、采样和评分。函数内导入避免启动即失败，仍会增加独立测试和修改成本。
