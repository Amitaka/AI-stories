/** Recorded ambient beds in public/ambient/ (from the Moodist project; Pixabay Content License / CC0). */
export interface Ambient {
  id: string
  label: string
}

/** Silence: the bed fades out and nothing is loaded. */
export const NO_AMBIENT = 'none'

export const AMBIENTS: Ambient[] = [
  { id: NO_AMBIENT, label: '無環境音' },
  { id: 'rain-on-window', label: '窗邊細雨' },
  { id: 'light-rain', label: '小雨' },
  { id: 'rain-on-tent', label: '帳篷上的雨' },
  { id: 'thunder', label: '雷雨' },
  { id: 'wind', label: '風聲' },
  { id: 'wind-in-trees', label: '林間的風' },
  { id: 'waves', label: '海浪' },
  { id: 'river', label: '溪流' },
  { id: 'crickets', label: '蟲鳴' },
  { id: 'campfire', label: '營火' },
  { id: 'night-village', label: '夜晚的村子' },
  { id: 'inside-a-train', label: '夜行列車' },
  { id: 'cafe', label: '咖啡廳' },
  { id: 'vinyl-effect', label: '黑膠唱片' },
]

export const DEFAULT_AMBIENT = 'rain-on-window'

export function ambientById(id: string | undefined): Ambient {
  return AMBIENTS.find(a => a.id === id) ?? AMBIENTS.find(a => a.id === DEFAULT_AMBIENT)!
}
