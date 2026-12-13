import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import ShelfControl from '../components/ShelfControl'
import ForYou from './ForYou'
import { accountError, accountKey, shelfStatuses, useSession, useShelf } from '../utils/account'
import { clearSearchHistory, deleteChat, fetchChats, fetchSearchHistory, googleSignInUrl, savePreferences, signOut } from '../utils/api'

const signInErrors = {
  expired: 'This sign-in attempt expired. Try signing in again.',
  cancelled: 'Google sign-in was cancelled.',
  failed: 'Folio could not verify Google sign-in. Try again.',
  unavailable: 'Google sign-in is unavailable.',
}

export default function Account() {
  const { data, isPending, error } = useSession()
  const [params] = useSearchParams()
  const client = useQueryClient()
  const logout = useMutation({
    mutationFn: signOut,
    onSuccess: () => {
      client.removeQueries({ queryKey: ['account'] })
      client.setQueryData(['session'], (current) => ({ ...current, user: null }))
    },
  })
  const user = data?.user

  return (
    <div className="mx-auto max-w-5xl px-4 py-8 sm:px-8">
      <header className="mb-7 flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="font-display text-3xl text-ink-900">My Account</h1>
          {user && <p className="mt-1 text-sm text-ink-500">{user.name} · {user.email}</p>}
        </div>
        {user && <button className="btn-secondary" disabled={logout.isPending} onClick={() => logout.mutate()}>Sign out</button>}
      </header>
      <ErrorMessage error={logout.error || error} />
      {isPending && <p role="status" className="text-sm text-ink-500">Checking sign-in…</p>}
      {data && !user && (
        <section className="card max-w-lg space-y-4 p-5">
          <h2 className="font-display text-xl">Sign in to Folio</h2>
          <p className="text-sm text-ink-600">Keep your reading shelf, preferences, and chats in one place.</p>
          {signInErrors[params.get('auth')] && <p role="alert" className="text-sm text-red-700">{signInErrors[params.get('auth')]}</p>}
          {data.sign_in_enabled
            ? <a className="btn-primary inline-flex" href={googleSignInUrl}>Sign in with Google</a>
            : <p className="text-sm text-ink-600">Google sign-in has not been configured.</p>}
        </section>
      )}
      {user && <AccountDetails key={user.id} user={user} />}
    </div>
  )
}

function AccountDetails({ user }) {
  const [params, setParams] = useSearchParams()
  const sections = [['shelf', 'My Shelf'], ['recommendations', 'For You'], ['chats', 'Saved Chats'],
    ['preferences', 'Preferences'], ['history', 'Search History']]
  const section = sections.find(([id]) => id === params.get('section'))?.[0] || 'shelf'
  return (
    <>
      <nav aria-label="Account sections" className="mb-6 flex flex-wrap gap-2">
        {sections.map(([id, name]) => (
          <button key={id} aria-pressed={section === id} className={section === id ? 'btn-primary' : 'btn-secondary'}
            onClick={() => setParams({ section: id })}>{name}</button>
        ))}
      </nav>
      {section === 'shelf' && <Shelf user={user} />}
      {section === 'recommendations' && <ForYou user={user} />}
      {section === 'chats' && <SavedChats user={user} />}
      {section === 'preferences' && <PreferenceEditor user={user} />}
      {section === 'history' && <SearchHistory user={user} />}
    </>
  )
}

function Shelf({ user }) {
  const { data, isPending, error } = useShelf(user)
  if (error) return <ErrorMessage error={error} />
  if (isPending) return <p role="status">Loading your shelf…</p>
  if (!data.length) return <p className="text-sm text-ink-600">Save a book from the Library or Discover to start your shelf.</p>

  return (
    <div className="space-y-6">
      {shelfStatuses.map(([status, label]) => {
        const books = data.filter(item => item.status === status)
        return (
          <section key={status}>
            <h2 className="mb-2 font-display text-xl">{label}</h2>
            {books.length === 0 ? <p className="text-sm text-ink-500">No books.</p> : (
              <ul className="space-y-2">
                {books.map(({ book }) => (
                  <li key={book.id} className="card flex flex-wrap items-center justify-between gap-3 p-3">
                    <div>
                      <Link className="font-display hover:underline" to={`/books/${book.id}`}>{book.title}</Link>
                      <p className="text-xs text-ink-500">{book.author}</p>
                    </div>
                    <ShelfControl bookId={book.id} />
                  </li>
                ))}
              </ul>
            )}
          </section>
        )
      })}
    </div>
  )
}

function SavedChats({ user }) {
  const client = useQueryClient()
  const key = accountKey(user, 'chats')
  const { data, isPending, error } = useQuery({ queryKey: key, queryFn: fetchChats })
  const removal = useMutation({
    mutationFn: deleteChat,
    onSuccess: (_, id) => {
      client.removeQueries({ queryKey: accountKey(user, 'chat', id) })
      client.invalidateQueries({ queryKey: key })
    },
  })
  return (
    <section className="space-y-3">
      <Link to="/ask" className="btn-primary inline-flex">New chat</Link>
      <ErrorMessage error={error || removal.error} />
      {isPending && <p role="status">Loading your chats…</p>}
      {data?.length === 0 && <p className="text-sm text-ink-500">Questions you ask while signed in appear here.</p>}
      <ul className="space-y-2">
        {data?.map(chat => (
          <li key={chat.id} className="card flex flex-wrap items-center justify-between gap-3 p-3">
            <div>
              <Link className="font-display hover:underline" to={`/ask?chat=${chat.id}`}>{chat.title}</Link>
              <p className="text-xs text-ink-500">{new Date(chat.updated_at).toLocaleString()}</p>
            </div>
            <button className="btn-secondary text-xs" disabled={removal.isPending} onClick={() => removal.mutate(chat.id)}>Delete chat</button>
          </li>
        ))}
      </ul>
    </section>
  )
}

function PreferenceEditor({ user }) {
  const client = useQueryClient()
  const result = useMutation({
    mutationFn: savePreferences,
    onSuccess: (updated) => {
      client.setQueryData(['session'], (session) => ({ ...session, user: updated }))
      client.invalidateQueries({ queryKey: accountKey(user, 'recommendations') })
    },
  })
  function submit(event) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    result.mutate({
      favorite_genres: String(fields.get('genres')).split(',').map(value => value.trim()).filter(Boolean),
      spoiler_free: fields.has('spoiler_free'),
      save_search_history: fields.has('save_search_history'),
    })
  }
  return (
    <form onSubmit={submit} className="card max-w-xl space-y-4 p-5">
      <label className="block text-sm text-ink-700">
        Favorite genres
        <input className="input-field mt-1" name="genres" maxLength={410} defaultValue={user.preferences.favorite_genres.join(', ')} />
        <span className="mt-1 block text-xs text-ink-500">Separate up to 10 genres with commas.</span>
      </label>
      <label className="flex items-center gap-2 text-sm"><input name="spoiler_free" type="checkbox" defaultChecked={user.preferences.spoiler_free} /> Prefer spoiler-free answers</label>
      <label className="flex items-center gap-2 text-sm"><input name="save_search_history" type="checkbox" defaultChecked={user.preferences.save_search_history} /> Save my search history</label>
      <button className="btn-primary" type="submit" disabled={result.isPending}>Save preferences</button>
      {result.isSuccess && <p role="status" className="text-sm text-ink-600">Preferences saved.</p>}
      <ErrorMessage error={result.error} />
    </form>
  )
}

function SearchHistory({ user }) {
  const client = useQueryClient()
  const key = accountKey(user, 'search-history')
  const { data, isPending, error } = useQuery({ queryKey: key, queryFn: fetchSearchHistory })
  const clear = useMutation({
    mutationFn: clearSearchHistory,
    onSuccess: () => client.invalidateQueries({ queryKey: key }),
  })
  return (
    <section className="space-y-3">
      <p className="text-sm text-ink-600">{user.preferences.save_search_history ? 'Search recording is on.' : 'Search recording is off. You can enable it in Preferences.'}</p>
      <ErrorMessage error={error || clear.error} />
      {isPending && <p role="status">Loading search history…</p>}
      {data?.length === 0 && <p className="text-sm text-ink-500">No saved searches.</p>}
      {data?.length > 0 && (
        <>
          <button className="btn-secondary" disabled={clear.isPending} onClick={() => clear.mutate()}>Clear search history</button>
          <ul className="space-y-2">
            {data.map((item, index) => (
              <li className="card p-3" key={`${item.searched_at}-${index}`}>
                {item.scope === 'discover' ? (
                  <Link to={`/discover?${new URLSearchParams({ q: item.q, field: item.field })}`} className="font-display hover:underline">{item.q}</Link>
                ) : <span className="font-display">{item.q}</span>}
                <p className="text-xs text-ink-500">{item.scope === 'discover' ? 'Discover' : 'Library'} · {new Date(item.searched_at).toLocaleString()}</p>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  )
}

function ErrorMessage({ error }) {
  return error ? <p role="alert" className="text-sm text-red-700">{accountError(error)}</p> : null
}
