"""Run after framing.py for all four shots. Generate an editor's contact report.
Uses the same time-based portrait gate as web/stage.js, at full portrait crop.
"""
import csv,json,os
from pathlib import Path
q=Path(os.getenv("QA","."))
o=Path(os.getenv("REPORTS","."))
def clip(n):return max(0,min(1,n))
def ramp(a,b,i):
    z=clip((i-a)/(b-a))
    return z*z*(3-2*z)
def crop(frame,side):
    f=frame-51
    aim=6;wide=1
    if frame<170:
        wide=ramp(75,113,f)
        aim=7*ramp(2,11,f)*(1-ramp(13,29,f))-9*ramp(67,94,f)+15*ramp(94,115,f)
    elif frame<300:
        f-=119
        wide=1-ramp(10,34,f)
        aim=6+10*ramp(10,32,f)-16*ramp(64,96,f)
    elif frame>=378:wide=aim=0
    width=.5625/(1.06-.28*wide)
    pan=.5+aim*side*.01
    return (1-width)*pan,width
rows=[]
for i,bay in enumerate(('fern','luna','atlas','iris')):
    path=q/('framing-'+bay+'.csv')
    if not path.exists():raise FileNotFoundError(path)
    data=list(csv.DictReader(path.open()))
    # Projected support and mouth references must meet at the loop seams.
    byframe={int(r['frame']):[float(v) for k,v in r.items() if k!='frame'] for r in data}
    for branch in ((169,300,347,348),(299,378,413)):
        for frame in branch[1:]:
            assert max(abs(a-b) for a,b in zip(byframe[branch[0]],byframe[frame]))<.0001, (bay,frame)
    print(bay,'frames',len(data))
    stats={key:[] for key in ['eye','toe','book','y-ears','y-foot']}
    err=[]
    for x in data:
        frame=int(x.pop('frame'))
        x={k:float(v)for k,v in x.items()}
        cut,w=crop(frame,1 if i%2 else -1)
        for k in ['eye','toe','book']:
            if k=='book' and (frame<166 or 300<=frame<378): continue
            stats[k].append((min((x[k+'_x0']-cut)/w,1-(x[k+'_x1']-cut)/w),frame))
        stats['y-ears'].append((x['eye_y0'],frame))
        stats['y-foot'].append((1-x['toe_y1'],frame))
        if x['lip_mm']>=0:err.append(x['lip_mm'])
    for k,a in stats.items():
        m,f=min(a)
        print(k,round(m,3),f,end='; ')
    print('grip',len(err),max(err))
    rows.append([bay,len(data),len(err),max(err),*(round(100*min(a)[0],2)for a in stats.values())])
if len(rows)==4:
    with (o/'书廊动作版-镜头复查.csv').open('w',encoding='utf-8-sig',newline='')as f:
        w=csv.writer(f)
        w.writerow(['路线','检查帧数','叼书帧数','口部与书脊定位点最大偏差(mm)','竖屏眼部最小水平留白(%)','竖屏脚尖最小水平留白(%)','竖屏取书时书边最小水平留白(%)','眼部最小上方留白(%)','脚尖最小下方留白(%)'])
        w.writerows(rows)
paws=json.loads((q/'paws.json').read_text())
with (o/'书廊动作版-足底复查.csv').open('w',encoding='utf-8-sig',newline='') as file:
    w=csv.writer(file)
    w.writerow(['书架','足部控制器','支撑起帧','结束帧','首尾位移(mm)','相对支撑面最大偏差(mm)','区间内任两采样帧最大水平位移(mm)'])
    for bay,points in paws.items():
        assert len(points)>24
        assert all(p['span_mm']<.85 for p in points), bay
        assert any(p['start']>217 for p in points), bay
        for p in points:
            w.writerow([bay,*[p[n] for n in ('control','start','end','drift','max_abs_z','span_mm')]])
        print(bay,'support phases',len(points),'max travel (mm)',max(p['span_mm'] for p in points))
for bay,count,grips,error,eyes,toes,book,top,bottom in rows:
    if count!=363 or grips!=121 or error>.01 or min(eyes,toes,book,top,bottom)<4:
        raise ValueError('Check framing and book contact for '+bay)
