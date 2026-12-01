"""Employee signup, login, logout, and role-based access decorators."""
from functools import wraps
import hmac
import secrets

from flask import (
    Blueprint, current_app, g, jsonify, redirect, render_template, request,
    session, url_for,
)
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.exceptions import Forbidden
from werkzeug.security import check_password_hash, generate_password_hash

from backend.database import db
from backend.models import User
from backend.repositories import user_repository
from backend.services.validation import (
    ADDRESS_MAX, EMAIL_MAX, NAME_MAX, PASSWORD_MAX, PASSWORD_MIN, clean_text, normalize_email, valid_password,
)


auth = Blueprint("auth", __name__)
limiter = Limiter(key_func=get_remote_address, default_limits=[])
# Equal-cost password verification for an unknown email.
DUMMY_HASH = generate_password_hash(secrets.token_urlsafe(32), method="scrypt")


def csrf_token():
    if not current_app.secret_key:
        return ""
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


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

    def decorator(view):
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


def account_page(mode, errors=None, message=None, status=200):
    errors = errors or {}
    if request.method == "POST" and wants_json():
        return jsonify(error=message or "Check the highlighted fields.", errors=errors), status
    values = {key: request.form.get(key, "")[:limit] for key, limit in
              (("name", NAME_MAX), ("email", EMAIL_MAX), ("address", ADDRESS_MAX))}
    return render_template("account.html", mode=mode, errors=errors,
                           message=message, values=values), status


def signed_in(user):
    session.clear()
    session["user_id"] = user.id
    session.permanent = True
    csrf_token()
    if wants_json():
        return jsonify(redirect=url_for("dashboard"))
    return redirect(url_for("dashboard"), code=303)


@auth.before_app_request
def load_user():
    g.user = None
    # APIs that don't use identity shouldn't require an account-table query.
    user_id = session.get("user_id")
    if user_id is not None and not request.path.startswith(("/static/", "/api/map/")):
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


@auth.app_context_processor
def account_context():
    return {"current_user": getattr(g, "user", None), "csrf_token": csrf_token}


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


@auth.errorhandler(SQLAlchemyError)
def account_database_error(error):
    db.session.rollback()
    current_app.logger.error("Account database unavailable (%s)", type(error).__name__)
    mode = "signup" if request.endpoint == "auth.signup" else "login"
    return account_page(mode, message="Accounts are temporarily unavailable. Try again shortly.", status=503)


@auth.errorhandler(413)
def body_too_large(error):
    if wants_json():
        return jsonify(error="The form is too large. Shorten your entries and try again.", errors={}), 413
    return render_template("account.html", mode="login", errors={}, values={}, message="The form is too large. Shorten your entries and try again."), 413


@auth.errorhandler(429)
def too_many_requests(error):
    mode = "signup" if request.endpoint == "auth.signup" else "login"
    response = account_page(mode, message="Too many attempts. Wait a minute, then try again.", status=429)
    return response


@auth.after_request
def no_account_cache(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@auth.route("/signup", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])
def signup():
    if g.user:
        return redirect(url_for("dashboard"))
    if request.method == "GET":
        return account_page("signup")
    errors = {}
    name = clean_text(request.form.get("name"), NAME_MAX)
    address = clean_text(request.form.get("address"), ADDRESS_MAX)
    if name is None:
        errors["name"] = f"Enter your name using {NAME_MAX} characters or fewer."
    if address is None:
        errors["address"] = f"Enter your address using {ADDRESS_MAX} characters or fewer."
    try:
        email = normalize_email(request.form.get("email", ""))
    except ValueError:
        email = None
        errors["email"] = "Enter a valid email address."
    password = request.form.get("password", "")
    if not valid_password(password):
        errors["password"] = f"Use a password between {PASSWORD_MIN} and {PASSWORD_MAX} characters."
    if password != request.form.get("confirm_password", ""):
        errors["confirm_password"] = "The passwords must match."
    if errors:
        return account_page("signup", errors=errors, status=400)
    try:
        user = user_repository.create_employee_account(name=name, address=address, email=email, password=password)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return account_page("signup", errors={"email": "This email cannot be registered. Try logging in instead."}, status=409)
    return signed_in(user)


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
    return signed_in(user)


@auth.post("/logout")
def logout():
    session.clear()
    if wants_json():
        return jsonify(redirect=url_for("dashboard"))
    return redirect(url_for("dashboard"), code=303)
