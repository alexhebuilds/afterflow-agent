export type DigitalHumanState =
  | 'idle'
  | 'listening'
  | 'thinking'
  | 'speaking'
  | 'comforting'
  | 'success'
  | 'welcome'

export interface DigitalHumanMedia {
  state: DigitalHumanState
  src: string
  loop: boolean
  preload: 'auto' | 'metadata'
}

export const digitalHumanPoster = '/digital-human/xiaoxu-poster.jpg'

export const digitalHumanMedia: DigitalHumanMedia[] = [
  { state: 'idle', src: '/digital-human/xiaoxu-idle.mp4', loop: true, preload: 'auto' },
  { state: 'listening', src: '/digital-human/xiaoxu-listening.mp4', loop: true, preload: 'metadata' },
  { state: 'thinking', src: '/digital-human/xiaoxu-thinking.mp4', loop: true, preload: 'metadata' },
  { state: 'speaking', src: '/digital-human/xiaoxu-speaking.mp4', loop: true, preload: 'metadata' },
  { state: 'comforting', src: '/digital-human/xiaoxu-comforting.mp4', loop: true, preload: 'metadata' },
  { state: 'success', src: '/digital-human/xiaoxu-success.mp4', loop: false, preload: 'metadata' },
  { state: 'welcome', src: '/digital-human/xiaoxu-welcome.mp4', loop: false, preload: 'auto' },
]
