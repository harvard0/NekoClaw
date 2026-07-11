"""TUI Logo 渲染模块。

本模块实现了 NekoClaw 系统文本用户界面中的 Logo 渲染功能，
支持将 PNG 图片转换为终端中可显示的 Unicode 字符艺术。

主要功能：
1. 将 PNG 图片转换为 Unicode 半块字符（▀/▄）显示
2. 自动裁剪图片空白区域，优化显示效果
3. 支持回退方案，当图片不可用时使用 ASCII 艺术

设计特点：
- 利用 Unicode 半块字符实现两倍垂直分辨率
- 使用 LRU 缓存避免重复渲染
- 支持 RGBA 透明度处理
- 自动检测可见像素，过滤背景色
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Iterable

from rich.text import Text

from nekoclaw.core.paths import find_project_root


# 回退 Logo，当 PNG 图片不可用时使用 ASCII 艺术显示
FALLBACK_LOGO = [
    "⣿⠛⠛⠛⠛⠻⡆⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠛⢛⣿⠋⢀⡾⠃⠀⠀⠀⠀⢀⣤⣤⠤⠤⣤⣤⣀⣀⣀⣠⠶⡶⣤⣀⣠⠾⡷⣦⣀⣤⣤⡤⠤⠦⢤⣤⣄⡀⠀⢠⡶⢶⡄⠀⠀",
    "⢠⡟⠁⣴⣿⢤⡄⣴⢶⠶⡆⠈⢷⡀⠀⠀⠀⠀⢀⣭⣫⠵⠥⠽⣄⣝⠵⢍⣘⣄⠳⣤⣀⠀⠀⢀⡤⠊⣽⠁⠀⠸⣇⠀⢿⠀⠀",
    "⠸⢷⣴⣤⡤⠾⠇⣽⠋⠼⣷⠀⠈⢷⡄⢀⣤⡶⠋⠀⣀⡄⠤⠀⡲⡆⠀⠀⠈⠙⡄⠘⢮⢳⡴⠯⣀⢠⡏⠀⠀⠀⢻⠀⢸⠇⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠙⠛⠋⠉⢀⣴⠟⠉⢯⡞⡠⢲⠉⣼⠀⠀⡰⠁⡇⢀⢷⠀⣄⢵⠀⠈⡟⢄⠀⠀⠙⢷⣤⣤⣤⡿⢢⡿⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣠⠟⠑⠊⠁⡼⣌⢠⢿⢸⢸⡀⢰⠁⡸⡇⡸⣸⢰⢈⠘⡄⠀⢸⠀⢣⡀⠀⠈⢮⢢⣏⣤⡾⠃⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⢰⣯⣴⠞⡠⣼⠁⡘⣾⠏⣿⢇⣳⣸⣞⣀⢱⣧⣋⣞⡜⢳⡇⠀⢸⠀⢆⢧⠀⠰⣄⢏⢧⣾⠁⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠈⢹⡏⢰⠁⡻⠀⡟⡏⠉⠀⣀⠀⠀⠀⠀⣀⠁⠀⠉⠛⢽⠇⠀⣼⡆⠈⡆⠃⠀⡏⠻⣾⣽⣇⡀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⠁⡇⠀⡇⡄⣿⠷⠿⠿⠛⠀⠀⠀⠀⠛⠻⠿⠿⠿⡜⢀⡴⡟⢸⣸⡼⠀⠀⡇⠀⡞⡆⢻⠙⢦⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢸⡶⢀⣼⣿⣬⣽⠧⠬⠇⠀⠀⠀⠀⠀⠀⢞⣯⣭⢺⣔⣪⣾⣤⠺⡇⢳⠀⢠⣧⡾⠛⠛⠻⠶⠞⠁",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠘⠷⢿⠟⠉⡀⠈⢦⡀⠀⠀⣠⠖⠒⠒⢤⡀⠀⢀⡼⠿⢇⡣⢬⣶⠷⢿⣤⡾⠁⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠘⠷⠾⠷⠖⠛⠛⠲⠶⠿⠤⣤⠤⠤⢷⣶⠋⠀⠀⠀⣱⠞⠁⠀⠈⠉⠀⠀⠀⠀⠀⠀⠀⠀⠀",
    "⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠉⠛⠓⠒⠚⠋⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀",
]

def default_logo_path() -> Path:
    """获取默认 Logo 图片路径。

    从项目根目录下的 assets/logo-no-words.png 加载。

    Returns:
        Path: Logo 图片文件路径
    """
    return find_project_root() / "assets" / "logo.jpg"


def render_logo(path: Path | None = None, *, max_width: int = 36, max_rows: int = 12) -> Text:
    """渲染 Logo 为 Rich Text 对象。

    优先尝试渲染 PNG 图片，失败时回退到 ASCII 艺术。

    Args:
        path: Logo 图片路径，默认使用 default_logo_path()
        max_width: 最大宽度（字符数），默认 36
        max_rows: 最大行数，默认 12

    Returns:
        Text: Rich Text 对象，可直接用于终端显示
    """
    logo_path = path or default_logo_path()
    try:
        return _render_png_logo(str(logo_path), max_width=max_width, max_rows=max_rows)
    except Exception:
        return _render_fallback_logo()


@lru_cache(maxsize=16)
def _render_png_logo(path: str, *, max_width: int, max_rows: int) -> Text:
    """将 PNG 图片渲染为 Unicode 半块字符艺术。

    使用 PIL 加载图片，裁剪空白区域后缩放到指定尺寸。
    利用 Unicode 半块字符（▀/▄）实现两倍垂直分辨率的字符渲染。

    Args:
        path: PNG 图片文件路径
        max_width: 最大宽度（字符数）
        max_rows: 最大行数

    Returns:
        Text: Rich Text 对象，包含颜色信息的字符艺术

    Note:
        - 使用 @lru_cache 缓存渲染结果，避免重复处理
        - 每个字符位置代表上下两个像素
        - 使用 RGBA 模式处理透明度
    """
    from PIL import Image

    image = Image.open(path).convert("RGBA")
    # 裁剪可见区域，去除空白边缘
    image = _crop_visible(image)
    # 缩放到指定尺寸，使用最近邻插值保持边缘清晰
    image.thumbnail((max_width, max_rows * 2), Image.Resampling.NEAREST)
    width, height = image.size
    # 确保高度为偶数，便于使用半块字符
    if height % 2:
        image = _pad_bottom(image)
        width, height = image.size

    pixels = image.load()
    text = Text()
    # 每次处理两行像素，生成一行字符
    for y in range(0, height, 2):
        for x in range(width):
            upper = pixels[x, y]
            lower = pixels[x, y + 1]
            text.append(_pixel_char(upper, lower), style=_pixel_style(upper, lower))
        if y + 2 < height:
            text.append("\n")
    return text


def _crop_visible(image: "Image.Image") -> "Image.Image":
    """裁剪图片，去除空白边缘区域。

    扫描图片像素，找到所有可见像素（非白色且非全透明）的边界，
    然后裁剪该区域并添加 padding。

    Args:
        image: PIL Image 对象

    Returns:
        Image.Image: 裁剪后的图片

    Note:
        - 可见像素定义：alpha > 16 且 RGB 不全接近白色（< 245）
        - 在边界外添加 8 像素的 padding
    """
    rgba = image.convert("RGBA")
    pixels = rgba.load()
    width, height = rgba.size
    xs: list[int] = []
    ys: list[int] = []
    # 扫描所有像素，收集可见像素的坐标
    for y in range(height):
        for x in range(width):
            r, g, b, a = pixels[x, y]
            if a > 16 and (r < 245 or g < 245 or b < 245):
                xs.append(x)
                ys.append(y)
    if not xs or not ys:
        return rgba
    # 计算裁剪边界，添加 padding
    padding = 8
    left = max(0, min(xs) - padding)
    top = max(0, min(ys) - padding)
    right = min(width, max(xs) + padding + 1)
    bottom = min(height, max(ys) + padding + 1)
    return rgba.crop((left, top, right, bottom))


def _pad_bottom(image: "Image.Image") -> "Image.Image":
    """在图片底部添加一行透明像素。

    确保图片高度为偶数，以便使用 Unicode 半块字符渲染。

    Args:
        image: PIL Image 对象

    Returns:
        Image.Image: 添加 padding 后的图片
    """
    from PIL import Image

    width, height = image.size
    padded = Image.new("RGBA", (width, height + 1), (255, 255, 255, 0))
    padded.paste(image, (0, 0))
    return padded


def _pixel_char(upper: tuple[int, int, int, int], lower: tuple[int, int, int, int]) -> str:
    """根据上下两个像素选择 Unicode 半块字符。

    使用 ▀（上半块）和 ▄（下半块）字符来表示两个像素。

    Args:
        upper: 上方像素的 RGBA 值
        lower: 下方像素的 RGBA 值

    Returns:
        str: Unicode 半块字符（▀/▄/空格）
    """
    upper_visible = _visible(upper)
    lower_visible = _visible(lower)
    if upper_visible and lower_visible:
        return "▀"
    if upper_visible:
        return "▀"
    if lower_visible:
        return "▄"
    return " "


def _pixel_style(upper: tuple[int, int, int, int], lower: tuple[int, int, int, int]) -> str:
    """根据上下两个像素生成 Rich 样式字符串。

    根据可见像素的组合生成不同的颜色样式。

    Args:
        upper: 上方像素的 RGBA 值
        lower: 下方像素的 RGBA 值

    Returns:
        str: Rich 样式字符串，如 "rgb(255,120,42) on rgb(0,0,0)"
    """
    upper_visible = _visible(upper)
    lower_visible = _visible(lower)
    if upper_visible and lower_visible:
        return f"rgb({_rgb(upper)}) on rgb({_rgb(lower)})"
    if upper_visible:
        return f"rgb({_rgb(upper)})"
    if lower_visible:
        return f"rgb({_rgb(lower)})"
    return ""


def _visible(pixel: tuple[int, int, int, int]) -> bool:
    """判断像素是否可见。

    可见像素定义：alpha > 16 且 RGB 不全接近白色。

    Args:
        pixel: RGBA 像素值

    Returns:
        bool: 是否可见
    """
    r, g, b, a = pixel
    return a > 16 and (r < 245 or g < 245 or b < 245)


def _rgb(pixel: tuple[int, int, int, int]) -> str:
    """将 RGBA 像素转换为 RGB 颜色字符串。

    Args:
        pixel: RGBA 像素值

    Returns:
        str: 逗号分隔的 RGB 值，如 "255,120,42"
    """
    return ",".join(str(channel) for channel in pixel[:3])


def _render_fallback_logo(lines: Iterable[str] = FALLBACK_LOGO) -> Text:
    """渲染回退 ASCII Logo。

    当 PNG 图片不可用时，使用 ASCII 艺术显示 Logo。

    Args:
        lines: ASCII 艺术行列表，默认使用 NEW_FALLBACK_LOGO

    Returns:
        Text: Rich Text 对象，使用橙色粗体样式
    """
    line_list = list(lines)
    text = Text()
    for index, line in enumerate(line_list):
        text.append(line, style="bold rgb(180,100,255)")
        if index < len(line_list) - 1:
            text.append("\n")
    return text
