# ControlLab · 经典控制实验室

**从一段开环阶跃，到可以复验的闭环模型。**

ControlLab 是面向控制实验和电机调试的 Windows 桌面应用。用串口或 CSV 取得实际输入和输出，从响应中辨识对象，把模型带进控制仿真，再用新记录检查预测。内置示例可在没有设备时走完这条流程。

**[下载安装](#下载安装)** · [跑一次阶跃实验](#跑一次阶跃实验) · [用户指南](docs/用户指南.md) · [版本记录](docs/CHANGELOG.md)

![ControlLab 二阶阶跃辨识界面，上图标出响应首峰并叠加模型回放，下图显示开环输入](docs/screenshots/readme-identification.png)

*二阶开环阶跃示例。用同一段输入回放辨识出的模型，观察模型在首峰和衰减段的误差。截图使用程序内置模拟数据。*

## 下载安装

**Windows 10／11 64 位 · v0.2.0 · 约 38 MB**

[下载 Windows 安装包](https://github.com/apracity/APRACITY/releases/download/v0.2.0/ControlLab-0.2.0-Setup.exe) · [Gitee 下载（需登录）](https://gitee.com/apracity/control-theroy/raw/downloads/ControlLab-0.2.0-Setup.exe) · [SHA-256](https://gitee.com/apracity/control-theroy/raw/downloads/ControlLab-0.2.0-Setup.exe.sha256)

双击 `ControlLab-0.2.0-Setup.exe`，安装后从开始菜单打开「经典控制实验室」。运行环境随包安装，软件可离线使用。

## 跑一次阶跃实验

1. 打开 **建模辨识 → 阶跃示例 → 二阶阶跃：超调与首峰**。响应图会标出首峰，并叠加按同一输入算出的模型曲线。
2. 核对示例结果。增益约为 **1.4**，阻尼比约为 **0.30**，自然频率约为 **5 rad/s**。切到一阶示例，可对照 63.2% 交点如何给出时间常数。
3. 点击 **应用到控制调试**。改动一个 PID 参数，看输出、控制量和调节时间怎样变化。用 **设为对照** 保存一条基准响应再比较。

![应用二阶辨识模型后的控制仿真，左侧为 PID 参数滑块，右侧为闭环指标、跟踪曲线和控制量](docs/screenshots/readme-control.png)

## 用自己的数据做实验

- **采集和检查。** 连接 USB／蓝牙串口或导入 CSV，在时域与频谱中核对实际输入、测量输出和采样间隔。可对照滤波前后的信号，也可分解频率成分。
- **辨识和复验。** 用开环阶跃估计增益、阻尼或时延，也可用实测 Bode 查幅相响应。选定模型后，用另一份记录做固定参数回放，观察残差。
- **调试和复盘。** 在仿真里比较 PID、串级、LQR 或 MPC，再把记录带进实测复盘。实验可保存参数和数据，也可导出曲线、CSV、HTML 报告和 PID 控制器 C 代码。

## 现代控制实验

在侧栏打开 **现代控制实验**。学习路径从状态方程、可控性和可观性开始，再进入极点配置、LQR、状态估计、轨迹前馈和非线性模型。每个实验都可以用滑块改参数，用时间轴检查同一时刻的状态与输出。

![Kalman 状态估计实验，四张图对照带噪位置测量、速度估计、估计误差和已知输入](docs/screenshots/readme-state-estimation.png)

*同一条模拟记录上比较龙伯格观测器和 Kalman 估计。图中同时显示速度估计和估计误差。*

## 从源码运行

在 Windows 上使用带 Tkinter 的 Python 3.10 或更新版本。

```bat
python -m pip install -r requirements.txt
python app.py
```

[用户指南](docs/用户指南.md) · [串口采集协议](docs/protocol.md) · [参数下发协议](docs/parameter_protocol.md) · [构建与贡献](docs/CONTRIBUTING.md) · [MIT 许可证](LICENSE)
