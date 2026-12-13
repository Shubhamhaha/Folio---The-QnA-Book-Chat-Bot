import { useMutation, useQueryClient } from '@tanstack/react-query'
import { accountError, accountKey, shelfStatuses, useSession, useShelf } from '../utils/account'
import { removeShelfItem, setShelfStatus } from '../utils/api'

export default function ShelfControl({ bookId }) {
  const user = useSession().data?.user
  const shelf = useShelf(user)
  const client = useQueryClient()
  const update = useMutation({
    mutationFn: (status) => status ? setShelfStatus(bookId, status) : removeShelfItem(bookId),
    onSuccess: () => Promise.all([
      client.invalidateQueries({ queryKey: accountKey(user, 'shelf') }),
      client.invalidateQueries({ queryKey: accountKey(user, 'recommendations') }),
    ]),
  })
  if (!user) return null
  const current = shelf.data?.find(item => item.book.id === bookId)?.status || ''
  return (
    <div>
      <select
        aria-label="My shelf reading status"
        value={current}
        onChange={(event) => update.mutate(event.target.value)}
        disabled={shelf.isPending || update.isPending}
        className="input-field w-auto text-xs"
      >
        <option value="">{current ? 'Remove from my shelf' : 'Save to my shelf'}</option>
        {shelfStatuses.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select>
      {update.error && <p role="alert" className="mt-1 text-xs text-red-700">{accountError(update.error)}</p>}
    </div>
  )
}
