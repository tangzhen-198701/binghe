"""Ordered desktop task selection. Expanding a row never changes its selection."""
import sys
import tkinter as tk
from tkinter import ttk
from game_packs.sgbh.policies.gameplay import DAILY_ITEMS, DEFAULT_LOOT, LOOT_ORDER, BUILDING_ORDER, DEFAULT_CARAVAN_LEVEL_LEAD, MAX_CARAVAN_LEVEL_LEAD, TASK_OPTIONS
from sgbh_ui.poll_board import PollBoard
from game_packs.sgbh.policies.plan_settings import plan_rows

UI_FONT = "PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"
INK = "#17314a"
MUTED = "#536d80"
BLUE = "#126d79"
PAPER = "#f1f5f8"
WHITE = "#ffffff"


class TaskBoard(tk.Frame):
    def __init__(self, parent, saved, default_order, changed, caravan_lead=DEFAULT_CARAVAN_LEVEL_LEAD,
                 poll=None, building_order=BUILDING_ORDER, loot=DEFAULT_LOOT):
        super().__init__(parent, bg=PAPER)
        self.changed = changed
        self.rows, self.checks, self.options = {}, {}, {}
        self.grips, self.numbers, self.arrows, self.details = {}, {}, {}, {}
        self.status = {}
        self.locked = False
        self.drag = None
        self.caravan_lead = tk.StringVar(self, value=str(caravan_lead))
        data = plan_rows(saved,default_order)
        self.order = list(data)
        for name,(enabled,expanded,selected) in data.items():
            row = tk.Frame(self,bg=WHITE,highlightthickness=1,highlightbackground="#d9e4eb")
            self.rows[name] = row
            head = tk.Frame(row,bg=WHITE,padx=9,pady=6)
            head.pack(fill="x")
            grip = tk.Canvas(head,bg=WHITE,width=21,height=25,highlightthickness=0,cursor="fleur")
            grip.pack(side="left")
            for x in (5,11):
                for y in (6,12,18):
                    grip.create_oval(x,y,x+2,y+2,fill="#8097aa",outline="")
            self.grips[name] = grip
            number = tk.Label(head,bg=WHITE,fg=MUTED,font=(UI_FONT if sys.platform == "darwin" else "Segoe UI",10,"bold"),width=3)
            number.pack(side="left",padx=(0,5))
            self.numbers[name] = number
            for part in (head,grip,number):
                part.bind("<ButtonPress-1>",lambda e,n=name:self._press(n))
                part.bind("<B1-Motion>",self._motion)
                part.bind("<ButtonRelease-1>",self._drop)
            check = ttk.Checkbutton(head,text=name,style="Title.TCheckbutton",command=self._changed)
            check.state(["!alternate","selected" if enabled else "!selected"])
            check.pack(side="left")
            check.bind("<Alt-Up>",lambda e,n=name:self.move(n,-1))
            check.bind("<Alt-Down>",lambda e,n=name:self.move(n,1))
            self.checks[name] = check
            self.options[name] = {}
            if TASK_OPTIONS[name]:
                arrow = tk.Button(head,text="▾" if expanded else "▸",command=lambda n=name:self.toggle(n),
                                  bg=WHITE,fg=BLUE,activebackground=PAPER,relief="flat",bd=0,
                                  font=(UI_FONT if sys.platform == "darwin" else "Segoe UI Symbol",12),width=3,cursor="hand2")
                arrow.pack(side="right")
                self.arrows[name] = arrow
                detail = tk.Frame(row,bg=WHITE,padx=25,pady=5)
                self.details[name] = detail
                choices = tk.Frame(detail,bg=WHITE)
                choices.pack(anchor="w")
                for index,key in enumerate(TASK_OPTIONS[name]):
                    child = ttk.Checkbutton(choices,text=key,command=self._changed,style="Choice.TCheckbutton")
                    child.state(["!alternate","selected" if key in selected else "!selected"])
                    columns = 2 if name == "每日任务" else 3
                    child.grid(row=index//columns,column=index%columns,sticky="w",padx=(0,14))
                    self.options[name][key] = child
                if name == "每日任务":
                    group = tk.Frame(detail, bg=WHITE)
                    group.pack(anchor="w", padx=(20,0), pady=(6,0))
                    self.daily_checks = {}
                    saved_items = (saved or {}).get(name, {}).get("daily_items", DAILY_ITEMS)
                    for i, key in enumerate(DAILY_ITEMS):
                        box = ttk.Checkbutton(group, text=key, command=self._changed, style="Choice.TCheckbutton")
                        box.state(["!alternate","selected" if key in saved_items else "!selected"])
                        box.grid(row=i//3, column=i%3, sticky="w", padx=(0,9), pady=2)
                        self.daily_checks[key] = box
                if name == "商队":
                    quality = tk.Frame(detail, bg=WHITE)
                    quality.pack(anchor="w", pady=(6,0))
                    tk.Label(quality, text="刷新前掠夺", bg=WHITE, fg=INK).pack(side="left")
                    self.loot_checks = {}
                    for q in LOOT_ORDER:
                        box = ttk.Checkbutton(quality, text=q, style="Choice.TCheckbutton",
                                              command=lambda name=q: self._loot_changed(name))
                        box.state(["!alternate", "selected" if q in loot else "!selected"])
                        box.pack(side="left", padx=3)
                        self.loot_checks[q] = box
                    tk.Label(detail, text="免费刷新用完后，自动补选精英、普通", bg=WHITE, fg=MUTED).pack(anchor="w")
                    line = tk.Frame(detail,bg=WHITE)
                    line.pack(anchor="w",pady=(6,0))
                    tk.Label(line,text="掠夺时总等级至少领先",bg=WHITE,fg=INK).pack(side="left")
                    self.lead_input = ttk.Spinbox(line,from_=1,to=MAX_CARAVAN_LEVEL_LEAD,
                                                  width=5,justify="center",textvariable=self.caravan_lead)
                    self.lead_input.pack(side="left",padx=5)
                    tk.Label(line,text="级",bg=WHITE,fg=INK).pack(side="left")
                if expanded:
                    detail.pack(fill="x",pady=(0,4))
            status = tk.Label(head,bg=WHITE,fg=MUTED,font=(UI_FONT,9))
            status.pack(side="right",padx=6)
            self.status[name] = status
        self.poll = PollBoard(self, poll, saved, building_order, changed)
        self.status["轮询任务"] = self.poll.status
        self._layout()
        self.refresh()
        self.caravan_lead.trace_add("write",self._lead_changed)

    def loot_selection(self):
        return [q for q, box in self.loot_checks.items() if box.instate(["selected"])]

    def _loot_changed(self, name):
        if not self.loot_selection():
            self.loot_checks[name].state(["selected"])
        self._changed()

    def lead_value(self):
        raw = self.caravan_lead.get().strip()
        if raw.isdecimal() and len(raw) <= 3 and 1 <= int(raw) <= MAX_CARAVAN_LEVEL_LEAD:
            return int(raw)
        raise ValueError(f"商队掠夺等级差须为 1 到 {MAX_CARAVAN_LEVEL_LEAD} 的整数")

    def _lead_changed(self, *_):
        self.refresh()
        if not self.lead_input.instate(["invalid"]):
            self.changed()

    def _layout(self):
        self.poll.pack_forget()
        for row in self.rows.values():
            row.pack_forget()
        for i,name in enumerate(self.order,1):
            self.numbers[name].configure(text=f"{i:02}")
            self.rows[name].pack(fill="x",pady=(0,7))
        self.poll.pack(fill="x",pady=(0,7))

    def snapshot(self):
        rows = {name:dict(enabled=self.checks[name].instate(["selected"]),
                          expanded=name not in self.details or bool(self.details[name].winfo_manager()),
                          items=[key for key,c in self.options[name].items() if c.instate(["selected"])])
                for name in self.order}

        rows["每日任务"]["daily_items"] = [key for key, box in self.daily_checks.items()
                                        if box.instate(["selected"])]
        return rows

    def selected(self):
        plan = []
        for name, row in self.snapshot().items():
            items = row["items"]
            if name == "每日任务" and "每日必做" in items:
                if row["daily_items"]:
                    items.extend(row["daily_items"])
                else:
                    items.remove("每日必做")
            if row["enabled"] and (not TASK_OPTIONS[name] or items):
                plan.append((name, tuple(items)))
        return plan

    def refresh(self):
        for name,row in self.snapshot().items():
            for control in self.options[name].values():
                control.state(["disabled" if self.locked or not row["enabled"] else "!disabled"])
            label = "已停用" if not row["enabled"] else "全部尝试"
            if row["enabled"] and TASK_OPTIONS[name]:
                label = f"已选 {len(row['items'])}/{len(TASK_OPTIONS[name])}" if row["items"] else "未选子项"
            self.status[name].configure(text=label,fg=MUTED)
        parent = self.options["每日任务"]["每日必做"]
        active = parent.instate(["selected", "!disabled"])
        for child in self.daily_checks.values():
            child.state(["!disabled" if active else "disabled"])
        count = sum(c.instate(["selected"]) for c in self.daily_checks.values())
        parent.configure(text=f"每日必做 {count}/{len(DAILY_ITEMS)}")
        enabled = self.options["商队"]["他人商队"].instate(["selected", "!disabled"])
        for box in self.loot_checks.values():
            box.state(["!disabled" if enabled else "disabled"])
        self.lead_input.state(["!disabled" if enabled else "disabled"])
        try:
            self.lead_value()
        except ValueError:
            self.lead_input.state(["invalid"])
            if enabled:
                self.status["商队"].configure(text=f"请输入 1–{MAX_CARAVAN_LEVEL_LEAD} 的整数",fg="#aa381e")
        else:
            self.lead_input.state(["!invalid"])

    def lock(self,value):
        self.locked = value
        self.poll.locked = value
        self.poll.refresh()
        for control in self.checks.values():
            control.state(["disabled" if value else "!disabled"])
        self.refresh()

    def _changed(self):
        self.refresh()
        self.changed()

    def toggle(self,name):
        if self.locked:
            return
        detail = self.details[name]
        if detail.winfo_manager():
            detail.pack_forget()
            self.arrows[name].configure(text="▸")
        else:
            detail.pack(fill="x",pady=(0,4))
            self.arrows[name].configure(text="▾")
        self.changed()

    def _press(self,name):
        if not self.locked:
            self.drag = name
            self.rows[name].configure(highlightbackground=BLUE)

    def _target(self,event):
        return min(range(len(self.order)),key=lambda i: abs(event.y_root-self.rows[
            self.order[i]].winfo_rooty()-self.rows[self.order[i]].winfo_height()/2))

    def _motion(self,event):
        if self.drag:
            target = self.order[self._target(event)]
            for name,row in self.rows.items():
                row.configure(highlightbackground=BLUE if name==target else "#d9e4eb")

    def _drop(self,event):
        if self.drag:
            name,self.drag = self.drag,None
            for row in self.rows.values():
                row.configure(highlightbackground="#d9e4eb")
            self.move(name,self._target(event)-self.order.index(name))

    def move(self,name,delta):
        i = self.order.index(name)
        if not self.locked and delta and 0 <= i+delta < len(self.order):
            self.order.insert(i+delta,self.order.pop(i))
            self._layout()
            self._changed()
        return "break"
