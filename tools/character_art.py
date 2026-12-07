"""Create editable layered character PSDs and compile them to Spine 4.2 JSON/atlas.

Run --init once to author a PSD from generated art; subsequent builds read only the PSD named in
each character.json. A PSD with face_<expression> groups is a hand-drawn one: its canvas size and
its set of expressions belong to that character alone.
"""
from __future__ import annotations
import argparse
import json
import math
import re
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from psd_tools import PSDImage
from psd_tools.constants import BlendMode
from psd_tools.api.layers import Group, PixelLayer

ROOT = Path(__file__).resolve().parents[1]
# Canvas of a PSD made by --init; builds use whatever size the PSD has.
SIZE = (1018, 2040)
EXPRESSIONS = ['idle', 'smile', 'happy', 'playful', 'unhappy', 'crying', 'angry',
               'surprise', 'flabbergasted', 'worry', 'nervous', 'fear', 'expressionless']
# Pixel coordinates in the generated 887 x 1774 drawing, mapped into the template canvas.
FEATURES = {
    'claude': {'eye_l': (354, 278, 421, 322), 'eye_r': (465, 249, 537, 296), 'mouth': (434, 340, 493, 379), 'head': [(245, 20), (700, 20), (715, 440), (625, 485), (410, 435), (270, 425)]},
    'deepseek': {'eye_l': (299, 477, 373, 531), 'eye_r': (442, 427, 512, 483), 'mouth': (395, 548, 469, 618), 'head': [(110, 70), (735, 70), (850, 480), (700, 650), (365, 670), (95, 605)]},
    'gemini': {'eye_l': (310, 509, 381, 558), 'eye_r': (471, 443, 541, 496), 'mouth': (420, 569, 487, 619), 'head': [(115, 40), (740, 40), (770, 575), (650, 680), (438, 690), (310, 628), (140, 610)]},
    'gpt': {'eye_l': (311, 475, 378, 513), 'eye_r': (428, 433, 495, 478), 'mouth': (385, 540, 446, 584), 'head': [(180, 0), (700, 0), (730, 515), (600, 635), (380, 640), (220, 585)]},
    'grok': {'eye_l': (384, 529, 456, 567), 'eye_r': (512, 483, 579, 530), 'mouth': (467, 582, 537, 629), 'head': [(330, 105), (830, 105), (865, 585), (700, 690), (480, 680), (340, 610)]},
}

def add(parent, name, image, visible=True):
    bbox = image.getbbox()
    crop = image.crop(bbox) if bbox else Image.new('RGBA', (1, 1))
    layer = PixelLayer.frompil(crop, parent, name, top=bbox[1] if bbox else 0, left=bbox[0] if bbox else 0)
    layer.visible = visible
    return layer

def full_layer(layer):
    result = Image.new('RGBA', SIZE)
    if layer.bbox[2] > layer.bbox[0] and layer.bbox[3] > layer.bbox[1]:
        image = layer.topil()
        if image is not None:
            result.alpha_composite(image.convert('RGBA'), (layer.left, layer.top))
    return result

def mask_image(image, mask):
    result = image.copy()
    result.putalpha(Image.fromarray(np.minimum(np.array(image.getchannel('A')), np.array(mask)).astype('uint8')))
    return result

def subtract(image, mask):
    a = np.array(image)
    a[:, :, 3] = (a[:, :, 3].astype('uint16') * (255 - np.array(mask)).astype('uint16') // 255).astype('uint8')
    return Image.fromarray(a)

def patch(image, box):
    mask = Image.new('L', SIZE)
    ImageDraw.Draw(mask).rectangle(box, fill=255)
    return mask_image(image, mask), mask

def skin_patch(original, box):
    crop = original.crop(box).convert('RGBA')
    pixels = np.array(crop)
    # Skin from both side margins, excluding the mouth/eye ink.
    border = np.concatenate([pixels[:, :3, :3].reshape(-1, 3), pixels[:, -3:, :3].reshape(-1, 3)])
    skin = tuple(int(v) for v in np.percentile(border, 65, axis=0))
    return Image.new('RGBA', crop.size, skin + (255,)), skin

def blend_edges(original, modified):
    pixels = np.array(original).astype('float32')
    changed = np.array(modified).astype('float32')
    yy, xx = np.indices(pixels.shape[:2])
    distance = np.minimum(np.minimum(xx, yy), np.minimum(pixels.shape[1]-1-xx, pixels.shape[0]-1-yy))
    weight = np.clip(distance / 7.0, 0, 1)[:, :, None]
    return Image.fromarray(np.round(pixels*(1-weight)+changed*weight).astype('uint8'))

def eye_state(original, box, state):
    if state == 'open':
        return patch(original, box)[0]
    crop = original.crop(box)
    backdrop, _ = skin_patch(original, box)
    height = max(2, round(crop.height * (0.53 if state == 'half' else 0.09)))
    small = crop.resize((crop.width, height), Image.Resampling.LANCZOS)
    backdrop.alpha_composite(small, (0, round(crop.height * 0.47 - height / 2)))
    backdrop = blend_edges(crop, backdrop)
    result = Image.new('RGBA', SIZE)
    result.alpha_composite(backdrop, box[:2])
    return result

def mouth_state(original, box, state, expression='idle'):
    if state == 'closed' and expression in ('idle', 'smile', 'happy', 'playful', 'expressionless'):
        return patch(original, box)[0]
    backdrop, skin = skin_patch(original, box)
    # Oversample the small replacement artwork for clean antialiased editable mouth states.
    scale = 4
    large = backdrop.resize((backdrop.width * scale, backdrop.height * scale))
    d = ImageDraw.Draw(large)
    w, h = large.size
    x1, x2 = int(w * .21), int(w * .79)
    y = int(h * .53)
    if state == 'closed':
        curve = -.15 if expression in ('unhappy', 'crying', 'worry', 'fear', 'nervous') else .13
        points = [(x1 + (x2-x1)*t/20, y + curve*h*(1-(2*t/20-1)**2)) for t in range(21)]
        d.line(points, fill=(131, 72, 71, 255), width=max(3, int(h*.035)))
    else:
        opening = h * (.14 if state == 'half' else .30)
        d.ellipse((x1, y-opening/2, x2, y+opening/2), fill=(127, 48, 61, 255), outline=(110, 62, 64, 255), width=max(2,int(h*.025)))
        if state == 'open':
            d.ellipse((x1+w*.08,y,x2-w*.08,y+opening*.45),fill=(225,126,140,255))
            d.rounded_rectangle((x1+w*.05,y-opening*.38,x2-w*.05,y-opening*.13),radius=2,fill=(255,241,232,255))
    backdrop = large.resize(backdrop.size, Image.Resampling.LANCZOS)
    backdrop = blend_edges(original.crop(box), backdrop)
    result = Image.new('RGBA', SIZE)
    result.alpha_composite(backdrop, box[:2])
    return result

def initialize(folder):
    ident = folder.name
    path = folder / 'spine_fixes' / f'{ident}_fix_template_v1.psd'
    if path.exists():
        raise FileExistsError(f'PSD already exists; rebuild without --init: {path}')
    source = Image.open(folder / 'generated/portrait.png').convert('RGBA')
    ratio = min(SIZE[0]*.94/source.width, SIZE[1]*.96/source.height)
    offset = (round((SIZE[0]-source.width*ratio)/2), round(SIZE[1]-source.height*ratio))
    image = Image.new('RGBA', SIZE)
    image.alpha_composite(source.resize((round(source.width*ratio), round(source.height*ratio)), Image.Resampling.LANCZOS), offset)
    def point(p): return (round(p[0]*ratio)+offset[0], round(p[1]*ratio)+offset[1])
    boxes = {k: (*point(v[:2]), *point(v[2:])) for k,v in FEATURES[ident].items() if k != 'head'}
    head_mask = Image.new('L', SIZE)
    ImageDraw.Draw(head_mask).polygon([point(p) for p in FEATURES[ident]['head']], fill=255)
    head_image = mask_image(image, head_mask)
    body_image = subtract(image, head_mask.filter(ImageFilter.MinFilter(9)))
    for box in boxes.values():
        _, mask = patch(image, box)
        # Opaque skin remains under replaceable face patches to prevent texture-filter seams.
        pass
    psd = PSDImage.new('RGBA', SIZE, color=(0,0,0,0), depth=8)
    rear = Group.new(psd, 'hair_back')
    add(rear, 'fill_hair_back', Image.new('RGBA', SIZE))
    body = Group.new(psd, 'body')
    add(body, 'body', body_image)
    for name in ('fill_neck', 'fill_shirt', 'arm_left', 'arm_right', 'hand_left', 'hand_right', 'accessories'):
        add(body, name, Image.new('RGBA', SIZE))
    head = Group.new(psd, 'head')
    add(head, 'head_base', head_image)
    add(head, 'fill_cheek', Image.new('RGBA', SIZE))
    face = Group.new(head, 'emotion_face')
    for expression in EXPRESSIONS:
        group = Group.new(face, expression)
        for side in ('eye_l', 'eye_r'):
            eye = Group.new(group, side)
            for state in ('open', 'half', 'closed'):
                state_group = Group.new(eye, state)
                state_group.visible = state == 'open'
                # Half-open lids are only for blinking, never an expression's open eye.
                selected = state
                if state == 'open' and expression == 'playful' and side == 'eye_r': selected = 'closed'
                add(state_group, side, eye_state(image, boxes[side], selected))
        mouth = Group.new(group, 'mouth')
        for state in ('closed', 'half', 'open'):
            add(mouth, state, mouth_state(image, boxes['mouth'], state, expression), visible=state=='closed')
        group.visible = expression == 'idle'
    brows = Group.new(head, 'emotion_brow')
    for expression in EXPRESSIONS:
        group = Group.new(brows, f'brow_{expression}')
        add(group, 'brow_left', Image.new('RGBA', SIZE))
        add(group, 'brow_right', Image.new('RGBA', SIZE))
        group.visible = expression == 'idle'
    reference = Group.new(psd, 'reference')
    add(reference, 'generated_portrait', image)
    reference.visible = False
    guides = Group.new(psd, 'guides')
    overlay = Image.new('RGBA', SIZE)
    d = ImageDraw.Draw(overlay)
    for key, box in boxes.items():
        d.rectangle(box, outline=(0,190,255,220), width=3)
    d.line([point(p) for p in FEATURES[ident]['head']] + [point(FEATURES[ident]['head'][0])], fill=(255,145,30,220), width=3)
    add(guides, 'feature_and_head_guides', overlay)
    guides.visible = False
    psd.mark_updated()
    info = psd._record.layer_and_mask_information.layer_info
    info.layer_count = -abs(info.layer_count)
    path.parent.mkdir(parents=True, exist_ok=True)
    psd.save(path)
    (folder/'spine_fixes/feature_boxes.json').write_text(json.dumps(boxes, indent=2),encoding='utf-8')
    print(path)

# ---- build: PSD -> Spine rig -------------------------------------------------------------------

# Hand-drawn PSDs name expressions face_<name>; these spellings map onto the player's names.
FACE_ALIASES = {'neutral': 'idle', 'normal': 'idle', 'default': 'idle', 'awkard': 'awkward'}
STATE_ALIASES = {'open': 'open', 'half': 'half', 'close': 'closed', 'closed': 'closed', 'cloth': 'closed'}
FACE_SLOTS = ('mouth', 'eye_l', 'eye_r', 'brow_left', 'brow_right')

def manifest(folder):
    return json.loads((folder/'character.json').read_text(encoding='utf-8'))

def psd_path(folder):
    """The PSD named in character.json, so each character moves to a new revision on its own."""
    return folder/manifest(folder).get('psd', f'spine_fixes/{folder.name}_fix_template_v1.psd')

def clean(name):
    return re.sub(r'[^A-Za-z0-9-]+', '_', name.strip()).strip('_') or 'layer'

def layer_image(layer, size):
    """One pixel layer on the full canvas with its own mask applied, whatever its visibility."""
    result = Image.new('RGBA', size)
    left, top = max(layer.left, 0), max(layer.top, 0)
    right, bottom = min(layer.right, size[0]), min(layer.bottom, size[1])
    if right <= left or bottom <= top:
        return result
    if layer.has_mask():
        image = layer.composite(viewport=(left, top, right, bottom), layer_filter=lambda _: True)
        if image is not None:
            result.alpha_composite(image.convert('RGBA'), (left, top))
    elif (image := layer.topil()) is not None:
        # Art may hang off the canvas (a skirt below the frame): keep only the part inside it.
        image = image.convert('RGBA').crop((left-layer.left, top-layer.top, right-layer.left, bottom-layer.top))
        result.alpha_composite(image, (left, top))
    return result

def flatten(group, size):
    image = Image.new('RGBA', size)
    for layer in group:
        if not layer.visible:
            continue
        image.alpha_composite(flatten(layer, size) if layer.is_group() else layer_image(layer, size))
    return image

def child(group, name):
    return next(layer for layer in group if layer.name == name)

class Rig:
    """Bones, slots in draw order and region attachments, at half the PSD's pixels."""
    def __init__(self, size):
        self.size = size
        self.bones = [{'name': 'root'}, {'name': 'body', 'parent': 'root'}]
        self.origins = {'root': (0, 0), 'body': (0, 0)}  # each bone's setup position in rig space
        self.slots = {}
        self.attachments = {}
        self.images = {}
        self.corners = {}  # each image's top-left PSD pixel

    def still(self):
        """The setup pose at the PSD's size: the neutral face with open eyes and a closed mouth,
        whichever face group was left showing when the PSD was saved."""
        image = Image.new('RGBA', self.size)
        for slot in self.slots.values():
            if (name := slot.get('attachment')):
                image.alpha_composite(self.images[name], self.corners[name])
        return image

    def point(self, x, y):
        """PSD pixel -> rig space (origin at the bottom centre, y up, half size)."""
        return (x-self.size[0]/2)/2, (self.size[1]-y)/2

    def bone(self, name, parent, x, y):
        """A bone with its pivot at PSD pixel (x, y)."""
        ox, oy = self.origins[parent]
        rx, ry = self.point(x, y)
        self.origins[name] = (rx, ry)
        self.bones.append({'name': name, 'parent': parent, 'x': round(rx-ox, 3), 'y': round(ry-oy, 3)})

    def slot(self, name, bone='body'):
        return self.slots.setdefault(name, {'name': name, 'bone': bone})

    def has(self, slot, name):
        return name in self.attachments.get(slot, {})

    def attach(self, slot, name, image, default=False, bone=None):
        """Offsets are from the slot's bone: the one given, else the one the slot already hangs from."""
        bone = bone or self.slots.get(slot, {}).get('bone', 'body')
        pixels = np.array(image)
        pixels[:, :, 3] = np.where(pixels[:, :, 3] >= 245, 255, np.where(pixels[:, :, 3] <= 3, 0, pixels[:, :, 3]))
        image = Image.fromarray(pixels)
        box = image.getbbox()
        if box is None:
            return False
        crop = image.crop(box)
        self.images[name] = crop
        self.corners[name] = box[:2]
        x, y = self.point((box[0]+box[2])/2, (box[1]+box[3])/2)
        ox, oy = self.origins[bone]
        self.attachments.setdefault(slot, {})[name] = {'type': 'region', 'path': name,
            'x': round(x-ox, 3), 'y': round(y-oy, 3), 'width': crop.width/2, 'height': crop.height/2}
        entry = self.slot(slot, bone)
        if default:
            entry['attachment'] = name
        return True

    def save(self, folder, animations, still):
        export = folder/'spine_rig/export'
        export.mkdir(parents=True, exist_ok=True)
        for old in export.glob('character*.png'):
            old.unlink()
        # Shelf pack without rotating onto as many 2048x4096 pages as needed; full PSD pixels are kept.
        pages, lines = [], []
        x = y = row = 0
        padding = 8
        def open_page():
            pages.append(Image.new('RGBA', (2048, 4096)))
            name = 'character.png' if len(pages) == 1 else f'character_{len(pages)}.png'
            lines.extend(([''] if lines else []) + [name, 'size: 2048, 4096', 'format: RGBA8888',
                         'filter: MipMapLinearLinear, Linear', 'repeat: none', 'pma: true'])
        open_page()
        for name, image in sorted(self.images.items(), key=lambda item: -item[1].height):
            if image.width+padding*2 > 2048 or image.height+padding*2 > 4096:
                raise ValueError(f'Layer {name} is larger than an atlas page')
            if x+image.width+padding*2 > 2048:
                x = 0; y += row+padding*2; row = 0
            if y+image.height+padding*2 > 4096:
                open_page(); x = y = row = 0
            # Premultiplied alpha: the player draws her shrunk with mipmaps, and straight-alpha texels
            # would average the black of transparent neighbours into every soft stroke (blush lines,
            # highlights, lid shadows) and darken them.
            pixels = np.array(image).astype('uint16')
            pixels[:, :, :3] = (pixels[:, :, :3] * pixels[:, :, 3:] + 127) // 255
            # Extend edge pixels into the gutter, avoiding dark seams at facial patch boundaries.
            padded = Image.fromarray(np.pad(pixels.astype('uint8'), ((padding, padding), (padding, padding), (0, 0)), mode='edge'))
            pages[-1].paste(padded, (x, y))
            lines += [name, '  rotate: false', f'  xy: {x+padding}, {y+padding}', f'  size: {image.width}, {image.height}',
                      f'  orig: {image.width}, {image.height}', '  offset: 0, 0', '  index: -1']
            x += image.width+padding*2; row = max(row, image.height)
        for index, image in enumerate(pages):
            image.save(export/('character.png' if index == 0 else f'character_{index+1}.png'))
        width, height = self.size
        def half(value):
            return value//2 if value % 2 == 0 else value/2
        skeleton = {'skeleton': {'spine': '4.2.40', 'x': -width/4, 'y': 0, 'width': half(width), 'height': half(height), 'images': './images/'},
                    'bones': self.bones, 'slots': list(self.slots.values()),
                    'skins': [{'name': 'default', 'attachments': self.attachments}], 'animations': animations}
        (export/'character.atlas').write_text('\n'.join(lines)+'\n', encoding='utf-8')
        (export/'character.json').write_text(json.dumps(skeleton, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        (folder/'spine_rig/character.json').write_text(json.dumps(skeleton, indent=2), encoding='utf-8')
        still.save(folder/'spine_rig/setup_reference.png')
        faces = sorted(name[5:] for name in animations if name.startswith('face_'))
        print(f'{folder.name}: {width}x{height}, {len(self.slots)} slots, {len(self.images)} attachments, '
              f'{len(pages)} atlas page(s), faces: {", ".join(faces)}')

def body_animations(sway=None):
    """A slow up-down breath, plus the head, hair and trinkets moving when there are any. Emotions
    only change the face; the body never turns."""
    length = SWAY_LOOP if sway else 4
    breath = [{'time': t, 'x': 0, 'y': 2 if t % 4 else 0} for t in range(0, length+1, 2)]
    bones = {'body': {'translate': breath}, **(sway or {})}
    return {'idle': {'bones': bones}}

# ---- sway: hanging hair and trinkets listed in character.json "sway" -----------------------------

SWAY_LOOP = 12  # seconds; the 3 s and 4 s sways both fit it, so the idle loop has no seam

def layer_paths(psd, groups=False):
    """'group/sub/name' -> pixel layer (or group, with `groups`); a path that repeats is only
    reachable as path#1, path#2…"""
    found = []
    for layer in psd.descendants():
        if layer.is_group() != groups:
            continue
        names, node = [], layer
        while node is not None and node is not psd:
            names.append(node.name.strip())
            node = node.parent
        found.append(('/'.join(reversed(names)), layer))
    counts, paths = {}, {}
    for path, layer in found:
        counts[path] = counts.get(path, 0)+1
        paths[f'{path}#{counts[path]}'] = layer
    for path, layer in found:
        if counts[path] == 1:
            paths[path] = layer
    return paths

def pivot(layer, size):
    """Where a hanging part is held: the middle of its topmost band of pixels."""
    alpha = np.array((flatten(layer, size) if layer.is_group() else layer_image(layer, size)).getchannel('A'))
    rows = np.nonzero(alpha.max(1) > 16)[0]
    top = rows[0]
    band = max(6, round((rows[-1]-top)*.03))
    xs = np.nonzero(alpha[top:top+band] > 16)[1]
    return float(xs.mean()), float(top+band/2)

def under(path, groups):
    return any(path == group or path.startswith(group+'/') for group in groups)

NECK_SHARE = .35  # how much of the head's tilt the neck takes; the head turns the rest on top of it

def head_bone(folder, psd, rig, config):
    """character.json "head": the head tilting very slightly from side to side. "layers" are the
    groups or layers that move with it, "except" the ones inside them that stay on the body (a hand
    drawn in the head group), "pivot" the layer whose bottom middle it turns about (the chin, so
    it never parts from the neck) and "angle" the largest tilt in degrees. "neck" is the neck
    layer, which bends from its bottom middle by NECK_SHARE of the tilt and carries the head.
    Returns a function that says which bone a layer path hangs from, and the idle timelines."""
    if not config:
        return lambda path: 'body', {}
    layers = layer_paths(psd)
    pivot_layer, neck, groups, keep = config.get('pivot'), config.get('neck'), config.get('layers', []), config.get('except', [])
    for role, path in (('pivot', pivot_layer), ('neck', neck)):
        if (path or role == 'pivot') and path not in layers:
            raise ValueError(f'{folder.name}: head {role} "{path}" is not a layer in the PSD')
    if not groups:
        raise ValueError(f'{folder.name}: character.json "head" needs "layers"')
    def bottom(path):
        alpha = np.array(layer_image(layers[path], rig.size).getchannel('A'))
        rows = np.nonzero(alpha.max(1) > 16)[0]
        band = max(6, round((rows[-1]-rows[0])*.03))
        xs = np.nonzero(alpha[rows[-1]-band+1:rows[-1]+1] > 16)[1]
        return float(xs.mean()), float(rows[-1]-band/2)
    if neck:
        rig.bone('neck', 'body', *bottom(neck))
    rig.bone('head', 'neck' if neck else 'body', *bottom(pivot_layer))
    angle = float(config.get('angle', .5))
    # Two slow swings that both fit the 12 s loop, so it drifts rather than ticking like a metronome.
    steps = SWAY_LOOP*8
    def tilt(t):
        return angle*(.7*math.sin(2*math.pi*t/6) + .3*math.sin(2*math.pi*(t/4+.2)))
    def keys(share):
        return {'rotate': [{'time': round(SWAY_LOOP*k/steps, 4), 'value': round(share*tilt(SWAY_LOOP*k/steps), 3)} for k in range(steps+1)]}
    def home(path):
        if neck and path == neck:
            return 'neck'
        return 'head' if under(path, groups) and not under(path, keep) else 'body'
    if neck:
        return home, {'neck': keys(NECK_SHARE), 'head': keys(1-NECK_SHARE)}
    return home, {'head': keys(1)}

def sway_bones(folder, psd, rig, config, home=lambda path: 'body'):
    """One bone per listed layer, pivoting at its top; returns {id(layer): bone} and the idle timelines.
    A value is the swing in degrees, or {"angle": degrees, "parent": "other/layer"} to hang a part
    from another swaying part (a tassel from its bow), which it follows a beat behind. A part with
    no parent hangs from home(path): the head for hair, otherwise the body. "pivot": [x, y] in PSD
    pixels holds a part somewhere other than its top: an ahoge or a tail at its root. A path may also name a group (a part
    drawn as a colour layer and a line layer): everything in it moves as one piece, and a listed
    part inside it hangs from it unless it names another parent."""
    layers = {**layer_paths(psd, groups=True), **layer_paths(psd)}
    specs = {}
    for path, spec in config.items():
        if path not in layers:
            raise ValueError(f'{folder.name}: sway layer "{path}" is not in the PSD (a repeated path needs #1, #2…)')
        specs[path] = spec if isinstance(spec, dict) else {'angle': spec}
    def holder(path):
        """The closest listed group a part sits in."""
        inside = [other for other in specs if layers[other].is_group() and path.startswith(other+'/')]
        return max(inside, key=len, default=None)
    bones, motion = {}, {}
    def make(path, chain=()):
        if path in bones:
            return bones[path]
        if path in chain:
            raise ValueError(f'{folder.name}: sway parents loop through "{path}"')
        parent = specs[path].get('parent') or holder(path)
        if parent and parent not in specs:
            raise ValueError(f'{folder.name}: sway parent "{parent}" must itself be listed in "sway"')
        parent_bone = make(parent, chain+(path,)) if parent else home(path)
        index = len(bones)
        if parent:  # follow the part it hangs from, a little later
            period, phase = motion[parent][0], motion[parent][1]-.12
        else:
            period, phase = SWAY_LOOP/(3 if index % 2 == 0 else 4), (index*.37) % 1
        motion[path] = (period, phase)
        name = f'sway_{index}_{clean(path)}'  # the number keeps non-Latin layer names apart
        held = specs[path].get('pivot')
        if held is not None and not (isinstance(held, list) and len(held) == 2 and all(isinstance(v, (int, float)) for v in held)):
            raise ValueError(f'{folder.name}: sway "{path}" pivot must be [x, y] in PSD pixels')
        rig.bone(name, parent_bone, *(held or pivot(layers[path], rig.size)))
        bones[path] = name
        return name
    for path in specs:
        make(path)
    timelines = {}
    for path, (period, phase) in motion.items():
        angle = float(specs[path].get('angle', 1.5))
        steps = round(SWAY_LOOP/period*16)
        timelines[bones[path]] = {'rotate': [{'time': round(SWAY_LOOP*k/steps, 4),
            'value': round(angle*math.sin(2*math.pi*(SWAY_LOOP*k/steps/period+phase)), 3)} for k in range(steps+1)]}
    held = {}
    for path in sorted(bones, key=len):  # outer groups first, so a part listed inside one keeps its own bone
        node = layers[path]
        for layer in (node.descendants() if node.is_group() else [node]):
            held[id(layer)] = bones[path]
    return held, timelines

def build_template(folder, psd):
    """The generated v1 layout: the fixed expression list in emotion_face/emotion_brow groups."""
    size = psd.size
    rig = Rig(size)
    def static(group, prefix):
        for index, layer in enumerate(group):
            if not layer.visible or layer.name in ('emotion_face', 'emotion_brow'):
                continue
            name = f'{prefix}_{index}_{layer.name}'
            if layer.is_group():
                static(layer, name)
            else:
                rig.attach(name, name, layer_image(layer, size), True)
    for name in ('hair_back', 'body', 'head'):
        static(child(psd, name), name)
    face = child(child(psd, 'head'), 'emotion_face')
    for expression in EXPRESSIONS:
        group = child(face, expression)
        for side in ('eye_l', 'eye_r'):
            for state in ('open', 'half', 'closed'):
                rig.attach(side, f'{side}_{expression}_{state}', flatten(child(child(group, side), state), size), expression == 'idle' and state == 'open')
        for state in ('closed', 'half', 'open'):
            rig.attach('mouth', f'mouth_{expression}_{state}', layer_image(child(child(group, 'mouth'), state), size), expression == 'idle' and state == 'closed')
    brows = child(child(psd, 'head'), 'emotion_brow')
    for expression in EXPRESSIONS:
        for side in ('brow_left', 'brow_right'):
            rig.attach(side, f'{side}_{expression}', layer_image(child(child(brows, f'brow_{expression}'), side), size), expression == 'idle')
    animations = body_animations()
    for expression in EXPRESSIONS:
        keys = {side: {'attachment': [{'name': f'{side}_{expression}_open'}]} for side in ('eye_l', 'eye_r')}
        keys['mouth'] = {'attachment': [{'name': f'mouth_{expression}_closed'}]}
        for side in ('brow_left', 'brow_right'):
            if rig.has(side, f'{side}_{expression}'):
                keys[side] = {'attachment': [{'name': f'{side}_{expression}'}]}
        animations[f'face_{expression}'] = {'slots': keys}
    animations['blink'] = {'slots': {side: {'attachment': [{'time': 0, 'name': f'{side}_idle_half'}, {'time': .06, 'name': f'{side}_idle_closed'}, {'time': .13, 'name': f'{side}_idle_half'}, {'time': .20, 'name': f'{side}_idle_open'}]} for side in ('eye_l', 'eye_r')}}
    animations['lip_sync'] = {'slots': {'mouth': {'attachment': [{'time': 0, 'name': 'mouth_idle_closed'}, {'time': .15, 'name': 'mouth_idle_half'}, {'time': .62, 'name': 'mouth_idle_open'}, {'time': 1, 'name': 'mouth_idle_open'}]}}}
    rig.save(folder, animations, flatten(psd, size))

# -- hand-drawn layout: face_<expression> groups wherever the face sits in the draw order ---------

def face_name(layer):
    name = layer.name.strip().lower()
    if layer.is_group() and name.startswith('face_'):
        name = name[5:].strip('_')  # face__awkard
        return FACE_ALIASES.get(name, name)

def find(group, name):
    return next((layer for layer in group if layer.name.strip().lower() == name), None)

def state_of(layer, part):
    name = layer.name.strip().lower()
    return STATE_ALIASES.get(name[len(part)+1:]) if name.startswith(part+'_') else None

def side_of(layer):
    """eye_r / brow-r -> 'r'; every other layer (eye_l, unsided) belongs to the left slot."""
    return 'r' if re.search(r'[-_ ]r$', layer.name.strip().lower()) else 'l'

def pixels(layer):
    """The visible pixel layers that make up one part or state (the state itself may be hidden).
    A state whose layers were all hidden one by one is taken whole: it was switched off that way
    instead of at its group, and an empty state would leave the face without that mouth or lid."""
    if not layer.is_group():
        return [layer]
    return ([leaf for item in layer if item.visible for leaf in pixels(item)]
            or [leaf for item in layer for leaf in pixels(item)])

def parse_face(group):
    """face_x -> {'mouth': {state: layers}, 'eye': {state: layers}, 'brow': layers, 'extra': layers}.
    The mouth_ and eye_ states sit in a mouth / eye group or straight under the face group; anything
    else in the face group (a bead of sweat) is an extra shown only with that face."""
    mouth = find(group, 'mouth') or group
    eye = find(group, 'eye') or group
    brow = find(group, 'brow') or find(group, 'eyebrow')
    face = {'mouth': {}, 'eye': {}, 'brow': pixels(brow) if brow else [], 'extra': []}
    for layer in mouth:
        if (state := state_of(layer, 'mouth')):
            face['mouth'][state] = pixels(layer)
    base = find(eye, 'eye_base')
    states = {state: layer for layer in eye if (state := state_of(layer, 'eye'))}
    if not states and eye is not group:  # an eye group without open/half/close groups is the open eye
        states, base = {'open': eye}, None
    under = pixels(base) if base else []
    for state, layer in states.items():
        # Closed lids hide the eyeballs; open and half-open lids sit over them.
        face['eye'][state] = (under if state != 'closed' else []) + pixels(layer)
    for layer in group:
        name = layer.name.strip().lower()
        if layer.visible and name not in ('mouth', 'eye', 'brow', 'eyebrow') and not name.startswith(('mouth_', 'eye_')):
            face['extra'] += pixels(layer)
    # Tears drawn inside the eye group next to its states stay on through every blink.
    if eye is not group and base is not None:
        for layer in eye:
            if layer.visible and not layer.name.strip().lower().startswith('eye_'):
                face['extra'] += pixels(layer)
    return face

def eyes_split(faces):
    """Whether the eye layers can go to a left and a right slot by name. They can when every one
    ends in _l or _r and no group holds two layers of the same name (both eyes copied as
    eyewhite_r); otherwise both eyes are drawn together, in the PSD's own layer order."""
    for face in faces:
        for layers in face['eye'].values():
            seen = set()
            for layer in layers:
                name = layer.name.strip().lower()
                if not re.search(r'[-_ ][lr]$', name) or (id(layer.parent), name) in seen:
                    return False
                seen.add((id(layer.parent), name))
    return True

def multiplied(image, backdrop):
    """A multiply layer as an ordinary one: its colour times what lies under it in its group."""
    top, under = np.array(image).astype('float32'), np.array(backdrop).astype('float32')
    cover = under[:, :, 3:]/255
    top[:, :, :3] = top[:, :, :3]*(1-cover) + top[:, :, :3]*under[:, :, :3]/255*cover
    return Image.fromarray(np.round(top).astype('uint8'))

PET_EYE = re.compile(r'^eye_(open|half|close|closed|wink)[-_ ]([lr])$')

def pet_animations(rig, config):
    """pet_blink shuts both of the pet's eyes for a moment; pet_wink holds one eye's wink drawing
    (character.json "pet" "wink": "l" or "r") while the other stays open."""
    animations = {}
    sides = [side for side in ('l', 'r') if rig.has(f'pet_eye_{side}', f'pet_eye_{side}_open')]
    def name(side, state):
        return f'pet_eye_{side}_{state}'
    blink = {}
    for side in sides:
        slot = f'pet_eye_{side}'
        if not rig.has(slot, name(side, 'closed')):
            continue
        half = name(side, 'half') if rig.has(slot, name(side, 'half')) else name(side, 'closed')
        blink[slot] = {'attachment': [{'time': t, 'name': n} for t, n in
                       zip((0, .07, .16, .23), (half, name(side, 'closed'), half, name(side, 'open')))]}
    if blink:
        animations['pet_blink'] = {'slots': blink}
    side = config.get('wink', 'r')
    if side in sides and rig.has(f'pet_eye_{side}', name(side, 'wink')):
        animations['pet_wink'] = {'slots': {f'pet_eye_{side}': {'attachment': [
            {'time': 0, 'name': name(side, 'wink')}, {'time': 1.1, 'name': name(side, 'open')}]}}}
    return animations

def build_layered(folder, psd, composed, sway, head, skip=(), pet=None, mouth_half=True):
    """A hand-drawn PSD: each character has its own canvas and its own set of face_* groups.
    `composed` is character.json "faces": {"think": {"eye": "smile"}} builds face_think from the
    smile eyes and neutral mouth and brows. `sway` is character.json "sway" (see sway_bones),
    `head` is character.json "head" (see head_bone). `skip` lists layers or groups left out (a
    backdrop fill). `pet` is character.json "pet": {"group": "cloud", "float": 5, "wink": "r"}, a
    small companion drawn in its own group that bobs up and down by "float" PSD pixels and has
    its own eyes, layers named eye_open_l, eye_half_l, eye_close_l, eye_wink_l (and _r).
    `mouth_half` is character.json "mouth_half": false leaves the drawn mouth_half states out, so
    she talks by stretching the open mouth alone."""
    pet = pet or {}
    size = psd.size
    rig = Rig(size)
    home, head_motion = head_bone(folder, psd, rig, head)
    swaying, sway_motion = sway_bones(folder, psd, rig, sway, home)
    faces = {}
    drawn = [parse_face(layer) for layer in psd.descendants() if face_name(layer)]
    split = eyes_split(drawn)  # else both eyes share the eye_l slot and eye_r stays empty
    extras = any(face['extra'] for face in drawn)
    def composite(layers, side=None):
        image = Image.new('RGBA', size)
        for layer in layers:
            if side is None or side_of(layer) == side:
                image.alpha_composite(layer_image(layer, size))
        return image
    def add_faces(groups, bone):
        for slot in FACE_SLOTS + (('face_extra',) if extras else ()):
            rig.slot(slot, bone)
        for group in groups:
            name = face_name(group)
            if name in faces:
                raise ValueError(f'{folder.name}: two face groups both mean "{name}"')
            faces[name] = face = parse_face(group)
            for state, layers in face['mouth'].items():
                if state == 'half' and not mouth_half:
                    continue
                rig.attach('mouth', f'mouth_{name}_{state}', composite(layers), name == 'idle' and state == 'closed')
            for state, layers in face['eye'].items():
                for side in ('l', 'r') if split else ('l',):
                    rig.attach(f'eye_{side}', f'eye_{side}_{name}_{state}', composite(layers, side if split else None), name == 'idle' and state == 'open')
            for side, slot in (('l', 'brow_left'), ('r', 'brow_right')):
                rig.attach(slot, f'{slot}_{name}', composite(face['brow'], side), name == 'idle')
            rig.attach('face_extra', f'face_extra_{name}', composite(face['extra']), name == 'idle')
    def add_pet(group, prefix, parent):
        box = group.bbox
        rig.bone('pet', parent, (box[0]+box[2])/2, (box[1]+box[3])/2)
        for index, layer in enumerate(group):
            eye = PET_EYE.match(layer.name.strip().lower())
            if eye:
                slot = f'pet_eye_{eye[2]}'
                for side in ('l', 'r'):  # both eyes take their place in the draw order at the first one
                    rig.slot(f'pet_eye_{side}', 'pet')
                state = STATE_ALIASES.get(eye[1], eye[1])
                rig.attach(slot, f'{slot}_{state}', flatten([layer], size) if layer.is_group() else layer_image(layer, size), state == 'open')
            elif layer.visible:
                name = f'{prefix}_{index}_{clean(layer.name)}'
                rig.attach(name, name, flatten([layer], size) if layer.is_group() else layer_image(layer, size), True, 'pet')
    def walk(group, prefix, path=''):
        face_groups = [layer for layer in group if face_name(layer)]
        below = []  # this group's layers under the current one, for multiply layers
        for index, layer in enumerate(group):
            here = f'{path}/{layer.name.strip()}' if path else layer.name.strip()
            if under(here, skip):
                continue
            if layer.is_group() and here == pet.get('group'):
                add_pet(layer, f'{prefix}_{index}_{clean(layer.name)}', home(here))
                continue
            if face_name(layer):
                if layer is face_groups[0]:  # every face takes the place of the first one
                    add_faces(face_groups, home(here))
                continue
            if not layer.visible:
                continue
            name = f'{prefix}_{index}_{clean(layer.name)}'
            if layer.is_group():
                walk(layer, name, here)
            else:
                image = layer_image(layer, size)
                if layer.blend_mode == BlendMode.MULTIPLY:
                    image = multiplied(image, flatten(below, size))
                rig.attach(name, name, image, True, swaying.get(id(layer), home(here)))
            below.append(layer)
    walk(psd, 'psd')
    if pet and 'pet' not in rig.origins:
        raise ValueError(f'{folder.name}: pet group "{pet.get("group")}" is not in the PSD')
    if 'idle' not in faces:
        raise ValueError(f'{folder.name}: the PSD needs a face_neutral group')
    if not rig.has('eye_l', 'eye_l_idle_open') or not rig.has('mouth', 'mouth_idle_closed'):
        raise ValueError(f'{folder.name}: face_neutral needs eye_open and mouth_close')
    def pick(slot, *names):
        return next((name for name in names if rig.has(slot, name)), None)
    eye_slots = [side for side in ('eye_l', 'eye_r') if rig.attachments.get(side)]
    def lip_sync(name):
        closed, opened = pick('mouth', f'mouth_{name}_closed'), pick('mouth', f'mouth_{name}_open')
        if not closed or not opened:
            return None
        half = pick('mouth', f'mouth_{name}_half')
        middle = [{'time': .15, 'name': half}, {'time': .62, 'name': opened}] if half else [{'time': .3, 'name': opened}]
        return {'slots': {'mouth': {'attachment': [{'time': 0, 'name': closed}, *middle, {'time': 1, 'name': opened}]}}}
    def blink(name):
        """Half-open lids are for blinking only, never a face's open eye. Every face blinks half ->
        closed -> half -> open, borrowing the neutral lids where it has none of its own."""
        keys = {}
        for side in eye_slots:
            shut = pick(side, f'{side}_{name}_closed')
            if shut and not rig.has(side, f'{side}_{name}_open'):  # drawn with her eyes shut: they stay shut
                keys[side] = {'attachment': [{'time': 0, 'name': shut}, {'time': .2, 'name': shut}]}
                continue
            opened = pick(side, f'{side}_{name}_open', f'{side}_idle_open')
            half = pick(side, f'{side}_{name}_half', f'{side}_idle_half')
            closed = pick(side, f'{side}_{name}_closed', f'{side}_idle_closed')
            if not closed:
                return None
            frames = zip((0, .06, .13, .20), (half, closed, half, opened)) if half else zip((0, .1, .16), (closed, closed, opened))
            keys[side] = {'attachment': [{'time': t, 'name': n} for t, n in frames]}
        return {'slots': keys}
    # Faces she has no drawing for, put together from parts of drawn ones (character.json "faces").
    parts = {name: {'eye': name, 'mouth': name, 'brow': name} for name in faces}
    for name, spec in composed.items():
        name = FACE_ALIASES.get(name.lower(), name.lower())
        if name in faces:
            raise ValueError(f'{folder.name}: face "{name}" is drawn in the PSD; drop it from character.json "faces"')
        unknown = set(spec) - {'eye', 'mouth', 'brow'}
        if unknown:
            raise ValueError(f'{folder.name}: face "{name}" can only borrow eye, mouth or brow, not {", ".join(sorted(unknown))}')
        sources = {part: FACE_ALIASES.get(spec.get(part, 'idle').lower(), spec.get(part, 'idle').lower()) for part in ('eye', 'mouth', 'brow')}
        for source in sources.values():
            if source not in faces:
                raise ValueError(f'{folder.name}: face "{name}" borrows from "{source}", which the PSD has no face_ group for')
        parts[name] = sources
    motion = {**head_motion, **sway_motion}
    if pet:
        rise, steps = float(pet.get('float', 5))/2, SWAY_LOOP*4
        motion['pet'] = {'translate': [{'time': k/4, 'x': 0, 'y': round(rise*math.sin(2*math.pi*k/16), 3)} for k in range(steps+1)]}
    animations = body_animations(motion)
    animations.update(pet_animations(rig, pet))
    for name, source in parts.items():
        eye, mouth, brow = source['eye'], source['mouth'], source['brow']
        # A face drawn only with closed eyes (a beaming smile) holds them shut.
        keys = {side: {'attachment': [{'name': pick(side, f'{side}_{eye}_open', f'{side}_{eye}_closed', f'{side}_idle_open')}]} for side in eye_slots}
        keys['mouth'] = {'attachment': [{'name': pick('mouth', f'mouth_{mouth}_closed', f'mouth_{mouth}_open', 'mouth_idle_closed')}]}
        for slot in ('brow_left', 'brow_right'):
            keys[slot] = {'attachment': [{'name': pick(slot, f'{slot}_{brow}', f'{slot}_idle')}]}
        if extras:  # every face says so, so one face's sweat never stays on the next
            keys['face_extra'] = {'attachment': [{'name': pick('face_extra', f'face_extra_{name}')}]}
        animations[f'face_{name}'] = {'slots': keys}
        # Faces with their own open mouth or closed lids talk and blink with them.
        if name != 'idle' and mouth != 'idle' and (anim := lip_sync(mouth)):
            animations[f'lip_sync_{name}'] = anim
        if name != 'idle' and (anim := blink(eye)):
            animations[f'blink_{name}'] = anim
    animations['lip_sync'] = lip_sync('idle') or {'slots': {}}
    if (anim := blink('idle')):
        animations['blink'] = anim
    rig.save(folder, animations, rig.still())

def build(folder):
    psd = PSDImage.open(psd_path(folder))
    config = manifest(folder)
    composed, sway, head = config.get('faces', {}), config.get('sway', {}), config.get('head', {})
    skip, pet = config.get('skip', []), config.get('pet')
    if any(face_name(layer) for layer in psd.descendants()):
        # The backdrop fill at the very bottom of the PSD never goes in, shown or hidden.
        if len(psd) and psd[0].name.strip().lower() == 'fill':
            skip = [*skip, psd[0].name.strip()]
        build_layered(folder, psd, composed, sway, head, skip, pet, config.get('mouth_half', True))
    elif composed or sway or head or skip or pet:
        raise ValueError(f'{folder.name}: character.json "faces", "sway", "head", "skip" and "pet" need a PSD with face_ groups')
    else:
        build_template(folder, psd)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('character',nargs='?',default='all',choices=['all',*FEATURES])
    parser.add_argument('--init',action='store_true')
    args=parser.parse_args()
    for ident in FEATURES if args.character=='all' else [args.character]:
        folder=ROOT/'characters'/ident
        if args.init:
            initialize(folder)
        build(folder)

if __name__=='__main__':
    main()
