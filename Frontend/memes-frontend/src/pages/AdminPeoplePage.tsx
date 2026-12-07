import { useContext, useId, useState } from "react"
import type { MemesApi } from "../api/MemesApi"
import { useAuth } from "../auth/useAuth"
import { FeaturesContext } from "../features/useFeature"
import { SELF_MESSAGE, usePeople, type Role } from "../people/usePeople"
import { Button } from "../ui"

type Props = { memesApi: MemesApi }

const ROLES: Role[] = ["user", "contributor", "admin"]

function formatTime(value: string | null): string {
  if (value === null) return "never"
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}

export default function AdminPeoplePage({ memesApi }: Props) {
  const { stage } = useContext(FeaturesContext)
  const { user: me } = useAuth()
  const people = usePeople(memesApi)
  const readOnly = stage !== "prod"
  const [email, setEmail] = useState("")
  const [role, setRole] = useState<Role>("user")
  const [created, setCreated] = useState(false)
  const emailId = useId()
  const roleId = useId()

  // The sign-in answer carries a display name only, so the own row is matched by it (the server refuses a self change anyway).
  const isSelf = (name: string) => !readOnly && me !== null && me.displayName === name
  const origin = window.location.origin

  async function submitInvite(event: React.FormEvent) {
    event.preventDefault()
    setCreated(false)
    if (await people.createInvite(email, role)) {
      setCreated(true)
      setEmail("")
    }
  }

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold">People</h1>

      {readOnly && <p className="text-sm text-gray-700">People are managed on prod.</p>}

      {people.error !== null && (
        <p role="alert" className="rounded border border-red-300 bg-red-50 p-3 text-red-800">{people.error}</p>
      )}
      {people.failed && (
        <p role="alert" className="rounded border border-red-300 bg-red-50 p-3 text-red-800">Something went wrong.</p>
      )}
      {people.loading && <p className="text-sm text-gray-500">Loading…</p>}

      <section className="rounded border bg-white p-4 overflow-x-auto" aria-labelledby="people-heading">
        <h2 id="people-heading" className="font-medium mb-2">People</h2>
        <table className="w-full text-left text-sm">
          <thead>
            <tr>
              <th scope="col">Name</th><th scope="col">Email</th><th scope="col">Role</th>
              <th scope="col">Status</th><th scope="col">Last login</th>
              {!readOnly && <th scope="col">Actions</th>}
            </tr>
          </thead>
          <tbody>
            {people.users.map((u) => {
              const self = isSelf(u.displayName)
              return (
                <tr key={u.id} className="border-t">
                  <td>{u.displayName}</td>
                  <td>{u.email}</td>
                  <td>
                    {readOnly ? u.role : (
                      <select
                        aria-label={`Role of ${u.displayName}`}
                        value={u.role}
                        disabled={self || people.busy}
                        title={self ? SELF_MESSAGE : undefined}
                        className="min-h-11 rounded border px-2"
                        onChange={(e) => void people.changeRole(u.id, e.target.value as Role)}
                      >
                        {ROLES.map((r) => <option key={r} value={r}>{r}</option>)}
                      </select>
                    )}
                  </td>
                  <td>{u.status}</td>
                  <td>{formatTime(u.lastLoginAt)}</td>
                  {!readOnly && (
                    <td className="space-x-2">
                      {u.status === "active" ? (
                        <Button
                          aria-label={`Disable ${u.displayName}`}
                          disabled={self || people.busy}
                          title={self ? SELF_MESSAGE : undefined}
                          onClick={() => void people.disable(u.id)}
                        >
                          Disable
                        </Button>
                      ) : (
                        <Button aria-label={`Enable ${u.displayName}`} disabled={people.busy} onClick={() => void people.enable(u.id)}>
                          Enable
                        </Button>
                      )}
                      <Button
                        aria-label={`Sign out everywhere ${u.displayName}`}
                        disabled={people.busy}
                        onClick={() => void people.signOutEverywhere(u.id)}
                      >
                        Sign out everywhere
                      </Button>
                      {self && <span className="text-xs text-gray-600">{SELF_MESSAGE}</span>}
                    </td>
                  )}
                </tr>
              )
            })}
          </tbody>
        </table>
      </section>

      <section className="rounded border bg-white p-4 overflow-x-auto" aria-labelledby="invites-heading">
        <h2 id="invites-heading" className="font-medium mb-2">Invites</h2>
        <table className="w-full text-left text-sm">
          <thead>
            <tr>
              <th scope="col">Email</th><th scope="col">Role</th><th scope="col">State</th>
              <th scope="col">Expires</th>
              {!readOnly && <th scope="col">Actions</th>}
            </tr>
          </thead>
          <tbody>
            {people.invites.map((i) => (
              <tr key={i.id} className="border-t">
                <td>{i.email}</td>
                <td>{i.role}</td>
                <td>{i.state}</td>
                <td>{formatTime(i.expiresAt)}</td>
                {!readOnly && (
                  <td>
                    {i.state === "open" && (
                      <Button aria-label={`Revoke invite ${i.email}`} disabled={people.busy} onClick={() => void people.revokeInvite(i.id)}>
                        Revoke
                      </Button>
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      {!readOnly && (
        <section className="rounded border bg-white p-4" aria-labelledby="invite-form-heading">
          <h2 id="invite-form-heading" className="font-medium mb-2">Invite someone</h2>
          <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => void submitInvite(e)}>
            <div>
              <label htmlFor={emailId} className="block text-sm">Email</label>
              <input
                id={emailId}
                type="email"
                required
                autoComplete="off"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="min-h-11 rounded border px-2"
              />
            </div>
            <div>
              <label htmlFor={roleId} className="block text-sm">Role</label>
              <select id={roleId} value={role} onChange={(e) => setRole(e.target.value as Role)} className="min-h-11 rounded border px-2">
                {ROLES.map((r) => <option key={r} value={r}>{r}</option>)}
              </select>
            </div>
            <Button type="submit" variant="primary" disabled={people.busy}>Create invite</Button>
          </form>
          {created && (
            <div className="mt-3 space-y-1 text-sm" role="status">
              <p>
                Sign-in link: <a className="underline" href={`${origin}/signin`}>{`${origin}/signin`}</a>
              </p>
              <p>{`Sign in with this Google account at ${origin}`}</p>
            </div>
          )}
        </section>
      )}
    </div>
  )
}
