import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ExamTakingPage from './ExamTaking.tsx'
import { SessionProvider } from '../lib/session.tsx'

const PAPER = {
  paper: { id: 'p1', status: 'answering', paper_version: 3, submitted_at: null },
  questions: [
    { id: 'q1', position: 1, type: 'single_choice', stem: '退货申请的正确做法是？', category: '售后',
      options: { A: '订单页申请售后', B: '直接拒绝', C: '找平台', D: '不处理' },
      saved_answer: null, saved_text: null },
    { id: 'q2', position: 2, type: 'subjective', stem: '场景题：顾客诉求与案例条件不同怎么办？', category: '售后',
      saved_answer: null, saved_text: null },
  ],
  answers: [],
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/exams/p1']}>
      <SessionProvider>
        <Routes>
          <Route path="/exams/:paperId" element={<ExamTakingPage />} />
        </Routes>
      </SessionProvider>
    </MemoryRouter>,
  )
}

describe('ExamTakingPage', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    document.cookie = 'training_csrf=test-csrf; path=/'
  })

  it('作答前不展示正确答案与解析，选择后自动保存', async () => {
    const saved: unknown[] = []
    const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
      const json = (data: unknown, status = 200) =>
        new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
      if (url.endsWith('/auth/me')) return json({ id: 'u1', username: 'l1', display_name: '学员', role: 'learner', registered_at: '2026-11-20T00:00:00+00:00' })
      if (url.includes('/answers') && options?.method === 'PUT') {
        saved.push(JSON.parse(String(options.body)))
        return json({ paper_version: 4, saved: 1 })
      }
      if (url.endsWith('/exams/p1')) return json(PAPER)
      return json({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()
    await waitFor(() => {
      expect(screen.getByText(/退货申请的正确做法是？/)).toBeTruthy()
    })
    // 作答前不泄漏答案
    expect(document.body.textContent).not.toContain('correct_option')
    expect(document.body.textContent).not.toContain('解析')

    fireEvent.click(screen.getByRole('button', { name: /A\s*订单页申请售后/ }))
    await waitFor(() => expect(saved.length).toBe(1))
    const body = saved[0] as { expected_version: number; answers: { question_id: string; answer: string }[] }
    expect(body.expected_version).toBe(3)
    expect(body.answers[0]).toEqual({ question_id: 'q1', answer: 'A' })
    vi.unstubAllGlobals()
  })

  it('交卷时未答题弹出确认，确认后显示客观分与待人工评分', async () => {
    let submitCount = 0
    const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
      const json = (data: unknown, status = 200) =>
        new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
      if (url.endsWith('/auth/me')) return json({ id: 'u1', username: 'l1', display_name: '学员', role: 'learner', registered_at: '2026-11-20T00:00:00+00:00' })
      if (url.includes('/submit')) {
        submitCount += 1
        if (submitCount === 1) {
          return json({ code: 'unanswered_questions', message: '还有 2 题未作答',
                        unanswered_count: 2, unanswered: ['q1', 'q2'] }, 409)
        }
        return json({ status: 'submitted', paper_version: 5,
                      objective: { correct_count: 1, total_count: 1, score: '60.00', max_score: '60.00' } })
      }
      if (url.endsWith('/exams/p1')) {
        if (submitCount >= 2) {
          return json({ ...PAPER,
            paper: { ...PAPER.paper, status: 'submitted', paper_version: 5 },
            objective: { correct_count: 1, total_count: 1, score: '60.00', max_score: '60.00' },
            graded_count: 0, subjective_total: 1 })
        }
        return json(PAPER)
      }
      return json({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()
    await waitFor(() => expect(screen.getByText(/交卷/)).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /交卷/ }))
    await waitFor(() => {
      expect(screen.getByText('存在未作答题目')).toBeTruthy()
    })
    // 文案被 <strong> 分隔，用整体文本断言
    expect(document.body.textContent).toContain('还有')
    expect(document.body.textContent).toContain('2')
    expect(document.body.textContent).toContain('题未作答')
    fireEvent.click(screen.getByRole('button', { name: '确认交卷' }))
    await waitFor(() => {
      expect(screen.getByText(/待人工评分/)).toBeTruthy()
    })
    expect(document.body.textContent).toContain('60.00')
    expect(document.body.textContent).toContain('最终是否通过由管理员完成评分后显式裁决')
    vi.unstubAllGlobals()
  })
})
