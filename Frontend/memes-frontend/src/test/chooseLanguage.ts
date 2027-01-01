import { fireEvent, screen, within } from "@testing-library/react"

/** Opens the language switch and picks a language by its own name. */
export function chooseLanguage(name: "English" | "Русский"): void {
  const group = screen.getByRole("group", { name: /^(Language|Язык)$/ })
  fireEvent.click(within(group).getByRole("button"))
  fireEvent.click(screen.getByRole("menuitemradio", { name }))
}
