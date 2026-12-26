# FretScan AI 精修与一键编译 GP 指南

当前发布包以 [技能入口](../SKILL.md) 和 [字段说明](SCHEMA.md) 为准。先核对每行边界与独立演奏路线。每页及时提交局部修订，使用摘要分批核查具体疑点，再分别确认。导出后校验本轮实际 GP 和凭据。

使用独立 Skill 时按 [逐页复核流程](SCHEMA.md#每页都要留下可复查的记录) 操作。下文的底层命令供开发者处理独立 JSON 样例。识别任务必须保留原始底稿，按页记录修订、确认与验收，不要绕到手工草稿模式跳过复核。

已有原生 `.gp` 可直接用 `scripts/score.py inspect` 和 `edit` 另存标注版。识别结果导出与现有文件编辑均可选择 `chord` 或 `practice`，参数见 [Skill 说明](../SKILL.md) 和 [字段速查](SCHEMA.md)。

面对排版复杂、有水印或字体缺字（如 `☒`）的吉他谱图片 / PDF，推荐采用 **「本地快速初识 → AI 对照原图精修 JSON → 命令行一键编译为 `.gp` / `.gp5` / `.musicxml`」** 的协作流程。

相比让 AI 直接手改上万行 `.musicxml` 或二进制 `.gp5`，编辑 `fretscan-ai-v1` 精简 JSON 有三个明显优势：
1. **体积缩小 90%+**：去掉像素坐标与内部 UUID，一拍占一行，整首歌通常只有 10～50 KB。
2. **改和弦自动联动 `×` 品位**：AI 只需改 `"chord": "Bm7"`，编译时由 FretScan 自动重算整小节所有弹唱 `×` 拨弦和扫弦的真实品位与音高，不会出现“品位与音高打架”。
3. **直接导出成品**：精修完成后一行命令同时校验拍数并直接产出可拖进 Guitar Pro 7/8、TuxGuitar、MuseScore 打开的成品文件。

---

## 一、三步完整工作流

### 第 1 步：本地提取初稿 JSON（可选同时导出原图页）

```powershell
# 在项目目录下执行（Windows 示例）
.\.venv\Scripts\python.exe -m fretscan extract "曲谱.pdf" -o "曲谱.tab.json" --pages-dir "pages" --systems-dir "systems"
```

- `--pages-dir "pages"` 会把 PDF 每页渲染为 `page_1.png`、`page_2.png`…，方便交给 AI 对照查看。
- `--systems-dir "systems"`（可选）会按小节定位框将每个谱行单独裁切为 `p1_r1.png`、`p1_r2.png`…，适合高密度扫描谱逐行放大核对。

### 第 2 步：把原图 + `.tab.json` 交给 AI 精修与二次复查

把 `曲谱.tab.json` 与 `pages/` 原图一起交给本地 AI Agent（如 Antigravity / Codex / Claude Code）或支持文件编辑的 AI，并附上第三节的提示词模板。

建议让 AI 按 **「一轮精修 → 二轮逐页复查」** 完成后再编译：
1. **一轮精修**：修完 `review_issues` 告警、补全被缺字或水印遮挡的和弦与歌词，修正拍号与错漏小节。
2. **二轮逐页复查**：再按页核对一次 5 项高频易错点——① 变调夹（Capo）与原曲速度（BPM）、② 段落标记（前奏/主歌/副歌/桥段/尾奏）和反复结构、③ 换和弦位置与特殊指法（如斜杠和弦、横按）、④ 旋律音/延音连线与附点节奏、⑤ 中文歌词错字与对齐拍位。

复查完后，先跑严格校验命令确认没有任何拍数或和弦问题：

```powershell
.\.venv\Scripts\python.exe -m fretscan build "曲谱.tab.json" --check
# 严格校验（有任何警告即返回非零退出码，推荐作为编译前关卡）：
.\.venv\Scripts\python.exe -m fretscan build "曲谱.tab.json" --check --strict
```

### 第 3 步：一键编译为 Guitar Pro / MusicXML 成品

```powershell
# 一次同时生成 .gp、.gp5、.musicxml 三种格式
.\.venv\Scripts\python.exe -m fretscan build "曲谱.tab.json" -o "曲谱-精修" --all

# 或仅生成单个格式（根据后缀自动识别）
.\.venv\Scripts\python.exe -m fretscan build "曲谱.tab.json" -o "曲谱-精修.gp"
```

- 生成的 `.gp` 可直接双击或拖入 **Guitar Pro 7/8** 打开与播放；`.gp5` 兼容 **Guitar Pro 5 / TuxGuitar**；`.musicxml` 兼容 **MuseScore** 等软件。
- 导出后可用 Guitar Pro 打开 .gp 文件，试听并手动调整。

---

## 二、`fretscan-ai-v1` 格式速查

```json
{
  "format": "fretscan-ai-v1",
  "metadata": {
    "title": "海屿你",
    "artist": "马也_Crabbit",
    "tempo": 100,
    "key_signature": "Ab",
    "original_key": "Ab",
    "capo": 1,
    "tab_style": "mixed",
    "string_count": 6,
    "tuning": [64, 59, 55, 50, 45, 40]
  },
  "chords": {
    "G": "320003",
    "D/F#": "200232",
    "Bm7": "x24232"
  },
  "review_issues": [
    {"bar": 8, "code": "BEAT_MISMATCH", "message": "..."}
  ],
  "bars": [
    {
      "bar": 1,
      "meter": "4/4",
      "section": "前奏",
      "beats": [
        {"d": "8", "chord": "G", "strum": "arpeggio_up"},
        {"d": "8", "n": [[2, 3]]},
        {"d": "8", "n": [[1, "x"]]},
        {"d": "8", "n": [[1, 2]]}
      ]
    }
  ]
}
```

核心字段说明：

| 字段 | 含义与写法 |
| :--- | :--- |
| `metadata` | 曲名 `title`、歌手 `artist`、速度 `tempo`、选调 `key_signature`、变调夹 `capo`（品数）、调弦 `tuning`（1 弦到 6 弦 MIDI 音高） |
| `chords` | 公共和弦指法表，6 弦到 1 弦写法：品位 0～9 用 6 字符紧凑串（如 `"x32010"`，禁弹用 `x`）；含 10 品及以上用数组 `[null, 10, 12, 12, 11, 10]`；标准和弦即使不写也会由内置 316 和弦库自动补全 |
| `review_issues` | 初识时的异常快照（只读提示，导入编译时会忽略并重新校验） |
| `bars[].meter` | 拍号，如 `"4/4"`、`"6/8"`、`"3/4"` |
| `bars[].page` / `row` | 可选只读定位提示，标注该小节在原图中的 1-based 页码与谱行序号 |
| `bars[].section` | 可选段落名，如 `"前奏"`、`"主歌"`、`"副歌"` |
| `bars[].repeat_start` / `repeat_end` | 普通反复记号：`repeat_start: true` 为反复起点，`repeat_end: 2` 为反复终点及演奏次数 |
| `bars[].volta` | 跳房子（一二房子）编号数组，如 `[1]`、`[2]`、`[1, 2]` |
| `bars[].directions` | 曲式跳转记号数组，支持 `"Segno"`、`"Coda"`、`"Fine"`、`"ToCoda"`、`"DC"`、`"DCAlCoda"`、`"DCAlFine"`、`"DS"`、`"DSAlCoda"`、`"DSAlFine"` |
| `beats[].d` | 时值：`"1"` 全音、`"2"` 二分、`"4"` 四分、`"8"` 八分、`"16"` 十六分；附点加 `.`（如 `"8."`）；三连音加 `/3`（如 `"8/3"`） |
| `beats[].n` | 音符数组 `[[弦号, 品位], ...]`，**最细 1 弦为 `1`，最粗 6 弦为 `6`**；弹唱拨弦写 `"x"`（编译时按当前和弦自动算品位），闷音写 `"X"`，数字品位写整数 `0..24`；技巧放第 3 项（`"h"` 击弦、`"p"` 勾弦、`"s"` 滑音、`"~"` 揉弦、`"pm"` 闷音、`"st"` 断音、`"ghost"` 幽灵音、`"b1"` 推弦、`"tie_start"` / `"tie"` 延音） |
| `beats[].chord` | 和弦变化时填写（同时兼容 `D/F#` 与 `D/#F` 写法）；若本拍指法与顶层 `chords` 不同，可加 `"frets": "x30003"` 覆盖单拍指法，导出 GP 时保留原和弦显示名 |
| `beats[].strum` | 扫弦/琶音方向（按吉他演奏方向）：`"down"`（下扫，对应六线谱 `↑`）、`"up"`（上扫，对应六线谱 `↓`）、`"arpeggio_down"`、`"arpeggio_up"`（无特殊手改音符时可省略 `n`，编译时自动按和弦生成） |
| `beats[].rest` | 休止符时写 `true` |
| `beats[].lyric` | 本拍对应的中文歌词 |

---

## 三、可直接复制给 AI 的精修提示词模板

```text
请对照附带的吉他谱原图（pages/page_*.png），帮我精修这份 FretScan 谱面文件（*.tab.json）。

精修要求：
1. 优先核对 `review_issues` 列出的拍数异常、缺和弦与低置信度小节，并通读每小节和弦、音符、扫弦与歌词。
2. 保持 `fretscan-ai-v1` 格式不变：
   - 1 弦为最上方细弦，6 弦为最下方粗弦；
   - 弹唱拨弦保留 `"x"`（只需把 `chord` 改对，不要手工展开 `x` 为品位数字）；
   - 扫弦/琶音直接用 `strum`（如 `"down"` / `"arpeggio_up"`）；
   - 确保每小节所有拍的 `d` 时值总和严格等于该小节 `meter`（如 4/4 拍等于 4 个四分音符）。
3. 补全正确的 `metadata`（歌名、歌手、选调、变调夹、速度）和段落名 `section`。
4. 第一轮改完后，请再做一遍**二轮逐页复查**：对照原图重点抽查变调夹/速度、换和弦位置、斜杠或横按指法、旋律音与延音、以及歌词错字和对齐拍位。
5. 复查完成后，执行：
   python -m fretscan build <修改后的.tab.json> --check --strict
   确认 0 告警、0 拍数不符，再执行：
   python -m fretscan build <修改后的.tab.json> -o <输出前缀> --all
   生成最终的 .gp、.gp5 和 .musicxml 成品。
```
