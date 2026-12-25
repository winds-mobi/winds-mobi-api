import os

# winds_mobi_api.settings reads these at import; the tests never use them to connect.
os.environ.setdefault("MONGODB_URL", "mongodb://localhost:1/winds-tests")
os.environ.setdefault("ROOT_PATH", "")
