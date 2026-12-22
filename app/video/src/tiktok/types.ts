// Vídeo diario de la predicción: guiones/<slug>.json (Guion) → tiktok.py añade voz y tiempos → actual.json (Partido).
export type Mood = 'scream' | 'angry' | 'hopeful' | 'shocked' | 'calm' | 'worried' | 'wink' | 'boil'
export type Viz =
  | { kind: 'shout'; lines: string[]; gap?: number; fx?: 'confetti' } // texto gigante; gap: fotogramas entre líneas
  | { kind: 'pick'; name: string; info: string; claim?: string } // de quién hablamos y qué decimos que hará
  | { kind: 'clock'; from: number; to: number; label?: string } // segundos que quedan
  | { kind: 'shot'; label?: string } // un tiro que entra
  | { kind: 'meter'; from: number; value: number; limit: number; goal?: boolean; clock: string; score: string; parts: string } // goal: el límite es una meta, no un tope
  | { kind: 'score'; rows: [string, number][]; note: string }
  | { kind: 'games'; title: string; values: number[]; limit?: number; goal?: boolean; hot?: boolean; note: string } // una barra por partido y el tope; hot: la última destaca
  // a pantalla completa (Escenas.tsx)
  | { kind: 'dolls'; who: Who[]; title?: string; still?: boolean } // still: ya estaban en el plano anterior
  | { kind: 'upset'; big: Side; small: Side; fall?: boolean } // favorito y tapado; fall: el favorito se cae y sale el marcador
  | { kind: 'count'; from: number; to: number; label: string; fx?: 'confetti' }
  | { kind: 'rain'; n: number; label: string; total?: number } // n balones entrando; total: hasta dónde cuenta, si son demasiados para pintarlos
  | { kind: 'clue'; n: number; total: number; lines: string[] }
  | { kind: 'board'; cards: { day: string; rows: [string, number | null][] }[]; link?: boolean; fresh?: number } // fresh: la ficha ya estaba; las cifras nuevas son desde esa fila
  | { kind: 'split'; who: Who; left: { title: string; value?: string }; right: { title: string; value?: string }; on: ('left' | 'right')[]; note?: string }
  | { kind: 'web'; url: string; rows: string[] }
  | { kind: 'last'; who?: Who; block?: Who; rim?: boolean; end?: 'in' | 'out'; clock?: [number, number]; label?: string } // el tiro decisivo. Sin `end`, el balón en el aire a cámara lenta lo que dure la escena (block: quien salta a taparlo; rim: rebotado en el aro, y `who` salta a por él); con `end`, cómo acaba
  | { kind: 'tries'; rows: { title: string; shots: boolean[] }[]; still?: number } // un balón por tiro, dentro o fallado; still: las filas que ya estaban
  | { kind: 'gift'; title?: string; label: string } // un regalo sin abrir que se mueve: lo que aún no se sabe
export type Side = { team: string; pts: number; rec: string }
// team: abreviatura (colores en Doll.tsx); skin: tono de piel, para quien no está en LOOK; out: tachado, no juega; hidden: en sombra, con un interrogante; nick: lo que pone en su cartel, si no es el apellido
export type Who = { name: string; team: string; num: number | string; pose?: 'stand' | 'cheer' | 'shoot' | 'shrug' | 'sad' | 'reach'; value?: number | string; label?: string; out?: boolean; hidden?: boolean; skin?: string; nick?: string }
export type Set = 'rays' | 'court' | 'news' | 'dark' | 'quiz' | 'snow'
// la banda sonora: una pista por emoción en public/music/<banda>/; 'nada' es silencio
export type Music = 'curiosa' | 'ritmo' | 'misterio' | 'tension' | 'epica' | 'triste' | 'esperanza' | 'fiesta' | 'nada'
// style: cómo lo dice la voz desde esa escena en adelante; music: qué suena desde esa escena; hold: segundos de silencio detrás, para la tensión
// sfx: sonidos de public/sfx que arrancan con la escena, además de los que ya lleva cada dibujo (Sonido.tsx)
export type Beat = { text: string; style?: string; music?: Music; sfx?: string[]; hold?: number; bg: 'red' | 'green' | 'navy' | 'blue' | 'purple' | 'orange'; mood: Mood; viz: Viz }
// lo que distingue un tipo de vídeo de otro: rótulo, decorado, forma de cortar, lo que lleva puesto el balón y el estilo de la música (carpeta de public/music)
export type Look = { title?: string; set?: Set; cut?: 'push' | 'iris' | 'slice' | 'zoom'; wear?: 'tie' | 'band' | 'hat' | 'bow' | 'santa'; ticker?: string; band?: string }
export type Guion = Look & { slug: string; caption: string; say?: Record<string, string>; beats: Beat[] }
export type Cue = { from: number; to: number; words: { from: number; text: string }[] }
// amp: volumen de la voz en cada fotograma, del 0 al 9
export type Partido = Omit<Guion, 'beats'> & { total: number; amp: string; beats: (Beat & { from: number })[]; cues: Cue[] }
