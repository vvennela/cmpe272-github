"""Request the tested commit and verify the database-backed readiness response."""
import json
from pathlib import Path
import subprocess
import time
from urllib.error import URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

root = Path("/run/deploy")
hook = urlsplit((root / "render-hook").read_text().strip())
site = urlsplit((root / "service-url").read_text().strip())
if hook.scheme != "https" or hook.hostname != "api.render.com":
    raise SystemExit("Expected an HTTPS Render deploy hook")
if site.scheme != "https" or not site.hostname or site.username or site.password:
    raise SystemExit("Expected the public HTTPS service URL")
sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
params = dict(parse_qsl(hook.query))
params["ref"] = sha
url = urlunsplit(hook._replace(query=urlencode(params)))
try:
    with urlopen(Request(url, method="POST"), timeout=20):
        pass
except URLError:
    raise SystemExit("Deploy hook failed; inspect Render service events") from None
ready = urlunsplit((site.scheme, site.netloc, "/readyz", "", ""))
for attempt in range(90):
    try:
        with urlopen(ready, timeout=10) as response:
            if json.load(response).get("revision") == sha:
                print("Verified deployment", sha, "at", ready)
                break
    except (URLError, ValueError, TimeoutError):
        pass
    time.sleep(10)
else:
    raise SystemExit("The tested revision did not become ready")
