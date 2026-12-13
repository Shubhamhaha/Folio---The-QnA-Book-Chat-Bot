import axios from 'axios'

const API_BASE = import.meta.env.VITE_API_URL || ''
console.log('API_BASE:', API_BASE)

const api = axios.create({
  baseURL: API_BASE,
  timeout: 60000,
  headers: { 'Content-Type': 'application/json' },
})

// Request interceptor for logging
api.interceptors.request.use((config) => {
  console.log('API Request:', config.method?.toUpperCase(), config.url)
  return config
})

// Response interceptor for error normalisation
api.interceptors.response.use(
  (res) => res,
  (err) => {
    console.error('API Error:', err.config?.url, err.message, err.response?.status)
    const message =
      err.response?.data?.detail ||
      err.response?.data?.message ||
      err.message ||
      'An unexpected error occurred'
    err.userMessage = message
    return Promise.reject(err)
  }
)

// ── Books/books ──────────────────────────────────────────────────────────────────

export const fetchBooks = (params = {}) =>
  api.get('/api/books/', { params }).then((r) => r.data)

export const fetchBook = (id) =>
  api.get(`/api/books/${id}`).then((r) => r.data)

export const fetchRecommendations = (id, limit = 5) =>
  api.get(`/api/books/${id}/recommendations`, { params: { limit } }).then((r) => r.data)

export const fetchGenres = () =>
  api.get('/api/books/genres').then((r) => r.data)

export const fetchStats = () =>
  api.get('/api/books/stats').then((r) => r.data)

export const searchDiscovery = (params, signal) =>
  api.get('/api/discover/search', { params, signal }).then((r) => r.data)

export const fetchDiscoveryWork = (workId, editionId, signal) =>
  api.get(`/api/discover/works/${workId}`, {
    params: { edition_id: editionId || undefined },
    signal,
  }).then((r) => r.data)

export const importDiscoveryEdition = (workId, editionId) =>
  api.post('/api/discover/import', { work_id: workId, edition_id: editionId }).then((r) => r.data)

export const searchEbooks = (params, signal) =>
  api.get('/api/reader/search', { params, signal }).then((r) => r.data)

export const fetchEbook = (id, signal) =>
  api.get('/api/reader/books/' + id, { signal }).then((r) => r.data)

export const fetchEbookFormats = (id, signal) =>
  api.get('/api/reader/books/' + id + '/formats', { signal }).then((r) => r.data)

export const searchArchiveEbooks = (params, signal) =>
  api.get('/api/reader/archive/search', { params, signal }).then((r) => r.data)

export const fetchArchiveEdition = (id, signal) =>
  api.get('/api/reader/archive/items/' + encodeURIComponent(id), { signal }).then((r) => r.data)

export const fetchEbookPdf = (id, signal) =>
  fetchReaderPdf('/api/reader/books/' + id + '/pdf', signal, 60_000)

export const fetchArchivePdf = (id, signal) =>
  fetchReaderPdf('/api/reader/archive/items/' + encodeURIComponent(id) + '/pdf', signal, 150_000)

async function fetchReaderPdf(path, signal, timeout) {
  try {
    const response = await api.get(path, { signal, timeout, responseType: 'blob' })
    return response.data
  } catch (error) {
    const payload = error.response?.data
    if (payload?.type?.startsWith('application/json')) {
      const detail = await payload.text().then(JSON.parse).catch(() => null)
      if (typeof detail?.detail === 'string') error.userMessage = detail.detail
    }
    throw error
  }
}

// ── Scrape ─────────────────────────────────────────────────────────────────

export const triggerScrape = (payload) =>
  api.post('/api/books/scrape', payload, { timeout: 180000 }).then((r) => r.data)

// ── Q&A ───────────────────────────────────────────────────────────────────

export const askQuestion = (payload) =>
  api.post('/api/books/ask', payload, { timeout: payload.reader_edition ? 170_000 : 60_000 }).then((r) => r.data)

const privateRequest = { withCredentials: true }
export const googleSignInUrl = `${API_BASE.replace(/\/$/, '')}/api/auth/google/start`
export const fetchSession = () => api.get('/api/auth/session', privateRequest).then(r => r.data)
export const signOut = () => api.post('/api/auth/logout', null, privateRequest)
export const fetchShelf = () => api.get('/api/me/shelf', privateRequest).then(r => r.data)
export const setShelfStatus = (bookId, status) => api.put(`/api/me/shelf/${bookId}`, { status }, privateRequest)
export const removeShelfItem = (bookId) => api.delete(`/api/me/shelf/${bookId}`, privateRequest)
export const fetchPersonalRecommendations = () => api.get('/api/me/recommendations', privateRequest).then(r => r.data)
export const setRecommendationFeedback = (bookId, action) =>
  api.put(`/api/me/recommendations/${bookId}`, { action }, privateRequest)
export const clearRecommendationFeedback = (bookId) =>
  api.delete(`/api/me/recommendations/${bookId}`, privateRequest)
export const savePreferences = (preferences) => api.put('/api/me/preferences', preferences, privateRequest).then(r => r.data)
export const fetchSearchHistory = () => api.get('/api/me/search-history', privateRequest).then(r => r.data)
export const recordSearch = (payload) => api.post('/api/me/search-history', payload, privateRequest)
export const clearSearchHistory = () => api.delete('/api/me/search-history', privateRequest)
export const fetchChats = () => api.get('/api/me/chats', privateRequest).then(r => r.data)
export const createChat = (title) => api.post('/api/me/chats', { title }, privateRequest).then(r => r.data)
export const fetchChat = (id) => api.get(`/api/me/chats/${id}`, privateRequest).then(r => r.data)
export const deleteChat = (id) => api.delete(`/api/me/chats/${id}`, privateRequest)
export const askInChat = (id, payload) =>
  api.post(`/api/me/chats/${id}/ask`, payload, { ...privateRequest, timeout: payload.reader_edition ? 170_000 : 110_000 }).then(r => r.data)

// ── Health ─────────────────────────────────────────────────────────────────

export const fetchHealth = () =>
  api.get('/api/health').then((r) => r.data)

export default api
