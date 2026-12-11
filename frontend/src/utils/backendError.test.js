import { describe, expect, it } from 'vitest'
import { parseBackendError } from './backendError'

const httpError = (status, data = {}) => ({ response: { status, data } })

describe('parseBackendError', () => {
  it('treats a request with no response as a connection problem', () => {
    const parsed = parseBackendError(new Error('Network Error'))

    expect(parsed.status).toBeUndefined()
    expect(parsed.type).toBe('error')
    expect(parsed.message).toMatch(/Không kết nối được máy chủ/)
  })

  it('marks mistakes the user can fix as warnings', () => {
    expect(parseBackendError(httpError(400)).type).toBe('warning')
    expect(parseBackendError(httpError(404)).type).toBe('warning')
  })

  it('distinguishes the two kinds of 409 by exception type', () => {
    const submitted = parseBackendError(httpError(409, { exception_type: 'SUBMITTED_EXERCISE' }))
    const taken = parseBackendError(httpError(409, { exception_type: 'TAKEN_INFO' }))

    expect(submitted.message).toMatch(/đã được nộp/)
    expect(taken.message).toMatch(/đã tồn tại/)
  })

  it('tells the child to delete old items when an account limit is reached', () => {
    const parsed = parseBackendError(httpError(409, { exception_type: 'LIMIT_REACHED' }))

    expect(parsed.message).toMatch(/Xóa bớt/)
    expect(parsed.type).toBe('warning')
  })

  it('never shows the raw backend text for a 500', () => {
    const parsed = parseBackendError(
      httpError(500, { message: 'IntegrityError: duplicate key value violates unique constraint' }),
    )

    expect(parsed.message).not.toMatch(/IntegrityError/)
    expect(parsed.type).toBe('error')
  })

  it('uses the backend message for a status it has no wording for', () => {
    expect(parseBackendError(httpError(418, { message: 'Trà đang pha' })).message).toBe('Trà đang pha')
  })

  it('asks the student to slow down when the backend limits requests', () => {
    const tooFast = parseBackendError(httpError(429, { exception_type: 'RATE_LIMITED' }))

    expect(tooFast.message).toBe('Bé hỏi nhanh quá rồi! Nghỉ vài phút rồi hỏi tiếp nhé.')
    expect(tooFast.type).toBe('warning')
  })

  it('tells a spent AI quota apart from a busy AI service', () => {
    const quota = parseBackendError(httpError(503, { exception_type: 'AI_QUOTA' }))
    const busy = parseBackendError(httpError(503, { exception_type: 'EXTERNAL_SERVICE' }))

    expect(quota.message).toMatch(/hết lượt/)
    expect(busy.message).toMatch(/quá tải/)
  })

  it('keeps the original error for logging', () => {
    const error = httpError(503)

    expect(parseBackendError(error).rawError).toBe(error)
  })
})
