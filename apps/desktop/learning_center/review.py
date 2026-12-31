"""Review scene labels and control regions. Original evidence stays immutable."""
import tkinter as tk
from tkinter import ttk

from game_packs.sgbh.agent.learning_media import CONTROLS
from .style import BG, BLUE, INK, LIGHT, MINT, NAMES, SCENES, SUB, button, choice, font, panels, text
from .viewer import Viewer

STATUS = {"pending": "待审核", "approved": "已通过", "rejected": "已排除"}


class ReviewPage(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=BG)
        self.app, self.s = app, app.session
        self.item, self.rows = None, []
        left, center, right = panels(self, 245, 282)
        self.heading = text(left, "样本库", 18, bold=True)
        self.heading.pack(fill="x", padx=16, pady=16)
        self.filter = choice(left, [*STATUS.values(), "全部样本"])
        self.filter.pack(fill="x", padx=16)
        self.filter.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        text(left, "编号     场景                  状态", 12, color=SUB).pack(fill="x", padx=17, pady=12)
        frame = tk.Frame(left, bg="white")
        frame.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.listing = tk.Listbox(frame, exportselection=False, foreground=INK, font=font(14), bd=0,
                                  highlightthickness=0, selectbackground=LIGHT, selectforeground=BLUE,
                                  activestyle="none", width=8)
        scroll = ttk.Scrollbar(frame, command=self.listing.yview)
        scroll.pack(side="right", fill="y")
        self.listing.config(yscrollcommand=scroll.set)
        self.listing.pack(side="left", fill="both", expand=True)
        self.listing.bind("<<ListboxSelect>>", lambda _: self.select())

        self.title = text(center, "样本预览", 16, bold=True)
        self.title.pack(fill="x", padx=16, pady=12)
        self.viewer = Viewer(center, on_box=self.draw)
        self.viewer.pack(fill="both", expand=True, padx=11)
        self.tip = text(center, color=SUB, anchor="center", size=13)
        self.tip.pack(fill="x", padx=6, pady=11)

        text(right, "标注与纠正", 18, bold=True).pack(fill="x", padx=16, pady=(16, 8))
        text(right, "场景", 13, color=SUB).pack(fill="x", padx=16)
        self.scene = choice(right, SCENES.values())
        self.scene.pack(fill="x", padx=16, pady=5)
        self.scene.bind("<<ComboboxSelected>>", lambda _: self.labels())
        self.control = text(right, color=BLUE, bold=True)
        self.control.pack(fill="x", padx=16, pady=(5, 3))
        self.coords = text(right, size=13, color=SUB)
        self.coords.pack(fill="x", padx=16, pady=(0, 9))
        self.reset = button(right, "恢复自动标注", self.restore)
        self.reset.pack(fill="x", padx=16)
        text(right, "修订历史", 15, bold=True).pack(fill="x", padx=16, pady=(15, 4))
        self.history = choice(right, ["暂无记录"])
        self.history.pack(fill="x", padx=16, pady=(0, 4))
        self.history.bind("<<ComboboxSelected>>", lambda _: self.apply(self.versions[self.history.current()]))
        text(right, "选中旧版本可对照查看。保存后会新增一版，原始轨迹保持不变。", 13,
             color=SUB, wraplength=245).pack(fill="x", padx=16, pady=5)
        self.reject = button(right, "排除样本", lambda: self.save(False))
        self.reject.pack(fill="x", side="bottom", padx=16, pady=(0, 14))
        self.accept = button(right, "确认并查看下一张", lambda: self.save(True), True)
        self.accept.pack(fill="x", side="bottom", padx=16, pady=(5, 7))

    def refresh(self, index=0):
        items = self.s.items()
        wanted = (*STATUS, None)[self.filter.current()]
        self.listing.delete(0, "end")
        self.rows = []
        for n, row in enumerate(items, 1):
            if wanted and row.status != wanted:
                continue
            pad = "　" * (5 - len(SCENES[row.scene]))
            self.listing.insert("end", f" {n:03}    {SCENES[row.scene]}{pad}    {STATUS[row.status]}")
            self.rows.append(row)
        self.heading.config(text=f"样本库    {len(self.rows)} / {len(items)}")
        if self.rows:
            pos = min(index, len(self.rows)-1)
            self.listing.selection_set(pos)
            self.listing.see(pos)
            self.select()
        else:
            self.item, self.versions = None, []
            self.viewer.clear()
            self.title.config(text="没有符合筛选条件的样本")
            self.tip.config(text="切换筛选条件，或到「演示与采集」生成样本")
            self.history.set("")
            self.history.configure(values=[])
            self.scene.set("")
            self.coords.config(text="")
            self.control.config(text="")
        self.sync()

    def sync(self):
        locked = not self.item or self.app.training.busy
        for widget in (self.reset, self.accept, self.reject):
            widget.config(state="disabled" if locked else "normal")
        for widget in (self.scene, self.history):
            widget.config(state="disabled" if locked else "readonly")

    def select(self):
        selection = self.listing.curselection()
        if not selection:
            return
        self.item = self.rows[selection[0]]
        self.versions = self.s.history(self.item.id)
        self.history.config(values=[f"v{i.revision}    {SCENES[i.scene]} · {STATUS[i.status]}"
                                    for i in self.versions])
        self.history.current(len(self.versions)-1)
        self.title.config(text=f"样本   {self.item.id[:8]}     /     {STATUS[self.item.status]}")
        self.tip.config(text="按住鼠标左键拖动，重新框选控件")
        self.apply(self.item)

    def restore(self):
        self.history.current(0)
        self.apply(self.versions[0])

    def apply(self, version):
        self.scene.current(tuple(SCENES).index(version.scene))
        self.viewer.show(self.s.image(self.item.id), version.box)
        self.draw(version.box)

    def draw(self, box):
        self.box = box
        self.labels()

    def labels(self):
        scene = tuple(SCENES)[self.scene.current()]
        self.control.config(text="控件    " + NAMES[CONTROLS[scene]])
        self.coords.config(text="左上角  (%d, %d)     尺寸  %d × %d" % self.box)

    def save(self, accepted):
        if self.app.training.busy or self.item is None:
            return
        index = self.rows.index(self.item)
        self.s.review(self.item, tuple(SCENES)[self.scene.current()], self.box, accepted)
        self.refresh(index if self.filter.current() == 0 else index + 1)
        self.app.sync()
        self.app.status("已记录人工审核，修订历史可在对应样本中查看。")
