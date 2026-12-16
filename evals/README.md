# evals —— 效果评测

`tests/` 和 `evals/` 分工不同，别混：

| | `tests/verify_all.py` | `evals/run_evals.py` |
|---|---|---|
| 回答的问题 | **能不能跑**（功能） | **跑出来好不好**（效果） |
| 断言方式 | exit code / 文件存在 / 参数校验 | 像素测量 / 字符覆盖率 / 哈希比对 |
| 数量 | 21 项 | 6 个任务 × 4 类指标 |
| 失败含义 | 代码坏了 | 效果退化了 |

## 一、四个指标怎么算

### 1. 落线偏差（`line_deviation`）

手写稿的观感命门：**字有没有正好坐在横线上**。

```
对纸上每条线 y0 = top_margin + line_spacing × (k+1)：
  在本行字占的纵向区间 [y0-font_size-10, y0+(line_spacing-font_size)/2] 内
  找最下面一行有墨迹的 y（中性深色 = 字，排除红色横线与背景）
  偏差 = |该 y − y0|
报告：所有行的平均偏差 μ 与最大偏差 max
```

判定：`μ ≤ 15 px` 且 `max ≤ 40 px`（A4@300dpi 下 15 px ≈ 1.3 mm）。实测典型值 **μ 3–6 px**。

**窗口上限必须卡在下一行字的起点之前**（`y0 + (ls−fs)/2`）。第一版用了 `y0 + 0.35×ls`，长文时抓到下一行的字顶，把偏差算成 28 px —— 假失败。这是 evals 抓出来的第一个真问题。

### 2. 缺字率（`missing_rate`）

文本里**主字体和回退字体都画不出来**的字符占比。

判据与 `render.py` / `doctor.py` 同源（两种缺字都排除）：

```python
bm = 渲染(ch)
if bm == 渲染("\ue000"):  return False      # 与 .notdef 一致 → 豆腐块
return any(v < 200 for v in bm)             # 有墨迹才算能画
```

判定：`= 0`。只要配了 `--fallback-font 霞鹜`，含 `∂ ² ³ ⁰ · ω Σ √ ∫` 的稿子也应当 0%。

### 3. 复现一致（`determinism`）

同 `--seed` 跑两次，比对 `page_001.png` 的 SHA256。

判定：完全一致。不一致说明引入了未受 seed 控制的随机源（如 `time`、`os.urandom`、未排序的 set 迭代）。

**比 PNG 不比 PDF** —— PDF 带 Pillow 写入的时间戳，哈希必然不同。

### 4. 页数估算误差（`page_estimate_error`）

```
每行字数 cpl = (页宽 − 左右边距) ÷ font_size
每页行数 lpp = (页高 − 上下边距 − font_size) ÷ line_spacing + 1
行数 = Σ 各段落 ceil(段长 ÷ cpl)，空行计 1 行
估算页数 = ceil(行数 ÷ lpp)
误差 = |估算 − 实际|
```

判定：`≤ 1 页`。这个指标用来校准「给用户报页数」的准确度 —— 行尾禁则、抖动会让实际排得更松，系统性偏乐观 10–20%。

## 二、任务集（`tasks.json`）

| id | 测什么 | 指标 |
|---|---|---|
| `text__basic` | 短中文 1 页，最基础的可用性 | 落线 / 缺字 / 页数 |
| `text__long_paging` | 重复长文，必须生成至少两页 | 页数 / 落线 / 缺字 / 页估误差 |
| `math__fallback_symbols` | 密集公式符号，回退是否生效 | 缺字 / 回退日志 |
| `paper__grid` | 方格纸 + `--layout grid` + 字 48/字距 8 | 页数 |
| `determinism__same_seed` | 同 seed 两次 | 复现一致性 |
| `preset__effect_layer` | `normal_homework` 预设 | 页数和实际拍摄模式（无 NumPy/OpenCV 时 SKIP） |

## 三、跑法

```bash
python evals/run_evals.py                 # 全跑
python evals/run_evals.py --only math     # 只跑 id 含 math 的
python evals/run_evals.py --json          # 机器可读（CI 用）
python evals/run_evals.py --keep          # 保留产物，便于看图定位
```

输出：

```
== evals ==
  PASS text__basic          1 页 · 落线 μ5.5 / max8 px · 缺字 0% · 475 ms
  PASS text__long_paging    2 页 · 落线 μ3.3 / max8 px · 缺字 0% · 页估 2±0
  PASS math__fallback_symbols  1 页 · 缺字 0% · 535 ms
  PASS paper__grid          1 页 · 486 ms
  PASS determinism__same_seed  1 页 · 复现 一致 · 431 ms
  PASS preset__effect_layer  1 页 · 拍摄 dorm_photo
== 汇总 ==
  PASS 6 / FAIL 0 / SKIP 0
```

`exit 0` = 全通过（SKIP 不算失败）；`exit 1` = 有 FAIL 或无匹配任务。

## 四、当前基线（2026-11-11 实测）

| 指标 | 实测 | 阈值 |
|---|---|---|
| 落线偏差 μ | 3.3 – 5.5 px | ≤ 15 |
| 落线偏差 max | 8 px | ≤ 40 |
| 缺字率 | 0%（含公式任务） | = 0 |
| 复现一致 | 100% | 100% |
| 页数估算误差 | 0 页 | ≤ 1 |

改完代码或换字体后重跑这张表，任一列变差就是退化。

## 五、加一个新任务

在 `tasks.json` 的 `tasks` 数组里加一条：

```json
{
  "id": "my__case",
  "title": "说明这个任务测什么",
  "text": "正文…",
  "paper": "papers/a4_lined.json",
  "font": "fonts/JasonHandwriting8.ttf",
  "fallback": "fonts/LXGWWenKai-Regular.ttf",
  "seed": 99,
  "metrics": ["render_ok", "line_deviation", "missing_rate", "pages"],
  "expect_pages": 1
}
```

可用字段：`preset` / `layout` / `font_size` / `word_spacing` / `text_repetitions` / `requires`（缺依赖时 SKIP）/ `expect_pages` / `min_pages` / `expect_capture_style`。

`metrics` 可选：`render_ok` `line_deviation` `missing_rate` `fallback_fired` `pages` `page_estimate_error` `determinism` `capture_style`。

阈值集中在 `run_evals.py` 顶部的 `THRESHOLDS`，改一处即全局生效。

## 六、这套东西怎么来的

参考 [inko-skill](https://github.com/pretend1111/inko-skill) 的 `evals/` 组织方式（任务输入 + 评分脚本分离），但指标是按本项目实际踩过的坑定的：

- **落线偏差** ← 塔里木信笺纸第一次检测阈值取太严，标题掉到第 5 条线
- **缺字率** ← `∂ ² ³ ⁰ ·` 在李国夫/清松上是空白字形，渲染出来是「凭空消失」而非方框
- **复现一致** ← 同 seed PNG 逐字节相同，PDF 不同（Pillow 时间戳）
- **页数估算** ← 给用户报「大概 3 页」结果出了 4 页

没有这些坑，这些指标也不会存在。

---

## 七、字体横向评分（`font_matrix.py`）

这个脚本用同一份中英混排基准稿对比字体的覆盖率和落线。字形观感可结合样张判断。

| 指标 | 含义 |
|---|---|
| 符号（裸 / 配回退） | 48 个探针字符里，字体单独能画多少、配上霞鹜后能画多少 |
| 回退触发 | 日志里「走回退字体」出现几次（0 = 字体自给自足） |
| 缺字率 | 主 + 回退都画不出的占比（目标是 0） |
| 落线 μ/max | 字底边与纸张红线的偏差（越小越"坐得住"） |

```bash
python evals/font_matrix.py                     # 只跑随包 5 款
python evals/font_matrix.py --include-local     # 同时扫描 fonts/local/
python evals/font_matrix.py --font path/to/font.ttf # 追加任意本机字体
python evals/font_matrix.py --save              # 样张存 evals/out/
python evals/font_matrix.py --json > matrix.json
```

### 实测结果（a4_lined · seed=77 · 2026-11-11）

| 字体 | 裸符号 | 配回退 | 回退 | 缺字 | 落线 μ/max | 耗时 | 随包 |
|---|---|---|---|---|---|---|---|
| **Yozai** | 48/48 | 48/48 | 0 | 0% | **2.11 / 5** | 883 ms | ✅ |
| 霞鹜文楷 | 48/48 | 48/48 | 0 | 0% | 2.44 / 4 | 964 ms | ✅ |
| 义启手写体 | 44/48 | 48/48 | 1 | 0% | 2.44 / 4 | 675 ms | 自备 |
| 李国夫手写体 | 43/48 | 48/48 | 1 | 0% | 2.44 / 4 | 648 ms | 自备 |
| 青叶手写体 | 22/48 | 48/48 | 1 | 0% | 3.11 / 5 | 635 ms | 自备 |
| 清松手写体 9 | 23/48 | 48/48 | 1 | 0% | 3.67 / 7 | 701 ms | ✅ |
| 清松手写体 8 | 23/48 | 48/48 | 1 | 0% | 5.78 / 10 | 675 ms | ✅ |
| 云烟体 | 34/48 | 48/48 | 1 | 0% | 6.89 / 11 | 647 ms | 自备 |
| 寒蝉手拙体 | 29/48 | 48/48 | 1 | 0% | 8.11 / 13 | 656 ms | ✅ |

**读法**：

- **配回退后 9 款全部零缺字** —— 所以字体选择可以纯按观感，不用为符号妥协
- **落线偏差差 4 倍**（Yozai 2.1 px vs 寒蝉 8.1 px）：字重与基线不同的直接后果。寒蝉笔画细，视觉上没那么"压住线"
- **裸符号覆盖**只影响「不配回退时」的表现；李国夫/义启的 43-44 是这批里最高的（只缺 `∂ ² ³ ⁰ ·` 这 5 个）
- **耗时差异主要来自字库大小**（霞鹜 25.9 MB 最慢，青叶 3 MB 最快），与观感无关

**结论**：要「坐得最正」选 Yozai 或霞鹜；要「最像学生手写」选清松 8 或李国夫（配回退）；寒蝉适合「刻意潦草」的观感。
