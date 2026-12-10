import { act, fireEvent, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { renderWithTheme } from '../../../test/renderWithTheme'
import { ChatArea } from './ChatArea'

class FakeRecognition {
  static last = null
  constructor() {
    FakeRecognition.last = this
    this.start = vi.fn()
    this.stop = vi.fn(() => this.onend())
    this.abort = vi.fn()
  }
  say(...parts) {
    this.onresult({ results: parts.map((text) => [{ transcript: text }]) })
  }
}

const renderChat = (props = {}) =>
  renderWithTheme(
    <ChatArea
      messages={[]}
      isLoading={false}
      promptText=""
      setPromptText={vi.fn()}
      onSend={vi.fn()}
      {...props}
    />,
  )

describe('ChatArea voice input', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('hides the microphone where speech recognition is not supported', () => {
    renderChat()

    expect(screen.queryByLabelText('Nói câu hỏi')).toBeNull()
  })

  it('puts the spoken words after what was already typed', () => {
    vi.stubGlobal('webkitSpeechRecognition', FakeRecognition)
    const setPromptText = vi.fn()
    renderChat({ promptText: 'Cho em hỏi', setPromptText })

    fireEvent.click(screen.getByLabelText('Nói câu hỏi'))
    act(() => FakeRecognition.last.say('con mèo ', 'tên gì'))

    expect(FakeRecognition.last.lang).toBe('vi-VN')
    expect(setPromptText).toHaveBeenLastCalledWith('Cho em hỏi con mèo tên gì')
  })

  it('does not put the question back after it was sent while listening', () => {
    vi.stubGlobal('webkitSpeechRecognition', FakeRecognition)
    const setPromptText = vi.fn()
    const onSend = vi.fn()
    renderChat({ promptText: 'con mèo', setPromptText, onSend })

    fireEvent.click(screen.getByLabelText('Nói câu hỏi'))
    const recognition = FakeRecognition.last
    fireEvent.submit(screen.getByPlaceholderText(/đang nghe/).closest('form'))
    setPromptText.mockClear()
    act(() => recognition.say('con mèo'))

    expect(onSend).toHaveBeenCalled()
    expect(recognition.abort).toHaveBeenCalled()
    expect(setPromptText).not.toHaveBeenCalled()
  })

  it('explains a refused microphone', () => {
    vi.stubGlobal('webkitSpeechRecognition', FakeRecognition)
    renderChat()

    fireEvent.click(screen.getByLabelText('Nói câu hỏi'))
    act(() => {
      FakeRecognition.last.onerror({ error: 'not-allowed' })
      FakeRecognition.last.onend()
    })

    expect(screen.getByText(/cho phép dùng micro/)).toBeTruthy()
  })
})
