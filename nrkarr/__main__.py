import logging
import os
import threading
from pathlib import Path

from waitress import serve

from .app import create_app
from .config import load
from .settings import Settings


def main():
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    path = Path(os.environ.get("NRKARR_CONFIG", "config.yml"))
    config = load(path)
    app = create_app(config, Settings(path.with_name("settings.json"), config))
    threading.Thread(
        target=app.extensions["library"].run,
        args=(threading.Event(),),
        name="checks",
        daemon=True,
    ).start()

    serve(
        app,
        host=config["server"]["host"],
        port=config["server"]["port"],
        threads=8,
    )


if __name__ == "__main__":
    main()
