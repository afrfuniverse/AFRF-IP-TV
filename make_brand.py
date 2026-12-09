from pathlib import Path
import os
from PIL import Image, ImageDraw, ImageFont
root = Path(__file__).resolve().parent
dest = root / "res" / "drawable-xhdpi"
dest.mkdir(parents=True, exist_ok=True)
out = root / "artwork"
out.mkdir(parents=True, exist_ok=True)
S=4
forest="#101914"
panel="#1b2a20"
gold="#f8d993"
cream="#fff6df"
muted="#b7c5ae"
fontdir=Path(os.environ["WINDIR"]) / "Fonts"
def typeface(name,size,scale=S):
    return ImageFont.truetype(str(fontdir/name),size*scale)
def screen(draw, at, unit):
    x,y=at
    def pt(a,b):return x+int(a*unit),y+int(b*unit)
    w=max(1,int(3.0*unit))
    draw.rounded_rectangle([pt(0,1),pt(84,59)],radius=int(12*unit),outline=gold,width=w)
    draw.line([pt(42,60),pt(42,68)],fill=gold,width=w)
    draw.line([pt(29,68),pt(55,68)],fill=gold,width=w)
    for coords,color in (
        ([(19,43),(19,28),(27,26),(27,43)],muted),
        ([(31,43),(31,18),(42,14),(42,43)],cream),
        ([(45,43),(45,26),(54,29),(54,43)],muted),
    ):
        draw.polygon([pt(a,b) for a,b in coords],fill=color)
    draw.polygon([pt(62,28),pt(70,34),pt(62,40)],fill=gold)
    draw.line([pt(16,45),pt(70,45)],fill=gold,width=max(1,int(unit)))
app=Image.new("RGBA",(160*S,160*S),(0,0,0,0))
d=ImageDraw.Draw(app)
d.rounded_rectangle((1*S,1*S,159*S,159*S),radius=31*S,fill=forest)
d.rounded_rectangle((9*S,9*S,151*S,151*S),radius=25*S,outline="#47624e",width=2*S)
screen(d,(38*S,27*S),S)
d.text((80*S,123*S),"TV",font=typeface("segoeuib.ttf",22),fill=gold,anchor="mm")
app.resize((160,160),Image.Resampling.LANCZOS).save(dest/"tv_icon.png")
app.save(out/"AFRF-IP-TV-Icon.png")
banner=Image.new("RGB",(320*S,180*S),forest)
d=ImageDraw.Draw(banner)
for width,color in ((103,"#202e24"),(92,"#26392c")):
    d.polygon([(0,0),(width*S,0),((width+30)*S,180*S),(0,180*S)],fill=color)
d.rounded_rectangle((5*S,5*S,314*S,174*S),radius=16*S,outline="#48634f",width=S)
screen(d,(24*S,64*S),.8*S)
d.text((118*S,43*S),"AFRF IP TV",font=typeface("georgia.ttf",30),fill=cream)
d.text((120*S,83*S),"HOTEL  IPTV",font=typeface("segoeuib.ttf",17),fill=gold)
d.line([(120*S,110*S),(282*S,110*S)],fill="#688574",width=S)
d.text((120*S,121*S),"Live TV",font=typeface("segoeui.ttf",15),fill=muted)
banner.resize((320,180),Image.Resampling.LANCZOS).save(dest/"tv_banner.png")
banner.save(out/"AFRF-IP-TV-Banner.png")
