import { createContext, useContext } from "react"
import type { Role } from "../features/capabilities"

export type AuthStatus = "loading" | "anonymous" | "signedIn" | "unavailable"
export type AuthUser = { displayName: string; role: Role }

export type AuthValue = {
  status: AuthStatus
  user: AuthUser | null
  signIn(next?: string): void
  signOut(): Promise<void>
  refresh(): Promise<void>
}

export const AuthContext = createContext<AuthValue>({
  status: "loading", user: null, signIn: () => undefined, signOut: async () => undefined, refresh: async () => undefined,
})

export function useAuth(): AuthValue {
  return useContext(AuthContext)
}
