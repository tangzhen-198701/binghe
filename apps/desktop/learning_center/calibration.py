"""Explicit local preview for setting a rectangular test viewport."""
import tkinter as tk
from tkinter import messagebox

from PIL import Image, ImageTk

from game_packs.sgbh.agent.screen_adapter import Region, ScreenAdapter, LayoutError
from .style import BG, BLUE, button, choice, font, text

SLOTS = ("浏览器", "模拟器", "手机 / 平板")


class Calibration(tk.Toplevel):
    def __init__(self, parent, image, slot, save):
        super().__init__(parent)
        self.title("影子观察 · 校准游戏区域")
        self.transient(parent)
        self.configure(bg=BG)
        self.save = save
        self.size = image.shape[1::-1]
        w, h = self.size
        text(self, "拖框选择完整游戏区域，排除工具栏和黑边。可在下方微调原图像素。",
             14, bold=True).pack(padx=16, pady=10)
        scale = min(1, (self.winfo_screenwidth()-120)/w, (self.winfo_screenheight()-290)/h, 980/w, 610/h)
        self.width, self.height = max(1, round(w*scale)), max(1, round(h*scale))
        preview = Image.fromarray(image[:, :, ::-1]).resize((self.width, self.height))
        self.photo = ImageTk.PhotoImage(preview, master=self)
        self.canvas = tk.Canvas(self, width=self.width, height=self.height, bd=0,
                                highlightthickness=0, cursor="crosshair")
        self.canvas.pack()
        self.canvas.create_image(0, 0, image=self.photo, anchor="nw")
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.start = None
        row = tk.Frame(self, bg=BG)
        row.pack(padx=12, pady=8)
        self.slot = choice(row, SLOTS, slot)
        self.slot.pack(side="left", padx=6)
        self.fields = []
        for label in ("左", "上", "宽", "高"):
            text(row, label, 13).pack(side="left", padx=4)
            var = tk.StringVar(self)
            self.fields.append(var)
            entry = tk.Entry(row, width=6, textvariable=var, font=font())
            entry.pack(side="left")
            entry.bind("<KeyRelease>", self.draw)
        self.hint = text(self, size=13)
        self.hint.pack()
        bottom = tk.Frame(self, bg=BG)
        bottom.pack(pady=10)
        button(bottom, "取消", self.destroy).pack(side="left", padx=5)
        button(bottom, "保存此设备区域", self.confirm, True).pack(side="left")
        try:
            self.set_box(ScreenAdapter().locate(image).box)
        except LayoutError:
            self.set_box((0, 0, w, h))
        self.grab_set()
        self.bind("<Escape>", lambda _: self.destroy())

    def set_box(self, box):
        for v, n in zip(self.fields, box):
            v.set(str(n))
        self.draw()

    def point(self, event):
        x = min(max(event.x, 0), self.width)
        y = min(max(event.y, 0), self.height)
        return round(x*self.size[0]/self.width), round(y*self.size[1]/self.height)

    def press(self, event):
        self.start = self.point(event)

    def drag(self, event):
        if self.start is not None:
            a, b = self.start
            x, y = self.point(event)
            self.set_box((min(x, a), min(y, b), abs(x-a), abs(y-b)))

    def draw(self, event=None):
        self.canvas.delete("box")
        self.hint.config(text="需要完整的约 9∶16 画面，长屏重排时请勿裁掉游戏内容。", fg="#A14019")
        try:
            box = tuple(int(v.get()) for v in self.fields)
            x, y, w, h = box
            sx, sy = self.width/self.size[0], self.height/self.size[1]
            if all(0 <= n <= 8192 for n in box):
                self.canvas.create_rectangle(x*sx, y*sy, (x+w)*sx, (y+h)*sy,
                                             outline="#15EAC5", width=3, tags="box")
            region = Region(self.size, box)
        except ValueError:
            return None
        self.hint.config(text=f"原图 {self.size[0]} × {self.size[1]}    只保存尺寸与区域坐标", fg=BLUE)
        return region

    def confirm(self):
        region = self.draw()
        if region and messagebox.askyesno("确认校准", "确认框内是完整游戏内容？将替换该设备原有的区域设置。",
                                          default="no", parent=self):
            self.save(self.slot.current()+1, region)
            self.destroy()

    def destroy(self):
        self.photo = None
        super().destroy()
