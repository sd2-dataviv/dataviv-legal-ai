import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { loadPlatformConfig, platformSignInOn, signIn } from "./platformAuth";
import "./styles.css";

// Sign in with the platform before anything renders, so the first requests already carry the session.
async function start(): Promise<void> {
  await loadPlatformConfig();
  const user = platformSignInOn() ? await signIn() : null;
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <App platform={platformSignInOn()} signedIn={user} />
    </StrictMode>,
  );
}
void start();
