import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { BookOpen, ThumbsUp } from 'lucide-react'
import ShelfControl from '../components/ShelfControl'
import { accountError, accountKey } from '../utils/account'
import { clearRecommendationFeedback, fetchPersonalRecommendations, setRecommendationFeedback } from '../utils/api'

export default function ForYou({ user }) {
  const client = useQueryClient()
  const key = accountKey(user, 'recommendations')
  const { data, isPending, error, refetch } = useQuery({
    queryKey: key,
    queryFn: fetchPersonalRecommendations,
    retry: false,
  })
  const feedback = useMutation({
    mutationFn: ({ bookId, action }) => action
      ? setRecommendationFeedback(bookId, action)
      : clearRecommendationFeedback(bookId),
    onSuccess: () => client.invalidateQueries({ queryKey: key }),
  })

  return (
    <section className="space-y-5">
      <header>
        <h2 className="font-display text-2xl text-ink-900">Recommended for you</h2>
        <p className="mt-1 text-sm text-ink-600">Folio uses your favorite genres, shelf, and likes to rank books from the library.</p>
      </header>
      {isPending && <p role="status" className="text-sm text-ink-500">Finding books for you…</p>}
      {error && (
        <div className="card flex flex-wrap items-center gap-3 p-3">
          <p role="alert" className="text-sm text-red-700">{accountError(error)}</p>
          <button type="button" className="btn-secondary text-xs" onClick={() => refetch()}>Try again</button>
        </div>
      )}
      {feedback.error && <p role="alert" className="text-sm text-red-700">{accountError(feedback.error)}</p>}
      {feedback.isSuccess && <p role="status" className="text-xs text-ink-600">
        {feedback.variables.action === 'like' ? 'Like saved.' : feedback.variables.action === 'skip' ? 'Book skipped.' : 'Feedback updated.'}
      </p>}
      {data?.recommendations.length === 0 && (
        <p className="text-sm text-ink-600">There are no new picks right now. Find more titles in <Link to="/discover" className="underline">Discover</Link>.</p>
      )}
      <ul className="grid gap-4 lg:grid-cols-2">
        {data?.recommendations.map(({ book, reason }) => (
          <li key={book.id} className="card flex flex-col gap-3 p-4">
            <div className="flex items-start gap-3">
              <Link to={`/books/${book.id}`} className="relative h-20 w-14 shrink-0 overflow-hidden rounded-sm bg-ink-100" aria-label={`Open ${book.title}`}>
                <BookOpen size={16} className="absolute inset-0 m-auto text-ink-400" aria-hidden="true" />
                {book.cover_image && <img src={book.cover_image} alt="" loading="lazy"
                  className="relative h-full w-full object-cover"
                  onError={event => { event.currentTarget.style.display = 'none' }} />}
              </Link>
              <div className="min-w-0">
                <Link to={`/books/${book.id}`} className="break-words font-display text-lg leading-snug hover:underline">{book.title}</Link>
                <p className="text-xs text-ink-500">{[book.author, book.genre].filter(Boolean).join(' · ')}</p>
                <p className="mt-2 text-sm leading-relaxed text-ink-700">{reason}</p>
              </div>
            </div>
            <div className="mt-auto flex flex-wrap items-center gap-2">
              <button type="button" className="btn-secondary text-xs disabled:opacity-50" disabled={feedback.isPending}
                aria-label={`Like ${book.title}`} onClick={() => feedback.mutate({ bookId: book.id, action: 'like' })}>
                <ThumbsUp size={13} aria-hidden="true" /> Like
              </button>
              <button type="button" className="btn-secondary text-xs disabled:opacity-50" disabled={feedback.isPending}
                aria-label={`Skip ${book.title}`} onClick={() => feedback.mutate({ bookId: book.id, action: 'skip' })}>
                Skip
              </button>
              <ShelfControl bookId={book.id} />
            </div>
          </li>
        ))}
      </ul>
      <FeedbackBooks items={data?.skipped} label="Skipped books" action="Restore" feedback={feedback} />
      <FeedbackBooks items={data?.liked} label="Liked books" action="Remove like" feedback={feedback} />
    </section>
  )
}

function FeedbackBooks({ items, label, action, feedback }) {
  if (!items?.length) return null
  return (
    <details className="card p-4">
      <summary className="cursor-pointer text-sm font-medium">{label} ({items.length})</summary>
      <ul className="mt-3 space-y-2">
        {items.map(item => (
          <li key={item.book_id} className="flex flex-wrap items-center justify-between gap-3">
            <Link to={`/books/${item.book_id}`} className="text-sm hover:underline">{item.title}</Link>
            <button type="button" className="btn-secondary text-xs" disabled={feedback.isPending}
              aria-label={`${action} ${item.title}`} onClick={() => feedback.mutate({ bookId: item.book_id, action: null })}>
              {action}
            </button>
          </li>
        ))}
      </ul>
    </details>
  )
}
