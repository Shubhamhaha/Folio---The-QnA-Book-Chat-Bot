import { Routes, Route } from 'react-router-dom'
import Layout from './components/Layout'
import Dashboard from './pages/Dashboard'
import Account from './pages/Account'
import Discover, { DiscoverWork } from './pages/Discover'
import BookDetail from './pages/BookDetail'
import QnA from './pages/QnA'
import EbookCatalog, { ArchiveReader, EbookReader } from './pages/EbookReader'
import NotFound from './pages/NotFound'

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="books/:id" element={<BookDetail />} />
        <Route path="discover" element={<Discover />} />
        <Route path="discover/:workId" element={<DiscoverWork />} />
        <Route path="read" element={<EbookCatalog />} />
        <Route path="read/:ebookId" element={<EbookReader />} />
        <Route path="read/archive/:archiveId" element={<ArchiveReader />} />
        <Route path="account" element={<Account />} />
        <Route path="ask" element={<QnA />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  )
}
