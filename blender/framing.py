"""Project the face, paws and binding into the final camera for crop review.
Run with the Blender CLI. Set BAKED=1 to inspect a saved timeline instead.
The source frame numbers used by the compositor start at 051.
"""
import bpy, csv, os, sys
from pathlib import Path
from mathutils import Vector
src=Path(__file__).resolve().parent
sys.path.insert(0,str(src))
bay=os.getenv('BAY','fern')
baked=bool(os.getenv('BAKED'))
if baked:
    bpy.ops.wm.open_mainfile(filepath=str(src/('Archive-'+bay+'.blend')),use_scripts=False)
else:
    os.environ['BAY']=bay
    from fetch import pose
scene=bpy.context.scene
camera=scene.camera
book=bpy.data.objects['Moonlit folio']
neck=bpy.data.objects['Atlas']
eyeballs=[o for o in scene.objects if o.name.startswith('Cornea')]
assert len(eyeballs)==2
feet=[o for o in scene.objects if o.name.startswith('Wrist')]
assert len(feet)==4
def world(ob):
    if baked:return ob.matrix_world
    if ob.parent:return world(ob.parent)@ob.matrix_parent_inverse@ob.matrix_basis
    return ob.matrix_basis
def run():
    for f in range(51,414):
        if baked:scene.frame_set(f-50)
        else:pose(f)
        view=world(camera).inverted()
        focal=camera.data.lens/camera.data.sensor_width
        def project(ob,offset=(0,0,0)):
            p=view@world(ob)@Vector(offset)
            assert p.z<0
            return (.5-p.x*focal/p.z,.5+p.y*focal*(16/9)/p.z)
        eyes=[project(ob) for ob in eyeballs]
        feet2=[project(o,(0,-.035,-.021)) for o in feet]
        spine=[project(book,(x,y,z)) for x in (-.0865,.0865) for y in (-.0225,.0225) for z in (0,.251)]
        chin=project(neck,(-.001 if bay in ('fern','atlas') else .001,-.112,-.042))
        def bounds(samples):
            return [op(p[i] for p in samples) for i in range(2) for op in (min,max)]
        lip=world(neck)@Vector((-.001 if bay in ('fern','atlas') else .001,-.112,-.042))
        held=215<=f<300 or f>=378
        error=(lip-world(book)@Vector((0,.004/.625,.251-.006/.625))).length*1000 if held else -1
        yield [f,*map(lambda x:round(x,5),[*bounds(eyes),*bounds(feet2),*bounds(spine),*chin,error])]
if __name__=='__main__':
    output=Path(os.getenv('QA','.'))/('framing-'+bay+'.csv')
    with output.open('w',newline='') as file:
        writer=csv.writer(file)
        writer.writerow(['frame',*(k+'_'+m for k in ('eye','toe','book') for m in ('x0','x1','y0','y1')),'chin_x','chin_y','lip_mm'])
        writer.writerows(run())
    print(output)
