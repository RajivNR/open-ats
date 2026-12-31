import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { AuthProvider } from "./auth";
import { AppErrorBoundary } from "./components/AppErrorBoundary";
import "./styles.css";
import "./workspace.css";
import "./workspace-ux.css";
import "./design-system.css";
import "@fontsource-variable/figtree/wght.css";
import "./studio.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AppErrorBoundary><AuthProvider>
      <App />
    </AuthProvider></AppErrorBoundary>
  </StrictMode>,
);
