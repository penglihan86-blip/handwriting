# 纸张：内置三张、自定一张、四条硬约束

> 本文是 SKILL.md 的专题分册。

## 一、内置三张（`papers/`，程序化生成，无第三方素材）

A4 @ 300 dpi = **2480 × 3508**：

| 文件 | 样式 | 每页容量 | 用途 |
|---|---|---|---|
| `a4_lined.json/.png` | 横线纸（浅灰线，线距 = `line_spacing`） | ~36 行 × 35 字 | 通用手写稿 |
| `a4_grid.json/.png` | 方格纸（格边长 = `font_size`） | ~53 行 × 35 字 | 练字、稿纸观感 |
| `a4_blank.json/.png` | 空白纸 | 同上 | 自由版式、贴合实拍纸 |

`a4_grid.json` 带 `recommended: {font_size: 48, word_spacing: 8}` —— 48+8=56 正好一格，格内留白。

重新生成：`python scripts/make_papers.py --out-dir papers`
改格子密度：`python scripts/make_papers.py --out-dir papers --font-size 80 --line-spacing 118`（80 px 格 ≈ 6.8 mm，接近市售稿纸）

## 二、纸张 JSON 字段

```json
{
  "size": [2480, 3508],
  "line_spacing": 84,
  "top_margin": 280,
  "left_margin": 280,
  "right_margin": 224,
  "bottom_margin": 224,
  "style": "lined",
  "font_size": 56,
  "word_spacing": 2,
  "first_line_y": 364
}
```

- `size` 取底图像素尺寸，不是物理尺寸
- `first_line_y` 只用于自检核对（第一条线的 y）；真正决定排版的是 `top_margin + line_spacing`
- 底图找同名 `.png`（给 `.json` 时自动配 `.png`）

## 三、四条硬约束（违反即 `LayoutError`）

`render.py` 会先预检并给人话报错，`exit 2`：

| 约束 | 违反后的观感 |
|---|---|
| `font_size ≤ line_spacing` | 字号大于行距 → 上下行叠字 |
| `页高 ≥ top_margin + line_spacing + bottom_margin` | 上下边距吃掉整页 → 一行都排不出 |
| `页宽 > left_margin + font_size + right_margin` | 左右边距吃掉整页 → 一行排不下一字 |
| `word_spacing > -(font_size // 2)` | 字距负过头 → 相邻字互相覆盖 |

另：纸张宽高须 **≤ 65534 px**（Pillow 限制，超了 `BackgroundTooLargeError`）。

行数推导：

```
行数 = floor((页高 - top_margin - bottom_margin - font_size) / line_spacing) + 1
每条线的 y = top_margin + line_spacing × (行号 + 1)
字的底边落在横线上方 8 px 左右（不压线；要贴线可把 target gap 调成 0）
```

## 四、换成客户自己的纸张（实拍照片 → 可用 json）

这是最常用的一步，四个动作：

**1. 存底图**：照片另存为 `客户纸.png`（和 json 同目录同名）

**2. 检测红线位置**（PIL 逐行统计彩色像素占比）：

```python
# 红色横线：R 明显高于 G/B
red = lambda r, g, b: r > 100 and (r - g) > 30 and (r - b) > 30
# 逐行统计命中比例，占比 > 0.12 的行视为线；相邻 3-4 行合并成一条
# 注意阈值要压低到 0.12：太严会漏掉颜色浅、长度短的线
```

**3. 从检测结果推参数**：

| 检测到的量 | 推成参数 |
|---|---|
| 相邻线间距的中位数 `g` | `line_spacing = g` |
| 第一条**书写线**的 y（跳过页眉装饰双线、校名下的粗线） | `top_margin = first_line - line_spacing` |
| 线的左端 x | `left_margin = 线左端 + 8~10`（让字稍微内缩） |
| 线的右端 x | `right_margin = 页宽 - 线右端 + 8` |
| 最后一条线 + 底部页脚高度 | `bottom_margin`（保证不下压到地址栏/页码） |
| — | `font_size = line_spacing × 0.68`（经验值：90 行距 → 62 字号） |

**4. 校验**：`render.py --check-only` 过一遍四条约束；再渲 1 页看字有没有坐在线上。

### 实测案例（塔里木大学信笺纸，1786×2347）

```
检测：25 条红线，其中 352/364 是校名下的装饰双线，454…2182 是 20 条书写线
参数：line_spacing 90 · top_margin 364 · left 165 · right 200 · bottom 120
     font_size 62 · word_spacing 2 · first_line_y 454
结果：20 行 × 22 字/页，字底浮在每条红线上方约 8 px，误差 ≤ 3 px
```

**照片里有弯曲/透视时**，上面的「整页一套参数」不够用：行首要贴每条线自己的左端、字要跟线的弯曲走、写不下换行——见 [`answer-sheet-photo.md`](answer-sheet-photo.md)。

**踩过的坑**：第一遍用阈值 0.5 检测，落到 15 条线、间距 552/91 混杂，导致标题掉到第 5 条线、前面空 4 行。**阈值要试 0.3 / 0.2 / 0.12 三档**，选「间距稳定且条数最多」的那档。

## 五、多张纸按页循环

```bash
--paper papers/a4_lined.json --paper papers/a4_grid.json   # 第1页横线、第2页方格、交替
```

用于「前半正文 + 后半答题」这类混合稿。

## 六、纸张与字体的搭配经验

| 纸张 | 建议字号 | 建议字体 |
|---|---|---|
| A4 横线（84 行距） | 56 | 清松 8 / 李国夫 |
| A4 方格（56） | 48 + 字距 8 | 清松 8（格子感明显） |
| 信笺纸（90 行距，22 字/行） | 62 | 李国夫 / 清松 8 |
| 空白纸 | 任意 | 需要自己控制换行，建议 `--layout flow` |
### 重邮信纸实测（cqupt_xinzhi.json）

| 字段 | 值 | 由来 |
|---|---|---|
| `line_spacing` | 124 | 红色横线实测间距 |
| `top_margin` | 781 | = 首条横线 905 − line_spacing 124 |
| `left_margin` | 96 | 信纸左侧留白 |
| `right_margin` | 150 | |
| `font_size` | 84 | 行距的 0.68 |

**基线公式**：第 n 条书写线 y = `top_margin + line_spacing × (n+1)`。要让字坐在红线上，就用「首线 y − line_spacing」反推 `top_margin`，不要用首线 y 本身。
