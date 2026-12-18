# TabForge 命令行与开发指南

## 主要特性

- **一首歌支持多图拼接与 PDF 分流**
  - 矢量 PDF（由 Guitar Pro、MuseScore、TuxGuitar 等导出）直接读取内部矢量线条与文字坐标，精度高、速度快。
  - 纯图片、长图（如公众号/吉他社保存的长图）与扫描 PDF 走本地 CPU 几何分析 + 离线 OCR（`RapidOCR`），自动去倾斜与光照校正。
  - 多张图片按输入顺序识别，自动拼成同一条音轨并跨页延续拍号与和弦。
- **一期同时支持两类吉他谱**
  - **纯数字六线谱 / 指弹谱**：识别品位 `0–24`、节奏符杆/连杠/附点、击勾弦/滑音/推弦/揉弦/闷音等常用技巧。
  - **国内流行弹唱六线谱**：识别上方和弦名与和弦指法图、六线谱上的 `×` 拨弦记号与扫弦箭头、变调夹（Capo）以及下方中文歌词，并自动把 `×` 按当前和弦图换算为 Guitar Pro 里能正常发声的实际品位；遇到和弦图禁弹弦被标 `×` 时给出校验提示。
- **本地识谱与 Agent 精修**
  - 识谱、校验和文件导出在本机完成，TabForge 引擎不会向外部服务发送谱面，也无需配置模型密钥。
  - 使用 Skill 时，由支持看图的 Agent 对照原图完成两轮校对。Agent 如何处理图片和数据取决于所用平台及其设置。
- **三格式导出且中文无乱码**
  - **`.gp`（Guitar Pro 7 / 8）**：原生 UTF-8，完整保留中文歌名、歌手、歌词、变调夹与和弦图（推荐首选）。
  - **`.gp5`（Guitar Pro 5 / TuxGuitar）**：显式按 **GBK** 编码写出并做安全字符转换，修复同类工具丢中文或乱码问题。
  - **`.musicxml`（MusicXML 4.0）**：方便导入 MuseScore、Guitar Pro、Sibelius、Dorico 等打谱软件。

## 命令行快速开始

安装 Python 3.11 或更高版本，在仓库根目录执行以下命令。仅使用 Agent Skill 时可跳过本节。

```bash
python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
# macOS / Linux 请改用 source .venv/bin/activate
python -m pip install -e .
tabforge --help
```

开发环境独立于 Skill 的用户级环境。引擎源代码位于 skills/tabforge-gp/tabforge/，请在仓库根目录完成可编辑安装后运行命令。

### 命令行批量转换与 AI 精修闭环

```bash
# 1. 提取面向 AI 精修的极简谱面 JSON，同时渲染原图页（可选按谱行切图）供 AI 对照
python -m tabforge extract song.pdf -o song.tab.json --pages-dir pages --systems-dir systems

# 2. AI 精修完成后校验拍数与和弦
python -m tabforge build song.tab.json --check

# 3. 一键同时编译输出 .gp / .gp5 / .musicxml
python -m tabforge build song.tab.json -o song-refined --all

# 也支持单步直接转换（不经精修）
python -m tabforge convert page1.png page2.png -o song.gp
python -m tabforge convert tab.pdf -o song.gp5 --style pop_strum
python -m tabforge convert tab.png -o song.musicxml
```

完整 AI 精修协议说明与提示词模板见 [docs/AI_REFINE.md](../skills/tabforge-gp/docs/AI_REFINE.md)。

### 成品和临时文件

默认只交付第一张原图或 PDF 所在目录下的 `TabForge导出/曲名.gp`。重名时生成 `曲名 (2).gp`，保留已有版本。没有曲名时，单页用文件名，多图用第一张图所在的文件夹名。可以指定其他输出路径，也可按需导出 GP5 或 MusicXML。

识别和校对稿放在 `~/.tabforge/temp/`，日志放在 `~/.tabforge/logs/`。每次开始新的默认识别任务时清理超过 7 天未使用的自动任务，失败稿也可在保留期内继续修订。首次识别后，可在 `~/.tabforge/config.json` 中调整 `retention_days`，设为 0 即关闭清理。手动指定的 `--work` 目录不参与清理。

### 发布 Skill

推送版本标签（例如 `v0.6.0`）后，GitHub Actions 会在仓库外解压 ZIP、安装依赖、自检 OCR 并试导出 GP。全部通过后才发布同一个 ZIP。维护者也可在 Git 仓库根目录运行以下命令验证。

```bash
python scripts/package_skill.py v0.6.0
python scripts/smoke_skill.py dist/tabforge-gp-v0.6.0.zip
```

## 运行测试

```bash
python -m pip install -e ".[test]"
python -m pytest -v
```
