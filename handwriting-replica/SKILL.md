---
name: handwriting-replica
description: 当用户要求学习、更新、校验或模仿“peng / 彭”的个人手写字迹，或要把中文文本写成自然手写稿并导出 PNG、透明墨迹 PNG 或分页 PDF 时使用。v2 已禁止所有可见印刷字体回退，使用九张真实图片的字库、个人笔画模型、OCR 校验与用户反馈增量更新。
---

# handwriting-replica：个人手写字迹复现（v2，无印刷字体回退）

把九张真实手写图片建成可追溯的 **peng** 笔迹档案，并生成带少量行书连笔、自然换行和分页的硬笔手写稿。安装位置：
`C:\Users\lenovo\.dsh\skills\handwriting-replica`。旧版（v1）完整保存在主目录 `archive/v1-printed-fallback/`，用于对照，绝不用于生成。

## 必须遵守的边界

1. `profiles/peng/raw/` 九张原图只读保存，不允许写、改名或混入生成结果。真实字形在 `characters/` / `characters_clean/`，生成图只在 `out/`、`tests/outputs_v2/` 等输出目录。
2. **v2 禁止将印刷字体栅格化用于任何可见字（中文、数字、拉丁、标点、PDF均同）**。缺字只能用 `scripts/stroke_model.py` 的个人风格条件笔画模型/个人字库补齐；P3 是合成字，不能称本人亲笔。禁止用系统字体、simkai、STXINGKA 等字体轮廓冒充手写。
3. 用户指定的旧成品对照 `codex-clipboard-c34e0128-c20e-4ca4-803e-4128e8ca70fc.png` 已在 config 的 `excluded_user_assets` 记录，其哈希不在 raw/，不得入库或再参与训练。
4. `manifest.json` 的逐字符（含标点）校验是排版完整性依据；`ocr_report.json` 是独立 OCR 可读性，不等于生成真值。不能静默漏字或伪报印刷回退=0；有未解决字必须报频次清单并返回非0。
5. 结果仅作风格复现草稿，不用于冒充签名、考试答卷、法律文件等误导场景。

## 先看环境

```powershell
cd C:\Users\lenovo\.dsh\skills\handwriting-replica
.\run.cmd doctor
```

`run.cmd` 使用本目录 `.venv`（CPython 3.12.16）；直接 `python scripts\hwr.py ...` 也会自动 re-exec。`doctor` 的 `ok` 应为 `true`。缺环境时见 `references/environment.md`。

## 常用操作

### 生成手写稿

```powershell
.\run.cmd generate --text-file tests\inputs\test-01-short.txt `
  --out out\my-note --cursive 0.25 --paper plain --page-mode auto
.\run.cmd generate --text-file my-long.txt --out out\my-long `
  --cursive 0.25 --paper ruled --page-mode fixed --page-height 2300
```

- `--text` 或 `--text-file`；`\\` 和换行作为段落分隔，不写入结果。
- `--cursive` 0–1；0.2–0.35 少量连笔；`--paper plain|ruled`；`--page-mode auto|fixed`；`--seed` 可复现；`--no-ocr` 只省校验不改变渲染。
- 默认生成后运行 OCR 校验。每个目录产出 `page-NNN.png`、`page-NNN-ink.png`（透明墨迹）、`handwriting.pdf`、`manifest.json`、`ocr_report.json`、`preview.png`。单页另有 `output.png`。

### OCR 校验 / 反馈增量 / 重建

```powershell
.\run.cmd ocr-check tests\outputs_v2\test-02-daily
.\run.cmd feedback --issue "连笔偏少" --correction "略增行书感" `
  --param cursive_delta --delta 0.05 --source actual_user
.\run.cmd generate --text "下一次生效" --out out\after-feedback --page-mode auto
.\run.cmd bootstrap --force   # 九图提取→校注→分割→逐字自检/清洗→测量→SQLite，约2-3分钟
.\run.cmd build               # 重建 SQLite（含 math_glyphs / prose_glyphs 视图）
.\run.cmd evaluate            # v2 逐字审计→reports\v2\final_report.json + 交付报告_v2.md
```

反馈参数：`cursive_delta`, `stroke_gain`, `char_scale_delta`, `spacing_delta`, `line_pitch_delta`, `rotation_delta`, `variation_delta`，有界、只改样式不改真实原图。

## v2 档案与算法

1. **九图只读提取** `scripts/preprocess.py`：每图 Otsu(max RGB)+红/灰线抑制+小连通域过滤。v2 增加跨字长横线多项式拟合：擦弱墨线带、用深墨核膨胀保护笔迹交点与底横；ROI避开校徽/表头/No./Date/页脚/孔洞，旧成品对照排除。
2. **OCR与分割** `scripts/segment.py`：PP-OCRv5-Server 行框；126 行原五图人工校对 + 41 行新笔记局部校对（只取可信词/公式/数字/拉丁）。四边透视拉直→按实测字高裁带→列投影 Viterbi 切字。样本06–09 标记 `domain=math`，与 humanities 分库（SQLite 视图 `math_glyphs` / `prose_glyphs`），带 `formula_line` 与 `script_role`（`_`下标、`^`上标）字段。
3. **逐字自检/去杂** `extract_features.py` + `refine_glyphs.py`：候选单独 recognizer-only OCR 精确匹配；`characters_clean/` 仅在去除小于最大连通域35%的游离成分后仍识别为同字且置信不降时采用。v2 更严格安全池：高度P10–P90附近、宽/高/墨密度/笔画宽/质心 inlier，剔除 `的` 的旧坏切片 source-02-L00-C020 之类。`metadata.json` 写 source_fingerprints；生成加载时发现9图SHA/ROI变化会抛 stale cache 错误。
4. **当前规模**：九图 3718 候选/695 字符；1487 个自检通过/484 字符；590 个清洗采用；最终安全池 **1165 个真字形、436 个不同字符**（含新笔记数字/拉丁/物理词）。其中数学域约 405 个候选图（151 accepted）；上下标只少量被安全门保留，仍需补写，详见 v2 报告。
5. **生成** `generate.py` + `stroke_model.py` + `layout.py`：
   - P1 同训练行连续真实词组（2–6字）优先；P2 真实单字多版本；
   - **P3 = `personal_v2_conditional_stroke_model`**：以公开笔画中心线为结构先验（Make Me a Hanzi medians，GZIP 在 `assets/stroke_structure/`；不是字体栅格），用本档案实测笔宽4.4px、起中收压力曲线、相对字高/宽、倾角/微扰绘制个人笔迹。缺少的拉丁/数字/标点用内置矢量笔路经同一支钢笔模型绘制。**font 字段恒为空，无印刷字体回退。**
   - 真实字轮换按相邻字的笔宽、墨色、字高、基线中心联合打分，抑制同模板重复；保留 `cell_center_offset_ratio` 相对基线偏移；字高57px、行距73px、字宽47px、缩进2.42字、少量跨字连笔。
6. **输出与验收** `export.py`/`ocr_verify.py`/`evaluate_v2.py`：PDF为多页嵌图；OCR先用整页，不理想时按manifest墨迹紧框+多尺度重试；`evaluate_v2.py` 生成旧/新1711行逐字来源CSV、前后对照、来源着色图、覆盖图与验收摘要。

## 本期实测（v2）

- 九图 SHA-256 复核一致；旧成品对照未入库。
- 长文最终：**3页**（1646×2300），27/27/14 行，1711 含标点字符；漏字0、意外重复0；**真实978、个人笔画合成733、印刷回退0、未解决0**。内容真实覆盖61.59%，补字38.41%。OCR内容准确率99.56%（CER0.44%，整页0.63%；少量形近/漏识别详见报告）。
- 测试二：真实34/50内容字（68.00%），补字16（32.00%），印刷回退0、未解决0，OCR准确率100%。测试一：5/5真实，印刷0，OCR100%（紧框尺度）。
- 详细数据：[交付报告_v2.md](reports/v2/交付报告_v2.md)、[final_report.json](reports/v2/final_report.json)、[before_after_focus.png](reports/v2/before_after_focus.png)、[new_glyph_trace.csv](reports/v2/new_glyph_trace.csv)。
- 旧版保留：`archive/v1-printed-fallback/`（旧长文 `out/人民和历史为什么选择了马克思主义`；739/1711 是 STXINGKA 印刷回退，是用户所见“混有印刷字”的已确认成因）。

## 已知限制

- P3 合成不是本人真实字形，也不是神经生成模型；它使用公开的笔画结构先验 + 实测个人笔触参数。风格比旧印刷字体更接近硬笔手写，但不应标成真实笔迹或冒充亲笔。
- 新四图只做了局部校注（公式/数字/拉丁/物理词），不是全量转写；上下标提取有限（安全池中 super=1、sub=0），后续需继续校注；公式语义不是本任务目标，原文未被改写。
- 残线保护是拟合带+暗核；`rule_fragment_suspect_heuristic` 只是疑似启发式，不能替代人工检查。
- OCR非满分；PDF是无文字层图像页。完整说明见 `reports/v2/交付报告_v2.md`。
