# ControlLab · 经典控制实验室

把采集数据、处理信号、辨识模型、仿真调参和实测复盘放在一个窗口里。可以接 USB 串口或蓝牙串口，也可以直接导入 CSV；没有设备时，用内置示例就能走完流程。

软件在本机运行。仓库地址：[Gitee](https://gitee.com/apracity/control-theroy)。

## 启动

源码版需要 Windows 和 Python 3.10 以上，Python 安装时要带 Tkinter。

```bat
python -m pip install -r requirements.txt
python app.py
```

也可以双击 `启动实验室.cmd`。启动失败时，用上面的控制台命令查看错误。

已有 [0.1.0 安装包](http://54.66.15.119/downloads/ControlLab-0.1.0-Setup.exe)，无需另装 Python。它对应旧版构建，后续源码提交不会自动更新这个下载文件。该文件的 SHA-256：

```text
5dc6742cc7dc4c7173b479720dbdbb435437a9b0b116242cb616e9733eacd2e2
```

## 做一次实验

1. **采集验证**：选择 COM、波特率和协议，连接后确认数据在增长。蓝牙 SPP 先在 Windows 配对，再选对应 COM。没有设备就点“模拟采集”。已有 CSV 从这里导入。
2. **数据处理**：核对时间、测量 `y`、实际输入 `u` 和目标 `r`。先看原始曲线，再试滤波。调系数时可设步进，用 `− / +` 小幅修改。
3. **建模辨识**：选“自动比较：四类对象模型”，运行后看候选差异和验证段回放。结果满足条件后，点“应用到控制调试”，模型和建议控制器会一起选好。
4. **控制调试**：确认采样周期、限幅和目标，再调参数。固定一组响应作对照，结合输出、控制量和频域结果判断变化。一阶对象还可以用参数推荐。
5. **实测复盘**：登记设备实际使用的参数，导入调控后的记录，再比较实测与仿真。先解释偏差，再试微调建议，改完后重新采一组数据验证。

按 F1 可以查看当前步骤的操作入口。设置改乱了，用左下角“恢复默认”；保存实验后，下次可以连数据和参数一起打开。

“登记参数”和“采用建议”只修改软件里的设置。当前串口接入只接收数据，设备参数仍需在设备端修改。

## 目前能做什么

| 部分 | 内容 |
| --- | --- |
| 数据处理 | 原始波形、频谱、滤波前后与残差对照；均值、中值、低通、陷波、Savitzky–Golay、标量 Kalman 等 |
| 模型辨识 | 一阶惯性、二阶振荡、积分惯性、双积分；候选比较、回放误差与数据质量检查 |
| 控制仿真 | PID、串级、LQR、MPC；PID 设定值加权和积分分离；LQR/MPC 可选速度观测器 |
| 调试检查 | 频响、交越与裕度、名义闭环极点、采样间隔、序号缺失；实测对照和待验证的故障假设 |
| 保存与导出 | 实验文件、CSV、SVG、PID/串级 C 代码、单文件 HTML 实验报告 |

控制页的“导出 ▾ → 导出报告”会把当前参数、响应、频域结果和已有复盘记录放进一个 HTML 文件。缺少的记录会直接标出，不会拿模拟数据代替实测。

| 控制调试 | 数据处理 |
| --- | --- |
| ![控制调试](docs/screenshots/sim.png) | ![数据处理](docs/screenshots/signal.png) |

## 接入数据

推荐每个样本发送一行：

```text
CL1,<seq>,<t_ms>,<u>,<y>,<r>*<CRC16>
```

`u` 记录限幅后的实际施加量，`y` 是测量，`r` 是目标。字段、校验和可直接使用的 C 发送例程见 [传输协议](docs/protocol.md)。没有真实设备序号时，软件会显示丢帧未知；没有 CRC 的 CSV 也不会显示为已校验。

## 结果怎么看

自动推荐是在当前模型和搜索范围内比较候选，采到另一组数据后仍要复核。滤波变平滑不等于测得更准，目标 `r` 也不是测量真值。

频域分析使用名义线性模型。PID 的设定值权重会影响参考跟踪，积分分离按积分开启的局部条件分析；Luenberger 按完整增广状态计算。Kalman 启动时增益变化，暂不提供实际闭环极点和带宽结论；MPC 的终端 LQR 参照也不代表受约束闭环的稳定证明。

目前尚无真实设备 COM/蓝牙闭环验收记录。量化、采样抖动、测量滤波和抗混叠已有独立后端，接入主仿真与界面是后续工作。

## 开发

```text
controllab/       程序代码：core 算法、ui 界面、io 数据与报告
tests/           回归测试
tools/           自检、性能测量和验证脚本
docs/            协议、交付记录、更新记录和截图
packaging/       Windows 构建配置
resources/       C 发送端模板
assets/          图标
examples/        示例数据
```

运行测试：

```bat
python -m pip install "pillow>=10" "pywin32>=305"
python -m tools.run_full_tests
```

报告保存在 `verification/all_tests.json`，包含逐项结果、跳过原因和对应的源码散列。窗口截图只截本应用；无法截图时明确记录跳过。运行数据、测试产物和构建目录不提交到仓库。

构建使用独立环境，避免已有包影响打包：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
powershell -ExecutionPolicy Bypass -File .\packaging\build_windows.ps1 -Python .\.venv\Scripts\python.exe
```

生成安装包还需要 Inno Setup。构建输出放在 `dist/`，安装版设置保存在 `%LOCALAPPDATA%\ControlLab`。

此前本机 0.1.1 构建还缺少一项 SciPy 冻结依赖，未通过独立启动检查，暂不发布新版安装包。源码桌面入口已验证可启动，详情见交付说明。

交付情况见 [交付说明](docs/交付说明.md)，修改记录见 [更新记录](docs/CHANGELOG.md)，参与开发见 [贡献说明](docs/CONTRIBUTING.md)。源码使用 [MIT License](LICENSE)。
