"""The timed group is independent of the five sortable rows."""
import tkinter as tk
from tkinter import ttk

from game_packs.sgbh.policies.gameplay import ALLIANCE_OPTIONS, CAMPAIGN_POLL, MARCH_POLL, RECRUIT_POLL, MENGHUO_POLL, HEAL_POLL, MAIL_POLL, NOBILITY_POLL, QUEUE_OPTIONS, WORK_POLL, building_order

from game_packs.sgbh.policies.plan_settings import MAP_OPTIONS, poll_options


class PollBoard(tk.Frame):
    def __init__(self, parent, saved, legacy, order, changed):
        super().__init__(parent, bg="white", highlightthickness=1, highlightbackground="#b5d8d8")
        self.changed = changed
        self.locked = False
        data = poll_options(saved, legacy, order)
        self.order = data["order"]
        self.expanded, self.alliance_open = data["expanded"], data["alliance_open"]

        def check(parent, label, selected, style="Choice.TCheckbutton"):
            widget = ttk.Checkbutton(parent, text=label, style=style, command=self.update_selection)
            widget.state(["!alternate", "selected" if selected else "!selected"])
            return widget

        def line(parent):
            frame = tk.Frame(parent, bg="white")
            frame.pack(fill="x", padx=12, pady=3)
            return frame

        header = line(self)
        self.enabled = check(header, "轮询任务", data["enabled"], "Title.TCheckbutton")
        self.enabled.pack(side="left", pady=3)
        self.toggle = tk.Button(header, bg="white", relief="flat", fg="#126d79",
                                command=lambda: self.fold(False), width=3)
        self.toggle.pack(side="right")
        self.status = tk.Label(header, bg="white", fg="#126d79")
        self.status.pack(side="right")
        self.body = tk.Frame(self, bg="white")
        top = line(self.body)
        self.alliance = check(top, "同盟任务", data["alliance"])
        self.alliance.pack(side="left")
        self.subtoggle = tk.Button(top, bg="white", relief="flat", fg="#126d79",
                                   command=lambda: self.fold(True), width=3)
        self.subtoggle.pack(side="right")
        self.ally_items = tk.Frame(self.body, bg="white")
        self.options = {}
        self.city = line(self.body)
        ttk.Separator(self.city).pack(fill="x", pady=3)
        title = line(self.city)
        tk.Label(title, text="城内队列", bg="white", fg="#17314a").pack(side="left")
        self.sort = ttk.Button(title, text="建筑升级顺序", command=self.configure_order)
        self.sort.pack(side="right")
        for group, container in ((ALLIANCE_OPTIONS, self.ally_items), ((*QUEUE_OPTIONS, WORK_POLL), self.city)):
            choices = line(container)
            for n, name in enumerate(group):
                item = check(choices, name, name in data["items"])
                item.grid(row=n//2, column=n%2, sticky="w", padx=(4, 16))
                self.options[name] = item
        ttk.Separator(self.body).pack(fill="x", padx=12, pady=3)
        rewards = line(self.body)
        for name in (MARCH_POLL, CAMPAIGN_POLL, MAIL_POLL):
            self.options[name] = check(rewards, name, name in data["items"])
            self.options[name].pack(side="left", padx=(0,12), pady=(0,4))
        rank = line(self.body)
        self.options[NOBILITY_POLL] = check(rank, NOBILITY_POLL, NOBILITY_POLL in data["items"])
        self.options[NOBILITY_POLL].pack(side="left")
        tk.Label(rank, text="仅免费礼盒和已有经验卡", bg="white", fg="#537174").pack(side="left", padx=8)
        recruit = line(self.body)
        self.options[RECRUIT_POLL] = check(recruit, RECRUIT_POLL, RECRUIT_POLL in data["items"])
        self.options[RECRUIT_POLL].pack(side="left", padx=(0,12))
        self.options[MENGHUO_POLL] = check(recruit, "七擒孟获（每日必做有卡片时）", MENGHUO_POLL in data["items"])
        self.options[MENGHUO_POLL].pack(side="left")
        healing = line(self.body)
        self.options[HEAL_POLL] = check(healing, HEAL_POLL, HEAL_POLL in data["items"])
        self.options[HEAL_POLL].pack(side="left")
        tk.Label(healing, text="与居民工作分配分别计时，到期后最后执行", bg="white", fg="#537174").pack(side="left", padx=8)
        self.refresh()

    def snapshot(self):
        return dict(enabled=self.enabled.instate(["selected"]), expanded=self.expanded,
                    alliance=self.alliance.instate(["selected"]), alliance_open=self.alliance_open,
                    items=[k for k, item in self.options.items() if item.instate(["selected"])],
                    healing_configured=True, nobility_configured=True, campaign_configured=True, work_configured=True,
                    march_configured=True, recruit_configured=True, menghuo_configured=True, order=self.order.copy())

    def selection(self):
        data = self.snapshot()
        if not data["enabled"]:
            return
        if not data["alliance"]:
            data["items"] = [x for x in data["items"] if x in MAP_OPTIONS]
            if not data["items"]:
                return
        return data

    def fold(self, alliance):
        if alliance:
            self.alliance_open = not self.alliance_open
        else:
            self.expanded = not self.expanded
        self.update_selection()

    def update_selection(self):
        self.refresh()
        self.changed()

    def refresh(self):
        data = self.snapshot()
        self.toggle.configure(text="▾" if self.expanded else "▸")
        self.subtoggle.configure(text="▾" if self.alliance_open else "▸")
        if self.expanded:
            self.body.pack(fill="x")
        else:
            self.body.pack_forget()
        if self.alliance_open:
            self.ally_items.pack(fill="x", before=self.city)
        else:
            self.ally_items.pack_forget()
        active = data["enabled"] and not self.locked
        self.enabled.state(["disabled" if self.locked else "!disabled"])
        self.alliance.state(["!disabled" if active else "disabled"])
        self.sort.state(["disabled" if self.locked else "!disabled"])
        for k, widget in self.options.items():
            enabled = active and (k in MAP_OPTIONS or data["alliance"])
            widget.state(["!disabled" if enabled else "disabled"])
        stop = data["alliance"] and "自动同盟战争" not in data["items"]
        status = "每 5 分钟" + (" · 停止自动集结" if stop else " · 整轮后执行")
        self.status.configure(text=status if self.selection() else "已停用")

    def configure_order(self):
        from game_packs.sgbh.policies.gameplay import BUILDING_ORDER
        dialog = tk.Toplevel(self)
        dialog.title("建筑升级顺序")
        dialog.transient(self.winfo_toplevel())
        ttk.Label(dialog, text="从上到下优先升级，居民房包含所有民居").pack(padx=15, pady=9)
        box = tk.Listbox(dialog, height=16, exportselection=False)
        box.pack(side="left", fill="both", expand=True, padx=12, pady=12)
        controls = ttk.Frame(dialog, padding=10)
        controls.pack(side="right")
        def fill(items):
            box.delete(0, "end")
            box.insert("end", *items)
            box.selection_set(0)
        def move(delta):
            if box.curselection():
                i = box.curselection()[0]
                j = i + delta
                if 0 <= j < box.size():
                    value = box.get(i)
                    box.delete(i)
                    box.insert(j, value)
                    box.selection_clear(0, "end")
                    box.selection_set(j)
                    box.see(j)
        def apply_order():
            if not self.locked:
                self.order = list(building_order(box.get(0, "end")))
                self.changed()
            dialog.destroy()
        fill(self.order)
        for text, cmd in (("上移", lambda: move(-1)), ("下移", lambda: move(1)),
                          ("恢复默认", lambda: fill(BUILDING_ORDER)), ("保存", apply_order)):
            ttk.Button(controls, text=text, command=cmd).pack(pady=5)
        dialog.grab_set()
