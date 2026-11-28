import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import AssistantPage from './Assistant.tsx'
import { SessionProvider } from '../lib/session.tsx'

const SESSIONS = {
  items: [{ id: 's1', title: '退货咨询', last_message_at: '2026-11-28T10:00:00+00:00' }],
}

const MESSAGES = {
  items: [
    { id: 'm1', role: 'user', content: '顾客想退货怎么操作', status: 'done', answer_mode: null,
      citations: [], web_status: '', web_citations: [], retrieval_mode: '', gap_flagged: false },
    { id: 'm2', role: 'assistant', content: '当前知识库中未检索到可直接适用的案例。联网搜索未配置，建议向负责人核实。',
      status: 'done', answer_mode: 'no_case', citations: [], web_status: 'not_configured',
      web_citations: [], retrieval_mode: 'keyword', gap_flagged: false },
    { id: 'm3', role: 'assistant', content: '可以参考公司案例：订单页申请售后。', status: 'done',
      answer_mode: 'internal_case',
      citations: [{ id: 'k1', question: '七天无理由退货怎么申请', answer: '订单页申请售后',
                    source_label: 'rag-export.csv', source_locator: 'abc#r1', version: 1 }],
      web_status: 'not_used', web_citations: [], retrieval_mode: 'vector', gap_flagged: false },
  ],
  total: 3,
}

function renderPage(fetchMock: unknown) {
  vi.stubGlobal('fetch', fetchMock)
  return render(
    <MemoryRouter>
      <SessionProvider>
        <AssistantPage />
      </SessionProvider>
    </MemoryRouter>,
  )
}

describe('AssistantPage', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    document.cookie = 'training_csrf=test-csrf; path=/'
  })

  it('展示三种模式徽标、固定话术、引用与联网缺项提示', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      const json = (data: unknown) =>
        new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } })
      if (url.endsWith('/auth/me')) return json({ id: 'u1', username: 'l1', display_name: '学员', role: 'learner', registered_at: '2026-11-20T00:00:00+00:00' })
      if (url.endsWith('/settings/capabilities')) return json({ web_search: { configured: false, enabled: false } })
      if (url.endsWith('/chat/sessions')) return json(SESSIONS)
      if (url.includes('/messages')) return json(MESSAGES)
      return json({})
    })
    renderPage(fetchMock)
    await waitFor(() => {
      expect(screen.getByText(/当前知识库中未检索到可直接适用的案例/)).toBeTruthy()
    })
    expect(screen.getByText('无内部案例')).toBeTruthy()
    expect(screen.getByText('联网搜索未配置')).toBeTruthy()
    expect(screen.getByText('内部案例')).toBeTruthy()
    expect(screen.getByText(/联网搜索未配置：无内部案例时仅给有限建议/)).toBeTruthy()
    // 展开内部依据引用
    fireEvent.click(screen.getByRole('button', { name: /查看内部依据/ }))
    await waitFor(() => {
      expect(screen.getByText(/来源: abc#r1/)).toBeTruthy()
    })
    vi.unstubAllGlobals()
  })

  it('发送消息携带 client_message_id 并进入待处理轮询', async () => {
    const posts: { url: string; body: unknown }[] = []
    const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
      const json = (data: unknown) =>
        new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } })
      if (options?.method === 'POST' && url.includes('/messages')) {
        posts.push({ url, body: JSON.parse(String(options.body)) })
        return json({ user_message: {}, assistant_message_id: 'm9', job_id: 'j1' })
      }
      if (url.endsWith('/auth/me')) return json({ id: 'u1', username: 'l1', display_name: '学员', role: 'learner', registered_at: '2026-11-20T00:00:00+00:00' })
      if (url.endsWith('/settings/capabilities')) return json({ web_search: { configured: false, enabled: false } })
      if (url.endsWith('/chat/sessions')) return json(SESSIONS)
      if (url.includes('/messages')) return json({ items: [], total: 0 })
      return json({})
    })
    renderPage(fetchMock)
    await waitFor(() => expect(screen.getByRole('textbox')).toBeTruthy())
    const box = screen.getByRole('textbox')
    fireEvent.change(box, { target: { value: '会员折扣怎么算' } })
    fireEvent.click(screen.getByRole('button', { name: /发送/ }))
    await waitFor(() => expect(posts.length).toBe(1))
    const body = posts[0].body as { content: string; client_message_id: string }
    expect(body.content).toBe('会员折扣怎么算')
    expect(body.client_message_id.length).toBeGreaterThan(10)
    vi.unstubAllGlobals()
  })
})
