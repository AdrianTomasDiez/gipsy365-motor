// Vídeo de presentación de Gipsy365 (v3, 21 s, vertical). Guion en ../GUION.md.
// Idea: un móvil grande y una "cámara" que hace zoom a cada dato, con rótulos grandes estilo TikTok y cortes rápidos.
import type { CSSProperties, ReactNode } from 'react'
import React from 'react'
import { AbsoluteFill, Easing, Html5Audio, Img, Sequence, interpolate, spring, staticFile, useCurrentFrame } from 'remotion'

void React
const FPS = 30
const ORANGE = '#ff8a2a'
const GREEN = '#39ff8a'
const RED = '#ff4d6a'
const GOLD = '#ffcc40'
const TG_BLUE = '#2aabee'
export const DURATION = 1230
// Los tiempos se escribieron para un montaje de 21 s; M() los lleva al de 41 s, ajustado a la voz en off
// (pares [fotograma viejo, segundo nuevo]).
const ANCHORS: [number, number][] = [
  [0, 0], [46, 1.7], [52, 2.0], [94, 6.4], [96, 6.6], [126, 8.4], [148, 9.0], [152, 9.2], [200, 11.6], [202, 11.8],
  [246, 14.6], [250, 14.8], [290, 17.4], [292, 17.6], [314, 19.6], [316, 19.8], [322, 20.2], [350, 21.6], [354, 21.7],
  [394, 23.4], [398, 23.6], [424, 26.0], [426, 26.2], [432, 26.6], [480, 29.6], [484, 29.8], [512, 32.2], [514, 32.3],
  [546, 34.2], [556, 34.8], [630, 41],
]
const M = (f: number) => Math.round(interpolate(f, ANCHORS.map((a) => a[0]), ANCHORS.map((a) => a[1] * FPS)))

const fonts = `
@font-face { font-family: Anton; src: url(${staticFile('Anton-Regular.ttf')}); }
@font-face { font-family: Orbitron; src: url(${staticFile('Orbitron.ttf')}); font-weight: 400 900; }
@font-face { font-family: Rajdhani; src: url(${staticFile('Rajdhani-Bold.ttf')}); font-weight: 700; }`

const clamp = { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' } as const
const pop = (frame: number, at: number, damping = 12) => spring({ frame: frame - at, fps: FPS, config: { damping, mass: 0.5 } })

// ---------- Móvil ----------
// La pantalla se dibuja a 390x844 px CSS (como las capturas) y se escala: k px de vídeo por px CSS.
const SCR_W = 390
const SCR_H = 844
const PHONE_W = 740
const BEZEL = 16
const K = (PHONE_W - 2 * BEZEL) / SCR_W
const PHONE_H = SCR_H * K + 2 * BEZEL
const PHONE_CY = 1080
const SCREEN_LEFT = 540 - PHONE_W / 2 + BEZEL
const SCREEN_TOP = PHONE_CY - PHONE_H / 2 + BEZEL
// Punto del vídeo donde cae un punto (x, y) de la pantalla del móvil, en px CSS.
const at = (x: number, y: number): [number, number] => [SCREEN_LEFT + x * K, SCREEN_TOP + y * K]

const Phone = ({ children, style }: { children: ReactNode; style?: CSSProperties }) => (
  <div
    style={{
      position: 'absolute',
      left: 540 - PHONE_W / 2,
      top: PHONE_CY - PHONE_H / 2,
      width: PHONE_W,
      height: PHONE_H,
      borderRadius: 96,
      padding: BEZEL,
      background: 'linear-gradient(145deg, #3a3f4f, #15171f 40%, #2b2f3b)',
      boxShadow: '0 0 0 2px #5b6275, 0 0 90px rgba(255,138,42,.28), 0 60px 120px rgba(0,0,0,.8)',
      ...style,
    }}
  >
    <div style={{ width: SCR_W * K, height: SCR_H * K, borderRadius: 80, overflow: 'hidden', position: 'relative', background: '#07080d' }}>
      <div style={{ width: SCR_W, height: SCR_H, transform: `scale(${K})`, transformOrigin: 'top left', position: 'absolute', overflow: 'hidden' }}>{children}</div>
      {/* isla de la cámara */}
      <div style={{ position: 'absolute', top: 14, left: '50%', width: 190, height: 52, marginLeft: -95, borderRadius: 26, background: '#000' }} />
    </div>
  </div>
)

const Shot = ({ name, y = 0, style }: { name: string; y?: number; style?: CSSProperties }) => (
  <Img src={staticFile(`shots/${name}.png`)} style={{ position: 'absolute', left: 0, top: 0, width: SCR_W, transform: `translateY(${-y}px)`, ...style }} />
)

// Toque del dedo en (x, y) px CSS de la pantalla.
const Tap = ({ x, y, t0 }: { x: number; y: number; t0: number }) => {
  const frame = useCurrentFrame()
  const t = frame - t0
  if (t < -6 || t > 20) return null
  const o = interpolate(t, [-6, 0, 12, 20], [0, 1, 1, 0], clamp)
  const press = interpolate(t, [-6, 0, 4], [1.4, 0.8, 1], clamp)
  const ring = interpolate(t, [0, 20], [1, 3.2], clamp)
  return (
    <>
      <div style={{ position: 'absolute', left: x - 26, top: y - 26, width: 52, height: 52, borderRadius: 26, border: '3px solid #fff', opacity: o * (1 - (ring - 1) / 2.2), transform: `scale(${ring})` }} />
      <div style={{ position: 'absolute', left: x - 26, top: y - 26, width: 52, height: 52, borderRadius: 26, background: 'rgba(255,255,255,.6)', boxShadow: '0 0 24px #fff', opacity: o, transform: `scale(${press})` }} />
    </>
  )
}

// Marco que resalta una zona de la pantalla (px CSS).
const Highlight = ({ x, y, w, h, from, to, color = GREEN }: { x: number; y: number; w: number; h: number; from: number; to: number; color?: string }) => {
  const frame = useCurrentFrame()
  if (frame < from || frame > to) return null
  const p = pop(frame, from, 14)
  const o = interpolate(frame, [to - 5, to], [1, 0], clamp)
  return (
    <div
      style={{
        position: 'absolute',
        left: x - 6,
        top: y - 6,
        width: w + 12,
        height: h + 12,
        borderRadius: 14,
        border: `3px solid ${color}`,
        boxShadow: `0 0 18px ${color}, inset 0 0 18px ${color}55`,
        opacity: p * o,
        transform: `scale(${1.15 - 0.15 * p})`,
      }}
    />
  )
}

// ---------- Pantallas ----------
// App: Inicio → toque en el pick → sube la hoja → baja hasta la racha y las casas.
const AppScreen = () => {
  const frame = useCurrentFrame()
  const sheet = interpolate(frame, [M(130), M(130) + 16], [SCR_H, 0], { ...clamp, easing: Easing.bezier(0.2, 0.9, 0.1, 1) })
  const homeY = interpolate(frame, [M(58), M(86), M(89), M(96)], [0, 430, 430, 0], { ...clamp, easing: Easing.inOut(Easing.cubic) })
  const scrolled = interpolate(frame, [M(246), M(246) + 16], [0, 1], { ...clamp, easing: Easing.inOut(Easing.cubic) })
  return (
    <>
      {/* Inicio: baja por la lista de picks y vuelve arriba; la cabecera y la barra de abajo quedan fijas */}
      <Shot name="home-full" y={homeY} />
      <div style={{ position: 'absolute', left: 0, top: 0, width: SCR_W, height: 58, overflow: 'hidden' }}>
        <Shot name="home" />
      </div>
      <div style={{ position: 'absolute', left: 0, bottom: 0, width: SCR_W, height: 56, overflow: 'hidden' }}>
        <Img src={staticFile('shots/home.png')} style={{ position: 'absolute', left: 0, bottom: 0, width: SCR_W }} />
      </div>
      <Highlight x={16} y={190} w={358} h={94} from={M(96)} to={M(128)} />
      <Tap x={200} y={236} t0={M(126)} />
      <div style={{ position: 'absolute', inset: 0, background: `rgba(0,0,0,${0.65 * (1 - sheet / SCR_H)})` }} />
      <div style={{ position: 'absolute', inset: 0, transform: `translateY(${sheet}px)` }}>
        <Shot name="sheet" y={scrolled * 400} style={{ opacity: 1 - scrolled }} />
        <Shot name="sheet2" y={(scrolled - 1) * 220} style={{ opacity: scrolled }} />
        <Highlight x={420 - 403} y={222} w={356} h={222} from={M(156)} to={M(200)} />
        <Highlight x={598 - 400} y={542} w={174} h={86} from={M(204)} to={M(244)} />
        <Highlight x={16} y={636} w={358} h={86} from={M(214)} to={M(244)} color={GOLD} />
        <Highlight x={16} y={404} w={358} h={72} from={M(266)} to={M(290)} />
        <Highlight x={16} y={624} w={358} h={122} from={M(292)} to={M(312)} color={GOLD} />
      </div>
    </>
  )
}

// Banca: cifras, la curva y el historial con ganados y perdidos (la página se desplaza sola).
const BankScreen = () => {
  const frame = useCurrentFrame()
  const y = interpolate(frame, [M(352), M(352) + 20, M(392), M(392) + 20], [0, 330, 330, 880], { ...clamp, easing: Easing.inOut(Easing.cubic) })
  return (
    <>
      <Shot name="bank" y={y} />
      <div style={{ position: 'absolute', left: 0, bottom: 0, width: SCR_W, height: 56, overflow: 'hidden' }}>
        <Img src={staticFile('shots/bank-top.png')} style={{ position: 'absolute', left: 0, bottom: 0, width: SCR_W }} />
      </div>
      <Highlight x={16} y={72} w={358} h={276} from={M(330)} to={M(350)} />
    </>
  )
}

// Telegram: el canal con los mensajes que manda el bot de verdad, y el aviso que cae arriba.
const font = 'Segoe UI, Roboto, Arial, sans-serif'
const Bubble = ({ t0, img, children, button, gold }: { t0: number; img?: string; children: ReactNode; button?: string; gold?: boolean }) => {
  const frame = useCurrentFrame()
  if (frame < t0) return null
  const p = pop(frame, t0, 14)
  return (
    <div style={{ marginTop: 10, opacity: p, transform: `translateY(${(1 - p) * 60}px) scale(${0.9 + 0.1 * p})`, transformOrigin: 'bottom left' }}>
      <div style={{ background: '#182533', borderRadius: 14, overflow: 'hidden', width: 330, boxShadow: gold ? `0 0 0 2px ${GOLD}, 0 0 22px ${GOLD}88` : undefined }}>
        {img && <Img src={staticFile(`tg/${img}`)} style={{ width: '100%', display: 'block' }} />}
        <div style={{ padding: '8px 11px 9px', fontFamily: font, fontSize: 14, lineHeight: 1.38, color: '#e9eef4' }}>{children}</div>
      </div>
      {button && (
        <div style={{ width: 330, marginTop: 4, padding: '8px 0', textAlign: 'center', borderRadius: 10, background: 'rgba(42,171,238,.25)', color: '#fff', fontFamily: font, fontSize: 14, fontWeight: 600 }}>{button}</div>
      )}
    </div>
  )
}
const B = ({ children }: { children: ReactNode }) => <b style={{ fontWeight: 700 }}>{children}</b>

const TelegramScreen = () => {
  const frame = useCurrentFrame()
  const banner = interpolate(frame, [M(432), M(432) + 12, M(480) - 10, M(480)], [-120, 0, 0, -120], { ...clamp, easing: Easing.out(Easing.cubic) })
  // la conversación sube cuando llegan mensajes nuevos
  const lift = interpolate(frame, [478, 490, 508, 520], [0, 0, 0, 0], clamp)
  return (
    <div style={{ position: 'absolute', inset: 0, background: '#0e1621', display: 'flex', flexDirection: 'column' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '60px 14px 10px', background: '#17212b', zIndex: 1 }}>
        <Img src={staticFile('favicon.svg')} style={{ width: 40, height: 40, borderRadius: 20, background: '#07080d', padding: 4 }} />
        <div style={{ fontFamily: font }}>
          <div style={{ color: '#fff', fontSize: 17, fontWeight: 700 }}>Gipsy365</div>
          <div style={{ color: '#7f91a4', fontSize: 13 }}>canal · 40 suscriptores</div>
        </div>
      </div>
      <div style={{ flex: 1, display: 'flex', flexDirection: 'column', justifyContent: 'flex-end', padding: '0 12px 22px', overflow: 'hidden', transform: `translateY(${lift}px)` }}>
        <Bubble t0={0}>
          <B>📊 Resultados de ayer · NBA</B>
          <div>✅ Buzelis · Menos de 5,5 rebotes · +0,74 u</div>
          <div>✅ Bitadze · Menos de 7,5 puntos · +0,80 u</div>
          <div>❌ Da Silva · Más de 10,5 puntos · −1 u</div>
          <div>❌ Allen · Más de 2,5 rebotes · −1 u</div>
        </Bubble>
        <Bubble t0={M(440)} img="pick.png" button="📊 Ver historial completo">
          <B>🏀 NBA · Boston Celtics vs San Antonio Spurs</B>
          <div>🕑 Esta madrugada a las 02:00</div>
          <div style={{ marginTop: 6 }}>
            🎯 <B>Jayson Tatum · Más de 5,5 asistencias</B>
          </div>
          <div>
            💶 Cuota <B>1,53</B> · NBA
          </div>
        </Bubble>
        <Bubble t0={M(486)} img="vip-blur.png" button="🔓 Entrar al VIP" gold>
          <B>🔒 PICK VIP DE HOY · NBA</B>
          <div>
            Cuota <B>1,93</B> · Probabilidad <B>67 %</B> · ya en el canal VIP
          </div>
        </Bubble>
        <Bubble t0={M(516)}>
          <B>★ VIP GANADO ✅</B> · Kelly Oubre Jr. +12,5 puntos
          <div>
            Hizo <B>14</B> · cuota 1,93 · <B>+0,93 u</B>
          </div>
        </Bubble>
      </div>
      {/* aviso de Telegram que cae desde arriba */}
      <div style={{ position: 'absolute', left: 10, right: 10, top: 12, transform: `translateY(${banner}px)`, zIndex: 2, background: 'rgba(40,46,58,.96)', borderRadius: 18, padding: '10px 12px', display: 'flex', gap: 10, alignItems: 'center', boxShadow: '0 10px 30px rgba(0,0,0,.5)' }}>
        <div style={{ width: 36, height: 36, borderRadius: 9, background: TG_BLUE, display: 'grid', placeItems: 'center' }}>
          <TgIcon size={22} />
        </div>
        <div style={{ fontFamily: font, color: '#fff', fontSize: 13.5, lineHeight: 1.3 }}>
          <b>Gipsy365</b>
          <div style={{ color: '#cfd6e2' }}>🏀 Nuevo pick: Tatum · Más de 5,5 asistencias</div>
        </div>
      </div>
    </div>
  )
}

const TgIcon = ({ size }: { size: number }) => (
  <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="#fff" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round">
    <path d="M21 4.5L3 11.6l6 2.1 2.1 6.3 3.3-4 5.2 3.8zM9 13.7L21 4.5" />
  </svg>
)

// ---------- Cámara ----------
// Puntos clave: [fotograma, zoom, punto del vídeo que queda en el centro (x, y)]. Entre puntos, movimiento suave.
// La cámara apunta al centro de la pantalla; los rótulos van encima, centrados a 1440.
const CX = 540
const CY = 960
const REST: [number, number] = [CX, PHONE_CY]
const ZR = 1 // zoom en reposo
const CAM: [number, number, [number, number]][] = [
  [M(48), ZR, REST],
  [M(86), ZR, REST],
  [M(100), 1.75, at(195, 236)],
  [M(126), 1.75, at(195, 236)],
  [M(140), ZR * 1.05, REST],
  [M(150), ZR * 1.05, REST],
  [M(162), 1.85, at(195, 330)],
  [M(198), 1.9, at(195, 340)],
  [M(210), 1.7, at(195, 640)],
  [M(244), 1.75, at(195, 650)],
  [M(262), 1.8, at(195, 440)],
  [M(288), 1.8, at(195, 440)],
  [M(298), 1.8, at(195, 685)],
  [M(314), 1.8, at(195, 685)],
  [M(322), ZR, REST],
  [M(328), 1.55, at(195, 210)],
  [M(348), 1.55, at(195, 210)],
  [M(358), 1.25, at(195, 420)],
  [M(390), 1.25, at(195, 420)],
  [M(404), 1.45, at(195, 380)],
  [M(424), 1.5, at(195, 380)],
  [M(432), ZR, REST],
  [M(446), 1.3, at(195, 620)],
  [M(470), 1.4, at(195, 560)],
  [M(484), 1.4, at(195, 560)],
  [M(496), 1.45, at(195, 640)],
  [M(512), 1.45, at(195, 640)],
  [M(522), 1.5, at(195, 760)],
  [M(540), 1.5, at(195, 760)],
  [M(552), ZR, REST],
]
const camAt = (f: number) => {
  let i = CAM.findIndex(([t]) => t > f)
  if (i === -1) i = CAM.length
  if (i === 0) return { z: ZR, x: REST[0], y: REST[1] }
  const a = CAM[i - 1]
  const b = CAM[Math.min(i, CAM.length - 1)]
  const p = b[0] === a[0] ? 1 : Easing.inOut(Easing.cubic)((f - a[0]) / (b[0] - a[0]))
  // zoom máximo 1,45: así cabe todo el ancho de la pantalla del móvil y no se corta nada
  const z = Math.min(1.45, a[1] + (b[1] - a[1]) * p)
  const y = a[2][1] + (b[2][1] - a[2][1]) * p
  // con zoom, que no se vea fondo encima del móvil (abajo da igual: ahí van los rótulos y el aviso)
  const top = PHONE_CY - PHONE_H / 2
  const y2 = PHONE_H * z >= 1920 ? Math.max(y, top + CY / z) : y
  return { z, x: a[2][0] + (b[2][0] - a[2][0]) * p, y: y2 }
}

// Cortes con barrido: la escena sale disparada a un lado y la siguiente entra por el otro (con desenfoque de movimiento).
const WHIPS = [M(316), M(426)]
const whipAt = (f: number) => {
  for (const w of WHIPS) {
    if (f >= w - 6 && f < w) return interpolate(f, [w - 6, w], [0, -1300], { easing: Easing.in(Easing.cubic) })
    if (f >= w && f < w + 6) return interpolate(f, [w, w + 6], [1300, 0], { easing: Easing.out(Easing.cubic) })
  }
  return 0
}

const Stage = () => {
  const frame = useCurrentFrame()
  const c = camAt(frame)
  const prev = camAt(frame - 1)
  const wx = whipAt(frame)
  const speed = Math.hypot(c.x * c.z - prev.x * prev.z, c.y * c.z - prev.y * prev.z) + Math.abs(wx - whipAt(frame - 1))
  const blur = Math.min(14, speed / 40)
  // entrada del móvil desde abajo (girando) y salida al final
  const enter = pop(frame, M(44), 13)
  const leave = interpolate(frame, [M(548), M(548) + 14], [0, 1], { ...clamp, easing: Easing.in(Easing.cubic) })
  if (frame < M(40) || frame > M(548) + 18) return null
  const screen = frame < M(316) ? <AppScreen /> : frame < M(426) ? <BankScreen /> : <TelegramScreen />
  return (
    <AbsoluteFill
      style={{
        transform: `translate(${CX - c.x * c.z + wx}px, ${CY - c.y * c.z}px) scale(${c.z})`,
        transformOrigin: '0 0',
        filter: blur > 0.5 ? `blur(${blur}px)` : undefined,
      }}
    >
      <Phone style={{ transform: `translateY(${(1 - enter) * 1500 + leave * 1700}px) rotate(${(1 - enter) * -14 + leave * 10}deg)` }}>{screen}</Phone>
    </AbsoluteFill>
  )
}

// ---------- Rótulos ----------
type Line = { t: string; c?: 'green' | 'orange' | 'red' | 'gold' | 'white' | 'blue' }
const CAPS: { from: number; to: number; lines: Line[] }[] = [
  { from: M(52), to: M(94), lines: [{ t: 'Comparamos' }, { t: '+10.000 cuotas', c: 'green' }, { t: 'cada 5 minutos' }] },
  { from: M(96), to: M(148), lines: [{ t: 'y te damos' }, { t: 'el pick con valor', c: 'orange' }] },
  { from: M(152), to: M(200), lines: [{ t: 'La apuesta' }, { t: 'y la mejor cuota', c: 'green' }] },
  { from: M(202), to: M(246), lines: [{ t: 'Nuestra probabilidad' }, { t: 'contra la de la casa', c: 'gold' }] },
  { from: M(250), to: M(290), lines: [{ t: 'Su racha,' }, { t: 'partido a partido', c: 'green' }] },
  { from: M(292), to: M(314), lines: [{ t: 'La cuota' }, { t: 'en cada casa', c: 'gold' }] },
  { from: M(322), to: M(350), lines: [{ t: 'Todos los picks' }, { t: 'públicos', c: 'green' }] },
  { from: M(354), to: M(394), lines: [{ t: 'Pick a pick,' }, { t: 'desde el día 1', c: 'orange' }] },
  { from: M(398), to: M(424), lines: [{ t: 'Aciertos', c: 'green' }, { t: 'y fallos', c: 'red' }] },
  { from: M(432), to: M(480), lines: [{ t: 'Te llegan gratis' }, { t: 'a Telegram', c: 'blue' }] },
  { from: M(484), to: M(512), lines: [{ t: '+1 pick VIP', c: 'gold' }, { t: 'al día' }] },
  { from: M(514), to: M(546), lines: [{ t: 'Y el resultado,' }, { t: 'al momento', c: 'green' }] },
]
const BOX: Record<string, [string, string]> = {
  green: [GREEN, '#04140a'],
  orange: [ORANGE, '#1a0b00'],
  red: [RED, '#fff'],
  gold: [GOLD, '#1a1200'],
  blue: [TG_BLUE, '#fff'],
}

const Caption = ({ from, to, lines }: { from: number; to: number; lines: Line[] }) => {
  const frame = useCurrentFrame()
  if (frame < from || frame > to) return null
  const out = interpolate(frame, [to - 4, to], [1, 0], clamp)
  let k = 0 // orden de la palabra en todo el rótulo: cada una entra 3 fotogramas después de la anterior
  return (
    <div style={{ position: 'absolute', top: 1440, left: 0, right: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 10, opacity: out, transform: `translateY(-50%) scale(${0.85 + 0.15 * out})` }}>
      {lines.map((l, i) => {
        const box = l.c && l.c !== 'white' ? BOX[l.c] : null
        const words = l.t.split(' ')
        const first = k
        k += words.length
        const pb = pop(frame, from + first * 3, 10)
        return (
          <div
            key={i}
            style={{
              fontFamily: 'Anton',
              fontSize: 104,
              lineHeight: 1.08,
              textTransform: 'uppercase',
              padding: box ? '2px 26px 6px' : '0 10px',
              borderRadius: 14,
              color: box ? box[1] : '#fff',
              background: box ? box[0] : undefined,
              boxShadow: box ? `0 0 40px ${box[0]}99` : undefined,
              textShadow: box ? undefined : '0 6px 0 #000, 0 0 30px rgba(0,0,0,.9)',
              transform: box ? `scale(${Math.max(0, 0.6 + 0.4 * pb)}) rotate(${(1 - pb) * (i % 2 ? 6 : -6)}deg)` : undefined,
              display: 'flex',
              gap: '0.25em',
            }}
          >
            {words.map((w, j) => {
              const p = pop(frame, from + (first + j) * 3, 9)
              return (
                <span key={j} style={{ display: 'inline-block', opacity: Math.min(1, p * 2), transform: `scale(${2.6 - 1.6 * p})`, filter: p < 0.9 ? `blur(${(1 - p) * 10}px)` : undefined }}>
                  {w}
                </span>
              )
            })}
          </div>
        )
      })}
    </div>
  )
}

// ---------- Gancho y final ----------
const Hook = () => {
  const frame = useCurrentFrame()
  if (frame > 57) return null
  const shake = frame >= 16 && frame < 24 ? Math.sin(frame * 9) * 14 : 0
  const out = interpolate(frame, [47, 57], [1, 0], clamp)
  const word = (t: string, f0: number, size: number, color: string, glow?: string) => {
    const p = pop(frame, f0, 10)
    return (
      <div style={{ fontFamily: 'Anton', fontSize: size, lineHeight: 1, color, textTransform: 'uppercase', opacity: Math.min(1, p * 2), transform: `scale(${2.2 - 1.2 * p})`, textShadow: glow ? `0 0 30px ${glow}, 0 0 80px ${glow}` : '0 8px 0 #000' }}>
        {t}
      </div>
    )
  }
  return (
    <AbsoluteFill style={{ justifyContent: 'center', alignItems: 'center', transform: `translateX(${shake}px) scale(${1 + (1 - out) * 0.6})`, opacity: out, filter: out < 1 ? `blur(${(1 - out) * 16}px)` : undefined }}>
      {word('¿Sigues', 0, 150, '#fff')}
      {word('apostando', 7, 150, '#fff')}
      {word('a ojo?', 16, 230, ORANGE, ORANGE)}
    </AbsoluteFill>
  )
}

const Cta = () => {
  const frame = useCurrentFrame()
  const C0 = M(556)
  if (frame < C0) return null
  const f = frame - C0
  const size = 250
  const ring = (d: number) => {
    const t = ((f + d) % 40) / 40
    return { transform: `scale(${1 + t * 1.4})`, opacity: 0.6 * (1 - t) }
  }
  const p = pop(frame, C0 + 2, 10)
  const line = (t: ReactNode, f0: number, style: CSSProperties) => {
    const q = pop(frame, f0, 11)
    return <div style={{ opacity: Math.min(1, q * 1.5), transform: `scale(${1.5 - 0.5 * q})`, ...style }}>{t}</div>
  }
  return (
    <AbsoluteFill style={{ justifyContent: 'center', alignItems: 'center', textAlign: 'center', paddingBottom: 140 }}>
      <div style={{ position: 'relative', width: size, height: size, transform: `scale(${p})`, marginBottom: 70 }}>
        {[0, 20].map((d) => (
          <div key={d} style={{ position: 'absolute', inset: 0, borderRadius: '50%', background: TG_BLUE, ...ring(d) }} />
        ))}
        <div style={{ position: 'absolute', inset: 0, borderRadius: '50%', background: TG_BLUE, boxShadow: `0 0 80px ${TG_BLUE}`, display: 'grid', placeItems: 'center' }}>
          <TgIcon size={140} />
        </div>
      </div>
      {line('Picks gratis', C0 + 8, { fontFamily: 'Anton', fontSize: 150, color: '#fff', textTransform: 'uppercase', lineHeight: 1.05, textShadow: '0 8px 0 #000' })}
      {line(
        <span style={{ background: TG_BLUE, padding: '0 30px 6px', borderRadius: 16 }}>en Telegram</span>,
        C0 + 13,
        { fontFamily: 'Anton', fontSize: 130, color: '#fff', textTransform: 'uppercase', lineHeight: 1.15 },
      )}
      {line(
        <>
          Busca <span style={{ color: '#7fd3ff' }}>Gipsy365</span> · enlace en el perfil
        </>,
        C0 + 22,
        { fontFamily: 'Rajdhani', fontWeight: 700, fontSize: 58, color: '#e1e6f0', marginTop: 50 },
      )}
      {line('gipsy365.pages.dev', C0 + 28, { fontFamily: 'Orbitron', fontWeight: 800, fontSize: 46, color: '#ffe2c4', textShadow: `0 0 18px ${ORANGE}`, marginTop: 18 })}
    </AbsoluteFill>
  )
}

// ---------- Fondo, aviso legal y sonido ----------
const Background = () => {
  const frame = useCurrentFrame()
  const a = frame / 40
  return (
    <AbsoluteFill style={{ background: '#05060a' }}>
      <AbsoluteFill style={{ background: `radial-gradient(circle at ${50 + 30 * Math.sin(a)}% ${30 + 15 * Math.cos(a * 0.7)}%, rgba(255,138,42,.32), transparent 45%)` }} />
      <AbsoluteFill style={{ background: `radial-gradient(circle at ${50 - 30 * Math.sin(a * 0.8)}% ${75 + 12 * Math.sin(a)}%, rgba(57,255,138,.2), transparent 45%)` }} />
      <AbsoluteFill
        style={{
          backgroundImage: 'linear-gradient(rgba(120,130,170,.12) 2px, transparent 2px), linear-gradient(90deg, rgba(120,130,170,.12) 2px, transparent 2px)',
          backgroundSize: '90px 90px',
          backgroundPosition: `0 ${frame * 2}px`,
          maskImage: 'radial-gradient(circle at 50% 50%, black 10%, transparent 70%)',
        }}
      />
    </AbsoluteFill>
  )
}

// Aviso obligatorio (DGOJ): mensaje de riesgo, mayores de 18 y juegoseguro.es, siempre visible.
const Disclaimer = () => {
  const frame = useCurrentFrame()
  const big = frame >= M(556)
  return (
    <div
      style={{
        position: 'absolute',
        left: 0,
        right: 0,
        bottom: 0,
        padding: big ? '20px 40px' : '14px 30px',
        background: 'linear-gradient(transparent, rgba(0,0,0,.78) 25%, rgba(0,0,0,.78) 75%, transparent)',
        textAlign: 'center',
        fontFamily: 'Rajdhani',
        fontWeight: 700,
        fontSize: big ? 34 : 30,
        color: big ? '#e1e6f0' : '#aab2c8',
      }}
    >
      +18 · La ludopatía es un riesgo del juego · juegoseguro.es
      {big && <div style={{ fontSize: 28, color: '#8088a0', marginTop: 4 }}>No es una recomendación de apuesta · Resultados pasados no garantizan los futuros</div>}
    </div>
  )
}

const SFX: [number, string, number][] = [
  [0, 'impact', 0.7],
  [7, 'impact', 0.6],
  [16, 'impact', 1],
  [46, 'whoosh', 0.8],
  [M(54), 'pop', 0.5],
  [M(92), 'whoosh', 0.4],
  [M(97), 'pop', 0.5],
  [M(126), 'tap', 0.9],
  [M(130), 'whoosh', 0.5],
  [M(153), 'pop', 0.5],
  [M(203), 'pop', 0.5],
  [M(250), 'whoosh', 0.35],
  [M(251), 'pop', 0.5],
  [M(293), 'pop', 0.5],
  [M(310), 'whoosh', 0.9],
  [M(323), 'pop', 0.5],
  [M(355), 'pop', 0.5],
  [M(399), 'pop', 0.5],
  [M(420), 'whoosh', 0.9],
  [M(433), 'ding', 0.8],
  [M(440), 'pop', 0.4],
  [M(486), 'ding', 0.7],
  [M(516), 'ding', 0.6],
  [M(546), 'whoosh', 0.9],
  [M(564), 'impact', 0.8],
  [M(569), 'pop', 0.5],
]

// Voz en off (Kokoro, voz em_alex): [segundo, frase] → public/voz/l<n>.wav
const VOICE: [number, number][] = [[0.15, 0], [2.2, 1], [6.7, 2], [9.3, 3], [12.0, 4], [15.0, 5], [17.9, 6], [20.4, 7], [23.8, 8], [26.9, 9], [30.0, 10], [34.8, 11], [38.9, 12]]

export const Promo = ({ music = true, voice = true }: { music?: boolean; voice?: boolean }) => (
  <AbsoluteFill style={{ overflow: 'hidden' }}>
    <style>{fonts}</style>
    <Background />
    <Hook />
    <Stage />
    {/* franja oscura a la altura de los rótulos (25 % desde abajo) para que se lean sobre el móvil */}
    <div style={{ position: 'absolute', top: 1180, left: 0, right: 0, height: 520, background: 'linear-gradient(transparent, rgba(5,6,10,.7) 30%, rgba(5,6,10,.7) 70%, transparent)' }} />
    {CAPS.map((c) => (
      <Caption key={c.from} {...c} />
    ))}
    <Cta />
    <Disclaimer />
    {SFX.map(([f, name, v]) => (
      <Sequence key={`${f}${name}`} from={f} durationInFrames={30} layout="none">
        <Html5Audio src={staticFile(`sfx/${name}.wav`)} volume={v * (voice ? 0.3 : 1)} />
      </Sequence>
    ))}
    {voice && VOICE.map(([sec, n]) => (
      <Sequence key={`v${n}`} from={Math.round(sec * FPS)} durationInFrames={150} layout="none">
        <Html5Audio src={staticFile(`voz/l${n}.wav`)} volume={1} />
      </Sequence>
    ))}
    {music && <Html5Audio src={staticFile('music.mp3')} volume={(f) => interpolate(f, [0, 10, DURATION - 30, DURATION], [0, 0.22, 0.22, 0], clamp)} />}
  </AbsoluteFill>
)
