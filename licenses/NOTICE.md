# 第三方组件与模型声明

本项目原创代码采用根目录 [`LICENSE`](../LICENSE) 中的 MIT License。

本应用「实时转写」使用或随附以下开源组件与模型。完整许可文本见各子目录。

| 组件 | 用途 | 许可 / 来源 |
| --- | --- | --- |
| PySide6 / Qt for Python (Essentials) | 桌面界面 | LGPLv3 / GPLv3（Qt 另有商业许可）。LGPLv3 全文：https://www.gnu.org/licenses/lgpl-3.0.txt ；Qt 源代码：https://code.qt.io/ |
| sherpa-onnx | 离线语音识别与 VAD 运行时 | Apache License 2.0，见 `sherpa_onnx-2.0.4/LICENSE` |
| ONNX Runtime | 模型推理 | MIT，随 sherpa-onnx 分发 |
| SenseVoiceSmall (int8) | 语音识别模型 | FunAudioLLM / SenseVoice，来源：https://github.com/FunAudioLLM/SenseVoice 与 ModelScope 模型镜像；模型文件保持原样分发 |
| Silero VAD | 语音活动检测模型 | https://github.com/snakers4/silero-vad ，模型文件保持原样分发 |
| ProcTap | Windows 按应用进程采集音频 | MIT，见 `proc-tap-1.1.1/LICENSE` |
| SoundCard | 系统播放声音采集 | BSD-3-Clause，见 `SoundCard-0.4.6/LICENSE` |
| NumPy | 音频数组运算 | BSD-3-Clause，见 `numpy-2.6.0/LICENSE.txt` |
| python-soxr | 高质量重采样 | LGPL-2.1+，见 `soxr-1.2.0/` |
| pycaw | Windows 音频会话枚举 | MIT，见 `pycaw-20260927/LICENSE` |
| comtypes | Windows COM 绑定 | MIT，见 `comtypes-1.5.1/LICENSE.txt` |
| psutil | 进程信息辅助 | BSD-3-Clause，见 `psutil-7.2.2/LICENSE` |
| PyInstaller | 打包工具 | GPLv2 附有允许分发打包程序的特例，见 `pyinstaller-6.22.3/COPYING.txt` |

该应用不修改上述第三方组件；对 Qt/PySide6 的动态链接库保持可替换。所有转写均在本机完成，不上传音频。
