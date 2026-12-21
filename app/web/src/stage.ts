import { characterPrefix } from './character'
import * as spine from '@esotericsoftware/spine-webgl'

// Idle, emotion, blink, lip sync (topmost). AIRI puts blink under emotion, which stops every
// expression from blinking; idle's half/closed lids cover all of them, so blink sits above.
const IDLE_TRACK = 0
const EMOTION_TRACK = 1
const BLINK_TRACK = 2
const LIP_TRACK = 3
/** A companion drawn beside her (GPT's cloud) blinks and winks on its own track. */
const PET_TRACK = 4
/** Which eyes blink per face (default both): the squint doesn't, the wink keeps its closed eye. */
const BLINK_EYES: Record<string, 'l' | 'r' | 'none'> = {
  flabbergasted: 'none',
  playful: 'l',
}

/** `blink` limited to one eye's slots. */
function oneEyeBlink(data: spine.SkeletonData, blink: spine.Animation, side: 'l' | 'r') {
  const timelines = blink.timelines.filter(t =>
    !(t instanceof spine.AttachmentTimeline) || data.slots[t.slotIndex].name.startsWith(`eye_${side}`))
  return new spine.Animation(`${blink.name}_${side}`, timelines, blink.duration)
}
const MIX = 0.3
/** The CSS stage is this wide for its height; art drawn on a wider canvas widens it. */
const STAGE_RATIO = 660 / 1020
/**
 * The stage is as tall as a 2040 px PSD (1020 in the rig). A taller canvas keeps the same pixel
 * size and top edge: what it adds at the bottom goes below the floor, so characters drawn side by
 * side at one scale stand at that scale.
 */
const STAGE_RIG_HEIGHT = 1020

/**
 * Story emotion tag -> the faces to hold, in order of preference. Each character's PSD draws its
 * own set of faces, so a tag settles on the first one she has, or her neutral face. Emotions only
 * change the face; the body never sways.
 */
const EMOTIONS: Record<string, string[]> = {
  neutral: [],
  happy: ['happy', 'smile'],
  smile: ['smile', 'happy'],
  playful: ['playful', 'smile'],
  sad: ['unhappy', 'crying', 'worry'],
  crying: ['crying', 'unhappy'],
  unhappy: ['unhappy', 'worry'],
  angry: ['angry'],
  think: ['think'],
  surprise: ['surprise', 'flabbergasted'],
  flabbergasted: ['flabbergasted', 'surprise', 'awkward'],
  awkward: ['awkward', 'worry', 'nervous'],
  worry: ['worry', 'awkward', 'unhappy'],
  nervous: ['nervous', 'awkward', 'worry'],
  fear: ['fear', 'nervous', 'worry', 'awkward'],
  question: [],
  curious: ['curious', 'smile'],
  expressionless: ['expressionless'],
}

/**
 * Mouth attachments swapped out of expressions at load time. The playful face sticks the tongue
 * out, which fights the lip-sync mouth while she talks; its wink stays.
 */
const MOUTH_OVERRIDES: Record<string, Record<string, string>> = {
  face_playful: { 'face/mouth_playful': 'face/mouth_smile' },
}

function overrideMouths(data: spine.SkeletonData) {
  const mouth = data.findSlot('mouth')
  if (!mouth)
    return
  for (const [animName, swaps] of Object.entries(MOUTH_OVERRIDES)) {
    const anim = data.findAnimation(animName)
    for (const timeline of anim?.timelines ?? []) {
      if (timeline instanceof spine.AttachmentTimeline && timeline.slotIndex === mouth.index) {
        timeline.attachmentNames = timeline.attachmentNames.map(n => (n && swaps[n]) || n)
      }
    }
  }
}

/** The open mouth's height on the softest syllable, as a share of the drawing. */
const MOUTH_MIN_HEIGHT = 0.6

/**
 * A mouth drawing's own frame in the slot's bone space: origin halfway between its corners,
 * x along the line joining them. Shrinking along y keeps both corners where they were drawn.
 */
interface MouthFrame { x: number, y: number, rotation: number }

/** Texture pixels per atlas page, read once for finding mouth corners. */
function pagePixels() {
  const pages = new Map<spine.TextureAtlasPage, ImageData | null>()
  return (page: spine.TextureAtlasPage) => {
    if (!pages.has(page)) {
      let data: ImageData | null = null
      try {
        const image = page.texture?.getImage() as CanvasImageSource & { width: number, height: number } | undefined
        if (image) {
          const canvas = document.createElement('canvas')
          canvas.width = image.width
          canvas.height = image.height
          const g = canvas.getContext('2d', { willReadFrequently: true })!
          g.drawImage(image, 0, 0)
          data = g.getImageData(0, 0, canvas.width, canvas.height)
        }
      }
      catch {}
      pages.set(page, data)
    }
    return pages.get(page)
  }
}

/**
 * The corners are the outermost dark line pixels at each end of the drawing; the soft lip
 * shading around it is too pale to count. A drawing whose corners can't be read keeps its own
 * centre and tilt.
 */
function mouthFrame(a: spine.RegionAttachment, read: ReturnType<typeof pagePixels>): MouthFrame {
  const own = { x: a.x, y: a.y, rotation: a.rotation }
  const region = a.region
  if (!(region instanceof spine.TextureAtlasRegion) || region.degrees)
    return own
  const image = read(region.page)
  if (!image)
    return own
  const ink: [number, number][] = []
  for (let py = 0; py < region.height; py++) {
    for (let px = 0; px < region.width; px++) {
      const i = ((region.y + py) * image.width + region.x + px) * 4
      const [r, g, b, alpha] = image.data.subarray(i, i + 4)
      if (alpha >= 150 && (r + g + b) / 3 < 110)
        ink.push([px, py])
    }
  }
  if (ink.length < 2)
    return own
  const xs = ink.map(([x]) => x)
  const lo = Math.min(...xs)
  const hi = Math.max(...xs)
  const toBone = (pts: [number, number][]) => {
    const px = pts.reduce((s, [x]) => s + x, 0) / pts.length
    const py = pts.reduce((s, [, y]) => s + y, 0) / pts.length
    // Region pixel -> attachment space (y up) -> the slot's bone space.
    const lx = (-0.5 + (region.offsetX + px + 0.5) / region.originalWidth) * a.width * a.scaleX
    const ly = (-0.5 + (region.offsetY + region.height - py - 0.5) / region.originalHeight) * a.height * a.scaleY
    const r = a.rotation * spine.MathUtils.degRad
    return [a.x + lx * Math.cos(r) - ly * Math.sin(r), a.y + lx * Math.sin(r) + ly * Math.cos(r)]
  }
  const [lx, ly] = toBone(ink.filter(([x]) => x <= lo + 1))
  const [rx, ry] = toBone(ink.filter(([x]) => x >= hi - 1))
  if (rx - lx < 1)
    return own
  return { x: (lx + rx) / 2, y: (ly + ry) / 2, rotation: Math.atan2(ry - ly, rx - lx) * spine.MathUtils.radDeg }
}

/**
 * Puts the mouth slot on its own bone, so the open drawing can be shorter on soft syllables and
 * full height on loud ones. Each drawing is re-expressed in its own MouthFrame; the bone takes the
 * frame of whichever drawing is showing, so it looks exactly as drawn until it is scaled.
 */
function addMouthBone(data: spine.SkeletonData) {
  const slot = data.findSlot('mouth')
  if (!slot || data.findBone('mouth'))
    return undefined
  const attachments = new Set<spine.RegionAttachment>()
  let open: spine.RegionAttachment | undefined
  for (const skin of data.skins) {
    for (const entry of skin.getAttachments()) {
      if (entry.slotIndex !== slot.index || !(entry.attachment instanceof spine.RegionAttachment))
        continue
      attachments.add(entry.attachment)
      if (entry.name === 'mouth_idle_open')
        open = entry.attachment
    }
  }
  if (!open)
    return undefined
  const read = pagePixels()
  const frames = new Map<spine.Attachment, MouthFrame>()
  for (const a of attachments)
    frames.set(a, mouthFrame(a, read))
  const setup = frames.get(open)!
  const bone = new spine.BoneData(data.bones.length, 'mouth', slot.boneData)
  bone.x = setup.x
  bone.y = setup.y
  bone.rotation = setup.rotation
  data.bones.push(bone)
  slot.boneData = bone
  for (const [a, f] of frames as Map<spine.RegionAttachment, MouthFrame>) {
    const r = f.rotation * spine.MathUtils.degRad
    const dx = a.x - f.x
    const dy = a.y - f.y
    a.x = dx * Math.cos(r) + dy * Math.sin(r)
    a.y = -dx * Math.sin(r) + dy * Math.cos(r)
    a.rotation -= f.rotation
    a.updateRegion()
  }
  return { bone: bone.name, frames }
}

/**
 * Talking with two drawn mouths, the way anime 口パク does it: the mouth opens as each syllable
 * swells and shuts in the dip before the next, held a few frames each way so it never flickers.
 * Loudness alone would leave it open through a whole loud phrase.
 */
class MouthDriver {
  /** Not quieter than this to open, below this always shuts. */
  static readonly OPEN_FLOOR = 0.2
  static readonly CLOSE_FLOOR = 0.1
  /** Shut once the syllable falls under this share of its peak. */
  static readonly DIP = 0.50
  /** Open again once it climbs this far above the dip. */
  static readonly RISE = 0.08
  static readonly MIN_OPEN = 0.06
  static readonly MIN_SHUT = 0.06

  open = false
  /** 0..1, how wide while open. */
  amount = 0
  private held = 0
  /** The syllable's peak while open, the dip's floor while shut. */
  private edge = 0

  step(level: number, delta: number) {
    const D = MouthDriver
    this.held += delta
    if (this.open) {
      this.edge = Math.max(this.edge, level)
      if (this.held >= D.MIN_OPEN && (level < D.CLOSE_FLOOR || level < this.edge * D.DIP))
        this.toggle(level)
    }
    else {
      this.edge = Math.min(this.edge, level)
      if (this.held >= D.MIN_SHUT && level > D.OPEN_FLOOR && level > this.edge + D.RISE)
        this.toggle(level)
    }
    const target = this.open ? Math.min(1, Math.max(0, (level - 0.2) / 0.8)) : 0
    this.amount += (target - this.amount) * Math.min(1, delta * 25)
  }

  private toggle(level: number) {
    this.open = !this.open
    this.held = 0
    this.edge = level
  }
}

/** Where a lip_sync first leaves the closed mouth (its half mouth if drawn, else the open one). */
function openStart(lipSync: spine.Animation) {
  const timeline = lipSync.timelines.find(t => t instanceof spine.AttachmentTimeline) as spine.AttachmentTimeline | undefined
  return timeline && timeline.frames.length > 1 ? timeline.frames[1] / lipSync.duration : 0.3
}

/** Widen the stage to the art's own proportions when it is wider than the default, keeping her height. */
function fitArt(canvas: HTMLCanvasElement, ratio: number) {
  if (ratio > STAGE_RATIO)
    canvas.style.aspectRatio = String(ratio)
  else
    canvas.style.removeProperty('aspect-ratio')
}

export class CharacterStage {
  private canvasApp?: spine.SpineCanvas
  private disposed = false
  private still = false
  /** How tall she stands for the stage's height (character.json "height"); her feet stay on the floor. */
  private height = 1
  /** PSD pixels she stands lower by, at the same size (character.json "drop"). */
  private drop = 0
  private skeleton?: spine.Skeleton
  /** Atlases built by character_art.py are premultiplied; older ones are straight alpha. */
  private pma = false
  private state?: spine.AnimationState
  /** Lip sync and blinks per face; faces without their own use the neutral ones (key ''). */
  private lipSyncs = new Map<string, spine.Animation>()
  private blinks = new Map<string, Partial<Record<'both' | 'l' | 'r', spine.Animation>>>()
  private blinkIn = 3
  private petBlink?: spine.Animation
  private petWink?: spine.Animation
  private petBlinkIn = 4.5
  private emotion = 'neutral'
  /** The face held for the current emotion ('' = neutral). */
  private face = ''
  /** Speech loudness (0 silent, about 1 in ordinary speech); set every frame by the voice analyser. */
  mouth = 0
  private mouthDriver = new MouthDriver()
  private mouthBone?: spine.Bone
  private mouthSlot?: spine.Slot
  private mouthFrames = new Map<spine.Attachment, MouthFrame>()
  ready: Promise<void>

  constructor(private canvas: HTMLCanvasElement, private prefix = characterPrefix) {
    this.ready = this.load(canvas)
  }

  private async load(canvas: HTMLCanvasElement) {
    // A rebuilt rig gets a new URL, so a cached old texture can never be paired with a new atlas.
    const { version, still, height, drop } = await fetch(`${this.prefix}/api/rig`, { cache: 'no-store' }).then(r => r.json())
    if (this.disposed) return
    this.height = Number(height) > 0 ? Number(height) : 1
    this.drop = Number(drop) || 0
    // Each character.json says whether her PSD is ready to animate or shows as a still portrait.
    if (still) {
      this.still = true
      return this.loadStill(canvas)
    }
    await new Promise<void>((resolve, reject) => {
      const app: spine.SpineCanvasApp = {
        loadAssets: (sc) => {
          sc.assetManager.loadJson('character.json')
          sc.assetManager.loadTextureAtlas('character.atlas')
        },
        initialize: (sc) => {
          const atlas = sc.assetManager.require('character.atlas') as spine.TextureAtlas
          // The texture is drawn at 2x the rig; mipmaps keep lines smooth when she is shown smaller.
          for (const page of atlas.pages)
            page.texture?.setFilters(spine.TextureFilter.MipMapLinearLinear, spine.TextureFilter.Linear)
          this.pma = atlas.pages.every(page => page.pma)
          const data = new spine.SkeletonJson(new spine.AtlasAttachmentLoader(atlas))
            .readSkeletonData(sc.assetManager.require('character.json'))
          overrideMouths(data)
          const mouthBone = addMouthBone(data)
          fitArt(canvas, data.width / Math.min(data.height, STAGE_RIG_HEIGHT))
          this.skeleton = new spine.Skeleton(data)
          this.skeleton.setToSetupPose()
          this.mouthBone = mouthBone ? this.skeleton.findBone(mouthBone.bone) ?? undefined : undefined
          this.mouthFrames = mouthBone?.frames ?? new Map()
          this.mouthSlot = this.skeleton.findSlot('mouth') ?? undefined
          const stateData = new spine.AnimationStateData(data)
          stateData.defaultMix = MIX
          this.state = new spine.AnimationState(stateData)
          this.state.setAnimation(IDLE_TRACK, 'idle', true)
          // The emotion track always holds a face, neutral included: blink and lip sync stop short of
          // their last key, and only a face playing underneath puts the eyes and mouth back.
          if (data.findAnimation('face_idle'))
            this.state.setAnimation(EMOTION_TRACK, 'face_idle', true)
          for (const anim of data.animations) {
            const lip = /^lip_sync(?:_(.+))?$/.exec(anim.name)
            if (lip)
              this.lipSyncs.set(lip[1] ?? '', anim)
            const blink = /^blink(?:_(.+))?$/.exec(anim.name)
            if (blink)
              this.blinks.set(blink[1] ?? '', { both: anim, l: oneEyeBlink(data, anim, 'l'), r: oneEyeBlink(data, anim, 'r') })
          }
          this.petBlink = data.findAnimation('pet_blink') ?? undefined
          this.petWink = data.findAnimation('pet_wink') ?? undefined
          resolve()
        },
        update: (_sc, delta) => this.update(delta),
        render: (sc) => this.render(sc),
        error: (_sc, errors) => reject(new Error(Object.values(errors).join('; '))),
      }
      this.canvasApp = new spine.SpineCanvas(canvas, {
        app,
        pathPrefix: `${this.prefix}/rig/v/${version}/`,
        // Spine's blending leaves premultiplied colour in the canvas either way; say so to the page.
        webglConfig: { alpha: true, premultipliedAlpha: true },
      })
    })
  }

  /**
   * The still is the flattened PSD, 2x the rig with the same framing, so fitting its height and
   * standing it bottom-centre matches where the rig would be drawn. Emotions and lip sync have
   * nothing to drive and are ignored.
   */
  private async loadStill(canvas: HTMLCanvasElement) {
    const url = `${this.prefix}/still`
    const img = new Image()
    img.src = url
    await img.decode()
    if (this.disposed) return
    fitArt(canvas, img.naturalWidth / img.naturalHeight)
    canvas.style.background = `url("${url}") center bottom / auto ${this.height * 100}% no-repeat`
  }

  dispose() {
    if (this.still)
      this.canvas?.style.removeProperty('background')
    this.canvas?.style.removeProperty('aspect-ratio')
    this.disposed = true
    this.canvasApp?.dispose()
    this.canvasApp = undefined
  }

  setEmotion(tag: string) {
    if (!this.state || tag === this.emotion)
      return
    this.emotion = tag
    const data = this.skeleton!.data
    this.face = (EMOTIONS[tag] ?? []).find(face => data.findAnimation(`face_${face}`)) ?? ''
    const face = `face_${this.face || 'idle'}`
    if (data.findAnimation(face))
      this.state.setAnimation(EMOTION_TRACK, face, true)
    else
      this.state.setEmptyAnimation(EMOTION_TRACK, MIX)
    // A blink or an open mouth caught mid-way carries on with the new face's drawings, so the old
    // face's lids and mouth never show on it.
    const blinking = this.state.getCurrent(BLINK_TRACK)
    // The tracks are cleared first: an entry replaced before it was ever drawn hands the track
    // back to whatever it was mixing from, which would be the old face again.
    if (blinking) {
      this.state.clearTrack(BLINK_TRACK)
      this.blink(blinking.trackTime)
    }
    const lip = this.state.getCurrent(LIP_TRACK)
    const lipSync = this.lipSyncs.get(this.face) ?? this.lipSyncs.get('')
    if (lip?.animation && lipSync && lip.animation !== lipSync) {
      // An old mouth that was already closing is simply dropped.
      this.state.clearTrack(LIP_TRACK)
      if ([...this.lipSyncs.values()].includes(lip.animation))
        this.talkWith(lipSync).trackTime = lip.trackTime / lip.animation.duration * lipSync.duration
    }
    if (this.petWinks())
      this.petPlay(this.petWink!)
  }

  /** Blinks with the current face's lids, from `time` into the blink. */
  private blink(time = 0) {
    const blinks = this.blinks.get(this.face) ?? this.blinks.get('')
    let eyes: 'both' | 'l' | 'r' | 'none' = BLINK_EYES[this.face] ?? 'both'
    // A hand-drawn face has its own open drawing for the other eye too: it is no wink, both blink.
    if ((eyes === 'l' || eyes === 'r') && this.skeleton) {
      const other = eyes === 'l' ? 'r' : 'l'
      if (this.skeleton.getAttachmentByName(`eye_${other}`, `eye_${other}_${this.face}_open`))
        eyes = 'both'
    }
    const blink = eyes === 'none' ? undefined : blinks?.[eyes]
    if (!blink) {
      this.state!.clearTrack(BLINK_TRACK)
      return
    }
    const entry = this.state!.setAnimationWith(BLINK_TRACK, blink, false)
    entry.mixDuration = 0
    entry.trackTime = time
    // Stop before blink's last key (open lids) so the face's own eyes come straight back. A slow
    // frame can step past the end before the track is cleared; it still shows the half lids.
    entry.trackEnd = entry.animationEnd = blink.duration - 0.04
  }

  /** lip_sync is a mouth-open scale, not a clip: it is held still and sought to how far open the mouth is. */
  private talkWith(lipSync: spine.Animation) {
    const entry = this.state!.setAnimationWith(LIP_TRACK, lipSync, false)
    entry.timeScale = 0
    entry.mixDuration = 0
    return entry
  }

  /** Her companion winks along whenever she is playful, with or without a playful face of her own. */
  private petWinks() {
    return this.emotion === 'playful' && !!this.petWink
  }

  /** These end on the open eyes and hold them, so nothing has to put them back. */
  private petPlay(anim: spine.Animation) {
    this.petBlinkIn = anim.duration + 2 + Math.random() * 4
    this.state!.setAnimationWith(PET_TRACK, anim, false).mixDuration = 0
  }

  private update(delta: number) {
    const { skeleton, state } = this
    if (!skeleton || !state)
      return
    const blinks = this.blinks.get(this.face) ?? this.blinks.get('')
    if (blinks?.both && (this.blinkIn -= delta) <= 0) {
      this.blinkIn = blinks.both.duration + 2 + Math.random() * 4
      this.blink()
    }
    const pet = this.petWinks() ? this.petWink : this.petBlink
    if (pet && (this.petBlinkIn -= delta) <= 0)
      this.petPlay(pet)
    // A face with its own open mouth talks with it; the others talk with the neutral mouth.
    const lipSync = this.lipSyncs.get(this.face) ?? this.lipSyncs.get('')
    const current = state.getCurrent(LIP_TRACK)?.animation
    const talking = !!current && [...this.lipSyncs.values()].includes(current)
    const mouth = this.mouthDriver
    mouth.step(this.mouth, delta)
    if (lipSync && (mouth.open || this.mouth > 0.02)) {
      let entry = state.getCurrent(LIP_TRACK)
      if (entry?.animation !== lipSync)
        entry = this.talkWith(lipSync)
      const start = openStart(lipSync)
      entry.trackTime = (mouth.open ? start + (1 - start) * mouth.amount : 0) * lipSync.duration
    }
    else if (talking) {
      state.setEmptyAnimation(LIP_TRACK, 0.06)
    }
    state.update(delta)
    state.apply(skeleton)
    // The open drawing grows with loudness; the half drawing and closed lips stay as drawn.
    // It shrinks across the line between its corners, so both corners stay where they were drawn.
    const drawn = this.mouthSlot?.attachment
    const frame = drawn && this.mouthFrames.get(drawn)
    if (this.mouthBone && frame) {
      const jaw = mouth.open && drawn.name.endsWith('_open') ? mouth.amount : 1
      this.mouthBone.x = frame.x
      this.mouthBone.y = frame.y
      this.mouthBone.rotation = frame.rotation
      this.mouthBone.scaleY = MOUTH_MIN_HEIGHT + (1 - MOUTH_MIN_HEIGHT) * jaw
    }
    skeleton.updateWorldTransform(spine.Physics.update)
  }

  private render(sc: spine.SpineCanvas) {
    const { skeleton } = this
    if (!skeleton)
      return
    const renderer = sc.renderer
    renderer.resize(spine.ResizeMode.Expand)
    // The rig is half the PSD's pixels with its origin at the bottom centre; stand it on the canvas floor.
    const h = renderer.camera.viewportHeight
    const shown = Math.min(skeleton.data.height, STAGE_RIG_HEIGHT)
    const scale = h / shown * this.height
    skeleton.scaleX = skeleton.scaleY = scale
    skeleton.x = 0
    skeleton.y = -h / 2 - (skeleton.data.height - shown + this.drop / 2) * scale
    sc.gl.clearColor(0, 0, 0, 0)
    sc.gl.clear(sc.gl.COLOR_BUFFER_BIT)
    renderer.begin()
    renderer.drawSkeleton(skeleton, this.pma)
    renderer.end()
  }
}
