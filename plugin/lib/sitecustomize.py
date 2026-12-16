# 让手写技能的 render.py 在 Pillow 11 下正常工作。
# 1) handright 8.0.0 的 _draw_char 期望 font.getsize() 返回 advance 宽度（标量），
#    而 render.py 自带的兼容层返回 (w, h) 元组，会抛 int + tuple。
#    先注册一个返回标量的实现，render.py 检测到已存在就会跳过自己的。
# 2) _draw_char 对 1/3 字形做 MinFilter(3) 腐蚀，细笔画手写字体整字会被抹掉。
#    换成恒等滤镜，保留 MaxFilter 的加重变化。
from PIL import ImageFont, ImageFilter

if not hasattr(ImageFont.FreeTypeFont, "getsize"):
    def getsize(self, text, *args, **kwargs):
        return int(round(self.getlength(text)))

    ImageFont.FreeTypeFont.getsize = getsize

_IdentityMin = lambda size: ImageFilter.BoxBlur(0)
ImageFilter.MinFilter = _IdentityMin
