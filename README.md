# TabForge 谱译 · 本地开源吉他谱识谱与导出工具

TabForge 是一个面向中文吉他谱的本地开源识谱工具。支持上传**单张图片、多张截图（按顺序拼成同一首曲子）或 PDF**，自动在本地识别并在浏览器里对照原图试听微调，最后一键导出 **Guitar Pro（`.gp` / `.gp5`）** 与 **MusicXML（`.musicxml`）**。

## 主要特性

- **一首歌支持多图拼接与 PDF 分流**
  - 矢量 PDF（由 Guitar Pro、MuseScore、TuxGuitar 等导出）直接读取内部矢量线条与文字坐标，精度高、速度快。
  - 纯图片、长图（如公众号/吉他社保存的长图）与扫描 PDF 走本地 CPU 几何分析 + 离线 OCR（`RapidOCR`），自动去倾斜与光照校正。
  - 多张图片支持在识别前调整页序，自动拼成同一条音轨并跨页延续拍号与和弦。
- **一期同时支持两类吉他谱**
  - **纯数字六线谱 / 指弹谱**：识别品位 `0–24`、节奏符杆/连杠/附点、击勾弦/滑音/推弦/揉弦/闷音等常用技巧。
  - **国内流行弹唱六线谱**：识别上方和弦名与和弦指法图、六线谱上的 `×` 拨弦记号与扫弦箭头、变调夹（Capo）以及下方中文歌词，并自动把 `×` 按当前和弦图换算为 Guitar Pro 里能正常发声的实际品位；遇到和弦图禁弹弦被标 `×` 时主动标黄提醒。
- **全本地离线为主 + 通用多模态视觉模型可选增强**
  - 默认纯 CPU 离线运行，无需显卡、不上传图片。
  - 内置通用 OpenAI 兼容多模态接口配置（支持本机 **Ollama `/v1`**、通义千问 Qwen-VL、硅基流动、OpenAI 等），可选**仅复核低置信度/拍数异常小节（混合模式）**或**整页视觉识别**。
- **原图对照快修与离线试听**
  - 内置离线 `alphaTab` 谱面渲染与吉他音色试听，无需安装 Node.js 或连接外网 CDN。
  - 逐小节展示原图切片与 6 弦矩阵编辑表，拍数异常标红、把握不准的数字标黄，改完实时刷新试听。
- **三格式导出且中文无乱码**
  - **`.gp`（Guitar Pro 7 / 8）**：原生 UTF-8，完整保留中文歌名、歌手、歌词、变调夹与和弦图（推荐首选）。
  - **`.gp5`（Guitar Pro 5 / TuxGuitar）**：显式按 **GBK** 编码写出并做安全字符转换，修复同类工具丢中文或乱码问题。
  - **`.musicxml`（MusicXML 4.0）**：方便导入 MuseScore、Guitar Pro、Sibelius、Dorico 等打谱软件。

## 快速开始

### Windows 一键启动

确保已安装 Python 3.11 或以上版本，直接双击根目录的 `start.bat` 即可自动创建虚拟环境、安装依赖并在浏览器打开 `http://127.0.0.1:8765`。

### 手动运行（Windows / macOS / Linux）

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
python -m tabforge
```

首次启动后，点击左侧「载入中文示例谱」即可体验离线吉他试听、改谱与三格式导出。

### 命令行批量转换与 AI 精修闭环

```bash
# 1. 提取面向 AI 精修的极简谱面 JSON，同时渲染原图页供 AI 对照
python -m tabforge extract song.pdf -o song.tab.json --pages-dir pages

# 2. AI 精修完成后校验拍数与和弦
python -m tabforge build song.tab.json --check

# 3. 一键同时编译输出 .gp / .gp5 / .musicxml（无需再开网页）
python -m tabforge build song.tab.json -o song-refined --all

# 也支持单步直接转换（不经精修）
python -m tabforge convert page1.png page2.png -o song.gp
python -m tabforge convert tab.pdf -o song.gp5 --style pop_strum
python -m tabforge convert tab.png -o song.musicxml
```

完整 AI 精修协议说明与提示词模板见 [docs/AI_REFINE.md](docs/AI_REFINE.md)。

## 下载 TabForge Skill

`skills/tabforge-gp` 可作为独立 Skill 使用。前往 [GitHub Releases](https://github.com/Haven-Lv/TabForge/releases/latest) 下载 `tabforge-gp-<版本号>.zip`，解压后即可获得完整 Skill 文件。每次推送 `v` 开头的版本标签（例如 `v1.0.0`）时，GitHub Actions 会自动打包并发布。

## 接入本地 Ollama 或通用视觉 API（可选）

点击右上角「视觉模型配置」：

- **本机 Ollama**：接口地址填 `http://127.0.0.1:11434/v1`，API Key 留空，模型填本机已拉取的视觉模型（如 `qwen2.5vl:7b`）。
- **云端兼容 API**：填写服务商的 OpenAI 兼容 Base URL（含 `/v1`）、API Key 与支持图片输入的模型名，点击「测试连接」验证后即可使用「混合复核」或「整页识别」。

## 运行测试

```bash
pytest -v
```

## 许可证

MIT License（内置第三方组件 `alphaTab`、Bravura 字体与 Sonivox 音源遵循其各自开源协议）。
