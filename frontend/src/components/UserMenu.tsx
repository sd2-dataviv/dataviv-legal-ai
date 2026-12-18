import { useEffect, useRef, useState, type ReactNode } from "react";
import type { Identity } from "../api";

const ROLE: Record<string, string> = {
  partner: "Partner",
  associate: "Associate",
  paralegal: "Paralegal",
  admin: "Administrator",
  client: "Client",
};

export function roleName(role: string): string {
  return ROLE[role] ?? role.charAt(0).toUpperCase() + role.slice(1);
}

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase() || "?";
}

/** The signed-in person, top right: who they are, their firm, and signing out. */
export function UserMenu(props: { current: Identity; onSignOut: (() => void) | null; switcher: ReactNode }) {
  const { current } = props;
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);

  return (
    <div className="user-menu" ref={box}>
      <button className="user-button" aria-haspopup="true" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span className="avatar" aria-hidden="true">
          {initials(current.name)}
        </span>
        <span className="user-text">
          <span className="user-name">{current.name}</span>
          <span className="user-role">{roleName(current.role)}</span>
        </span>
        <span className="user-caret" aria-hidden="true">
          ▾
        </span>
      </button>
      {open && (
        <div className="user-panel" role="dialog" aria-label="Your account">
          <div className="user-panel-head">
            <span className="avatar avatar-large" aria-hidden="true">
              {initials(current.name)}
            </span>
            <div>
              <strong>{current.name}</strong>
              {current.email && <div className="muted">{current.email}</div>}
              <div className="muted">
                {roleName(current.role)}
                {current.firm_name ? ` · ${current.firm_name}` : ""}
              </div>
            </div>
          </div>
          {props.switcher}
          {props.onSignOut && (
            <button className="btn user-signout" onClick={props.onSignOut}>
              Sign out
            </button>
          )}
        </div>
      )}
    </div>
  );
}
