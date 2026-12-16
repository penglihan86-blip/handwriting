---
name: handwriting
description: 把 docx / pdf / md / txt 或任意文本渲染成手写风格的 PNG 与 PDF。当用户要求"转手写""生成手写版/手写稿""练字模板""笔记纸"，或上传文档要求手写版本，或希望把刚生成的回答、论文、计划书直接转成手写稿一次性交付（不让用户自己另存再导入软件）时，使用本 skill。
license: MIT
---

# Handwriting Skill — 文档转手写稿

把「文字 + 纸张样式 + 字体」渲染成手写观感的图片，多页可直接合成 PDF。
默认走 [handright](https://pypi.org/project/handright/)；命名预设可叠加分层排版、纸面物理效果和拍摄滤镜，仍从同一入口交付 PNG/PDF。

**细节都在 `references/`，本文件只做索引。** 按需加载，不要一次读完。

---

## 1. 什么时候用它

**用**：
- 「转手写」「生成手写版 / 手写稿 / 手抄稿」「练字模板」「笔记纸」「横线纸/方格纸排版」
- 上传 `.docx` / `.pdf` / `.md` / `.txt` 且要求手写效果
- 希望你**刚生成的内容**（论文、计划书、解答、答卷草稿）顺手出一份手写版，一次性交付
- 给了纸张照片或样式，要求文字贴合那个版式

**不用**：
- 需要保留公式、图表、图片的精确二维位置 —— 手写渲染只处理**文本流**（简单上下标可用 `--script-notation`）
- 扫描件 OCR —— 本 skill 只做「已有文字 → 手写图」

---

## 2. 调用流程

```bash
SKILL_DIR="/path/to/handwriting"          # 或写绝对路径
PY="$SKILL_DIR/.venv/Scripts/python.exe"  # Linux/macOS: .venv/bin/python

# 1) 抽文本
"$PY" "$SKILL_DIR/scripts/extract.py" 客户.docx -o in.txt

# 2) 渲染 PNG 和 PDF
"$PY" "$SKILL_DIR/scripts/render.py" --input in.txt \
  --paper "$SKILL_DIR/papers/a4_lined.json" \
  --font  "$SKILL_DIR/fonts/JasonHandwriting8.ttf" \
  --fallback-font "$SKILL_DIR/fonts/LXGWWenKai-Regular.ttf" \
  --seed 42 --out out/hw --pdf out/hw/手写稿.pdf
```

**AI 生成内容直接转手写**（不经用户导出）：`--text "…"`，或 `--input -` 从 stdin 读。

- 已有纸张、字体和风格偏好时直接使用。需要对比或校准时，可加 `--max-chars 200` 预览。
- 环境待确认时运行 `scripts/doctor.py`。实拍用 `--mode photo`，同时验证普通手写与实拍用 `--mode all`。
- 长文可用 `--jobs` 加速。交付文件时可附页数、种子和所用字体，方便复现。

---

## 3. 常用参数（全表见 [`references/params.md`](references/params.md)）

| 参数 | 说明 |
|---|---|
| `--input` / `--text` | 文件路径 / 直接给文字；`-` 表示 stdin |
| `--paper` | 纸张 json 或 png，**可重复给多张，按页循环** |
| `--font` | 主字体；用命名预设可省略 |
| `--fallback-font` | **缺字回退字体，几乎必需** —— 手写字体普遍把 `∂ ² ³ ⁰ ·` 做成空白字形，不配就凭空消失 |
| `--seed` | 固定后**逐字节可复现**（比对 PNG，PDF 哈希会变） |
| `--layout` | `flow` 按字宽流动（默认）/ `grid` 一格一字 |
| `--max-chars` | 只渲前 N 字，用于出预览页 |
| `--jobs` | 并行渲染页的进程数 |
| `--preset` | 命名预设（`normal_homework` / `rush_ddl` / `careful_student`），见 [`references/effects.md`](references/effects.md) |
| `--check-only` | 只跑预检不渲染（`exit 2` = 违反四条约束） |

**实拍答题纸的照片**别只套一份 paper json：每条横线要单独定位，见 [`references/answer-sheet-photo.md`](references/answer-sheet-photo.md)。默认**字底浮在横线上方 8 px，不压线**；行首贴该条线的左端，写不下就换行，不要写出线尾。

**四条硬约束**（违反即 `LayoutError`，`render.py` 预检会先拦）：
`font_size ≤ line_spacing` · `页高 ≥ top+line_spacing+bottom` · `页宽 > left+font_size+right` · `word_spacing > -(font_size//2)`

**默认组合**（公式稿也能用）：

```bash
--font fonts/JasonHandwriting8.ttf --fallback-font fonts/LXGWWenKai-Regular.ttf
```

---

## 4. 专题分册（按需加载）

| 文件 | 什么时候读它 |
|---|---|
| [`references/writing-text.md`](references/writing-text.md) | 抽文本、`--strip-marks` 的坑、扫描件、分页估算、交付流程 |
| [`references/writing-math.md`](references/writing-math.md) | **公式与符号**：缺字回退原理、上下标记号、符号能力对照 |
| [`references/fonts.md`](references/fonts.md) | 选字体、缺字判据、自备字体、再分发义务 |
| [`references/paper.md`](references/paper.md) | 纸张字段、四条约束推导、**从实拍照片推参数**（含实测案例） |
| [`references/answer-sheet-photo.md`](references/answer-sheet-photo.md) | **实拍答题纸/作业纸照片**：逐行拟合横线、行首贴线左端、写不下换行、不压线、表头字段与空白页规则（含踩坑表） |
| [`references/params.md`](references/params.md) | 完整参数表、13 键格式、合并顺序、`[param] 来源` 怎么读 |
| [`references/effects.md`](references/effects.md) | 命名预设、实拍滤镜、透字/书脊、疲劳与划改、`HANDWRITING_TOOL` |
| [`references/troubleshooting.md`](references/troubleshooting.md) | 报错对照表、Pillow 版本坑、性能参考、复现与回滚 |
| [`fonts/OPTIONAL-FONTS.md`](fonts/OPTIONAL-FONTS.md) | 4 款自备字体的来源链接、实测样张、观感对比 |
| [`DEPLOY.md`](DEPLOY.md) | 装到别的机器 / 别的 agent、GitHub 上传注意 |

**安装到 Agent**用 `python install.py`，需要拍摄或扫描预设时加 `--effects`。安装路径和离线部署见 [DEPLOY.md](DEPLOY.md)。

---

## 5. 用途边界

本 skill 的定位是**笔记整理、练字模板、排版样张、展示素材、个人留档**。

遇到明确要求本人手写的场合，按该场合的提交规范使用。

同理：字体与纸张的商用授权、客户素材的版权，由使用者在对外交付前自行确认（`fonts/fonts.manifest.json` 已把每款字体的授权状态写清）。

---

## 6. 目录

```
handwriting-skill/
├─ SKILL.md                  本文件（agent 加载入口，只做索引）
├─ install.py                装到 .claude / .agents / .dsh
├─ README.md / DEPLOY.md / THIRD_PARTY_NOTICES.md / LICENSE
├─ references/               6 份专题分册（见 §4）
├─ scripts/
│   ├─ render.py             文本 → PNG / PDF（四约束预检 + Pillow shim + 缺字回退）
│   ├─ extract.py            docx / pdf / md / txt → 纯文本
│   ├─ make_papers.py        程序化生成三张 A4 纸 + json
│   ├─ fetch_fonts.py        按 manifest 校验字体
│   ├─ doctor.py             一条命令体检（环境 / 字体缺字 / 纸张 / 最小渲染）
│   ├─ handwriting_tool.py   Agent tool JSON Schema
│   ├─ handwriting_layout.py 增量排版、上下标、划改、错字模拟
│   ├─ render_profiles.py    命名预设与外观选项
│   ├─ page_effects.py       纸面物理效果
│   └─ photo_capture.py      实拍滤镜（需 numpy + opencv）
├─ papers/                   a4_lined / a4_grid / a4_blank（2480×3508）
├─ presets/                  default.json（13 键）+ profiles.json（4 套命名预设）
├─ fonts/                    5 款可再分发字体 + manifest + licenses/ + samples/ + local/
├─ evals/                    效果评测：run_evals.py（6 任务）+ font_matrix.py（9 款字体评分）
└─ tests/                    功能验收 verify_all.py（21 项）+ check_links.py（文档链接）
```

`references/` 与 `tests/`、`evals/` 都可删 —— 前者只影响可读性，后者只影响自检，`scripts/` 与 `fonts/` `papers/` 删了才会跑不起来。
