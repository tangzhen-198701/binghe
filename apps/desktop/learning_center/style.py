"""Visual primitives for the isolated learning center Tk root."""
import sys
import tkinter as tk
from tkinter import ttk

BG = "#F3F6FB"
INK = "#132A48"
SUB = "#586A83"
BLUE = "#215BD6"
MINT = "#007868"
LIGHT = "#E9F0FF"
LINE = "#DCE4EF"
WHITE = "#FFFFFF"

SCENES = {"notice": "普通公告", "city": "城内地图", "world": "城外地图", "drawer": "队列栏展开"}
NAMES = {"drawer.expand": "展开队列栏", "drawer.collapse": "收起队列栏", "notice.x": "关闭公告"}


def font(size=14, bold=False):
    family = {"win32": "Microsoft YaHei UI", "darwin": "PingFang SC"}.get(sys.platform, "Noto Sans CJK SC")
    return family, -size, ("bold" if bold else "normal")


def setup(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("TCombobox", padding=5, arrowsize=15, bordercolor=LINE, arrowcolor=BLUE)
    style.map("TCombobox", fieldbackground=[("readonly", WHITE)], foreground=[("readonly", INK)],
              selectforeground=[("readonly", INK)], selectbackground=[("readonly", WHITE)])
    style.configure("Horizontal.TProgressbar", background=BLUE, troughcolor=LIGHT, borderwidth=0)
    root.option_add("*TCombobox*Listbox.font", font())


def card(parent):
    return tk.Frame(parent, bg=WHITE, highlightbackground=LINE, highlightthickness=1)


def text(parent, content="", size=14, *, bold=False, color=INK, **kwargs):
    defaults = dict(text=content, font=font(size, bold), bg=parent["bg"], fg=color,
                    justify="left", anchor="w", bd=0, padx=0, pady=0)
    return tk.Label(parent, **{**defaults, **kwargs})


def button(parent, caption, command, primary=False):
    # Aqua draws its own button background, even for flat Tk buttons.
    if sys.platform == "darwin":
        primary = False
    return tk.Button(parent, text=caption, command=command, font=font(14, True),
                     bg=BLUE if primary else LIGHT, fg=WHITE if primary else BLUE,
                     activebackground="#1748B5" if primary else "#DBE8FF",
                     activeforeground=WHITE if primary else INK,
                     disabledforeground="#9CADC5", bd=0, relief="flat", highlightthickness=0,
                     padx=13, pady=7, cursor="hand2", takefocus=True)


def choice(parent, values, index=0):
    cb = ttk.Combobox(parent, values=tuple(values), width=10, state="readonly", font=font())
    cb.current(index)
    return cb


def panels(parent, left=240, right=270):
    parent.columnconfigure(1, weight=1)
    parent.rowconfigure(0, weight=1)
    result = []
    for col, width in enumerate((left, None, right)):
        frame = card(parent)
        frame.grid(row=0, column=col, sticky="nsew", padx=12 if col == 1 else 0)
        if width:
            frame.configure(width=width)
            frame.pack_propagate(False)
        result.append(frame)
    return result
