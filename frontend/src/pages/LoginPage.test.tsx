import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import LoginPage from './LoginPage.tsx'
import { SessionProvider } from '../lib/session.tsx'

function renderPage() {
  return render(
    <MemoryRouter>
      <SessionProvider>
        <LoginPage />
      </SessionProvider>
    </MemoryRouter>,
  )
}

describe('LoginPage', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    document.cookie = 'training_csrf=test-csrf-token; path=/'
  })

  it('渲染登录与注册入口', () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 401 })))
    renderPage()
    expect(screen.getByRole('tab', { name: '登录' })).toBeTruthy()
    expect(screen.getByRole('tab', { name: '注册学员' })).toBeTruthy()
    expect(screen.getByLabelText('用户名')).toBeTruthy()
    expect(screen.getByLabelText('密码')).toBeTruthy()
    vi.unstubAllGlobals()
  })

  it('登录失败时展示服务端错误信息', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url.includes('/auth/me')) return new Response('{}', { status: 401 })
      return new Response(JSON.stringify({ code: 'bad_credentials', message: '用户名或密码不正确' }),
        { status: 401, headers: { 'Content-Type': 'application/json' } })
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()
    const form = screen.getByRole('button', { name: '登录' }).closest('form')!
    const user = screen.getByLabelText('用户名')
    const pass = screen.getByLabelText('密码')
    await waitFor(() => expect(user).toBeTruthy())
    ;(user as HTMLInputElement).value = 'someone'
    user.dispatchEvent(new Event('input', { bubbles: true }))
    ;(pass as HTMLInputElement).value = 'whatever-pass'
    pass.dispatchEvent(new Event('input', { bubbles: true }))
    form.requestSubmit()
    await waitFor(() => {
      expect(screen.getByRole('alert').textContent).toContain('用户名或密码不正确')
    })
    vi.unstubAllGlobals()
  })
})
