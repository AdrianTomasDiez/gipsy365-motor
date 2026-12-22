// Todo lo que suena además de la voz: la banda sonora, que cambia cuando cambia la emoción, y los efectos, pegados a lo que se ve.
// La voz va siempre por delante: la música se aparta cuando habla el balón y sube en los huecos.
import React from 'react'
import { Html5Audio, Sequence, interpolate, staticFile } from 'remotion'
import type { Beat, Music, Partido } from './types'

void React
const clamp = { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' } as const
export const HEART = 22 // fotogramas entre latidos: la imagen late a la vez (Last, en Escenas.tsx)
const RISER = 72 // lo que dura sfx/riser.wav
const raging = (b: Beat) => b.mood === 'scream' || b.mood === 'angry' || b.mood === 'shocked'
const tense = (p: Partido, n: number) => {
  const { viz } = p.beats[n]
  return (viz.kind === 'last' && !viz.end) || (viz.kind === 'clock' && p.beats[n + 1]?.viz.kind === 'last')
}

// si antes de un golpe o de callarse la música hay un silencio (`hold`), la música se corta al empezar el silencio, y no con la frase siguiente
const early = (p: Partido, n: number) => (p.beats[n].music === 'nada' || raging(p.beats[n]) ? Math.max(0, Math.round((p.beats[n - 1]?.hold ?? 0) * 30) - 3) : 0)

// los tramos de música: una escena sin `music` sigue con la de antes
const score = (p: Partido) =>
  p.beats.reduce<{ from: number; to: number; music: Music }[]>((all, b, n) => {
    const now = all.at(-1)
    const music = b.music ?? now?.music ?? 'curiosa'
    if (music === now?.music) return all
    if (now) now.to = b.from - early(p, n)
    return [...all, { from: b.from, to: p.total, music }]
  }, [])

// por fotograma, de 0 (hablando) a 1 (callado): baja deprisa, un poco antes de cada frase, y sube despacio
const room = (p: Partido) => {
  let r = 0
  return Array.from({ length: p.total }, (_, x) => {
    const talking = /[2-9]/.test(p.amp.slice(Math.max(0, x - 3), x + 7))
    return (r += ((talking ? 0 : 1) - r) * (talking ? 0.35 : 0.1))
  })
}

// [en qué fotograma de la escena, qué suena, volumen, velocidad, cuánto se salta del principio]
type Hit = [number, string, number, number?, number?]
const LEVEL: Record<string, number> = { bells: 0.3, swish: 0.35, crowd: 0.35, ooh: 0.3, buzzer: 0.3, ding: 0.3, confetti: 0.45, boom: 0.45, scratch: 0.45 }
const hits = (p: Partido, n: number): Hit[] => {
  const b = p.beats[n]
  const { viz } = b
  const prev = p.beats[n - 1]
  const long = (p.beats[n + 1]?.from ?? p.total) - b.from
  const sad = score(p).find((s) => s.from <= b.from && b.from < s.to)?.music === 'triste' // en lo triste no hay golpes: el piano solo
  const out: Hit[] = (b.sfx ?? []).map((s) => [0, s, LEVEL[s] ?? 0.4])
  if (tense(p, n)) for (let k = 0; k * HEART < long; k++) out.push([k * HEART, 'heart', Math.min(0.75, 0.5 + 0.06 * k)])
  // un silencio antes de algo gordo: el sonido sube, se corta en seco y, tras casi medio segundo sin nada, cae el golpe
  const next = p.beats[n + 1]
  if ((b.hold ?? 0) >= 0.4 && !raging(b) && next && raging(next) && (next.music !== 'nada' || tense(p, n))) {
    const late = Math.max(0, RISER + 13 - long) // en una escena corta empieza ya subido
    out.push([long - 13 - RISER + late, 'riser', 0.4, 1, late])
  }
  const cut = !prev || prev.bg !== b.bg || (p.cut && prev.viz.kind !== viz.kind) // las mismas veces que se mueve el plano
  if (viz.kind === 'last') {
    if (viz.end === 'in') out.push([0, 'swish', 0.5], [1, 'boom', 0.5], [2, 'crowd', 0.55])
    else if (viz.end === 'out') out.push([0, 'clank', 0.6], [3, 'ooh', 0.32])
    else if (!viz.rim) out.push([6, 'whoosh', 0.3])
    return out
  }
  if (sad) return out
  if (viz.kind === 'shout' && viz.fx) out.push([viz.gap ?? 0, 'confetti', 0.5], [viz.gap ?? 0, 'ding', 0.25])
  else if (raging(b)) out.push([0, viz.kind === 'shout' ? 'boom' : 'impact', viz.kind === 'shout' ? 0.45 : 0.4])
  else if (cut && n) out.push([-3, 'whoosh', 0.25, 0.85 + 0.1 * (n % 4)])
  if (viz.kind === 'count') out.push([2, viz.to < viz.from ? 'down' : 'up', 0.3], [15, viz.fx ? 'confetti' : 'impact', 0.4])
  if (viz.kind === 'score') out.push([4, 'impact', 0.2], [10, 'impact', 0.25])
  if (viz.kind === 'clock') {
    for (let k = 0; k < 24; k += 3) out.push([k, k % 2 ? 'tock' : 'tick', 0.2]) // el reloj, corriendo
    for (let k = 30; k < long; k += 15) out.push([k, k % 2 ? 'tock' : 'tick', 0.3])
  }
  if (viz.kind === 'shot') out.push([26, 'swish', 0.5], [27, 'crowd', 0.3])
  if (viz.kind === 'upset' && viz.fall) out.push([12, 'boom', 0.5])
  if (viz.kind === 'meter') out.push([3, 'up', 0.25])
  if (viz.kind === 'pick' && viz.claim) out.push([8, 'pop', 0.35])
  if (viz.kind === 'games') viz.values.forEach((_, i, all) => out.push([2 + Math.round((i * 14) / all.length), 'tap', 0.3]))
  if (viz.kind === 'rain') for (let i = 0; i < Math.min(viz.n, 16); i++) out.push([Math.round(10 + (i * 62) / Math.min(viz.n, 16)), 'swish', 0.25])
  if (viz.kind === 'board' || viz.kind === 'clue') out.push([2, viz.kind === 'board' ? 'tap' : 'pop', 0.4])
  if (viz.kind === 'tries')
    viz.rows.slice(viz.still ?? 0).forEach(({ shots }) => {
      const step = shots.length > 7 ? 3 : 6 // como en Tries (Escenas.tsx)
      shots.forEach((ok, k) => out.push([5 + k * step, ok ? 'pop' : 'clank', ok ? 0.35 : 0.2, ok ? 0.8 + 0.06 * k : 1.5]))
      out.push([10 + shots.length * step, 'impact', 0.45])
    })
  if (viz.kind === 'gift') for (let k = 0; k < long - 10; k += 45) out.push([k, 'gift', 0.2])
  return out
}

export const Sonido = ({ p }: { p: Partido }) => {
  const free = room(p)
  const tramos = score(p)
  return (
    <>
      <Html5Audio src={staticFile('voz.wav')} />
      {tramos.map((s, i) => {
        if (s.music === 'nada') return null
        const slow = s.music === 'triste' || s.music === 'esperanza' // estas entran poco a poco; las demás, de golpe con el plano
        const stop = tramos[i + 1] && (tramos[i + 1].music === 'nada' || tramos[i + 1].from > s.to) ? 2 : 10 // si detrás no hay música, se corta; si no, se funden
        const long = s.to - s.from + (i === tramos.length - 1 ? 0 : stop)
        return (
          <Sequence key={s.from} from={s.from} durationInFrames={long} layout="none">
            <Html5Audio src={staticFile(`music/${p.band ?? 'cine'}/${s.music}.mp3`)} loop loopVolumeCurveBehavior="extend" volume={(x) => interpolate(x, [0, slow ? 18 : 3, long - stop, long], [0, 1, 1, 0], clamp) * (0.1 + 0.2 * (free[s.from + x] ?? 1))} />
          </Sequence>
        )
      })}
      {p.beats.flatMap((b, n) => {
        // la música que se calla de golpe, si no es por tensión, es un chasco: el disco se raya
        const scratch: Hit[] = b.music === 'nada' && !tense(p, n) && b.viz.kind !== 'last' && tramos.some((s) => s.to === b.from - early(p, n)) ? [[-early(p, n) - 1, 'scratch', LEVEL.scratch]] : []
        return [...hits(p, n), ...scratch].map(([at, name, volume, rate, skip], i) => (
          <Sequence key={`${n}-${i}`} from={Math.max(0, b.from + at)} durationInFrames={p.beats[n + 1]?.music === 'nada' ? Math.max(1, p.beats[n + 1].from - b.from - at) : 150} layout="none">
            <Html5Audio src={staticFile(`sfx/${name}.wav`)} volume={volume} playbackRate={rate ?? 1} trimBefore={skip || undefined} />
          </Sequence>
        ))
      })}
    </>
  )
}
