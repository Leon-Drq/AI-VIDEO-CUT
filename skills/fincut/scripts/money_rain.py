"""Render a transparent QuickTime Animation overlay of illustrated, unnumbered notes."""
import argparse
import math
import os
import random
import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw


def note_texture():
    """Draw a generic engraved prop with a coin emblem and a guilloche border."""
    w, h = 400, 176
    paper, ink, light, gold = '#cbd6b0', '#32594e', '#8fa68a', '#b99858'
    im = Image.new('RGB', (w, h), paper)
    d = ImageDraw.Draw(im)
    for row in range(5, h, 5):
        d.line([(x, row + 2 * math.sin(x / 12 + row / 18)) for x in range(w)], fill='#b4c3a2')
    for k, weight in [(6, 3), (12, 1), (18, 2)]:
        d.rectangle((k, k, w-1-k, h-1-k), outline=ink, width=weight)
    for x in range(26, w-26, 12):
        for y in [18, h-18]:
            d.polygon([(x-6,y),(x,y-4),(x+6,y),(x,y+4)],fill=ink)
    for cx, cy, rx, ry in [(70,88,37,49),(330,88,37,49),(200,88,75,64)]:
        d.ellipse((cx-rx, cy-ry, cx+rx, cy+ry),fill=paper,outline=ink,width=2)
        for k in range(6):
            points=[]
            for t in np.linspace(0,2*math.pi,361):
                r=.81+.115*math.cos(16*t+k*.77)
                points.append((cx+rx*r*math.cos(t),cy+ry*r*math.sin(t)))
            d.line(points,fill=ink if k%2==0 else light,width=1)
    d.ellipse((162,52,238,124),fill=ink,outline=gold,width=3)
    for y in [99,91,83]:
        d.rounded_rectangle((179,y-4,221,y+9),radius=6,fill=gold,outline=paper,width=2)
        d.ellipse((179,y-8,221,y+4),fill='#e8d79e',outline=ink,width=1)
    for x in [106,289]:
        d.rectangle((x,15,x+4,h-16),fill=gold)
    return np.asarray(im)


# Timing uses a normalized one-shot interval. Vary starts, depth and flutter independently.
# Each tuple is start, travel time, horizontal center, bill width, drift, roll in degrees.
NOTES = [
    (.00,.78,.24,.16,-.08,-15),(.03,.77,.72,.17,.03,17),
    (.06,.75,.45,.13,.10,23),(.12,.74,.91,.18,-.10,-18),
    (.13,.80,.07,.21,.09,22),(.20,.70,.38,.25,-.15,-24),
    (.25,.70,.64,.20,.12,-13),(.30,.65,.21,.26,.13,16),
    (.32,.66,.52,.29,-.08,17),(.36,.64,.86,.23,-.06,27),
]


def draw_note(layer, texture, progress, index, spec):
    start, travel, cx, size, drift, roll = spec
    u = (progress-start)/travel
    if not 0 < u < 1:
        return
    h,w = layer.shape[:2]
    phase = index*2.32
    width = size*w
    x = w*(cx+drift*u+.035*math.sin(phase+u*5.7))
    y = -.14*h + 1.31*h*(.69*u+.31*u*u)
    angle = math.radians(roll) + .50*math.sin(phase+u*6.1)
    c,s=math.cos(angle),math.sin(angle)
    turn=phase+u*5.1
    # Work only within the moving bill's bounding rectangle.
    radius=math.ceil(.62*width)+2
    x0,x1=max(0,int(x)-radius),min(w,int(x)+radius+1)
    y0,y1=max(0,int(y)-radius),min(h,int(y)+radius+1)
    if x0>=x1 or y0>=y1:
        return
    yy,xx=np.mgrid[y0:y1,x0:x1].astype('float32')
    dx,dy=xx-x,yy-y
    along=(c*dx+s*dy)/width
    bend=.084*np.sin(4.1*along+turn)+.046*np.cos(7.8*along+turn*.6)
    facing=math.cos(turn)+.26*along
    thickness=np.where(facing<0,-1.,1.)*np.maximum(.17,np.abs(facing))
    across=((-s*dx+c*dy)/width-bend)/(.44*thickness)
    th,tw=texture.shape[:2]
    tex_x=((along+.5)*(tw-1)).astype('float32')
    tex_y=((across+.5)*(th-1)).astype('float32')
    pix=cv2.remap(texture,tex_x,tex_y,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
    edge=np.minimum((.5-np.abs(along))*width,(.5-np.abs(across))*width*.44*np.abs(thickness))
    alpha=np.clip(edge+.5,0,1).astype('float32')
    shade=.92+.15*np.sin(4.5*along+turn)+.06*np.cos(9*along+turn)
    rgb=np.clip(pix*shade[:,:,None],0,255)
    roi=layer[y0:y1,x0:x1]
    # Porter-Duff over in premultiplied space until the frame is ready to encode.
    a=alpha[:,:,None]
    roi[:,:,:3]=rgb*a+roi[:,:,:3]*(1-a)
    roi[:,:,3]=alpha+roi[:,:,3]*(1-alpha)


def prepare_bundles(path, width):
    """Prepare pre-multiplied RGBA sprites in far-to-near draw order."""
    im = Image.open(path).convert("RGBA")
    low, high = im.getchannel("A").getextrema()
    if low == 255 or high == 0:
        raise ValueError("The bundle image needs a visible subject and a transparent background.")
    im = im.crop(im.getchannel("A").getbbox())
    texture = np.asarray(im, dtype=np.float32)
    texture[:, :, :3] *= texture[:, :, 3:4] / 255
    rng = random.Random(17)
    bundles = []
    for amount, small, large in [(12, .08, .13), (13, .14, .20), (10, .23, .30)]:
        for i in range(amount):
            w = max(2, round(width * rng.uniform(small, large)))
            h = max(2, round(w * im.height / im.width))
            sprite = cv2.resize(texture, (w, h), interpolation=cv2.INTER_AREA)
            if i % 2:
                sprite = cv2.flip(sprite, 1)
            start = .41 * i / amount + rng.uniform(0, .02)
            bundles.append((sprite, start, rng.uniform(.48, .57), rng.random(),
                            rng.uniform(-.10, .10), rng.uniform(-48, 48), rng.uniform(-100, 100)))
    return bundles


def draw_bundles(layer, bundles, progress):
    height, width = layer.shape[:2]
    for sprite, start, travel, origin, drift, tilt, spin in bundles:
        u = (progress - start) / travel
        if not 0 < u < 1:
            continue
        h, w = sprite.shape[:2]
        margin = math.hypot(h, w) / 2 + 1
        cx = (origin + drift * u) * width
        cy = -margin + (height + 2 * margin) * (.56 * u + .44 * u * u)
        x0, x1 = max(0, math.floor(cx-margin)), min(width, math.ceil(cx+margin))
        y0, y1 = max(0, math.floor(cy-margin)), min(height, math.ceil(cy+margin))
        if x1 <= x0 or y1 <= y0:
            continue
        matrix = cv2.getRotationMatrix2D((w/2, h/2), tilt + spin*u, 1)
        matrix[:, 2] += (cx-x0-w/2, cy-y0-h/2)
        pic = cv2.warpAffine(sprite, matrix, (x1-x0, y1-y0))
        alpha = pic[:, :, 3:4] / 255
        roi = layer[y0:y1, x0:x1]
        roi[:, :, :3] = pic[:, :, :3] + roi[:, :, :3] * (1-alpha)
        roi[:, :, 3:4] = alpha + roi[:, :, 3:4] * (1-alpha)


def write_overlay(output, width, height, fps, duration, ffmpeg, bundle=None):
    count=round(fps*duration)
    if min(width,height,fps)<1 or count<3:
        raise ValueError('Choose positive dimensions and fps, and at least three frames.')
    if output.suffix.lower()!='.mov':
        raise ValueError('Use .mov for the RGBA QuickTime Animation layer.')
    output.parent.mkdir(parents=True,exist_ok=True)
    bundles = prepare_bundles(bundle, width) if bundle else []
    texture = None if bundles else note_texture()
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        part=Path(tmp)/'overlay.mov'
        cmd=[ffmpeg,'-v','error','-f','rawvideo','-pix_fmt','rgba','-s',f'{width}x{height}',
             '-r',str(fps),'-i','pipe:0','-an','-c:v','qtrle','-pix_fmt','argb',str(part)]
        with subprocess.Popen(cmd,stdin=subprocess.PIPE) as proc:
            for n in range(count):
                frame=np.zeros((height,width,4),np.float32)
                progress = n / (count-1)
                if bundles:
                    draw_bundles(frame, bundles, progress)
                else:
                    for idx,spec in enumerate(NOTES):
                        draw_note(frame,texture,progress,idx,spec)
                a=frame[:,:,3:4]
                np.divide(frame[:,:,:3],a,out=frame[:,:,:3],where=a>0)
                frame[:,:,3]*=255
                proc.stdin.write(frame.clip(0,255).astype('uint8').tobytes())
            proc.stdin.close()
            if proc.wait():
                raise RuntimeError('FFmpeg did not finish rendering the alpha movie.')
        os.replace(part,output)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('output',type=Path)
    p.add_argument('--width',type=int,default=1080)
    p.add_argument('--height',type=int,default=1920)
    p.add_argument('--fps',type=int,default=25)
    p.add_argument('--duration',type=float,default=1.36)
    p.add_argument('--bundle', type=Path, help='Transparent PNG of one strapped bundle for a dense, rigid-body fall')
    p.add_argument('--ffmpeg',default='ffmpeg')
    args=p.parse_args()
    write_overlay(**vars(args))
