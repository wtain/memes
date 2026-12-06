import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import { RouterProvider } from "react-router-dom"
import { router } from "./app/router"
import { AuthProvider } from "./auth/AuthProvider"
import { FeaturesProvider } from "./features/FeaturesProvider"
import { ToastProvider } from "./ui"
import "./index.css"

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <FeaturesProvider>
      <AuthProvider>
        <ToastProvider>
          <RouterProvider router={router} />
        </ToastProvider>
      </AuthProvider>
    </FeaturesProvider>
  </StrictMode>
)
