import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";
import { App } from "./App";

try {
  if (localStorage.getItem("tracecode.theme") === "dark") document.documentElement.dataset.theme = "dark";
} catch { /* Storage can be disabled in a webview. */ }

const rootEl = document.getElementById("root");
if (rootEl) {
  createRoot(rootEl).render(
    <StrictMode>
      <App />
    </StrictMode>
  );
}
