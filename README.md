# 手写模拟器 · Handwriting Skill

把文本、Word、PDF 或 Markdown 转成手写风格的 **PNG 和多页 PDF**。在电脑上完成排版、纸面渲染和拍摄效果，可以从命令行使用，也可以装进 Codex、Claude Code 或 DeepSeek Harness。

[快速开始](#快速开始) · [安装到 Agent](#安装到-agent) · [字体样张](fonts/OPTIONAL-FONTS.md) · [参数与效果](references/effects.md)

![同一段观察笔记的日常实拍、台灯实拍与工整扫描对照](docs/preview.png)

上图由项目实测生成。三张样张使用同一段观察笔记、同一张横线纸和清松手写体 8。

| 预设 | 画面效果 |
| --- | --- |
| `normal_homework` · 日常实拍 | 自然光、翻页弧度、背面透字和边缘景深 |
| `rush_ddl` · 台灯实拍 | 暖台灯、较松散的笔迹，偶尔错写划除后接写正字 |
| `careful_student` · 工整扫描 | 字距规整，纸面偏白，字迹经轻度增强 |

## 快速开始

在解压后的项目目录运行以下命令。使用 Python 3.12，在 Windows PowerShell 实测。

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install --no-deps -r requirements.lock.txt
.venv\Scripts\python.exe -m pip install -r requirements-effects.txt
.venv\Scripts\python.exe scripts\doctor.py --mode all
```

```powershell
.venv\Scripts\python.exe scripts\render.py `
    --text "观察笔记：记录 H_2O 和 v^{10}。" `
    --preset normal_homework --seed 42 `
    --out out\notes --pdf out\notes\notes.pdf
```

结果保存在 `out/notes/`，包含 `page_001.png` 和 `notes.pdf`。渲染整份文档时可改用 `--input 笔记.docx`。macOS 与 Linux 用 `.venv/bin/python`。只需要平面手写时，可以跳过效果依赖，用 `--font fonts/JasonHandwriting8.ttf` 代替命名预设，并用 `--fallback-font fonts/LXGWWenKai-Regular.ttf` 补充公式符号。

## 安装到 Agent

在要使用 Skill 的项目里运行下面的命令，将源码路径替换成实际位置。

```powershell
python "D:\源码\handwriting-skill\install.py" --agent agents --effects
```

`--agent agents` 安装到 `.agents/skills/handwriting`。Claude Code 用 `--agent claude`，DeepSeek Harness 用 `--agent dsh`。安装器会在目标目录配置 Python 依赖并试渲，成功后重新加载 Agent 会话。[部署说明](DEPLOY.md)

Python Agent 可以注册 `scripts.handwriting_tool.HANDWRITING_TOOL`，入口为 `generate_handwriting_homework(**kwargs)`。[Agent 接口](references/effects.md)

## 纸张与字体

- **纸张**：自带 A4 横线纸、方格纸和空白纸。用 `--paper papers/a4_grid.json` 切换，也可以提供自己的纸张图片和参数。[纸张说明](references/paper.md)
- **随包字体**：清松手写体 8/9、霞鹜文楷、悠哉 Yozai、寒蝉手拙体。公式中的 `∂`、`²`、`³` 等符号可由霞鹜文楷逐字补齐。[字体说明](fonts/README.md)
- **自备字体**：李国夫、义启、云烟和青叶提供来源链接与样张。取得字体后用 `--font` 指向本机文件。[下载来源与效果对照](fonts/OPTIONAL-FONTS.md)

## 使用文档

| 想做什么 | 从这里开始 |
| --- | --- |
| 让 Agent 选择参数和调用脚本 | [SKILL.md](SKILL.md) |
| 渲染上下标、公式与中英文混排 | [公式与符号](references/writing-math.md) |
| 调整拍摄、涂改、纸张和字号 | [效果参数](references/effects.md) · [完整参数表](references/params.md) |
| 排查字体、依赖或纸张问题 | [故障排查](references/troubleshooting.md) |

## 验证

```powershell
.venv\Scripts\python.exe tests\verify_all.py
.venv\Scripts\python.exe tests\test_effects.py -v
.venv\Scripts\python.exe tests\test_install.py -v
.venv\Scripts\python.exe evals\run_evals.py
```

测试覆盖文档抽取、分页、PDF、缺字回退、同种子复现、V2 拍摄效果和覆盖安装。文档输出是位图，扫描型 PDF 需要先提取文字。

## 许可

项目代码采用 [MIT 许可](LICENSE)。字体沿用各自的许可。寒蝉手拙体 ChillZhuo © 2019 Chill Type（寒蝉字型 / Warren2060）。[第三方许可与来源](THIRD_PARTY_NOTICES.md)

---

## DSH-Go 插件：local-handwriting

`plugin/` 目录是同机安装的 dsh-go 原生插件 `local-handwriting` 源码：

- `plugin/lib/pipeline.py`：照片找线 → handright 渲染 → 笔画粗细归一 → 合成 PDF（含照片自动去斜）
- `plugin/lib/selfcheck.py`：生成后自检（压线 / 离线太远 / 空白页 / 缺字 / 横线）
- `plugin/lib/index.js`：dsh-go 原生面板（字体、粗细、输出格式、纸张上传）
- `plugin/package.json`、`plugin/cordis.patch.yml`：插件清单与加载配置

实拍答题纸照片的逐行贴合规则见 `references/answer-sheet-photo.md`。
