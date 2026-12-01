import os
from datetime import timedelta
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from dotenv import load_dotenv
from flask import Flask, render_template

from backend.database import database_url, db
from backend.routes.admin import admin_bp
from backend.routes.auth import auth, limiter
from backend.routes.commute import commute_bp
from backend.routes.employee import employee_bp
from backend.routes.maps import maps_api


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
    )

    app.config.update(config or {})
    db.init_app(app)
    limiter.init_app(app)

    app.register_blueprint(maps_api)
    app.register_blueprint(auth)
    app.register_blueprint(admin_bp)
    app.register_blueprint(employee_bp)
    app.register_blueprint(commute_bp)

    # Render the main ShuttleScope dashboard view.
    @app.get("/")
    def dashboard():
        return render_template("dashboard.html")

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
    app.run(host="0.0.0.0", port=5000, debug=False, use_reloader=True)
