import { render, screen } from "@testing-library/react"
import { diffWords } from "./diffWords"
import NoteDiff from "./NoteDiff"

describe("diffWords", () => {
  it("marks added, removed and unchanged words", () => {
    expect(diffWords("the cat sat", "the dog sat down")).toEqual([
      { kind: "same", text: "the" },
      { kind: "del", text: "cat" },
      { kind: "add", text: "dog" },
      { kind: "same", text: "sat" },
      { kind: "add", text: "down" },
    ])
  })

  it("treats an empty side as all added or all removed", () => {
    expect(diffWords("", "a b")).toEqual([{ kind: "add", text: "a" }, { kind: "add", text: "b" }])
    expect(diffWords("a b", "")).toEqual([{ kind: "del", text: "a" }, { kind: "del", text: "b" }])
    expect(diffWords("", "")).toEqual([])
  })

  it("ignores whitespace differences", () => {
    expect(diffWords("a  b\n c", "a b c").every((p) => p.kind === "same")).toBe(true)
  })
})

describe("NoteDiff", () => {
  it("renders removed words in del and added words in ins", () => {
    const { container } = render(<NoteDiff before="red car" after="blue car" />)
    expect(container.querySelector("del")).toHaveTextContent("red")
    expect(container.querySelector("ins")).toHaveTextContent("blue")
    expect(screen.getByText("car")).toBeInTheDocument()
  })

  it("renders hostile text as text, never as markup", () => {
    const { container } = render(<NoteDiff before="" after={'<img src=x onerror="alert(1)"> hi'} />)
    expect(container.querySelector("img")).toBeNull()
    expect(container.textContent).toContain("<img src=x")
  })
})
