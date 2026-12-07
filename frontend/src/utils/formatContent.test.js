import { describe, expect, it } from 'vitest'
import { formatAIContent } from './formatContent'

describe('formatAIContent', () => {
  it('wraps only the Vietnamese words of a formula', () => {
    expect(formatAIContent('$5 \\times 2 = 10 quả táo$')).toBe(
      '$5 \\times 2 = 10 \\text{quả táo}$',
    )
  })

  it('leaves formulas without Vietnamese or already using text alone', () => {
    expect(formatAIContent('$a + b$')).toBe('$a + b$')
    expect(formatAIContent('$5 \\text{ quả}$')).toBe('$5 \\text{ quả}$')
  })
})
