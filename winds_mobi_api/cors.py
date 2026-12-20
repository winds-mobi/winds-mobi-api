# Who may call the API from a browser, and with which headers.
#
# Any website may (the data is public). Browsers send standard headers freely,
# but a custom header needs the API's permission first (a CORS preflight), so
# Winds-Mobi-Client is allowed here: the winds.mobi web app sends it on every API
# request to name who makes the call (rule 1 of the terms of use), e.g. "winds.mobi"
# or the website a winds.mobi map is embedded on (winds-mobi-client-web#265).
# Caddy's access log records it with every request.
API_CLIENT_HEADER = "Winds-Mobi-Client"

CORS_OPTIONS = {
    "allow_origins": ["*"],
    "allow_headers": [API_CLIENT_HEADER],
    # Browsers cache the preflight for this long, so a map refreshing every few
    # minutes doesn't preflight each request. Chrome caps it at 2 hours.
    "max_age": 7200,
}
