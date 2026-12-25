import { useI18n } from "../../i18n/useI18n"
import { MESSAGE_LIMIT } from "../../reply/types"

type Props = {
  value: string
  onChange: (value: string) => void
  onSubmit: () => void
}

export default function MessageBox({ value, onChange, onSubmit }: Props) {
  const { t } = useI18n()
  const blank = value.trim() === ""
  const atLimit = value.length >= MESSAGE_LIMIT

  return (
    <form
      className="rounded-xl bg-white p-4 shadow-sm"
      onSubmit={(e) => {
        e.preventDefault()
        if (!blank) onSubmit()
      }}
    >
      <label htmlFor="reply-message" className="mb-1 block font-medium">
        {t("reply.message.label")}
      </label>
      <textarea
        id="reply-message"
        value={value}
        maxLength={MESSAGE_LIMIT}
        rows={4}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
            e.preventDefault()
            if (!blank) onSubmit()
          }
        }}
        aria-describedby="reply-message-hint reply-message-count"
        className="w-full rounded-md border px-3 py-2"
        placeholder={t("reply.message.placeholder")}
      />
      <div className="mt-1 flex items-center justify-between text-sm">
        <span id="reply-message-hint" className="text-gray-500">{t("reply.message.hint")}</span>
        <span>
          {atLimit && <span className="mr-2 text-red-600">{t("reply.message.truncated", { limit: MESSAGE_LIMIT })}</span>}
          <span id="reply-message-count" className={atLimit ? "font-medium text-red-600" : "text-gray-500"}>
            {value.length}/{MESSAGE_LIMIT}
          </span>
        </span>
      </div>
      <p role="status" className="sr-only">{atLimit ? t("reply.message.limitReached", { limit: MESSAGE_LIMIT }) : ""}</p>
      <button
        type="submit"
        disabled={blank}
        className="mt-3 min-h-11 rounded-md bg-blue-600 px-4 py-2 font-medium text-white disabled:opacity-50"
      >
        {t("reply.message.submit")}
      </button>
    </form>
  )
}
