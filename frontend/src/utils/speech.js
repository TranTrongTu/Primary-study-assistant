// Reading answers aloud with the browser's own text-to-speech: no server, no quota.
import { useEffect, useState } from 'react'

export const canSpeak = () =>
  typeof window !== 'undefined' &&
  'speechSynthesis' in window &&
  'SpeechSynthesisUtterance' in window

const vietnameseVoice = () =>
  window.speechSynthesis.getVoices().find((v) => v.lang?.toLowerCase().replace('_', '-').startsWith('vi'))

// Without a Vietnamese voice the answer would be read with English sounds. Chrome
// loads its voices after the page, so the list is read again on "voiceschanged".
export const useCanSpeakVietnamese = () => {
  const [available, setAvailable] = useState(() => canSpeak() && Boolean(vietnameseVoice()))

  useEffect(() => {
    if (!canSpeak()) return undefined
    const synth = window.speechSynthesis
    const update = () => setAvailable(Boolean(vietnameseVoice()))
    synth.addEventListener?.('voiceschanged', update)
    return () => synth.removeEventListener?.('voiceschanged', update)
  }, [])

  return available
}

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
    .replace(/(\d)\s*[*×]\s*(?=\d)/g, '$1 nhân ')
    .replace(/\^\{?(\d+)\}?/g, ' mũ $1')
    .replace(/\\div/g, ' chia ')
    .replace(/\\[a-zA-Z]+/g, ' ')
    .replace(/[$*_#>`~|{}\\]/g, ' ')
    .replace(/[ \t]+/g, ' ')
    .replace(/ *\n */g, '\n')
    .trim()
}

// Chrome stops a long utterance after about 15 seconds without an "end" event, so
// the text is read sentence by sentence
export const splitSentences = (text) =>
  text
    .split(/(?<=[.!?])\s+|\n+/) // "3.5" stays whole: a sentence ends before a space
    .map((s) => s.trim())
    .filter(Boolean)

export const speak = (text, { onEnd } = {}) => {
  if (!canSpeak() || !text) return false
  const sentences = splitSentences(text)
  if (sentences.length === 0) return false
  const synth = window.speechSynthesis
  synth.cancel() // one answer at a time
  const voice = vietnameseVoice()

  let finished = false
  const finish = () => {
    if (finished) return
    finished = true
    onEnd?.()
  }

  sentences.forEach((sentence, index) => {
    const utterance = new window.SpeechSynthesisUtterance(sentence)
    utterance.lang = 'vi-VN'
    if (voice) utterance.voice = voice
    utterance.rate = 0.95 // a little slower for young children
    if (index === sentences.length - 1) utterance.onend = finish
    utterance.onerror = finish // cancel() ends the whole answer
    synth.speak(utterance)
  })
  return true
}

export const stopSpeaking = () => {
  if (canSpeak()) window.speechSynthesis.cancel()
}
