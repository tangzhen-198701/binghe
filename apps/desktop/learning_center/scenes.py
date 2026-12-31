"""Private, opt-in labels. Controls are descriptive only and never leave the review ledger."""
from collections import Counter
import sqlite3
import tkinter as tk
from tkinter import messagebox, ttk

from gui_agent.scene_catalog import OPERATIONS, SPLITS
from .style import BG, BLUE, INK, LIGHT, MINT, SUB, button, choice, font, panels, text
from .viewer import Viewer


STATUS = {"pending":"待审核", "train":"训练", "val":"验证", "rejected":"已排除"}


def display(item):
    return "未命名" if item.label=="unknown" else item.label.split(":",1)[1]


def _list(panel, height, callback):
    holder = tk.Frame(panel,bg="white")
    holder.pack(fill="both",expand=True,padx=12,pady=6)
    rows = tk.Listbox(holder,height=height,width=10,exportselection=False,bd=0,highlightthickness=0,
                      selectbackground=LIGHT,selectforeground=BLUE,font=font(13),fg=INK,activestyle="none")
    scroll = ttk.Scrollbar(holder,command=rows.yview)
    rows.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right",fill="y")
    rows.pack(fill="both",expand=True)
    rows.bind("<<ListboxSelect>>",lambda _:callback())
    return rows


class ScenePage(tk.Frame):
    def __init__(self,parent,app):
        super().__init__(parent,bg=BG)
        self.app = app
        self.session = app.session
        self.rows = []
        self.item = self.catalog = None
        left,middle,right = panels(self,255,284)
        text(left,"自定义场景",18,bold=True).pack(fill="x",padx=14,pady=(14,6))
        self.summary = text(left,size=13,color=SUB)
        self.summary.pack(fill="x",padx=14,pady=3)
        self.filter = choice(left,["全部场景"])
        self.filter.pack(fill="x",padx=12,pady=4)
        self.filter.bind("<<ComboboxSelected>>",lambda _:self.refresh())
        self.listing = _list(left,4,self.select)
        self.hint = text(left,size=13,color=SUB,wraplength=224)
        self.hint.pack(fill="x",padx=14,pady=6)
        button(left,"去影子观察添加",lambda:app.show("shadow")).pack(fill="x",padx=12,pady=4)
        self.try_one = button(left,"用候选试识别待审图",self.predict)
        self.try_one.pack(fill="x",padx=12,pady=3)
        self.freeze = button(left,"冻结合并样本并去训练",self.combine,True)
        self.freeze.pack(fill="x",padx=12,pady=(4,13))

        self.title = text(middle,"脱敏预览",16,bold=True)
        self.title.pack(fill="x",padx=14,pady=12)
        self.viewer = Viewer(middle,on_box=self.mark)
        self.viewer.pack(fill="both",expand=True,padx=10)
        self.caption = text(middle,size=13,color=MINT,anchor="center")
        self.caption.pack(fill="x",pady=10)

        text(right,"标注与审核",17,bold=True).pack(fill="x",padx=14,pady=(12,5))
        row = tk.Frame(right,bg="white")
        row.pack(fill="x",padx=12,pady=4)
        text(row,"场景名",13).pack(side="left",padx=(0,6))
        self.name = ttk.Entry(row,font=font(),width=10)
        self.name.pack(fill="x",expand=True,side="left",ipady=3)
        text(right,"在图中拖框后填写控件名，按操作顺序添加。仅作示教记录。",12,
             color=SUB,wraplength=250).pack(fill="x",padx=12,pady=(6,2))
        row = tk.Frame(right,bg="white")
        row.pack(fill="x",padx=12,pady=4)
        self.control = ttk.Entry(row,font=font(),width=9)
        self.control.pack(side="left",fill="x",expand=True,ipady=3)
        self.operation = choice(row,OPERATIONS)
        self.operation.configure(width=5)
        self.operation.pack(side="right",padx=(6,0))
        row = tk.Frame(right,bg="white")
        row.pack(fill="x",padx=12)
        for title,fn in (("添加框选",self.add_mark),("移除选中",self.remove_mark)):
            button(row,title,fn).pack(side="left",fill="x",expand=True,padx=1)
        self.marks_list = _list(right,2,self.view_mark)
        self.audit = text(right,size=12,color=SUB,wraplength=248)
        self.audit.pack(fill="x",padx=12,pady=3)
        self.split = choice(right,["用于训练","留作验证"])
        self.split.pack(fill="x",padx=12,pady=4)
        self.approve = button(right,"通过并授权本地使用",self.approve_item,True)
        self.approve.pack(fill="x",padx=12,pady=3)
        row = tk.Frame(right,bg="white")
        row.pack(fill="x",padx=12,pady=(3,12))
        self.revise = button(row,"保存为待审",lambda:self.save("pending"))
        self.reject = button(row,"排除样本",lambda:self.save("rejected"))
        for b in (self.revise,self.reject):
            b.pack(side="left",fill="x",expand=True,padx=1)

    def refresh(self,keep=None,reset=False):
        self.catalog = self.session.teaching.scenes if self.session.grant else None
        items = self.catalog.items() if self.catalog else []
        names = ["全部场景"]+sorted({display(i) for i in items})
        current = self.filter.get()
        self.filter.configure(values=names)
        self.filter.current(names.index(current) if not reset and current in names else 0)
        self.rows = [i for i in items if not self.filter.current() or display(i)==self.filter.get()]
        self.summary.configure(text=f"{len(names)-1} 种场景    {len(items)} 张    待审 {sum(i.status=='pending' for i in items)}")
        counts = Counter(i.status for i in self.rows)
        self.hint.configure(text=f"训练 {counts['train']} 张   验证 {counts['val']} 张\n每类需不同批次的训练图与验证图。"
                            if items else "到「影子观察」勾选发现新场景，命名后保存脱敏图。旧图缺少批次时请重新回放。")
        self.freeze.configure(state="normal" if any(i.status in SPLITS for i in items) else "disabled")
        self.listing.delete(0,"end")
        selected = 0
        for index,i in enumerate(self.rows):
            self.listing.insert("end",f"{STATUS[i.status]:　<3}  {display(i)}   ·   {i.source[:5]}")
            if i.digest==keep:
                selected = index
        if self.rows:
            self.listing.selection_set(selected)
            self.listing.see(selected)
        self.select()

    def select(self):
        selected = self.listing.curselection()
        self.item = self.rows[selected[0]] if selected else None
        self.try_one.configure(state="normal" if self.item and self.item.status=="pending" else "disabled")
        self.box = None
        self.viewer.clear()
        self.control.delete(0,"end")
        self.name.delete(0,"end")
        self.marks = []
        self.marks_list.delete(0,"end")
        for b in (self.approve,self.reject,self.revise):
            b.configure(state="normal" if self.item else "disabled")
        if not self.item:
            self.title.config(text="尚无自定义场景" if self.catalog else "请先授权本地采集")
            self.caption.config(text="这里仅显示已保存的脱敏图")
            self.audit.config(text="")
            self.png = None
            return
        i = self.item
        self.png = self.catalog.image(i)
        self.viewer.show(self.png)
        self.title.config(text=f"{display(i)}   /   {STATUS[i.status]}   ·   第 {i.revision} 版")
        self.caption.config(text="可选框选控件，或直接审核场景")
        if i.label!="unknown":
            self.name.insert(0,display(i))
        self.marks = list(i.marks)
        self.draw_marks()
        classes = Counter(r.status for r in self.rows if r.label==i.label)
        history = self.catalog.history(i)
        self.audit.config(text=f"本类训练 {classes['train']} 张   验证 {classes['val']} 张\n最近审核  "+
                          " → ".join(STATUS[r.status] for r in reversed(history[:3])))
        prev = next((r.status for r in self.catalog.items() if r.source==i.source and r.status in SPLITS),None)
        self.split.current(SPLITS.index(prev) if prev else int(classes["train"]>0 and not classes["val"]))

    def mark(self,box):
        self.box = box
        self.caption.config(text="填写右侧控件名并点击「添加框选」")

    def draw_marks(self):
        self.marks_list.delete(0,"end")
        for index,(name,operation,_) in enumerate(self.marks,1):
            self.marks_list.insert("end",f"{index}   {operation}   {name}")

    def view_mark(self):
        idx = self.marks_list.curselection()
        if idx:
            self.box = None
            self.viewer.show(self.png,box=self.marks[idx[0]][2])

    def add_mark(self):
        name = self.control.get().strip()
        if not self.item or not self.box or not self.catalog.media.valid_scene_name("自定义:"+name):
            self.app.status("请先拖框，并输入 2 至 16 个汉字或英文字母作为非敏感控件名。")
            return
        if len(self.marks)>=16:
            self.app.status("一张图最多保留 16 个控件。")
            return
        self.marks.append((name,self.operation.get(),self.box))
        self.box = None
        self.control.delete(0,"end")
        self.draw_marks()
        self.marks_list.selection_set("end")
        self.marks_list.see("end")
        self.view_mark()
        self.caption.config(text="尚未保存，请通过审核或保存为待审")

    def remove_mark(self):
        idx = self.marks_list.curselection()
        if idx:
            self.marks.pop(idx[0])
            self.box = None
            self.viewer.show(self.png)
            self.draw_marks()

    def approve_item(self):
        self.save(SPLITS[self.split.current()])

    def save(self,status):
        item = self.item
        if not item:
            return
        label = "自定义:"+self.name.get().strip()
        if label=="自定义:" and item.label=="unknown" and status=="rejected":
            label = "unknown"
        if self.box or self.control.get().strip():
            self.app.status("请先完成控件标注，或重新选择该图以取消未完成的框选。")
            return
        if (label,status,tuple(self.marks))==(item.label,item.status,item.marks):
            self.app.status("内容没有变化，已保留当前版本。")
            return
        warn = "修订会使使用此图的快照和候选模型失效。\n" if item.status in SPLITS else ""
        if status in SPLITS:
            warn += f"已确认此图脱敏且有权用于本档案的本地{STATUS[status]}？\n不上传、不自动训练、不执行标注操作。"
        if warn and not messagebox.askyesno("审核自定义场景",warn,parent=self.app.root,default="no"):
            return
        try:
            self.catalog.review(item,status,label=label,marks=tuple(self.marks),confirmed=status in SPLITS)
            if self.session.snapshot and not self.session.snapshot.exists():
                self.session.snapshot = self.session.store.latest_snapshot(self.session.grant)
            self.refresh(keep=item.digest,reset=label!=item.label)
            self.app.status("审核已保存。补齐独立验证样本后可冻结合并样本。")
        except (ValueError,OSError,sqlite3.Error) as exc:
            self.app.status(str(exc) if isinstance(exc,ValueError) else "审核未完成，请检查学习库。")

    def predict(self):
        item = self.item
        if not item or item.status!="pending":
            return
        if not messagebox.askyesno("单张试识别","确认图片已脱敏，并允许本档案最新候选只读识别本图？"
                                   "请先保存要保留的编辑。不会改标或加入训练。",parent=self.app.root,default="no"):
            return
        self.app.show("lab")
        if not self.app.lab.models:
            self.app.status("此档案尚无有效候选。请先训练模型。")
            return
        self.app.lab.start(pending=item)

    def combine(self):
        if not messagebox.askyesno("冻结合并样本","合并本档案所有已授权的新场景和已通过的模拟样本？"
                                    "仅导出本地分类快照，保留旧模型。",parent=self.app.root,default="no"):
            return
        try:
            self.session.freeze_scenes()
        except (ValueError,OSError,sqlite3.Error) as exc:
            self.app.status(str(exc) if isinstance(exc,ValueError) else "冻结失败，请核对学习库和图片。")
            return
        self.app.show("training")
        self.app.status("合并快照已生成。核对样本数后点击「开始训练」。")
