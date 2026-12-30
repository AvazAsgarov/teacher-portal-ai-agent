import '@fontsource-variable/hanken-grotesk/wght.css'
import './styles/base.css'
import './styles/agent.css'
import './styles/pages.css'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { IconContext } from '@phosphor-icons/react'
import { createBrowserRouter, Link, Outlet } from 'react-router'
import { RouterProvider } from 'react-router/dom'
import { AgentProvider } from './agent/state'
import { Shell } from './components/Shell'
import { Empty } from './components/ui'
import { Attendance } from './pages/Attendance'
import { History } from './pages/History'
import { Home } from './pages/Home'
import { Journal } from './pages/Journal'
import { Scores } from './pages/Scores'
import { Substitutions } from './pages/Substitutions'
import { TimetablePage } from './pages/Timetable'

const Page = () => <div className="page"><Outlet /></div>
const Lost = () => <Empty title="Belə səhifə yoxdur"><Link to="/">Köməkçiyə qayıdın</Link></Empty>
const router = createBrowserRouter([{
  element: <AgentProvider><Shell /></AgentProvider>,
  children: [
    { path: '/', element: <Home /> },
    {
      element: <Page />,
      children: [
        { path: '/timetable', element: <TimetablePage /> },
        { path: '/attendance/:class', element: <Attendance /> },
        { path: '/scores/:class', element: <Scores /> },
        { path: '/substitutions', element: <Substitutions /> },
        { path: '/journal', element: <Journal /> },
        { path: '/history', element: <History /> },
        { path: '*', element: <Lost /> },
      ],
    },
  ],
}])

createRoot(document.getElementById('root')!).render(
  <StrictMode><IconContext value={{ size: 20 }}><RouterProvider router={router} /></IconContext></StrictMode>,
)
