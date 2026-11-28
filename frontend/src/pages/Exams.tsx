import { useCallback, useEffect, useState } from 'react'
import { GraduationCap, Send } from 'lucide-react'
import { Link } from 'react-router-dom'
import { ApiError, get, post } from '../lib/http.ts'
import { Badge } from '../components/ui.tsx'

type Eligibility = {
  can_apply: boolean; reasons: string[]; registered_hours: number
  first_exam_wait_hours: number; retake_wait_hours: number
  completed: number; required: number; next_apply_at: string | null
  enrolled_bank: { id: string; name: string; number: number } | null
  active_application: { id: string; status: string; round: number } | null
  last_failed_decision_at: string | null
}
type Application = {
  id: string; round: number; status: string; rejection_reason: string
  pending_at: string | null; paper?: { id: string; status: string } | null
}

const REASON_LABEL: Record<string, string> = {
  registration_wait: '注册未满168小时',
  learning_incomplete: '绑定题库尚未全部刷完',
  no_bank: '暂无已发布题库',
  not_started: '尚未开始学习（前往学习题库开始）',
  active_application: '已有进行中的考核申请',
  retake_wait: '上次考核未通过，补考等待中（24小时后可再申请）',
}
const APP_STATUS: Record<string, { text: string; tone: string }> = {
  pending: { text: '待管理员审批', tone: 'amber' },
  approved: { text: '已批准（试卷准备中/作答中）', tone: 'blue' },
  rejected: { text: '已拒绝', tone: 'red' },
  withdrawn: { text: '已撤回', tone: '' },
  completed: { text: '已完成裁决', tone: 'green' },
}
const PAPER_STATUS: Record<string, string> = {
  preparing: '组卷中', draft: '待管理员发卷', ready: '可开始作答',
  answering: '作答中', submitted: '待人工评分', finalized: '已裁决',
}

export default function ExamsPage() {
  const [eligibility, setEligibility] = useState<Eligibility | null>(null)
  const [applications, setApplications] = useState<Application[]>([])
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try {
      const [elig, apps] = await Promise.all([
        get<Eligibility>('/exams/eligibility'),
        get<{ items: Application[] }>('/exam-applications'),
      ])
      setEligibility(elig)
      setApplications(apps.items)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '加载失败')
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const apply = async () => {
    setBusy(true); setError(''); setNotice('')
    try {
      await post('/exam-applications', { idempotency_key: crypto.randomUUID() })
      setNotice('申请已提交，等待管理员审批。')
      await load()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '申请失败')
    } finally {
      setBusy(false)
    }
  }

  const hours = eligibility?.registered_hours ?? 0
  const wait = eligibility?.first_exam_wait_hours ?? 168

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>最终考核</h1>
          <p>仅最终考核需要申请：注册满 {wait} 小时且刷完绑定题库。20 题 = 16 原题客观 + 4 AI 变式主观，管理员人工评分并作出最终裁决。</p>
        </div>
      </div>
      {error && <div className="alert error" role="alert">{error}</div>}
      {notice && <div className="alert info">{notice}</div>}

      <div className="card card-pad" style={{ maxWidth: 680, marginBottom: 16 }}>
        <div className="row" style={{ marginBottom: 10 }}>
          <GraduationCap size={16} className="muted" />
          <strong style={{ fontSize: 14 }}>申请资格（服务端实时计算）</strong>
          <div className="spacer" />
          {eligibility?.can_apply
            ? <Badge tone="green">可申请</Badge>
            : <Badge tone="amber">暂不可申请</Badge>}
        </div>
        {eligibility ? (
          <div className="stack" style={{ gap: 8 }}>
            <div className="row small">
              <span className="muted" style={{ width: 110 }}>注册时长</span>
              <span>{hours.toFixed(1)} / {wait} 小时</span>
              {hours >= wait && <Badge tone="green">已满足</Badge>}
            </div>
            <div className="row small">
              <span className="muted" style={{ width: 110 }}>学习完成</span>
              <span>{eligibility.completed} / {eligibility.required} 题</span>
              {eligibility.required > 0 && eligibility.completed >= eligibility.required && (
                <Badge tone="green">已刷完</Badge>
              )}
            </div>
            <div className="row small">
              <span className="muted" style={{ width: 110 }}>绑定题库</span>
              <span>{eligibility.enrolled_bank ? `《${eligibility.enrolled_bank.name}》` : '未绑定'}</span>
            </div>
            {eligibility.reasons.length > 0 && (
              <div className="alert warn" style={{ marginBottom: 0 }}>
                {eligibility.reasons.map(r => REASON_LABEL[r] || r).join('；')}
                {eligibility.next_apply_at && (
                  <>；最早申请时间：{new Date(eligibility.next_apply_at).toLocaleString('zh-CN')}</>
                )}
              </div>
            )}
            <div className="row" style={{ marginTop: 4 }}>
              <button className="btn primary" disabled={!eligibility.can_apply || busy}
                      onClick={() => void apply()}>
                <Send size={14} /> 申请最终考核
              </button>
              {!eligibility.can_apply && (
                <span className="small muted">满足条件后按钮自动开放</span>
              )}
            </div>
          </div>
        ) : <span className="muted small">加载中…</span>}
      </div>

      <section className="card" style={{ maxWidth: 680 }}>
        <div className="row" style={{ padding: '10px 12px', borderBottom: '1px solid var(--border)' }}>
          <strong style={{ fontSize: 13 }}>我的申请记录</strong>
        </div>
        {applications.length === 0
          ? <div className="empty small">尚无申请记录</div>
          : applications.map(app => {
            const st = APP_STATUS[app.status] || { text: app.status, tone: '' }
            return (
              <div className="list-row" key={app.id}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div className="row">
                    <strong className="small">第 {app.round} 轮</strong>
                    <Badge tone={st.tone}>{st.text}</Badge>
                    {app.paper && <Badge>{PAPER_STATUS[app.paper.status] || app.paper.status}</Badge>}
                  </div>
                  {app.status === 'rejected' && app.rejection_reason && (
                    <div className="small muted">拒绝理由：{app.rejection_reason}</div>
                  )}
                  <div className="small muted">
                    提交时间：{app.pending_at ? new Date(app.pending_at).toLocaleString('zh-CN') : '—'}
                  </div>
                </div>
                {app.paper && ['ready', 'answering', 'submitted', 'finalized'].includes(app.paper.status) && (
                  <Link className="btn sm primary" to={`/exams/${app.paper.id}`}>
                    {app.paper.status === 'ready' || app.paper.status === 'answering' ? '进入试卷' : '查看结果'}
                  </Link>
                )}
              </div>
            )
          })}
      </section>
    </div>
  )
}
