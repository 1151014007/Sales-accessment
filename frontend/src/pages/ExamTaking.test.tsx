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
      saved_answer: null, saved_text: '旧答案' },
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
    expect(document.body.textContent).not.toContain('correct_option')
    expect(document.body.textContent).not.toContain('解析')

    fireEvent.click(screen.getByRole('button', { name: /A\s*订单页申请售后/ }))
    await waitFor(() => expect(saved.length).toBe(1))
    const body = saved[0] as { expected_version: number; answers: { question_id: string; answer: string }[] }
    expect(body.expected_version).toBe(3)
    expect(body.answers[0]).toEqual({ question_id: 'q1', answer: 'A' })
    vi.unstubAllGlobals()
  })

  it('交卷等待在途保存：慢网下 PUT 先于 POST submit 完成', async () => {
    const order: string[] = []
    const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
      const json = (data: unknown, status = 200) =>
        new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
      if (url.endsWith('/auth/me')) return json({ id: 'u1', username: 'l1', display_name: '学员', role: 'learner', registered_at: '2026-11-20T00:00:00+00:00' })
      if (url.includes('/answers') && options?.method === 'PUT') {
        order.push('put-start')
        await new Promise(resolve => setTimeout(resolve, 300))
        order.push('put-end')
        return json({ paper_version: 4, saved: 1 })
      }
      if (url.includes('/submit')) {
        order.push('submit')
        return json({ status: 'submitted', paper_version: 5,
          objective: { correct_count: 1, total_count: 1, score: '60.00', max_score: '60.00' } })
      }
      if (url.endsWith('/exams/p1')) return json(PAPER)
      return json({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()
    const box = await waitFor(() => screen.getByRole('textbox'))
    // 修改最后一题但不失焦，直接交卷（复现 R02 场景）
    fireEvent.change(box, { target: { value: '修订后的重要主观答案' } })
    fireEvent.click(screen.getByRole('button', { name: /交卷/ }))
    await waitFor(() => expect(order).toContain('submit'), { timeout: 5000 })
    expect(order.indexOf('put-end')).toBeLessThan(order.indexOf('submit'))
    vi.unstubAllGlobals()
  })

  it('保存失败保留本地输入并阻止交卷', async () => {
    let submitCalls = 0
    const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
      const json = (data: unknown, status = 200) =>
        new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
      if (url.endsWith('/auth/me')) return json({ id: 'u1', username: 'l1', display_name: '学员', role: 'learner', registered_at: '2026-11-20T00:00:00+00:00' })
      if (url.includes('/answers') && options?.method === 'PUT') {
        return json({ code: 'paper_locked', message: '试卷已交卷或已结束，不能再修改答案' }, 409)
      }
      if (url.includes('/submit')) { submitCalls += 1; return json({ status: 'submitted' }) }
      if (url.endsWith('/exams/p1')) return json(PAPER)
      return json({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()
    const box = await waitFor(() => screen.getByRole('textbox'))
    fireEvent.change(box, { target: { value: '必须保留的新答案' } })
    fireEvent.click(screen.getByRole('button', { name: /交卷/ }))
    await waitFor(() => {
      expect(screen.getByText(/部分答案尚未保存成功/)).toBeTruthy()
    })
    expect(submitCalls).toBe(0)
    // 本地输入保留
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('必须保留的新答案')
    expect(screen.getByText(/试卷已交卷或已结束，本次修改无法保存/)).toBeTruthy()
    vi.unstubAllGlobals()
  })

  it('同题连续编辑：在途保存期间的新版本保留并补存', async () => {
    const puts: { text_answer?: string; answer?: string }[] = []
    const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
      const json = (data: unknown, status = 200) =>
        new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
      if (url.endsWith('/auth/me')) return json({ id: 'u1', username: 'l1', display_name: '学员', role: 'learner', registered_at: '2026-11-20T00:00:00+00:00' })
      if (url.includes('/answers') && options?.method === 'PUT') {
        const body = JSON.parse(String(options.body))
        puts.push(body.answers[0])
        await new Promise(resolve => setTimeout(resolve, 250))
        return json({ paper_version: 4 + puts.length, saved: 1 })
      }
      if (url.endsWith('/exams/p1')) return json(PAPER)
      return json({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()
    const box = await waitFor(() => screen.getByRole('textbox'))
    fireEvent.change(box, { target: { value: '第一版已经开始保存的答案' } })
    fireEvent.blur(box)
    fireEvent.change(box, { target: { value: '第二版才是我要保留的最终答案' } })
    fireEvent.blur(box)
    await waitFor(() => expect(puts.length).toBe(2), { timeout: 5000 })
    expect(puts[0].text_answer).toBe('第一版已经开始保存的答案')
    expect(puts[1].text_answer).toBe('第二版才是我要保留的最终答案')
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value)
      .toBe('第二版才是我要保留的最终答案')
    vi.unstubAllGlobals()
  })

  it('客观题快速改选：最终保存为最后一次选择', async () => {
    const puts: { answer?: string }[] = []
    const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
      const json = (data: unknown, status = 200) =>
        new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
      if (url.endsWith('/auth/me')) return json({ id: 'u1', username: 'l1', display_name: '学员', role: 'learner', registered_at: '2026-11-20T00:00:00+00:00' })
      if (url.includes('/answers') && options?.method === 'PUT') {
        const body = JSON.parse(String(options.body))
        puts.push(body.answers[0])
        await new Promise(resolve => setTimeout(resolve, 200))
        return json({ paper_version: 4 + puts.length, saved: 1 })
      }
      if (url.endsWith('/exams/p1')) return json(PAPER)
      return json({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()
    await waitFor(() => expect(screen.getByRole('button', { name: /A\s*订单页申请售后/ })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /A\s*订单页申请售后/ }))
    fireEvent.click(screen.getByRole('button', { name: /C\s*找平台/ }))
    await waitFor(() => expect(puts.length).toBe(2), { timeout: 5000 })
    expect(puts[puts.length - 1].answer).toBe('C')
    vi.unstubAllGlobals()
  })

  it('交卷排空到最新修订：慢网下第二版先保存成功再交卷', async () => {
    const order: string[] = []
    const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
      const json = (data: unknown, status = 200) =>
        new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
      if (url.endsWith('/auth/me')) return json({ id: 'u1', username: 'l1', display_name: '学员', role: 'learner', registered_at: '2026-11-20T00:00:00+00:00' })
      if (url.includes('/answers') && options?.method === 'PUT') {
        const body = JSON.parse(String(options.body))
        order.push(`put:${body.answers[0].text_answer}`)
        await new Promise(resolve => setTimeout(resolve, 200))
        return json({ paper_version: 4 + order.length, saved: 1 })
      }
      if (url.includes('/submit')) {
        order.push('submit')
        return json({ status: 'submitted', paper_version: 9,
          objective: { correct_count: 1, total_count: 1, score: '60.00', max_score: '60.00' } })
      }
      if (url.endsWith('/exams/p1')) return json(PAPER)
      return json({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()
    const box = await waitFor(() => screen.getByRole('textbox'))
    fireEvent.change(box, { target: { value: '第一版' } })
    fireEvent.blur(box)
    fireEvent.change(box, { target: { value: '第二版最终答案' } })
    fireEvent.click(screen.getByRole('button', { name: /交卷/ }))
    await waitFor(() => expect(order).toContain('submit'), { timeout: 8000 })
    expect(order[order.length - 2]).toBe('put:第二版最终答案')
    expect(order[order.length - 1]).toBe('submit')
    vi.unstubAllGlobals()
  })

  it('失焦触发保存', async () => {
    const puts: unknown[] = []
    const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
      const json = (data: unknown, status = 200) =>
        new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
      if (url.endsWith('/auth/me')) return json({ id: 'u1', username: 'l1', display_name: '学员', role: 'learner', registered_at: '2026-11-20T00:00:00+00:00' })
      if (url.includes('/answers') && options?.method === 'PUT') {
        puts.push(JSON.parse(String(options.body)))
        return json({ paper_version: 4, saved: 1 })
      }
      if (url.endsWith('/exams/p1')) return json(PAPER)
      return json({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()
    const box = await waitFor(() => screen.getByRole('textbox'))
    fireEvent.change(box, { target: { value: '失焦保存的内容' } })
    fireEvent.blur(box)
    await waitFor(() => expect(puts.length).toBe(1))
    const body = puts[0] as { answers: { question_id: string; text_answer: string }[] }
    expect(body.answers[0].text_answer).toBe('失焦保存的内容')
    vi.unstubAllGlobals()
  })

  it('持续 503：停止自动重试、保留输入并提供显式重试', async () => {
    let puts = 0
    let fail = true
    let submitted = false
    const putBodies: { text_answer?: string }[] = []
    const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
      const json = (data: unknown, status = 200) =>
        new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
      if (url.endsWith('/auth/me')) return json({ id: 'u1', username: 'l1', display_name: '学员', role: 'learner', registered_at: '2026-11-20T00:00:00+00:00' })
      if (url.includes('/answers') && options?.method === 'PUT') {
        puts += 1
        putBodies.push(JSON.parse(String(options.body)).answers[0])
        if (fail) return json({ code: 'server_error', message: '持续失败' }, 503)
        return json({ paper_version: 5, saved: 1 })
      }
      if (url.includes('/submit')) {
        submitted = true
        return json({ status: 'submitted', paper_version: 6,
          objective: { correct_count: 1, total_count: 1, score: '60.00', max_score: '60.00' } })
      }
      if (url.endsWith('/exams/p1')) {
        if (submitted) {
          return json({ ...PAPER, paper: { ...PAPER.paper, status: 'submitted', paper_version: 6 },
            objective: { correct_count: 1, total_count: 1, score: '60.00', max_score: '60.00' },
            graded_count: 0, subjective_total: 1 })
        }
        return json(PAPER)
      }
      return json({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()
    const box = await waitFor(() => screen.getByRole('textbox'))
    fireEvent.change(box, { target: { value: '发生错误也必须保留的答案' } })
    fireEvent.blur(box)
    await waitFor(() => expect(puts).toBeGreaterThanOrEqual(1))
    await new Promise(resolve => setTimeout(resolve, 600))
    const stoppedAt = puts
    await new Promise(resolve => setTimeout(resolve, 600))
    expect(puts).toBe(stoppedAt)          // 请求次数停止增长
    expect(puts).toBeLessThanOrEqual(2)   // 无界重试已被消除
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value)
      .toBe('发生错误也必须保留的答案')     // 输入保留
    expect(screen.getByText(/已停止自动重试/)).toBeTruthy()
    // 交卷被阻止
    fireEvent.click(screen.getByRole('button', { name: /交卷/ }))
    await waitFor(() => expect(screen.getByText(/部分答案尚未保存成功/)).toBeTruthy())
    // 显式重试：恢复后保存最新输入并可交卷
    fail = false
    fireEvent.click(screen.getByRole('button', { name: '重试保存' }))
    await waitFor(() => expect(puts).toBe(stoppedAt + 1))
    expect(putBodies[putBodies.length - 1].text_answer).toBe('发生错误也必须保留的答案')
    await waitFor(() => expect(screen.queryByText(/已停止自动重试/)).toBeNull())
    fireEvent.click(screen.getByRole('button', { name: /交卷/ }))
    await waitFor(() => expect(screen.getByText(/60.00/)).toBeTruthy())
    vi.unstubAllGlobals()
  })

  it('连续 409 版本冲突：有限自动重试后停止', async () => {
    let puts = 0
    const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
      const json = (data: unknown, status = 200) =>
        new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
      if (url.endsWith('/auth/me')) return json({ id: 'u1', username: 'l1', display_name: '学员', role: 'learner', registered_at: '2026-11-20T00:00:00+00:00' })
      if (url.includes('/answers') && options?.method === 'PUT') {
        puts += 1
        return json({ code: 'version_conflict', message: '冲突' }, 409)
      }
      if (url.endsWith('/exams/p1')) return json(PAPER)
      return json({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()
    const box = await waitFor(() => screen.getByRole('textbox'))
    fireEvent.change(box, { target: { value: '冲突场景输入' } })
    fireEvent.blur(box)
    await waitFor(() => expect(puts).toBeGreaterThanOrEqual(1))
    await waitFor(() => expect(screen.getByText(/已停止自动重试/)).toBeTruthy(), { timeout: 5000 })
    await new Promise(resolve => setTimeout(resolve, 500))
    const stoppedAt = puts
    await new Promise(resolve => setTimeout(resolve, 500))
    expect(puts).toBe(stoppedAt)   // 停止增长
    expect(puts).toBeLessThanOrEqual(4)  // 首次 + 最多2次自动重试 + 余量
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('冲突场景输入')
    vi.unstubAllGlobals()
  })

  it('离开页面后不再派发保存请求', async () => {
    let puts = 0
    const fetchMock = vi.fn(async (url: string, options?: RequestInit) => {
      const json = (data: unknown, status = 200) =>
        new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
      if (url.endsWith('/auth/me')) return json({ id: 'u1', username: 'l1', display_name: '学员', role: 'learner', registered_at: '2026-11-20T00:00:00+00:00' })
      if (url.includes('/answers') && options?.method === 'PUT') {
        puts += 1
        await new Promise(resolve => setTimeout(resolve, 300))
        return json({ code: 'server_error', message: '失败' }, 503)
      }
      if (url.endsWith('/exams/p1')) return json(PAPER)
      return json({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)
    const view = renderPage()
    const box = await waitFor(() => screen.getByRole('textbox'))
    fireEvent.change(box, { target: { value: '卸载前输入' } })
    fireEvent.blur(box)
    await waitFor(() => expect(puts).toBe(1))
    view.unmount()
    await new Promise(resolve => setTimeout(resolve, 700))
    expect(puts).toBe(1)  // 卸载后无新派发
    vi.unstubAllGlobals()
  })
})
