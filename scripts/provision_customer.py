"""Run once from a separately configured Render controller job."""
import os

from commercial_app import app, db
from src.render_customer_setup import Config, Render, SetupError, run_once


def main():
    try:
        config = Config.from_env()
        render = Render(os.getenv("AUTOMAKE_PROVISIONER_RENDER_KEY", ""))
        with app.app_context():
            invoice, provisioning = app.extensions["automake_invoice_models"]
            run_once(db, invoice, provisioning, config, render)
    except (SetupError, ValueError) as exc:
        # Never include request/response bodies, customer names, or raw credentials.
        print("Customer setup skipped:", str(exc) if isinstance(exc, SetupError) else "invalid configuration")


if __name__ == "__main__":
    main()
