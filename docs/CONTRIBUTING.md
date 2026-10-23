# 贡献指南

## 环境

- Windows 10/11，Python 3.10+（含 Tkinter）
- 运行依赖：`python -m pip install -r requirements.txt`
- 测试额外依赖：`python -m pip install "pillow>=10" "pywin32>=305"`

## 提交前自检

```bat
python app.py
python -m tools.run_full_tests
```

全量回归会运行两档窗口尺寸的原生截图；截图只在独立子进程中截取本应用客户区，失败时会明确 skip，不会挂起。

## 约定

- 程序代码放在 `controllab/`，测试放在 `tests/`，验证工具放在 `tools/`。C 发送模板位于 `resources/telemetry/`。
- 不提交 `data/`、`backups/`、`exports/` 下的生成内容、`verification/` 下的截图/JSON/日志，或账号与设备信息。
- 不改动默认行为时，请补一条“默认关闭/默认参数与基线逐点一致”的回归测试。
- 涉及控制算法的改动，请在 PR 说明中写清：对象模型、采样周期、限幅、时延、噪声，以及结论的适用边界。
- 不把仿真、单元测试或频域名义分析描述成硬件验收；没有真实设备记录时，明确写“未联调”。

## 报告问题

请附：复现步骤、Python/依赖版本、`verification/all_tests.json` 或相关测试输出、必要的最小 CSV（删除设备与个人信息）。
