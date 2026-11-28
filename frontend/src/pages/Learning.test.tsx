import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import LearningPage from './Learning.tsx'
import { SessionProvider } from '../lib/session.tsx'

const PROGRESS = {
  enrollment_id: 'e1',
  completed_count: 0,
  required_count: 1,
  bank: { id: 'b1', number: 1, name: '服饰导购题库', question_count: 1, status: 'published' },
  questions: [{
    question_id: 'q1', stem: '顾客要求七天退货，应该怎么做？', answered: false,
    options: { A: '引导订单页申请售后', B: '直接拒绝', C: '让顾客找平台', D: '不予理会' },
    category: '售后', difficulty: 'medium',
    selected_option: null, is_correct: null, attempt_count: 0,
  }],
}

const ELIGIBILITY = {
  can_apply: false, reasons: ['registration_wait'], registered_hours: 10,
  first_exam_wait_hours: 168, retake_wait_hours: 24, completed: 0, required: 1,
  next_apply_at: '2026-12-05T10:00:00+00:00', enrolled_bank: PROGRESS.bank,
  active_application: null, last_failed_decision_at: null,
}

const FEEDBACK = {
  question_id: 'q1', selected_option: 'B', is_correct: false, correct_option: 'A',
  explanation: '根据公司售后案例，应引导顾客在订单页申请售后。', attempt_count: 1,
  progress: { completed_count: 1, required_count: 1 },
}

function mockApi(answerCalls: { count: number }) {
  return vi.fn(async (url: string, options?: RequestInit) => {
    const method = options?.method || 'GET'
    const json = (data: unknown, status = 200) =>
      new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
    if (url.endsWith('/auth/me')) return json({ id: 'u1', username: 'l1', display_name: '学员', role: 'learner', registered_at: '2026-11-28T00:00:00+00:00' })
    if (url.endsWith('/learning/start') && method === 'POST') return json({ enrollment_id: 'e1', bank: PROGRESS.bank, started_at: '2026-11-28T00:00:00+00:00' })
    if (url.endsWith('/exams/eligibility')) return json(ELIGIBILITY)
    if (url.endsWith('/learning/progress')) return json(PROGRESS)
    if (url.endsWith('/learning/wrong-questions')) return json({ items: [], total: 0 })
    if (url.includes('/answer')) { answerCalls.count += 1; return json(FEEDBACK) }
    return json({}, 404)
  })
}

describe('LearningPage', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    document.cookie = 'training_csrf=test-csrf; path=/'
  })

  it('答错立即显示正误、正确答案与解析，答错也计完成', async () => {
    const answerCalls = { count: 0 }
    vi.stubGlobal('fetch', mockApi(answerCalls))
    render(
      <MemoryRouter>
        <SessionProvider>
          <LearningPage />
        </SessionProvider>
      </MemoryRouter>,
    )
    await waitFor(() => {
      expect(screen.getByText('顾客要求七天退货，应该怎么做？')).toBeTruthy()
    })
    // 资格卡片展示真实原因
    expect(screen.getByText('注册未满168小时')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: /B\s*直接拒绝/ }))
    await waitFor(() => {
      expect(screen.getByRole('status').textContent).toContain('回答错误')
    })
    expect(screen.getByRole('status').textContent).toContain('正确答案 A')
    expect(screen.getByRole('status').textContent).toContain('引导顾客在订单页申请售后')
    expect(screen.getByRole('status').textContent).toContain('已计入学习完成')
    expect(answerCalls.count).toBe(1)
    // 出现下一题按钮
    expect(screen.getByRole('button', { name: /下一题/ })).toBeTruthy()
    vi.unstubAllGlobals()
  })

  it('无题库时展示提示而非伪造进度', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      const json = (data: unknown, status = 200) =>
        new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
      if (url.endsWith('/auth/me')) return json({ id: 'u1', username: 'l1', display_name: '学员', role: 'learner', registered_at: '2026-11-28T00:00:00+00:00' })
      if (url.endsWith('/learning/start')) return json({ code: 'no_bank', message: '还没有已发布的题库' }, 409)
      if (url.endsWith('/exams/eligibility')) return json({ ...ELIGIBILITY, reasons: ['no_bank'] })
      return json({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)
    render(
      <MemoryRouter>
        <SessionProvider>
          <LearningPage />
        </SessionProvider>
      </MemoryRouter>,
    )
    await waitFor(() => {
      expect(screen.getByText(/管理员尚未发布题库/)).toBeTruthy()
    })
    expect(screen.getByText('暂无已发布题库')).toBeTruthy()
    vi.unstubAllGlobals()
  })
})
