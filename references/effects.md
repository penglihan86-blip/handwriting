# 效果层：命名预设、实拍滤镜、疲劳与划改

> 本文是 SKILL.md 的专题分册，记录 `scripts/render_profiles.py` / `page_effects.py` /
> `photo_capture.py` / `handwriting_layout.py` 提供的外观选项。
> 这些全部是 **opt-in**：不给 `--preset` / 不给效果开关时，行为与纯 handright 渲染一致。

## 一、命名预设（`--preset <name>`）

`presets/profiles.json` 定义了 3 套：

| `--preset` | 默认行为 |
|---|---|
| `normal_homework` | 自然偏冷白的日光实拍、背面透字、左侧书脊 —— **最接近「学生拍作业」** |
| `rush_ddl` | 暖台灯实拍、游丝和较高疲劳，1.5% 概率先错写并划除、再在右侧写正字 |
| `careful_student` | 低疲劳、字距规整、无自动涂改、`cam_scanner`（扫描仪观感） |

`photo_font_pool` 是实拍预设内部的字体池配置。未传 `--font` 时使用池中第一个可用字体，默认是清松 8。使用本机字体时传入 `--font <路径>`。

```bash
python scripts/render.py --text "记录 H_2O 和 v^{10}。" \
  --preset normal_homework --seed 42 --out out/notes --pdf out/notes/notes.pdf
```

## 二、外观开关

| 开关 | 取值 | 说明 |
|---|---|---|
| `--capture-style` | `plain` / `dorm_photo` / `cam_scanner` | 平面 / 宿舍实拍 / 扫描仪 |
| `--photo-lighting` | `lamp` / `natural` | 台灯（暖）/ 日光（冷白） |
| `--bleed-through` / `--no-bleed-through` | 布尔 | 背面透字 |
| `--gutter-side` | `none` / `left` / `right` | 书脊造成的装订侧阴影 |
| `--line-end-squeeze` | 布尔 | 行尾挤压（模拟写到边上的收笔） |
| `--stroke-ligatures` | 布尔 | 笔画连写 |
| `--script-notation` | 布尔 | 上下标记法（见 §四） |
| `--scratch-markup` | 布尔 | 划改标记（见 §四） |

布尔选项都有对应的 `--no-…` 关闭形式。

**实拍与透字需要额外依赖**（`requirements-effects.txt`）：

```bash
.venv/Scripts/python -m pip install -r requirements-effects.txt   # numpy + opencv-python-headless
```

只做平面手写稿时可直接运行普通渲染命令。运行命名预设时请先安装效果依赖。

## 三、疲劳与涂改

| 参数 | 取值 | 说明 |
|---|---|---|
| `--fatigue-start` | 0–1 | 起始疲劳度 |
| `--fatigue-gain` | 0–1 | 每千字累积量 |
| `--fatigue-page-recovery` | 0–1 | 翻页回落比例（如 0.2 = 每页回 20%） |
| `--scratch-rate` | 0–1 | 错写后划除的概率（`rush_ddl` 默认 0.015） |

- 疲劳按**每千个实际书写的字**计算，默认跨页连续累积
- 自动错写**最多插入两个字**，错字与正字同排，窄纸优先保留正字
- 输出摘要（`render_summary.json`）记录每页的疲劳区间、种子、拍摄参数、划改数量

实测含义：`rush_ddl` 跑到 3000 字，后半页的字会明显更挤、行更歪，会出现 3–5 处划改 —— 这是「赶 deadline」的观感来源。

## 四、排版记号（`handwriting_layout.py`）

```markdown
H_2O          → 下标 2
x^2           → 上标 2
v^{10}_{max}  → 上下标同时
\_   \^       → 保留原字符（转义）
[del:错字] 新字 → 画「错字」并划掉，再写「新字」（需 --scratch-markup）
```

实现细节：

```python
SCRIPT   = re.compile(r"([_^])(?:\{([^{}\n]+)\}|([0-9]+|[^\W\d_](?![^\W\d_])))")
DELETION = re.compile(r"\[del:([^\]\n]+)\]")
```

方括号版本支持多字符（`^{max}`），裸写版本只吃 1 位数字或 1 个非汉字字符。

**错字候选表** `HAN_TYPOS`（35 条，如 `物→务勿`、`实→时石`、`验→研焰`、`记→计纪`）用于自动错写：同音/形近字替换，比随机删字自然得多。

## 五、Python 工具调用（给 agent 用）

```python
from scripts.handwriting_tool import HANDWRITING_TOOL   # JSON Schema
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `text` | ✅ | 正文，可含 `^x` / `_x` 上下标 |
| `out` | ✅ | 本次渲染的可写输出目录 |
| `preset` | — | `normal_homework` / `rush_ddl` / `careful_student` |
| `paper` / `font` / `fallback_fonts` | — | 覆盖预设 |
| `seed` / `pdf` / `capture_style` | — | 复现与交付 |

返回生成的 PNG 路径、可选 PDF、种子、摘要路径。

## 六、什么时候该关掉效果

| 场景 | 建议 |
|---|---|
| 交作业 / 交给老师 | `--capture-style plain`，别开实拍（透视畸变 + 光照不均是明显破绽） |
| 证明「我真的写了」 | `normal_homework`（日光 + 透字 + 书脊） |
| 扫描件观感（要干净） | `careful_student` |
| 练字模板 / 印刷样张 | 全部关掉，`--preset` 不给，纯 handright 输出 |
| 需要严谨公式 | `--script-notation` 开着，且配 `--fallback-font` |

实拍效果会让「看起来像手机拍的」，但也会让**文字比例失真**——如果后续要做 OCR 或打印，用 `plain`。
