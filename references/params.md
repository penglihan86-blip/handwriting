# 参数：完整表、13 键格式、合并顺序

> 本文是 SKILL.md 的专题分册。SKILL.md §2 只列常用 8 个参数，全表在这里。

## 一、完整参数表

| 参数 | 含义 | 默认 |
|---|---|---|
| `--input` | `.docx/.pdf/.md/.txt`，`-` 表示 stdin | — |
| `--text` | 直接给一段文字（优先于 `--input`） | — |
| `--paper` | 纸张 json 或 png；**可重复给多张，按页循环** | `papers/a4_lined.json` |
| `--font` | 字体路径；用命名预设时可省略 | 预设指定的随包字体 |
| `--fallback-font` | 缺字回退字体（可重复，按顺序取第一个能画的） | — |
| `--font-size` | 字号 px（进 `ImageFont.truetype(size=…)`） | 纸张/预设 |
| `--line-spacing` | 行距 px | 同上 |
| `--margins "l,t,r,b"` | 四边距 px | 同上 |
| `--word-spacing` | 字间距 px（可为负） | 同上 |
| `--sigma "line,font_size,word,x,y,theta"` | 六项高斯抖动 σ；**theta 单位是弧度** | 同上 |
| `--param-json` | 13 键参数 json（原「手写模拟器」同款，见 §三） | — |
| `--preset` | 预设 JSON 路径或命名预设名（见 [`effects.md`](effects.md)） | `presets/default.json` |
| `--seed` | 随机种子，固定后逐字节可复现 | 随机 |
| `--out` | PNG 输出目录 | `out` |
| `--pdf` | 同时合成 PDF 的路径 | — |
| `--dpi` | PDF 的分辨率字段（A4 2480×3508 对应 300） | 300 |
| `--jobs` | 并行渲染页的进程数 | 1 |
| `--layout` | `flow` 按字宽流动 / `grid` 一格一字 / `auto`=flow | `auto` |
| `--end-chars` | 行尾禁则字符（避免标点落到行首） | `，。？、,.?；;` |
| `--fill` | 字色 `"0,0,0"` 或 `black` | 按纸张色彩模式取黑 |
| `--strip-marks` | 去掉行首 markdown 记号（`#` `-` `1.` `>`） | 关 |
| `--max-chars` | 只渲染前 N 字（出 1 页预览用） | — |
| `--allow-paper-mismatch` | 忽略「参数文件绑定纸张尺寸 ≠ 当前纸张」的报错 | 关 |
| `--check-only` | 只跑预检不渲染（`exit 0` 通过 / `exit 2` 违反约束） | — |

## 二、几条容易踩的语义

- **`--font-size` 不是 handright 的 Template 字段**，它只进 `ImageFont.truetype()`；其余同名参数才对应 Template 字段。
- **`--sigma` 里的 theta 是弧度不是角度**：`0.05 rad ≈ 2.86°`。给 5 会转得字都躺下。
- **`--layout grid` 会把 ASCII 拉成满格**（一个字母占一格宽）；混排英文用 `flow`。
- **`--strip-marks` 会把 `1.` 当 list 记号去掉** —— 如果你的正文本身就有「1. 2. 3.」编号，**别开这个开关**（用中文顿号「1、」不受影响）。
- **`--max-chars` 是字符数不是字数**，一个汉字算 1、一个标点也算 1。

## 三、13 键参数格式（与原「手写模拟器」互通）

```json
{"font_size":56,"line_spacing":84,"left_margin":280,"top_margin":280,
 "right_margin":224,"bottom_margin":224,"word_spacing":2,
 "line_spacing_sigma":2.0,"font_size_sigma":1.0,"word_spacing_sigma":1.0,
 "perturb_x_sigma":1.5,"perturb_y_sigma":1.5,"perturb_theta_sigma":0.05}
```

| 键 | 单位 | 含义 |
|---|---|---|
| `font_size` | px | 字号（单独进 `truetype`） |
| `line_spacing` | px | 行距 |
| `left/right/top/bottom_margin` | px | 四边距 |
| `word_spacing` | px | 字间距，可为负 |
| `line_spacing_sigma` | px | 行位置高斯 σ |
| `font_size_sigma` | px | 逐字字号抖动 σ |
| `word_spacing_sigma` | px | 字距抖动 σ |
| `perturb_x_sigma` / `perturb_y_sigma` | px | 逐字位置抖动 σ |
| `perturb_theta_sigma` | **弧度** | 逐字旋转 σ |

原软件的 `背景N.json` 可以直接 `--param-json` 导入，缺项由 `--preset` 与纸张补。

## 四、合并顺序（谁覆盖谁）

```
预设（preset）→ 纸张几何（paper json）→ 参数 JSON（--param-json）→ 命令行（CLI）
```

后面的覆盖前面的。`stderr` 会逐项打印每个值的来源：

```
[param] font_size=56 line_spacing=84 left_margin=280 ...
[param] 来源：font_size:preset line_spacing:paper top_margin:paper ...
```

排查「我明明设了 X 为什么没生效」时先看这一行。

## 五、四条硬约束速查

违反任一条 → `LayoutError`，`render.py` 预检会先拦（`exit 2`）：

| 约束 |
|---|
| `font_size ≤ line_spacing` |
| `页高 ≥ top_margin + line_spacing + bottom_margin` |
| `页宽 > left_margin + font_size + right_margin` |
| `word_spacing > -(font_size // 2)` |

细节与推导见 [`paper.md`](paper.md) §三。

## 六、常用组合

```bash
# 通用手写稿
--paper papers/a4_lined.json --font fonts/JasonHandwriting8.ttf --fallback-font fonts/LXGWWenKai-Regular.ttf --seed 42

# 方格纸练字（字 48 + 字距 8 = 一格）
--paper papers/a4_grid.json --font-size 48 --word-spacing 8

# 先出 1 页预览
--max-chars 200 --out out/preview

# 长文并行
--jobs 4 --pdf out/稿.pdf

# 只验参数不渲染
--check-only
```