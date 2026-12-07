import { AutoTrpg } from './autotrpg'
import type { AudioMix } from './audio'
import type { PairHooks } from './pairplay'

export class TrioTrpg extends AutoTrpg {
  constructor(mix: AudioMix, hooks: PairHooks) {
    super(mix, hooks, '/api/trio')
  }

  get isTrio() { return true }
}
