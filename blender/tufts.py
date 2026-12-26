"""Soft union of tarsus and four toe lobes, with short hair combed towards the toes."""
import bpy
import numpy as np
import portrait as P

def hind_foot(paw,side):
    for part in paw.children_recursive:
        part.hide_render=True
        part.hide_set(True)
    # Sample the surface from the palm, in local millimetres. Smooth the folds
    # between the four digits less than the union with the tarsus itself.
    def distance(p):
        x,y,z=p.T
        def blend(u,v,radius):
            return np.minimum(u,v)-.25/radius*np.maximum(radius-np.abs(u-v),0)**2
        def ellipsoid(a,b,c,w,d,h):
            return (np.sqrt(((x-a)/w)**2+((y-b)/d)**2+((z-c)/h)**2)-1)*min(w,d,h)
        palm=ellipsoid(0,-7,0,26,33,20)
        wrist=ellipsoid(0,11,6,21,30,23)
        d=blend(palm,wrist,10)
        toes=1.e6
        for u in (-1.5,-.5,.5,1.5):
            toes=blend(toes,ellipsoid(11.85*u,-37+3.3*u*u+1.17*side*u,-6+abs(u),10,16,13),2.6)
        return blend(d,toes,6.3)
    rings,n=70,112
    u,v=np.meshgrid(np.arange(n)*2*np.pi/n,np.linspace(-np.pi/2+.001,np.pi/2-.001,rings))
    rays=np.stack([np.cos(u)*np.cos(v),np.sin(v),np.sin(u)*np.cos(v)],2).reshape(-1,3)
    centre=np.array([0,-12,0])
    lo,hi=0,80
    for _ in range(17):
        r=(lo+hi)*.5
        inside=distance(centre+rays*r)<0
        lo,hi=np.where(inside[:,None],r,lo),np.where(inside[:,None],hi,r)
    xyz=(centre+rays*r)*.001
    xyz[:,2]=np.maximum(-.0218,xyz[:,2])
    faces=[]
    for row in range(rings-1):
        for col in range(n):
            a=row*n+col;b=row*n+(col+1)%n
            faces.append((a,a+n,b+n,b))
    faces+=[tuple(range(n)),tuple(range(n*rings-1,(rings-1)*n-1,-1))]
    mesh=bpy.data.meshes.new('Tarsal fleece')
    mesh.from_pydata(xyz.tolist(),[],faces);mesh.update()
    mesh.polygons.foreach_set('use_smooth',np.ones(len(faces),bool))
    ob=P.obj('Hind foot',mesh,paw)
    def nap(p,normal):
        x,y,z=p.T
        base=P.smooth(-.026,.015,y)
        length=.0049+.0085*base+.0015*np.cos(510*x)
        colour=P.mix(P.white,P.silver,.04+.18*base)
        return length,normal*.81+np.stack([x*12,-1+.8*base,-.34+base],1),colour
    P.groom(ob,7300,nap)
