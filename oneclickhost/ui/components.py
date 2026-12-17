"""Shared visual assets and link helpers."""
import webbrowser
import math
import customtkinter as ctk
from PIL import Image, ImageDraw
from oneclickhost.paths import ASSETS_DIR
from oneclickhost.version import APP_GITHUB

def open_creator_github() -> bool:
    return bool(webbrowser.open(APP_GITHUB))


def github_icon_image(color: str, size: int = 18) -> ctk.CTkImage:
    with Image.open(ASSETS_DIR / "github-invertocat.png") as source:
        mark = source.convert("RGBA")
    rgb = tuple(int(color[index:index + 2], 16) for index in (1, 3, 5))
    image = Image.new("RGBA", mark.size, (*rgb, 0))
    image.putalpha(mark.getchannel("A"))
    return ctk.CTkImage(light_image=image, dark_image=image, size=(size, size))


def navigation_icon_image(name: str, color: str, size: int = 20) -> ctk.CTkImage:
    scale = 4
    image = Image.new("RGBA", (24 * scale, 24 * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    stroke = 2 * scale

    def points(coords: tuple[tuple[int, int], ...]) -> list[tuple[int, int]]:
        return [(x * scale, y * scale) for x, y in coords]

    if name == "home":
        draw.line(points(((3, 11), (12, 3), (21, 11))), fill=color, width=stroke)
        draw.line(points(((5, 10), (5, 21), (19, 21), (19, 10))), fill=color, width=stroke)
        draw.rectangle((10 * scale, 15 * scale, 14 * scale, 21 * scale), outline=color, width=stroke)
    elif name == "sites":
        for top in (3, 8, 13):
            draw.line(
                points(((4, top + 3), (12, top), (20, top + 3), (12, top + 6), (4, top + 3))),
                fill=color, width=stroke,
            )
    elif name == "logs":
        draw.line(points(((6, 3), (15, 3), (19, 7), (19, 21), (5, 21), (5, 4), (6, 3))), fill=color, width=stroke)
        draw.line(points(((15, 3), (15, 7), (19, 7))), fill=color, width=stroke)
        for y in (11, 15, 18):
            draw.line(points(((8, y), (16, y))), fill=color, width=stroke)
    elif name == "settings":
        gear_points: list[tuple[int, int]] = []
        for tooth in range(8):
            angle = -math.pi / 2 + tooth * math.tau / 8
            for offset, radius in ((-0.19, 7), (-0.11, 9), (0.11, 9), (0.19, 7)):
                gear_points.append((
                    round((12 + math.cos(angle + offset) * radius) * scale),
                    round((12 + math.sin(angle + offset) * radius) * scale),
                ))
        draw.line(gear_points + [gear_points[0]], fill=color, width=stroke)
        draw.ellipse((9 * scale, 9 * scale, 15 * scale, 15 * scale), outline=color, width=stroke)
    return ctk.CTkImage(light_image=image, dark_image=image, size=(size, size))
