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

const STATUS_TEXT: Record<string, string> = {
  ready: '可开始作答', answering: '作答中', submitted: '已交卷 · 待人工评分', finalized: '已裁决',
}

export default function ExamTakingPage() {
  const { paperId } = useParams()
  const [view, setView] = useState<PaperView | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [saving, setSaving] = useState(false)
  const [confirmUnanswered, setConfirmUnanswered] = useState<number | null>(null)
  const versionRef = useRef(0)

  const load = useCallback(async () => {
    try {
      const data = await get<PaperView>(`/exams/${paperId}`)
      setView(data)
      versionRef.current = data.paper.paper_version
    } catch (e) {
      if (e instanceof ApiError && e.code === 'paper_not_ready') {
        setError('试卷尚未发布，请等待管理员核对发卷。')
      } else {
        setError(e instanceof ApiError ? e.message : '加载失败')
      }
    }
  }, [paperId])

  useEffect(() => { void load() }, [load])

  const saveOne = async (questionId: string, patch: { answer?: string; text_answer?: string }) => {
    if (!view) return
    setSaving(true); setError('')
    try {
      const result = await put<{ paper_version: number }>(`/exams/${paperId}/answers`, {
        expected_version: versionRef.current,
        answers: [{ question_id: questionId, ...patch }],
      })
      versionRef.current = result.paper_version
      setView(v => v && {
        ...v,
        paper: { ...v.paper, paper_version: result.paper_version, status: v.paper.status === 'ready' ? 'answering' : v.paper.status },
        questions: v.questions.map(q => q.id === questionId
          ? { ...q, saved_answer: patch.answer ?? q.saved_answer, saved_text: patch.text_answer ?? q.saved_text }
          : q),
      })
    } catch (e) {
      if (e instanceof ApiError && e.code === 'version_conflict') {
        setNotice('答案已在别处更新，已为你刷新最新试卷。')
        await load()
      } else {
        setError(e instanceof ApiError ? e.message : '保存失败')
      }
    } finally {
      setSaving(false)
    }
  }

  const submit = async (confirm: boolean) => {
    setError(''); setNotice('')
    try {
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
  const answeredCount = view.questions.filter(q =>
    q.type === 'single_choice' ? q.saved_answer : (q.saved_text || '').trim()).length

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
              已答 {answeredCount}/{view.questions.length} · 答案自动保存，刷新可恢复
            </span>
          </p>
        </div>
        <div className="row">
          <Link className="btn" to="/exams">返回</Link>
          {editable && (
            <button className="btn primary" onClick={() => void submit(false)}>
              <Send size={14} /> 交卷
            </button>
          )}
        </div>
      </div>
      {error && <div className="alert error" role="alert">{error}</div>}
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
              <Badge tone={q.type === 'single_choice' ? 'blue' : 'accent'}>
                {q.type === 'single_choice' ? '客观 · 单选' : '主观 · 场景题'}
              </Badge>
            </div>
            {q.type === 'single_choice' ? (
              <div className="stack" style={{ gap: 6 }}>
                {(['A', 'B', 'C', 'D'] as const).map(k => {
                  const chosen = q.saved_answer === k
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
                            disabled={!editable || saving}
                            onClick={() => void saveOne(q.id, { answer: k })}>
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
                <textarea className="textarea" rows={4} disabled={!editable || saving}
                          placeholder="请结合公司案例说明处理思路、条件差异与需要确认的事项…"
                          defaultValue={q.saved_text || ''}
                          onBlur={e => {
                            if (e.target.value !== (q.saved_text || '')) {
                              void saveOne(q.id, { text_answer: e.target.value })
                            }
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
            <button className="btn primary" onClick={() => void submit(true)}>确认交卷</button>
          </div>
        </Dialog>
      )}
    </div>
  )
}
