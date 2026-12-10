// Reading answers aloud with the browser's own text-to-speech: no server, no quota.

export const canSpeak = () =>
  typeof window !== 'undefined' &&
  'speechSynthesis' in window &&
  'SpeechSynthesisUtterance' in window

// Markdown and LaTeX symbols would be read out one by one ("đô la", "dấu sao")
export const toSpeakableText = (content) => {
  if (!content) return ''
  return content
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/https?:\/\/\S+/g, ' ')
    .replace(/\\text\{([^}]*)\}/g, '$1')
    .replace(/\\frac\{([^}]*)\}\{([^}]*)\}/g, '$1 phần $2')
    .replace(/\\times/g, ' nhân ')
    .replace(/\\div/g, ' chia ')
    .replace(/\\[a-zA-Z]+/g, ' ')
    .replace(/[$*_#>`~|{}\\]/g, ' ')
    .replace(/[ \t]+/g, ' ')
    .replace(/ *\n */g, '\n')
    .trim()
}

export const speak = (text, { onEnd } = {}) => {
  if (!canSpeak() || !text) return false
  const synth = window.speechSynthesis
  synth.cancel() // one answer at a time
  const utterance = new window.SpeechSynthesisUtterance(text)
  utterance.lang = 'vi-VN'
  const voice = synth.getVoices().find((v) => v.lang?.toLowerCase().startsWith('vi'))
  if (voice) utterance.voice = voice
  utterance.rate = 0.95 // a little slower for young children
  utterance.onend = onEnd
  utterance.onerror = onEnd
  synth.speak(utterance)
  return true
}

export const stopSpeaking = () => {
  if (canSpeak()) window.speechSynthesis.cancel()
}
