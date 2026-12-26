<div align="center">

<img src="assets/logo.png" alt="FretScan 谱译" width="460" />

<p><strong>本地吉他谱离线识别 · Agent 对图精修 · Guitar Pro / MusicXML 多格式导出</strong></p>

<p>
  <a href="https://github.com/Haven-Lv/FretScan/releases/latest"><img src="https://img.shields.io/github/v/release/Haven-Lv/FretScan?style=flat-square&color=5CB6B8" alt="Latest Release" /></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-7B8CDE?style=flat-square" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/Export-.gp%20%7C%20.gp5%20%7C%20.musicxml-8E84DB?style=flat-square" alt="Export Formats" />
  <img src="https://img.shields.io/badge/License-MIT-9B7CD6?style=flat-square" alt="MIT License" />
</p>

<p>
  <a href="#快速开始作为-agent-skill-使用推荐">快速开始</a> ·
  <a href="docs/INSTALL.md">安装说明</a> ·
  <a href="docs/CLI.md">命令行与开发</a> ·
  <a href="skills/fretscan-gp/docs/AI_REFINE.md">AI 精修协议</a>
</p>

</div>

---

FretScan 谱译是一个运行在本机的吉他谱识谱与多格式导出工具，支持将吉他六线谱图片、截图、扫描件与 PDF 转换为可编辑、可播放的 Guitar Pro（`.gp` / `.gp5`）与 MusicXML（`.musicxml`）曲谱。项目同时提供 **Agent Skill（`fretscan-gp`）** 与 **Python 命令行工具（`fretscan`）**，适合吉他爱好者、扒谱整理者以及希望结合多模态 Agent 批量修谱的开发者使用。

针对有水印、排版复杂或字体缺字的中文吉他谱，单纯依赖传统 OCR 往往难以直接产出可直接演奏的成品。FretScan 采用 **「本地快速初识 → 精简 JSON 对图精修 → 严格校验并编译回读」** 的闭环：识谱与编译全部在本地完成，不向外部服务上传谱面，也不依赖第三方视觉模型密钥；接入支持看图的 Agent 后，由 Agent 对照原图完成两轮逐小节精修，再由本地引擎严格检查拍数与和弦并编译输出成品。

```mermaid
flowchart LR
    A["原图 / PDF<br/>（多页自动拼接）"] --> B["本地识谱引擎<br/>矢量解析 / CPU + RapidOCR"]
    B --> C["精简谱面 JSON<br/>review.tab.json + 原图页"]
    C --> D["Agent / 人工对图精修<br/>逐小节校对节奏、和弦与歌词"]
    D --> E["严格校验与编译<br/>拍数检查 + GP 回读验证"]
    E --> F["成品交付<br/>.gp / .gp5 / .musicxml"]
```

## 逐页校对与验收

### v0.11.0 的对图和交付检查

先核对整页、逐行边界和原图演奏路线，再按页修订。只改拍列可用 `update_beats` 保留拍号和反复。分页摘要会列出具体疑点，原图判定需逐项填写。导出后用 `delivery` 核实本轮成品，查看缺失技巧、近似记谱和路线差异。没有独立路线时仅报告结构检查和文件回读结果。详见 [CLI](docs/CLI.md) 与 [复核字段](skills/fretscan-gp/docs/SCHEMA.md#每页都要留下可复查的记录)。

v0.10.0 起，独立 Skill 会对照初识稿列出改动，标出同拍同弦冲突和近似乐句中的差异。识别引擎会查找反复双点、结尾横线、括号音与琶音，行图保留更多上下文。标记和变奏仍需要对照原图确认。

每页修订后，用 `slice --page` 查看该页差异与复核码，再通过 `patch` 单独确认。未确认或已被修改的页会阻止导出。工作目录的 `acceptance.json` 记录待核项目和复核说明，原生 GP 导出成功后还记录实际引用的和弦、非空歌词所在小节、延音、琶音和播放顺序。程序检查不能代替看图和试听。详见[逐页操作说明](skills/fretscan-gp/docs/SCHEMA.md#每页都要留下可复查的记录)。

## 从原谱到练习版

图片和 PDF 可以按原谱导出，也可以在精修后指定教学模式。已有 Guitar Pro 7/8 原生 `.gp` 可直接另存，无需重新识别。

| 你可以这样说 | 输出 |
| --- | --- |
| 按原谱导出 GP | 默认保留原谱，不加自动指法 |
| 给已有和弦图标上左手指号 | 和弦指法版，原有和弦位置和弦品不变 |
| 按实际演奏标出何时松指、加指、保留或换指 | 练习版，在已有和弦处显示起手图，并给音符标指号 |

自动规划使用食指至小指，优先避免横按。必要的横按和难以确认的位置会列入复核提示。程序会核对副本中的弦品、节奏、调弦、变调夹和歌词。自动指法需结合个人手型试弹，反复顺序检查也不能替代试听。详见[操作示例与限制](docs/CLI.md)。

## 核心能力

- **双引擎分流与多页拼接**
  - **矢量 PDF 直读**：由 Guitar Pro、MuseScore、TuxGuitar 等软件导出的矢量 PDF 直接读取内部矢量线条与文字坐标，识别快、精度高。
  - **光栅图片与扫描 PDF 识谱**：对公众号长图、截图和扫描件执行自动去倾斜、光照校正、谱行/小节线分割与本地离线 OCR（`RapidOCR`），自动过滤末尾终止双纵线，避免多切空白小节。
  - **多图成曲**：多张单页图片按输入顺序自动合并为一条音轨，跨页延续拍号与和弦状态。
- **同时覆盖数字六线谱与国内流行弹唱谱**
  - **指弹 / 数字谱**：支持 4–8 弦（含四弦贝斯）品位 `0–24`、符杆/连杠/附点/连音时值，以及击弦（`h`）、勾弦（`p`）、滑音（`s`）、推弦（`b`）、揉弦（`~`）、制音（`pm`）、断音（`st`）、幽灵音（`ghost`）和跨拍延音（`tie`）。
  - **中文弹唱谱专项适配**：识别和弦名与指法图、六线谱 `×` 拨弦记号、上下扫弦/琶音箭头（按吉他实际扫弦方向映射：六线谱 `↑` 为下扫 `down`，`↓` 为上扫 `up`）、变调夹（Capo）与下方中文歌词；同时兼容国内谱面常见的升降号前置写法（如 `D/#F`、`G/bB`、`#Fm7`），并在整曲汇总时通过跨小节指法聚类与多数投票减少水印导致的匿名和弦。
  - **改和弦自动联动品位**：精修时只需修改 `"chord"`，编译阶段自动按最新和弦指法重算该小节所有 `×` 拨弦和扫弦的实际品位与音高；若禁弹弦被标 `×`，校验器会直接定位报警。
- **三格式导出、中文无乱码与曲式支持**
  - **`.gp`（Guitar Pro 7 / 8）**：原生 UTF-8，完整写入和弦图、多把位同名和弦（保持原显示名不带 `_2` 后缀）、变调夹、轨道歌词起始小节偏移与拍级歌词，并在导出后自动做压缩包与内部结构回读验证。
  - **`.gp5`（Guitar Pro 5 / TuxGuitar）**：按 GBK 编码写出并做安全字符映射，解决同类工具导出中文乱码或截断问题。
  - **`.musicxml`（MusicXML 4.0）**：方便导入 MuseScore、Sibelius、Dorico 等打谱软件继续排版。
  - **曲式与反复标记**：三格式均支持普通反复小节线、跳房子一二房子（`volta`）以及 `Segno`、`Coda`、`Fine`、`To Coda`、`D.S. al Coda`、`D.C. al Fine` 等常见跳转记号。
- **面向 AI 与人工精修的定位辅助**
  - 中间谱面采用紧凑的 `fretscan-ai-v1` JSON 格式（一拍占一行，去掉像素坐标与 UUID），单曲通常仅 10–50 KB，且为每个小节附带只读的页码（`page`）与谱行序号（`row`）。
  - `extract` 支持 `--pages-dir` 渲染整页原图，以及可选 `--systems-dir` 按谱行自动裁切条图（`p1_r1.png`…），方便逐行放大核对易混弦线。

## 快速开始：作为 Agent Skill 使用（推荐）

需要本机已安装 **Python 3.11+**（含 `venv` 与 `pip`）。首次运行识谱或自检时会自动在 `~/.fretscan/venv/` 创建用户级共享虚拟环境并联网安装依赖；同一用户的多个 Agent 共享该环境，更新 Skill 时无需重复安装。

### 1. 安装 `fretscan-gp`

任选以下一种方式：

**方式 A：直接让 Agent 按文档安装**

> 请按 https://github.com/Haven-Lv/FretScan/blob/main/docs/INSTALL.md 全局安装或更新 fretscan-gp，并完成自检。

**方式 B：使用 `skills` CLI 安装**（需要 Node.js 与 Git）

```bash
npx skills add Haven-Lv/FretScan --skill fretscan-gp -g -y
```

**方式 C：从 Release 手动安装**

从 [Releases 最新版本](https://github.com/Haven-Lv/FretScan/releases/latest) 下载 `fretscan-gp-v*.zip`，解压到 `~/.agents/skills/`（使 `SKILL.md` 位于 `~/.agents/skills/fretscan-gp/SKILL.md`），首次执行时会自动初始化环境。详细安装、迁移与权限说明见 [安装与兼容说明](docs/INSTALL.md)。

### 2. 使用方式

将按页排序的吉他谱图片、扫描件或 PDF 发给支持看图的 Agent，并下达指令：

> 用 fretscan-gp 对照原图精修这份吉他谱，导出 GP 文件。

Agent 会依次执行：本地自动识谱 → 对照原图完成两轮逐小节精修 → 运行严格检查（0 告警）→ 编译并回读验证成品。如需额外输出 GP5 或 MusicXML，直接说明即可。

## 快速开始：作为命令行工具使用

如果不通过 Agent Skill，可在克隆仓库后单独以 Python CLI 运行。开发环境与 Skill 的用户级共享环境相互独立：

```bash
python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
# macOS / Linux
source .venv/bin/activate

python -m pip install -e .
fretscan --help
```

### 三步精修闭环

```bash
# 1. 提取精简 JSON，同时输出原图页与按行裁切图
python -m fretscan extract song.pdf -o song.tab.json --pages-dir pages --systems-dir systems

# 2. 人工或 AI 精修完成后执行严格校验（有任何告警则返回非零退出码）
python -m fretscan build song.tab.json --check --strict

# 3. 一次性编译输出 .gp、.gp5 和 .musicxml
python -m fretscan build song.tab.json -o song-refined --all
```

### 单步直接转换

```bash
python -m fretscan convert page1.png page2.png -o song.gp
python -m fretscan convert tab.pdf -o song.gp5 --style pop_strum
python -m fretscan convert tab.png -o song.musicxml
```

更多参数与场景见 [命令行与开发指南](docs/CLI.md)。

## 精简谱面格式（`fretscan-ai-v1`）

为了减少修改几万行 XML 带来的出错率，FretScan 在识别与编译之间引入了 `fretscan-ai-v1` 中间格式，一拍一行、支持按和弦自动联动 `×` 拨弦品位与扫弦音符：

```json
{
  "format": "fretscan-ai-v1",
  "metadata": { "title": "晴天", "artist": "周杰伦", "tempo": 69, "key_signature": "G", "capo": 0 },
  "chords": { "G": "320033", "D/F#": "200232", "Cadd9": "x32033" },
  "bars": [
    {
      "bar": 1,
      "page": 1,
      "row": 1,
      "meter": "4/4",
      "section": "前奏",
      "directions": ["Segno"],
      "beats": [
        {"d": "8", "chord": "Em7", "n": [[4, "x"]]},
        {"d": "8", "n": [[3, "x"]]},
        {"d": "8", "n": [[2, "x"]]},
        {"d": "8", "n": [[3, "x"]]},
        {"d": "8", "chord": "Cadd9", "n": [[5, "x"]]},
        {"d": "16", "n": [[4, 0, "h"]]},
        {"d": "16", "n": [[4, 2]]},
        {"d": "8", "n": [[2, "x"]]},
        {"d": "8", "n": [[3, "x"]]}
      ]
    }
  ]
}
```

完整字段表、技巧缩写和精修提示词模板见 [AI 精修与编译指南](skills/fretscan-gp/docs/AI_REFINE.md)。

## 成品路径与临时文件管理

- **成品输出**：使用 Skill 默认导出时，成品保存在第一张原图或 PDF 同级目录下的 `FretScan导出/曲名.gp`；若同名文件已存在，自动递增编号为 `曲名 (2).gp`，不会覆盖旧稿。原图目录内不写入任何中间 JSON 或脚本。
- **中间稿与清理**：自动识别产生的 `raw.tab.json`、`review.tab.json` 与渲染页存放在 `~/.fretscan/temp/`，运行日志存放在 `~/.fretscan/logs/`。默认在 7 天未使用后于下次默认任务自动清理；可在 `~/.fretscan/config.json` 中修改 `retention_days`（设为 `0` 关闭清理）。通过 `--work` 手动指定的目录不参与自动清理。

## 项目结构与开发测试

```text
FretScan/
├── assets/                       # 品牌视觉资产（logo.png / icon.png / social-preview.png）
├── skills/fretscan-gp/           # 可独立分发的 Agent Skill 与核心引擎源码
│   ├── SKILL.md                  # Agent 识谱、两轮校对与交付操作规程
│   ├── scripts/score.py          # 共享环境引导、任务管理、校验与导出入口
│   ├── docs/AI_REFINE.md         # fretscan-ai-v1 格式速查与精修指南
│   └── fretscan/                 # 识谱引擎（recognition / models / exporters）
├── docs/
│   ├── INSTALL.md                # 全局安装、更新与共享环境说明
│   └── CLI.md                    # 命令行用法与维护者发布说明
├── scripts/
│   ├── package_skill.py          # 打包发布 fretscan-gp-*.zip
│   └── smoke_skill.py            # 独立目录解压、OCR 自检与导出冒烟测试
└── tests/                        # 单元测试与端到端回归测试
```

运行完整测试套件与 Skill 打包校验：

```bash
python -m pip install -e ".[test]"
python -m pytest -v

# 打包并执行仓库外解压冒烟测试
python scripts/package_skill.py v0.8.1
python scripts/smoke_skill.py dist/fretscan-gp-v0.11.0.zip
```

## 文档与许可

- [全局安装与共享环境说明](docs/INSTALL.md)
- [命令行与开发指南](docs/CLI.md)
- [AI 精修协议与 JSON 格式速查](skills/fretscan-gp/docs/AI_REFINE.md)
- License: MIT
