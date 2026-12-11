import { render, screen } from '@testing-library/react'
import { createElement, Suspense } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { lazyPage } from './lazyPage'

const show = (page) =>
  render(<Suspense fallback={<p>loading</p>}>{createElement(page)}</Suspense>)

describe('lazyPage', () => {
  const reload = vi.fn()
  const originalLocation = window.location

  beforeEach(() => {
    sessionStorage.clear()
    reload.mockClear()
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...originalLocation, reload },
    })
  })

  afterEach(() => {
    Object.defineProperty(window, 'location', { configurable: true, value: originalLocation })
  })

  it('shows the named export of the loaded file', async () => {
    const Page = lazyPage(async () => ({ Home: () => <p>home page</p> }), 'Home')

    show(Page)

    expect(await screen.findByText('home page')).toBeInTheDocument()
    expect(reload).not.toHaveBeenCalled()
  })

  it('reloads once when the page file is missing after a deploy', async () => {
    const Page = lazyPage(() => Promise.reject(new Error('chunk not found')), 'Home')

    show(Page)

    await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1))
    expect(screen.getByText('loading')).toBeInTheDocument()
  })

  it('does not reload again if the file is still missing after the reload', async () => {
    sessionStorage.setItem('page-chunk-reloaded', '1')
    const failing = vi.fn(() => Promise.reject(new Error('chunk not found')))
    const Page = lazyPage(failing, 'Home')
    vi.spyOn(console, 'error').mockImplementation(() => {})

    expect(() => show(Page)).not.toThrow()
    await vi.waitFor(() => expect(failing).toHaveBeenCalled())
    expect(reload).not.toHaveBeenCalled()
  })
})
