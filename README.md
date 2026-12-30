# 实时转写

把电脑里正在播放的声音，变成看得见、留得下的文字。全程本机离线处理，不采集麦克风，也不需要浏览器或命令行窗口。

## 直接使用

双击桌面的 **实时转写** 快捷方式，或运行 `实时转写.exe`。

1. 等窗口下方状态栏显示「准备就绪」。
2. 在「音源」中勾选要监听的音源，然后点 **开始转写**。
   - **整机声音**：电脑正在播放的所有声音。
   - **应用 / 浏览器**：按应用分别采集；Chrome、Edge 以整个浏览器为单位（所有标签页和窗口），不需要安装扩展。
   - 支持多选。多路音源各自识别，每条文字前都会标出来源。为了避免重复识别和占用资源，不建议同时勾选「整机声音」和它包含的应用。
3. 需要暂停观看时，点 **停止并保存**。每次开始都会新建一份独立 TXT，不会覆盖以前的记录。

TXT 保存在 **文档\实时转写记录**。界面上的「打开本次 TXT」和「记录文件夹」可以直接打开。

## 界面功能

> 以下截图由应用的真实界面配合示例音源、示例文字、示例字幕颜色和示例模型选项渲染，仅用于展示界面与功能；实际显示以运行为准。

**主界面 · 待机**

![实时转写主界面：左侧选择音源，右侧设置识别模型和字幕浮窗，下方显示本次文字记录](docs/screenshots/01-main-ready.png)

**多音源转写 · 运行中**

![多音源转写运行中：Chrome、钉钉和 QQ 音乐同时转写，每条记录前标注来源](docs/screenshots/02-multi-source-running.png)

**停止并保存 · 本次记录**

![停止并保存后：显示本次记录段数、已保存的 TXT 文件名，并可打开本次 TXT](docs/screenshots/03-transcript-saved.png)

**文字记录 · 按音源筛选**

![文字记录按音源筛选：只显示所选 Google Chrome 的 3 条记录，标题显示“显示 3 / 共 7 段”](docs/screenshots/06-source-filter.png)

**识别模型 · 下拉切换**

![识别模型下拉框：内置 SenseVoice Small 以及可切换的其他模型选项](docs/screenshots/04-model-switch.png)

**字幕浮窗 · 自定义颜色显示效果**

![字幕浮窗置于示意背景上的效果：半透明背景、青蓝色自定义字幕并标注来源和时间](docs/screenshots/05-subtitle-overlay.png)

### 功能说明

- **界面样式**：紧凑的 Windows 7 风格经典窗口，默认 780×680，可自由调整大小。
- **识别模型**：内置 SenseVoiceSmall（中、英、日、韩、粤语，自动加标点）。点「添加模型…」可导入解压好的 sherpa-onnx 本地模型目录，随时切换；「移除」只从列表移除，不删除磁盘文件。切换模型前请先停止转写。
- **字幕颜色**：文字颜色提供白色、暖黄、薄荷三个预设，也可以选「自定义…」打开调色盘任选颜色；自定义颜色会直接显示为色块和十六进制色值，并随设置保存。
- **文字记录筛选**：在「本次文字记录」右上角的「音源」下拉框，可以在「全部音源」和本次出现过的某个音源之间切换，只查看该音源的文字；标题会同步显示「显示 x / 共 N 段」。筛选只影响界面显示，TXT 始终保留本次全部来源和文字；每次开始转写会恢复为「全部音源」。
- **字幕浮窗**：独立置顶小窗，可调字号、文字颜色（预设或自定义）、背景深浅和显示条数。关闭「鼠标穿透」后可按住浮窗拖动，位置会自动记住。
- **设置保存**：勾选的音源、模型、字幕样式、浮窗位置会保存；下次打开可直接继续。
- **快捷键**：`Ctrl+Enter` 开始转写。

## 注意事项

- 系统要求：Windows 11（按应用采集依赖较新的 Windows 音频接口）。仅作播放监听，不使用麦克风。
- 只监听当前电脑的播放设备；切换播放设备后重新打开应用即可刷新列表。
- 如果某个应用没出现在列表里：确认它正在出声，再点「刷新」。有些应用只有真正开始播放后才会出现。
- 应用或游戏若独占声卡，可能无法采集；此时可改用「整机声音」。
- 转写有数秒延迟。视频暂停、缓冲或静音时不会产生新文字。
- 单应用采集对部分系统组件、受保护音频或特殊播放方式可能无效；遇到空白可换「整机声音」。

## 数据位置

- 文字记录：`文档\实时转写记录\实时转写_日期_时间.txt`；文档目录不可写时会自动改存到设置目录下的 `transcripts`
- 导入的模型列表及设置：`%LOCALAPPDATA%\LiveTranscribe\`；该目录不可写时会自动回退到当前用户的其他可写目录
- 程序自带模型：安装目录下由 PyInstaller 打包的 `_internal\models\`

可用环境变量 `LIVE_TRANSCRIBE_DATA_DIR` 和 `LIVE_TRANSCRIPTS_DIR` 指向其他目录。

## 从源码运行

需要 Windows 11 与 Python 3.12。在项目目录中执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

打包：

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean live_transcribe.spec
```

仓库出于体积限制不包含 `dist\` 构建产物和 `models\sensevoice-int8\model.int8.onnx` 语音识别权重（超过 GitHub 单文件 100 MB 限制），这些文件仍保留在本机项目目录中。克隆仓库后若要从源码运行或重新打包，请先获取 SenseVoiceSmall int8 模型的 `model.int8.onnx`，放到 `models\sensevoice-int8\`；该目录下的 `tokens.txt` 和 `models\silero_vad.onnx` 已随仓库提供。

依赖版本见 [`requirements.txt`](requirements.txt)；第三方组件与模型的许可说明见 [`licenses/NOTICE.md`](licenses/NOTICE.md)。

## 许可证

本项目原创代码采用 [MIT License](LICENSE) 开源。随附的第三方组件与模型仍遵循各自许可，详见 [`licenses/NOTICE.md`](licenses/NOTICE.md)。
