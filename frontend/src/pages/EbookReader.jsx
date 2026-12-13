import { useEffect, useState, useRef } from 'react'
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, ArrowRight, BookOpen, Search } from 'lucide-react'
import {
  fetchArchiveEdition, fetchArchivePdf, fetchEbook, fetchEbookFormats, fetchEbookPdf,
  searchArchiveEbooks, searchEbooks,
} from '../utils/api'

function AskEdition({ book, provider, format }) {
  const params = new URLSearchParams({ edition: book.id, provider, format, title: book.title })
  return <Link className="btn-secondary mt-3 w-fit" to={'/ask?' + params.toString()}>
    Ask AI about this edition
  </Link>
}

function openLibrarySearch(title, author) {
  return 'https://openlibrary.org/search?' + new URLSearchParams({ title, author }).toString()
}

const SOURCES = { gutenberg: 'Project Gutenberg', archive: 'Internet Archive' }
const RESULT_BATCH_SIZE = 5

export default function EbookCatalog() {
  const [params, setParams] = useSearchParams()
  const location = useLocation()
  const title = (params.get('title') || '').slice(0, 160)
  const author = (params.get('author') || '').slice(0, 160)
  const selectedSource = params.get('source')
  const source = Object.hasOwn(SOURCES, selectedSource) ? selectedSource : 'both'
  const combinedSearch = new URLSearchParams({ title, author })
  const resultLimit = Math.min(30, Math.max(RESULT_BATCH_SIZE, Number.parseInt(params.get('limit'), 10) || 0))
  const hasQuery = (title + author).trim().length > 0
  const gutenberg = useQuery({
    queryKey: ['ebooks', 'gutenberg', title, author],
    queryFn: ({ signal }) => searchEbooks({ title, author }, signal),
    enabled: hasQuery && source !== 'archive',
    retry: false,
    staleTime: 300_000,
  })
  const archive = useQuery({
    queryKey: ['ebooks', 'archive', title, author],
    queryFn: ({ signal }) => searchArchiveEbooks({ title, author }, signal),
    enabled: hasQuery && source !== 'gutenberg',
    retry: false,
    staleTime: 300_000,
  })
  const activeSources = Object.entries({ gutenberg, archive }).filter(([id]) => source === 'both' || source === id)
  const results = []
  const hasMore = activeSources.some(([, query]) => query.data?.length > resultLimit)
  const loading = activeSources.filter(([, query]) => query.isFetching && !query.data).map(([id]) => SOURCES[id])
  for (let index = 0; index < resultLimit; index += 1) {
    for (const [id, query] of activeSources) {
      const book = query.data?.[index]
      if (book) results.push({ book, source: id })
    }
  }

  function submit(event) {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    const filters = new URLSearchParams()
    for (const field of ['title', 'author']) {
      const value = String(values.get(field)).trim()
      if (value) filters.set(field, value)
    }
    if (Object.hasOwn(SOURCES, values.get('source'))) filters.set('source', values.get('source'))
    setParams(filters)
  }

  function showMore() {
    const next = new URLSearchParams(params)
    next.set('limit', String(resultLimit + RESULT_BATCH_SIZE))
    setParams(next, { preventScrollReset: true })
  }

  return (
    <div className="mx-auto max-w-4xl px-4 py-8 sm:px-8">
      <h1 className="font-display text-3xl text-ink-900">Read books</h1>
      <p className="mt-2 text-sm text-ink-600">Find full-text ebooks and freely available PDFs.</p>
      <form key={JSON.stringify([title, author, source])} onSubmit={submit} className="my-6 flex flex-wrap items-end gap-3">
        <label className="min-w-[12rem] flex-1 text-sm text-ink-700">
          Title
          <input className="input-field mt-1" type="search" name="title" maxLength={160}
            defaultValue={title} placeholder="Pride and Prejudice" />
        </label>
        <label className="min-w-[12rem] flex-1 text-sm text-ink-700">
          Author
          <input className="input-field mt-1" type="search" name="author" maxLength={160}
            defaultValue={author} placeholder="Jane Austen" />
        </label>
        <label className="text-sm text-ink-700">
          Source
          <select name="source" className="input-field mt-1" defaultValue={source}>
            <option value="both">Both sources</option>
            <option value="gutenberg">Project Gutenberg</option>
            <option value="archive">Internet Archive</option>
          </select>
        </label>
        <button type="submit" className="btn-primary"><Search size={15} /> Search</button>
      </form>
      {!hasQuery && (
        <Link className="btn-secondary" to={'?title=Pride+and+Prejudice&author=Jane+Austen' + (source === 'both' ? '' : '&source=' + source)}>
          <BookOpen size={15} /> Find Pride and Prejudice
        </Link>
      )}
      {loading.length > 0 && <p role="status" className="mb-3 text-sm text-ink-600">Searching {loading.join(' and ')}…</p>}
      {activeSources.map(([id, query]) => query.error && (
        <div key={id} className="mb-3">
          <ReaderError error={query.error} retry={query.refetch} />
        </div>
      ))}
      {results.length === 0 && activeSources.some(([, query]) => query.data) && !loading.length && (
        <div className="card space-y-2 p-4 text-sm text-ink-700">
          <p role="status">No matching editions from the available sources.</p>
          <div className="flex flex-wrap gap-x-4 gap-y-2">
            {source !== 'both' && <Link className="underline" to={'?' + combinedSearch.toString()}>Search both sources</Link>}
            <a className="underline" href={openLibrarySearch(title, author)}
              target="_blank" rel="noreferrer">Check Open Library for reading and borrowing options</a>
          </div>
        </div>
      )}
      {results.length > 0 && (
        <ul aria-label="Ebook editions" className="space-y-3">
          {results.map(({ book, source }) => (
            <EbookResult key={source + ':' + book.id} book={book} source={source} search={location.search} />
          ))}
        </ul>
      )}
      {hasMore && <button type="button" className="btn-secondary mt-5" onClick={showMore}>Show more editions</button>}
    </div>
  )
}

function EbookResult({ book, source, search }) {
  const fromArchive = source === 'archive'
  const { data, isFetching, error } = useQuery({
    queryKey: [fromArchive ? 'archive-edition' : 'ebook-formats', String(book.id)],
    queryFn: ({ signal }) => (fromArchive ? fetchArchiveEdition : fetchEbookFormats)(book.id, signal),
    retry: false,
    staleTime: fromArchive ? 120_000 : 300_000,
  })
  const format = data?.pdf_available ? 'pdf' : data?.text_available ? 'text' : null
  const readerPath = fromArchive ? '/read/archive/' + book.id : '/read/' + book.id + '?format=' + format
  const sourceUrl = (fromArchive ? 'https://archive.org/details/' : 'https://www.gutenberg.org/ebooks/') + encodeURIComponent(book.id)
  const availability = format === 'pdf' ? 'Free PDF' : format === 'text' ? 'Free text'
    : isFetching ? 'Checking availability…' : error ? 'Availability check unavailable' : 'See source for access'
  const linkedFormat = format === 'pdf' ? 'Read PDF' : 'Read text'
  return (
    <li className="card flex flex-wrap items-center justify-between gap-3 p-4">
      <div className="min-w-0">
        <h2 className="font-display text-lg text-ink-900">{book.title}</h2>
        <p className="text-sm text-ink-600">
          {book.author || 'Unknown author'}{(book.year || book.language) && ' · ' + (book.year || book.language)}
        </p>
        <p className="mt-2 flex flex-wrap items-center gap-2 text-xs text-ink-600">
          {SOURCES[source]}
          <span className={'tag ' + (format ? 'bg-ink-100 text-ink-800' : '')}>{availability}</span>
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <a className="text-sm text-ink-600 underline" href={sourceUrl} target="_blank" rel="noreferrer"
          aria-label={'View source for ' + book.title}>View source</a>
        {format && (
          <Link className="btn-secondary" to={readerPath} state={{ search }} aria-label={linkedFormat + ' of ' + book.title}>
            <BookOpen size={15} /> {linkedFormat}
          </Link>
        )}
      </div>
    </li>
  )
}

export function ArchiveReader() {
  const { archiveId } = useParams()
  const location = useLocation()
  const valid = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/.test(archiveId)
  const { data, error, isFetching, refetch } = useQuery({
    queryKey: ['archive-edition', archiveId],
    queryFn: ({ signal }) => fetchArchiveEdition(archiveId, signal),
    enabled: valid,
    retry: false,
    staleTime: 120_000,
  })
  return (
    <div className="mx-auto max-w-6xl px-4 py-8 sm:px-8">
      <Link to={'/read' + (location.state?.search || '?source=archive')} className="btn-secondary mb-6">
        <ArrowLeft size={14} /> Back to ebook search
      </Link>
      {!valid && <p role="alert">This Internet Archive edition could not be found.</p>}
      {isFetching && !data && <p role="status" className="text-sm text-ink-600">Checking the Internet Archive edition…</p>}
      {error && <ReaderError error={error} retry={refetch} />}
      {valid && (
        <header className="mb-6">
          {data && <>
            <h1 className="font-display text-3xl text-ink-900">{data.title}</h1>
            <p className="mt-1 text-ink-600">{data.author}{data.year && ' · ' + data.year}</p>
          </>}
          <p className="mt-3 text-sm text-ink-600">
            <a className="underline" href={'https://archive.org/details/' + encodeURIComponent(archiveId)}
              target="_blank" rel="noreferrer">View edition on Internet Archive</a>
          </p>
          {data?.rights_label && <p className="mt-1 text-sm text-ink-600">{data.rights_label} in the item’s metadata.</p>}
          {data?.pdf_available && <AskEdition book={data} provider="archive" format="pdf" />}
        </header>
      )}
      {data?.pdf_available && <PdfView key={archiveId} ebookId={archiveId} title={data.title} archive />}
      {data && !data.pdf_available && (
        <p className="card p-4 text-sm text-ink-700">
          Folio couldn’t verify a freely downloadable PDF for this edition. The item page lists its reading options.
        </p>
      )}
    </div>
  )
}

export function EbookReader() {
  const { ebookId } = useParams()
  const location = useLocation()
  const [params] = useSearchParams()
  const valid = /^[1-9]\d{0,6}$/.test(ebookId)
  const formats = useQuery({
    queryKey: ['ebook-formats', ebookId],
    queryFn: ({ signal }) => fetchEbookFormats(ebookId, signal),
    enabled: valid,
    retry: false,
    staleTime: 300_000,
  })
  const edition = formats.data
  const showPdf = edition?.pdf_available && (params.get('format') !== 'text' || !edition.text_available)
  const showText = edition?.text_available && !showPdf
  const text = useQuery({
    queryKey: ['ebook', ebookId],
    queryFn: ({ signal }) => fetchEbook(ebookId, signal),
    enabled: Boolean(showText),
    retry: false,
    staleTime: 600_000,
    gcTime: 300_000,
  })

  return (
    <div className={'mx-auto px-4 py-8 sm:px-8 ' + (showPdf ? 'max-w-6xl' : 'max-w-3xl')}>
      <Link to={'/read' + (location.state?.search || '')} className="btn-secondary mb-6">
        <ArrowLeft size={14} /> Back to ebook search
      </Link>
      {!valid && <p role="alert">This ebook could not be found.</p>}
      {formats.isFetching && !edition && <p role="status" className="text-sm text-ink-600">Checking available formats…</p>}
      {formats.error && <ReaderError error={formats.error} retry={formats.refetch} />}
      {valid && (
        <header className="mb-6">
          {edition && <>
            <h1 className="font-display text-3xl text-ink-900">{edition.title}</h1>
            <p className="mt-1 text-ink-600">{edition.author}</p>
          </>}
          <EbookSource ebookId={ebookId} includeLicense={Boolean(showText || showPdf)} />
          {(showText || showPdf) && <AskEdition book={edition} provider="gutenberg" format={showPdf ? 'pdf' : 'text'} />}
        </header>
      )}
      {edition?.text_available && edition.pdf_available && (
        <nav aria-label="Reading format" className="mb-5 flex gap-2">
          <Link to="?format=pdf" state={location.state} className={showPdf ? 'btn-primary' : 'btn-secondary'}
            aria-current={showPdf ? 'page' : undefined}>PDF</Link>
          <Link to="?format=text" state={location.state} className={showText ? 'btn-primary' : 'btn-secondary'}
            aria-current={showText ? 'page' : undefined}>Plain text</Link>
        </nav>
      )}
      {showPdf && <PdfView key={ebookId} ebookId={ebookId} title={edition.title} />}
      {showText && text.isFetching && !text.data && <p role="status" className="text-sm text-ink-600">Opening the ebook…</p>}
      {showText && text.error && <ReaderError error={text.error} retry={text.refetch} />}
      {showText && text.data && <ReadingView key={text.data.id + ':' + text.data.text.length} book={text.data} />}
      {edition && !showText && !showPdf && (
        <div className="card space-y-2 p-4 text-sm text-ink-700">
          <p>Folio couldn’t verify a free PDF or plain-text file for this edition.</p>
          <a className="underline" href={openLibrarySearch(edition.title, '')}
            target="_blank" rel="noreferrer">Check Open Library for other editions</a>
        </div>
      )}
    </div>
  )
}

function EbookSource({ ebookId, includeLicense }) {
  return (
    <>
      <p className="mt-3 text-sm text-ink-600">
        <a className="underline" href={'https://www.gutenberg.org/ebooks/' + ebookId}
          target="_blank" rel="noreferrer">View edition on Project Gutenberg</a>
      </p>
      {includeLicense && <p className="mt-1 text-sm text-ink-600">
        You may copy it, give it away or re-use it under the terms of the{' '}
        <a className="underline" href="https://www.gutenberg.org/policy/license.html"
          target="_blank" rel="noreferrer">Project Gutenberg License</a> included with this eBook or online at www.gutenberg.org.
      </p>}
    </>
  )
}

function PdfView({ ebookId, title, archive = false }) {
  const { data, error, refetch } = useQuery({
    queryKey: ['ebook-pdf', archive, ebookId],
    queryFn: ({ signal }) => (archive ? fetchArchivePdf : fetchEbookPdf)(ebookId, signal),
    retry: false,
    gcTime: 0,
    staleTime: 300_000,
  })
  if (error) return <ReaderError error={error} retry={refetch} />
  if (!data) return <p role="status" className="text-sm text-ink-600">Opening the PDF…</p>
  return <PdfPages blob={data} filename={(archive ? 'archive-' : 'gutenberg-') + ebookId + '.pdf'} title={title} />
}

function PdfPages({ blob, filename, title }) {
  const [params] = useSearchParams()
  const [url, setUrl] = useState('')
  const [document, setDocument] = useState(null)
  const [page, setPage] = useState(() => {
    const requested = Number(params.get('page'))
    return Number.isSafeInteger(requested) && requested > 0 ? requested : 1
  })
  const [renderedPage, setRenderedPage] = useState(0)
  const [problem, setProblem] = useState('')
  const canvas = useRef(null)

  useEffect(() => {
    const pdfUrl = URL.createObjectURL(blob)
    setUrl(pdfUrl)
    let active = true
    let task
    async function load() {
      try {
        const [pdfjs, worker] = await Promise.all([
          import('pdfjs-dist/legacy/build/pdf.mjs'),
          import('pdfjs-dist/legacy/build/pdf.worker.min.mjs?url'),
        ])
        if (!active) return
        pdfjs.GlobalWorkerOptions.workerSrc = worker.default
        const data = new Uint8Array(await blob.arrayBuffer())
        if (!active) return
        const assets = new URL(import.meta.env.BASE_URL + 'pdfjs/', window.location.origin)
        task = pdfjs.getDocument({
          data,
          isEvalSupported: false,
          enableXfa: false,
          wasmUrl: new URL('wasm/', assets).href,
          cMapUrl: new URL('cmaps/', assets).href,
          standardFontDataUrl: new URL('standard_fonts/', assets).href,
          iccUrl: new URL('iccs/', assets).href,
        })
        const pdf = await task.promise
        if (active) {
          setPage(previous => Math.min(previous, pdf.numPages))
          setDocument(pdf)
        }
      } catch {
        if (active) setProblem('Folio couldn’t display this PDF. You can still download it.')
      }
    }
    load()
    return () => {
      active = false
      URL.revokeObjectURL(pdfUrl)
      task?.destroy().catch(() => {})
    }
  }, [blob])

  useEffect(() => {
    if (!document) return
    const output = canvas.current
    let active = true
    let task
    async function render() {
      try {
        const pdfPage = await document.getPage(page)
        if (!active) return
        const size = pdfPage.getViewport({ scale: 1 })
        const scale = Math.min(2, 1800 / Math.max(size.width, size.height))
        const viewport = pdfPage.getViewport({ scale })
        output.width = Math.ceil(viewport.width)
        output.height = Math.ceil(viewport.height)
        task = pdfPage.render({ canvas: output, viewport })
        await task.promise
        if (active) setRenderedPage(page)
      } catch {
        if (active) setProblem('Folio couldn’t draw this PDF page. You can still download the file.')
      }
    }
    render()
    return () => {
      active = false
      task?.cancel()
    }
  }, [document, page])

  function goToPage(next) {
    setProblem('')
    setPage(next)
  }

  return (
    <>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        {url && <a className="btn-secondary" href={url} download={filename}>Download PDF</a>}
        {document && (
          <nav aria-label="PDF pages" className="flex flex-wrap items-center gap-3">
            <button type="button" className="btn-secondary disabled:opacity-50" disabled={page === 1}
              onClick={() => goToPage(page - 1)}><ArrowLeft size={14} /> Previous</button>
            <span aria-live="polite" className="text-sm text-ink-600">Page {page} of {document.numPages}</span>
            <button type="button" className="btn-secondary disabled:opacity-50" disabled={page === document.numPages}
              onClick={() => goToPage(page + 1)}>Next <ArrowRight size={14} /></button>
          </nav>
        )}
      </div>
      {problem && <p role="alert" className="text-sm text-ink-700">{problem}</p>}
      {!problem && renderedPage !== page && <p role="status" className="text-sm text-ink-600">Rendering PDF page…</p>}
      {document && (
        <canvas key={page} ref={canvas} aria-label={title + ', PDF page ' + page} role="img"
          className={renderedPage === page ? 'card mx-auto block h-auto max-w-full' : 'hidden'} />
      )}
    </>
  )
}

function paginate(text) {
  const pages = []
  const pageSize = 6200
  for (let start = 0; start < text.length;) {
    let end = Math.min(start + pageSize, text.length)
    if (end < text.length) {
      const newline = text.lastIndexOf('\n', end)
      if (newline > start + pageSize / 2) end = newline + 1
      if (/[\uD800-\uDBFF]/.test(text[end - 1])) end += 1
    }
    pages.push(text.slice(start, end))
    start = end
  }
  return pages
}

function ReadingView({ book }) {
  const [pages] = useState(() => paginate(book.text))
  const heading = useRef(null)
  const key = 'folio.reader.' + book.id + ':' + book.text.length
  const [page, setPage] = useState(() => {
    try {
      const saved = Number(localStorage.getItem(key))
      if (Number.isInteger(saved) && saved >= 0 && saved < pages.length) return saved
    } catch { /* Storage may be disabled. */ }
    return 0
  })

  function turnTo(next) {
    setPage(next)
    try { localStorage.setItem(key, String(next)) } catch { /* Reading still works. */ }
    heading.current?.focus()
  }

  return (
    <>
      <article ref={heading} tabIndex={-1} aria-label="Ebook text"
        className="card whitespace-pre-wrap break-words p-5 font-display text-lg leading-8 text-ink-900 sm:p-9">
        {pages[page]}
      </article>
      <nav aria-label="Ebook pages" className="mt-5 flex flex-wrap items-center justify-between gap-3">
        <button type="button" className="btn-secondary disabled:opacity-50" disabled={page === 0} onClick={() => turnTo(page - 1)}>
          <ArrowLeft size={14} /> Previous
        </button>
        <span aria-live="polite" className="text-sm text-ink-600">Page {page + 1} of {pages.length}</span>
        <button type="button" className="btn-secondary disabled:opacity-50"
          disabled={page === pages.length - 1} onClick={() => turnTo(page + 1)}>
          Next <ArrowRight size={14} />
        </button>
      </nav>
    </>
  )
}

function ReaderError({ error, retry }) {
  const message = typeof error.userMessage === 'string' ? error.userMessage : 'Could not load the ebook.'
  const status = error.response?.status || 0
  return (
    <div role="alert" className="card flex flex-wrap items-center gap-3 p-4 text-sm text-ink-700">
      <p>{message}</p>
      {(status === 0 || status >= 500) && <button className="btn-secondary" onClick={() => retry()}>Try again</button>}
    </div>
  )
}
