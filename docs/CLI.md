# FretScan 命令行与开发指南

## 从识别稿到验收报告

在独立 Skill 根目录下操作。首次 `extract` 会打印实际工作目录，以下用 `work` 表示。不要覆盖 `raw.tab.json`。

```bash
python scripts/score.py extract "练习.pdf" --work work
python scripts/score.py slice work/review.tab.json --page 1
python scripts/score.py patch work/review.tab.json changes.json
python scripts/score.py slice work/review.tab.json --page 1
python scripts/score.py patch work/review.tab.json confirm.json
python scripts/score.py report work/review.tab.json
python scripts/score.py check work/review.tab.json
python scripts/score.py export work/review.tab.json
```

### v0.11.0 的增量复核

以下路径按发布包目录示例。先从整页核对行数和原图路线，提交 `review.pages` 和 `expect`。缺少可靠路线时省略预期，报告会保留待核实状态。

```powershell
python scripts/score.py report work/review.tab.json --summary
python scripts/score.py slice work/review.tab.json --page 1 --summary --offset 0 --limit 6
python scripts/score.py slice work/review.tab.json --bars 1-4
python scripts/score.py patch work/review.tab.json changes.json --preview
python scripts/score.py patch work/review.tab.json changes.json
```

摘要未列出全部疑点时继续按偏移读取。完整报告可用 `report` 读取，`check` 和 `export` 的完整验收结果保存在受管工作目录中。已交付后重新执行同一草稿的成功检查会保留本轮交付凭据。每次导出后请使用实际输出路径和本次提取打印的 run_id。

```powershell
python scripts/score.py delivery work/review.tab.json result.gp --run-id 本次任务编号
```

`gp_read_back` 说明草稿、任务、成品路径、文件哈希和实际 GP 回读匹配。`verification` 另列独立路线与演奏预期，`needs_review` 表示仍有待核实项。没有预期时路线为 `unverified`。手写独立草稿、已有 GP 或其他格式继续用原检查流程。成品移走或编辑后原凭据不再适用。验收记录含本地绝对路径，不要直接公开。

### 可选宿主进度监测

宿主记录 `report --summary` 的 `progress.token`，下次可用 `report 草稿 --summary --previous 标识` 检测内容是否变化。也可以在宿主 Python 进程中从技能根目录导入标准库实现的监测器。

```python
from fretscan.assurance import ProgressGuard

# 阈值由宿主按任务预算选择。每个任务创建一个实例。
guard = ProgressGuard(idle_seconds=300, max_reads=6, max_tokens=50000)
# 每次工具完成和独立定时器触发时调用，参数由宿主提供。
def observe(progress, image_read, generated_tokens):
    return guard.observe(progress, read=image_read, output_tokens=generated_tokens)
```

将报告的 `progress` 对象传入。相同草稿连续读图、长时间未更新或累计输出达到阈值时，返回原因、未决页和下一步建议。宿主负责轮询、取得累计用量、提示或中止请求，并在会话结束时调用 delivery。没有接入宿主时，技能命令无法干预正在进行的模型请求。

每页独立执行读图、修订、确认三个步骤。无需修改时直接对照当前页确认。文件名 `changes.json` 和 `confirm.json` 代表调用方提供的补丁，也可用 `-` 从标准输入读取，格式见[确认示例](../skills/fretscan-gp/docs/SCHEMA.md#每页都要留下可复查的记录)。

- `slice --page` 返回当前页的 `review_page`，只有分页读取会给出复核码。`--bars` 用于局部查询。改动会使受影响页面的旧码失效。
- `report` 打印当前差异和复核状态。`check` 和 `export` 对识别任务强制检查，更新工作目录的 `acceptance.json`。导出原生 GP 后报告的 `gp` 字段来自成品回读。报告含本地校对信息，随工作目录保留。
- 仅程序能明确判定的结构错误必须修复。近似乐句的差别可能是有意变奏，跳房子和括号延音只作识别建议。已有 GP 的 `inspect` 与手工独立 JSON 不要求补录原图分页记录。

## 用独立 Skill 处理原生 GP

在仓库根目录运行下列命令。已安装的独立 Skill 可直接使用包内 `scripts/score.py`。第一次运行需要安装依赖。

```bash
python skills/fretscan-gp/scripts/score.py inspect "原谱.gp"
python skills/fretscan-gp/scripts/score.py edit "原谱.gp" --mode chord
python skills/fretscan-gp/scripts/score.py edit "原谱.gp" --mode practice --track 1
python skills/fretscan-gp/scripts/score.py edit "原谱.gp" --edits "标注.json"
python skills/fretscan-gp/scripts/score.py export "review.tab.json" --mode practice
```

- `inspect` 检查结构并给出小节播放顺序，覆盖常见反复、跳房子和单次 D.C./D.S. 跳转。多重跳转等复杂曲式仍需人工核对。
- `export` 默认原谱模式 `original`。对已有 GP 使用 `edit` 默认模式时需提供手工标注。默认在原件旁另存，遇重名加序号，显式指定已存在的输出路径会中止。
- `chord` 给已有和弦图加指号。`practice` 从实际弦品规划左手动作，优先保留可延续的按指，必要时提示横按。起手图只表示局部按法。结果中的 `review` 列出需核对的位置。请从原件分别生成各版。
- 教学版支持原生 `.gp`，每轨一个谱表，目标轨 4–8 弦且单声部。音轨从 1 开始编号。手工指号、延音和多行歌词见[字段速查](../skills/fretscan-gp/docs/SCHEMA.md)。
- 识别图片或 PDF 时可给 `extract` 添加 `--strings 4` 或 `--strings 6` 指定弦数，`--dpi 300` 调整栅格化分辨率，`--alternate "2=page2.png"` 指定同一页的备用图。查看 `recognition.pages` 和 `recognition.sources` 核对缺页、短尾行、弦数与参数来源。详见[精修流程](../skills/fretscan-gp/SKILL.md)。

## 主要特性

- **一首歌支持多图拼接与 PDF 分流**
  - 矢量 PDF（由 Guitar Pro、MuseScore、TuxGuitar 等导出）直接读取内部矢量线条与文字坐标，精度高、速度快。
  - 纯图片、长图（如公众号/吉他社保存的长图）与扫描 PDF 走本地 CPU 几何分析 + 离线 OCR（`RapidOCR`），自动去倾斜与光照校正。
  - 多张图片按输入顺序识别，自动拼成同一条音轨并跨页延续拍号与和弦。
- **一期同时支持两类吉他谱**
  - **纯数字六线谱 / 指弹谱**：识别品位 `0–24`、节奏符杆/连杠/附点、击勾弦/滑音/推弦/揉弦/闷音等常用技巧。
  - **国内流行弹唱六线谱**：识别上方和弦名与和弦指法图、六线谱上的 `×` 拨弦记号与扫弦箭头、变调夹（Capo）以及下方中文歌词，并自动把 `×` 按当前和弦图换算为 Guitar Pro 里能正常发声的实际品位；遇到和弦图禁弹弦被标 `×` 时给出校验提示。
- **本地识谱与 Agent 精修**
  - 识谱、校验和文件导出在本机完成，FretScan 引擎不会向外部服务发送谱面，也无需配置模型密钥。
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
fretscan --help
```

开发环境独立于 Skill 的用户级环境。引擎源代码位于 skills/fretscan-gp/fretscan/，请在仓库根目录完成可编辑安装后运行命令。

### 命令行批量转换与 AI 精修闭环

```bash
# 1. 提取面向 AI 精修的极简谱面 JSON，同时渲染原图页（可选按谱行切图）供 AI 对照
python -m fretscan extract song.pdf -o song.tab.json --pages-dir pages --systems-dir systems

# 2. AI 精修完成后校验拍数与和弦
python -m fretscan build song.tab.json --check

# 3. 一键同时编译输出 .gp / .gp5 / .musicxml
python -m fretscan build song.tab.json -o song-refined --all

# 也支持单步直接转换（不经精修）
python -m fretscan convert page1.png page2.png -o song.gp
python -m fretscan convert tab.pdf -o song.gp5 --style pop_strum
python -m fretscan convert tab.png -o song.musicxml
```

完整 AI 精修协议说明与提示词模板见 [docs/AI_REFINE.md](../skills/fretscan-gp/docs/AI_REFINE.md)。

### 成品和临时文件

默认只交付第一张原图或 PDF 所在目录下的 `FretScan导出/曲名.gp`。重名时生成 `曲名 (2).gp`，保留已有版本。没有曲名时，单页用文件名，多图用第一张图所在的文件夹名。可以指定其他输出路径，也可按需导出 GP5 或 MusicXML。

识别和校对稿放在 `~/.fretscan/temp/`，日志放在 `~/.fretscan/logs/`。每次开始新的默认识别任务时清理超过 7 天未使用的自动任务，失败稿也可在保留期内继续修订。首次识别后，可在 `~/.fretscan/config.json` 中调整 `retention_days`，设为 0 即关闭清理。手动指定的 `--work` 目录不参与清理。

### 发布 Skill

推送版本标签（例如 `v0.8.1`）后，GitHub Actions 会在仓库外解压 ZIP、安装依赖、自检 OCR 并试导出 GP。全部通过后才发布同一个 ZIP。维护者也可在 Git 仓库根目录运行以下命令验证。

```bash
python scripts/package_skill.py v0.8.1
python scripts/smoke_skill.py dist/fretscan-gp-v0.11.0.zip
```

## 运行测试

```bash
python -m pip install -e ".[test]"
python -m pytest -v
```
