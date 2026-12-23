// Todo lo que suena además de la voz, que es la que manda: una sola canción, la misma de principio a fin y muy por debajo, y unos pocos efectos.
// La canción está grabada en dos capas que van a la vez (public/music/<canción>-suave y -llena): la base con ritmo y la misma pieza con todo.
// `power` dice cuánta hay en cada escena; se pasa de una a otra poco a poco, así que sube y baja con la historia sin cambiar nunca de canción.
import React from 'react'
import { Html5Audio, Sequence, staticFile } from 'remotion'
import type { Partido } from './types'

void React
export const HEART = 22 // fotogramas entre latidos: la imagen late a la vez (Last, en Escenas.tsx)
const BED = 0.08 // con las pistas de musica.py queda unos 24 dB por debajo de la voz; a 18 se quejó el dueño de que estaba «súper fuerte» (23/12/2026)
const RISE = 1 / 45 // fotogramas que tarda en subir un punto; en bajar, algo menos
const FALL = 1 / 28

const tense = (p: Partido, n: number) => {
  const { viz } = p.beats[n]
  return (viz.kind === 'last' && !viz.end) || (viz.kind === 'clock' && p.beats[n + 1]?.viz.kind === 'last')
}
const powers = (p: Partido) => p.beats.reduce<number[]>((all, b) => [...all, b.power ?? all.at(-1) ?? 1], [])

// por fotograma: cuánta música hay, de 0 a 3, cuánto se asoma en los silencios de la voz, de 0 a 1, y cuánto se agacha cuando la voz habla bajito
const curve = (p: Partido) => {
  const loud = (a: string) => {
    const said = [...a].map(Number).filter((v) => v >= 2)
    return said.length ? said.reduce((x, v) => x + v, 0) / said.length : 0
  }
  const usual = loud(p.amp) || 1
  const goal = powers(p)
  let n = 0
  let now = 0
  let gap = 0
  let under = 1
  return Array.from({ length: p.total }, (_, x) => {
    while (p.beats[n + 1] && p.beats[n + 1].from <= x) n++
    const to = x > p.total - 24 ? 0 : goal[n]
    now = to > now ? Math.min(to, now + RISE) : Math.max(to, now - (x > p.total - 24 ? now / (p.total - x) : FALL))
    const talking = /[2-9]/.test(p.amp.slice(Math.max(0, x - 6), x + 9)) // baja un poco antes de que vuelva la voz
    gap += ((talking ? 0 : 1) - gap) * (talking ? 0.2 : 0.05)
    const near = loud(p.amp.slice(Math.max(0, x - 25), x + 26))
    under += (Math.min(1, Math.max(0.45, near / usual)) - under) * 0.08
    return { now, gap, under }
  })
}

// [en qué fotograma de la escena, qué suena, volumen, velocidad]
type Hit = [number, string, number, number?]
const hits = (p: Partido, n: number): Hit[] => {
  const b = p.beats[n]
  const { viz } = b
  const long = (p.beats[n + 1]?.from ?? p.total) - b.from
  const [before, now] = [powers(p)[n - 1] ?? 1, powers(p)[n]]
  const out: Hit[] = (b.sfx ?? []).map((s) => [0, s, 0.27])
  if (tense(p, n)) for (let k = 0; k * HEART < long; k++) out.push([k * HEART, 'heart', Math.min(0.9, 0.6 + 0.07 * k)])
  if (viz.kind === 'last') {
    if (viz.end === 'in') out.push([0, 'swish', 0.45], [1, 'boom', 0.2], [2, 'crowd', 0.3])
    else if (viz.end === 'out') out.push([0, 'clank', 0.6], [3, 'ooh', 0.33])
    return out
  }
  if (now !== before) out.push([-3, 'whoosh', 0.18]) // la transición, solo cuando la historia cambia de aire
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
  // de 1 a 3, la capa llena va tapando a la suave; por debajo de 1 solo queda la suave, que se apaga
  const layer = (full: boolean) => (x: number) => {
    const { now, gap, under } = line[Math.min(x, p.total - 1)]
    const share = Math.min(1, Math.max(0, (now - 1) / 2))
    return BED * Math.min(1, now) * (1 + 0.15 * share) * (full ? share : 1 - share) * (1 + 0.3 * gap) * under
  }
  return (
    <>
      <Html5Audio src={staticFile('voz.wav')} />
      {[false, true].map((full) => (
        <Html5Audio key={String(full)} src={staticFile(`music/${p.song ?? 'trap'}-${full ? 'llena' : 'suave'}.ogg`)} loop loopVolumeCurveBehavior="extend" volume={layer(full)} />
      ))}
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
