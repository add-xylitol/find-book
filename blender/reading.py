"""Window light for the library portrait. All lengths in metres, camera locked."""
from pathlib import Path
import os,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
os.environ['PORTRAIT']='yes'
from companion import *
for ob in list(sc.objects):
    if ob not in rootCat.children_recursive and ob not in (rootCat,cam):bpy.data.objects.remove(ob,do_unlink=True)
rootCat.scale=(1,1,1)
sc.world.color=(.063,.058,.054)
sc.render.use_persistent_data=backend=='OPTIX'
sc.render.film_transparent=True
sc.render.image_settings.color_mode='RGBA'
sc.view_settings.exposure=0
sc.cycles.max_bounces=4
sc.cycles.diffuse_bounces=2
sc.cycles.sample_clamp_indirect=3
if backend=='OPTIX':sc.cycles.denoiser='OPTIX'
def soft(label,p,power,color,width,height):
    d=bpy.data.lights.new(label,'AREA')
    d.energy=power;d.shape='RECTANGLE'
    d.size=width;d.size_y=height;d.color=color
    ob=add(label,None,p,d)
    aim(ob,(0,-.18,.275))
soft('North light',(.82,-.73,.86),16,(1,.88,.73),.59,.88)
soft('Late window',(1.08,.56,.94),69,(1,.665,.333),.39,.76)
soft('Skylight',(-.55,-.86,.64),4.3,(.69,.79,1),.97,1.3)
soft('Paper bounce',(-.14,-.61,.062),1.4,(1,.674,.41),.73,.26)
soft('Edge',(-.55,.34,.63),4,(1,.77,.51),.08,.68)
bpy.ops.mesh.primitive_plane_add(size=6,location=(0,0,-.0006))
floor=bpy.context.object;floor.name='Walnut bounce'
floor.data.materials.append(mat('Walnut','703917',.66))
floor.visible_camera=False
cam.data.type='PERSP';cam.data.sensor_fit='HORIZONTAL';cam.data.sensor_width=36
cam.location=(.028,-1.93,.48);cam.data.lens=73
aim(cam,(.028,-.07,.248))
cam.data.dof.use_dof=True;cam.data.dof.focus_distance=1.63;cam.data.dof.aperture_fstop=6.7
cam.data.dof.aperture_blades=9
shots.update(follow=49,read=33)
def run():
    width=int(os.getenv('WIDTH',1080));sc.render.resolution_x=width;sc.render.resolution_y=width*5//6
    if os.getenv('BAKE'):
        bake_idle(root/'Reading.blend')
        return
    for k in os.getenv('SHOTS',' '.join(shots)).split():
        name,_,part=k.partition(':')
        for i in ([int(part)] if part else range(shots[name])):
            dst=out/(os.getenv('PRE','')+name+'_%03d.png'%i)
            if dst.exists():continue
            idle(name,i/(shots[name]-1))
            sc.render.filepath=str(dst)
            bpy.ops.render.render(write_still=True)
if __name__=='__main__':run()
