import { useQuery, useQueryClient } from '@tanstack/react-query'
import { fetchSession, fetchShelf, recordSearch } from './api'

export const shelfStatuses = [
  ['want_to_read', 'Want to Read'],
  ['reading', 'Reading'],
  ['finished', 'Finished'],
]

export const accountKey = (user, ...parts) => ['account', user?.id, ...parts]

export function useSession() {
  return useQuery({ queryKey: ['session'], queryFn: fetchSession, staleTime: 30_000, retry: false })
}

export function useShelf(user) {
  return useQuery({ queryKey: accountKey(user, 'shelf'), queryFn: fetchShelf, enabled: !!user })
}

export function useSearchLogging() {
  const client = useQueryClient()
  const user = useSession().data?.user
  return (payload) => {
    if (user?.preferences.save_search_history && payload.q) {
      recordSearch({ ...payload, q: payload.q.slice(0, 160) })
        .then(() => client.invalidateQueries({ queryKey: accountKey(user, 'search-history') }))
        .catch(() => {})
    }
  }
}

export function accountError(error) {
  const detail = error?.userMessage
  if (typeof detail === 'string') return detail
  return Array.isArray(detail) && detail[0]?.msg ? detail[0].msg : 'The request could not be completed.'
}
