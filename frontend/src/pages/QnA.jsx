import { useState, useRef, useEffect, useId } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Send, Sparkles, BookOpen, ChevronDown, X, RotateCcw, User, Bot
} from 'lucide-react'
import { askInChat, askQuestion, createChat, fetchChat } from '../utils/api'
import { accountError, accountKey, useSession } from '../utils/account'
import toast from 'react-hot-toast'

const SAMPLE_QUESTIONS = [
  'Which books have the highest catalog ratings?',
  'Recommend a mystery book with dark themes',
  'What are some books about adventure and exploration?',
  'Which books are suitable for beginners?',
  'Tell me about books with themes of love and loss',
]

export default function QnA() {
  const [searchParams, setSearchParams] = useSearchParams()
  const session = useSession()
  const user = session.data?.user
  const chatId = searchParams.get('chat')
  const editionKey = ['provider', 'edition', 'format'].map(key => searchParams.get(key) || '').join(':')
  return <ChatPanel key={`${user?.id || 'guest'}:${chatId || ''}:${searchParams.get('book_id') || ''}:${editionKey}`}
    user={user} sessionPending={session.isPending} chatId={chatId} searchParams={searchParams} setSearchParams={setSearchParams} />
}

function assistantMessage(data) {
  return {
    role: 'assistant', content: data.answer, sources: data.sources, model: data.model_used,
    bookOptions: data.book_options, optionsFormat: data.options_format,
    evidenceNote: data.evidence_note || (data.sources?.length && !data.reader_edition
      && !data.sources.some(source => source.source_kind === 'wikipedia') ? 'Based on catalog information.' : ''),
  }
}

function ChatPanel({ user, sessionPending, chatId, searchParams, setSearchParams }) {
  const prefilledBookId = searchParams.get('book_id')
  const prefilledTitle = searchParams.get('title')
  const editionId = searchParams.get('edition')
  const provider = searchParams.get('provider')
  const format = searchParams.get('format')

  const [draftMessages, setMessages] = useState([])
  const [input, setInput] = useState('')
  const [bookFilter, setBookFilter] = useState(prefilledBookId || '')
  const [scopeChoice, setScopeChoice] = useState('')
  const [sourceMode, setSourceMode] = useState('auto')
  const useWikipedia = sourceMode === 'wikipedia'
  const bottomRef = useRef(null)
  const pendingChat = useRef(null)
  const pendingTurn = useRef(null)
  const sending = useRef(false)
  const client = useQueryClient()
  const chat = useQuery({
    queryKey: accountKey(user, 'chat', chatId),
    queryFn: () => fetchChat(chatId),
    enabled: !!user && !!chatId,
    retry: false,
  })
  const lastResponse = chat.data?.turns?.at(-1)?.response
  const readerEdition = editionId && ['archive', 'gutenberg'].includes(provider) && ['pdf', 'text'].includes(format)
    ? { id: editionId, provider, format }
    : lastResponse?.reader_edition
  const readerTitle = lastResponse?.reader_title || (editionId && prefilledTitle) || 'Selected ebook'
  const messages = [
    ...(chat.data?.turns || []).flatMap(turn => [
      { role: 'user', content: turn.response.question },
      assistantMessage(turn.response),
    ]),
    ...draftMessages,
  ]
  const chatBlocked = !!chatId && (!user || chat.isPending || chat.isError)
  const searchScope = scopeChoice || chat.data?.scope || 'library'

  const mutation = useMutation({
    mutationFn: async (payload) => {
      if (!user) return { response: await askQuestion(payload) }
      if (!chatId && !pendingChat.current) {
        pendingChat.current = await createChat(payload.question.slice(0, 100))
      }
      const threadId = chatId || pendingChat.current.id
      return { threadId, turn: await askInChat(threadId, payload) }
    },
    onSuccess: ({ response, turn, threadId }) => {
      pendingTurn.current = null
      if (!turn) {
        setMessages(previous => [...previous, assistantMessage(response)])
        return
      }
      client.setQueryData(accountKey(user, 'chat', threadId), (previous) => ({
        ...(previous || pendingChat.current),
        updated_at: turn.created_at,
        turns: [...(previous?.turns || []).filter(item => item.id !== turn.id), turn].slice(-100),
        scope: turn.scope,
        page_limit: turn.page_limit,
      }))
      client.invalidateQueries({ queryKey: accountKey(user, 'chats') })
      if (turn.response.shelf_saved) {
        client.invalidateQueries({ queryKey: accountKey(user, 'shelf') })
        client.invalidateQueries({ queryKey: accountKey(user, 'recommendations') })
        client.invalidateQueries({ queryKey: ['books'] })
      }
      setMessages([])
      setScopeChoice('')
      if (!chatId) {
        const params = new URLSearchParams(searchParams)
        params.set('chat', threadId)
        setSearchParams(params, { replace: true })
      }
    },
    onError: (err, payload) => {
      toast.error(accountError(err))
      setInput(payload.question)
      setMessages(previous => previous.slice(0, -1))
    },
    onSettled: () => { sending.current = false },
  })

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages.length, mutation.isPending])

  const handleSend = (question = input, includeSpoilers = false) => {
    const q = question.trim()
    if (q.length < 3 || sending.current || chatBlocked || sessionPending) return
    if (user && (pendingTurn.current?.question !== q || pendingTurn.current?.bookId !== bookFilter
      || pendingTurn.current?.scope !== scopeChoice || pendingTurn.current?.includeSpoilers !== includeSpoilers
      || pendingTurn.current?.sourceMode !== sourceMode)) {
      pendingTurn.current = {
        id: crypto.randomUUID(), question: q, bookId: bookFilter, scope: scopeChoice, includeSpoilers, sourceMode,
      }
    }
    sending.current = true
    setMessages((prev) => [...prev, { role: 'user', content: q }])
    setInput('')
    mutation.mutate({
      question: q, book_id: readerEdition ? undefined : (bookFilter || undefined), turn_id: pendingTurn.current?.id,
      reader_edition: readerEdition || undefined,
      include_spoilers: readerEdition ? includeSpoilers : undefined,
      source_mode: sourceMode,
      scope: user && !readerEdition && !useWikipedia ? (scopeChoice || undefined) : undefined,
    })
  }

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      handleSend()
    }
  }

  return (
    <div className="h-screen flex flex-col">
      {/* Header */}
      <header className="shrink-0 border-b border-ink-100 px-8 py-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-display text-xl text-ink-900">Ask the Library</h1>
          <p className="text-ink-500 text-xs mt-0.5">{readerEdition ? 'Answers from the selected edition' : 'Answers from your library and selected ebooks'}</p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2 text-xs text-ink-600">
            Answer source
            <select className="input-field w-auto py-1.5" value={sourceMode} disabled={mutation.isPending}
              onChange={event => setSourceMode(event.target.value)}>
              <option value="auto">Auto</option>
              <option value="folio">Folio only</option>
              <option value="wikipedia">Wikipedia</option>
            </select>
          </label>
          {/* Book filter indicator */}
          {prefilledTitle && bookFilter && (
            <div className="flex items-center gap-2 px-3 py-1.5 bg-ink-100 rounded-sm text-sm">
              <BookOpen size={12} className="text-ink-500" />
              <span className="text-ink-700 text-xs font-body truncate max-w-[160px]">{prefilledTitle}</span>
              <button
                onClick={() => setBookFilter('')}
                className="text-ink-400 hover:text-ink-700 transition-colors"
              >
                <X size={12} />
              </button>
            </div>
          )}
          {readerEdition && <span className="tag" title={readerTitle}>{readerTitle} · {readerEdition.format === 'pdf' ? 'PDF' : 'Ebook text'}</span>}
          {!readerEdition && prefilledTitle && bookFilter && (
            <Link to={'/read?' + new URLSearchParams({ title: prefilledTitle })} className="btn-secondary text-xs">
              Find an ebook to ask about
            </Link>
          )}
          {user ? (
            <>
              {!bookFilter && !readerEdition && !useWikipedia && (
                <label className="flex items-center gap-2 text-xs text-ink-600">
                  Search in
                  <select className="input-field w-auto py-1.5" value={searchScope} disabled={mutation.isPending}
                    onChange={event => setScopeChoice(event.target.value)}>
                    <option value="library">Folio Library</option>
                    <option value="discover">Open Library</option>
                  </select>
                </label>
              )}
              {chat.data?.page_limit != null && (
                <span className="text-xs text-ink-600">Up to {chat.data.page_limit} pages</span>
              )}
              {chatId && <Link to="/ask" className="btn-secondary text-xs">New chat</Link>}
              <Link to="/account?section=chats" className="btn-secondary text-xs">Saved chats</Link>
            </>
          ) : messages.length > 0 && (
            <button
              onClick={() => setMessages([])}
              className="btn-secondary text-xs gap-1.5"
            >
              <RotateCcw size={12} />
              Clear chat
            </button>
          )}
        </div>
      </header>

      {/* Chat area */}
      <div className="flex-1 overflow-y-auto px-8 py-6 space-y-6">
        {chatId && !user && !sessionPending && (
          <p className="text-sm text-ink-600"><Link to="/account" className="underline">Sign in</Link> to open your saved chat.</p>
        )}
        {chat.error && <p className="text-sm text-red-700" role="alert">{accountError(chat.error)}</p>}
        {chatId && user && chat.isPending && <p role="status" className="text-sm text-ink-600">Loading your chat…</p>}
        {/* Empty / welcome state */}
        {messages.length === 0 && !chatBlocked && (
          <div className="flex flex-col items-center justify-center h-full pb-8 animate-fade-in">
            <div className="w-14 h-14 bg-ink-100 rounded-full flex items-center justify-center mb-4">
              <Sparkles size={22} className="text-ink-500" />
            </div>
            <h2 className="font-display text-2xl text-ink-800 mb-2">What would you like to know?</h2>
            <p className="text-ink-500 text-sm text-center max-w-sm mb-8">
              {useWikipedia ? 'Ask for background on an author, literary movement, or historical period. Folio will search English Wikipedia.'
                : sourceMode === 'auto' ? 'Folio uses Wikipedia for background questions and its book sources for story questions.'
                : readerEdition ? 'Folio will cite passages from the selected edition.'
                : 'Ask about books in your library. Folio will show which sources support the answer.'}
            </p>
            {/* Sample questions */}
            <div className="flex flex-col gap-2 w-full max-w-md">
              {(useWikipedia ? ['What is literary Romanticism?'] : readerEdition
                ? ['Summarize the whole book (includes spoilers)'] : SAMPLE_QUESTIONS).map((q) => (
                <button
                  key={q}
                  onClick={() => handleSend(q, Boolean(readerEdition && !useWikipedia))}
                  className="text-left px-4 py-2.5 border border-ink-200 rounded-sm text-sm text-ink-600 hover:bg-ink-50 hover:border-ink-300 hover:text-ink-900 transition-all font-body"
                >
                  {q}
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Messages */}
        {messages.map((msg, i) => (
          <MessageBubble key={i} message={msg} />
        ))}

        {/* Thinking indicator */}
        {mutation.isPending && (
          <div className="flex items-start gap-3 animate-fade-in">
            <div className="w-7 h-7 rounded-full bg-ink-800 flex items-center justify-center shrink-0 mt-0.5">
              <Bot size={13} className="text-parchment" />
            </div>
            <div className="card px-4 py-3">
              <div className="flex gap-1.5 items-center">
                <span className="w-1.5 h-1.5 rounded-full bg-ink-400 animate-bounce" style={{ animationDelay: '0ms' }} />
                <span className="w-1.5 h-1.5 rounded-full bg-ink-400 animate-bounce" style={{ animationDelay: '150ms' }} />
                <span className="w-1.5 h-1.5 rounded-full bg-ink-400 animate-bounce" style={{ animationDelay: '300ms' }} />
                <span className="text-ink-400 text-xs ml-1 font-mono">
                  {useWikipedia ? 'Searching Wikipedia…' : sourceMode === 'auto' ? 'Checking sources…'
                    : readerEdition ? 'Reading the selected edition…' : 'Searching library…'}
                </span>
              </div>
            </div>
          </div>
        )}

        <div ref={bottomRef} />
      </div>

      {/* Input */}
      <div className="shrink-0 border-t border-ink-100 px-8 py-4 bg-parchment/95 backdrop-blur-sm">
        <div className="max-w-3xl mx-auto">
          <div className="flex gap-3 items-end">
            <div className="flex-1 relative">
              <textarea
                rows={1}
                maxLength={500}
                value={input}
                onChange={(e) => {
                  setInput(e.target.value)
                  // Auto-resize
                  e.target.style.height = 'auto'
                  e.target.style.height = Math.min(e.target.scrollHeight, 120) + 'px'
                }}
                onKeyDown={handleKeyDown}
                placeholder={useWikipedia ? 'Ask Wikipedia for background…' : readerEdition ? 'Ask about this edition…' : bookFilter ? `Ask about "${prefilledTitle}"…` : (
                  searchScope === 'discover' ? 'Find a title, author, or subject in Open Library…' : 'Ask about any book in the library…'
                )}
                className="input-field resize-none overflow-hidden pr-10 min-h-[42px]"
                style={{ lineHeight: '1.5' }}
              />
            </div>
            <button
              onClick={() => handleSend()}
              disabled={input.trim().length < 3 || mutation.isPending || chatBlocked || sessionPending}
              className="btn-primary p-2.5 shrink-0 disabled:opacity-40"
            >
              <Send size={15} />
            </button>
          </div>
          <p className="text-ink-400 text-[11px] font-mono mt-1.5 text-center">
            Press Enter to send · Shift+Enter for new line
          </p>
        </div>
      </div>
    </div>
  )
}

function MessageBubble({ message }) {
  const [showSources, setShowSources] = useState(false)
  const [activeCitation, setActiveCitation] = useState(null)
  const citationGroup = useId()
  const isUser = message.role === 'user'
  const sourceIds = new Set(message.sources?.map(source => source.citation_id))

  useEffect(() => {
    if (showSources && activeCitation) {
      document.getElementById(`${citationGroup}-${activeCitation}`)?.focus()
    }
  }, [activeCitation, citationGroup, showSources])

  function toggleSources() {
    setActiveCitation(null)
    setShowSources(show => !show)
  }

  return (
    <div className={`flex items-start gap-3 animate-slide-up ${isUser ? 'flex-row-reverse' : ''}`}>
      {/* Avatar */}
      <div
        className={`w-7 h-7 rounded-full flex items-center justify-center shrink-0 mt-0.5 ${
          isUser ? 'bg-ink-200' : 'bg-ink-800'
        }`}
      >
        {isUser
          ? <User size={13} className="text-ink-700" />
          : <Bot size={13} className="text-parchment" />
        }
      </div>

      {/* Bubble */}
      <div className={`max-w-2xl space-y-2 ${isUser ? 'items-end' : 'items-start'} flex flex-col`}>
        <div
          className={`px-4 py-3 rounded-sm text-sm leading-relaxed whitespace-pre-wrap break-words ${
            isUser
              ? 'bg-ink-800 text-parchment font-body'
              : `card prose-ink ${message.isError ? 'border-red-200' : ''}`
          }`}
        >
          {isUser ? message.content : message.content.split(/(\[\d+\])/).map((part, index) => {
            const id = part.match(/^\[(\d+)\]$/)?.[1]
            if (!id || !sourceIds.has(id)) return part
            return (
              <button key={index} type="button" className="mx-0.5 rounded-sm bg-ink-100 px-1 text-xs text-ink-700"
                aria-label={`Show source ${id}`} onClick={() => {
                  setActiveCitation(id)
                  setShowSources(true)
                }}>
                {part}
              </button>
            )
          })}
        </div>

        {!isUser && message.evidenceNote && <p className="text-xs text-ink-600">{message.evidenceNote}</p>}
        {message.bookOptions?.length > 0 && <BookOptions options={message.bookOptions} format={message.optionsFormat} />}

        {/* Sources */}
        {!isUser && message.sources?.length > 0 && (
          <div className="w-full">
            <button
              onClick={toggleSources}
              aria-expanded={showSources}
              className="flex items-center gap-1.5 text-ink-400 hover:text-ink-700 text-[11px] font-mono transition-colors"
            >
              <BookOpen size={10} />
              {message.sources.length} source{message.sources.length > 1 ? 's' : ''}
              <ChevronDown size={10} className={`transition-transform ${showSources ? 'rotate-180' : ''}`} />
            </button>

            {showSources && (
              <div className="mt-2 space-y-2 animate-fade-in">
                {message.sources.map((src, i) => (
                  <div key={src.citation_id || i} id={`${citationGroup}-${src.citation_id || i}`}
                    tabIndex={-1} className="card px-3 py-2.5 border-l-2 border-ink-300">
                    {src.source_kind === 'wikipedia' ? (
                      <a href={src.source_url} target="_blank" rel="noreferrer"
                        className="font-body text-xs font-medium text-ink-800 hover:underline">
                        {src.citation_id && `[${src.citation_id}] `}{src.title}
                      </a>
                    ) : (
                      <Link to={src.reader_path || `/books/${src.book_id}`} className="font-body text-xs font-medium text-ink-800 hover:underline">
                        {src.citation_id && `[${src.citation_id}] `}{src.title}
                      </Link>
                    )}
                    <p className="text-ink-400 text-[10px]">{src.author}</p>
                    {src.location && <p className="text-ink-600 text-xs">{src.location}</p>}
                    {(src.quotes?.length ? src.quotes : (src.excerpt ? [src.excerpt] : [])).map((quote, index) => (
                      <blockquote key={index} className="mt-1.5 text-[11px] leading-relaxed italic text-ink-600">
                        “{quote}”
                      </blockquote>
                    ))}
                    {src.source_url && src.source_kind !== 'wikipedia' && (
                      <a href={src.source_url} target="_blank" rel="noopener noreferrer"
                        className="inline-block mt-1.5 text-[11px] text-ink-600 underline">View original record</a>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Model badge */}
        {!isUser && message.model && (
          <span className="text-ink-400 text-[10px] font-mono">via {message.model}</span>
        )}
      </div>
    </div>
  )
}

function BookOptions({ options, format }) {
  if (format === 'comparison') {
    return (
      <div className="w-full overflow-x-auto rounded-sm border border-ink-200">
        <table className="w-full border-collapse text-left text-xs text-ink-700">
          <caption className="border-b border-ink-200 px-3 py-2 text-left font-medium">Edition comparison</caption>
          <thead>
            <tr className="border-b border-ink-200 bg-ink-50">
              {['Book', 'Author', 'Edition', 'Pages', 'Published'].map(label => (
                <th key={label} scope="col" className="px-3 py-2 font-medium">{label}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {options.map((option, index) => (
              <tr key={option.details_path} className="border-b border-ink-100 last:border-0">
                <th scope="row" className="px-3 py-2 font-medium">
                  <Link to={option.details_path} className="underline">{index + 1}. {option.title}</Link>
                </th>
                <td className="px-3 py-2">{option.author || '—'}</td>
                <td className="px-3 py-2">{editionText(option) || '—'}</td>
                <td className="px-3 py-2">{option.page_count ?? '—'}</td>
                <td className="px-3 py-2">{option.publication || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    )
  }
  return (
    <ol className="w-full space-y-2">
      {options.map((option, index) => (
        <li key={option.details_path} className="card space-y-1 px-3 py-2">
          <Link to={option.details_path} className="text-sm font-medium text-ink-800 hover:underline">
            {options.length > 1 && `${index + 1}. `}{option.title}
          </Link>
          <p className="text-xs text-ink-500">
            {[option.author, option.page_count && `${option.page_count} pages`, editionText(option)].filter(Boolean).join(' · ')}
          </p>
        </li>
      ))}
    </ol>
  )
}

const languageNames = new Intl.DisplayNames(['en'], { type: 'language' })

function editionText(option) {
  return [
    option.edition_title !== option.title && option.edition_title,
    option.edition_label,
    ...(option.edition_languages || []).map(code => languageNames.of(code)),
  ].filter(Boolean).join(' · ')
}
