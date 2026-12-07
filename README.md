# tw2rss
### Twitter to RSS generator

Files: `tw2rss` (CGI), `tw2rss-server.py` (standalone server), `tw2rss_core.py` (shared logic, keep it next to either).

## Feeds

| URL params                | Feed                              |
|---------------------------|-----------------------------------|
| `?user=nasa`              | tweets (default)                  |
| `?user=nasa&replies=1`    | tweets + replies                  |
| `?user=nasa&replies=only` | replies only                      |
| `?user=nasa&retweets=1`   | retweets only                     |
| `&limit=N`                | 1-100 (X serves ~20 per page)     |
| `&d=nitter.local`         | domain used for tweet links (alias `domain=`) |

`type=tweets|all|replies|retweets` also works and wins over the other params.

`d=n` gives `http://n/user/status/123`; `d=nitter.local` gives `http://nitter.local/...`; use `d=https://nitter.local` for https (a `:port` is fine too); use `d=https://x.com` to use main site.  Default is `http://nitter` (or `TWEET_URL`).

## Sessions

Needs a `sessions.jsonl`, one JSON object per line. First match wins:

1. `--sessions PATH` or `SESSIONS_FILE` env var (must exist)
2. `./sessions.jsonl` (current working directory)
3. `~/.sessions.jsonl`
4. `AUTH_TOKENS=token1,token2` env var (legacy)

```
{"kind":"cookie","username":"x","id":"123","auth_token":"...","ct0":"...","suspended":"true"}
```

Only `auth_token` is required. `suspended` is optional; suspended accounts stay in the pool. The file is re-read when it changes.

It contains live tokens: keep it out of the web root and out of git (`.gitignore` covers it).

## Apache (CGI)

```
apt install python3-requests
a2enmod cgi
cp tw2rss tw2rss_core.py /usr/lib/cgi-bin/
chmod +x /usr/lib/cgi-bin/tw2rss

# /etc/apache2/conf-available/tw2rss.conf  (or put sessions.jsonl next to the script)
SetEnv SESSIONS_FILE /etc/tw2rss/sessions.jsonl

a2enconf tw2rss && systemctl reload apache2
```

`http://yourserver/cgi-bin/tw2rss?user=nasa&retweets=1`

## nginx

Option 1, fcgiwrap (`apt install fcgiwrap`):

```
location = /cgi-bin/tw2rss {
    include fastcgi_params;
    fastcgi_param SCRIPT_FILENAME /usr/lib/cgi-bin/tw2rss;
    fastcgi_param SESSIONS_FILE   /etc/tw2rss/sessions.jsonl;
    fastcgi_pass unix:/run/fcgiwrap.socket;
}
```

Option 2, reverse proxy to the server below (`gunicorn -b 127.0.0.1:8080 tw2rss_core:application`):

```
location /tw2rss { proxy_pass http://127.0.0.1:8080/; }
```

## Standalone server

```
tw2rss-server.py [--host HOST] [--port PORT] [--user USER] [--sessions PATH]
```

Defaults: 127.0.0.1:8080, user NASA. Example: `http://127.0.0.1:8080/?user=x&replies=only&limit=5`

Feeds are cached for 60s in server mode only; CGI starts fresh each request, so cache at the web server if needed.

## Env vars

`SESSIONS_FILE`, `AUTH_TOKENS`, `TWEET_URL` (link base, default `http://nitter`), `DEFAULT_USER`, `BEARER_TOKEN`, `DEBUG=1`.
