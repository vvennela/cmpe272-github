"""User login, logout, and role-based access decorators."""
from functools import wraps
import hmac
import secrets

from flask import (
    Blueprint, current_app, g, jsonify, redirect, render_template, request,
    session, url_for,
)
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import Forbidden
from werkzeug.security import check_password_hash, generate_password_hash

from backend.database import db
from backend.models import User
from backend.repositories import user_repository
from backend.services.validation import EMAIL_MAX, PASSWORD_MAX, normalize_email


auth = Blueprint("auth", __name__)
limiter = Limiter(key_func=get_remote_address, default_limits=[])
# Equal-cost password verification for an unknown email.
DUMMY_HASH = generate_password_hash(secrets.token_urlsafe(32), method="scrypt")


# Return the active session's CSRF token, generating one on first access.
def csrf_token():
    if not current_app.secret_key:
        return ""
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


# Return True when the caller prefers JSON or targets an /api/ endpoint.
def wants_json():
    return request.accept_mimetypes.best == "application/json" or request.path.startswith("/api/")


def verify_csrf():
    """Validate CSRF token from form field, JSON payload, or X-CSRF-Token header."""
    if not current_app.secret_key:
        return False
    expected = session.get("csrf_token", "")
    supplied = (
        request.headers.get("X-CSRF-Token")
        or request.form.get("csrf_token")
        or ""
    )
    if not supplied and request.is_json:
        body = request.get_json(silent=True)
        if isinstance(body, dict) and isinstance(body.get("csrf_token"), str):
            supplied = body["csrf_token"]
    return bool(expected) and hmac.compare_digest(supplied.encode(), expected.encode())


def require_csrf():
    """Reject a state-changing API request that lacks this session's CSRF token."""
    if not verify_csrf():
        raise Forbidden("Invalid or missing CSRF token.")


def login_required(view):
    """Require an active authenticated user session."""
    # Enforce authenticated session presence before invoking the protected view.
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            if wants_json():
                return jsonify(error="Authentication required."), 401
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)

    return wrapped


def roles_required(*roles):
    """Require an active authenticated user holding one of the allowed roles."""
    allowed = set(roles)

    # Bind the allowed role set around the decorated view function.
    def decorator(view):
        # Reject unauthenticated or unauthorized callers before running the protected view.
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                if wants_json():
                    return jsonify(error="Authentication required."), 401
                return redirect(url_for("auth.login"))
            if g.user.role not in allowed:
                if wants_json():
                    return jsonify(error="You do not have permission to access this resource."), 403
                return render_template(
                    "account.html",
                    mode="login",
                    errors={},
                    values={},
                    message="You do not have permission to access that page.",
                ), 403
            return view(*args, **kwargs)

        return wrapped

    return decorator


# Render the login template or return structured field errors for JSON callers.
def account_page(mode="login", errors=None, message=None, status=200):
    errors = errors or {}
    if request.method == "POST" and wants_json():
        return jsonify(error=message or "Check the highlighted fields.", errors=errors), status
    values = {"email": request.form.get("email", "")[:EMAIL_MAX]}
    return render_template("account.html", mode="login", errors=errors,
                           message=message, values=values,
                           portal=(request.view_args or {}).get('portal')), status


# Establish a permanent authenticated session after login and redirect to dashboard.
def start_session(user):
    """Replace any previous session state with a fresh signed-in session and CSRF token."""
    session.clear()
    session["user_id"] = user.id
    session.permanent = True
    csrf_token()


def signed_in(user, destination="dashboard"):
    start_session(user)
    if wants_json():
        return jsonify(redirect=url_for(destination))
    return redirect(url_for(destination), code=303)


# Populate flask.g.user from the session cookie for pages and identity-aware APIs.
@auth.before_app_request
def load_user():
    g.user = None
    # APIs that don't use identity shouldn't require an account-table query.
    user_id = session.get("user_id")
    if user_id is not None and (
        request.path in ("/api/map/shuttles", "/api/map/places")
        or not request.path.startswith(("/static/", "/api/map/"))
    ):
        try:
            if type(user_id) is int:
                g.user = db.session.get(User, user_id)
            if g.user is None or not g.user.is_active:
                g.user = None
                session.clear()
        except SQLAlchemyError:
            db.session.rollback()
            # Keep the session for a retry; never log account data or credentials.
            g.account_unavailable = True


# Expose current_user and csrf_token helpers to all Jinja templates.
@auth.app_context_processor
def account_context():
    return {"current_user": getattr(g, "user", None), "csrf_token": csrf_token}


# Reject auth POSTs missing a server secret key or valid CSRF form token.
@auth.before_request
def protect_account_requests():
    if not current_app.secret_key:
        return account_page("login", message="Accounts are unavailable. Configure the server session key and try again.", status=503)
    if request.method == "POST":
        request.max_content_length = 16384
        supplied = request.form.get("csrf_token", "")
        expected = session.get("csrf_token", "")
        if not expected or not hmac.compare_digest(supplied.encode(), expected.encode()):
            return account_page("login", message="Your session expired. Reload this page and try again.", status=403)


# Roll back failed DB operations during auth requests and show a safe error page.
@auth.errorhandler(SQLAlchemyError)
def account_database_error(error):
    db.session.rollback()
    current_app.logger.error("Account database unavailable (%s)", type(error).__name__)
    return account_page("login", message="Accounts are temporarily unavailable. Try again shortly.", status=503)


# Handle oversized auth POST payloads (HTTP 413) with a user-friendly message.
@auth.errorhandler(413)
def body_too_large(error):
    if wants_json():
        return jsonify(error="The form is too large. Shorten your entries and try again.", errors={}), 413
    return render_template("account.html", mode="login", errors={}, values={}, message="The form is too large. Shorten your entries and try again."), 413


# Handle rate-limited login requests (HTTP 429).
@auth.errorhandler(429)
def too_many_requests(error):
    return account_page("login", message="Too many attempts. Wait a minute, then try again.", status=429)


# Disable browser/proxy caching and MIME sniffing on auth responses.
@auth.after_request
def no_account_cache(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


# Render the login form or authenticate an existing active user with constant-time check.
@auth.route("/login", methods=["GET", "POST"])
@auth.route("/login/<any(admin,employee):portal>", methods=["GET", "POST"])
@limiter.shared_limit("5 per minute", scope="account-login", methods=["POST"])
def login(portal=None):
    if g.user:
        destination = "admin.admin_portal" if portal == "admin" and g.user.role == "ADMIN" else "dashboard"
        return redirect(url_for(destination))
    if request.method == "GET":
        return account_page("login")
    password = request.form.get("password", "")
    try:
        email = normalize_email(request.form.get("email", ""))
    except ValueError:
        email = None
    # Matches the case-insensitive unique index; older rows may store mixed-case email.
    user = user_repository.get_by_email(email)
    if not password or len(password) > PASSWORD_MAX:
        valid = False
    elif user:
        valid = user.check_password(password)
    else:
        check_password_hash(DUMMY_HASH, password)
        valid = False
    if not valid:
        return account_page("login", message="Email or password is incorrect.", status=401)
    if not user.is_active:
        return account_page("login", message="This account is deactivated. Contact an administrator.", status=403)
    if portal == "admin" and user.role != "ADMIN":
        return account_page("login", message="Use employee sign in for this account.", status=403)
    if portal == "employee" and user.role == "ADMIN":
        return account_page("login", message="Use admin sign in for this account.", status=403)
    return signed_in(user, "admin.admin_portal" if portal == "admin" else "dashboard")


# Clear the user session cookie and return JSON redirect or HTTP redirect to dashboard.
@auth.post("/logout")
def logout():
    session.clear()
    if wants_json():
        return jsonify(redirect=url_for("dashboard"))
    return redirect(url_for("dashboard"), code=303)
