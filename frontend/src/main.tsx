import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { GuestView } from "./components/GuestView";
import { loadPlatformConfig, platformSignInOn, signIn } from "./platformAuth";
import "./styles.css";

// Sign in with the platform before anything renders, so the first requests already carry the session.
async function start(): Promise<void> {
  // A guest link (#/guest/<token>): someone outside the firm, with no sign-in at all.
  const guest = window.location.hash.match(/^#\/guest\/([A-Za-z0-9_-]{20,200})$/);
  if (guest) {
    createRoot(document.getElementById("root")!).render(
      <StrictMode>
        <GuestView token={guest[1]} />
      </StrictMode>,
    );
    return;
  }
  await loadPlatformConfig();
  const user = platformSignInOn() ? await signIn() : null;
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <App platform={platformSignInOn()} signedIn={user} />
    </StrictMode>,
  );
}
void start();
