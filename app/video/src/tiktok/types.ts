// Vídeo diario de la predicción: guiones/<slug>.json (Guion) → tiktok.py añade voz y tiempos → actual.json (Partido).
export type Mood = 'scream' | 'angry' | 'hopeful' | 'shocked' | 'calm' | 'worried' | 'wink' | 'boil'
export type Viz =
  | { kind: 'shout'; lines: string[]; gap?: number; fx?: 'confetti' } // texto gigante; gap: fotogramas entre líneas
  | { kind: 'pick'; name: string; info: string; claim?: string } // de quién hablamos y qué decimos que hará
  | { kind: 'clock'; from: number; to: number } // segundos que quedan
  | { kind: 'shot' } // un triple que entra
  | { kind: 'meter'; from: number; value: number; limit: number; goal?: boolean; clock: string; score: string; parts: string } // goal: el límite es una meta, no un tope
  | { kind: 'score'; rows: [string, number][]; note: string }
  | { kind: 'games'; title: string; values: number[]; limit?: number; goal?: boolean; note: string } // una barra por partido y el tope
// style: cómo lo dice la voz desde esa escena en adelante
export type Beat = { text: string; style?: string; bg: 'red' | 'green' | 'navy' | 'blue'; mood: Mood; viz: Viz }
export type Guion = { slug: string; caption: string; say?: Record<string, string>; beats: Beat[] }
export type Cue = { from: number; to: number; words: { from: number; text: string }[] }
// amp: volumen de la voz en cada fotograma, del 0 al 9
export type Partido = Omit<Guion, 'beats'> & { total: number; amp: string; beats: (Beat & { from: number })[]; cues: Cue[] }
