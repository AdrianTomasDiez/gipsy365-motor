// Vídeo diario de la predicción NBA (9:16) para TikTok, Reels y Shorts, en 2D: un balón con cara cuenta qué pasó ayer y
// a quién miramos hoy. El movimiento va donde hay emoción (el grito, el chasco); el resto se lee tranquilo.
import React from 'react'
import { AbsoluteFill, Html5Audio, Sequence, interpolate, random, spring, staticFile, useCurrentFrame } from 'remotion'
import actual from './actual.json'
import { Ball } from './Ball'
import { Decor, Full, isFull, seat } from './Escenas'
import type { Beat, Partido as P, Viz } from './types'

void React
export const partido = actual as unknown as P
const INK = '#141b34'
const CREAM = '#fbf3e2'
const RED = '#e5263e'
const GREEN = '#159a63'
const YELLOW = '#ffd23f'
const BG = { red: RED, green: GREEN, navy: '#1b2550', blue: '#2f62c9', purple: '#6a35a8', orange: '#e2792b' }
const clamp = { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' } as const
const pop = (f: number, damping = 11) => spring({ frame: f, fps: 30, config: { damping, mass: 0.6 } })
const anton = (size: number, color = CREAM): React.CSSProperties => ({ fontFamily: 'Anton', fontSize: size, lineHeight: 1.12, color, whiteSpace: 'nowrap' })
const fit = (text: string, max: number, width: number) => Math.min(max, width / (text.length * 0.46)) // Anton: ~0,46 em por letra
const raj = (size: number, color = INK): React.CSSProperties => ({ fontFamily: 'Rajdhani', fontSize: size, lineHeight: 1.15, color, whiteSpace: 'nowrap' })
const talkAt = (f: number) => Number(partido.amp[f] ?? 0) / 9
const raging = (b: Beat) => b.mood === 'scream' || b.mood === 'angry' || b.mood === 'shocked'

const fonts = `
@font-face { font-family: Anton; src: url(${staticFile('Anton-Regular.ttf')}); }
@font-face { font-family: Rajdhani; src: url(${staticFile('Rajdhani-Bold.ttf')}); }`

// Rayos que giran despacio y, en los gritos, líneas de velocidad como en un cómic.
const Back = ({ f, rage }: { f: number; rage: boolean }) => (
  <svg viewBox="-100 -100 200 200" style={{ position: 'absolute', width: 2800, height: 2800, left: -860, top: -500 }}>
    {Array.from({ length: 12 }, (_, i) => (
      <path key={i} d="M0 0L-13 -100H13Z" fill="#fff" opacity={0.08} transform={`rotate(${i * 30 + f * 0.3})`} />
    ))}
    {rage &&
      Array.from({ length: 26 }, (_, i) => {
        const s = `${i}-${Math.floor(f / 4)}`
        return <path key={i} d={`M0 ${-34 - 22 * random(s)}L-0.9 -100H0.9Z`} fill="#fff" opacity={0.4} transform={`rotate(${i * 13.8 + 8 * random(s + 'r')})`} />
      })}
  </svg>
)

const Confetti = ({ t }: { t: number }) => (
  <>
    {Array.from({ length: 46 }, (_, i) => {
      const a = random(`a${i}`) * 6.28
      const v = 22 + 34 * random(`v${i}`)
      return <div key={i} style={{ position: 'absolute', left: 540 + Math.cos(a) * v * t, top: 900 + Math.sin(a) * v * t * 1.2 - 8 * t + 0.9 * t * t, width: 26, height: 42, background: [YELLOW, CREAM, RED, '#7cc7ff'][i % 4], transform: `rotate(${t * (10 + i)}deg) scaleY(${Math.cos(t / 3 + i)})` }} />
    })}
  </>
)

const Meter = ({ viz, t }: { viz: Extract<Viz, { kind: 'meter' }>; t: number }) => {
  const now = Math.round(interpolate(t, [3, 3 + 5 * (viz.value - viz.from)], [viz.from, viz.value], clamp))
  const bad = viz.goal ? now < viz.limit : now > viz.limit
  const crossed = viz.goal ? !bad : bad // ha pasado la raya: se tuerce y el número salta
  const max = Math.max(viz.limit, viz.value) * 1.12
  return (
    <>
      <div style={{ display: 'flex', gap: 24, alignItems: 'center' }}>
        <div style={{ ...anton(64), background: INK, borderRadius: 14, padding: '2px 24px' }}>{viz.clock}</div>
        <div style={anton(54, INK)}>{viz.score}</div>
      </div>
      <div style={{ ...anton(300, crossed ? (bad ? RED : GREEN) : INK), lineHeight: 1, transform: `scale(${crossed ? 1 + 0.45 * (1 - pop(t - 8, 7)) : 1})` }}>{now}</div>
      <div style={{ position: 'relative', width: 780, height: 54, borderRadius: 27, background: '#e4d8be' }}>
        <div style={{ width: `${(now / max) * 100}%`, height: '100%', borderRadius: 27, background: bad ? RED : GREEN }} />
        <div style={{ position: 'absolute', left: `${((viz.limit + (viz.goal ? -0.5 : 0.5)) / max) * 100}%`, top: -16, height: 86, width: 10, marginLeft: -5, background: INK, transform: crossed ? `rotate(${24 * pop(t - 8, 5)}deg)` : undefined }} />
      </div>
      <div style={{ ...raj(42), width: 800, marginTop: 8, display: 'flex', justifyContent: 'space-between' }}>
        <span>{viz.parts}</span>
        <span>
          {viz.goal ? 'META' : 'TOPE'} {viz.limit}
        </span>
      </div>
    </>
  )
}

const Games = ({ viz, t }: { viz: Extract<Viz, { kind: 'games' }>; t: number }) => {
  const n = viz.values.length
  const unit = 400 / Math.max(...viz.values, (viz.limit ?? 0) + 4)
  const w = Math.min(120, 820 / n - 8)
  return (
    <>
      <div style={anton(58, INK)}>{viz.title}</div>
      <div style={{ position: 'relative', height: 460, display: 'flex', alignItems: 'flex-end', gap: 8 }}>
        {viz.values.map((v, i) => {
          const p = pop(t - 2 - i * (14 / n), 10)
          const over = viz.limit !== undefined && (viz.goal ? v < viz.limit : v > viz.limit)
          return (
            <div key={i} style={{ width: w, textAlign: 'center' }}>
              <div style={{ ...anton(Math.min(60, w * 0.95), over ? RED : INK), position: 'relative', zIndex: 1, display: 'inline-block', background: CREAM, padding: '0 4px', opacity: Math.min(1, p) }}>{v}</div>
              <div style={{ height: Math.max(6, v * unit * p), background: over ? RED : viz.hot && i === n - 1 ? YELLOW : GREEN, borderRadius: '8px 8px 0 0' }} />
            </div>
          )
        })}
        {viz.limit !== undefined && <div style={{ position: 'absolute', left: -20, bottom: (viz.limit + (viz.goal ? -0.5 : 0.5)) * unit, width: `calc(${interpolate(t, [0, 9], [0, 100], clamp)}% + 40px)`, borderTop: `7px dashed ${INK}` }} />}
      </div>
      <div style={raj(Math.min(42, 1800 / viz.note.length))}>{viz.note}</div>
    </>
  )
}

const Clock = ({ viz, t }: { viz: Extract<Viz, { kind: 'clock' }>; t: number }) => {
  const s = interpolate(t, [0, 24], [viz.from, viz.to], clamp)
  return (
    <>
      <div style={raj(60)}>{viz.label ?? 'ÚLTIMO CUARTO'}</div>
      <div style={{ ...anton(330, s <= viz.to ? RED : INK), lineHeight: 1 }}>
        {Math.floor(s / 60)}:{String(Math.floor(s % 60)).padStart(2, '0')}
      </div>
      <div style={{ width: 780, height: 40, borderRadius: 20, background: '#e4d8be' }}>
        <div style={{ width: `${100 - t * 1.6}%`, height: '100%', borderRadius: 20, background: RED }} />
      </div>
    </>
  )
}

// El triple: el balón sube, cae por el aro y la red se sacude.
const Shot = ({ t, label }: { t: number; label: string }) => {
  const p = interpolate(t, [2, 27], [0, 1], clamp)
  const x = p < 1 ? -60 + 840 * p : 780
  const y = p < 1 ? 1250 - 1750 * p + 1180 * p * p : 680 + (t - 27) * 34
  const net = t > 26 ? Math.sin(t * 1.4) * 26 * Math.exp(-(t - 26) / 9) : 0
  return (
    <>
      <svg width={1080} height={1920} style={{ position: 'absolute', left: 0, top: 0 }}>
        <rect x={600} y={330} width={360} height={300} rx={20} fill={CREAM} stroke={INK} strokeWidth={14} />
        <rect x={700} y={450} width={160} height={130} fill="none" stroke={RED} strokeWidth={12} />
        {Array.from({ length: 7 }, (_, i) => (
          <path key={i} d={`M${660 + i * 40} 690Q${690 + i * 28 + net} 800 ${710 + i * 23 + net} 900`} stroke="#fff" strokeWidth={8} fill="none" />
        ))}
      </svg>
      <svg width={230} height={230} viewBox="0 0 200 200" style={{ position: 'absolute', left: x - 115, top: y - 115, transform: `rotate(${t * 26}deg)` }}>
        <circle cx={100} cy={100} r={92} fill="#f5942a" stroke={INK} strokeWidth={9} />
        <path d="M100 8V192M8 100H192M34 36C76 72 76 128 34 164M166 36C124 72 124 128 166 164" fill="none" stroke={INK} strokeWidth={6} />
      </svg>
      <div style={{ position: 'absolute', left: 640, top: 672, width: 280, height: 26, borderRadius: 13, background: RED, border: `8px solid ${INK}` }} />
      <div style={{ ...anton(260), position: 'absolute', top: 960, left: 0, right: 0, textAlign: 'center', textShadow: `0 12px 0 ${INK}`, transform: `scale(${pop(t - 26, 8)}) rotate(-6deg)` }}>{label}</div>
    </>
  )
}

const Shout = ({ viz, t, k, talk, rage, top }: { viz: Extract<Viz, { kind: 'shout' }>; t: number; k: number; talk: number; rage: boolean; top: number }) => (
  <div style={{ position: 'absolute', top, left: 60, right: 60, height: 560, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center' }}>
    {viz.lines.map((l, i) => {
      const p = k ? pop(t - i * (viz.gap ?? 3), 13) : 1 // la portada sale ya colocada
      const tilt = rage ? (i % 2 ? 2 : -2) : 0
      const max = viz.lines.length > 2 ? 185 : 260
      return <div key={l} style={{ ...anton(fit(l, max, partido.set === 'quiz' ? 800 : 900), i % 2 ? YELLOW : CREAM), lineHeight: 1.16, transform: `translateX(${(1 - p) * (i % 2 ? 1080 : -1080)}px) scale(${1 + (rage ? 0.05 : 0) * talk}) rotate(${tilt}deg)`, textShadow: `0 12px 0 ${INK}` }}>{l}</div>
    })}
  </div>
)

// still: el plano anterior ya enseñaba a este jugador, así que su nombre no vuelve a saltar
const Panel = ({ b, t, still }: { b: Beat; t: number; still: boolean }) => {
  const { viz } = b
  return (
    <div style={{ position: 'absolute', top: 590, left: 70, right: 70, height: 680, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 22, background: CREAM, border: `10px solid ${INK}`, borderRadius: 48, boxShadow: `0 18px 0 ${INK}` }}>
      {viz.kind === 'pick' && (
        <>
          <div style={{ ...anton(fit(viz.name, 170, 840), INK), transform: `scale(${still ? 1 : 0.7 + 0.3 * pop(t, 11)})` }}>{viz.name}</div>
          <div style={raj(54)}>{viz.info}</div>
          {viz.claim && <div style={{ ...anton(fit(viz.claim, 130, 720)), background: BG[b.bg], borderRadius: 24, padding: '10px 44px', transform: `scale(${pop(t - 8, 9)}) rotate(-2deg)` }}>{viz.claim}</div>}
        </>
      )}
      {viz.kind === 'clock' && <Clock viz={viz} t={t} />}
      {viz.kind === 'meter' && <Meter viz={viz} t={t} />}
      {viz.kind === 'games' && <Games viz={viz} t={t} />}
      {viz.kind === 'score' && (
        <>
          {viz.rows.map(([team, pts], i) => (
            <div key={team} style={{ display: 'flex', justifyContent: 'space-between', width: 780, ...anton(fit(viz.rows[0][0].length > viz.rows[1][0].length ? viz.rows[0][0] : viz.rows[1][0], 150, 540), i ? RED : INK), transform: `translateX(${(1 - pop(t - i * 6, 9)) * (i ? 900 : -900)}px)` }}>
              <span>{team}</span>
              <span>{pts}</span>
            </div>
          ))}
          <div style={{ ...raj(58), transform: `scale(${pop(t - 18, 6)})` }}>{viz.note}</div>
        </>
      )}
    </div>
  )
}

const Scene = ({ b, k, t, f }: { b: Beat; k: number; t: number; f: number }) => {
  const { viz } = b
  const prev = partido.beats[k - 1]
  const rage = raging(b)
  const loud = b.mood === 'scream' || (b.mood === 'shocked' && viz.kind === 'shout') || (viz.kind === 'last' && viz.end === 'in') // los únicos planos que tiemblan
  const talk = Math.max(talkAt(f), b.mood === 'scream' ? 0.55 : 0)
  const full = isFull(viz)
  const cut = partido.cut ?? 'push'
  const final = viz.kind === 'last' && !loud // el tiro decisivo se ve a oscuras, y del aire al aro se corta en seco
  const moved = prev && !(viz.kind === 'last' && prev.viz.kind === 'last') && (prev.bg !== b.bg || (cut !== 'push' && prev.viz.kind !== viz.kind)) // corta solo al cambiar de tema
  const left = moved ? (1 - interpolate(t, [0, 7], [0, 1], clamp)) ** 3 : 0
  const enter = cut === 'push' ? left : 0
  const zoom = cut === 'zoom' ? left : 0
  const edge = (1 - left) * 250
  const clip = !left ? undefined : cut === 'iris' ? `circle(${(1 - left) * 115}% at 50% 45%)` : cut === 'slice' ? `polygon(0 0, ${edge}% 0, ${edge - 150}% 100%, 0 100%)` : undefined
  const [dx, dy] = [[0, 1], [1, 0], [0, -1], [-1, 0]][k % 4]
  const heat = b.mood === 'boil' ? interpolate(t, [20, 62], [0, 1], clamp) : 0
  const jolt = loud ? Math.sin(t * 3.1) * Math.max(2, 20 - t * 1.2, 16 * talkAt(f)) // tiembla con cada grito
    : heat * 7 * Math.sin(t * 2.7)
  const cam = `translateX(${jolt}px) scale(${1 + (loud ? 0.14 : 0.04) * Math.exp(-t / 4) + 0.0006 * t})`
  const hop = Math.abs(Math.sin(t / 9)) * 22 // bote suave del balón
  const shout = viz.kind === 'shout'
  const ballOnTop = shout && k % 3 === 1 && !rage // el balón arriba y el texto abajo
  const hat = partido.wear === 'hat' ? 60 : partido.wear === 'santa' ? 85 : 0 // sitio para el sombrero
  const size = full ? 210 : !shout ? 320 : rage ? 760 + (loud ? 300 * Math.exp(-t / 4) : 0) : (ballOnTop && partido.wear) || partido.wear === 'santa' ? 430 : 520
  const ballY = !shout ? 275 - hop : ballOnTop ? 285 + hat / 2 - hop : rage ? 860 : 850 + hat - hop
  const [ballLeft, ballTop] = full ? seat(viz) : [540 - size / 2, ballY]
  return (
    <AbsoluteFill style={{ background: BG[b.bg], transform: `translate(${dx * enter * 1080}px, ${dy * enter * 1920}px) scale(${1 + zoom * 0.5})`, opacity: 1 - zoom, clipPath: clip, overflow: 'hidden' }}>
      {final ? <Decor set="dark" f={f} /> : partido.set && partido.set !== 'rays' && !loud ? <Decor set={partido.set} f={f} ticker={partido.ticker} /> : <Back f={f} rage={loud} />}
      {heat > 0 && <AbsoluteFill style={{ background: RED, opacity: heat }} />}
      <AbsoluteFill style={{ transform: cam }}>
        {shout && viz.fx === 'confetti' && t > (viz.gap ?? 0) && <Confetti t={t - (viz.gap ?? 0)} />}
        {full && <Full viz={viz} t={t} dur={(partido.beats[k + 1]?.from ?? partido.total) - partido.beats[k].from} />}
        {viz.kind === 'last' && viz.end === 'in' && t > 3 && <Confetti t={t - 3} />}
        {viz.kind === 'count' && viz.fx && t > 15 && <Confetti t={t - 15} />}
        {viz.kind === 'shot' ? (
          <Shot t={t} label={viz.label ?? 'TRIPLE'} />
        ) : (
          <div style={{ position: 'absolute', left: ballLeft, top: full ? ballTop - hop / 2 : ballTop }}>
            <Ball mood={b.mood} size={size} t={t} talk={talk} heat={heat} wear={partido.wear} />
          </div>
        )}
        {shout && <Shout viz={viz} t={t} k={k} talk={talk} rage={rage} top={ballOnTop ? 760 : 270} />}
        {!shout && !full && viz.kind !== 'shot' && <Panel b={b} t={t} still={viz.kind === 'pick' && prev?.viz.kind === 'pick' && prev.viz.name === viz.name} />}
      </AbsoluteFill>
      {loud && k > 1 && <AbsoluteFill style={{ background: '#fff', opacity: interpolate(t, [0, 5], [0.45, 0], clamp) }} />}
    </AbsoluteFill>
  )
}

// Subtítulos a golpes de 1 a 3 palabras; la que suena va en amarillo. Si el plano ya la pone en gigante, no se repite.
const plain = (s: string) => s.toLowerCase().replace(/[¡!¿?.,…+: ]/g, '')
const Subtitles = ({ f, b }: { f: number; b: Beat }) => {
  const cue = partido.cues.find((c) => f >= c.from && f < c.to)
  const big = b.viz.kind === 'shout' ? b.viz.lines.join('') : b.viz.kind === 'last' && b.viz.end ? (b.viz.label ?? (b.viz.end === 'in' ? '¡DENTRO!' : '¡FUERA!')) : ''
  if (!cue || (big && plain(big).includes(plain(cue.words.map((w) => w.text).join(''))))) return null
  return (
    <div style={{ position: 'absolute', top: 1330, left: 70, right: 70, height: 240, display: 'flex', flexWrap: 'wrap', gap: '0 40px', alignContent: 'center', justifyContent: 'center', transform: `scale(${0.85 + 0.15 * pop(f - cue.from, 12)})` }}>
      {cue.words.map((w, i) => {
        const on = f >= w.from && (i === cue.words.length - 1 || f < cue.words[i + 1].from)
        return <span key={i} style={{ ...anton(104, on ? YELLOW : '#fff'), WebkitTextStroke: `18px ${INK}`, paintOrder: 'stroke fill' }}>{w.text.toUpperCase()}</span>
      })}
    </div>
  )
}

// lo que va en tensión: el tiro en el aire y el reloj de justo antes. Baja la música y suena el corazón
const tense = partido.beats.map((b, i, all) => (b.viz.kind === 'last' && !b.viz.end) || (b.viz.kind === 'clock' && all[i + 1]?.viz.kind === 'last'))
const endOf = (n: number) => partido.beats[n + 1]?.from ?? partido.total
// de la primera tensión a la escena de después de la canasta, casi sin música: solo la voz, el corazón y el pabellón
const hush = partido.beats.map((b, i, all) => tense[i] || b.viz.kind === 'last' || all[i - 1]?.viz.kind === 'last')
const quiet = (x: number) => (hush[partido.beats.filter((b) => b.from <= x).length - 1] ? 0.15 : 1)

export const Partido = () => {
  const f = useCurrentFrame()
  const { beats, total } = partido
  const i = Math.max(0, beats.filter((b) => b.from <= f).length - 1)
  const t = f - beats[i].from
  return (
    <AbsoluteFill style={{ background: BG[beats[i].bg] }}>
      <style>{fonts}</style>
      {i > 0 && t < 7 && <Scene b={beats[i - 1]} k={i - 1} t={f - beats[i - 1].from} f={f} />}
      {/* la primera escena ya sale empezada: su primer fotograma es la portada */}
      <Scene b={beats[i]} k={i} t={i ? t : t + 6} f={f} />
      <div style={{ position: 'absolute', top: 120, left: 0, right: 0, textAlign: 'center', ...raj(40, CREAM), letterSpacing: 4 }}>GIPSY365 · {partido.title ?? 'PREDICCIONES NBA'}</div>
      <Subtitles f={f} b={beats[i]} />
      <Html5Audio src={staticFile('voz.wav')} />
      <Html5Audio src={staticFile('music.mp3')} loop playbackRate={partido.tempo ?? 1} volume={(x) => quiet(x) * interpolate(x, [0, 8, total - 12, total], [0.02, 0.1, 0.1, 0.02], clamp)} />
      {beats.map((b, n) => {
        if (b.viz.kind === 'last' || tense[n])
          return (
            <React.Fragment key={n}>
              {tense[n] && Array.from({ length: Math.ceil((endOf(n) - b.from) / 22) }, (_, h) => (
                <Sequence key={h} from={b.from + h * 22} durationInFrames={22} layout="none"><Html5Audio src={staticFile('sfx/heart.wav')} volume={b.viz.kind === 'last' ? Math.min(0.7, 0.4 + 0.1 * h) : 0.45} /></Sequence>
              ))}
              {b.viz.kind === 'last' && b.viz.end && (
                <Sequence from={b.from} durationInFrames={b.viz.end === 'in' ? 150 : endOf(n) - b.from + 12} layout="none"><Html5Audio src={staticFile(`sfx/${b.viz.end === 'in' ? 'crowd' : 'clank'}.wav`)} volume={0.6} /></Sequence>
              )}
            </React.Fragment>
          )
        const own = b.viz.kind === 'board' ? 'tap' : b.viz.kind === 'clue' ? 'pop' : undefined // fichas y pistas suenan siempre, aunque no cambie el fondo
        const same = n > 0 && b.bg === beats[n - 1].bg && (!partido.cut || b.viz.kind === beats[n - 1].viz.kind)
        if (same && !raging(b) && !own) return null
        return (
          <Sequence key={n} from={b.from} durationInFrames={40} layout="none">
            <Html5Audio src={staticFile(`sfx/${raging(b) ? 'impact' : own ?? (b.viz.kind === 'shout' && b.viz.fx ? 'ding' : 'whoosh')}.wav`)} volume={b.mood === 'shocked' ? 0.45 : own ? 0.4 : 0.2} />
          </Sequence>
        )
      })}
    </AbsoluteFill>
  )
}
