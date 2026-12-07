import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { StrictMode, useState } from "react"
import { DialogShell } from "./DialogShell"

function Harness() {
  const [open, setOpen] = useState(false)
  return (
    <StrictMode>
      <button onClick={() => setOpen(true)}>Open</button>
      {open && (
        <DialogShell title="T" onClose={() => setOpen(false)}>
          <input aria-label="first" />
          <button>last</button>
        </DialogShell>
      )}
    </StrictMode>
  )
}

describe("DialogShell focus handling", () => {
  it("moves focus in, wraps Tab and Shift+Tab, and returns focus to the trigger on close", async () => {
    render(<Harness />)
    const trigger = screen.getByRole("button", { name: "Open" })
    await userEvent.click(trigger)
    expect(screen.getByLabelText("first")).toHaveFocus()

    await userEvent.tab()
    expect(screen.getByRole("button", { name: "last" })).toHaveFocus()
    await userEvent.tab()
    expect(screen.getByLabelText("first")).toHaveFocus()
    await userEvent.tab({ shift: true })
    expect(screen.getByRole("button", { name: "last" })).toHaveFocus()

    await userEvent.keyboard("{Escape}")
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })
})
