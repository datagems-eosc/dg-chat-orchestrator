import os

__version__ = "1.0.0"

# The release tag the image was built from (docker-publish.yml passes it as a build
# argument), reported by the health endpoints. "v" + __version__ outside an image.
APP_VERSION = os.environ.get("APP_VERSION", "").strip() or f"v{__version__}"
# The commit the image was built from, when known
APP_COMMIT = os.environ.get("APP_COMMIT", "").strip() or None
