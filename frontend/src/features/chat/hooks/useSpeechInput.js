import { useCallback, useEffect, useRef, useState } from 'react'

// Speech-to-text with the browser's Web Speech API (Chrome, Edge, Safari). In Chrome the
// audio is sent to Google's speech service; Firefox has no support, so the button hides.
const getRecognition = () =>
  typeof window === 'undefined'
    ? null
    : window.SpeechRecognition || window.webkitSpeechRecognition || null

const MESSAGES = {
  'not-allowed': 'Bé cần cho phép dùng micro trong trình duyệt nhé!',
  'service-not-allowed': 'Bé cần cho phép dùng micro trong trình duyệt nhé!',
  'no-speech': 'Cú Mèo chưa nghe thấy gì, bé nói lại nhé!',
  'audio-capture': 'Không tìm thấy micro. Bé kiểm tra lại nhé!',
  network: 'Cần có mạng để nghe giọng nói.',
}

export const useSpeechInput = (onText) => {
  const Recognition = getRecognition()
  const [listening, setListening] = useState(false)
  const [error, setError] = useState(null)
  const recognitionRef = useRef(null)
  const onTextRef = useRef(onText)

  useEffect(() => {
    onTextRef.current = onText
  })

  useEffect(() => () => recognitionRef.current?.abort(), [])

  const start = useCallback(() => {
    if (!Recognition || recognitionRef.current) return
    const recognition = new Recognition()
    recognition.lang = 'vi-VN'
    recognition.interimResults = true // the words appear while the child speaks
    recognition.continuous = false
    recognition.maxAlternatives = 1

    recognition.onresult = (event) => {
      // A result that arrives after cancel() (the question was already sent) is dropped
      if (recognitionRef.current !== recognition) return
      const text = Array.from(event.results)
        .map((result) => result[0].transcript)
        .join('')
      onTextRef.current(text)
    }
    recognition.onerror = (event) => {
      if (event.error === 'aborted') return
      setError({
        message: MESSAGES[event.error] ?? 'Không nghe được giọng nói. Bé thử lại nhé!',
        type: 'warning',
      })
    }
    recognition.onend = () => {
      if (recognitionRef.current === recognition) recognitionRef.current = null
      setListening(false)
    }

    setError(null)
    recognitionRef.current = recognition
    setListening(true)
    recognition.start()
  }, [Recognition])

  // Stops and still delivers the last words
  const stop = useCallback(() => recognitionRef.current?.stop(), [])
  // Stops and drops anything still on its way
  const cancel = useCallback(() => {
    const recognition = recognitionRef.current
    recognitionRef.current = null
    recognition?.abort()
    setListening(false)
  }, [])
  const clearError = useCallback(() => setError(null), [])

  return { supported: Boolean(Recognition), listening, error, clearError, start, stop, cancel }
}
