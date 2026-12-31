# ControlLab 2.0 预览交接

本地分支 refactor/controllab-2，起点 b3b3f06。未推送，未改动发布目录。源码使用 python app.py 启动。

## 完成

| 本地提交 | 范围 |
|---|---|
|160082a|审计、依赖、功能和截图测量工具|
|7ede706|共享数值范围、短窗口回归、实机确认|
|ef97bac|合并导航请求、窗口生命周期与过期计算|
|848f1c1|Workspace、项目校验与多记录保存|
|3a001ea|历史、恢复、复用、比较与顶层命令|
|c5795fe|主框架、控制工具栏、精度编辑、教学重置、独立看图|
|93efda7|未保存记录保护、排他另存、解除辨识导入环|
|1d396b9|长名称图例、历史详情滚动与回归|

[项目审计](01_project_audit.md) · [架构和依赖](02_architecture.md) · [功能与入口对照](03_function_inventory.md) · [设计规范](04_design.md) · [数学报告](05_math.md) · [性能](06_performance.md)

## 交付状态

已完成两轮全量回归。后一轮 866 项通过且无跳过。随后调整历史图例与详情，针对最终代码重跑 163 项通过。独立构建环境通过 141 项数值测试和 27 组自检。72 个页面、尺寸与缩放组合无已检查的工具栏越界。

[验收与前后截图](07_acceptance.md) · [已知边界和后续清单](08_known_issues.md) · [便携版构建](09_build.md) · [测试数据](tests.json)

便携预览位于 verification/refactor-portable/ControlLab-2.0-preview-win64.zip。包仅保存在本机，未推送。正式发行路径和用户实验保留。根目录执行 git diff --stat b3b3f06 查看修改范围，执行 python tools/run_full_tests.py 复跑原生验收。

## 需要继续验证

先复核原生 100%/125% Windows 显示、真实设备和长时间采集。后续重点是大项目异步存储、未命名编辑恢复、主窗口减负和首屏性能，具体范围见已知边界。
