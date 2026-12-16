# 实拍答题纸 / 作业纸：逐行贴合规则（重邮答题纸实战教训）

> 本文是 SKILL.md 的专题分册。适用于用户给的是**照片**（答题纸、信纸、作业纸、练习纸），要在照片上生成手写答案的场景。

## 一、硬规则

1. **先扶正再找线**。用 `cv2.HoughLinesP` 取水平线倾角中位数（`abs(∠)<15°`），`getRotationMatrix2D` 旋转，白边填充。不扶正时行首位置和行距都会漂。
2. **逐条横线单独定位，严禁整页共用一个左端/右端**。
   - 左端：从左向右**逐点跟踪**（x 每走 1–2 px，在当前 y±6 内找暗线，允许 ≤90 px 断续）——不要用全页拟合曲线去代右端，拟合对左端弯折不准。
   - 右端：沿拟合曲线 `y(x)` 扫描（窗口 ±6，阈值 <188，扫到 W−30 停），断点 >50 px 视为线尾。
   - 每条线容量 `cap = (右端 − 左端 − 18) // 字号`。
3. **字随线走**。对每条线拟合二次多项式 `y(x)`（或用跟踪点插值）；写每个字时 `y_line = polyval(coef, x + 字号/2)`，字顶 = `y_line − 字号 − 8`。整页固定 y 会在纸张弯曲处穿线。
4. **行首贴线**：`x = 左端 + 8`。不能整页固定 `0.125·W` 之类——照片里每条线的左端 x 都不同（倾斜 + 透视，越往下越偏）。
5. **写不下就换行，不写出线尾**。
   - 行末留 ~10 px 余量。
   - 标点禁则要「带上前一字」：若下一字符是 `，。、；：？！）》」』”’…` 且放不下，把**本行最后一个字和这个标点一起挪到下一行**；不要把标点硬塞进本行——会多 1~2 字冲出横线。
6. **不要漏线**。表格下方、抬头下方的横线都要数进来；用峰值检测（`find_peaks`）并把 `prominence` 调低复核一遍，否则可能从第 3~4 条线起写，页首白一大块。
7. **表头字段**：
   - 课程名写在「课程答题纸」前的横线**上方**：用 `font.getbbox()` 量墨迹高，`墨迹底 = 线 y − 10`（别按字号算，字的墨迹底比字号大）。不能压住/盖住横线。
   - 学年、学期数字写在各自下划线的上方。
   - 学院 / 专业 / 班级 / 姓名 / 学号：**逐栏单独量标签中心 x**（透视使五栏中心各不相同），数值**竖排在标签正下方**（起点 = 标签底 + 12），字号按可用空档选（学院那栏 8 个字别顶到下面标签）。
8. **空白页不输出**。尾部空白页直接从交付里去掉；正文尾页的剩余行是纸的一部分，保留。
9. **交付**：每页 JPG + 合并 PDF，并在回复里用 Markdown 图片展示；文件放 `/sdcard/Download/DSH-Go/`。
10. **字体先验缺字**：`fontTools.ttLib.TTFont` 读 cmap，确认正文全部字符有字形（例：某些字重如 `HYQiHei-90.ttf` 是子集，缺常用汉字）。

## 二、参考实现骨架

```python
import cv2, numpy as np
from PIL import Image, ImageDraw, ImageFont

# 1. 扶正
def deskew(img):
    g = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2GRAY)
    lines = cv2.HoughLinesP(cv2.Canny(g, 40, 120), 1, np.pi/1800,
                            threshold=150, minLineLength=int(g.shape[1]*0.4), maxLineGap=40)
    ang = np.median([np.degrees(np.arctan2(y2-y1, x2-x1)) for x1,y1,x2,y2 in lines.reshape(-1,4)
                     if abs(np.degrees(np.arctan2(y2-y1, x2-x1))) < 15])
    M = cv2.getRotationMatrix2D((img.width/2, img.height/2), ang, 1.0)
    return Image.fromarray(cv2.warpAffine(np.array(img), M, img.size, flags=cv2.INTER_CUBIC,
                                          borderValue=(255,255,255)))

# 2. 拟合一条线的 y(x)
def fit_y(gray, y0, xmin, xmax):
    pts = []
    for x in range(xmin, xmax, 6):
        seg = gray[y0-30:y0+31, x]
        if seg.min() < 200: pts.append((x, int(seg.argmin()) + y0 - 30))
    px, py = np.array(pts).T
    coef = np.polyfit(px, py, 2)
    return coef  # 迭代剔除离群点见实战脚本

# 3. 左端：逐点跟踪
def trace_left(gray, y0, xmin):
    cur = None; xs = []; miss = 0
    for x in range(xmin, gray.shape[1] - 2):
        if cur is None:
            seg = gray[y0-60:y0+61, x]
            if seg.min() < 200: cur = int(seg.argmin()) + y0 - 60; xs.append(x); miss = 0
        else:
            seg = gray[cur-6:cur+7, x]
            if seg.min() < 215: cur = int(seg.argmin()) + cur - 6; xs.append(x); miss = 0
            else:
                miss += 1
                if miss > 90: break
    return xs[0]

# 4. 断行（带标点禁则）
def wrap(text, cap):
    out, i = [], 0
    text = "　　" + text
    while i < len(text):
        take = text[i:i+cap]; i += len(take)
        if i < len(text) and text[i] in "，。、；：？！）》」』”’…" and len(take) > 1:
            take = take[:-1]; i -= 1
        out.append(take)
    return out
```

## 三、踩过的坑（按用户反馈顺序）

| 现象 | 根因 | 修法 |
|---|---|---|
| 段首/某几行前面留一大块白 | 整页固定 x0（0.125W），但照片倾斜，每条线左端不同 | 逐条线跟踪左端，x = 左端+8 |
| 字写到横线外面 | 行容量按整页宽度算；或标点强塞行尾多出字数 | 按每条线实长算 cap；标点带上前一字换行 |
| 文字穿线 | 整页固定 y；纸张弯曲/透视让线位置漂 | 逐条线拟合 y(x)，按 x 求该线 y |
| 课程名压线/盖横线 | 用字号而非墨迹 bbox 定位置；认错线（把表格边框当课程线） | getbbox 量墨迹底 = 线y−10；核对课程线是表格上方那条粗线 |
| 姓名/学号写偏到标签右边 | 五栏共用一个 x 中心 | 逐栏量标签中心，竖排在标签正下方 |
| 页首空一大片 | 漏检表格下的 3 条线 | 用峰值检测复核所有横线 |
| 第二页起开头空白 | 同上（页 2 顶部线偏斜、拟合取不到起点） | 用跟踪而不是拟合求左端 |
| 多出空白页 | 渲染器按页生成 | 交付前过滤空页 |

## 四、与内置纸（handright）流程的差别

- 内置 paper json：`top_margin / line_spacing` 一条参数管全页；照片版必须**每一条线单独算**。
- 插件 `local-handwriting/lib/pipeline.py` 的 `prepare_paper` 现已加去斜，并把自动校准目标改成**字底浮在横线上方 8 px（gap=-8）**，不再默认压线。

## 五、生成后的自检（插件）

`local-handwriting` 插件的 `lib/selfcheck.py` 在上交结果前自动跑一遍 `check_pages()`：

| 检查 | 判据 |
|---|---|
| 压线 / 贴线 | 与校准同款 `page_gaps`：字底−横线，中位 > −1 px 判压线；>1/5 行压线也报 |
| 离横线太远 | 中位 gap < −0.65×行距 |
| 空白页 | 去掉横线后没有成条文字带（并自动从交付里剔除） |
| 字体缺字 | 主字体 + 回退字体 cmap 里没有的字符 |
| 横线找不到 | 一页检出的横线 < 3 条 |

自检不通过时 `check.issues` 会写进 status 的 `check` 字段，插件面板会以橙色提示显示（最多 3 条），toast 显示「有警告 N 页」。
