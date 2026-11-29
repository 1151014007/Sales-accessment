import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { CheckCircle2, Send, XCircle } from 'lucide-react'
import { ApiError, get, post, put } from '../lib/http.ts'
import { Badge, Dialog } from '../components/ui.tsx'

type PaperQuestion = {
  id: string; position: number; type: string; stem: string; category: string
  options?: Record<string, string>
  saved_answer?: string | null; saved_text?: string | null
  correct_option?: string; explanation?: string; is_correct?: boolean
  reference_points?: string[]; grading_rubric?: string
  grade?: { score: string; feedback: string }
}
type PaperView = {
  paper: { id: string; status: string; paper_version: number; submitted_at: string | null }
  questions: PaperQuestion[]
  answers: { question_id: string; answer: string | null; text_answer: string | null }[]
  objective?: { correct_count: number; total_count: number; score: string; max_score: string }
  graded_count?: number
  subjective_total?: number
  decision?: { verdict: string; reason: string; total_score: string; decided_at: string }
}
type Draft = { answer?: string; text_answer?: string }

const STATUS_TEXT: Record<string, string> = {
  ready: '可开始作答', answering: '作答中', submitted: '已交卷 · 待人工评分', finalized: '已裁决',
}

export default function ExamTakingPage() {
  const { paperId } = useParams()
  const [view, setView] = useState<PaperView | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [saveError, setSaveError] = useState('')
  const [flushing, setFlushing] = useState(false)
  const [confirmUnanswered, setConfirmUnanswered] = useState<number | null>(null)
  // 本地未保存输入（保存失败/冲突时保留，不丢用户内容）
  const [draft, setDraft] = useState<Record<string, Draft>>({})
  const draftRef = useRef<Record<string, Draft>>({})
  // 修订序号：rev=最新本地版本；dirty=未确认版本；confirmed=服务端已确认版本
  const revRef = useRef<Record<string, number>>({})
  const dirtyRevRef = useRef<Record<string, number>>({})
  const confirmedRevRef = useRef<Record<string, number>>({})
  const retryRef = useRef<Record<string, number>>({})
  const terminalRef = useRef<Set<string>>(new Set())
  // 明确失败（503/网络/冲突超限）后停止自动派发，等待用户显式重试
  const stoppedRef = useRef<Set<string>>(new Set())
  const inflightRef = useRef<Map<string, Promise<void>>>(new Map())
  const disposedRef = useRef(false)
  const versionRef = useRef(0)
  const [retryNeeded, setRetryNeeded] = useState(false)

  // 离开页面/切换试卷后停止旧保存链，不遗留递归重试
  useEffect(() => {
    disposedRef.current = false
    return () => {
      disposedRef.current = true
      inflightRef.current.clear()
    }
  }, [paperId])

  const setLocal = (questionId: string, patch: Draft) => {
    revRef.current[questionId] = (revRef.current[questionId] || 0) + 1
    dirtyRevRef.current[questionId] = revRef.current[questionId]
    draftRef.current = {
      ...draftRef.current,
      [questionId]: { ...draftRef.current[questionId], ...patch },
    }
    setDraft(draftRef.current)
  }

  const load = useCallback(async () => {
    try {
      const data = await get<PaperView>(`/exams/${paperId}`)
      setView(data)
      versionRef.current = data.paper.paper_version
      return data
    } catch (e) {
      if (e instanceof ApiError && e.code === 'paper_not_ready') {
        setError('试卷尚未发布，请等待管理员核对发卷。')
      } else {
        setError(e instanceof ApiError ? e.message : '加载失败')
      }
      return null
    }
  }, [paperId])

  useEffect(() => { void load() }, [load])

  /** 单题保存结果：ok=已确认；ok_more=成功但仍有更新修订；conflict=有限自动重试；stop=停止派发。 */
  type SaveResult = 'ok' | 'ok_more' | 'conflict' | 'stop'
  const MAX_CONFLICT_RETRIES = 2

  const doSave = useCallback(async (questionId: string): Promise<SaveResult> => {
    const rev = dirtyRevRef.current[questionId]
    const body = { ...draftRef.current[questionId] }
    if (rev === undefined || !body) return 'ok'
    try {
      const result = await put<{ paper_version: number }>(`/exams/${paperId}/answers`, {
        expected_version: versionRef.current,
        answers: [{ question_id: questionId, ...body }],
      })
      if (disposedRef.current) return 'stop'
      versionRef.current = result.paper_version
      confirmedRevRef.current[questionId] = rev
      retryRef.current[questionId] = 0
      stoppedRef.current.delete(questionId)
      // 仅清除已被确认的那一版；在途期间的新输入保留并继续排队
      if (dirtyRevRef.current[questionId] === rev) {
        delete draftRef.current[questionId]
        delete dirtyRevRef.current[questionId]
        setDraft({ ...draftRef.current })
      }
      if (stoppedRef.current.size === 0) setRetryNeeded(false)
      setSaveError('')
      setView(v => v && {
        ...v,
        paper: {
          ...v.paper, paper_version: result.paper_version,
          status: v.paper.status === 'ready' ? 'answering' : v.paper.status,
        },
        questions: v.questions.map(q => q.id === questionId
          ? { ...q, saved_answer: body.answer ?? q.saved_answer, saved_text: body.text_answer ?? q.saved_text }
          : q),
      })
      return (dirtyRevRef.current[questionId] ?? rev) > rev ? 'ok_more' : 'ok'
    } catch (e) {
      if (disposedRef.current) return 'stop'
      if (e instanceof ApiError && e.code === 'version_conflict') {
        const fresh = await load()
        if (fresh) versionRef.current = fresh.paper.paper_version
        const tries = (retryRef.current[questionId] = (retryRef.current[questionId] || 0) + 1)
        if (tries <= MAX_CONFLICT_RETRIES) {
          setNotice(`答案版本已在别处更新；已保留你的本地输入并将自动重试（第 ${tries}/${MAX_CONFLICT_RETRIES} 次）。`)
          return 'conflict'
        }
        stoppedRef.current.add(questionId)
        setRetryNeeded(true)
        setSaveError('版本反复冲突，已停止自动重试；你的输入已保留，请点击“重试保存”。')
        return 'stop'
      }
      if (e instanceof ApiError && e.code === 'paper_locked') {
        terminalRef.current.add(questionId)
        setSaveError('试卷已交卷或已结束，本次修改无法保存；已保留你的本地输入。')
        return 'stop'
      }
      stoppedRef.current.add(questionId)
      setRetryNeeded(true)
      setSaveError(`保存失败：${e instanceof ApiError ? e.message : '网络错误'}；已停止自动重试，`
        + '你的输入已保留，请点击“重试保存”。')
      return 'stop'
    }
  }, [paperId, load])

  /** 仅在“成功且存在更新修订”或“有限冲突重试”时链式补存；失败即停止。 */
  const ensureSave = useCallback((questionId: string): Promise<void> => {
    const existing = inflightRef.current.get(questionId)
    if (existing) return existing
    const promise = doSave(questionId).then(result => {
      inflightRef.current.delete(questionId)
      if (disposedRef.current) return
      if (result === 'ok_more' || result === 'conflict') void ensureSave(questionId)
    })
    inflightRef.current.set(questionId, promise)
    return promise
  }, [doSave])

  /** 用户显式重试：重新开始有限保存。 */
  const retryAll = () => {
    setSaveError('')
    setNotice('')
    setRetryNeeded(false)
    stoppedRef.current.clear()
    retryRef.current = {}
    Object.keys(dirtyRevRef.current).forEach(k => {
      if (!terminalRef.current.has(k)) void ensureSave(k)
    })
  }

  const submit = async (confirm: boolean) => {
    setError(''); setNotice('')
    setFlushing(true)
    try {
      // 交卷前排空：仅对未停止的题目派发；遇到明确失败立即阻止交卷
      for (let guard = 0; guard < 8; guard++) {
        const activeKeys = Object.keys(dirtyRevRef.current)
          .filter(k => !stoppedRef.current.has(k) && !terminalRef.current.has(k))
        if (activeKeys.length === 0 && inflightRef.current.size === 0) break
        activeKeys.forEach(k => ensureSave(k))
        await Promise.allSettled([...inflightRef.current.values()])
      }
      if (Object.keys(dirtyRevRef.current).length > 0) {
        setError('部分答案尚未保存成功（见上方提示）。请点击“重试保存”，全部确认后再交卷。')
        return
      }
      await post(`/exams/${paperId}/submit`, {
        idempotency_key: crypto.randomUUID(), confirm_unanswered: confirm,
      })
      setConfirmUnanswered(null)
      await load()
    } catch (e) {
      if (e instanceof ApiError && e.code === 'unanswered_questions') {
        const count = e.extra.unanswered_count
        setConfirmUnanswered(typeof count === 'number' ? count : 0)
        return
      }
      setError(e instanceof ApiError ? e.message : '交卷失败')
    } finally {
      setFlushing(false)
    }
  }

  if (error && !view) {
    return (
      <div className="page">
        <div className="alert error">{error}</div>
        <Link className="btn" to="/exams">返回最终考核</Link>
      </div>
    )
  }
  if (!view) return <div className="page muted">加载中…</div>

  const editable = view.paper.status === 'ready' || view.paper.status === 'answering'
  const dirtyCount = Object.keys(draft).length
  const answeredCount = view.questions.filter(q => {
    const local = draft[q.id]
    const savedAnswer = local?.answer ?? q.saved_answer
    const savedText = local?.text_answer ?? q.saved_text
    return q.type === 'single_choice' ? savedAnswer : (savedText || '').trim()
  }).length

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>最终考核作答</h1>
          <p>
            <Badge tone={editable ? 'blue' : view.paper.status === 'submitted' ? 'amber' : 'green'}>
              {STATUS_TEXT[view.paper.status] || view.paper.status}
            </Badge>
            <span className="small muted" style={{ marginLeft: 8 }}>
              已答 {answeredCount}/{view.questions.length} · 修改自动保存，刷新可恢复
            </span>
            {dirtyCount > 0 && <Badge tone="amber">{dirtyCount} 处待保存</Badge>}
          </p>
        </div>
        <div className="row">
          <Link className="btn" to="/exams">返回</Link>
          {editable && (
            <button className="btn primary" disabled={flushing} onClick={() => void submit(false)}>
              <Send size={14} /> {flushing ? '保存并交卷中…' : '交卷'}
            </button>
          )}
        </div>
      </div>
      {error && <div className="alert error" role="alert">{error}</div>}
      {saveError && (
        <div className="alert warn" role="alert">
          {saveError}
          {retryNeeded && (
            <button className="btn sm" style={{ marginLeft: 8 }} onClick={retryAll}>重试保存</button>
          )}
        </div>
      )}
      {notice && <div className="alert info">{notice}</div>}

      {view.objective && !editable && (
        <div className="card card-pad" style={{ marginBottom: 14, maxWidth: 720 }}>
          <div className="row">
            <strong style={{ fontSize: 13 }}>客观题得分</strong>
            <Badge tone="blue">{view.objective.score} / {view.objective.max_score}</Badge>
            <span className="small muted">答对 {view.objective.correct_count}/{view.objective.total_count}</span>
          </div>
          {view.paper.status === 'submitted' && (
            <div className="small muted" style={{ marginTop: 6 }}>
              主观题人工评分进度：{view.graded_count ?? 0}/{view.subjective_total ?? 4}；
              最终是否通过由管理员完成评分后显式裁决，总分不自动发布通过结论。
            </div>
          )}
          {view.decision && (
            <div style={{ marginTop: 8 }}>
              <div className="row">
                <Badge tone={view.decision.verdict === 'passed' ? 'green' : 'red'}>
                  {view.decision.verdict === 'passed' ? '通过' : '未通过'}
                </Badge>
                <strong>总分 {view.decision.total_score}</strong>
                <span className="small muted">
                  裁决时间 {new Date(view.decision.decided_at).toLocaleString('zh-CN')}
                </span>
              </div>
              <div className="small" style={{ marginTop: 6 }}>裁决原因：{view.decision.reason}</div>
              {view.decision.verdict === 'failed' && (
                <div className="small muted" style={{ marginTop: 4 }}>
                  未通过 24 小时后可在“最终考核”页重新申请；学习进度保留，无需重刷全部题库。
                </div>
              )}
            </div>
          )}
        </div>
      )}

      <div className="stack" style={{ maxWidth: 720 }}>
        {view.questions.map((q, i) => (
          <div className="card card-pad" key={q.id}>
            <div className="row" style={{ marginBottom: 6 }}>
              <strong style={{ fontSize: 13 }}>
                {i + 1}. {q.stem}
              </strong>
              <div className="spacer" />
              {draft[q.id] && <Badge tone="amber">未保存</Badge>}
              <Badge tone={q.type === 'single_choice' ? 'blue' : 'accent'}>
                {q.type === 'single_choice' ? '客观 · 单选' : '主观 · 场景题'}
              </Badge>
            </div>
            {q.type === 'single_choice' ? (
              <div className="stack" style={{ gap: 6 }}>
                {(['A', 'B', 'C', 'D'] as const).map(k => {
                  const chosen = (draft[q.id]?.answer ?? q.saved_answer) === k
                  const reveal = !editable && view.decision
                  const isCorrect = reveal && q.correct_option === k
                  const isWrongPick = reveal && chosen && q.correct_option !== k
                  return (
                    <button key={k} className="btn"
                            style={{
                              textAlign: 'left', justifyContent: 'flex-start', padding: '8px 12px',
                              borderColor: chosen || isCorrect ? (isWrongPick ? 'var(--red)' : 'var(--accent)') : undefined,
                              background: isCorrect ? 'var(--green-soft)' : chosen ? 'var(--accent-soft)' : undefined,
                            }}
                            disabled={!editable || flushing}
                            onClick={() => { setLocal(q.id, { answer: k }); void ensureSave(q.id) }}>
                      <strong style={{ marginRight: 8 }}>{k}</strong>{q.options?.[k]}
                      {isCorrect && <CheckCircle2 size={14} color="var(--green)" style={{ marginLeft: 8 }} />}
                      {isWrongPick && <XCircle size={14} color="var(--red)" style={{ marginLeft: 8 }} />}
                    </button>
                  )
                })}
                {view.decision && q.explanation && (
                  <div className="small muted">解析：{q.explanation}</div>
                )}
              </div>
            ) : (
              <div className="stack" style={{ gap: 6 }}>
                <textarea className="textarea" rows={4} disabled={!editable || flushing}
                          placeholder="请结合公司案例说明处理思路、条件差异与需要确认的事项…"
                          value={draft[q.id]?.text_answer ?? q.saved_text ?? ''}
                          onChange={e => setLocal(q.id, { text_answer: e.target.value })}
                          onBlur={() => {
                            const dirty = dirtyRevRef.current[q.id] ?? 0
                            const confirmed = confirmedRevRef.current[q.id] ?? 0
                            if (dirty > confirmed) void ensureSave(q.id)
                          }} />
                {view.decision && (
                  <div className="small muted">
                    {q.grade && (
                      <div>
                        <Badge tone="amber">得分 {q.grade.score}/10</Badge>
                        <span style={{ marginLeft: 8 }}>评语：{q.grade.feedback}</span>
                      </div>
                    )}
                    {q.reference_points && (
                      <div style={{ marginTop: 4 }}>
                        参考要点：{q.reference_points.map((p, idx) => `${idx + 1}) ${p}`).join('；')}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        ))}
      </div>

      {confirmUnanswered !== null && (
        <Dialog title="存在未作答题目" onClose={() => setConfirmUnanswered(null)}>
          <p>
            还有 <strong>{confirmUnanswered}</strong> 题未作答。确认交卷后：客观空题按 0 分计，
            主观空题由管理员评分。交卷后不能再修改。
          </p>
          <div className="dialog-actions">
            <button className="btn" onClick={() => setConfirmUnanswered(null)}>继续作答</button>
            <button className="btn primary" disabled={flushing} onClick={() => void submit(true)}>确认交卷</button>
          </div>
        </Dialog>
      )}
    </div>
  )
}
