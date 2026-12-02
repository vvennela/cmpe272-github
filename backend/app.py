import os
from datetime import timedelta
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from dotenv import load_dotenv
from flask import Flask, g, redirect, render_template, request, url_for
from werkzeug.exceptions import HTTPException, ServiceUnavailable

from backend.database import database_url, db
from backend.routes.admin import admin_bp
from backend.routes.auth import auth, limiter
from backend.routes.commute import commute_bp
from backend.routes.demo import demo_bp
from backend.routes.employee import employee_bp
from backend.routes.maps import maps_api


def _is_api_request():
    return request.path.startswith("/api/")


def register_api_errors(app):
    """Every /api/ endpoint reports failures as {"error": message}; pages keep HTML errors."""

    @app.errorhandler(HTTPException)
    def http_error(error):
        if error.code is None or error.code < 400 or not _is_api_request():
            return error
        return {"error": error.description}, error.code

    @app.errorhandler(SQLAlchemyError)
    def database_error(error):
        db.session.rollback()
        app.logger.error("Database request failed (%s)", type(error).__name__)
        if not _is_api_request():
            return ServiceUnavailable()
        return {"error": "Shuttle data is unavailable. Check the database connection and schema."}, 503


def create_app(config=None):
    """Application factory configuring database, sessions, rate limits, and blueprints."""
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env.local")
    load_dotenv(root / ".env")

    app = Flask(__name__)
    app.config.from_mapping(
        SQLALCHEMY_DATABASE_URI=database_url(),
        SECRET_KEY=os.getenv("SESSION_SECRET"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        SESSION_REFRESH_EACH_REQUEST=False,
        RATELIMIT_STORAGE_URI=os.getenv("RATELIMIT_STORAGE_URI", "memory://"),
        GOOGLE_MAPS_API_KEY=os.getenv("GOOGLE_MAPS_API_KEY", ""),
        GOOGLE_MAPS_BROWSER_API_KEY=os.getenv("GOOGLE_MAPS_BROWSER_API_KEY", ""),
        GOOGLE_MAPS_MAP_ID=os.getenv("GOOGLE_MAPS_MAP_ID", "DEMO_MAP_ID"),
        # Password-less /demo role switching. Local development only; never set in production.
        DEMO_ACCESS=os.getenv("DEMO_ACCESS", "false").lower() == "true",
    )

    app.config.update(config or {})
    db.init_app(app)
    limiter.init_app(app)

    app.register_blueprint(maps_api)
    app.register_blueprint(auth)
    app.register_blueprint(admin_bp)
    app.register_blueprint(employee_bp)
    app.register_blueprint(commute_bp)
    app.register_blueprint(demo_bp)

    register_api_errors(app)

    # Render the splash login gate when anonymous or the dashboard when signed in.
    @app.get("/")
    def dashboard():
        user = getattr(g, "user", None)
        if user is None:
            return render_template("splash.html")
        if user.role == "DRIVER":
            return redirect(url_for("home"))
        if user.role == "ADMIN":
            return redirect(url_for("admin.admin_portal"))
        return render_template("dashboard.html")

    # The homepage. Signed-in users see it too, with a link back to their dashboard.
    @app.get("/home")
    def home():
        return render_template("splash.html")

    @app.get("/find-a-hub")
    def hub_finder():
        return render_template("hub_finder.html")

    # Prevent intermediaries and browsers from caching personalized HTML responses.
    @app.after_request
    def private_html(response):
        if response.mimetype == "text/html":
            response.headers["Cache-Control"] = "no-store"
        return response

    # Lightweight liveness probe confirming the Flask process is responsive.
    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    # Readiness probe verifying database connectivity and returning the running revision.
    @app.get("/readyz")
    def readiness():
        try:
            db.session.execute(text("SELECT id FROM shuttle_routes LIMIT 0"))
        except SQLAlchemyError:
            return {"status": "database unavailable"}, 503
        return {"status": "ok", "revision": os.getenv("RENDER_GIT_COMMIT", "local")}

    return app


app = create_app()

if __name__ == "__main__":
    app.config["TEMPLATES_AUTO_RELOAD"] = True
    app.jinja_env.auto_reload = True
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
    app.run(host="0.0.0.0", port=5000, debug=False, use_reloader=True)
