// El balón con cara: el narrador de los vídeos. El gesto cambia con lo que cuenta y la boca se mueve con la voz.
import React from 'react'
import type { Look, Mood } from './types'

void React
const INK = '#141b34'
// cejas (inclinación y altura), tamaño de la pupila, mirada y boca cerrada de cada gesto
const FACE: Record<Mood, { brow: number; browY: number; pupil: number; look: [number, number]; mouth: string }> = {
  scream: { brow: 30, browY: 64, pupil: 8, look: [0, 4], mouth: 'M64 138H136' },
  angry: { brow: 24, browY: 66, pupil: 11, look: [0, 4], mouth: 'M70 148Q100 122 130 148' },
  hopeful: { brow: -8, browY: 46, pupil: 15, look: [4, -5], mouth: 'M64 130Q100 164 136 130' },
  shocked: { brow: -6, browY: 38, pupil: 7, look: [0, 0], mouth: 'M86 144Q100 130 114 144' },
  calm: { brow: 0, browY: 56, pupil: 0, look: [0, 0], mouth: 'M76 138Q100 152 124 138' },
  worried: { brow: -16, browY: 50, pupil: 11, look: [-7, 2], mouth: 'M68 142Q79 130 90 142T112 142T134 142' },
  wink: { brow: 10, browY: 52, pupil: 13, look: [3, 0], mouth: 'M70 132Q108 162 136 124' },
  boil: { brow: 12, browY: 60, pupil: 6, look: [0, 0], mouth: 'M72 142H128' },
}

// talk: cuánto abre la boca (0-1); heat: lo rojo que está (0-1)
export const Ball = ({ mood, size, t, talk, heat = 0, wear }: { mood: Mood; size: number; t: number; talk: number; heat?: number; wear?: Look['wear'] }) => {
  const f = FACE[mood]
  const rage = mood === 'scream' || mood === 'angry'
  const red = rage ? 1 : heat
  const big = mood === 'scream' ? 1.5 : mood === 'shocked' ? 1.15 : 1
  const shake = mood === 'scream' ? 5 : heat * 5
  const blink = t % 60 > 56
  return (
    <svg width={size} height={size} viewBox="0 0 200 200" style={{ overflow: 'visible', transform: `translate(${Math.sin(t * 2.3) * shake}px, ${Math.cos(t * 2.9) * shake}px) rotate(${Math.sin(t / 12) * 3}deg) scale(${1 + talk * 0.07}, ${1 + talk * 0.03})` }}>
      <circle cx={100} cy={100} r={92} fill={`rgb(${245 - 8 * red}, ${148 - 72 * red}, ${42 - 4 * red})`} stroke={INK} strokeWidth={8} />
      <path d="M100 8V192M8 100H192M34 36C76 72 76 128 34 164M166 36C124 72 124 128 166 164" fill="none" stroke={INK} strokeWidth={5} opacity={0.28} />
      {[66, 134].map((x, i) => {
        const shut = mood === 'calm' || (blink && !rage) || (mood === 'wink' && i === 1) || (mood === 'boil' && (heat < 0.35 || (i === 0 && t % 8 < 4)))
        return (
          <g key={x} stroke={INK} strokeLinecap="round">
            {shut ? (
              <path d={`M${x - 20} 94Q${x} ${mood === 'wink' ? 78 : 108} ${x + 20} 94`} fill="none" strokeWidth={8} />
            ) : (
              <>
                <circle cx={x} cy={92} r={25} fill="#fff" strokeWidth={6} />
                <circle cx={x + f.look[0] + Math.sin(t / 6) * 3} cy={92 + f.look[1]} r={f.pupil} fill={INK} stroke="none" />
              </>
            )}
            <path d={`M${x - 24} ${f.browY - talk * 6}H${x + 24}`} strokeWidth={12} transform={`rotate(${i ? -f.brow : f.brow} ${x} ${f.browY})`} />
          </g>
        )
      })}
      {talk > 0.2 ? (
        <>
          <ellipse cx={100} cy={144} rx={(20 + 10 * talk) * big} ry={(5 + 17 * talk) * big} fill={INK} />
          <ellipse cx={100} cy={144 + 10 * talk * big} rx={(11 + 6 * talk) * big} ry={6 * talk * big} fill="#e5566b" />
        </>
      ) : (
        <path d={f.mouth} fill="none" stroke={INK} strokeWidth={8} strokeLinecap="round" />
      )}
      <g stroke={INK} strokeWidth={6} strokeLinejoin="round">
        {wear === 'tie' && <path d="M84 178L100 190L116 178L110 200L122 246L100 262L78 246L90 200Z" fill="#e5263e" />}
        {wear === 'bow' && <path d="M100 192L58 172V218L100 198L142 218V172Z" fill="#ffd23f" />}
        {wear === 'band' && <path d="M14 66Q100 34 186 66L178 40Q100 6 22 40Z" fill="#fff" />}
        {wear === 'hat' && <path d="M-6 44Q100 8 206 44Q196 24 160 20Q156 -42 100 -40T40 20Q4 24 -6 44Z" fill="#8a6238" />}
        {wear === 'santa' && (
          <>
            <path d="M18 40Q36 -48 112 -50Q188 -46 200 30L176 40Z" fill="#b3122b" />
            <circle cx={198} cy={34} r={19} fill="#fff" />
            <path d="M22 26Q100 2 178 26Q194 34 186 48Q178 60 164 54Q100 34 36 54Q22 60 14 48Q8 34 22 26Z" fill="#fff" />
          </>
        )}
      </g>
      {mood === 'worried' && <path d="M166 34q-12 22 0 28q12-6 0-28Z" fill="#7cc7ff" stroke={INK} strokeWidth={4} transform={`translate(0 ${(t * 1.6) % 30})`} />}
      {(rage || heat > 0.5) &&
        [0, 1, 2, 3].map((i) => {
          const p = ((t * 1.6 + i * 7) % 27) / 27 // humo
          return <circle key={i} cx={[14, 66, 134, 186][i] + (i - 1.5) * p * 34} cy={16 - p * 80} r={9 + p * 16} fill="#fff" opacity={0.8 * (1 - p)} />
        })}
    </svg>
  )
}
