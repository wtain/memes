import { useContext } from "react"
import { FeaturesContext } from "../features/useFeature"
import { useAuth } from "./useAuth"

/** A signed-out visitor of a prod build. Controls that call a route needing an account are hidden from one. */
export function useIsGuest(): boolean {
  const { stage } = useContext(FeaturesContext)
  const { status } = useAuth()
  return stage === "prod" && status === "anonymous"
}
