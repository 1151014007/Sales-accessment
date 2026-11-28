import { useCallback, useEffect, useMemo, useState } from 'react'
import { AlertTriangle, ArrowRight, BookOpen, CheckCircle2, RotateCcw, XCircle } from 'lucide-react'
import { ApiError, get, post } from '../lib/http.ts'
import { Badge, Empty, Progress } from '../components/ui.tsx'

type Bank = { id: string; number: number; name: string; question_count: number; status: string }
type ProgressQuestion = {
  question_id: string; stem: string; answered: boolean
  options: Record<string, string>; category: string; difficulty: string
  selected_option: string | null; is_correct: boolean | null; attempt_count: number
}
type ProgressData = {
  enrollment_id: string | null; completed_count: number; required_count: number
  bank: Bank | null; questions: ProgressQuestion[]
}
type Eligibility = {
  can_apply: boolean; reasons: string[]; registered_hours: number
  first_exam_wait_hours: number; completed: number; required: number
  next_apply_at: string | null; enrolled_bank: Bank | null
}
type Feedback = {
  question_id: string; is_correct: boolean; correct_option: string; explanation: string
  progress: { completed_count: number; required_count: number }
}
type BankQuestion = {
  id: string; stem: string; options: Record<string, string>; correct_option: string
  explanation: string; category: string; difficulty: string
}
type WrongItem = {
  question_id: string; stem: string; options: Record<string, string>; category: string
  selected_option: string; correct_option: string; explanation: string; attempt_count: number
}

const REASON_LABEL: Record<string, string> = {
  registration_wait: '注册未满168小时',
  learning_incomplete: '绑定题库尚未全部刷完',
  no_bank: '暂无已发布题库',
  not_started: '尚未开始学习',
  active_application: '已有进行中的考核申请',
  retake_wait: '未通过补考等待中',
}

export default function LearningPage() {
  const [tab, setTab] = useState<'practice' | 'browse' | 'wrong'>('practice')
  const [progress, setProgress] = useState<ProgressData | null>(null)
  const [eligibility, setEligibility] = useState<Eligibility | null>(null)
  const [error, setError] = useState('')
  const [noBank, setNoBank] = useState(false)

  const reload = useCallback(async () => {
    try {
      const [prog, elig] = await Promise.all([
        get<ProgressData>('/learning/progress').catch(() => null),
        get<Eligibility>('/exams/eligibility'),
      ])
      setEligibility(elig)
      if (prog) {
        setProgress(prog)
        setNoBank(false)
      }
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '加载失败')
    }
  }, [])

  useEffect(() => {
    post('/learning/start').then(reload).catch(async e => {
      if (e instanceof ApiError && e.code === 'no_bank') {
        setNoBank(true)
        try { setEligibility(await get<Eligibility>('/exams/eligibility')) } catch { /* 忽略 */ }
      } else {
        setError(e instanceof ApiError ? e.message : '加载失败')
      }
    })
  }, [reload])

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>学习题库</h1>
          <p>自由学习，无需申请；每题作答后立即显示正误、答案与解析，答错也计入完成。</p>
        </div>
      </div>
      {error && <div className="alert error" role="alert">{error}</div>}
      {noBank && (
        <div className="alert warn">
          管理员尚未发布题库。资料导入并发布后即可开始学习；AI 问答不受影响。
        </div>
      )}

      <StatusCards progress={progress} eligibility={eligibility} />

      <div className="login-tabs" style={{ maxWidth: 320, margin: '14px 0' }}>
        <button className={tab === 'practice' ? 'on' : ''} onClick={() => setTab('practice')}>逐题练习</button>
        <button className={tab === 'browse' ? 'on' : ''} onClick={() => setTab('browse')}>浏览题库</button>
        <button className={tab === 'wrong' ? 'on' : ''} onClick={() => setTab('wrong')}>错题本</button>
      </div>

      {tab === 'practice' && <PracticePanel progress={progress} onChanged={reload} setError={setError} />}
      {tab === 'browse' && <BrowsePanel setError={setError} />}
      {tab === 'wrong' && <WrongPanel onChanged={reload} setError={setError} />}
    </div>
  )
}

function StatusCards({ progress, eligibility }: { progress: ProgressData | null; eligibility: Eligibility | null }) {
  const hours = eligibility?.registered_hours ?? 0
  const wait = eligibility?.first_exam_wait_hours ?? 168
  const waitDone = hours >= wait
  const remain = Math.max(0, wait - hours)
  return (
    <div className="grid-2" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))' }}>
      <div className="card card-pad">
        <div className="row" style={{ marginBottom: 6 }}>
          <BookOpen size={15} className="muted" />
          <strong style={{ fontSize: 13 }}>学习进度（绑定题库）</strong>
        </div>
        {progress?.bank
          ? (
            <>
              <div className="small muted" style={{ marginBottom: 6 }}>
                《{progress.bank.name}》· 重复刷题不重复累计
              </div>
              <Progress value={progress.completed_count} max={progress.required_count} />
            </>
          )
          : <div className="small muted">尚未绑定题库</div>}
      </div>
      <div className="card card-pad">
        <div className="row" style={{ marginBottom: 6 }}>
          <AlertTriangle size={15} className="muted" />
          <strong style={{ fontSize: 13 }}>注册等待</strong>
        </div>
        {waitDone
          ? <Badge tone="green">已注册满 {wait} 小时</Badge>
          : <span className="small">还需约 {Math.ceil(remain)} 小时（{hours.toFixed(1)}/{wait}h）</span>}
      </div>
      <div className="card card-pad">
        <div className="row" style={{ marginBottom: 6 }}>
          <CheckCircle2 size={15} className="muted" />
          <strong style={{ fontSize: 13 }}>最终考核资格</strong>
        </div>
        {eligibility?.can_apply
          ? <Badge tone="green">可申请最终考核</Badge>
          : (
            <div className="stack" style={{ gap: 4 }}>
              {(eligibility?.reasons || ['loading']).map(r => (
                <span className="small muted" key={r}>{REASON_LABEL[r] || r}</span>
              ))}
              {eligibility?.next_apply_at && (
                <span className="small">
                  最早申请时间：{new Date(eligibility.next_apply_at).toLocaleString('zh-CN')}
                </span>
              )}
            </div>
          )}
      </div>
    </div>
  )
}

function PracticePanel({ progress, onChanged, setError }: {
  progress: ProgressData | null; onChanged: () => Promise<void>; setError: (s: string) => void
}) {
  const questions = progress?.questions ?? []
  // 反馈展示期间锁定当前题；点击“下一题”后再跳到首个未答题（刷新断点可恢复）
  const [lockedId, setLockedId] = useState<string | null>(null)
  const currentIndex = useMemo(() => {
    if (lockedId) {
      const locked = questions.findIndex(q => q.question_id === lockedId)
      if (locked >= 0) return locked
    }
    const idx = questions.findIndex(q => !q.answered)
    return idx === -1 ? questions.length : idx
  }, [questions, lockedId])
  const [feedback, setFeedback] = useState<Feedback | null>(null)
  const [busy, setBusy] = useState(false)

  const current = questions[currentIndex]

  useEffect(() => {
    setFeedback(null)
  }, [current?.question_id])

  if (!progress?.bank) return <div className="card card-pad muted">尚无绑定题库。</div>
  if (questions.length === 0) return <div className="card"><Empty text="题库还没有题目" /></div>

  const submit = async (option: string) => {
    if (!current || busy || feedback) return
    setBusy(true)
    try {
      const result = await post<Feedback>(`/learning/questions/${current.question_id}/answer`, {
        selected_option: option,
        idempotency_key: crypto.randomUUID(),
      })
      setLockedId(current.question_id)
      setFeedback(result)
      await onChanged()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '提交失败')
    } finally {
      setBusy(false)
    }
  }

  if (!current) {
    return (
      <div className="card">
        <Empty text="绑定题库已全部刷完，可在错题本重练或等待管理员发布新版题库。">
          <Badge tone="green">完成 {progress.completed_count}/{progress.required_count}</Badge>
        </Empty>
      </div>
    )
  }

  return (
    <div className="card card-pad" style={{ maxWidth: 760 }}>
      <div className="row" style={{ marginBottom: 10 }}>
        <Badge tone="blue">第 {currentIndex + 1} 题 / 共 {questions.length} 题</Badge>
        <span className="small muted">已刷完 {progress.completed_count}/{progress.required_count}（不同题目计一次）</span>
        <div className="spacer" />
        {current.category && <Badge>{current.category}</Badge>}
      </div>
      <h3 style={{ marginBottom: 12, lineHeight: 1.6 }}>{current.stem}</h3>
      <div className="stack" style={{ gap: 8 }}>
        {(['A', 'B', 'C', 'D'] as const).map(key => {
          const chosen = feedback && current && feedback.question_id === current.question_id
          const isAnswer = feedback?.correct_option === key
          let style: React.CSSProperties = { textAlign: 'left', padding: '9px 12px', justifyContent: 'flex-start' }
          if (chosen) {
            if (isAnswer) style = { ...style, borderColor: 'var(--green)', background: 'var(--green-soft)' }
            else if (feedback && !feedback.is_correct) style = { ...style, borderColor: 'var(--red)', background: 'var(--red-soft)' }
          }
          return (
            <button key={key} className="btn" style={style} disabled={busy || !!feedback}
                    onClick={() => void submit(key)}>
              <strong style={{ marginRight: 8 }}>{key}</strong>
              {current.options?.[key] ?? '…'}
            </button>
          )
        })}
      </div>
      {feedback && (
        <div className="card card-pad" style={{ marginTop: 14, background: 'var(--bg-subtle)' }}
             role="status" aria-live="polite">
          <div className="row" style={{ marginBottom: 6 }}>
            {feedback.is_correct
              ? <><CheckCircle2 size={16} color="var(--green)" /><strong style={{ color: 'var(--green)' }}>回答正确</strong></>
              : <><XCircle size={16} color="var(--red)" /><strong style={{ color: 'var(--red)' }}>回答错误（已计入学习完成）</strong></>}
            <Badge tone="green">正确答案 {feedback.correct_option}</Badge>
          </div>
          <div className="small" style={{ whiteSpace: 'pre-wrap' }}>解析：{feedback.explanation}</div>
          <div className="row" style={{ marginTop: 10 }}>
            <div className="spacer" />
            <button className="btn primary" onClick={() => { setLockedId(null); setFeedback(null) }}>
              下一题 <ArrowRight size={14} />
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

function BrowsePanel({ setError }: { setError: (s: string) => void }) {
  const [banks, setBanks] = useState<Bank[]>([])
  const [bankId, setBankId] = useState('')
  const [questions, setQuestions] = useState<BankQuestion[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)

  useEffect(() => {
    get<{ items: Bank[] }>('/banks').then(d => {
      setBanks(d.items)
      if (d.items.length > 0) setBankId(bankId => bankId || d.items[0].id)
    }).catch(e => setError(e instanceof ApiError ? e.message : '加载失败'))
  }, [setError])

  useEffect(() => {
    if (!bankId) return
    get<{ items: BankQuestion[]; total: number }>(`/banks/${bankId}/questions?page=${page}&page_size=10`)
      .then(d => { setQuestions(d.items); setTotal(d.total) })
      .catch(e => setError(e instanceof ApiError ? e.message : '加载失败'))
  }, [bankId, page, setError])

  return (
    <div className="stack">
      <div className="row">
        <select className="select" style={{ maxWidth: 320 }} value={bankId}
                onChange={e => { setBankId(e.target.value); setPage(1) }}>
          {banks.map(b => <option key={b.id} value={b.id}>《{b.name}》（{b.question_count} 题）</option>)}
        </select>
        <span className="small muted">自由浏览全部已发布题库，含答案与解析</span>
      </div>
      {questions.length === 0
        ? <div className="card"><Empty text="该题库暂无题目" /></div>
        : questions.map((q, i) => (
          <div className="card card-pad" key={q.id}>
            <div className="row" style={{ marginBottom: 6 }}>
              <strong style={{ fontSize: 13 }}>{(page - 1) * 10 + i + 1}. {q.stem}</strong>
              <div className="spacer" />
              {q.category && <Badge>{q.category}</Badge>}
              <Badge tone="blue">{q.difficulty}</Badge>
            </div>
            <div className="small" style={{ lineHeight: 1.9 }}>
              {(['A', 'B', 'C', 'D'] as const).map(k => (
                <div key={k} style={{ color: q.correct_option === k ? 'var(--green)' : undefined,
                                      fontWeight: q.correct_option === k ? 600 : 400 }}>
                  {k}. {q.options?.[k]}
                </div>
              ))}
            </div>
            <div className="small muted" style={{ marginTop: 6 }}>解析：{q.explanation}</div>
          </div>
        ))}
      {total > 10 && (
        <div className="row" style={{ justifyContent: 'center', gap: 8 }}>
          <button className="btn sm" disabled={page <= 1} onClick={() => setPage(p => p - 1)}>上一页</button>
          <span className="small muted">第 {page} 页 / 共 {Math.ceil(total / 10)} 页</span>
          <button className="btn sm" disabled={page * 10 >= total} onClick={() => setPage(p => p + 1)}>下一页</button>
        </div>
      )}
    </div>
  )
}

function WrongPanel({ onChanged, setError }: { onChanged: () => Promise<void>; setError: (s: string) => void }) {
  const [items, setItems] = useState<WrongItem[]>([])
  const [total, setTotal] = useState(0)
  const [retryId, setRetryId] = useState<string | null>(null)
  const [feedback, setFeedback] = useState<Feedback | null>(null)

  const load = useCallback(async () => {
    const data = await get<{ items: WrongItem[]; total: number }>('/learning/wrong-questions')
    setItems(data.items)
    setTotal(data.total)
  }, [])

  useEffect(() => { load().catch(e => setError(e instanceof ApiError ? e.message : '加载失败')) }, [load, setError])

  const retry = async (item: WrongItem, option: string) => {
    try {
      const result = await post<Feedback>(`/learning/questions/${item.question_id}/answer`, {
        selected_option: option, idempotency_key: crypto.randomUUID(),
      })
      setFeedback(result)
      await Promise.all([load(), onChanged()])
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '提交失败')
    }
  }

  return (
    <div className="stack">
      <div className="row">
        <RotateCcw size={15} className="muted" />
        <span className="small muted">按最后一次作答状态筛选（共 {total} 题）；重练做对即移出错题本，不增加学习总数。</span>
      </div>
      {items.length === 0
        ? <div className="card"><Empty text="没有错题，继续保持" /></div>
        : items.map(item => (
          <div className="card card-pad" key={item.question_id}>
            <div className="row" style={{ marginBottom: 6 }}>
              <strong style={{ fontSize: 13 }}>{item.stem}</strong>
              <div className="spacer" />
              <Badge tone="red">上次选 {item.selected_option}</Badge>
              <Badge tone="green">正确 {item.correct_option}</Badge>
              <span className="small muted">已练 {item.attempt_count} 次</span>
            </div>
            <div className="small" style={{ lineHeight: 1.9 }}>
              {(['A', 'B', 'C', 'D'] as const).map(k => (
                <div key={k} style={{ color: item.correct_option === k ? 'var(--green)' : undefined }}>
                  {k}. {item.options?.[k]}
                </div>
              ))}
            </div>
            <div className="small muted" style={{ marginTop: 6 }}>解析：{item.explanation}</div>
            <div className="row" style={{ marginTop: 8 }}>
              <button className="btn sm" onClick={() => { setRetryId(item.question_id); setFeedback(null) }}>
                重练
              </button>
              {retryId === item.question_id && (
                <div className="row">
                  {(['A', 'B', 'C', 'D'] as const).map(k => (
                    <button key={k} className="btn sm" onClick={() => void retry(item, k)}>{k}</button>
                  ))}
                </div>
              )}
              {feedback && retryId === item.question_id && (
                <Badge tone={feedback.is_correct ? 'green' : 'red'}>
                  {feedback.is_correct ? '重练正确，已移出错题本' : `仍错误，正确答案 ${feedback.correct_option}`}
                </Badge>
              )}
            </div>
          </div>
        ))}
    </div>
  )
}
