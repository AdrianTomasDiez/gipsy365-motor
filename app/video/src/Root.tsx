import { Composition } from 'remotion'
import React from 'react'
import { Promo, DURATION } from './Promo'
import { Partido, partido } from './tiktok/Partido'

// Vertical (9:16) para X, TikTok, Reels y Shorts. La música (public/music.mp3) es opcional.
void React
export const Root = () => (
  <>
    <Composition id="Promo" component={Promo} durationInFrames={DURATION} fps={30} width={1080} height={1920} defaultProps={{ music: true, voice: true }} />
    {/* Vídeo diario de datos (TikTok, Reels, Shorts): guiones/<slug>.json → voz_partido.py → src/tiktok/actual.json */}
    <Composition id="Partido" component={Partido} durationInFrames={partido.total} fps={30} width={1080} height={1920} />
  </>
)
