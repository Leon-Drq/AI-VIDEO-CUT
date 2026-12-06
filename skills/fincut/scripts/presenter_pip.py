"""Overlay source-synchronous circles only on half-open edit-time ranges."""
import argparse
import json
import math
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw


def video(path, probe):
    cmd = [probe, '-v', 'error', '-select_streams', 'v:0', '-show_entries',
           'stream=width,height,duration,sample_aspect_ratio:stream_side_data=rotation:format=duration',
           '-of', 'json', str(path)]
    data = json.loads(subprocess.check_output(cmd))
    stream = data['streams'][0]
    if stream.get('sample_aspect_ratio') not in (None, 'N/A', '1:1') or any(
        int(item.get('rotation', 0)) % 360 for item in stream.get('side_data_list', [])
    ):
        raise ValueError('Normalize rotation and sample aspect ratio before compositing')
    return stream['width'], stream['height'], float(stream.get('duration') or data['format']['duration'])


def interval_filter(text, limit):
    result = []
    previous = 0.
    for item in text.split(','):
        start, end = map(float, item.strip().split('-'))
        if not (math.isfinite(start) and math.isfinite(end) and previous <= start < end <= limit + .001):
            raise ValueError('Use sorted, non-overlapping ranges within both video tracks')
        result.append(f'gte(t,{start})*lt(t,{end})')
        previous = end
    return '+'.join(result)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('base', 'presenter', 'output'):
        p.add_argument(name, type=Path)
    p.add_argument('--crop', required=True, help='Source x,y,square-size in pixels')
    p.add_argument('--ranges', required=True, help='Seconds, e.g. 1.2-3.4,5.0-8.0')
    p.add_argument('--corner', choices=('tr', 'br'), default='tr')
    p.add_argument('--diameter-ratio', type=float, default=252/1080,
                   help='Circle diameter as a fraction of the canvas width (default: 252/1080)')
    p.add_argument('--center', nargs=2, type=float, metavar=('X', 'Y'),
                   help='Measured center as fractions of canvas width and height; overrides --corner')
    p.add_argument('--seam-offset', nargs=4, type=float, metavar=('AT', 'DX', 'DY', 'SETTLE'),
                   help='Ease out a measured face jump in the crop. Units: edit seconds, '
                        'source pixels right/down, and seconds to settle')
    p.add_argument('--copy-audio', action='store_true',
                   help='Copy the prepared base audio stream directly into the MP4')
    p.add_argument('--ffmpeg', default='ffmpeg')
    p.add_argument('--ffprobe')
    a = p.parse_args()
    encoder = shutil.which(a.ffmpeg)
    if not encoder:
        p.error('Set --ffmpeg to the FFmpeg executable')
    probe = a.ffprobe or str(Path(encoder).with_name('ffprobe'+Path(encoder).suffix))
    if a.output.suffix.lower() != '.mp4' or a.output.exists():
        p.error('Provide a new MP4 output path')
    bw, bh, base_duration = video(a.base, probe)
    sw, sh, speaker_duration = video(a.presenter, probe)
    x, y, size = map(int, a.crop.split(','))
    if min(x,y) < 0 or size < 2 or x+size > sw or y+size > sh:
        p.error('Face crop extends beyond the presenter image')
    limit = min(base_duration, speaker_duration)
    enable = interval_filter(a.ranges, limit)
    crop_x, crop_y = str(x), str(y)
    if a.seam_offset is not None:
        at, dx, dy, settle = a.seam_offset
        if not all(map(math.isfinite, a.seam_offset)) or not (0 <= at < limit and settle > 0):
            p.error('--seam-offset needs a time within both tracks, finite offsets and positive settle time')
        if not (0 <= x+dx <= sw-size and 0 <= y+dy <= sh-size):
            p.error('Compensated crop extends beyond the presenter image')
        # A stationary circle sees the same face position at the cut. The viewport
        # follows the measured offset at that frame, then returns to its base crop.
        weight = f'if(between(t,{at},{at+settle}),(1+cos(PI*(t-{at})/{settle}))/2,0)'
        crop_x = f"'{x}+({dx})*{weight}'"
        crop_y = f"'{y}+({dy})*{weight}'"
    if not (0 < a.diameter_ratio <= 1):
        p.error('--diameter-ratio must be greater than zero and at most one')
    diameter = max(2, 2*round(bw*a.diameter_ratio/2))
    if diameter > min(bw, bh):
        p.error('Circle diameter exceeds canvas dimensions')
    if a.center is None:
        px = max(0, min(bw-diameter, round(bw*871/1080-diameter/2)))
        center_y = bh*380/1920 if a.corner == 'tr' else bh*.83-diameter/2
        py = max(0, min(bh-diameter, round(center_y-diameter/2)))
    else:
        cx, cy = a.center
        if not (0 <= cx <= 1 and 0 <= cy <= 1):
            p.error('--center values must be fractions in [0, 1]')
        px, py = round(bw*cx-diameter/2), round(bh*cy-diameter/2)
        if not (0 <= px <= bw-diameter and 0 <= py <= bh-diameter):
            p.error('Measured circle extends beyond the canvas')
    # Match time zero on the two prepared video tracks. The base supplies all audio.
    with tempfile.TemporaryDirectory() as tmp:
        mask = Image.new('L', (diameter*3, diameter*3))
        ImageDraw.Draw(mask).ellipse((1,1,mask.width-2,mask.height-2), fill=255)
        alpha = Path(tmp)/'circle.png'
        mask.resize((diameter,diameter), Image.Resampling.LANCZOS).save(alpha)
        graph = (f'[1:v:0]setpts=PTS-STARTPTS,crop={size}:{size}:{crop_x}:{crop_y}:exact=1,'
                 f'scale={diameter}:{diameter},setsar=1,format=rgb24[head];'
                 '[2:v:0]format=gray[mask];[head][mask]alphamerge[round];'
                 f"[0:v:0]setpts=PTS-STARTPTS[main];[main][round]overlay=x={px}:"
                 f"y={py}:eof_action=pass:enable='{enable}'[out]")
        audio_options = ['-c:a', 'copy'] if a.copy_audio else ['-c:a', 'aac', '-b:a', '192k']
        cmd = [encoder, '-hide_banner','-v','error','-n','-i',str(a.base),'-i',str(a.presenter),
               '-i',str(alpha),'-filter_complex',graph,'-map','[out]','-map','0:a:0?',
               '-c:v','libx264','-preset','veryfast','-crf','17','-pix_fmt','yuv420p',
               *audio_options,'-movflags','+faststart',str(a.output)]
        # Publish only after FFmpeg has successfully closed the container.
        with tempfile.TemporaryDirectory(dir=a.output.parent) as stage:
            encoded = Path(stage)/'result.mp4'
            subprocess.run([*cmd[:-1],str(encoded)],check=True)
            with encoded.open('rb') as source, a.output.open('xb') as dest:
                shutil.copyfileobj(source,dest)


if __name__ == '__main__':
    main()
