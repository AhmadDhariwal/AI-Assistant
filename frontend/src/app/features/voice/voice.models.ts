/** Values for the Phase 5 voice components. They mirror `voice/advanced` and are not connected. */
export type VoiceState =
  | 'off'
  | 'listening'
  | 'hearing'
  | 'recognising'
  | 'confirming'
  | 'replying'
  | 'speaking'
  | 'interrupted'
  | 'paused'
  | 'failed';

export type DeviceProblem =
  | 'removed'
  | 'changed'
  | 'busy'
  | 'stalled'
  | 'muted'
  | 'unavailable';

export type VoiceAction =
  | 'start'
  | 'finish'
  | 'pause'
  | 'resume'
  | 'interrupt'
  | 'stop_speaking'
  | 'turn_off';
