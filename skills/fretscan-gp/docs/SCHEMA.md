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
