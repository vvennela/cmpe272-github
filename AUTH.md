# ShuttleScope accounts

Administrators create employee and driver accounts in the admin portal. Riders and drivers use `/login/employee`, and admins use `/login/admin`. The shared `/login` page accepts any active account. Admins go directly to the operations portal from the admin sign-in page. Access to operations and GPS routes is still checked on the server.

## Account data

- Sign-in emails are normalized to lowercase and checked against a case-insensitive unique database index. Existing accounts without an email need an administrator to provision one.
- Passwords use salted scrypt hashes. New passwords are 15–128 characters. The account editor requires the current password before accepting a new one. Email ownership verification and password reset are unavailable.
- The signed-in account editor can update name, email and password. Employees can also save home details and view their assigned hub and route. Driver management and employee assignments are available from the admin portal.

## Sessions and requests

- Login and logout POST requests require a session-bound CSRF token. Successful login rotates the token and starts an eight-hour session. Cookies are HttpOnly and SameSite=Lax. Deployed HTTPS environments set `SESSION_COOKIE_SECURE=true`.
- The three sign-in paths share a limit of five attempts per minute per client address. Login reports the same 401 message for unknown emails and incorrect passwords. Form POST bodies are limited to 16 KiB.
- Sign-in forms support standard browser submission and JSON-enhanced submission. JSON responses return an error object or a server-selected destination. Arbitrary redirect targets are ignored.
- HTML and auth responses use `Cache-Control: no-store`. Shuttle GPS positions require an authenticated session.
- `SESSION_SECRET` stays in local or deployment configuration. The isolated class demo uses sample accounts and its own database. See [the class demo runbook](CLASS_DEMO.md).
