import { afterEach, describe, expect, it, vi } from 'vitest'
import { speak, toSpeakableText } from './speech'

describe('toSpeakableText', () => {
  it('reads formulas as words and drops markdown symbols', () => {
    expect(toSpeakableText('**Đáp án:** $3 \\times 4 = 12$')).toBe('Đáp án: 3 nhân 4 = 12')
    expect(toSpeakableText('$\\frac{1}{2}$ quả táo')).toBe('1 phần 2 quả táo')
  })

  it('never reads out a link or an image', () => {
    expect(toSpeakableText('Xem [bài này](https://x.example) ![a](https://y.example/p.png)')).toBe(
      'Xem bài này',
    )
  })
})

describe('speak', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('reads in Vietnamese and stops the previous reading first', () => {
    const synth = { cancel: vi.fn(), speak: vi.fn(), getVoices: () => [{ lang: 'vi-VN', name: 'vi' }] }
    vi.stubGlobal('speechSynthesis', synth)
    vi.stubGlobal('SpeechSynthesisUtterance', function (text) {
      this.text = text
    })

    expect(speak('Xin chào')).toBe(true)

    expect(synth.cancel).toHaveBeenCalledBefore(synth.speak)
    const utterance = synth.speak.mock.calls[0][0]
    expect(utterance.lang).toBe('vi-VN')
    expect(utterance.voice.name).toBe('vi')
  })

  it('does nothing where the browser cannot speak', () => {
    expect(speak('Xin chào')).toBe(false)
  })
})
