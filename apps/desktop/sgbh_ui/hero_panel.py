"""Account-scoped cultivation editor. No game input until a separate scan starts."""
from copy import deepcopy
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

from account_pool import ROOT, load_settings, profile, turn, turn_log
from game_packs.sgbh.policies.gameplay import load_rules
from game_packs.sgbh.tasks.hero.hero_plan import MODE_LABELS, exchange_eligible, load, read_plan, save_plan


class HeroPanel:
    def __init__(self,app):
        self.app=app
        self.window=w=tk.Toplevel(app.win)
        w.withdraw()
        w.title("武将培养")
        w.protocol("WM_DELETE_WINDOW", self.close)
        self.key=self.drag=None
        self.scanning=False
        self.dirty=False
        box=ttk.Frame(w,padding=16)
        box.pack(fill="both",expand=True)

        def row():
            bar=ttk.Frame(box)
            bar.pack(fill="x",pady=4)
            return bar

        def button(bar,label,cmd):
            b=ttk.Button(bar,text=label,command=cmd)
            b.pack(side="left",padx=3)
            return b

        bar=row()
        self.accounts=ttk.Combobox(bar,width=22,state="readonly")
        self.accounts.pack(side="left")
        self.accounts.bind("<<ComboboxSelected>>",lambda e:self.show(self.keys[self.accounts.current()]))
        self.scan_button=button(bar,"扫描武将",self.scan)
        self.stop_button=button(bar,"停止扫描",self.app.stop.set)
        self.stop_button.configure(state="disabled")
        self.meta=ttk.Label(bar)
        self.meta.pack(side="right")
        bar=row()
        self.choice=tk.StringVar(w,"level")
        for key,label in MODE_LABELS.items():
            ttk.Radiobutton(bar,text=label+"顺序",value=key,variable=self.choice,
                            command=self.draw).pack(side="left",padx=6)
        self.wait=tk.BooleanVar(w)
        ttk.Checkbutton(bar,text="材料不足时等待下轮（取消后继续下一位）",variable=self.wait,
                        command=self.change_wait).pack(side="right")
        ttk.Label(box,text="四份顺序独立保存。双击加入或移出，拖动已加入的武将调整顺序。空名单不执行，识别异常时暂停培养。").pack(anchor="w",pady=5)
        area=ttk.Frame(box)
        area.pack(fill="both",expand=True)
        ttk.Style(w).configure("Hero.Treeview",rowheight=38)
        cols=("rank","tier","level","power","stars","shards","stock","limit","exchange")
        self.table=t=ttk.Treeview(area,columns=cols,style="Hero.Treeview",selectmode="browse",height=9)
        for col,label,width in zip(("#0",)+cols,
                ("武将","顺序","品质","等级","战力","星级","专属","通用","目标","允许兑换"),
                (158,55,65,55,92,83,85,58,72,80)):
            t.heading(col,text=label)
            t.column(col,width=width,anchor="w" if col=="#0" else "center")
        scroll=ttk.Scrollbar(area,command=t.yview)
        t.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        t.pack(fill="both",expand=True)
        t.tag_configure("off",foreground="#687787")
        t.bind("<Double-1>",lambda e:self.toggle(t.identify_row(e.y)))
        t.bind("<ButtonPress-1>",self.start_drag)
        t.bind("<ButtonRelease-1>",self.drop)
        bar=row()
        button(bar,"加入 / 移出",lambda:self.toggle(t.focus()))
        button(bar,"上移",lambda:self.move(-1))
        button(bar,"下移",lambda:self.move(1))
        self.target=button(bar,"设置目标",self.limit)
        self.exchange=button(bar,"切换兑换授权",self.toggle_exchange)
        self.reserve_row=bar=row()
        ttk.Label(bar,text="通用碎片最低保留").pack(side="left")
        self.reserve={}
        for tier,label in (("传奇","传奇"),("史诗","史诗"),("精英","稀有（精英）")):
            ttk.Label(bar,text=label).pack(side="left",padx=6)
            var=self.reserve[tier]=tk.StringVar(w)
            var.trace_add("write",self.changed)
            ttk.Entry(bar,width=6,textvariable=var).pack(side="left")
        self.rules=load_rules()
        self.auto_exchange=self.rules.hero_exchange_default and self.rules.guided_star_exchange
        self.hint=ttk.Label(box)
        self.hint.pack(anchor="w")
        bar=row()
        button(bar,"保存方案",self.save)
        self.status=ttk.Label(bar,wraplength=630)
        self.status.pack(side="left",padx=6)
        w.after(2000,self.refresh)

    def cache_time(self):
        try:
            return (self.folder/"heroes.json").stat().st_mtime_ns
        except OSError:
            return None

    def refresh(self):
        try:
            if self.key and self.window.winfo_viewable() and not self.scanning and not self.dirty:
                if self.cache_time()!=self.loaded_at:
                    self.show(self.key,focus=False)
        finally:
            self.window.after(2000,self.refresh)

    def changed(self,*_):
        self.dirty=True
        self.status.configure(text="有未保存的修改")

    def discard(self):
        return not self.dirty or messagebox.askyesno("武将培养","放弃未保存的修改？",parent=self.window)

    def close(self):
        if self.discard():
            self.key=None
            self.dirty=False
            self.window.withdraw()

    def show(self,key=None,*,focus=True):
        accounts,_=load_settings()
        self.keys=list(accounts)
        self.accounts.configure(values=[f"{k} · {v}" for k,v in accounts.items()])
        key=key or self.key or self.keys[0]
        if self.key!=key and not self.discard():
            self.accounts.current(self.keys.index(self.key))
            return False
        if key!=self.key or not self.dirty:
            folder=ROOT/"profiles"/"accounts"/key
            try:
                plan=read_plan(folder)
                data=load(folder/"heroes.json",{"heroes":[]})
            except (OSError,ValueError) as exc:
                if self.key:
                    self.accounts.current(self.keys.index(self.key))
                messagebox.showerror("武将资料读取失败",str(exc),parent=self.window)
                return False
            self.key,self.folder,self.plan=key,folder,plan
            self.loaded_at=self.cache_time()
            self.rows={h["id"]:h for h in data["heroes"]}
            self.time=data.get("time","未扫描")
            for tier,var in self.reserve.items():
                var.set(plan["reserve"][tier])
            self.dirty=False
            self.draw()
            self.status.configure(text="已读取本地名单" if self.rows else "请先登录核对角色，关掉游戏窗口后扫描武将")
        self.accounts.current(self.keys.index(key))
        if focus:
            self.window.deiconify()
            self.window.lift()
        return True

    def draw(self,select=None):
        mode=self.choice.get()
        star=mode=="star"
        self.exchange.configure(state="normal" if star else "disabled")
        gear = mode in ("enhance","forge")
        self.target.configure(state="disabled" if gear else "normal")
        self.table.configure(displaycolumns=("rank","tier","level","power","stars") if gear else "#all")
        if gear:
            self.reserve_row.pack_forget()
            hint = ("仅强化本名单武将的普通穿戴部位，自动填充含史诗或传奇装备时取消。"
                    if mode == "enhance" else f"仅锻造本名单武将的传奇装备，锻造石至少保留 {self.rules.forge_stone_reserve}。")
            if not getattr(self.rules,"allow_equipment_"+mode):
                hint = "玩法规则已关闭" + MODE_LABELS[mode] + "。"
        else:
            self.reserve_row.pack(fill="x",pady=4,before=self.hint)
            default="开启" if self.auto_exchange else "关闭"
            hint=f"新增升星武将默认{default}兑换，仅补当前一格。赵云和吕布禁止兑换。"
        self.hint.configure(text=hint+"保存后下一轮生效。")
        self.wait.set(self.plan["wait_"+mode])
        ids=self.plan[mode]
        self.meta.configure(text=f"{len(self.rows)} 位 · {self.time} · 方案 V{self.plan['version']}")
        t=self.table
        t.delete(*t.get_children())
        self.images=[]
        for uid in ids+[i for i in self.rows if i not in ids]:
            if uid not in self.rows:
                t.insert("","end",iid=uid,text="身份缺失 · 请重新扫描")
                continue
            h=self.rows[uid]
            img=tk.PhotoImage(master=t,data=h["avatar"]).subsample(2)
            self.images.append(img)
            progress=h["progress"]
            value=self.plan.get(mode+"s",{}).get(uid)
            stock=h["stock"]
            values=(ids.index(uid)+1 if uid in ids else "—",h["tier"],h["level"],h["power"] or "—",
                    f"{progress//5}星{progress%5}格","/".join(map(str,h["shards"])) if h["shards"] else "—",
                    "—" if stock is None else stock,str(value)+("星" if star else "级") if value else "随任务",
                    ("是" if uid in self.plan["exchange"] else "否") if star else "—")
            t.insert("","end",iid=uid,text=" "+h["name"],image=img,values=values,tags=() if uid in ids else ("off",))
        if select and t.exists(select):
            t.focus(select)
            t.selection_set(select)
            t.see(select)

    def change_wait(self):
        self.plan["wait_"+self.choice.get()]=self.wait.get()
        self.changed()

    def toggle(self,uid):
        if not uid:
            return
        mode=self.choice.get()
        ids=self.plan[mode]
        if uid in ids:
            ids.remove(uid)
            self.plan.get(mode+"s",{}).pop(uid,None)
            if mode=="star" and uid in self.plan["exchange"]:
                self.plan["exchange"].remove(uid)
        elif self.rows[uid]["name"].startswith("待核对"):
            self.status.configure(text="姓名尚未核实，请重新扫描")
            return
        else:
            ids.append(uid)
            if mode=="star" and self.auto_exchange and exchange_eligible(self.rows[uid]["name"]):
                self.plan["exchange"].append(uid)
        self.changed()
        self.draw(uid)

    def start_drag(self,event):
        self.drag=self.table.identify_row(event.y)

    def drop(self,event):
        uid=self.drag
        self.drag=None
        other=self.table.identify_row(event.y)
        ids=self.plan[self.choice.get()]
        if uid in ids and other in ids and uid!=other:
            self.reorder(uid,ids.index(other))

    def move(self,step):
        uid=self.table.focus()
        ids=self.plan[self.choice.get()]
        if uid in ids:
            self.reorder(uid,ids.index(uid)+step)

    def reorder(self,uid,index):
        ids=self.plan[self.choice.get()]
        if 0<=index<len(ids):
            ids.remove(uid)
            ids.insert(index,uid)
            self.changed()
            self.draw(uid)

    def limit(self):
        mode=self.choice.get()
        if mode not in ("level","star"):
            return
        uid=self.table.focus()
        if uid not in self.plan[mode]:
            self.status.configure(text="请先将武将加入当前顺序")
            return
        targets=self.plan[mode+"s"]
        n=simpledialog.askinteger("设置目标","目标"+("星级" if mode=="star" else "等级")+"，填 0 跟随任务",
                    initialvalue=targets.get(uid,0),minvalue=0,maxvalue=5 if mode=="star" else 99,parent=self.window)
        if n is not None:
            if n:
                targets[uid]=n
            else:
                targets.pop(uid,None)
            self.changed()
            self.draw(uid)

    def toggle_exchange(self):
        uid=self.table.focus()
        ids=self.plan["exchange"]
        if uid in ids:
            ids.remove(uid)
        elif (self.rules.guided_star_exchange and uid in self.plan["star"] and uid in self.rows
              and exchange_eligible(self.rows[uid]["name"])):
            ids.append(uid)
        else:
            self.status.configure(text="请选已加入升星顺序且允许兑换的武将，待核对姓名不开放兑换")
            return
        self.changed()
        self.draw(uid)

    def save(self):
        try:
            draft=deepcopy(self.plan)
            draft["reserve"]={k:int(v.get()) for k,v in self.reserve.items()}
            self.plan=save_plan(self.folder,draft)
        except (OSError,ValueError) as exc:
            messagebox.showerror("未保存，请检查方案和保留数量",str(exc),parent=self.window)
            return
        self.dirty=False
        self.draw()
        self.status.configure(text=f"{self.key} · 方案 V{self.plan['version']} 已保存，下一轮生效")

    def scan(self):
        self.app.idle()
        if self.dirty or self.scanning:
            self.status.configure(text="请先保存方案，或等待当前扫描完成")
            return
        key=self.key
        if not (profile(key)/"Default").is_dir():
            self.status.configure(text="请先登录当前账号并核对角色")
            return
        policy=load_rules().for_task({})
        job=dict(policy=repr(policy),overrides={},headless=False,preview=False,hero_scan=True)
        messages=queue.Queue()
        label=load_settings()[0][key]
        self.app.stop.clear()
        self.app.set_running(True)
        self.scanning=True
        self.scan_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.status.configure(text=f"{key} · 正在扫描，不消耗资源")
        def run():
            result="扫描完成"
            try:
                with turn_log(key,label,lambda k,s:messages.put(s)) as emit:
                    turn(key,self.app.stop,1200,job,emit)
                if self.app.stop.is_set():
                    result="已停止扫描"
            except Exception as exc:
                result="扫描失败 · "+str(exc)
            finally:
                messages.put((result,))
        def tick():
            while not messages.empty():
                msg=messages.get_nowait()
                done=isinstance(msg,tuple)
                line=msg[0] if done else msg
                self.app.events.put(f"[{key}] {line}")
                if done:
                    self.scanning=False
                    self.app.set_running(False)
                    self.scan_button.configure(state="normal")
                    self.stop_button.configure(state="disabled")
                    if key==self.key and not self.dirty:
                        self.show(key)
                    self.status.configure(text=f"{key} · {line}")
                    return
                if self.key==key:
                    self.status.configure(text=line)
            self.window.after(150,tick)
        threading.Thread(target=run,daemon=True).start()
        tick()
