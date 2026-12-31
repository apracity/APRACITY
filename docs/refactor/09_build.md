# Windows 便携版验证

应用入口为 app.py。构建过程沿用 packaging/ControlLab.spec。当前 Python 3.11 的系统环境包含与 PyInstaller 不兼容的 pathlib 回移包，既有 .venv-build 缺少部分模块。未卸载或修改这些环境。

本次在 verification/refactor-portable/env 使用 uv 离线缓存建立独立的 Python 3.12.13 环境。构建使用 PyInstaller 6.22.3、NumPy 2.5.4、SciPy 1.18.1、pyserial 3.5。常规独立构建命令见 [构建说明](../CONTRIBUTING.md)。

## 交付文件

- 便携包位于 verification/refactor-portable/ControlLab-2.0-preview-win64.zip。完整解压后启动 ControlLab/ControlLab.exe，保留整个 _internal 目录。
- 同目录的 .zip.sha256 与 [运行记录](portable.json) 保存校验值。压缩包完整性检查通过，未带入本地会话、最近文件和实验项目。
- 在临时 LOCALAPPDATA 下启动，找到本进程的 [主窗口](screens/portable.png)，验证 1460×940 客户区并正常关闭。退出码 0，生成会话配置。启动计时包含冻结程序加载，无法与 Tk 构造计时直接比较。
- 构建日志报告 scipy.special._cdflib 隐式导入未找到。检查本地 hook-scipy.special._ufuncs.py 后确认，该构建钩子对 SciPy ≥1.13 会请求这个模块。构建环境中 find_spec 返回 None，scipy.special.ndtr(0) 返回 0.5。项目无直接导入。程序能启动，同一 Python 构建环境通过 27 组算法自检和 141 项数值回归，未观察到该警告影响受测路径。全套自动化在源码环境运行，未逐项在冻结程序内执行。
- 仅交付本地未签名预览包。未运行 Inno Setup，未更新下载链接、版本号或正式发布目录。

## 构建环境复核路径

在构建解释器下执行下列命令。覆盖离散控制、频域、模型辨识、独立复验、教学模型、频谱与边界值。详细自检读数见 [Python 3.12 记录](math-build.json)。

~~~powershell
python -m controllab.core.algorithm_audit
python -m unittest tests.test_refactor_math tests.test_frequency_analysis tests.test_model_identification tests.test_textbook_identification tests.test_model_validation tests.test_advanced_control tests.test_control tests.test_modern_lab tests.test_spectral_analysis
~~~
