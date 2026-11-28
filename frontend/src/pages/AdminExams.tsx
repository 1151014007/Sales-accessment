import { useCallback, useEffect, useState } from 'react'
import { CheckCircle2, RefreshCw, XCircle } from 'lucide-react'
import { ApiError, get, patch, post, put } from '../lib/http.ts'
import { Badge, Dialog, Empty } from '../components/ui.tsx'

type Application = {
  id: string; round: number; status: string; username: string
  pending_at: string | null; rejection_reason: string
  paper?: { id: string; status: string } | null
}
type PaperQuestion = {
  id: string; position: number; origin: string; type: string; stem: string
  options?: Record<string, string>; correct_option?: string; explanation?: string
  reference_points?: string[]; grading_rubric?: string; category: string
  source_refs: { item_id: string; source_locator: string; question?: string; answer?: string }[]
}
type PaperDetail = {
  paper: { id: string; status: string; paper_version: number }
  questions: PaperQuestion[]
  job: { id: string; state: string; error_code: string | null } | null
  answers?: { question_id: string; answer: string | null; text_answer: string | null }[]
  grades?: { question_id: string; score: string; feedback: string; version: number }[]
  objective?: { correct_count: number; total_count: number; score: string; max_score: string } | null
  decision?: { verdict: string; reason: string; total_score: string; decided_at: string } | null
}

const APP_STATUS: Record<string, { text: string; tone: string }> = {
  pending: { text: '待审批', tone: 'amber' },
  approved: { text: '已批准', tone: 'blue' },
  rejected: { text: '已拒绝', tone: 'red' },
  withdrawn: { text: '已撤回', tone: '' },
  completed: { text: '已裁决', tone: 'green' },
}
const PAPER_STATUS: Record<string, { text: string; tone: string }> = {
  preparing: { text: '组卷中/生成失败待处理', tone: 'amber' },
  draft: { text: '草稿（待核对发卷）', tone: 'blue' },
  ready: { text: '已发卷', tone: 'green' },
  answering: { text: '作答中', tone: 'blue' },
  submitted: { text: '待人工评分', tone: 'amber' },
  finalized: { text: '已裁决', tone: 'green' },
}

export default function AdminExamsPage() {
  const [applications, setApplications] = useState<Application[]>([])
  const [statusFilter, setStatusFilter] = useState('')
  const [detail, setDetail] = useState<PaperDetail | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [rejecting, setRejecting] = useState<Application | null>(null)
  const [editing, setEditing] = useState<PaperQuestion | null>(null)
  const [deciding, setDeciding] = useState(false)

  const load = useCallback(async () => {
    try {
      const params = statusFilter ? `?status=${statusFilter}` : ''
      const data = await get<{ items: Application[] }>(`/admin/exam-applications${params}`)
      setApplications(data.items)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '加载失败')
    }
  }, [statusFilter])

  useEffect(() => { void load() }, [load])

  const openPaper = async (paperId: string) => {
    try {
      setDetail(await get<PaperDetail>(`/admin/exams/${paperId}`))
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '加载试卷失败')
    }
  }

  const approve = async (app: Application) => {
    setError(''); setNotice('')
    try {
      const result = await post<{ paper: { id: string } }>(
        `/admin/exam-applications/${app.id}/approve`, { idempotency_key: crypto.randomUUID() })
      setNotice('已批准并创建试卷；AI 变式题生成任务已入队（云开启时由 worker 执行）。')
      await load()
      if (result.paper?.id) await openPaper(result.paper.id)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '批准失败')
    }
  }

  const regenerate = async () => {
    if (!detail) return
    setError('')
    try {
      await post(`/admin/exams/${detail.paper.id}/regenerate`, { idempotency_key: crypto.randomUUID() })
      setNotice('重新生成任务已入队；不会自动重发旧的未知调用。')
      await openPaper(detail.paper.id)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '重生成失败')
    }
  }

  const publish = async () => {
    if (!detail) return
    setError(''); setNotice('')
    try {
      await post(`/admin/exams/${detail.paper.id}/publish`)
      setNotice('试卷已发布冻结，学员可以开始作答。')
      await openPaper(detail.paper.id)
      await load()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '发卷失败')
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>考核申请与阅卷</h1>
          <p>审批申请、核对 AI 变式题、发卷；交卷后在此人工评分并作出最终裁决。</p>
        </div>
        <div className="row">
          <select className="select" style={{ width: 130 }} value={statusFilter}
                  onChange={e => setStatusFilter(e.target.value)}>
            <option value="">全部申请</option>
            <option value="pending">待审批</option>
            <option value="approved">已批准</option>
            <option value="rejected">已拒绝</option>
            <option value="completed">已裁决</option>
          </select>
          <button className="btn sm" onClick={() => void load()}><RefreshCw size={12} /> 刷新</button>
        </div>
      </div>

      {error && <div className="alert error" role="alert">{error}</div>}
      {notice && <div className="alert info">{notice}</div>}

      <section className="card" style={{ marginBottom: 16 }}>
        {applications.length === 0
          ? <Empty text="暂无考核申请" />
          : (
            <table className="table">
              <thead><tr><th>学员</th><th>轮次</th><th>状态</th><th>试卷</th><th>提交时间</th><th>操作</th></tr></thead>
              <tbody>
                {applications.map(app => {
                  const st = APP_STATUS[app.status] || { text: app.status, tone: '' }
                  return (
                    <tr key={app.id}>
                      <td>{app.username}</td>
                      <td>第 {app.round} 轮</td>
                      <td>
                        <Badge tone={st.tone}>{st.text}</Badge>
                        {app.status === 'rejected' && app.rejection_reason && (
                          <div className="small muted">{app.rejection_reason}</div>
                        )}
                      </td>
                      <td>
                        {app.paper
                          ? <Badge tone={(PAPER_STATUS[app.paper.status] || { tone: '' }).tone}>
                              {(PAPER_STATUS[app.paper.status] || { text: app.paper.status }).text}
                            </Badge>
                          : <span className="small muted">—</span>}
                      </td>
                      <td className="small muted">
                        {app.pending_at ? new Date(app.pending_at).toLocaleString('zh-CN') : '—'}
                      </td>
                      <td>
                        <div className="row">
                          {app.status === 'pending' && (
                            <>
                              <button className="btn sm primary" onClick={() => void approve(app)}>批准并组卷</button>
                              <button className="btn sm" onClick={() => setRejecting(app)}>拒绝</button>
                            </>
                          )}
                          {app.paper && (
                            <button className="btn sm" onClick={() => void openPaper(app.paper!.id)}>
                              查看试卷
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          )}
      </section>

      {detail && (
        <section className="card">
          <div className="row" style={{ padding: '10px 12px', borderBottom: '1px solid var(--border)' }}>
            <strong style={{ fontSize: 13 }}>试卷 {detail.paper.id.slice(0, 8)}</strong>
            <Badge tone={(PAPER_STATUS[detail.paper.status] || { tone: '' }).tone}>
              {(PAPER_STATUS[detail.paper.status] || { text: detail.paper.status }).text}
            </Badge>
            {detail.job && (
              <Badge tone={detail.job.state === 'succeeded' ? 'green' : detail.job.state === 'failed' || detail.job.state === 'needs_check' ? 'red' : 'amber'}>
                生成任务: {detail.job.state}{detail.job.error_code ? ` (${detail.job.error_code})` : ''}
              </Badge>
            )}
            <span className="small muted">paper_version v{detail.paper.paper_version}</span>
            <div className="spacer" />
            {['preparing', 'draft'].includes(detail.paper.status) && (
              <>
                <button className="btn sm" onClick={() => void regenerate()}>重新生成 AI 题</button>
                <button className="btn sm primary" disabled={detail.paper.status !== 'draft'}
                        onClick={() => void publish()}>核对无误并发卷</button>
              </>
            )}
            <button className="btn sm" onClick={() => setDetail(null)}>收起</button>
          </div>
          {detail.objective && (
            <div className="row" style={{ padding: '8px 12px', borderBottom: '1px solid var(--border)' }}>
              <strong className="small">客观题系统判分：{detail.objective.score} / {detail.objective.max_score}</strong>
              <span className="small muted">答对 {detail.objective.correct_count}/{detail.objective.total_count}</span>
              {detail.grades && (
                <span className="small muted">主观评分进度 {detail.grades.length}/4</span>
              )}
              {detail.decision && (
                <Badge tone={detail.decision.verdict === 'passed' ? 'green' : 'red'}>
                  裁决：{detail.decision.verdict === 'passed' ? '通过' : '未通过'} · 总分 {detail.decision.total_score}
                </Badge>
              )}
              {detail.paper.status === 'submitted' && !detail.decision && (
                <button className="btn sm primary" style={{ marginLeft: 'auto' }}
                        disabled={(detail.grades?.length ?? 0) < 4}
                        onClick={() => setDeciding(true)}
                        title={(detail.grades?.length ?? 0) < 4 ? '完成全部4道主观题评分后才能裁决' : ''}>
                  <CheckCircle2 size={12} /> 最终裁决
                </button>
              )}
            </div>
          )}
          {detail.questions.map(q => (
            <div className="list-row" key={q.id} style={{ alignItems: 'flex-start' }}>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div className="row small muted">
                  <Badge tone={q.origin === 'bank' ? '' : 'accent'}>
                    {q.origin === 'bank' ? '原题快照' : 'AI 变式'}
                  </Badge>
                  <Badge tone={q.type === 'single_choice' ? 'blue' : 'amber'}>
                    {q.type === 'single_choice' ? '客观' : '主观'}
                  </Badge>
                  <span>#{q.position}</span>
                  {q.category && <Badge>{q.category}</Badge>}
                </div>
                <div style={{ fontWeight: 500, marginTop: 4 }}>{q.stem}</div>
                {q.type === 'single_choice' ? (
                  <div className="small muted">
                    {(['A', 'B', 'C', 'D'] as const).map(k => (
                      <span key={k} style={{ marginRight: 10, color: q.correct_option === k ? 'var(--green)' : undefined, fontWeight: q.correct_option === k ? 600 : 400 }}>
                        {k}. {q.options?.[k]}
                      </span>
                    ))}
                    <div>解析：{q.explanation}</div>
                  </div>
                ) : (
                  <div className="small muted">
                    <div>参考要点：{q.reference_points?.map((p, i) => `${i + 1}) ${p}`).join('；')}</div>
                    <div>评分说明：{q.grading_rubric}</div>
                  </div>
                )}
                <div className="row small muted" style={{ marginTop: 4, flexWrap: 'wrap' }}>
                  {q.source_refs.map((r, i) => (
                    <span className="mono" key={i}>来源: {r.source_locator}</span>
                  ))}
                </div>
                {['submitted', 'finalized'].includes(detail.paper.status) && (
                  <LearnerAnswerBlock detail={detail} q={q}
                                      onReload={() => openPaper(detail.paper.id)}
                                      onError={setError} />
                )}
              </div>
              {q.origin === 'generated' && ['preparing', 'draft'].includes(detail.paper.status) && (
                <button className="btn sm" onClick={() => setEditing(q)}>修订</button>
              )}
            </div>
          ))}
        </section>
      )}

      {rejecting && (
        <RejectDialog app={rejecting} onClose={() => setRejecting(null)}
                      onDone={async () => { setRejecting(null); await load() }} />
      )}
      {deciding && detail && (
        <DecisionDialog paperId={detail.paper.id} paperVersion={detail.paper.paper_version}
                        gradesCount={detail.grades?.length ?? 0}
                        onClose={() => setDeciding(false)}
                        onDone={async () => { setDeciding(false); await openPaper(detail.paper.id); await load() }} />
      )}
      {editing && detail && (
        <EditQuestionDialog question={editing} paperId={detail.paper.id}
                            paperVersion={detail.paper.paper_version}
                            onClose={() => setEditing(null)}
                            onSaved={async () => { setEditing(null); await openPaper(detail.paper.id) }} />
      )}
    </div>
  )
}

function LearnerAnswerBlock({ detail, q, onReload, onError }: {
  detail: PaperDetail; q: PaperQuestion
  onReload: () => Promise<void>; onError: (msg: string) => void
}) {
  const saved = detail.answers?.find(a => a.question_id === q.id)
  const existing = detail.grades?.find(g => g.question_id === q.id)
  const [score, setScore] = useState(existing?.score ?? '')
  const [feedback, setFeedback] = useState(existing?.feedback ?? '')
  const [busy, setBusy] = useState(false)
  const editable = detail.paper.status === 'submitted' && q.type === 'subjective'

  const saveGrade = async () => {
    setBusy(true)
    try {
      await put(`/admin/exams/${detail.paper.id}/grades`, {
        grades: [{
          question_id: q.id, score: Number(score), feedback: feedback.trim(),
          expected_version: existing?.version ?? 0,
        }],
      })
      await onReload()
    } catch (e) {
      onError(e instanceof ApiError ? e.message : '评分失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="card card-pad" style={{ marginTop: 8, background: 'var(--bg-subtle)' }}>
      <div className="small">
        <strong>学员作答：</strong>
        {q.type === 'single_choice'
          ? (saved?.answer
            ? <span> 选择 {saved.answer}（正确 {q.correct_option}）
                {saved.answer === q.correct_option
                  ? <Badge tone="green">判对</Badge>
                  : <Badge tone="red">判错</Badge>}</span>
            : <span className="muted"> 未作答（按 0 分计）</span>)
          : (saved?.text_answer
            ? <div style={{ whiteSpace: 'pre-wrap', marginTop: 4 }}>{saved.text_answer}</div>
            : <span className="muted">未作答（由管理员给分）</span>)}
      </div>
      {q.type === 'subjective' && (existing || editable) && (
        <div style={{ marginTop: 8 }}>
          {existing && !editable && (
            <div className="small">
              <Badge tone="amber">得分 {existing.score}/10</Badge>
              <span style={{ marginLeft: 8 }}>评语：{existing.feedback}</span>
            </div>
          )}
          {editable && (
            <div className="stack" style={{ gap: 6 }}>
              <div className="row">
                <label className="small muted" htmlFor={`score-${q.id}`}>评分 0-10</label>
                <input id={`score-${q.id}`} type="number" min={0} max={10} step={0.5}
                       className="input" style={{ width: 90 }} value={score}
                       onChange={e => setScore(e.target.value)} />
                {existing && <Badge tone="green">已评 v{existing.version}</Badge>}
              </div>
              <textarea className="textarea" rows={2} placeholder="评语（必填）"
                        value={feedback} onChange={e => setFeedback(e.target.value)} />
              <div className="row">
                <button className="btn sm primary" disabled={busy || !score || !feedback.trim()
                    || Number(score) < 0 || Number(score) > 10}
                        onClick={() => void saveGrade()}>
                  {existing ? '更新评分' : '提交评分'}
                </button>
                <span className="small muted">人工评分不可由 AI 替代；保存后版本+1</span>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function DecisionDialog({ paperId, paperVersion, gradesCount, onClose, onDone }: {
  paperId: string; paperVersion: number; gradesCount: number
  onClose: () => void; onDone: () => Promise<void>
}) {
  const [verdict, setVerdict] = useState<'passed' | 'failed'>('passed')
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async () => {
    setBusy(true); setError('')
    try {
      await post(`/admin/exams/${paperId}/decision`, {
        expected_version: paperVersion, verdict, reason: reason.trim(),
      })
      await onDone()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '裁决失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog title="最终裁决" onClose={onClose}>
      <p className="small muted">
        人工评分已完成 {gradesCount}/4。总分不会自动发布通过结论，必须由管理员显式裁定；
        failed 裁决时间起 24 小时后学员可申请补考。裁决写入审计且不可改判。
      </p>
      {error && <div className="alert error">{error}</div>}
      <div className="field">
        <label>结论</label>
        <div className="row">
          <button className={`btn ${verdict === 'passed' ? 'primary' : ''}`}
                  onClick={() => setVerdict('passed')}>通过 passed</button>
          <button className={`btn ${verdict === 'failed' ? 'danger' : ''}`}
                  onClick={() => setVerdict('failed')}>未通过 failed</button>
        </div>
      </div>
      <div className="field">
        <label htmlFor="dec-reason">裁决原因（学员可见）</label>
        <textarea id="dec-reason" className="textarea" value={reason}
                  onChange={e => setReason(e.target.value)} />
      </div>
      <div className="dialog-actions">
        <button className="btn" onClick={onClose}>取消</button>
        <button className="btn primary" disabled={busy || reason.trim().length < 2}
                onClick={() => void submit()}>确认裁决</button>
      </div>
    </Dialog>
  )
}

function RejectDialog({ app, onClose, onDone }: {
  app: Application; onClose: () => void; onDone: () => Promise<void>
}) {
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  return (
    <Dialog title={`拒绝申请（第 ${app.round} 轮 · ${app.username}）`} onClose={onClose}>
      {error && <div className="alert error">{error}</div>}
      <p className="small muted">拒绝不等于考核未通过，不触发 24 小时补考等待；请说明理由。</p>
      <div className="field">
        <label htmlFor="rej-reason">拒绝理由</label>
        <textarea id="rej-reason" className="textarea" value={reason}
                  onChange={e => setReason(e.target.value)} />
      </div>
      <div className="dialog-actions">
        <button className="btn" onClick={onClose}>取消</button>
        <button className="btn danger" disabled={busy || reason.trim().length < 2}
                onClick={async () => {
                  setBusy(true)
                  try {
                    await post(`/admin/exam-applications/${app.id}/reject`, { reason: reason.trim() })
                    await onDone()
                  } catch (e) {
                    setError(e instanceof ApiError ? e.message : '操作失败')
                  } finally {
                    setBusy(false)
                  }
                }}>
          <XCircle size={14} /> 确认拒绝
        </button>
      </div>
    </Dialog>
  )
}

function EditQuestionDialog({ question, paperId, paperVersion, onClose, onSaved }: {
  question: PaperQuestion; paperId: string; paperVersion: number
  onClose: () => void; onSaved: () => Promise<void>
}) {
  const [stem, setStem] = useState(question.stem)
  const [rubric, setRubric] = useState(question.grading_rubric || '')
  const [points, setPoints] = useState((question.reference_points || []).join('\n'))
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const save = async () => {
    setBusy(true); setError('')
    try {
      await patch(`/admin/exams/${paperId}/questions/${question.id}`, {
        expected_version: paperVersion,
        stem,
        grading_rubric: rubric,
        reference_points: points.split('\n').map(p => p.trim()).filter(Boolean),
      })
      await onSaved()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '保存失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog title="修订 AI 变式题（发卷前）" onClose={onClose} wide>
      {error && <div className="alert error">{error}</div>}
      <div className="field">
        <label htmlFor="pq-stem">场景题干</label>
        <textarea id="pq-stem" className="textarea" value={stem} onChange={e => setStem(e.target.value)} />
      </div>
      <div className="field">
        <label htmlFor="pq-points">参考要点（每行一条）</label>
        <textarea id="pq-points" className="textarea" value={points}
                  onChange={e => setPoints(e.target.value)} />
      </div>
      <div className="field">
        <label htmlFor="pq-rubric">评分说明（0-10分）</label>
        <textarea id="pq-rubric" className="textarea" value={rubric} onChange={e => setRubric(e.target.value)} />
      </div>
      <div className="row small muted">
        <CheckCircle2 size={13} /> 来源引用保持冻结：
        {question.source_refs.map(r => <span className="mono" key={r.item_id}>{r.source_locator}</span>)}
      </div>
      <div className="dialog-actions">
        <button className="btn" onClick={onClose}>取消</button>
        <button className="btn primary" disabled={busy} onClick={() => void save()}>保存修订</button>
      </div>
    </Dialog>
  )
}
