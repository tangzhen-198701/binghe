"""Ordered desktop task selection. Expanding a row never changes its selection."""
import tkinter as tk
from tkinter import ttk
from gameplay import TASK_OPTIONS

INK = "#17314a"
MUTED = "#536d80"
BLUE = "#126d79"
PAPER = "#f1f5f8"
WHITE = "#ffffff"


def plan_rows(saved, default_order):
    if saved is None:
        return {name: (True, True, TASK_OPTIONS[name]) for name in default_order}
    if not isinstance(saved, dict) or set(saved) != set(TASK_OPTIONS):
        raise ValueError("保存的任务列表不完整，请核对 profiles/tasks.json")
    rows = {}
    for name, row in saved.items():
        if (not isinstance(row,dict) or type(row.get("enabled")) is not bool
                or type(row.get("expanded")) is not bool or not isinstance(row.get("items"),list)
                or any(key not in TASK_OPTIONS[name] for key in row["items"])):
            raise ValueError(f"{name} 配置有误，请检查勾选项")
        rows[name] = row["enabled"],row["expanded"],row["items"]
    return rows


class TaskBoard(tk.Frame):
    def __init__(self, parent, saved, default_order, changed):
        super().__init__(parent, bg=PAPER)
        self.changed = changed
        self.rows, self.checks, self.options = {}, {}, {}
        self.grips, self.numbers, self.arrows, self.details = {}, {}, {}, {}
        self.status = {}
        self.locked = False
        self.drag = None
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
            number = tk.Label(head,bg=WHITE,fg=MUTED,font=("Segoe UI",10,"bold"),width=3)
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
                                  font=("Segoe UI Symbol",12),width=3,cursor="hand2")
                arrow.pack(side="right")
                self.arrows[name] = arrow
                detail = tk.Frame(row,bg=WHITE,padx=25,pady=5)
                self.details[name] = detail
                for key in TASK_OPTIONS[name]:
                    child = ttk.Checkbutton(detail,text=key,command=self._changed,style="Choice.TCheckbutton")
                    child.state(["!alternate","selected" if key in selected else "!selected"])
                    child.pack(side="left",padx=(0,14))
                    self.options[name][key] = child
                if expanded:
                    detail.pack(fill="x",pady=(0,4))
            status = tk.Label(head,bg=WHITE,fg=MUTED,font=("Microsoft YaHei UI",9))
            status.pack(side="right",padx=6)
            self.status[name] = status
        self._layout()
        self.refresh()

    def _layout(self):
        for row in self.rows.values():
            row.pack_forget()
        for i,name in enumerate(self.order,1):
            self.numbers[name].configure(text=f"{i:02}")
            self.rows[name].pack(fill="x",pady=(0,7))

    def snapshot(self):
        return {name:dict(enabled=self.checks[name].instate(["selected"]),
                          expanded=name not in self.details or bool(self.details[name].winfo_manager()),
                          items=[key for key,c in self.options[name].items() if c.instate(["selected"])])
                for name in self.order}

    def selected(self):
        return [(name,tuple(row["items"])) for name,row in self.snapshot().items()
                if row["enabled"] and (not TASK_OPTIONS[name] or row["items"])]

    def refresh(self):
        for name,row in self.snapshot().items():
            for control in self.options[name].values():
                control.state(["disabled" if self.locked or not row["enabled"] else "!disabled"])
            label = "已停用" if not row["enabled"] else "全部尝试"
            if row["enabled"] and TASK_OPTIONS[name]:
                label = f"已选 {len(row['items'])}/{len(TASK_OPTIONS[name])}" if row["items"] else "未选子项"
            self.status[name].configure(text=label,fg=MUTED)

    def lock(self,value):
        self.locked = value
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
