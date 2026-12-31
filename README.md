# ControlLab · 控制系统建模与仿真

**在 Windows 上搭一个电机闭环，运行仿真，再用实验数据检查模型。**

ControlLab 支持图形化控制框图、系统辨识、PID 整定和实测复盘。没有硬件也能开始，内置的七个框图案例和一组二阶伺服数据都可以直接运行。

[GitHub 新版](https://github.com/apracity/APRACITY/tree/feature/control-diagram) · [Gitee 新版与国内图源](https://gitee.com/apracity/control-theroy/tree/feature/control-diagram) · [下载安装](#下载安装) · [试跑速度环](#试跑速度环) · [跑一次阶跃实验](#跑一次阶跃实验) · [中文指南](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/docs/用户指南.md) · [更新记录](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/docs/CHANGELOG.md)

![控制框图实拍。中央是电机速度负反馈，右侧调整 PID，底部对照参考、转速和驱动电压](https://raw.githubusercontent.com/apracity/APRACITY/63dc42409afd10aee8eabad1554c05e8810e44a7/docs/diagram/speed.png)

## 下载安装

| 版本 | 获取方式 | 适合场景 |
| --- | --- | --- |
| **2.0 开发预览** | [GitHub 源码 ZIP](https://github.com/apracity/APRACITY/archive/refs/heads/feature/control-diagram.zip) · [Gitee 分支](https://gitee.com/apracity/control-theroy/tree/feature/control-diagram) | 使用控制框图、新版工作空间和下方示例 |
| **v0.2.0 安装版** | [下载 Windows 安装包](https://github.com/apracity/APRACITY/releases/download/v0.2.0/ControlLab-0.2.0-Setup.exe) · [Gitee 下载（需登录）](https://gitee.com/apracity/control-theroy/raw/downloads/ControlLab-0.2.0-Setup.exe) · [SHA-256](https://gitee.com/apracity/control-theroy/raw/downloads/ControlLab-0.2.0-Setup.exe.sha256) | Windows 10 / 11 x64，免装 Python。此版不含控制框图 |

**运行新版**　解压预览源码，在含 `app.py` 的目录打开终端。使用带 Tkinter 的 Python 3.10 或更高版本，运行以下命令。

```powershell
python -m pip install -r requirements.txt
python app.py
```

使用 Git 时请选择 `feature/control-diagram` 分支。默认分支保留旧版源码。首次试跑无需选择串口，也无需下发参数。

国内访问可从 [Gitee 框图指南](https://gitee.com/apracity/control-theroy/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/docs/diagram/README.md) 查看操作说明和原图，或在已解压的源码中打开 `examples` 文件夹。

## 试跑速度环

1. 在左侧打开 **控制框图**，选择 **案例 → 速度闭环**，按 **F5**。参考信号在 0.2 秒跳变，橙线显示电机转速。
2. 单击 PID，将 Kp 从 1.8 改为 2.4，点「应用」并再次按 F5。
3. 勾选「叠加上次结果」，只保留「转速」通道。观察首次峰值和回落过程，再切换到「驱动」检查电压代价。

要从零开始，双击模块或拖入画布，从实心输出端拖到空心输入端。按 **F** 适应窗口，按住 **Shift** 在曲线上点两次可读出时间差和幅值差。

| 想验证的问题 | 直接打开框图工程 |
| --- | --- |
| 时间常数与响应速度有什么关系？ | [一阶阶跃](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/examples/diagrams/01.cldiagram.json) |
| 如何从转速控制扩展到位置控制？ | [速度闭环](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/examples/diagrams/02.cldiagram.json) · [串级位置](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/examples/diagrams/03.cldiagram.json) |
| 怎样区分测量噪声与外部负载？ | [噪声与低通](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/examples/diagrams/04.cldiagram.json) · [负载扰动](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/examples/diagrams/05.cldiagram.json) |
| 加前馈或限制积分后，曲线如何变化？ | [前馈与反馈](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/examples/diagrams/06.cldiagram.json) · [抗积分饱和](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/examples/diagrams/07.cldiagram.json) |

![串级位置控制实拍。位置外环给出目标速度，速度内环输出电机电压](https://raw.githubusercontent.com/apracity/APRACITY/63dc42409afd10aee8eabad1554c05e8810e44a7/docs/diagram/position.png)

[框图操作与快捷键](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/docs/diagram/README.md) · [58 种模块与参数](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/docs/diagram/modules.md) · [离散 PID 导出示例](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/examples/discrete_pid.cldiagram.json) · [数学验证和已知限制](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/docs/diagram/validation.md)

## 跑一次阶跃实验

**直接看对照**　从主窗口「文件 → 打开实验」加载 [servo_step.clab.json](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/examples/servo_step.clab.json)，进入「控制设计」。当前方案是 PI，已固定的对照是 PID。工作空间保留了两组方案。

**自己辨识**　将 [servo_step.csv](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/examples/servo_step.csv) 导入「信号处理」，选择时间 `time_s`、实际输入 `u` 和输出 `y`。选取原始数据并发送至建模。在「阶跃与回放」选择「二阶阶跃：超调与首峰」，勾选「开环 / 外部激励记录」，对 0–8 秒全段运行辨识。

![系统建模实拍。801 个采样点，蓝线是示例输出，虚线是模型回放](https://raw.githubusercontent.com/apracity/APRACITY/63dc42409afd10aee8eabad1554c05e8810e44a7/docs/screenshots/servo-fit.png)

这组模拟数据在 1 秒施加单位阶跃，1.58 秒出现首峰。辨识得到增益 **1.800**、阻尼比 **0.420**、自然频率 **5.969 rad/s**。同一记录回放的 RMSE 为 0.00203，尚未做独立数据验证。

点击「用于控制设计」，完成计算后选择「固定对照」。将 Kd 调为 0，保留其他参数，按 Ctrl+Enter。两次仿真均以输出增量 1 为目标。

| 控制器 | 上升时间 | ±2% 调节时间 | 超调量 | 跟踪 RMSE |
|---|---:|---:|---:|---:|
| 推荐 PID | 1.043 s | 1.87 s | 0% | 0.2318 |
| 关闭微分的 PI | 1.217 s | 2.75 s | 0% | 0.2096 |

这次 PID 提前 0.88 s 进入并保持在调节带内，PI 的全程跟踪 RMSE 更小。两项指标衡量的时间范围不同。数据为无噪声合成记录，不代表设备实测。

![同一辨识对象上 PI 与 PID 的响应和控制量对照](https://raw.githubusercontent.com/apracity/APRACITY/63dc42409afd10aee8eabad1554c05e8810e44a7/docs/screenshots/servo-compare.png)

## 接入自己的实验

| 工作台 | 可完成的操作 |
| --- | --- |
| 数据采集、信号处理 | 通过串口或 CSV 导入，检查时间戳和异常点，比较滤波、频谱与时频图 |
| 系统建模、系统分析 | 做阶跃辨识、模型回放、独立记录验证和频域分析 |
| 控制设计、控制框图 | 整定 PID、比较方案，或自行连接控制器、执行器和反馈环路 |
| 实测复盘 | 将新记录与同工况仿真对齐，检查预测误差和参数版本 |
| 教学实验 | 交互观察状态空间、可控可观性、LQR、状态估计、轨迹和非线性系统 |

主窗口使用 `.clab.json` 保存实验，控制框图使用 `.cldiagram.json` 保存连接、参数和视图。框图支持固定步长 Euler、RK4 和同步离散仿真。C99 导出限支持的单速率离散控制器，需自行完成设备适配和板级验证。

[串口协议](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/docs/protocol.md) · [参数协议](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/docs/parameter_protocol.md) · [界面与性能记录](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/docs/ui-redesign/README.md) · [构建与贡献](https://github.com/apracity/APRACITY/blob/63dc42409afd10aee8eabad1554c05e8810e44a7/docs/CONTRIBUTING.md) · [MIT 许可证](LICENSE)
