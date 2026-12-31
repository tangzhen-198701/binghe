"""A simulator image viewer with point or box callbacks in source pixels."""
import tkinter as tk
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageTk


WIDTH, HEIGHT = 476, 846
Point = tuple[int, int]
Box = tuple[int, int, int, int]


@dataclass(frozen=True, slots=True)
class Viewport:
    left: int
    top: int
    width: int
    height: int

    @classmethod
    def fit(cls, width: int, height: int) -> "Viewport":
        scale = min(width / WIDTH, height / HEIGHT)
        w, h = max(1, round(WIDTH * scale)), max(1, round(HEIGHT * scale))
        return cls((width - w) // 2, (height - h) // 2, w, h)

    def project(self, x: int, y: int) -> Point:
        return (self.left + round(x * (self.width - 1) / (WIDTH - 1)),
                self.top + round(y * (self.height - 1) / (HEIGHT - 1)))

    def locate(self, cx: int, cy: int) -> Point | None:
        x, y = cx - self.left, cy - self.top
        if not (0 <= x < self.width and 0 <= y < self.height):
            return None
        return (round(x * (WIDTH - 1) / max(1, self.width - 1)),
                round(y * (HEIGHT - 1) / max(1, self.height - 1)))


def selection(start: Point | None, end: Point | None) -> Box | None:
    if start is None or end is None:
        return None
    left, right = sorted((start[0], end[0]))
    top, bottom = sorted((start[1], end[1]))
    if right - left < 4 or bottom - top < 4:
        return None
    return left, top, right - left, bottom - top


def decode(png: bytes) -> Image.Image:
    try:
        with Image.open(BytesIO(png), formats=("PNG",)) as picture:
            if picture.size != (WIDTH, HEIGHT) or picture.is_animated:
                raise ValueError("unexpected_image")
            return picture.convert("RGB")
    except (OSError, Image.DecompressionBombError):
        raise ValueError("invalid_png") from None


class Viewer(tk.Canvas):
    """Show only the supplied PNG. Overlays are never written onto the sample."""

    def __init__(self, parent, *, on_click=None, on_box=None):
        super().__init__(parent, width=200, height=220, highlightthickness=0,
                         borderwidth=0, bg="#EDF2F8")
        self._on_click = on_click
        self._on_box = on_box
        self._view = Viewport.fit(200, 220)
        self.clear()
        self.bind("<Configure>", self._resize)
        if on_click or on_box:
            self.configure(cursor="crosshair" if on_box else "hand2")
            self.bind("<ButtonPress-1>", self._press)
        if on_box:
            self.bind("<B1-Motion>", self._motion)
            self.bind("<ButtonRelease-1>", self._release)

    def clear(self) -> None:
        self.delete("all")
        self._image = self._photo = None
        self._box = self._point = self._start = None

    def show(self, png: bytes, box: Box | None = None, point: Point | None = None) -> None:
        self.clear()
        self._image = decode(png)
        self._box, self._point = box, point
        self._render()

    def project(self, x: int, y: int) -> Point:
        return self._view.project(x, y)

    def _resize(self, event):
        self._view = Viewport.fit(event.width, event.height)
        self._start = None
        self._render()

    def _render(self):
        if self._image is None:
            return
        self.delete("all")
        v = self._view
        resized = self._image.resize((v.width, v.height), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(resized, master=self)
        self.create_image(v.left, v.top, image=self._photo, anchor="nw")
        self._overlay(self._box)

    def _overlay(self, box):
        self.delete("mark")
        if box:
            x, y, w, h = box
            left, top = self.project(x, y)
            right, bottom = self.project(x + w - 1, y + h - 1)
            # Let the annotation frame sit outside the target, even when scaled down.
            left, top, right, bottom = left - 2, top - 2, right + 2, bottom + 2
            self.create_rectangle(left, top, right, bottom, outline="#006B78", width=4, tags="mark")
            self.create_rectangle(left, top, right, bottom, outline="#0AE5C8", width=2, tags="mark")
            arm = min(7, (right - left) // 3, (bottom - top) // 3)
            for cx, dx in ((left, arm), (right, -arm)):
                for cy, dy in ((top, arm), (bottom, -arm)):
                    self.create_line(cx + dx, cy, cx, cy, cx, cy + dy,
                                     fill="white", width=2, tags="mark")
        if self._point is not None:
            x, y = self.project(*self._point)
            self.create_oval(x - 5, y - 5, x + 5, y + 5, fill="#FF791B",
                             outline="white", width=2, tags="mark")

    def _press(self, event):
        if self._image is None:
            return
        point = self._view.locate(event.x, event.y)
        if self._on_box:
            self._start = point
        elif point is not None and self._on_click:
            self._on_click(*point)

    def _motion(self, event):
        if self._start is not None:
            box = selection(self._start, self._view.locate(event.x, event.y))
            self._overlay(box or self._box)

    def _release(self, event):
        if self._start is None:
            return
        box = selection(self._start, self._view.locate(event.x, event.y))
        self._start = None
        if box:
            self._box = box
        self._overlay(self._box)
        if box:
            self._on_box(box)
