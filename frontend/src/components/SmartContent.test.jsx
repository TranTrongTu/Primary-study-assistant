import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SmartContent } from './SmartContent'

describe('SmartContent', () => {
  it.each([false, true])('never renders an image from the text (inline=%s)', (inline) => {
    const { container } = render(
      <SmartContent inline={inline}>{'Xin chào ![x](https://example.com/p?d=1)'}</SmartContent>,
    )

    expect(container.querySelector('img')).toBeNull()
    expect(container.textContent).toContain('Xin chào')
  })
})
