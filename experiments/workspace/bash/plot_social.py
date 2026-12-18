"""Static forest plot for the main populations, built from the exported estimates only."""
from xml.etree import ElementTree as ET
from summarize_social import OUT, read


def render():
    data = {r["panel"]:r for r in read("overview")}
    root = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", viewBox="0 0 980 370",
                      width="980", height="370", role="img")
    ET.SubElement(root,"title").text = "工作区与纯文本的正确率或胜率差，按题目或开局重抽"
    ET.SubElement(root,"desc").text = "HiddenBench 两轮持平，15 轮和 Avalon 的点估计换种子后都改变方向。"

    def draw(tag, **attrs):
        return ET.SubElement(root, tag, {k.replace("_","-"):str(v) for k,v in attrs.items()})

    def label(x,y,s,size=15,color="#26384b",weight=400,align="start"):
        draw("text", x=x,y=y,fill=color,font_size=size,font_weight=weight,text_anchor=align,
             font_family="Segoe UI, Microsoft YaHei, Noto Sans CJK SC, sans-serif").text = s

    def pos(x):
        return 506 + 17*float(x)

    draw("rect", width=980,height=370,fill="#ffffff",rx=10)
    label(25,34,"开放工作区后，成员答对或好人获胜的概率变了多少？",21,weight=650)
    label(25,59,"C 减 A  ·  单位为百分点  ·  横线为按题目或开局重抽的 95% 区间",14,"#546779")
    for y in (111,161,261):
        draw("rect", x=15,y=y,width=950,height=47,fill="#f3f6f9",rx=4)
    for v in (-12,-6,0,6,12):
        x = pos(v)
        draw("line",x1=x,y1=103,x2=x,y2=352,stroke="#7d8d9e" if not v else "#dfe6eb",
             stroke_width=1.6 if not v else 1)
        label(x,94,f"{v:+d}" if v else "0",14,"#546779",align="middle")
    for x,s in ((25,"任务"),(177,"种子"),(753,"差值"),(832,"95% 区间")):
        label(x,94,s,14,"#546779",600)
    groups = [("hb2","HiddenBench 2 轮","0–3"),("hb15_initial","HiddenBench 15 轮","0–3"),
              ("hb15_fresh","HiddenBench 15 轮","4–7"),("av_initial","Avalon","0–3"),
              ("av_fresh","Avalon","4–15")]
    for i,(key,name,seed) in enumerate(groups):
        r = data[key]
        y = 134+i*50
        color = "#00756b" if "fresh" in key else "#405b92"
        label(25,y+5,name,15,weight=550)
        label(177,y+5,seed+("  复测" if "fresh" in key else ""),15,color,550)
        lo,mid,hi = map(float,(r["lo"],r["delta_pp"],r["hi"]))
        draw("line",x1=pos(lo),y1=y,x2=pos(hi),y2=y,stroke=color,stroke_width=3)
        for v in (lo,hi):
            draw("line",x1=pos(v),y1=y-6,x2=pos(v),y2=y+6,stroke=color,stroke_width=2)
        draw("circle",cx=pos(mid),cy=y,r=6,fill=color,stroke="white",stroke_width=1.5)
        label(753,y+5,f"{mid:+.2f}" if mid else "0.00",15,color,650)
        label(832,y+5,f"[{lo:+.2f}, {hi:+.2f}]",15)
    ET.indent(root)
    ET.ElementTree(root).write(OUT/"paired_intervals.svg",encoding="utf-8",xml_declaration=True)


if __name__ == "__main__":
    render()
