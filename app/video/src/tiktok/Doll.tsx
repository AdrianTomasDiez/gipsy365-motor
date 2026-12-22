// Muñecos de jugadores: cabezones, planos y con trazo gordo, como el balón. Se reconocen por la camiseta, el pelo y el nombre;
// no imitan la cara de nadie.
import React from 'react'
import type { Who } from './types'

void React
const INK = '#141b34'
// camiseta y ribete de cada equipo
const TEAM: Record<string, [string, string]> = {
  ATL: ['#e03a3e', '#fff'], BOS: ['#007a33', '#fff'], BKN: ['#22242a', '#fff'], CHA: ['#00788c', '#fff'], CHI: ['#ce1141', '#fff'],
  CLE: ['#860038', '#fdbb30'], DAL: ['#0053bc', '#fff'], DEN: ['#0e2240', '#fec524'], DET: ['#1d42ba', '#fff'], GSW: ['#1d428a', '#ffc72c'],
  HOU: ['#ce1141', '#fff'], IND: ['#002d62', '#fdbb30'], LAC: ['#c8102e', '#fff'], LAL: ['#fdb927', '#552583'], MEM: ['#5d76a9', '#fff'],
  MIA: ['#98002e', '#f9a01b'], MIL: ['#00471b', '#eee1c6'], MIN: ['#236192', '#fff'], NOP: ['#0c2340', '#f2c14e'], NYK: ['#006bb6', '#f58426'],
  OKC: ['#007ac1', '#fff'], ORL: ['#0077c0', '#fff'], PHI: ['#006bb6', '#fff'], PHX: ['#4b2c86', '#f58a1f'], POR: ['#e03a3e', '#fff'],
  SAC: ['#5a2d81', '#fff'], SAS: ['#c4ced4', '#141b34'], TOR: ['#ce1141', '#fff'], UTA: ['#3a2161', '#fff'], WAS: ['#e31837', '#fff'],
}
type Style = { skin: string; hair: 'short' | 'curly' | 'braids' | 'bald'; color?: string; beard?: boolean }
const LIGHT = '#f3c9a0'
const TAN = '#c98f62'
const BROWN = '#8d5a3b'
const DARK = '#6b4129'
const LOOK: Record<string, Style> = {
  'Luka Doncic': { skin: LIGHT, hair: 'short', color: '#6b4a2b', beard: true },
  'Austin Reaves': { skin: LIGHT, hair: 'curly', color: '#a87843', beard: true },
  'Nikola Jokic': { skin: LIGHT, hair: 'short', color: '#8a6238', beard: true },
  'Domantas Sabonis': { skin: LIGHT, hair: 'short', color: '#8a6238', beard: true },
  'Josh Giddey': { skin: LIGHT, hair: 'curly', color: '#7a5230' },
  'Franz Wagner': { skin: LIGHT, hair: 'curly', color: '#b98d4f' },
  'Brandin Podziemski': { skin: LIGHT, hair: 'short', color: '#8a6238', beard: true },
  'Jamal Murray': { skin: TAN, hair: 'curly', beard: true },
  'LeBron James': { skin: DARK, hair: 'bald', beard: true },
  'Stephen Curry': { skin: TAN, hair: 'short', beard: true },
  'Victor Wembanyama': { skin: BROWN, hair: 'curly' },
  'Jalen Suggs': { skin: BROWN, hair: 'braids', beard: true },
  'Paolo Banchero': { skin: TAN, hair: 'curly', beard: true },
  'Caleb Martin': { skin: TAN, hair: 'braids', beard: true },
  'Jalen Brunson': { skin: TAN, hair: 'short', beard: true },
  'Giannis Antetokounmpo': { skin: BROWN, hair: 'short', beard: true },
  'Bronny James': { skin: DARK, hair: 'curly' },
  'Jayson Tatum': { skin: TAN, hair: 'short', beard: true },
  'OG Anunoby': { skin: DARK, hair: 'short', beard: true },
  'Erik Spoelstra': { skin: TAN, hair: 'short' },
  'Norman Powell': { skin: DARK, hair: 'bald', beard: true },
}
// codo y mano de cada brazo
const ARMS = {
  stand: [[58, 196, 54, 244], [182, 196, 186, 244]],
  cheer: [[46, 140, 34, 74], [194, 140, 206, 74]],
  shoot: [[70, 110, 96, 28], [186, 120, 160, 24]],
  shrug: [[44, 190, 18, 160], [196, 190, 222, 160]],
  sad: [[66, 206, 74, 256], [174, 206, 166, 256]],
  reach: [[46, 96, 72, -14], [194, 96, 168, -14]], // estirado hacia el balón
} as const

export const Doll = ({ who, width, t, sweat = false }: { who: Who; width: number; t: number; sweat?: boolean }) => {
  const look = LOOK[who.name] ?? { skin: who.skin ?? BROWN, hair: 'short' as const, beard: true }
  const hair = look.color ?? '#231a17'
  const [shirt, trim] = TEAM[who.team] ?? ['#2f62c9', '#fff']
  const pose = who.pose ?? 'stand'
  const jump = pose === 'cheer' || pose === 'shoot' ? Math.abs(Math.sin(t / 5)) * 16 : 0
  const sway = pose === 'sad' ? 0 : Math.sin(t / 10) * 1.6
  const blink = t % 70 > 66
  return (
    <svg width={width} height={width * 1.6} viewBox="0 0 240 384" style={{ overflow: 'visible', filter: who.hidden ? 'brightness(0)' : undefined }}>
      <ellipse cx={120} cy={372} rx={74 - jump} ry={9} fill={INK} opacity={0.25} />
      <g transform={`translate(0 ${-jump}) rotate(${sway} 120 360)`} stroke={INK} strokeWidth={7} strokeLinecap="round" strokeLinejoin="round">
        {[96, 144].map((x) => (
          <g key={x}>
            <path d={`M${x} 296V346`} strokeWidth={32} />
            <path d={`M${x} 296V346`} stroke={look.skin} strokeWidth={19} />
            <path d={`M${x - 17} 350H${x + 19}Q${x + 26} 370 ${x + 10} 370H${x - 17}Z`} fill="#fff" />
          </g>
        ))}
        <path d="M76 250H164L170 308H124L120 290L116 308H70Z" fill={shirt} />
        <path d="M82 148Q120 162 158 148L166 256Q120 268 74 256Z" fill={shirt} />
        <path d="M96 146Q120 182 144 146" fill={look.skin} stroke={trim} strokeWidth={7} />
        <text x={120} y={236} textAnchor="middle" fontFamily="Anton" fontSize={56} fill={trim} stroke="none">
          {who.num}
        </text>
        {ARMS[pose].map(([ex, ey, hx, hy], i) => {
          const d = `M${i ? 160 : 80} 162L${ex} ${ey}L${hx} ${hy + (pose === 'cheer' ? Math.sin(t / 3 + i) * 8 : 0)}`
          return (
            <g key={i} fill="none">
              <path d={d} strokeWidth={32} />
              <path d={d} stroke={look.skin} strokeWidth={19} />
            </g>
          )
        })}
        <g transform={pose === 'sad' ? 'rotate(9 120 140) translate(0 8)' : undefined}>
          {look.hair === 'curly' && [[66, 52], [80, 28], [104, 14], [132, 13], [158, 27], [174, 51]].map(([x, y]) => <circle key={x} cx={x} cy={y} r={20} fill={hair} />)}
          <circle cx={62} cy={92} r={11} fill={look.skin} />
          <circle cx={178} cy={92} r={11} fill={look.skin} />
          <path d="M62 82Q62 24 120 24T178 82Q180 146 120 148Q60 146 62 82Z" fill={look.skin} />
          {look.beard && <path d="M63 92Q70 104 84 106Q120 94 156 106Q170 104 177 92Q178 148 120 150Q62 148 63 92Z" fill={hair} strokeWidth={5} />}
          {look.hair !== 'bald' && <path d="M60 78Q56 18 120 18T180 78Q166 50 120 48T60 78Z" fill={hair} />}
          {look.hair === 'braids' && [74, 97, 120, 143, 166].map((x) => <path key={x} d={`M${x} ${Math.abs(x - 120) > 30 ? 34 : 22}V46`} stroke="#fff" strokeWidth={3} opacity={0.4} />)}
          {[96, 144].map((x) => (blink ? <path key={x} d={`M${x - 8} 84H${x + 8}`} strokeWidth={6} /> : <circle key={x} cx={x} cy={84} r={6} fill={INK} stroke="none" />))}
          <path d={pose === 'sad' ? 'M86 70L104 64M154 70L136 64' : 'M84 66L104 66M156 66L136 66'} strokeWidth={6} />
          <path d={sweat ? 'M106 122H134' : pose === 'sad' ? 'M104 128Q120 114 136 128' : 'M100 116Q120 136 140 116'} fill={sweat || pose === 'sad' ? 'none' : '#fff'} strokeWidth={5} />
          {sweat && <path d="M0 0q-15 26 0 34q15 -8 0 -34Z" fill="#7cc7ff" strokeWidth={5} transform={`translate(166 ${34 + ((t * 1.5) % 80)})`} />}
        </g>
        {pose === 'shoot' && <circle cx={128} cy={-6} r={30} fill="#f5942a" />}
      </g>
    </svg>
  )
}

// La camiseta sola: representa al equipo sin usar su escudo.
export const Shirt = ({ team, width }: { team: string; width: number }) => {
  const [shirt, trim] = TEAM[team] ?? ['#2f62c9', '#fff']
  return (
    <svg width={width} height={width} viewBox="0 0 200 200" style={{ overflow: 'visible' }}>
      <path d="M52 14Q70 22 72 14Q100 62 128 14Q130 22 148 14Q146 62 172 78L168 188Q100 200 32 188L28 78Q54 62 52 14Z" fill={shirt} stroke={INK} strokeWidth={9} strokeLinejoin="round" />
      <path d="M74 20Q100 66 126 20" fill="none" stroke={trim} strokeWidth={8} />
      <text x={100} y={146} textAnchor="middle" fontFamily="Anton" fontSize={62} fill={trim}>
        {team}
      </text>
    </svg>
  )
}
