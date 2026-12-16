# 第三方组件与许可

本仓库包含或依赖以下第三方作品。每项的许可条件、义务与来源列在下面；随包许可副本在 `fonts/licenses/`。

---

## 1. handright 8.0.0（渲染引擎）

| 项 | 内容 |
|---|---|
| 作者 | Handright authors |
| 许可 | **BSD-3-Clause** |
| 来源 | <https://pypi.org/project/handright/8.0.0/> |
| 使用方式 | `pip install handright==8.0.0`；**本仓库未修改其源码** |
| 对 API 的运行时补丁 | `render.py` 在导入后注入两处**运行时 shim**（不改文件）：<br>① `ImageFont.FreeTypeFont.getsize` —— Pillow ≥10 已移除该方法，用 `getlength()` 补回等价的 advance 宽度<br>② `handright._core._draw_char` —— 缺字回退时逐字符换字体（仅在传入 `--fallback-font` 时生效） |
| 义务 | 保留其版权与许可声明（见上游 wheel 随附的许可证） |

BSD-3-Clause 允许修改与再分发，本仓库选择「不改源码、只做运行时补丁」，因此分发的是 PyPI 原版 wheel。

---

## 2. 随包字体

| 字体 | 文件 | 版权 | 许可 | 义务 |
|---|---|---|---|---|
| 清松手写体 8（随性） | `fonts/JasonHandwriting8.ttf` | © Copyright 2024, JasonHandwriting8 is created by Jason(Yu Ching Sung) | **SIL OFL 1.1** | 附 OFL 全文 + 保留版权声明 + 不改名 + 不得单独售卖 |
| 清松手写体 9（文青） | `fonts/JasonHandwriting9.ttf` | © Copyright 2025, JasonHandwriting9 is created by Jason(Yu Ching Sung) | **SIL OFL 1.1** | 同上 |
| 霞鹜文楷 | `fonts/LXGWWenKai-Regular.ttf` | Copyright 2021-2026 LXGW；基于 Fontworks Klee One（OFL） | **SIL OFL 1.1** | 同上；保留名「霞鹜 / 落霞孤鹜 / LXGW」不得用于衍生命名 |
| 悠哉字体 Yozai | `fonts/Yozai-Regular.ttf` | Copyright 2020, 2024 LXGW；Original Font Data (C) Y.OzVox | **SIL OFL 1.1** | 附 OFL 全文 + 保留版权声明 + 不改名 + 不得单独售卖 |
| 寒蝉手拙体 | `fonts/ChillZhuo.ttf` | © 2019 Chill Type. All Rights Reserved. | 作者自定义：**免费授权全社会使用（包括商用）** | 保留版权声明 + 附许可副本 + 署名「寒蝉字型 ChillType / Warren2060」+ 不改名 |

- 清松手写体作者公开声明：「个人/企业使用 100% 完全免费，任何型式的商用也 100% 完全免费」，上游 <https://github.com/jasonhandwriting/JasonHandwriting>
- 霞鹜文楷作者声明：「可与任何软件捆绑再分发或一并销售（再分发时需附带 OFL.txt 全文）」，上游 <https://github.com/lxgw/LxgwWenKai>
- 寒蝉手拙体上游 <https://github.com/Warren2060/ChillShouZhuo>

四款 OFL 1.1 字体再分发须附许可全文与版权声明，衍生字体不得使用保留名。字体文件禁止单独售卖，使用字体排出的文档不受 OFL 约束。

---

## 3. 仅登记、不随包的字体（元数据在 `fonts.manifest.json`）

| 字体 | 内嵌版权 | 状态 |
|---|---|---|
| 义启手写体 | `Copyright(c) Shanghai Yiqi Information Technology Co.,Ltd` | 商业字库，仅授使用、未授再分发 → **不随包** |
| 云烟体 | designer `WDZK`（文道字库） | 仅个人非商业使用 → **不随包** |
| 李国夫手写体 | `TAKEZOU` | 仅个人学习；发布站声明不享有版权 → **不随包** |
| 青叶手写体 | `Copyright(c) Shenzhen YiPin Information Technology Co.,Ltd` | 商业字库 → **不随包** |

这些字体只在本机使用不属于本仓库的分发行为；把它们的文件附在本仓库里则会构成再分发，超出上述授权范围。

---

## 4. 纸张与素材

`papers/*.png` 由 `scripts/make_papers.py` 用 Pillow **程序化生成**（白底 + 浅灰线/方格），
不含任何第三方图片、扫描件或摄影作品，可自由使用。

---

## 5. 项目代码与参考项目

项目代码使用 [MIT 许可证](LICENSE)。安装入口、参考文档和评测的组织方式参考了 [Inko Skill](https://github.com/pretend1111/inko-skill)。Inko 的版权及许可声明见 [上游 MIT 许可证](https://github.com/pretend1111/inko-skill/blob/main/LICENSE)。
