"""Employee signup, login, logout, and role-based access decorators."""
from functools import wraps
import hmac
import secrets

from email_validator import EmailNotValidError, validate_email
from flask import (
    Blueprint, current_app, g, jsonify, redirect, render_template, request,
    session, url_for,
)
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.security import check_password_hash, generate_password_hash

from backend.database import db
from backend.models import Employee, User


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


# Render the login/signup template or return structured field errors for JSON callers.
def account_page(mode, errors=None, message=None, status=200):
    errors = errors or {}
    if request.method == "POST" and wants_json():
        return jsonify(error=message or "Check the highlighted fields.", errors=errors), status
    values = {key: request.form.get(key, "")[:limit] for key, limit in
              (("name", 100), ("email", 254), ("address", 500))}
    return render_template("account.html", mode=mode, errors=errors,
                           message=message, values=values), status


# Establish a permanent authenticated session after login/signup and redirect to dashboard.
def signed_in(user):
    session.clear()
    session["user_id"] = user.id
    session.permanent = True
    csrf_token()
    if wants_json():
        return jsonify(redirect=url_for("dashboard"))
    return redirect(url_for("dashboard"), code=303)


# Populate flask.g.user from the session cookie for pages and identity-aware APIs.
@auth.before_app_request
def load_user():
    g.user = None
    # APIs that don't use identity shouldn't require an account-table query.
    user_id = session.get("user_id")
    if user_id is not None and (
        request.path == "/api/map/shuttles"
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
            mode = "signup" if request.endpoint == "auth.signup" else "login"
            return account_page(mode, message="Your session expired. Reload this page and try again.", status=403)


# Roll back failed DB operations during auth requests and show a safe error page.
@auth.errorhandler(SQLAlchemyError)
def account_database_error(error):
    db.session.rollback()
    current_app.logger.error("Account database unavailable (%s)", type(error).__name__)
    mode = "signup" if request.endpoint == "auth.signup" else "login"
    return account_page(mode, message="Accounts are temporarily unavailable. Try again shortly.", status=503)


# Handle oversized auth POST payloads (HTTP 413) with a user-friendly message.
@auth.errorhandler(413)
def body_too_large(error):
    if wants_json():
        return jsonify(error="The form is too large. Shorten your entries and try again.", errors={}), 413
    return render_template("account.html", mode="login", errors={}, values={}, message="The form is too large. Shorten your entries and try again."), 413


# Handle rate-limited login/signup requests (HTTP 429).
@auth.errorhandler(429)
def too_many_requests(error):
    mode = "signup" if request.endpoint == "auth.signup" else "login"
    response = account_page(mode, message="Too many attempts. Wait a minute, then try again.", status=429)
    return response


# Disable browser/proxy caching and MIME sniffing on auth responses.
@auth.after_request
def no_account_cache(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


# Render the signup page or register a new employee user account.
@auth.route("/signup", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])
def signup():
    if g.user:
        return redirect(url_for("dashboard"))
    if request.method == "GET":
        return account_page("signup")
    errors = {}
    name = request.form.get("name", "").strip()
    address = request.form.get("address", "").strip()
    if not name or len(name) > 100:
        errors["name"] = "Enter your name using 100 characters or fewer."
    if not address or len(address) > 500:
        errors["address"] = "Enter your address using 500 characters or fewer."
    try:
        email = normalize_email(request.form.get("email", ""))
    except ValueError:
        email = None
        errors["email"] = "Enter a valid email address."
    password = request.form.get("password", "")
    if not 15 <= len(password) <= 128:
        errors["password"] = "Use a password between 15 and 128 characters."
    if password != request.form.get("confirm_password", ""):
        errors["confirm_password"] = "The passwords must match."
    if errors:
        return account_page("signup", errors=errors, status=400)
    user = User(name=name, address=address, email=email, role="EMPLOYEE")
    user.set_password(password)
    db.session.add(user)
    try:
        db.session.flush()
        db.session.add(Employee(user_id=user.id))
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return account_page("signup", errors={"email": "This email cannot be registered. Try logging in instead."}, status=409)
    return signed_in(user)


# Validate and normalize an ASCII email address to lowercase.
def normalize_email(value):
    if not value or len(value) > 254:
        raise ValueError("Invalid email")
    try:
        result = validate_email(value.strip(), check_deliverability=False, allow_smtputf8=False)
        return result.ascii_email.lower()
    except EmailNotValidError as error:
        raise ValueError("Invalid email") from error


# Render the login form or authenticate an existing active user with constant-time check.
@auth.route("/login", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])
def login():
    if g.user:
        return redirect(url_for("dashboard"))
    if request.method == "GET":
        return account_page("login")
    password = request.form.get("password", "")
    try:
        email = normalize_email(request.form.get("email", ""))
    except ValueError:
        email = None
    user = db.session.execute(db.select(User).filter_by(email=email)).scalar_one_or_none() if email else None
    if not password or len(password) > 128:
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
    return signed_in(user)


# Clear the user session cookie and return JSON redirect or HTTP redirect to dashboard.
@auth.post("/logout")
def logout():
    session.clear()
    if wants_json():
        return jsonify(redirect=url_for("dashboard"))
    return redirect(url_for("dashboard"), code=303)
