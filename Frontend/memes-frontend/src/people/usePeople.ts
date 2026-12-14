import { useEffect, useState } from "react"
import type { MemesApi } from "../api/MemesApi"
import { PeopleRequestError } from "../api/errors"
import type { PeopleInvite, PeopleUser } from "../types/generated/all"

export type Role = PeopleUser["role"]

export const SELF_MESSAGE = "You cannot change your own access."
export const GENERIC_MESSAGE = "Something went wrong."

const MESSAGES: Record<string, string> = {
  self: SELF_MESSAGE,
  last_admin: "At least one admin must stay active.",
  invite_exists: "This email already has an open invite.",
  user_exists: "This email already has an account.",
  bad_email: "This email is not valid.",
  not_found: "It was already changed; the list has been reloaded.",
}

/** A fixed message per reason code. The server's own text never reaches the page. */
export function messageFor(error: unknown): string {
  if (error instanceof PeopleRequestError && error.code !== undefined) {
    return Object.hasOwn(MESSAGES, error.code) ? MESSAGES[error.code] : GENERIC_MESSAGE
  }
  return GENERIC_MESSAGE
}

type Loaded = { users: PeopleUser[]; invites: PeopleInvite[] } | "failed"

export function usePeople(memesApi: MemesApi) {
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let cancelled = false
    Promise.all([memesApi.listPeopleUsers(), memesApi.listPeopleInvites()]).then(
      ([users, invites]) => { if (!cancelled) setLoaded({ users: users.users, invites: invites.invites }) },
      () => { if (!cancelled) setLoaded("failed") },
    )
    return () => { cancelled = true }
  }, [memesApi, reloadKey])

  /** Runs one write, shows a fixed message when it is refused, and reloads both lists either way. */
  async function run<T>(call: () => Promise<T>): Promise<T | undefined> {
    setError(null)
    setBusy(true)
    try {
      return await call()
    } catch (e) {
      setError(messageFor(e))
      return undefined
    } finally {
      setBusy(false)
      setReloadKey((key) => key + 1)
    }
  }

  return {
    users: loaded === null || loaded === "failed" ? [] : loaded.users,
    invites: loaded === null || loaded === "failed" ? [] : loaded.invites,
    loading: loaded === null,
    failed: loaded === "failed",
    error,
    busy,
    changeRole: (id: string, role: Role) => run(() => memesApi.changePersonRole(id, role)),
    disable: (id: string) => run(() => memesApi.disablePerson(id)),
    enable: (id: string) => run(() => memesApi.enablePerson(id)),
    signOutEverywhere: (id: string) => run(() => memesApi.revokePersonSessions(id)),
    revokeInvite: (id: string) => run(() => memesApi.revokePeopleInvite(id)),
    createInvite: async (email: string, role: Role): Promise<boolean> =>
      (await run(() => memesApi.createPeopleInvite({ email: email.trim().toLowerCase(), role }))) !== undefined,
  }
}
