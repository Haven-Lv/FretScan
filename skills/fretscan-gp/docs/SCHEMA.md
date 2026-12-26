# `fretscan-ai-v1` 精修格式速查

主要用于编辑 `review.tab.json`。`review_issues` 是初识快照，校验与编译时会忽略并重新计算。

## 最小示例

```json
{
  "format": "fretscan-ai-v1",
  "metadata": {
    "title": "晴天",
    "artist": "周杰伦",
    "tempo": 72,
    "key_signature": "G",
    "original_key": "G",
    "capo": 0,
    "tab_style": "mixed",
    "string_count": 6,
    "tuning": [64, 59, 55, 50, 45, 40]
  },
  "chords": {
    "G": "320003",
    "D/F#": "200232",
    "Em7": "022030",
    "Cadd9": "x32033"
  },
  "bars": [
    {
      "bar": 1,
      "page": 1,
      "row": 1,
      "meter": "4/4",
      "section": "前奏",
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
    },
    {
      "bar": 2,
      "page": 1,
      "row": 2,
      "meter": "4/4",
      "beats": [
        {"d": "4", "chord": "G", "strum": "down", "n": [[6, "x"], [5, "x"], [4, "x"]], "lyric": "晴"},
        {"d": "4", "strum": "down", "lyric": "天"},
        {"d": "2", "chord": "D/F#", "strum": "up"}
      ]
    }
  ]
}
```

## 字段说明

| 字段 | 写法与约束 |
| :--- | :--- |
| `metadata` | `title`、`artist`、`tempo`（BPM）、`key_signature`（选调）、`original_key`、`capo`（品数）、`tab_style`（`auto`/`numeric`/`pop_strum`/`mixed`）、`string_count`、`tuning`（1 弦到 6 弦 MIDI 音高，标准调弦 `[64, 59, 55, 50, 45, 40]`） |
| `chords` | 公共和弦指法表，**6 弦到 1 弦**顺序：0～9 品写 6 位紧凑串（如 `"x32010"`，禁弹写 `x`）；含 10 品及以上写数组 `[null, 10, 12, 12, 11, 10]`；高把位或横按可写 `{"frets": [...], "base_fret": 7, "barres": [7]}`。标准常用和弦可自动补全 |
| `bars[].bar` | 1-based 小节号 |
| `bars[].page` / `row` | 可选只读定位提示（对应 `pages/page_N.png` 与 `systems/pN_rM.png`） |
| `bars[].meter` | 拍号，如 `"4/4"`、`"6/8"`、`"3/4"`；弱起小节加 `"is_anacrusis": true` |
| `bars[].section` / `tempo` | 可选段落名（如 `"前奏"`、`"主歌"`、`"副歌"`）与局部变速 |
| `bars[].repeat_start` / `repeat_end` | 反复起点 `true`；反复终点填演奏次数（如 `2`） |
| `bars[].volta` | 跳房子编号数组，如 `[1]`、`[2]`、`[1, 2]` |
| `bars[].directions` | 跳转记号数组：`"Segno"`、`"Coda"`、`"Fine"`、`"ToCoda"`、`"DC"`、`"DCAlCoda"`、`"DCAlFine"`、`"DS"`、`"DSAlCoda"`、`"DSAlFine"` |
| `beats[].d` | 时值：`"1"` 全、`"2"` 二分、`"4"` 四分、`"8"` 八分、`"16"` 十六分、`"32"` 三十二分；附点加 `.`（`"8."`）；三连音加 `/3`（`"8/3"`）；其他连音用 `"/num:den"` |
| `beats[].rest` | 休止符写 `true`；**不得**与 `n` 或 `strum` 同时出现 |
| `beats[].n` | 音符数组 `[[弦号, 品位], ...]`，**最细 1 弦为 `1`（最上方），最粗 6 弦为 `6`（最下方）**。品位：整数 `0..24`、弹唱拨弦 `"x"`（编译时按当前和弦自动算有音高实药品位，勿手工展开，**严禁**为保留叉号外观改成死音 `"X"`）、闷音/死音 `"X"`。技巧放第 3 项（空格分隔）：`"h"` 击弦、`"p"` 勾弦、`"s"` / `"s:legato"` 滑音、`"~"` 揉弦、`"pm"` 闷音、`"st"` 断音、`"ghost"` 幽灵音、`"tie_start"` / `"tie"` 延音、`"b1"` 推弦、`"harm:natural"` 泛音。**注意**：`"h"` / `"p"` / 连接滑音 `"s"` 写在**起始音**上，目标音写在同弦紧邻下一拍；延音须成对写 `"tie_start"` 与 `"tie"` 且两端弦号和解析后品位一致 |
| `beats[].chord` | 和弦变化时填写（兼容 `D/F#` 与 `D/#F`）；单拍指法不同于顶层 `chords` 时加 `"frets": "x30003"` 覆盖。**禁止**残留 `Chord1` 等匿名占位名 |
| `beats[].strum` | 扫弦/琶音（按演奏方向）：`"down"`（下扫，对应六线谱 `↑`）、`"up"`（上扫，对应 `↓`）、`"arpeggio_down"`、`"arpeggio_up"`；全弦扫弦省略 `n` 由编译自动按和弦生成；低音或高音**短扫弦**可同时保留 `strum` 并显式列出覆盖弦的 `"x"`（如低音三弦 `{"d": "8", "strum": "down", "n": [[6, "x"], [5, "x"], [4, "x"]]}`） |
| `beats[].lyric` / `text` / `dynamic` | 本拍歌词、可选文字注释与力度（`"ppp"`～`"fff"`） |

## 分页复核和原生 GP 标注

识别稿的 `recognition.pages` 按原页顺序记录检测结果，`recognition.sources` 记录参数来源。用 `slice --page N` 检查缺页，必要时通过 `replace_bars` 的 `page` 插入整页。识别数量与原图不符时先修正小节。原图明确支持调整预期值、确认弦数或拍号，或整页确实无谱时，才在 `patch` 中提交对应项。下例的各项均可单独使用。

```json
{"review":{"pages":{"2":{"non_music":true},"3":{"expected":8,"strings_reviewed":true}},"meter_reviewed":true}}
```

在草稿中，`chords` 可以包含 `"C":{"frets":"x32010","fingers":[null,3,2,0,1,0]}`。两列都按低音到高音排列。指号为 1–4 或显式指定的 `"T"`，空弦和禁弹弦用 0 或 null。拍内可写 `"lyrics":["第一行","第二行"]`，最多五行，若保留 `lyric` 须与第一行一致。音符可写 `[2,1,"lh:1 rh:i let_ring"]`。这些扩展以原生 GP 输出为准。

已有 GP 用 `edit --edits 标注.json` 传入 UTF-8 数组。音轨只用命令行参数 `--track` 指定。练习版自动规划左手，与手工 `left` 互斥。音轨、小节、拍位和弦号均从 1 开始，拍位按该小节的事件顺序计数，包含休止符。1 弦为最高音弦。仅指定文字时省略 string。left 为 1–4 或 "T"，right 为 p/i/m/a/c，指号或文字用 null 清除，let_ring 用 true/false。text 替换该拍原有文字。默认模式仅做指定编辑。

```json
[{"bar":1,"beat":1,"string":2,"left":1,"right":"i","let_ring":true},{"bar":1,"beat":2,"text":"松食指"}]
```

## 每页都要留下可复查的记录

对 `scripts/score.py extract` 创建的识别任务，保留同目录的 `raw.tab.json` 和 `review.tab.json`。手工编写的独立草稿与已有 GP 不要求补造原始页。

### 边界、修订与原图预期

以下为独立的简短示例，按实际输入替换。所有小节号、行号和拍位从 1 开始。拍位包含休止符，按事件顺序计数。

```json
{"review":{"pages":{"1":{"row_counts":[2,1]}}}}
```

`row_counts` 表示当前页从上至下每行实际小节数。计数不符、行号缺失或倒序会拦截检查。初识 `layout` 中的 `staff`、`spans` 和 `upper_staff` 为识别图的归一化位置，`context` 给出可回看的相邻行范围。`timing` 按节列出需要估算时值的拍位。保留原始坐标和初识号，使用当前页行与差异中的 source/bar 追踪修订后编号。

```json
{"update_beats":[{"bar":1,"beats":[{"d":"2.","n":[[2,1]]}]}]}
```

仅改拍列时保留原拍号、段落、反复和来源位置。整节替换使用 `update_bars` 或 `replace_bars`。先运行 `patch 草稿 补丁文件 --preview` 查看 `would_remove` 和差异。受管任务清除结构或拆并后须核实位置、显式提交顶层 `"remap_reviewed":true`。已有原图预期时，拆并要同时提交重排后的 `expect`。不确定时先保留原稿。

```json
{"expect":{"source":"首行两节反复一次，下一行直接结束","playback":[1,2,1,2,3],"lyric_lines":0,"effects":[{"bar":1,"beat":1,"kind":"arpeggio"}],"approximations":[{"bar":3,"note":"前倚音暂用占拍音表示"}]}}
```

`expect` 按整个对象替换，各项按需填写。先从原图记录每次实际经过的小节和依据，未知就省略 playback。检查发现路线不符会显示来源小节、经过次数、预期和实际落点并停止发布。双记号目标可用 `SegnoSegno`，跳转可用 `DSS` 或 `DaSegnoSegno`。每个书面跳转点模拟一次，复杂多重回返、同名目标或不同播放器行为须另行验证。只保存文字时必须说明未实现跳转。

`let_ring` 为可选布尔值，表示全轨所有音符都应延音或全部不延音。局部例外请改用 `effects`，支持第一轨的 `let_ring`、`tie`（终点）、`arpeggio`、`brush`、`hopo`（起点）、`grace`。此处为读回预期，不能代替谱面上的实际技巧写法。未能精确编码的项目单列到 `approximations`。歌词行数按第一轨非空行号比对，逐字对应仍需对图。

### 逐项核对

1. 用 `slice "review.tab.json" --page 1` 读取当前页，先对整页原图，再看相关行图。对照 `review_page.evidence` 中的反复线、结尾号、括号音、延音、琶音等候选标记。小节号以初识时为准。对谱行边界和跨页延音，同时查看前后谱行。识别出的反复次数、第一结尾范围和同音延续仍需按原图核实。
2. 用 `patch` 提交修订。只改小节属性时 `update_bars` 可以省略 `beats`，提供 `beats` 时按整小节替换。不要将不同页一次重写。全局参数和公共和弦尽量先核实，局部指法变体只在拍上覆盖。
3. 修订后重新 `slice --page`。逐项对照 `review_page.changes` 的改前、改后值，特别留意原本正确的音符、时值、左手技巧、休止符及歌词。增删小节时 `source` 与 `bar` 指原编号和当前编号。`variants` 标出近似乐句，`compare` 是可对照的小节。保留原谱有意的变奏，不能自动照抄其他小节。
4. 对图核完后，**单独**用 `patch "review.tab.json" -` 传下方类型的确认。使用本页最新 `receipt` 和实际 `risks` 列表，无风险写 `[]`。在 `note` 中写出查过的谱行、判断依据和仍有疑问之处。不可脚本批量代签。不能看清时说明缺少的证据，保留草稿。

```json
{"confirm":{"page":1,"receipt":"替换为当前页复核码","accept":["MARKS","NOTES"],"note":"第2行对照前行末音，确认跨行延音；第3行核实低音弦位置"}}
```

有具体疑点时，在上述 `confirm` 内追加 `"decisions":{"当前疑点ID":"实际核对依据和处理结果"}`。逐一覆盖最新 `findings` 的 id，不能添加不存在的 id。修改后先重新读页。摘要默认每次 6 项，用 `--offset` 和 `--limit` 继续读取。VARIANT 展示本节与对照节的时值、扫弦、休止和弦品，PLUCK_X 给出所在弦及可解析的品位，SHAPE/DIAGRAM 对比指法图，BOUNDARY/VOLTA 需核实谱行或结尾。只有统计次数变化且对照证据不变时无需重签。

5. 每页重复此过程，包括无需修改的页。对非谱页先标记 `non_music` 再确认。后续改动会使相关页复核码失效。用 `report "review.tab.json"` 查看 `pending` 和 `issues`，重新核实对应页。确认不能豁免同弦冲突、拍数不符、缺页等硬错误。`check` 和 `export` 都会检查确认记录。
6. 验收结果写入工作目录 `acceptance.json`。导出 GP 后以 `gp` 中的实际音符、`used_chords`、`structure`、`playback`、`ties`、`arpeggios` 和 `lyric_bars` 为准。歌词键 `1.2` 表示第 1 轨第 2 行，统计拍内非空歌词所在的小节。确认记录仅证明已提交复核说明，程序无法验证提交者是否真正看过图片。没有试听就明确写未试听。

风险码包括 `NOTES` 音符或技巧、`RHYTHM` 时值或休止、`CHORD` 和弦、`LYRICS` 歌词、`FORM` 曲式、`BAR_COUNT` 增删、`METADATA` 全局参数、`VARIANT` 近似乐句差异、`MARKS` 检出的谱面符号、`LOW_CONFIDENCE` 原稿低置信小节、`NON_MUSIC` 非谱页。
