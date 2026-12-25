import asyncio
import logging
from logging.config import dictConfig

import bson
import pymongo
import sentry_sdk
import uvloop
import yaml
from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from winds_mobi_api import views
from winds_mobi_api.cors import CORS_OPTIONS
from winds_mobi_api.settings import settings

with open(settings.log_config_path) as file:
    dictConfig(yaml.load(file, Loader=yaml.FullLoader))
sentry_sdk.init(settings.sentry_url, environment=settings.environment)

log = logging.getLogger(__name__)

asyncio.set_event_loop_policy(uvloop.EventLoopPolicy())

app = FastAPI(
    title="winds.mobi",
    version="2.3",
    root_path=settings.root_path,
    docs_url=f"/{settings.doc_path}",
    description="""### Feel free to "fair use" this API
**winds.mobi** is a free, community-driven, [open-source](https://github.com/winds-mobi) project. All data indexed by 
winds.mobi is kindly shared by our providers and remains their property.

By using the winds.mobi API, you agree to the following terms:

1. **Identify your requests.** Always set a descriptive `User-Agent` HTTP header that identifies you 
(e.g., `User-Agent: my-service.cloud (+contact@example.com)` or 
`User-Agent: my-app/1.0 (+contact@example.com)`).
2. **No data monetization.** Direct or indirect monetization of winds.mobi data—including displaying ads inside apps or 
websites that consume this API—is strictly prohibited.
3. **Be mindful of server load.** Keep your request volume as low as possible by caching responses and 
batching requests to fetch multiple stations at once.

Any IP address or service that violates these terms may be blocked without notice.

Questions about API usage, bug reports, or feature requests? Join us on [Discord](https://discord.gg/6VU23xDv5v).

— The winds.mobi team
""",  # noqa: W291
)
app.add_middleware(CORSMiddleware, **CORS_OPTIONS)


@app.exception_handler(pymongo.errors.OperationFailure)
async def mongodb_client_exception(request: Request, exc: pymongo.errors.OperationFailure):
    log.warning(f"Mongodb failure during request '{request.url}': {exc.details['errmsg']}")
    return JSONResponse({"detail": exc.details["errmsg"]}, status_code=400)


@app.exception_handler(pymongo.errors.PyMongoError)
@app.exception_handler(bson.errors.BSONError)
async def mongodb_server_exception(request: Request, exc: Exception):
    log.error(f"Mongodb error during request '{request.url}'", exc_info=exc)
    return JSONResponse({"detail": "Mongodb error"}, status_code=500)


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url=settings.doc_path)


# Register our views
app.include_router(views.router, prefix="", tags=["Stations"])
