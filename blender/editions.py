"""Spine location, take-off height, binding and trim for each bay."""
import os
from math import pi,sin,cos
from types import SimpleNamespace
# index, side, distance, height, bounds, cover, cases, rug, border, daylight, frame, aperture
bays={
    'fern':(0,-1,2.64,.383,4,'154535','234938','244638','658657','fff4c6','805629',.942),
    'luna':(1,1,3.66,.419,5,'7c1a24','155047','16423c','28685f','ffdea2','135345',1),
    'atlas':(2,-1,4.67,.475,6,'1b3c5a','153653','272a42','49648a','d5ebff','365574',1.095),
    'iris':(3,1,5.24,.52,7,'54213d','583044','532232','a05250','ffce8b','724235',.91)
}
route=os.environ.get('BAY','luna')
idx,side,distance,height,strides,cloth,cases,carpet,trim,window,frame,width=bays[route]
def dies(t,arc,original):
    if route=='luna':return original(t)
    t.frame(72,114,2.8,2);t.frame(72,114,1.75);t.frame(66,108,1)
    for s in [-1,1]:
        for u in [-1,1]:
            t.star(s*57,u*99,5.6)
            t.sprig(s*55,u*96,-s*24,0,4)
            t.sprig(s*55,u*96,0,-u*21,4)
    if route=='fern':
        t.stroke(arc(0,0,55,86,n=84),2.1)
        t.stroke([(-21,-71),(-11,-38),(-3,-14),(3,14),(14,47),(20,67)],3.6)
        for i in range(6):
            y=i*20-54
            for s in [-1,1]:
                l=1-abs(y)*.008
                t.sprig(y*.25,y,s*39*l,23*l+9,10*l)
        for x,y in [(-46,65),(-29,73),(43,-62),(31,-75)]:t.star(x,y,6.5)
    if route=='atlas':
        for r in [46,53,60]:t.stroke(arc(0,0,r,r,n=72),1.5)
        for i in range(24):
            a=i*pi/12
            t.stroke([(r*cos(a),r*sin(a)) for r in (49,59)],1.8)
        t.star(0,0,43,88)
        for s in [-1,1]:
            for k in [-1,1]:
                t.sprig(0,0,s*33,k*33,6)
                t.star(s*31,k*71,9)
        t.stamp(arc(0,0,9,9,n=24),mat=2,raised=.22);t.star(0,0,6)
    if route=='iris':
        t.stroke([(0,-94),(61,0),(0,94),(-61,0),(0,-94)],2)
        for s in [-1,1]:
            t.stamp([(0,0),(9*s,29),(34*s,49),(57*s,54),(54*s,28),(44*s,5),(12*s,-5)])
            t.stamp([(0,0),(32*s,-4),(41*s,-25),(29*s,-52),(15*s,-44)])
            t.stroke([(0,16),(s*6,44),(s*16,57)],1.8)
            t.star(s*18,60,6)
            for x,y in [(39,28),(24,-26)]:
                t.stamp(arc(s*x,y,6,8,n=18),mat=2,raised=.28)
        t.sprig(0,-41,0,70,5);t.star(0,-73,8)
