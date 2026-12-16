# 文本：从文档到可排版纯文本

> 本文是 SKILL.md 的专题分册。

## 一、三种喂文本的方式

```bash
# 1) 文件（docx / pdf / md / txt）
python scripts/extract.py 客户.docx -o in.txt

# 2) 直接给文字
python scripts/render.py --text "床前明月光，疑是地上霜。" ...

# 3) stdin（AI 刚生成的内容直接推进去，不经用户导出）
echo "……正文……" | python scripts/render.py --input - ...
```

`--text` 优先于 `--input`。

## 二、`extract.py` 做什么

| 输入 | 行为 |
|---|---|
| `.docx` | 逐段落抽文字，保留段落边界；`--out json` 可拿到段落结构 |
| `.pdf` | `pypdf` 抽文字层；**扫描件提不到**（见 §四） |
| `.md` / `.txt` | 原样读，保留空行 |
| 表格 | 每行拼成 `列1 \| 列2 \| 列3` |
| 图片 | 跳过，`stderr` 记 `[skip] image` |

输出：`[extract] in.docx kind=docx 字符数=1234 段落数=56 页数=3`

**先看这一行再渲染** —— 字符数为 0 就别往下跑了。

## 三、`--strip-marks` 的坑

这个开关会去掉行首 markdown 记号（`#`、`- `、`1.`、`> `），让手写稿更干净。但它**也去掉你自己写的编号**：

```markdown
1. 第一题            ← --strip-marks 会把 "1. " 去掉
```

规避：

- 正文里用中文顿号编号 `1、第一题`（不受影响）
- 或者不开 `--strip-marks`，接受 `#` 出现在纸上
- 或者抽完文本后自己 `sed` 一遍

## 四、扫描件 PDF：先 OCR

```bash
python scripts/extract.py 扫描件.pdf -o in.txt
# stderr: [warn] 无可提取文本（可能是扫描件，需 OCR）
# exit 0（流水线不中断）
```

- 默认 **exit 0**，让批处理不中断
- 要断言失败加 `--strict-empty` → **exit 4**
- 处理：先用 OCR（系统自带「照片」或任何 OCR 工具）转文本，再走本流程

本 skill **不做 OCR**，只做「已有文字 → 手写图」。

## 五、长度与分页

每页容量由纸张决定（`scripts/doctor.py` 会打印）：

```
a4_lined   2480×3508 行距84 字号56  → ~36 行 × 35 字/页
a4_grid    2480×3508 行距56 字号56  → ~53 行 × 35 字/页
信笺纸      1786×2347 行距90 字号62  → ~20 行 × 22 字/页
```

粗估页数：`字符数 ÷ (每页行数 × 每行字数)`，**再加 10–20%**（段落空行、行尾禁则会让每行少排 1–2 字）。

| 字数 | 建议 |
|---|---|
| < 400 | 直接全量，1 页 |
| 400–2000 | 版式待定时可用 `--max-chars 200` 看预览 |
| > 2000 | 多页可加 `--jobs` 并行渲染，按机器资源选进程数 |

## 六、段落与空行

- 空行会被保留为「空一行」，用于分段
- 连续多个空行会被压成 1 个（避免整页空白）
- 首行缩进目前**不支持** —— 需要缩进就在文本行首手工加两个全角空格 `　　`

## 七、竖排 / 分栏 / 混排

| 需求 | 现状 |
|---|---|
| 竖排 | 不支持；需自定纸张 + 手工控制每行字数 |
| 分栏 | 不支持 |
| 中英混排 | 支持，用 `--layout flow`（`grid` 会把英文拉成满格） |
| 数字与公式符号 | 支持，**必须配 `--fallback-font`**（见 [`fonts.md`](fonts.md) §三） |

## 八、交付流程（质量的关键）

1. 按用户指定的纸张、字体和预设渲染。需要校准或对比时可先用 `--max-chars 200 --out out/preview`。
2. 需要单个文件时加 `--pdf out/稿.pdf`，按需附页数、种子和字体供复现。

同 `--seed` 两次渲染 **PNG 逐字节相同**；PDF 哈希会变（Pillow 写入时间戳），比对时用 PNG。

## 九、AI 生成内容直接转手写

这是本 skill 相比「手写模拟器」软件的核心差异 —— **不需要用户导出再导入**：

```
agent 生成正文 → 写成临时 txt（或 stdin）→ render.py → 交付 PNG + PDF
```

一整条链路在一个会话里跑完，用户只拿到结果。示例：

```bash
python scripts/render.py --input - --paper papers/a4_lined.json \
  --font fonts/JasonHandwriting8.ttf --fallback-font fonts/LXGWWenKai-Regular.ttf \
  --seed 2026 --out out/hw --pdf out/hw/手写稿.pdf <<'EOF'
（正文）
EOF
```
