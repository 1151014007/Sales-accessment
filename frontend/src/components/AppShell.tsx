import { NavLink, useNavigate } from 'react-router-dom'
import {
  BookOpen, Database, GraduationCap, LogOut, MessageCircleQuestion,
  PenLine, ShieldCheck, Sparkles,
} from 'lucide-react'
import { post } from '../lib/http.ts'
import { useSession } from '../lib/session.tsx'
import type { ReactNode } from 'react'

type NavEntry = { to: string; label: string; icon: ReactNode }

export default function AppShell({ children }: { children: ReactNode }) {
  const { user, clear } = useSession()
  const navigate = useNavigate()
  if (!user) return null
  const admin = user.role === 'admin'

  const learnerNav: NavEntry[] = [
    { to: '/learning', label: '学习题库', icon: <BookOpen /> },
    { to: '/exams', label: '最终考核', icon: <GraduationCap /> },
    { to: '/assistant', label: '销售助手', icon: <MessageCircleQuestion /> },
  ]
  const adminNav: NavEntry[] = [
    { to: '/admin/knowledge', label: '资料与题库', icon: <Database /> },
    { to: '/admin/exams', label: '考核申请与阅卷', icon: <PenLine /> },
    { to: '/admin/jobs', label: 'AI 任务与调用', icon: <Sparkles /> },
  ]

  const logout = async () => {
    try { await post('/auth/logout') } catch { /* 忽略登出失败 */ }
    clear()
    navigate('/login')
  }

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="sidebar-brand">
          <span className="logo"><ShieldCheck size={13} /></span>
          <span>导购培训平台</span>
        </div>
        <div className="sidebar-section">学习</div>
        {learnerNav.map(item => (
          <NavLink key={item.to} to={item.to} className={({ isActive }) => `nav-item${isActive ? ' active' : ''}`}>
            {item.icon}<span className="nav-label">{item.label}</span>
          </NavLink>
        ))}
        {admin && (
          <>
            <div className="sidebar-section">管理</div>
            {adminNav.map(item => (
              <NavLink key={item.to} to={item.to} className={({ isActive }) => `nav-item${isActive ? ' active' : ''}`}>
                {item.icon}<span className="nav-label">{item.label}</span>
              </NavLink>
            ))}
          </>
        )}
        <div className="sidebar-footer">
          <div className="row" style={{ padding: '2px 6px 8px' }}>
            <div style={{ minWidth: 0 }}>
              <div className="small" style={{ fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis' }}>
                {user.display_name || user.username}
              </div>
              <div className="small muted">{admin ? '管理员' : '学员'}</div>
            </div>
            <div className="spacer" />
            <button className="btn ghost sm" onClick={logout} aria-label="退出登录" title="退出登录">
              <LogOut size={14} />
            </button>
          </div>
        </div>
      </aside>
      <main className="main">{children}</main>
    </div>
  )
}
