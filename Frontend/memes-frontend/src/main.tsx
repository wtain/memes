import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import { RouterProvider } from "react-router-dom"
import { router } from "./app/router"
import { AuthProvider } from "./auth/AuthProvider"
import { FeaturesProvider } from "./features/FeaturesProvider"
import { I18nProvider } from "./i18n/I18nProvider"
import { ToastProvider } from "./ui"
import "./index.css"

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <I18nProvider>
      <FeaturesProvider>
        <AuthProvider>
          <ToastProvider>
            <RouterProvider router={router} />
          </ToastProvider>
        </AuthProvider>
      </FeaturesProvider>
    </I18nProvider>
  </StrictMode>
)
