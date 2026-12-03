import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createApi } from "./api";
import { App } from "./App";
import { createAuth } from "./auth";
import { loadConfig } from "./config";
import "./styles.css";

const config = loadConfig(import.meta.env);
const auth = createAuth(config);
const api = createApi({
  baseUrl: config.apiUrl,
  getAccessToken: () => auth.getAccessToken(),
  onUnauthorized: () => void auth.signIn(window.location.hash),
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App auth={auth} api={api} />
  </StrictMode>,
);
