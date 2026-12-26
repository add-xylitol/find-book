"""Shared, shape-preserving pose curves. Time is measured in source frames."""
from math import sin,cos,pi
def S(a,b,x):
    t=min(1,max(0,(x-a)/(b-a)))
    return t*t*t*(10+t*(6*t-15))
def beat(t,start,crest,end):
    return S(start,crest,t)*S(end,crest,t)
def phase(t,a,b,c,d):
    return S(a,b,t)*S(d,c,t)
def arc(t,*knots):
    """Piecewise cubic Hermite through (frame, value) keys. Stop at extrema
    only. A weighted harmonic tangent prevents ringing between close keys."""
    if t<=knots[0][0]:return knots[0][1]
    if t>=knots[-1][0]:return knots[-1][1]
    def tangent(j):
        if j==0 or j==len(knots)-1:return 0.
        (a,u),(b,v),(c,w)=knots[j-1:j+2]
        p,q=(v-u)/(b-a),(w-v)/(c-b)
        if p*q<=0:return 0.
        l,r=2*c-b-a,c+b-2*a
        return (l+r)/(l/p+r/q)
    for i,((a,u),(b,v)) in enumerate(zip(knots,knots[1:])):
        if t<=b:
            x=(t-a)/(b-a)
            return u+(v-u)*x*x*(3-2*x)+(b-a)*x*(1-x)*((1-x)*tangent(i)-x*tangent(i+1))

def pulse(t,start,peak,open_end,hold=0):
    """Lid closure is faster than reopening, with an optional hold."""
    return phase(t,start,peak,peak+hold,open_end)
