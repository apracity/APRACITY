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

## 提交说明

每次提交使用中文标题，直接说明本次修改，例如“修复切换标签时的内容空白”。正文按实际情况写清：

- 改了什么，以及解决哪个问题。
- 做了哪些验证，结果如何；只改文档时注明未运行程序测试。
- 还有什么限制，例如未接真实设备、安装包尚未更新。

不要只写“优化”“更新”或“修复问题”。代码修改同时在 `docs/CHANGELOG.md` 对应版本下补一条用户能看懂的记录；纯文档修改可以直接在提交正文说明。已推送的提交需要补充说明时，在更新记录中关联原提交，不为修改说明重写共享历史。

## 报告问题

请附：复现步骤、Python/依赖版本、`verification/all_tests.json` 或相关测试输出、必要的最小 CSV（删除设备与个人信息）。

## 项目结构

```text
controllab/       程序代码。core 算法、application 工作空间、ui 界面、io 数据与报告
tests/           回归测试
tools/           自检、性能测量和验证脚本
docs/            协议、交付记录、更新记录和截图
packaging/       Windows 构建配置
resources/       C 发送端模板
assets/          图标
examples/        示例数据
```

## 隔离构建预览版

在仓库根目录用独立环境，输出写到新的验证目录。重复构建时换一个目录，保留已有发布包。

~~~powershell
python -m venv verification\build-env
.\verification\build-env\Scripts\python.exe -m pip install -r requirements-build.txt
.\verification\build-env\Scripts\python.exe -B -X utf8 -m PyInstaller --distpath verification\preview\dist --workpath verification\preview\work packaging\ControlLab.spec
~~~

测试程序为 verification/preview/dist/ControlLab/ControlLab.exe，分发时要包含同级依赖目录。验证启动、实验往返、仿真、SDK 模板和缩放。源码运行读取仓库 data，便携程序使用用户 LocalAppData 下的 ControlLab。下方发布脚本沿用固定版本号和输出目录，预览构建不要直接运行发布脚本。

## 构建 Windows 安装包

在仓库根目录运行以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
powershell -ExecutionPolicy Bypass -File .\packaging\build_windows.ps1 -Python .\.venv\Scripts\python.exe
```

构建时使用 64 位 Python 和带简体中文语言文件的 [Inno Setup 7](https://jrsoftware.org/inno-setup/downloads)。便携程序位于 `dist/windows/0.2.0/ControlLab/`，安装包位于 `dist/installer/ControlLab-0.2.0-Setup.exe`。构建脚本会输出安装包的 SHA-256。

如果 ISCC 未安装到默认位置，可向脚本传入 `-InnoSetupCompiler <ISCC.exe 路径>`。只构建便携程序时传入 `-SkipInstaller`。版本号在 `packaging/ControlLab.iss` 中维护。

回归测试报告 verification/all_tests.json 记录逐项结果、跳过原因和源码散列。发布及验收情况见 [交付说明](交付说明.md)。
