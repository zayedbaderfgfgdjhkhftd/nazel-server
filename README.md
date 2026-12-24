# Nazel API

FastAPI + yt-dlp extraction service for the Nazel app. Deploy: Render Blueprint (`render.yaml`) or
`docker build -t nazel-api . && docker run -p 8000:8000 nazel-api`.

## Settings (environment variables)

| Name | Default | Meaning |
|---|---|---|
| `NAZEL_API_KEY` | empty | Key the app must send. Several keys may be separated by commas. Empty = open to anyone, protected by the limits below only. |
| `NAZEL_RATE_LIMIT_PER_MIN` | 30 | Requests per caller per minute. |
| `NAZEL_DOWNLOADS_PER_HOUR` | 40 | Server-side downloads per caller per hour. |
| `NAZEL_MAX_PARALLEL_DOWNLOADS` | 2 | Server-side downloads running at once, for all callers. |
| `NAZEL_MAX_PARALLEL_EXTRACTS` | 6 | Link lookups running at once. |
| `NAZEL_MAX_FILESIZE_MB` | 500 | Largest file the server will fetch. |
| `NAZEL_MAX_SECONDS` | 900 | Longest time one download may take. |
| `NAZEL_CLIENT_IP_HEADER` | `cf-connecting-ip` on Render, else empty | Header holding the caller's real address. Only set it to a header your host overwrites itself; `X-Forwarded-For` can be forged. |
| `NAZEL_COOKIES_FILE`, `NAZEL_PROXY` | empty | Passed to yt-dlp. |
| `NAZEL_ALLOW_PRIVATE_HOSTS` | false | `true` turns the network guard off. For local experiments only. |

## Protection

* `app/netguard.py` refuses every outgoing connection to a private, loopback or link-local address, including the ones
  reached through a redirect or a playlist.
* Temporary files are removed after every download, whether it worked or not, and leftovers are swept at start-up.
* Run a single worker: the limits and the cache live in memory.

## Tests

```bash
pip install -r requirements-dev.txt   # needs ffmpeg too
python -m pytest -q
```
