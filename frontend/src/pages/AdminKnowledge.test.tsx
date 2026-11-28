import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import AdminKnowledgePage from './AdminKnowledge.tsx'
import { SessionProvider } from '../lib/session.tsx'

function mockFetch(routes: Record<string, unknown>) {
  return vi.fn(async (url: string) => {
    for (const [prefix, payload] of Object.entries(routes)) {
      if (String(url).includes(prefix)) {
        return new Response(JSON.stringify(payload), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
    }
    return new Response('{}', { status: 404 })
  })
}

describe('AdminKnowledgePage', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    document.cookie = 'training_csrf=test-csrf; path=/'
  })

  it('展示导入批次、知识条目与检索降级提示', async () => {
    vi.stubGlobal('fetch', mockFetch({
      '/auth/me': { id: 'u1', username: 'admin', display_name: '管理员', role: 'admin', registered_at: '2026-11-01T00:00:00+00:00' },
      '/settings/capabilities': { cloud_enabled: false, embedding: { model: 'BAAI/bge-m3', configured: false }, web_search: { configured: false, enabled: false } },
      '/admin/imports': {
        items: [{
          id: 'b1', file_name: 'rag-export.csv', file_hash: 'abc123def456abc123def456', status: 'committed',
          total_rows: 3, valid_rows: 3, item_count: 3, invalid_rows: [], sample: [],
          created_at: '2026-11-28T10:00:00+00:00', committed_at: '2026-11-28T10:05:00+00:00',
        }],
      },
      '/admin/knowledge': {
        items: [{
          id: 'k1', question: '七天无理由退货怎么申请', answer: '订单页点击申请售后', category: '售后',
          tags: ['退货'], status: 'active', version: 1, source_label: 'rag-export.csv',
          source_locator: 'abc123def456#r1', source_ref: 'session-1001', embedding_status: 'keyword', row_number: 1,
        }],
        total: 1,
      },
    }))
    render(
      <MemoryRouter>
        <SessionProvider>
          <AdminKnowledgePage />
        </SessionProvider>
      </MemoryRouter>,
    )
    await waitFor(() => {
      expect(screen.getByText('七天无理由退货怎么申请')).toBeTruthy()
    })
    expect(screen.getByText('rag-export.csv')).toBeTruthy()
    expect(screen.getByText('已入库')).toBeTruthy()
    expect(screen.getByText('关键词降级')).toBeTruthy()
    expect(screen.getByText(/来源: abc123def456#r1/)).toBeTruthy()
    expect(screen.getByText(/原始来源: session-1001/)).toBeTruthy()
    expect(screen.getByText(/云调用未开启/)).toBeTruthy()
    vi.unstubAllGlobals()
  })

  it('空数据时展示引导文案', async () => {
    vi.stubGlobal('fetch', mockFetch({
      '/auth/me': { id: 'u1', username: 'admin', display_name: '管理员', role: 'admin', registered_at: '2026-11-01T00:00:00+00:00' },
      '/settings/capabilities': { cloud_enabled: true, embedding: { model: 'BAAI/bge-m3', configured: true }, web_search: { configured: false, enabled: false } },
      '/admin/imports': { items: [] },
      '/admin/knowledge': { items: [], total: 0 },
    }))
    render(
      <MemoryRouter>
        <SessionProvider>
          <AdminKnowledgePage />
        </SessionProvider>
      </MemoryRouter>,
    )
    await waitFor(() => {
      expect(screen.getByText('尚无导入批次；上传数据中台导出的 CSV 开始。')).toBeTruthy()
    })
    vi.unstubAllGlobals()
  })
})
