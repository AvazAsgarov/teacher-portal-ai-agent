import { ChatsCircle, FileXls, Microphone, UserSwitch } from '@phosphor-icons/react'

export const MIC = '.command .mic'
const SUBSTITUTE = 'Gələn çərşənbə axşamı təlimdəyəm, bütün dərslərim üçün əvəzetmə sorğusu hazırla.'
const SCORES = 'Bu balları 7B-nin KSQ-2 qiymətləndirməsinə köçür.'
const QUESTION = '7B-də KSQ-1 üzrə kimlərin balı 60-dan aşağıdır?'

export const EXAMPLES = [
  { icon: Microphone, text: 'Davamiyyəti səslə qeyd edin', press: MIC },
  { icon: UserSwitch, text: SUBSTITUTE },
  { icon: FileXls, text: SCORES, press: '.command input[type=file]' },
  { icon: ChatsCircle, text: QUESTION },
]
/** Offered in place of the microphone when the server cannot listen. */
export const PHRASES = ['Bu gün 7B-də Nihad və Leyla, 7A-da Aysu yoxdur, qalanları buradadır.', SUBSTITUTE, SCORES, QUESTION]
