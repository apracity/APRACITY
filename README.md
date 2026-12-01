# ControlLab · 经典控制实验室

ControlLab 是面向控制理论学习和电机调试的 Windows 桌面实验室。可以用内置示例练习阶跃辨识和控制器设计，也可以接入串口设备或导入 CSV，把自己的波形从采集、辨识一路带到闭环调试和实测复盘。

## 下载安装

**Windows 10／11 64 位 · v0.2.0 · 约 38 MB**

登录 Gitee 后[下载 Windows 安装包](https://gitee.com/apracity/control-theroy/raw/downloads/ControlLab-0.2.0-Setup.exe)，运行 `ControlLab-0.2.0-Setup.exe`，然后从开始菜单打开「经典控制实验室」。Python 和运行依赖随包安装，可离线使用。[SHA-256 校验文件](https://gitee.com/apracity/control-theroy/raw/downloads/ControlLab-0.2.0-Setup.exe.sha256)

也可通过 Git 取得同一安装包。下载后运行 `ControlLab-downloads/ControlLab-0.2.0-Setup.exe`。

```bash
git clone --depth 1 --single-branch --branch downloads https://gitee.com/apracity/control-theroy.git ControlLab-downloads
```

## 第一次打开

1. **先看一次阶跃。** 打开「建模辨识 → 阶跃示例」，选一阶或二阶。观察 63.2% 交点、首峰和同输入回放曲线。
2. **再调控制器。** 把通过回放检查的模型应用到「控制调试」，用滑块改变参数，对比跟踪、控制量和频域结果。
3. **换成自己的数据。** 在「采集验证」连接串口或导入 CSV，核对时间、实际输入 `u` 和测量输出 `y`。辨识后再用一份新记录做独立复验。

按 **F1** 查看当前页面的操作入口。实验文件可以保存参数和数据，方便日后重开。

## 实验内容

| 模块 | 可以做的实验 |
| --- | --- |
| 数据采集与信号处理 | USB／蓝牙串口、CSV、六轴校准、实时波形、傅里叶分解、滤波对照及频谱分析 |
| 电机建模与系统辨识 | 直流电机状态模型、一阶／二阶开环阶跃、时延、实测 Bode、一阶 ARX 与独立回放 |
| 控制器设计与仿真 | PID、串级 PI、极点配置、LQR、MPC、龙伯格与 Kalman 状态估计、轨迹和前馈 |
| 实测复盘与导出 | 对照实测与仿真，导出 CSV、SVG、C 控制器代码和 HTML 实验报告 |

[用户指南](docs/用户指南.md) · [串口采集协议](docs/protocol.md) · [参数下发协议](docs/parameter_protocol.md) · [版本更新记录](docs/CHANGELOG.md)

## 从源码启动

在 Windows 上使用带 Tkinter 的 Python 3.10 或更新版本。

```bat
python -m pip install -r requirements.txt
python app.py
```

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

构建时使用 64 位 Python 和带简体中文语言文件的 [Inno Setup 7](https://jrsoftware.org/inno-setup/downloads)。便携程序位于 `dist/windows/0.2.0/ControlLab/`，安装包位于 `dist/installer/ControlLab-0.2.0-Setup.exe`。构建脚本会输出安装包的 SHA-256。

如果 ISCC 未安装到默认位置，可向脚本传入 `-InnoSetupCompiler <ISCC.exe 路径>`。只构建便携程序时传入 `-SkipInstaller`。版本号在 `packaging/ControlLab.iss` 中维护。

交付情况见 [交付说明](docs/交付说明.md)，修改记录见 [更新记录](docs/CHANGELOG.md)，参与开发见 [贡献说明](docs/CONTRIBUTING.md)。源码使用 [MIT License](LICENSE)。
