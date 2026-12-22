import { createContext, useContext } from 'react'
import type { Client } from '../api/client.ts'
import type { ServiceConfig } from '../config/services.ts'
import type { Session } from './session.ts'

export interface AppContextValue {
  svc: ServiceConfig
  client: Client
  session: Session
  /** Call when a request answers 401: back to the sign-in card. */
  onUnauthorized: (message: string) => void
}

export const AppContext = createContext<AppContextValue | null>(null)

export function useApp(): AppContextValue {
  const value = useContext(AppContext)
  if (!value) throw new Error('useApp outside AppContext')
  return value
}
