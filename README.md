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

## 用一个 ZIP 安装 Codex Skill

只想让 Agent 把吉他谱转成 GP 文件时，下载 [最新 Release](https://github.com/Haven-Lv/TabForge/releases/latest) 里的 **`tabforge-gp-v*.zip`** 即可。包中包含识谱引擎、导出器和校对说明，无需克隆仓库或启动网页服务。访问私有 Release 需要仓库读取权限，也可使用已有的本地 ZIP。

### 复制给 Agent 的安装指令

```text
请帮我安装 TabForge 的 tabforge-gp Skill。
1. 如果我附上了 ZIP，优先用该文件。否则用已登录的 GitHub 账号，从 Haven-Lv/TabForge 最新正式 Release 下载 tabforge-gp-v*.zip。不要下载 Source code，也不要索要令牌。
2. 检查 Python 3.11+、venv 和 pip 是否可用。将 ZIP 中的 tabforge-gp 文件夹安装到 Codex 的 skills 目录（优先使用 CODEX_HOME/skills，未设置时使用 ~/.codex/skills）。已有旧版时，先备份到 skills 目录外，再安装新版本。
3. 确认 tabforge-gp/SKILL.md、tabforge-gp/tabforge/__main__.py 和 tabforge-gp/requirements.txt 存在。用上面确认的 Python 执行安装目录中的 scripts/score.py setup，允许它联网创建独立环境并安装依赖。
4. 检查命令退出状态和 OCR 自检结果。告诉我实际安装路径、安装是否成功，以及如何用一张图片试用。失败时说明原因，保留备份。
```

### 手动安装与使用

1. 准备 Python 3.11 或更高版本（推荐 3.12，需包含 `venv` 和 `pip`）。将 ZIP 解压到可写的 Codex 技能目录，确保只有一层 `tabforge-gp` 文件夹。
2. 在新会话中发一张六线谱图片，告诉 Agent “请用 $tabforge-gp 对照原图精修并导出 GP 文件”。Agent 负责两轮看图校对，脚本负责本地识别、校验和导出。
3. 首次转换会在 Skill 目录创建 `.venv` 并联网安装依赖。也可以先在该目录执行 `python scripts/score.py setup` 检查 OCR 和导出器。安装中断可重试，依赖清单未变时复用环境。后续本地识谱无需联网，Agent 服务本身可能需要网络。

需要浏览器编辑器、试听或开发环境时，请使用上面的完整项目安装方式。

### 发布 Skill

推送版本标签（例如 `v0.1.0`）后，GitHub Actions 会在仓库外解压 ZIP、安装依赖、自检 OCR 并试导出 GP。全部通过后才发布同一个 ZIP。维护者也可在 Git 仓库根目录运行以下命令验证。

```bash
python scripts/package_skill.py v0.1.0
python scripts/smoke_skill.py dist/tabforge-gp-v0.1.0.zip
```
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
