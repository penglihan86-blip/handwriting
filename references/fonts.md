# 字体：选哪款、怎么配、缺字怎么办

> 本文是 SKILL.md 的专题分册。SKILL.md §3 只留默认组合，细节都在这里。

## 一、随包 5 款（可再分发，clone 即用）

| 文件 | 名称 | 授权 | 观感 | 探针覆盖 |
|---|---|---|---|---|
| `fonts/JasonHandwriting8.ttf` | 清松手写体 8（随性） | SIL OFL 1.1 | **手写最自然**，像学生快速书写 | 23/48 |
| `fonts/JasonHandwriting9.ttf` | 清松手写体 9（文青） | SIL OFL 1.1 | 手写，略工整 | 23/48 |
| `fonts/LXGWWenKai-Regular.ttf` | 霞鹜文楷 | SIL OFL 1.1 | 楷体/教科书体，46,926 字形 | **48/48** |
| `fonts/Yozai-Regular.ttf` | 悠哉字体 Yozai | SIL OFL 1.1 | 手写楷体，圆润、结构宽松 | **48/48** |
| `fonts/ChillZhuo.ttf` | 寒蝉手拙体 | 作者自定义「免费含商用」 | 手写拙趣，笔画细 | 29/48 |

「探针覆盖」= `scripts/doctor.py` 用 48 个代表性字符（`∂ ² ³ ⁰ · ≈ ≤ ≥ ∑ ∏ √ ∫` + 希腊字母 + 常用汉字）实测能画出墨迹的数量。**不是字库大小**，是「写公式够不够用」。

## 二、默认组合

```bash
--font         "$SKILL_DIR/fonts/JasonHandwriting8.ttf"     # 手写自然度最高
--fallback-font "$SKILL_DIR/fonts/LXGWWenKai-Regular.ttf"    # 补符号
```

**为什么几乎必须配 fallback**：手写字体普遍把 `∂ ² ³ ⁰ ·` 做成**空白字形**（有包围盒、无墨迹）或**豆腐块**。不配的话公式里的符号会直接消失，稿子读不通。配了之后日志会打印：

```
[env] 缺字回退：5 个字符走回退字体（²³·⁰∂）
```

回退是**逐字符**的：命中缺字表的用回退字体画、advance 按回退字体的 `getlength` 算，字距不断；其余字仍走主字体。实现在 `render.py::_install_font_fallback`，只 patch `handright._core._draw_char`，handright 源码零改动。

## 三、判定「缺字」的正确方法

**别用 `font.getbbox(ch) != notdef`** —— 空白字形有包围盒但没墨，会漏判。正确做法是渲染到画布数墨迹，并排除 .notdef：

```python
bm = 渲染(ch)
if bm == 渲染("\ue000"):   # 与 .notdef 像素完全一致 → 豆腐块
    return False
return any(v < 200 for v in bm)   # 有墨迹
```

`scripts/doctor.py` 与 `render.py` 用的是同一套判据。自己写脚本时照抄这两行，否则会得到「检测说有、渲染出来空」的矛盾结果。

## 四、本机自备字体（不随包，用 `--font` 指路径）

| 字体 | 内嵌版权 | 授权 | 说明 |
|---|---|---|---|
| **李国夫手写体** | `TAKEZOU` | 仅个人学习 | 手写感最强：连笔、粗细变化、数字笔势个人化 |
| 义启手写体 | `Shanghai Yiqi Information Technology` | 商业字库 | 圆润连贯，偏「女生字」 |
| 云烟体 | `WDZK`（文道字库） | 个人非商业 | 瘦长飘逸，近行书 |
| 青叶手写体 | `Shenzhen YiPin Information Technology` | 商业字库 | 紧凑方正，像硬笔小楷 |

四款都不进仓库（只授「使用」未授「再分发」）。**下载来源、实测样张、观感对比见 [`OPTIONAL-FONTS.md`](../fonts/OPTIONAL-FONTS.md)**。

```bash
# 自用最佳组合（手写最真 + 符号补齐）
--font "D:/手写模拟器2.2/手写模拟器2.2/手写模拟器2.2/Fonts/李国夫手写体.ttf" \
--fallback-font "$SKILL_DIR/fonts/LXGWWenKai-Regular.ttf"
```

自备字体统一放 `fonts/local/`（已被 `.gitignore` 排除），或任意路径直接给。

## 五、再分发义务（要发 GitHub / 发给别人时看）

- `fonts/licenses/` 下 **4 份许可副本必须随包**：`OFL-1.1-JasonHandwriting.txt`、`OFL-1.1-LXGWWenKai.txt`、`OFL-1.1-Yozai.txt`、`FONT-LICENSE-ChillZhuo.md`
- 按 `fonts.manifest.json` 的 `attribution` 署名
- **不得改名**：清松（`JasonHandwriting` / `清松手寫體`）、霞鹜（`霞鹜` / `LXGW`）、悠哉（`Yozai` / `悠哉`）都保留原名
- **不得单独售卖字体文件**
- 用字体**排出来的图片/PDF 不受字体许可约束** —— 交付的是图片，不是字体文件

## 六、加新字体

1. 丢进 `fonts/`（要随包）或 `fonts/local/`（自用）
2. 跑 `python scripts/doctor.py --font fonts/新字体.ttf` 看它能画哪些字符
3. 在 `fonts/fonts.manifest.json` 加一条：`id / display / file / bytes / sha256 / license / redistributable / attribution / source / glyph_gaps`
4. 若是 OFL，把许可正文放进 `fonts/licenses/`
5. 跑 `python scripts/fetch_fonts.py` 复核哈希

## 七、换 seed = 换一个人写

字体决定「像哪种笔迹」，`--seed` 决定「这一次的具体写法」：字距、笔画扰动、行位置抖动全部重算，内容不变。

```bash
for s in 11 22 33; do python scripts/render.py --input in.txt --font ... --seed $s --out out_s$s; done
```