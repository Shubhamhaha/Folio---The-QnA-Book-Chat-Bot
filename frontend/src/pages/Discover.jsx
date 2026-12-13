import { useState } from 'react'
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, BookOpen, ExternalLink, Search } from 'lucide-react'
import { fetchDiscoveryWork, importDiscoveryEdition, searchDiscovery } from '../utils/api'
import { useSearchLogging } from '../utils/account'
import ShelfControl from '../components/ShelfControl'

const fields = [
  ['all', 'All fields'],
  ['title', 'Title'],
  ['author', 'Author'],
  ['subject', 'Subject'],
  ['isbn', 'ISBN'],
]

export default function Discover() {
  const [params, setParams] = useSearchParams()
  const location = useLocation()
  const logSearch = useSearchLogging()
  const query = params.get('q') || ''
  const field = fields.find(([value]) => value === params.get('field'))?.[0] || 'all'
  const page = Number(params.get('page')) || 1
  const { data, error, isLoading, refetch } = useQuery({
    queryKey: ['discover', query, field, page],
    queryFn: ({ signal }) => searchDiscovery({ q: query, field, page }, signal),
    enabled: query.length >= 2,
    retry: false,
    staleTime: 60_000,
  })

  function search(event) {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    const filters = { q: String(values.get('q')).trim(), field: values.get('field') }
    setParams(filters)
    if (filters.q.length >= 2) logSearch({ ...filters, scope: 'discover' })
  }

  return (
    <div className="mx-auto max-w-6xl px-4 py-8 sm:px-8">
      <header className="mb-7">
        <h1 className="font-display text-3xl text-ink-900">Discover books</h1>
        <p className="mt-1 text-sm text-ink-500">Search Open Library by title, author, subject, or ISBN.</p>
      </header>
      <form key={`${field}:${query}`} onSubmit={search} className="mb-8 flex flex-wrap items-end gap-3">
        <label className="min-w-[13rem] flex-1 text-sm text-ink-700">
          Search books
          <input
            className="input-field mt-1"
            type="search"
            name="q"
            required
            minLength={2}
            maxLength={160}
            defaultValue={query}
            placeholder="e.g. Ursula K. Le Guin"
          />
        </label>
        <label className="text-sm text-ink-700">
          Search by
          <select className="input-field mt-1" name="field" defaultValue={field}>
            {fields.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <button type="submit" className="btn-primary">
          <Search size={15} /> Search
        </button>
      </form>

      {isLoading && <p className="text-sm text-ink-500" role="status">Searching Open Library…</p>}
      {error && <DiscoveryError error={error} retry={refetch} />}
      {data && !data.works.length && <p className="text-sm text-ink-500" role="status">No books matched this search.</p>}
      {data?.works.length > 0 && (
        <ul className="grid gap-4 xl:grid-cols-2">
          {data.works.map((work) => {
            const editionParam = work.matched_edition_id ? `?edition=${work.matched_edition_id}` : ''
            return (
              <li key={work.id} className="card flex gap-4 p-4">
                <Cover work={work} />
                <div className="min-w-0 space-y-2">
                  <Link
                    to={`/discover/${work.id}${editionParam}`}
                    state={{ search: location.search }}
                    className="font-display text-lg leading-snug text-ink-900 hover:underline"
                  >
                    {work.title}
                  </Link>
                  <WorkMetadata work={work} />
                  <SourceLink url={work.source_url}>Open Library record</SourceLink>
                </div>
              </li>
            )
          })}
        </ul>
      )}
      {data && (page > 1 || data.has_next) && (
        <nav aria-label="Discovery results pages" className="mt-6 flex items-center justify-center gap-3">
          <button className="btn-secondary disabled:opacity-40" disabled={page <= 1}
            onClick={() => setParams({ q: query, field, page: page - 1 })}>Previous</button>
          <span className="font-mono text-xs text-ink-500">Page {page}</span>
          <button className="btn-secondary disabled:opacity-40" disabled={!data.has_next}
            onClick={() => setParams({ q: query, field, page: page + 1 })}>Next</button>
        </nav>
      )}
    </div>
  )
}

export function DiscoverWork() {
  const { workId } = useParams()
  const location = useLocation()
  const [params] = useSearchParams()
  const editionId = params.get('edition')
  const client = useQueryClient()
  const [saved, setSaved] = useState({})
  const { data, error, isLoading, refetch } = useQuery({
    queryKey: ['discover-work', workId, editionId],
    queryFn: ({ signal }) => fetchDiscoveryWork(workId, editionId, signal),
    retry: false,
    staleTime: 60_000,
  })
  const importer = useMutation({
    mutationFn: (id) => importDiscoveryEdition(workId, id),
    onSuccess: (book, id) => {
      setSaved(previous => ({ ...previous, [id]: book.id }))
      client.invalidateQueries({ queryKey: ['books'] })
      client.invalidateQueries({ queryKey: ['stats'] })
    },
  })

  return (
    <div className="mx-auto max-w-4xl px-4 py-8 sm:px-8">
      <Link to={`/discover${location.state?.search || ''}`} className="btn-secondary mb-6 inline-flex">
        <ArrowLeft size={14} /> Back to Discover
      </Link>
      {isLoading && <p className="text-sm text-ink-500" role="status">Loading work and editions…</p>}
      {error && <DiscoveryError error={error} retry={refetch} />}
      {data && (
        <>
          <header className="mb-6 flex items-start gap-5">
            <Cover work={data.work} />
            <div className="space-y-2">
              <h1 className="font-display text-3xl text-ink-900">{data.work.title}</h1>
              <WorkMetadata work={data.work} />
              <SourceLink url={data.work.source_url}>Check reading options on Open Library</SourceLink>
              <Link className="btn-secondary w-fit" to={{
                pathname: '/read',
                search: new URLSearchParams({ title: data.work.title.slice(0, 160) }).toString(),
              }}>
                <BookOpen size={14} /> Find a readable edition
              </Link>
            </div>
          </header>
          {data.description && (
            <p className="mb-8 whitespace-pre-line break-words text-sm leading-7 text-ink-700">{data.description}</p>
          )}
          <h2 className="mb-3 font-display text-xl text-ink-900">Editions</h2>
          {!data.editions.length && <p className="text-sm text-ink-500">No edition details are available.</p>}
          <ul className="space-y-3">
            {data.editions.map(edition => (
              <li key={edition.id} className="card flex flex-wrap items-start justify-between gap-4 p-4">
                <div className="min-w-0 space-y-1">
                  <h3 className="font-display text-base text-ink-900">{edition.title}</h3>
                  {edition.id === data.work.matched_edition_id && <p className="text-xs text-ink-600">ISBN match</p>}
                  <p className="text-xs text-ink-500">
                    {[edition.publish_date, edition.page_count && `${edition.page_count} pages`].filter(Boolean).join(' · ')}
                  </p>
                  {[...edition.isbn_13, ...edition.isbn_10].length > 0 && (
                    <p className="break-words text-xs text-ink-500">ISBN {[...edition.isbn_13, ...edition.isbn_10].join(', ')}</p>
                  )}
                  <SourceLink url={edition.source_url}>Check this edition on Open Library</SourceLink>
                </div>
                {saved[edition.id] ? (
                  <div className="flex flex-wrap items-start gap-2">
                    <Link className="btn-secondary" to={`/books/${saved[edition.id]}`}>Open in Library</Link>
                    <ShelfControl bookId={saved[edition.id]} />
                  </div>
                ) : (
                  <button className="btn-secondary disabled:opacity-40" disabled={importer.isPending}
                    onClick={() => importer.mutate(edition.id)}>
                    {importer.isPending && importer.variables === edition.id ? 'Adding…' : 'Add to Library'}
                  </button>
                )}
                {importer.isError && importer.variables === edition.id && (
                  <p role="alert" className="w-full text-xs text-red-700">{errorMessage(importer.error)}</p>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}

function Cover({ work }) {
  return (
    <div className="relative h-24 w-16 shrink-0 overflow-hidden rounded-sm bg-ink-100">
      <BookOpen className="absolute inset-0 m-auto text-ink-400" size={20} aria-hidden="true" />
      {work.cover_image && (
        <img
          className="relative h-full w-full object-cover"
          src={work.cover_image}
          alt=""
          loading="lazy"
          onError={event => { event.currentTarget.style.display = 'none' }}
        />
      )}
    </div>
  )
}

function WorkMetadata({ work }) {
  return (
    <>
      {work.authors.length > 0 && <p className="text-sm text-ink-600">{work.authors.join(', ')}</p>}
      <p className="text-xs text-ink-500">
        {[
          work.first_publish_year && `First published ${work.first_publish_year}`,
          work.edition_count && `${work.edition_count} ${work.edition_count === 1 ? 'edition' : 'editions'}`,
        ].filter(Boolean).join(' · ')}
      </p>
    </>
  )
}

function SourceLink({ url, children }) {
  return (
    <a href={url} target="_blank" rel="noopener noreferrer"
      className="inline-flex items-center gap-1 text-xs text-ink-600 underline-offset-2 hover:underline">
      {children} <ExternalLink size={11} aria-hidden="true" />
    </a>
  )
}

function errorMessage(error) {
  return typeof error.userMessage === 'string' ? error.userMessage : 'Could not load Open Library data.'
}

function DiscoveryError({ error, retry }) {
  return (
    <div role="alert" className="card flex flex-wrap items-center gap-3 p-4 text-sm text-ink-700">
      {errorMessage(error)}
      {error.response?.status !== 422 && <button onClick={retry} className="btn-secondary">Try again</button>}
    </div>
  )
}
