# Step 8 — Platform sign-in (SSO) on WorkflowHub

People who are signed in to the platform open Dataviv AI OS without a second login. The **platform token is the
session**: the console sends it on every call and the API asks the platform's auth service whose it is. There is no
session of our own, and the demo logins are switched off.

## How it works
1. The platform's gate checks the person's sign-in and puts their token in the page (`window.__wfhSso`).
2. Before anything renders, the console (`frontend/src/platformAuth.ts`) posts it to `/api/auth/platform-session`.
3. Every request carries `Authorization: Bearer <platform token>`, and the live editor carries it in its WebSocket
   sub-protocol. The API checks it with `GET {WFH_AUTH_SERVICE_URL}/tokens/details`, cached for 60 seconds.
4. After a 401 the console signs in again once and repeats the request. If someone else is now signed in to the
   platform, the page starts afresh as them.

| Endpoint | Use |
|---|---|
| `GET /api/auth/platform-config` | Public. `{"sso_enabled": true}` tells the gate to sign people in |
| `POST /api/auth/platform-session` | Automatic sign-in with the platform token |
| `POST /api/auth/login` | Fallback form: platform e-mail and password, passed to the auth service, never stored or logged |
| `GET /api/auth/me` | Who is signed in |

A refused token is 401. An auth service that is down or failing is 503: nobody is let in, and nobody is told that
their password is wrong.

## Who people become (`platform_sign_in()`, migration 0014)
- People are known by the platform's user id (`users.platform_id`), not by e-mail, which can change hands.
- On first sight, an existing active account with the same e-mail is linked. Otherwise an account is created in the
  workspace firm with the role in `DATAVIV_PLATFORM_NEW_USER_ROLE`.
- An account that is switched off, or that already belongs to another platform user, is never handed over (403).
- The first sign-in is written to the audit trail.

## Settings
| Setting | Platform compose | Meaning |
|---|---|---|
| `DATAVIV_PLATFORM_SSO` | `true` | Platform sign-in on; dev identities and dev tokens off, whatever `DATAVIV_ENV` is |
| `DATAVIV_PLATFORM_NEW_USER_ROLE` | `associate` | Role for someone new; empty = only existing accounts get in |
| `DATAVIV_PLATFORM_ROLES` | empty | `"asha@firm.in=partner,it@firm.in=admin"`, applied at each request |
| `DATAVIV_PLATFORM_FIRM_NAME` | `Dataviv Legal` | Name of the workspace firm, used once when it is created |

An associate sees only the matters they open or are added to. Creating playbooks, workflows and agents, and approving
steps that need a firm partner, takes a **partner**, so name at least one in `DATAVIV_PLATFORM_ROLES`. Taking someone
out of the list later does not lower their role; list them with the lower role instead.

`WFH_AUTH_SERVICE_URL`, `WFH_APP_KEY`, `WFH_APP_API_SECRET` and `WFH_APP_API_AUDIENCE` are set by WorkflowHub and are
never written in our files.

## Checks after upload
1. `docker exec <web container> printenv WFH_AUTH_SERVICE_URL` prints `http://host.docker.internal:5001/api`.
2. `https://<app>.instavivai.com/api/auth/platform-config` answers `{"sso_enabled":true}`.
3. Sign in to the platform and open the app from there: it opens with your name at the top right and no form.
4. Sign out in the app and reload: the form stays. A new platform login signs in by itself.

Tests: `backend/tests/test_platform_sso.py`, `backend/tests/test_platform_api.py`.
