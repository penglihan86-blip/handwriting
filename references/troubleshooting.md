# 排错与运行环境

> 本文是 SKILL.md 的专题分册。**出问题先跑 `python scripts/doctor.py`**，它会把环境、字体、纸张、最小渲染四项一次查完。

## 一、一条命令定位大半问题

```bash
python scripts/doctor.py              # 普通手写自检
python scripts/doctor.py --mode photo  # 实拍自检
python scripts/doctor.py --mode all    # 分别试渲普通和实拍
python scripts/doctor.py --json       # 机器可读
python scripts/doctor.py --font fonts/某字体.ttf
python scripts/doctor.py --no-render  # 只检查依赖、字体和纸张
```

输出四块：

```
== 环境 ==     Python / Pillow / handright / pypdf / docx / lxml / 是否 venv
== 字体 ==     每款的 family、探针可用数、缺哪些字符
== 纸张 ==     尺寸、行距、字号、每页行数×字数、违反的约束
== 最小渲染 == exit code、页数、字节数、耗时、缺字回退日志
== 结论 ==     环境可用 / 或列出 ✗ 具体问题
```

`exit 0` = 能出稿；`exit 1` = 有硬问题（字体打不开、纸张违反约束、渲染失败）。

**注意**：字体缺字**不算**硬问题（回退字体能补就只提示），只有「回退也补不上」才判失败。

## 二、错误对照表

| 现象 | 原因 | 处理 |
|---|---|---|
| `LayoutError: for (font.size > line_spacing)` | 字号 > 行距 | 调小 `--font-size` 或加大 `--line-spacing` |
| `LayoutError: for (height < …)` | 上下边距吃掉整页 | 减小 `top/bottom_margin` 或页高 |
| `LayoutError: for (width < …)` | 左右边距 + 字号超过页宽 | 减小边距或字号 |
| `LayoutError: for (word_spacing < …)` | 字距负过头 | `word_spacing > -(font_size//2)` |
| `BackgroundTooLargeError` | 纸张尺寸 > 65534 px | 缩小纸张图 |
| `AttributeError: FreeTypeFont has no attribute 'getsize'` | 绕过了 `render.py` 直接 import handright | 用本 skill 的入口脚本（它自动注入 shim） |
| 输出整页空白（只有背景） | 字色与纸张同色，或 `--fill` 给了背景色 | `--fill 0,0,0` |
| 字形是**方框** | 字体缺该字（`.notdef`） | 换字体，或加 `--fallback-font` |
| 公式里 `∂ ² ³ ⁰ ·` **直接消失**（不是方框，是没墨） | 空白字形（有 bbox、无墨迹） | 加 `--fallback-font fonts/LXGWWenKai-Regular.ttf` |
| 文字压线不齐 | 纸张 json 的 `first_line_y` / `line_spacing` 与底图不匹配 | 按 [`paper.md`](paper.md) §四 重算 |
| 两次输出不一致 | 没固定 `--seed` | 固定后同 seed 逐字节相同（比对 PNG，别比 PDF） |
| `--font-size` 设了却没用 | 被纸张或预设覆盖 | 看 stderr 的 `[param] 来源：…` 那行 |
| 英文被拉成一个字一格 | 用了 `--layout grid` | 改 `--layout flow` |
| 正文编号被吃掉 | 开了 `--strip-marks` | 关掉，或用中文顿号 `1、` |
| 实拍效果报缺 numpy/opencv | 没装效果依赖 | `pip install -r requirements-effects.txt`，或改 `--capture-style plain` |

## 三、运行环境

- **Python 3.10+**（实测 3.12.10）
- 基础依赖：`handright==8.0.0`、`pillow`；读 docx/pdf 另需 `python-docx` / `pypdf`
- 效果依赖（可选）：`numpy` + `opencv-python-headless` —— 仅拍摄、透字、书脊需要
- 全程离线；只读输入，只写 `--out` / `--pdf`

### Pillow 版本这件事（重要）

`handright 8.0.0` 的元数据要求 `Pillow < 10`，但**别照做**：

| Pillow | 实测结果 |
|---|---|
| 9.1.1 | py3.12 无 cp312 轮子，装不上 |
| 9.5.0 | 装上了，但**渲染中文直接段错误（0xC0000005）** |
| **11.3.0** | 正常（当前锁定版本） |

`handright` 用 `font.getsize()`，Pillow ≥10 已移除。`render.py` 启动时注入等价 shim（`getlength` 取 advance 宽度），handright 源码零改动，日志会打印：

```
[env] Pillow 11.3.0 没有 font.getsize()，已注入等价 shim（handright 8.0.0 仍能正常排版）
```

### 安装

```bash
python -m venv .venv
.venv/Scripts/python -m pip install --no-deps -r requirements.lock.txt   # Windows
# .venv/bin/python -m pip install --no-deps -r requirements.lock.txt     # Linux/macOS
.venv/Scripts/python -m pip install -r requirements-effects.txt          # 可选：实拍效果
```

`--no-deps` 是刻意的：锁定表已含全部传递依赖，跳过依赖解析才能避开 handright 元数据里那个旧 Pillow 要求。

## 四、复现与回滚

```bash
# 复现某次输出：seed + 字体 + 纸张 + 参数四样对齐即可
python scripts/render.py --input in.txt --paper papers/a4_lined.json \
  --font fonts/JasonHandwriting8.ttf --seed 2026 --out out

# 回滚：改动的只有 --out 目录，输入文件从不被写
rm -rf out/

# 纸张可随时重建（幂等，字节一致）
python scripts/make_papers.py --out-dir papers

# 字体核验
python scripts/fetch_fonts.py
```

## 五、性能参考（实测）

| 场景 | 耗时 |
|---|---|
| 1 页 / 200 字 / A4 横线 | ~140–500 ms |
| 8 页 / 2769 字 / 信笺纸 | ~9.5 s（单进程） |
| 同规模 `--jobs 4` | ~3 s（受 IO 与内存带宽限制，4 核约 2.5–3×） |

`--jobs` 用 `multiprocessing`，Windows 上首次启动子进程会有额外 200–400 ms 开销；1–2 页的活不值得并行。
