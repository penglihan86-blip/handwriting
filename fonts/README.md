# 字体说明

命名预设有默认字体。用 `--font <路径>` 可覆盖主字体，直接引用用户已取得的本机文件。

本目录里放了两类字体：**能合法随仓库分发的**（附许可副本）和**只登记元数据的**（文件不随包）。

## 一、随包 5 款字体（可直接用，可再分发）

| 文件 | 名称 | 风格 | 授权 | 许可副本 |
|---|---|---|---|---|
| `JasonHandwriting8.ttf` | 清松手写体 8（随性） | 手写最自然，像学生快速书写 | SIL OFL 1.1 | `licenses/OFL-1.1-JasonHandwriting.txt` |
| `JasonHandwriting9.ttf` | 清松手写体 9（文青） | 手写，略工整 | SIL OFL 1.1 | 同上 |
| `LXGWWenKai-Regular.ttf` | 霞鹜文楷 | 楷体，46,926 字形，**符号最全** | SIL OFL 1.1 | `licenses/OFL-1.1-LXGWWenKai.txt` |
| `Yozai-Regular.ttf` | 悠哉字体 Yozai | 手写楷体，圆润宽松，**符号全**（48/48） | SIL OFL 1.1 | `licenses/OFL-1.1-Yozai.txt` |
| `ChillZhuo.ttf` | 寒蝉手拙体 | 拙趣手写，笔画细 | 作者自定义「免费含商用」 | `licenses/FONT-LICENSE-ChillZhuo.md` |

四款 OFL 字体随包附许可全文与版权声明，保留原名。寒蝉另需署名「寒蝉字型」。详情见 [第三方许可](../THIRD_PARTY_NOTICES.md)。

## 二、推荐的默认组合

```bash
--font "$SKILL_DIR/fonts/JasonHandwriting8.ttf" \
--fallback-font "$SKILL_DIR/fonts/LXGWWenKai-Regular.ttf"
```

**为什么必须配 fallback**：清松 8/9、寒蝉、以及下面那几款自备手写体，都把 `∂ ² ³ ⁰ ·` 做成了**空白字形**（有 bbox、无墨迹，不是方框）。不配 fallback，公式里这些符号会**直接消失**。配了之后日志会打印：

```
[env] 缺字回退：5 个字符走回退字体（²³·⁰∂）
```

## 三、只登记、不随包的字体

> 这四款的下载链接、实测样张和观感对比见 [自备字体](OPTIONAL-FONTS.md)。

`fonts.manifest.json` 里登记了四款自备字体的元数据和 SHA-256。

| 字体 | 内嵌版权 | 状态 |
|---|---|---|
| 义启手写体 | `Copyright(c) Shanghai Yiqi Information Technology Co.,Ltd` | 商业字库，只授「使用」不授「再分发」 |
| 云烟体 | designer `WDZK`（文道字库） | 仅个人非商业使用 |
| 李国夫手写体 | `TAKEZOU` | 仅个人学习，发布站亦声明不享有版权 |
| 青叶手写体 | `Copyright(c) Shenzhen YiPin Information Technology Co.,Ltd` | 商业字库 |

**你本机已有的直接指路径就行**。

```bash
--font "$SKILL_DIR/fonts/local/李国夫手写体.ttf" \
--fallback-font "$SKILL_DIR/fonts/LXGWWenKai-Regular.ttf"
```

李国夫手写体是目前实测**手写感最强**的一款（连笔、粗细变化、数字写法个人化），符号缺字靠 fallback 补。

## 四、选字体的实践要点

| 项目 | 说明 |
|---|---|
| 格式 | `.ttf` / `.otf` 直接可用；`.ttc` 需要 Pillow 的 `index` 参数，本 skill 未暴露，建议先转成单字体 `.ttf` |
| 中文覆盖 | 有些风格的字体（如清松 5 行楷）常用汉字都不全，会画成空白；渲染前用 `render.py` 的 `--check-only` 或先 `--max-chars 200` 试一页 |
| 缺字判断 | 别用 `getbbox() != notdef` —— 空白字形有包围盒但没墨。用 `render.py` 的回退检测（它会真的画一遍数墨迹像素） |
| 字号与观感 | A4@300dpi 下 56–64 px 接近正常手写大小；太大失真、太小像印刷 |
| 抖动 | 由 handright 施加（`--sigma` 六项），字体本身连笔越重，随机抖动越自然 |
| 同一份稿的不同「人写」 | 换 `--seed` 即可，字距与笔画扰动全变，正文不变 |

## 五、授权自查

字体能不能用、能不能商用、能不能嵌进 PDF、能不能再分发，由**该字体自身的许可证**决定。本目录的 `fonts.manifest.json` 已经把每款的授权状态、义务和来源写清，`licenses/` 里是随包字体的许可副本 —— 对外交付前对着抄一遍即可。
