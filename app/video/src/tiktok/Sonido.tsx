// Todo lo que suena además de la voz, que es la que manda: música de ascensor, constante y muy por debajo (que nunca sea la protagonista), y unos pocos efectos.
import React from 'react'
import { Html5Audio, Sequence, staticFile } from 'remotion'
import type { Partido } from './types'

void React
export const HEART = 22 // fotogramas entre latidos: la imagen late a la vez (Last, en Escenas.tsx)
const BED = 0.07 // con las pistas de musica.py queda unos 24 dB por debajo de la voz; a 18 se quejó el dueño de que estaba «súper fuerte» (23/12/2026)

const tense = (p: Partido, n: number) => {
  const { viz } = p.beats[n]
  return (viz.kind === 'last' && !viz.end) || (viz.kind === 'clock' && p.beats[n + 1]?.viz.kind === 'last')
}
// por fotograma, de 0 a 1: siempre la misma, menos en la tensión (`tense`) y en el tiro decisivo (`power: 0`), que se va, y cuando la voz habla bajito, que se agacha con ella
const curve = (p: Partido) => {
  const loud = (a: string) => {
    const said = [...a].map(Number).filter((v) => v >= 2)
    return said.length ? said.reduce((x, v) => x + v, 0) / said.length : 0
  }
  const usual = loud(p.amp) || 1
  let n = 0
  let on = 1
  let under = 1
  return Array.from({ length: p.total }, (_, x) => {
    while (p.beats[n + 1] && p.beats[n + 1].from <= x) n++
    const b = p.beats[n]
    on += Math.max(-1 / 20, Math.min(p.beats[n - 1]?.tense ? 1 / 12 : 1 / 40, (b.tense ? 0 : (b.power ?? 1)) - on)) // al resolverse la tensión vuelve de golpe
    under += (Math.min(1, Math.max(0.4, loud(p.amp.slice(Math.max(0, x - 25), x + 26)) / usual)) - under) * 0.08
    return on * under * Math.min(1, (p.total - x) / 24)
  })
}

// [en qué fotograma de la escena, qué suena, volumen, velocidad]
type Hit = [number, string, number, number?]
const hits = (p: Partido, n: number): Hit[] => {
  const b = p.beats[n]
  const { viz } = b
  const long = (p.beats[n + 1]?.from ?? p.total) - b.from
  const out: Hit[] = (b.sfx ?? []).map((s) => [0, s, 0.27])
  if (b.tense && !tense(p, n)) {
    let first = n
    while (p.beats[first - 1]?.tense) first--
    const gone = b.from - p.beats[first].from // el latido sigue de una escena a otra, creciendo y sin perder el paso
    for (let k = Math.ceil(gone / HEART); k * HEART - gone < long; k++) out.push([k * HEART - gone, 'heart', Math.min(0.6, 0.3 + 0.04 * k)])
  }
  if (tense(p, n)) for (let k = 0; k * HEART < long; k++) out.push([k * HEART, 'heart', Math.min(0.9, 0.6 + 0.07 * k)])
  if (viz.kind === 'last') {
    if (viz.end === 'in') out.push([0, 'swish', 0.45], [1, 'boom', 0.2], [2, 'crowd', 0.3])
    else if (viz.end === 'out') out.push([0, 'clank', 0.6], [3, 'ooh', 0.33])
    return out
  }
  if ('fx' in viz && viz.fx) out.push([viz.kind === 'count' ? 15 : (viz.gap ?? 0), 'confetti', 0.3])
  if (viz.kind === 'clock') for (let k = 0; k < long; k += k < 24 ? 3 : 15) out.push([k, k % 2 ? 'tock' : 'tick', k < 24 ? 0.12 : 0.22]) // el reloj, corriendo y luego a su ritmo
  if (viz.kind === 'shot') out.push([26, 'swish', 0.45])
  if (viz.kind === 'upset' && viz.fall) out.push([12, 'boom', 0.38])
  if (viz.kind === 'rain') for (let i = 0; i < Math.min(viz.n, 16); i++) out.push([Math.round(10 + (i * 62) / Math.min(viz.n, 16)), 'swish', 0.15])
  if (viz.kind === 'tries') {
    viz.rows.slice(viz.still ?? 0).forEach(({ shots }) => {
      const step = shots.length > 7 ? 3 : 6 // como en Tries (Escenas.tsx)
      shots.forEach((ok, k) => out.push([5 + k * step, ok ? 'pop' : 'clank', 0.18, ok ? 0.8 + 0.06 * k : 1.5]))
    })
  }
  if (viz.kind === 'gift') out.push([0, 'gift', 0.18])
  return out
}

export const Sonido = ({ p }: { p: Partido }) => {
  const line = curve(p)
  return (
    <>
      <Html5Audio src={staticFile('voz.wav')} />
      <Html5Audio src={staticFile(`music/${p.song ?? 'scooter'}.ogg`)} loop loopVolumeCurveBehavior="extend" volume={(x) => BED * line[Math.min(x, p.total - 1)]} />
      {p.beats.flatMap((b, n) =>
        hits(p, n).map(([at, name, volume, rate], i) => (
          <Sequence key={`${n}-${i}`} from={Math.max(0, b.from + at)} durationInFrames={150} layout="none">
            <Html5Audio src={staticFile(`sfx/${name}.wav`)} volume={volume} playbackRate={rate ?? 1} />
          </Sequence>
        )),
      )}
    </>
  )
}
