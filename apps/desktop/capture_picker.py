"""Isolated screenshot selection. No device or Maa libraries are loaded here."""
import argparse
import json
from pathlib import Path
import tkinter as tk
from PIL import Image, ImageTk


def box(start, end, scale, width, height):
    left, right = sorted(max(0, min(width, round(x / scale))) for x in (start[0], end[0]))
    top, bottom = sorted(max(0, min(height, round(y / scale))) for y in (start[1], end[1]))
    return [left, top, right-left, bottom-top] if right-left >= 4 and bottom-top >= 4 else None


def pick(image_path, title, simulate=False):
    root = tk.Tk()
    root.title('按住左键拖动框选 · '+title+' · Esc 取消')
    image = Image.open(image_path).convert('RGB')
    w,h=image.size
    scale=min(1,root.winfo_screenwidth()*.85/w,root.winfo_screenheight()*.75/h)
    photo=ImageTk.PhotoImage(image.resize((int(w*scale),int(h*scale))))
    canvas=tk.Canvas(root,width=photo.width(),height=photo.height(),highlightthickness=0)
    canvas.pack()
    canvas.create_image(0,0,image=photo,anchor='nw')
    rect=canvas.create_rectangle(0,0,0,0,outline='red',width=2)
    start=[]
    result=[]
    def down(event): start[:]=[event.x,event.y]
    def move(event):
        if start: canvas.coords(rect,*start,event.x,event.y)
    def up(event):
        if not start: return
        area=box(start,(event.x,event.y),scale,w,h)
        if area is None:
            root.title('请按住左键拖动出矩形，单击不选取 · Esc 取消')
            return
        result.extend(area)
        root.destroy()
    canvas.bind('<ButtonPress-1>',down)
    canvas.bind('<B1-Motion>',move)
    canvas.bind('<ButtonRelease-1>',up)
    root.bind('<Escape>',lambda e:root.destroy())
    if simulate:
        def exercise():
            if not canvas.winfo_ismapped():
                root.after(50, exercise)
                return
            canvas.event_generate('<ButtonPress-1>',x=10,y=10)
            canvas.event_generate('<ButtonRelease-1>',x=10,y=10)
            assert root.winfo_exists()
            canvas.event_generate('<ButtonPress-1>',x=10,y=10)
            canvas.event_generate('<B1-Motion>',x=40,y=40)
            canvas.event_generate('<ButtonRelease-1>',x=40,y=40)
        root.after(100,exercise)
    root.mainloop()
    return result or None


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('image')
    parser.add_argument('result')
    parser.add_argument('title')
    parser.add_argument('--simulate',action='store_true')
    args=parser.parse_args()
    Path(args.result).write_text(json.dumps(pick(args.image,args.title,args.simulate)),encoding='utf8')
