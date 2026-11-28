import { Navigate, Route, Routes } from 'react-router-dom'
import AppShell from './components/AppShell.tsx'
import { useSession } from './lib/session.tsx'
import LoginPage from './pages/LoginPage.tsx'
import LearningPage from './pages/Learning.tsx'
import ExamsPage from './pages/Exams.tsx'
import ExamTakingPage from './pages/ExamTaking.tsx'
import AssistantPage from './pages/Assistant.tsx'
import AdminKnowledgePage from './pages/AdminKnowledge.tsx'
import AdminExamsPage from './pages/AdminExams.tsx'
import AdminJobsPage from './pages/AdminJobs.tsx'

function Protected({ admin, children }: { admin?: boolean; children: React.ReactNode }) {
  const { user, loading } = useSession()
  if (loading) return <div className="page"><span className="muted">加载中…</span></div>
  if (!user) return <Navigate to="/login" replace />
  if (admin && user.role !== 'admin') return <Navigate to="/learning" replace />
  return <AppShell>{children}</AppShell>
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/learning" element={<Protected><LearningPage /></Protected>} />
      <Route path="/exams" element={<Protected><ExamsPage /></Protected>} />
      <Route path="/exams/:paperId" element={<Protected><ExamTakingPage /></Protected>} />
      <Route path="/assistant" element={<Protected><AssistantPage /></Protected>} />
      <Route path="/admin/knowledge" element={<Protected admin><AdminKnowledgePage /></Protected>} />
      <Route path="/admin/exams" element={<Protected admin><AdminExamsPage /></Protected>} />
      <Route path="/admin/jobs" element={<Protected admin><AdminJobsPage /></Protected>} />
      <Route path="*" element={<Navigate to="/learning" replace />} />
    </Routes>
  )
}
