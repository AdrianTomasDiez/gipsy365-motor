// Las escenas a pantalla completa (sin la ficha crema de la predicción) y los decorados. Mismo estilo siempre: colores
// planos, trazo gordo y Anton. Cada tipo de vídeo combina un decorado, unas escenas y una forma de cortar.
import React from 'react'
import { interpolate, random, spring } from 'remotion'
import { Doll, Shirt } from './Doll'
import { HEART } from './Sonido'
import type { Set, Viz } from './types'

void React
const INK = '#141b34'
const CREAM = '#fbf3e2'
const RED = '#e5263e'
const GREEN = '#159a63'
const YELLOW = '#ffd23f'
const clamp = { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' } as const
const pop = (f: number, damping = 11) => spring({ frame: f, fps: 30, config: { damping, mass: 0.6 } })
const fit = (text: string, max: number, width: number) => Math.min(max, width / (text.length * 0.46))
const big = (size: number, color = CREAM): React.CSSProperties => ({ fontFamily: 'Anton', fontSize: size, lineHeight: 1.1, color, whiteSpace: 'nowrap', textShadow: `0 ${Math.round(size / 18)}px 0 ${INK}` })
const tag = (size: number, back = INK, color = CREAM): React.CSSProperties => ({ fontFamily: 'Anton', fontSize: size, lineHeight: 1.2, color, background: back, borderRadius: size / 3.4, padding: `${size / 14}px ${size / 2.6}px`, whiteSpace: 'nowrap' })
const row = (top: number, height: number): React.CSSProperties => ({ position: 'absolute', top, left: 50, right: 50, height, display: 'flex', alignItems: 'center', justifyContent: 'center' })
const last = (name: string) => name.split(' ').at(-1)!.toUpperCase()

export const Decor = ({ set, f, ticker }: { set: Set; f: number; ticker?: string }) => {
  if (set === 'court')
    return (
      <svg width={1080} height={1920} style={{ position: 'absolute' }}>
        {Array.from({ length: 48 }, (_, i) => {
          const r = Math.floor(i / 12)
          return <circle key={i} cx={(i % 12) * 98 + (r % 2) * 49} cy={640 + r * 130 + Math.abs(Math.sin(f / 7 + random(`c${i}`) * 6)) * -18} r={50} fill={INK} opacity={0.16 + 0.05 * r} />
        })}
        <path d="M-20 1120H1100V1940H-20Z" fill="#e0a052" stroke={INK} strokeWidth={10} />
        {Array.from({ length: 9 }, (_, i) => (
          <path key={i} d={`M${540 + (i - 4) * 120} 1120L${540 + (i - 4) * 330} 1920`} stroke="#c9873d" strokeWidth={5} />
        ))}
        <ellipse cx={540} cy={1250} rx={470} ry={100} fill="none" stroke={CREAM} strokeWidth={12} />
      </svg>
    )
  if (set === 'news')
    return (
      <>
        <svg width={1080} height={1920} style={{ position: 'absolute' }}>
          {Array.from({ length: 16 }, (_, i) => {
            const x = ((i * 100 + f * 1.5) % 1600) - 100
            return <path key={i} d={`M${x} 0L${x - 400} 1920`} stroke="#fff" strokeWidth={34} opacity={0.05} />
          })}
        </svg>
        <div style={{ position: 'absolute', top: 196, left: 0, right: 0, height: 72, background: YELLOW, borderTop: `8px solid ${INK}`, borderBottom: `8px solid ${INK}`, overflow: 'hidden' }}>
          <div style={{ fontFamily: 'Anton', fontSize: 44, lineHeight: '56px', color: INK, whiteSpace: 'nowrap', transform: `translateX(${-f * 5}px)` }}>{`${ticker ?? ''}  ·  `.repeat(12)}</div>
        </div>
      </>
    )
  if (set === 'dark')
    return (
      <svg width={1080} height={1920} style={{ position: 'absolute' }}>
        <rect width={1080} height={1920} fill="#10152e" />
        <path d={`M${540 + Math.sin(f / 40) * 60} -60L${-160 + Math.sin(f / 40) * 90} 1920H${1240 + Math.sin(f / 40) * 90}Z`} fill="#ffe9a8" opacity={0.13} />
        {Array.from({ length: 22 }, (_, i) => (
          <circle key={i} cx={random(`x${i}`) * 1080} cy={(random(`y${i}`) * 1920 - f * (0.4 + random(`v${i}`)) + 3840) % 1920} r={4 + 5 * random(`r${i}`)} fill="#ffe9a8" opacity={0.3} />
        ))}
      </svg>
    )
  if (set === 'snow') // Navidad: nieve, montones en el suelo y una ristra de luces
    return (
      <svg width={1080} height={1920} style={{ position: 'absolute' }}>
        {Array.from({ length: 70 }, (_, i) => (
          <circle key={i} cx={random(`x${i}`) * 1080 + Math.sin(f / 25 + i) * 24} cy={(random(`y${i}`) * 1960 + f * (2.5 + 4 * random(`v${i}`))) % 1960} r={6 + 12 * random(`r${i}`)} fill="#fff" opacity={0.55} />
        ))}
        <path d="M-20 1690Q160 1590 380 1670T780 1650T1100 1670V1940H-20Z" fill="#fff" stroke={INK} strokeWidth={10} />
        <path d="M-20 196Q270 280 540 206T1100 196" fill="none" stroke={INK} strokeWidth={8} />
        {Array.from({ length: 12 }, (_, i) => {
          const x = 45 + i * 90
          return <circle key={`l${i}`} cx={x} cy={236 + Math.sin((x / 540) * Math.PI) * 30} r={17} fill={[RED, YELLOW, GREEN][i % 3]} opacity={(i + Math.floor(f / 10)) % 3 ? 1 : 0.45} stroke={INK} strokeWidth={6} />
        })}
      </svg>
    )
  if (set === 'quiz')
    return (
      <svg width={1080} height={1920} style={{ position: 'absolute' }}>
        {Array.from({ length: 160 }, (_, i) => (
          <circle key={i} cx={(i % 10) * 120 + (Math.floor(i / 10) % 2) * 60} cy={Math.floor(i / 10) * 135 + ((f * 1.2) % 270) - 270} r={20} fill="#fff" opacity={0.08} />
        ))}
        {Array.from({ length: 46 }, (_, i) => {
          const [x, y] = i < 15 ? [34, 200 + i * 100] : i < 30 ? [1046, 200 + (i - 15) * 100] : [34 + (i - 30) * 67.5, 200]
          return <circle key={`b${i}`} cx={x} cy={y} r={17} fill={(i + Math.floor(f / 8)) % 2 ? YELLOW : CREAM} stroke={INK} strokeWidth={6} />
        })}
      </svg>
    )
  return null
}

type V<K extends Viz['kind']> = Extract<Viz, { kind: K }>

// Uno, dos o tres jugadores de pie, cada uno con su cifra.
const Dolls = ({ viz, t }: { viz: V<'dolls'>; t: number }) => {
  const n = viz.who.length
  const w = [540, 350, 290][n - 1]
  const seen = viz.still ? 99 : 0
  return (
    <>
      {viz.title && (
        <div style={row(295, 130)}>
          <div style={{ ...tag(fit(viz.title, 84, 820), YELLOW, INK), transform: `scale(${pop(t + seen, 10)}) rotate(-2deg)` }}>{viz.title}</div>
        </div>
      )}
      {viz.who.map((p, i) => {
        const one = n === 1 && p.value !== undefined
        const x = one ? 370 : 540 + (i - (n - 1) / 2) * (n === 2 ? 480 : 335)
        const top = 1285 - w * 1.56
        const value = String(p.value ?? '')
        return (
          <React.Fragment key={p.name + i}>
            <div style={{ position: 'absolute', left: x - w / 2, top, transform: `translateY(${(1 - pop(t + seen - i * 5, 12)) * 900}px)` }}>
              <Doll who={p} width={w} t={t + i * 9} />
              {p.out && (
                <svg viewBox="0 0 100 100" width={w} height={w} style={{ position: 'absolute', left: 0, top: w * 0.3, transform: `scale(${pop(t - 10 - i * 8, 7)})` }}>
                  <path d="M12 12L88 88M88 12L12 88" stroke={INK} strokeWidth={24} strokeLinecap="round" />
                  <path d="M12 12L88 88M88 12L12 88" stroke={RED} strokeWidth={14} strokeLinecap="round" />
                </svg>
              )}
              {p.hidden && <div style={{ ...big(w * 0.55, YELLOW), position: 'absolute', left: 0, right: 0, top: w * 0.42, textAlign: 'center', transform: `scale(${1 + 0.07 * Math.sin(t / 4)})` }}>?</div>}
            </div>
            {value && (
              <div style={{ position: 'absolute', textAlign: 'center', ...(one ? { left: 590, width: 420, top: 620 } : { left: x - 220, width: 440, top: top - 200 }), transform: `scale(${pop(t + seen - 8 - i * 6, 8)})` }}>
                <div style={{ ...big(fit(value, one ? 330 : 190, 370), YELLOW), lineHeight: 1 }}>{value}</div>
                {p.label && <div style={{ ...big(fit(p.label, 74, 370)), marginTop: value.includes(',') ? 26 : 0 }}>{p.label}</div>}
              </div>
            )}
            {!p.hidden && (
              <div style={{ position: 'absolute', left: x - 260, width: 520, top: 1258, textAlign: 'center' }}>
                <span style={tag(fit(p.nick ?? last(p.name), n === 3 ? 48 : 60, n === 3 ? 270 : 420))}>{p.nick ?? last(p.name)}</span>
              </div>
            )}
          </React.Fragment>
        )
      })}
    </>
  )
}

// El favorito, enorme, y el pequeño. Con `fall`, el grande se cae de espaldas.
const Upset = ({ viz, t }: { viz: V<'upset'>; t: number }) => {
  const seen = viz.fall ? 99 : 0
  const down = viz.fall ? interpolate(t, [3, 12], [0, 1], clamp) : 0
  const thud = viz.fall && t > 12 ? Math.sin(t * 2.4) * 16 * Math.exp(-(t - 12) / 5) : 0
  const sides = [viz.big, viz.small]
  return (
    <div style={{ position: 'absolute', inset: 0, transform: `translateY(${thud - 70}px)` }}>
      {sides.map((s, i) => {
        const size = i ? 300 + 220 * down : 520
        const move = i ? `translateX(${(1 - pop(t + seen, 12)) * 600}px)` : `translateX(${(1 - pop(t + seen, 12)) * -700}px) rotate(${down * -80}deg)`
        return (
          <div key={s.team} style={{ position: 'absolute', left: i ? 800 - size / 2 : 30 + down * 410, top: 900 - size, transform: move, transformOrigin: '20% 95%' }}>
            <Shirt team={s.team} width={size} />
          </div>
        )
      })}
      {sides.map((s, i) => (
        <div key={s.team} style={{ position: 'absolute', top: 930, left: i ? 560 : 40, width: 480, textAlign: 'center' }}>
          {viz.fall ? (
            <div style={{ ...big(230, i ? YELLOW : CREAM), transform: `scale(${pop(t - 7 - i * 4, 8)})` }}>{s.pts}</div>
          ) : (
            <div style={{ transform: `scale(${pop(t - 6 - i * 5, 9)})` }}>
              <div style={big(150)}>{s.rec}</div>
              <div style={big(46)}>GANADOS - PERDIDOS</div>
            </div>
          )}
        </div>
      ))}
    </div>
  )
}

const Count = ({ viz, t }: { viz: V<'count'>; t: number }) => {
  const now = Math.round(interpolate(t, [2, 15], [viz.from, viz.to], clamp))
  const done = now === viz.to
  const dots = (n: number) => String(n).replace(/\B(?=(\d{3})+$)/g, '.')
  return (
    <>
      <div style={{ ...row(430, 620), transform: `scale(${done ? 1 + 0.35 * (1 - pop(t - 15, 7)) : 0.9}) rotate(${done ? -3 : 0}deg)` }}>
        <div style={big(fit(dots(Math.max(viz.from, viz.to)), 580, 880), YELLOW)}>{dots(now)}</div>
      </div>
      <div style={row(1060, 150)}>
        <div style={{ ...tag(fit(viz.label, 92, 780)), transform: `scale(${pop(t - 18, 9)})` }}>{viz.label}</div>
      </div>
    </>
  )
}

// Balones que no paran de entrar, con su contador.
const Rain = ({ viz, t }: { viz: V<'rain'>; t: number }) => {
  const every = 62 / viz.n
  const inside = Math.min(viz.n, Math.max(0, Math.floor((t - 9.6) / every) + 1)) // 9,6: lo que tarda un balón en llegar al aro
  return (
    <>
      <svg width={1080} height={1920} style={{ position: 'absolute' }}>
        <rect x={320} y={320} width={440} height={300} rx={22} fill={CREAM} stroke={INK} strokeWidth={14} />
        <rect x={450} y={430} width={180} height={140} fill="none" stroke={RED} strokeWidth={12} />
        {Array.from({ length: 7 }, (_, i) => (
          <path key={i} d={`M${420 + i * 40} 650Q${450 + i * 29 + Math.sin(t) * 12} 740 ${470 + i * 23} 830`} stroke="#fff" strokeWidth={8} fill="none" />
        ))}
        {Array.from({ length: viz.n }, (_, i) => {
          const q = (t - i * every) / 16
          if (q < 0 || q > 1.6) return null
          const x = q < 0.6 ? 540 + (i % 2 ? 620 : -620) * (1 - q / 0.6) : 540
          const y = q < 0.6 ? 900 - 1500 * (q / 0.6) + 1240 * (q / 0.6) ** 2 : 640 + (q - 0.6) * 700
          return (
            <g key={i} transform={`translate(${x} ${y}) rotate(${t * 22})`}>
              <circle r={58} fill="#f5942a" stroke={INK} strokeWidth={8} />
              <path d="M0 -58V58M-58 0H58" stroke={INK} strokeWidth={5} />
            </g>
          )
        })}
        <rect x={400} y={632} width={280} height={26} rx={13} fill={RED} stroke={INK} strokeWidth={8} />
      </svg>
      <div style={row(850, 330)}>
        <div style={{ ...big(330, YELLOW), transform: `scale(${inside < viz.n ? 1 + 0.08 * Math.abs(Math.sin(t * 1.2)) : 1})` }}>{viz.total ? Math.round((inside / viz.n) * viz.total) : inside}</div>
      </div>
      <div style={row(1170, 120)}>
        <div style={tag(fit(viz.label, 84, 860))}>{viz.label}</div>
      </div>
    </>
  )
}

const Clue = ({ viz, t }: { viz: V<'clue'>; t: number }) => (
  <>
    <div style={row(330, 170)}>
      {Array.from({ length: viz.total }, (_, i) => (
        <div key={i} style={{ ...tag(90, i < viz.n ? YELLOW : 'rgba(20,27,52,.45)', i < viz.n ? INK : CREAM), margin: '0 14px', transform: `scale(${i === viz.n - 1 ? 0.6 + 0.6 * pop(t, 8) : 1})` }}>{i + 1}</div>
      ))}
    </div>
    <div style={{ position: 'absolute', top: 560, left: 90, right: 90, height: 470, perspective: 1600 }}>
      <div style={{ height: '100%', background: CREAM, border: `12px solid ${INK}`, borderRadius: 48, boxShadow: `0 20px 0 ${INK}`, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', transform: `rotateY(${(1 - pop(t - 3, 12)) * -90}deg) rotate(${viz.n % 2 ? -2 : 2}deg)` }}>
        {viz.lines.map((l, i) => (
          <div key={l} style={{ ...big(fit(l, Math.min(190, 390 / viz.lines.length), 780), i ? INK : RED), textShadow: 'none' }}>{l}</div>
        ))}
      </div>
    </div>
  </>
)

// El tablón del detective: fichas clavadas con chincheta y, al final, los hilos que unen lo que se repite.
const Board = ({ viz, t }: { viz: V<'board'>; t: number }) => {
  const string = viz.link ? interpolate(t, [4, 22], [0, 1], clamp) : 0
  const same = [{ from: [705, 530], to: [930, 1010], string: [789, 530, 930, 948] }, { from: [695, 650], to: [922, 1132], string: [695, 712, 838, 1132] }]
  return (
    <>
      {viz.cards.map((c, i) => {
        const newest = i === viz.cards.length - 1
        const fresh = newest && !viz.link && viz.fresh === undefined
        return (
          <div key={c.day} style={{ position: 'absolute', top: 330 + i * 480, left: i ? 300 : 80, width: 700, height: 410, background: CREAM, border: `10px solid ${INK}`, borderRadius: 18, boxShadow: `0 16px 0 ${INK}`, opacity: fresh ? Math.min(1, t / 4) : 1, transform: `scale(${fresh ? 0.4 + 0.6 * pop(t, 10) : 1}) rotate(${i ? 2 : -3}deg)` }}>
            <div style={{ position: 'absolute', left: 325, top: -28, width: 44, height: 44, borderRadius: 30, background: RED, border: `8px solid ${INK}` }} />
            <div style={{ ...tag(58), position: 'absolute', left: 30, top: 34 }}>{c.day}</div>
            {c.rows.map(([name, v], k) => (
              <div key={name} style={{ position: 'absolute', left: 36, right: 40, top: 140 + k * 122, display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontFamily: 'Anton', fontSize: 94, lineHeight: 1.2, color: INK }}>
                <span>{name}</span>
                <span style={{ color: v === null ? '#b9ad92' : RED, transform: v !== null && newest && viz.fresh !== undefined && k >= viz.fresh ? `scale(${pop(t - 4 - (k - viz.fresh) * 20, 7)})` : undefined }}>{v ?? '?'}</span>
              </div>
            ))}
          </div>
        )
      })}
      {viz.link && (
        <svg width={1080} height={1920} style={{ position: 'absolute' }}>
          {same.map(({ from, to, string: [a, b, c, d] }, i) => (
            <g key={i} strokeLinecap="round" fill="none">
              <path d={`M${a} ${b}L${a + (c - a) * string} ${b + (d - b) * string}`} stroke={INK} strokeWidth={22} />
              <path d={`M${a} ${b}L${a + (c - a) * string} ${b + (d - b) * string}`} stroke={i ? YELLOW : RED} strokeWidth={12} />
              <ellipse cx={from[0]} cy={from[1]} rx={84} ry={62} stroke={RED} strokeWidth={11} />
              {string === 1 && <ellipse cx={to[0]} cy={to[1]} rx={84} ry={62} stroke={RED} strokeWidth={11} />}
            </g>
          ))}
        </svg>
      )}
    </>
  )
}

// Pantalla partida: el mismo jugador en dos situaciones. `on`: qué mitades se enseñan; la otra queda en sombra.
const Split = ({ viz, t }: { viz: V<'split'>; t: number }) => (
  <>
    {[viz.left, viz.right].map((s, i) => {
      const on = viz.on.includes(i ? 'right' : 'left')
      return (
        <div key={s.title} style={{ position: 'absolute', top: -60, bottom: -60, left: i ? 540 : -60, width: 600, background: i ? '#e2792b' : '#1b2550', overflow: 'hidden' }}>
          <div style={{ position: 'absolute', left: i ? 85 : 145, top: 715, filter: on ? undefined : 'brightness(0)', opacity: on ? 1 : 0.35 }}>
            <Doll who={{ ...viz.who, pose: i ? 'cheer' : 'sad' }} width={370} t={t} />
          </div>
          <div style={{ position: 'absolute', top: 350, left: i ? 0 : 60, width: 540, textAlign: 'center', opacity: on ? 1 : 0.35 }}>
            <span style={tag(fit(s.title, 66, 400), CREAM, INK)}>{s.title}</span>
          </div>
          {on && s.value && <div style={{ position: 'absolute', top: 440, left: i ? 0 : 60, width: 540, textAlign: 'center', ...big(200, YELLOW), lineHeight: 1, transform: `scale(${pop(t - 5, 8)})` }}>{s.value}</div>}
        </div>
      )
    })}
    <div style={{ position: 'absolute', top: -60, bottom: -60, left: 530, width: 20, background: INK }} />
    {viz.note && (
      <div style={row(1245, 90)}>
        <div style={tag(fit(viz.note, 56, 860))}>{viz.note}</div>
      </div>
    )}
  </>
)

// La web, dibujada: cómo se llama y qué hay dentro.
const Web = ({ viz, t }: { viz: V<'web'>; t: number }) => (
  <div style={{ position: 'absolute', top: 330, left: 120, right: 120, height: 860, background: '#10152e', border: `12px solid ${INK}`, borderRadius: 60, boxShadow: `0 22px 0 ${INK}`, overflow: 'hidden', transform: `translateY(${(1 - pop(t, 12)) * 1300}px) rotate(-2deg)` }}>
    <div style={{ margin: 34, height: 100, borderRadius: 50, background: CREAM, fontFamily: 'Anton', fontSize: 52, lineHeight: '96px', color: INK, textAlign: 'center' }}>{viz.url.slice(0, Math.max(0, Math.floor((t - 4) * 1.6)))}</div>
    {viz.rows.map((r, i) => (
      <div key={r} style={{ margin: '0 34px 26px', height: 190, borderRadius: 30, background: '#2a3770', display: 'flex', alignItems: 'center', padding: '0 36px', transform: `translateX(${(1 - pop(t - 14 - i * 5, 11)) * 900}px)` }}>
        <div style={{ width: 92, height: 92, flexShrink: 0, borderRadius: 60, background: [GREEN, YELLOW, RED][i % 3], border: `8px solid ${INK}`, marginRight: 34 }} />
        <div style={{ ...big(fit(r, 74, 540)), textShadow: 'none' }}>{r}</div>
      </div>
    ))}
  </div>
)

// Sus tiros, uno a uno: el que entra se queda en color y el fallado se apaga y se tacha.
const Tries = ({ viz, t }: { viz: V<'tries'>; t: number }) => (
  <>
    {viz.rows.map((r, i) => {
      const seen = i < (viz.still ?? 0) ? 99 : 0
      const w = 940 / r.shots.length
      const step = r.shots.length > 7 ? 3 : 6 // con muchos tiros, más deprisa, que si no la cuenta no llega a salir
      const made = r.shots.filter(Boolean).length
      return (
        <div key={r.title} style={{ position: 'absolute', left: 70, width: 940, top: viz.rows.length > 1 ? 290 + i * 470 : 480, textAlign: 'center' }}>
          <span style={tag(64, CREAM, INK)}>{r.title}</span>
          <svg width={940} height={w} viewBox={`0 0 ${r.shots.length * 100} 100`} style={{ display: 'block', marginTop: 24, overflow: 'visible' }}>
            {r.shots.map((ok, k) => (
              <g key={k} transform={`translate(${k * 100 + 50} 50) scale(${pop(t + seen - 4 - k * step, 8)})`} stroke={INK} strokeLinecap="round">
                <circle r={42} fill={ok ? '#f5942a' : '#5b6488'} strokeWidth={6} />
                <path d="M0 -42V42M-42 0H42" strokeWidth={4} opacity={ok ? 1 : 0.5} />
                {!ok && <path d="M-26 -26L26 26M26 -26L-26 26" stroke={RED} strokeWidth={13} />}
              </g>
            ))}
          </svg>
          <div style={{ ...big(150, made * 2 > r.shots.length ? YELLOW : CREAM), marginTop: 6, transform: `scale(${pop(t + seen - 8 - r.shots.length * step, 8)})` }}>{`${made} DE ${r.shots.length}`}</div>
        </div>
      )
    })}
  </>
)

// El tiro que lo decide todo. En el aire: a oscuras, cámara lenta, el reloj con décimas y la imagen acercándose al aro. Al acabar: entra o se sale.
const HOOP = [775, 640]
const Last = ({ viz, t, dur }: { viz: V<'last'>; t: number; dur: number }) => {
  const { who, block, end, rim } = viz
  const q = interpolate(t, [rim ? 0 : 7, Math.max(12, dur - 2)], [0, 1], clamp)
  const p = 1 - (1 - q) ** 1.5 // sale deprisa y se va frenando según llega
  const air = rim ? [700 + 70 * q, 610 - 1080 * q * (1 - q)] : [(1 - p) ** 2 * 212 + 2 * p * (1 - p) * 470 + p * p * (HOOP[0] - 5), (1 - p) ** 2 * 800 + 2 * p * (1 - p) * 40 + p * p * 612]
  const [x, y] = end === 'in' ? [HOOP[0], t < 3 ? 625 : 640 + (t - 3) * 32] : end === 'out' ? [735 - t * 15, 612 - 21 * t + 1.35 * t * t] : air
  const net = end === 'in' && t > 4 ? Math.sin(t * 1.4) * 30 * Math.exp(-(t - 4) / 9) : 0
  const shake = end === 'out' ? Math.sin(t * 2.6) * 12 * Math.exp(-t / 5) : 0 // el aro, del golpe
  const zoom = end ? 1.12 : 1 + 0.32 * q * q
  const beat = Math.exp(-(t % HEART) / 7) // al ritmo del latido
  const s = viz.clock && viz.clock[0] + (viz.clock[1] - viz.clock[0]) * q
  const w = 300
  const top = end ? 480 : rim ? interpolate(1 - (1 - q) ** 2, [0, 1], [930, 600]) : 817
  const left = end ? 140 : rim ? 505 : 62
  return (
    <>
      <div style={{ position: 'absolute', inset: 0, transform: `scale(${zoom + (end ? 0 : 0.012 * beat)})`, transformOrigin: `${HOOP[0]}px ${HOOP[1]}px` }}>
        <svg width={1080} height={1920} style={{ position: 'absolute', overflow: 'visible' }}>
          <rect x={595} y={300} width={360} height={300} rx={20} fill={CREAM} stroke={INK} strokeWidth={14} />
          <rect x={695} y={420} width={160} height={130} fill="none" stroke={RED} strokeWidth={12} />
          {!end && !rim && Array.from({ length: 9 }, (_, i) => {
            const b = p - 0.035 * (i + 1)
            return b > 0 && <circle key={i} cx={(1 - b) ** 2 * 212 + 2 * b * (1 - b) * 470 + b * b * (HOOP[0] - 5)} cy={(1 - b) ** 2 * 800 + 2 * b * (1 - b) * 40 + b * b * 612} r={20 - i * 1.8} fill={YELLOW} opacity={0.5 - i * 0.05} />
          })}
          {(rim || end || t > 6) && (
            <g transform={`translate(${x} ${y}) rotate(${end ? t * 20 : t * 5})`}>
              <circle r={62} fill="#f5942a" stroke={INK} strokeWidth={8} />
              <path d="M0 -62V62M-62 0H62M-44 -44C-16 -20 -16 20 -44 44M44 -44C16 -20 16 20 44 44" fill="none" stroke={INK} strokeWidth={5} />
            </g>
          )}
          <g transform={`rotate(${shake / 3} 950 660)`}>
            {Array.from({ length: 7 }, (_, i) => (
              <path key={i} d={`M${655 + i * 40} 668Q${685 + i * 28 + net} 770 ${705 + i * 23 + net} 860`} stroke="#fff" strokeWidth={8} fill="none" />
            ))}
            <rect x={635} y={648} width={280} height={28} rx={14} fill={RED} stroke={INK} strokeWidth={8} />
          </g>
        </svg>
        {block && !end && (
          <div style={{ position: 'absolute', left: 300, top: 760 - 190 * Math.sin(Math.PI * Math.min(1, 0.15 + 0.8 * q)) }}>
            <Doll who={{ ...block, pose: 'reach' }} width={330} t={t * 0.3} sweat />
          </div>
        )}
        {who && (
          <div style={{ position: 'absolute', left, top }}>
            <Doll who={{ ...who, pose: end === 'in' ? 'cheer' : end === 'out' ? 'sad' : !rim && t < 7 ? 'shoot' : 'reach' }} width={w} t={end ? t : t * 0.3} sweat={end !== 'in'} />
          </div>
        )}
      </div>
      {!end && <div style={{ position: 'absolute', inset: 0, background: 'radial-gradient(ellipse at 50% 40%, transparent 45%, #e5263e 135%)', opacity: 0.25 + 0.6 * beat }} />}
      {s !== undefined && !end && <div style={{ ...big(150, RED), position: 'absolute', left: 60, top: 290, WebkitTextStroke: `10px ${CREAM}`, paintOrder: 'stroke fill', textShadow: 'none', transform: `scale(${1 + 0.06 * beat})` }}>{s.toFixed(1).replace('.', ',')}</div>}
      {who && (
        <div style={{ position: 'absolute', left: end ? 22 : left - 60, width: 420, top: end ? 965 : 1262, textAlign: 'center', opacity: rim ? 0 : end ? 1 : 1 - 3 * (zoom - 1) }}>
          <span style={tag(fit(who.nick ?? last(who.name), 56, 340))}>{who.nick ?? last(who.name)}</span>
        </div>
      )}
      {end && (
        <div style={{ ...row(1050, 260), transform: `scale(${1 + 0.5 * (1 - pop(t - 1, 8))}) rotate(${end === 'in' ? -5 : 3}deg)` }}>
          <div style={big(fit(viz.label ?? (end === 'in' ? '¡DENTRO!' : '¡FUERA!'), 270, 900), end === 'in' ? YELLOW : CREAM)}>{viz.label ?? (end === 'in' ? '¡DENTRO!' : '¡FUERA!')}</div>
        </div>
      )}
    </>
  )
}

// El regalo sin abrir, para dejar en el aire lo que aún no se sabe. Salta con los golpes de sfx/gift.wav (dura 45 fotogramas)
const Gift = ({ viz, t }: { viz: V<'gift'>; t: number }) => {
  const k = t % 45
  const hop = Math.max(0, ...[0, 4, 8, 19, 23, 26].map((at) => (k >= at && k < at + 4 ? Math.sin(((k - at) / 4) * Math.PI) : 0)))
  const open = k > 18 && k < 34 ? Math.sin(((k - 18) / 16) * Math.PI) : 0 // la tapa se levanta un poco y sale luz, pero no se ve qué hay
  return (
    <>
      {viz.title && (
        <div style={row(295, 130)}>
          <div style={{ ...tag(fit(viz.title, 84, 820), YELLOW, INK), transform: `scale(${pop(t, 10)}) rotate(-2deg)` }}>{viz.title}</div>
        </div>
      )}
      <svg width={1080} height={1920} style={{ position: 'absolute', transform: `translateY(${(1 - pop(t, 12)) * 900 - hop * 24}px) rotate(${hop * Math.sin(t * 2) * 3}deg)`, transformOrigin: '540px 1160px' }}>
        <path d={`M300 780L${120 - open * 60} 470H${960 + open * 60}L780 780Z`} fill="#fff3b0" opacity={0.75 * open} />
        <g stroke={INK} strokeWidth={14} strokeLinejoin="round">
          <path d="M250 780H830V1180H250Z" fill={RED} />
          <path d="M490 780H590V1180H490Z" fill={YELLOW} />
          <g transform={`translate(0 ${-70 * open}) rotate(${-7 * open} 250 780)`}>
            <path d="M215 670H865V790H215Z" fill={RED} />
            <path d="M490 670H590V790H490Z" fill={YELLOW} />
            <path d="M540 670Q380 470 330 580T540 670Q700 470 750 580T540 670Z" fill={YELLOW} />
            <circle cx={540} cy={655} r={36} fill={YELLOW} />
          </g>
        </g>
      </svg>
      <div style={row(1235, 110)}>
        <div style={{ ...tag(fit(viz.label, 76, 820)), transform: `scale(${pop(t - 8, 9)})` }}>{viz.label}</div>
      </div>
    </>
  )
}

const FULL = ['last', 'dolls', 'upset', 'count', 'rain', 'clue', 'board', 'split', 'web', 'tries', 'gift']
export const isFull = (v: Viz) => FULL.includes(v.kind)
// dónde se pone el balón narrador (mide 210) para no tapar nada: izquierda y arriba
export const seat = (v: Viz): [number, number] =>
  v.kind === 'last' ? (v.end ? [345, 270] : [800, 1060]) : v.kind === 'upset' ? [435, 1105] : v.kind === 'clue' ? [435, 1100] : v.kind === 'rain' ? [70, 900] : v.kind === 'count' ? [435, 250]
  : v.kind === 'split' || (v.kind === 'dolls' && v.who.length === 2) ? [435, 1025] : v.kind === 'dolls' && v.who.length > 2 ? [435, v.title ? 500 : 290] : [28, 1085]
export const Full = ({ viz, t, dur }: { viz: Viz; t: number; dur: number }) => {
  if (viz.kind === 'dolls') return <Dolls viz={viz} t={t} />
  if (viz.kind === 'last') return <Last viz={viz} t={t} dur={dur} />
  if (viz.kind === 'upset') return <Upset viz={viz} t={t} />
  if (viz.kind === 'count') return <Count viz={viz} t={t} />
  if (viz.kind === 'rain') return <Rain viz={viz} t={t} />
  if (viz.kind === 'clue') return <Clue viz={viz} t={t} />
  if (viz.kind === 'board') return <Board viz={viz} t={t} />
  if (viz.kind === 'split') return <Split viz={viz} t={t} />
  if (viz.kind === 'web') return <Web viz={viz} t={t} />
  if (viz.kind === 'tries') return <Tries viz={viz} t={t} />
  if (viz.kind === 'gift') return <Gift viz={viz} t={t} />
  return null
}
