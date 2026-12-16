# 字体目录

把手写字体文件（.ttf / .otf / .ttc）放进这个目录，重开插件面板就会出现在字体列表里，
列表里的名字会用该字体自己写出来。

内置：`李国夫手写体.ttf`（已修补「伕」字，姓名不会掉字）。

找字网那几款的字体信息，装的时候对照：

| 显示名 | 文件名建议 | PostScript 名 | 获取 |
|---|---|---|---|
| 懒体手写体 | 懒体手写体.ttf | Osk S | 找字网免费下载 |
| 上首追光手写体 | 上首追光手写体.ttf | 130-SS ZhuiGuangShouXieTi | 付费 |
| Aa漫语手写体 | Aa漫语手写体.ttf | AaManYuShouXieTi | 付费 |
| 上首鸿志手写体 | 上首鸿志手写体.ttf | 101-SS HongZhiShouXieTi | 付费 |
| 上首迎风手写体 | 上首迎风手写体.ttf | 063-SS YingFengShouXieTi | 付费 |
| 多米手写体 | 多米手写体.ttf | （无） | 找字网免费下载 |
| 钟齐山文丰手写体 | 钟齐山文丰手写体.ttf | ShanWenFeng | 找字网免费下载 |

放进来之后可以用这个命令顺手检查字体能不能读：

```sh
/root/.dsh/skills/handwriting/.venv/bin/python -c "
from PIL import ImageFont; import sys
print(ImageFont.truetype(sys.argv[1], 40).getname())" 字体.ttf
```

字体商用授权各自找发行方确认，插件只负责排版。
