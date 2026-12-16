# 部署与发布

项目使用 Python 3.12，Windows 已实测。普通渲染和拍摄滤镜均在本地运行。安装 Python 依赖时需要能访问所配置的 PyPI 源。

## 安装到 Agent

在要使用 Skill 的项目目录中运行安装器，用实际路径替换示例里的源码路径。

```powershell
python D:\源码\handwriting-skill\install.py --agent agents --effects
```

| 参数 | 行为 |
|---|---|
| `--agent agents` | 安装到项目的 `.agents/skills/handwriting`，适用于 Codex 等读取该目录的 Agent |
| `--agent claude` | 安装到 `.claude/skills/handwriting` |
| `--agent dsh` | 安装到 `.dsh/skills/handwriting` |
| `--agent auto` | 使用当前作用域下已存在的 Agent 目录。都不存在时选择 Claude 与 `.agents` |
| `--scope user` | 改用用户级目录 |
| `--dest D:/AgentSkills/handwriting` | 指定安装目录。在自定义位置使用时，让 Agent 读取该位置的 `SKILL.md` |
| `--effects` | 一并安装 NumPy 与 OpenCV，并验证实拍和普通渲染 |
| `--force` | 更新目标中的发布文件，保留已有 `.venv`、`fonts/local/` 和其他自备文件 |
| `--copy-only` | 只复制发布文件。按下面的步骤配置目标环境 |
| `--dry-run` | 预览目标目录 |

安装器默认创建或使用目标下的 `.venv`，按锁文件安装基础依赖并实际试渲一页。成功后重新加载 Agent 会话。升级时可再次运行原命令并加 `--force`。

## 直接在源码目录运行

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install --no-deps -r requirements.lock.txt
.venv\Scripts\python.exe -m pip install -r requirements-effects.txt
.venv\Scripts\python.exe scripts\doctor.py --mode all
```

macOS 与 Linux 用 `.venv/bin/python`。只用普通手写时，可跳过效果依赖并运行 `doctor.py --mode plain`。基础安装用锁文件与 `--no-deps`，因为渲染入口为新版 Pillow 提供了 handright 所需的兼容补丁。

想只做依赖和资源检查时，加 `--no-render`。自动化可以加 `--json`，通过 `modes.plain`、`modes.photo` 分别读取依赖与试渲状态。详情见 [排错分册](references/troubleshooting.md)。

## 准备 GitHub 发布包

```powershell
python scripts/release_files.py
```

产物为 `out/handwriting-skill-github.zip`。安装器与打包脚本共用发布清单，校验随包字体的哈希及许可文件。包内有 V2 实拍代码、三种纸张、五款字体、安装与验证脚本，以及四款自备字体的来源链接和渲染样张。

- 随包字体为清松手写体 8/9、霞鹜文楷、悠哉 Yozai 和寒蝉手拙体，合计约 63 MB（约 60 MiB）。许可副本随包，详见 [第三方许可](THIRD_PARTY_NOTICES.md)。
- 李国夫、义启、云烟、青叶由使用者自行取得字体文件。可以放到 `fonts/local/`，或以 `--font` 指向已有路径。下载来源和样张见 [自备字体](fonts/OPTIONAL-FONTS.md)。
- 上传时使用解压后的发布目录。生成的笔记、评测图片和本机字体放在各自的本地目录。
