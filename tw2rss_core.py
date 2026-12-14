#!/usr/bin/env python3
"""tw2rss core - shared by the CGI script (tw2rss) and the standalone WSGI
server (tw2rss-server.py).

Feeds (selected with URL params):

    ?user=nasa                      original tweets (UserTweets)       [default]
    ?user=nasa&replies=1            tweets + replies (UserTweetsAndReplies, legacy)
    ?user=nasa&replies=only         replies only     (UserRepliesTimeline)
    ?user=nasa&retweets=1           retweets only    (UserRepostsTimeline)
    ?user=nasa&type=tweets|all|replies|retweets     same thing, explicit
    &limit=N                        1..100 (X returns one page, max ~20)
    &d=nitter.local                 domain for the tweet links (alias: domain=); default http://nitter
                                    d=host -> http://host, d=https://host keeps https

Sessions (sessions.jsonl, one JSON object per line), first match wins:

    1. --sessions PATH / $SESSIONS_FILE   (explicitly specified; must exist)
    2. ./sessions.jsonl                   (current working directory)
    3. ~/.sessions.jsonl
    4. $AUTH_TOKENS (comma separated auth_tokens, legacy fallback)

Entries look like
    {"kind":"cookie","username":"x","id":"123","auth_token":"..","ct0":"..","suspended":"true"}
Suspended accounts are fine for timeline requests, so they stay in the pool.
"""

import json
import logging
import os
import random
import re
import threading
import time
import urllib.parse
from datetime import datetime
from xml.sax.saxutils import escape

import requests

# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------
TWEET_URL = os.environ.get('TWEET_URL', 'http://nitter')  # Nitter instance (or x.com) for links
CACHE_TTL = 60
DEFAULT_LIMIT = 20
MAX_CACHE_ENTRIES = 500
# random hold (seconds) before EVERY request to X, so requests never line up with
# the client's schedule (e.g. an on-the-minute cron). DELAY_MAX=0 disables.
DELAY_MIN = float(os.environ.get('DELAY_MIN', '2'))
DELAY_MAX = float(os.environ.get('DELAY_MAX', '10'))

CONFIG = {
    'sessions_file': os.environ.get('SESSIONS_FILE') or None,
    'default_user': os.environ.get('DEFAULT_USER', 'NASA'),
}

API = 'https://x.com/i/api/graphql/'
USER_URL = API + 'SAMkL5y_N9pmahSw8yy6gw/UserByScreenName'
TWEETS_URL = API + 'XicnWRbyQ3WgVY__VataBQ/UserTweets'
TWEETS_AND_REPLIES_URL = API + '-gxtzCQbBPmOwxnY-SbiHQ/UserTweetsAndReplies'
REPLIES_URL = API + 'fpl-c0_APDI3nZ1CeeBMbg/UserRepliesTimeline'
REPOSTS_URL = API + 'bWzOK-jDN4SYVcF6AQ22Qw/UserRepostsTimeline'

BEARER_TOKEN = os.environ.get(
    'BEARER_TOKEN',
    'AAAAAAAAAAAAAAAAAAAAAFXzAwAAAAAAMHCxpeSDG1gLNLghVe8d74hl6k4%3DRUMF4xAQLsbeBhTSRrCiQpJtxoGWeyHrDb5te2jpGskWDFW82F',
)
USER_AGENT = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')

# logging: set DEBUG=1 for verbose output, otherwise CRITICAL only.
logging.basicConfig(
    level=logging.DEBUG if os.environ.get('DEBUG') == '1' else logging.CRITICAL,
    format='[%(asctime)s] %(levelname)s %(name)s: %(message)s',
    datefmt='%H:%M:%S',
)
log = logging.getLogger('tw2rss')

FEATURES_USER = '{"hidden_profile_likes_enabled":false,"hidden_profile_subscriptions_enabled":true,"responsive_web_graphql_exclude_directive_enabled":true,"verified_phone_label_enabled":false,"subscriptions_verification_info_is_identity_verified_enabled":false,"subscriptions_verification_info_verified_since_enabled":true,"highlights_tweets_tab_ui_enabled":true,"creator_subscriptions_tweet_preview_api_enabled":true,"responsive_web_graphql_skip_user_profile_image_extensions_enabled":false,"responsive_web_graphql_timeline_navigation_enabled":true}'

FEATURES_TWEETS = '{"creator_subscriptions_tweet_preview_api_enabled":false,"communities_web_enable_tweet_community_results_fetch":false,"c9s_tweet_anatomy_moderator_badge_enabled":false,"articles_preview_enabled":true,"tweetypie_unmention_optimization_enabled":false,"responsive_web_edit_tweet_api_enabled":false,"graphql_is_translatable_rweb_tweet_is_translatable_enabled":false,"view_counts_everywhere_api_enabled":false,"longform_notetweets_consumption_enabled":true,"responsive_web_twitter_article_tweet_consumption_enabled":true,"tweet_awards_web_tipping_enabled":false,"creator_subscriptions_quote_tweet_preview_enabled":false,"freedom_of_speech_not_reach_fetch_enabled":false,"standardized_nudges_misinfo":false,"tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled":false,"tweet_with_visibility_results_prefer_gql_media_interstitial_enabled":false,"rweb_video_timestamps_enabled":false,"longform_notetweets_rich_text_read_enabled":true,"longform_notetweets_inline_media_enabled":true,"rweb_tipjar_consumption_enabled":false,"responsive_web_graphql_exclude_directive_enabled":false,"verified_phone_label_enabled":false,"responsive_web_graphql_skip_user_profile_image_extensions_enabled":false,"responsive_web_graphql_timeline_navigation_enabled":false,"responsive_web_enhance_cards_enabled":false,"rweb_lists_timeline_redesign_enabled":false,"responsive_web_media_download_video_enabled":false}'

# captured from the web client's UserRepostsTimeline / UserRepliesTimeline requests
FEATURES_NEW = '{"rweb_video_screen_enabled":false,"rweb_cashtags_enabled":true,"profile_label_improvements_pcf_label_in_post_enabled":true,"responsive_web_profile_redirect_enabled":true,"rweb_tipjar_consumption_enabled":false,"verified_phone_label_enabled":false,"creator_subscriptions_tweet_preview_api_enabled":true,"responsive_web_graphql_timeline_navigation_enabled":true,"premium_content_api_read_enabled":false,"communities_web_enable_tweet_community_results_fetch":true,"c9s_tweet_anatomy_moderator_badge_enabled":true,"responsive_web_grok_analyze_button_fetch_trends_enabled":false,"responsive_web_grok_analyze_post_followups_enabled":true,"rweb_cashtags_composer_attachment_enabled":true,"responsive_web_jetfuel_frame":true,"rweb_sports_post_context_enabled":true,"x_elections_post_context_enabled":true,"responsive_web_grok_share_attachment_enabled":true,"responsive_web_grok_annotations_enabled":true,"articles_preview_enabled":true,"responsive_web_edit_tweet_api_enabled":true,"rweb_conversational_replies_downvote_enabled":false,"graphql_is_translatable_rweb_tweet_is_translatable_enabled":true,"view_counts_everywhere_api_enabled":true,"longform_notetweets_consumption_enabled":true,"responsive_web_twitter_article_tweet_consumption_enabled":true,"content_disclosure_indicator_enabled":true,"content_disclosure_ai_generated_indicator_enabled":true,"responsive_web_grok_show_grok_translated_post":true,"responsive_web_grok_analysis_button_from_backend":true,"post_ctas_fetch_enabled":true,"freedom_of_speech_not_reach_fetch_enabled":true,"standardized_nudges_misinfo":true,"tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled":true,"longform_notetweets_rich_text_read_enabled":true,"longform_notetweets_inline_media_enabled":false,"responsive_web_nested_quote_preview_enabled":true,"responsive_web_grok_image_annotation_enabled":true,"responsive_web_grok_imagine_annotation_enabled":true,"responsive_web_made_on_x_label_enabled":false,"responsive_web_grok_community_note_auto_translation_is_enabled":true,"responsive_web_enhance_cards_enabled":false}'
FIELD_TOGGLES_NEW = '{"withPayments":false,"withArticlePlainText":false}'


# --------------------------------------------------------------------------
# errors
# --------------------------------------------------------------------------
class UpstreamError(Exception):
    """X returned an error / unusable response."""


class NotFoundError(Exception):
    """Target user does not exist / is unavailable."""


class ConfigError(Exception):
    """No usable sessions etc."""


# --------------------------------------------------------------------------
# feeds
# --------------------------------------------------------------------------
def _vars_tweets(user_id, count):
    return {
        'userId': user_id,
        'count': count,
        'includePromotedContent': False,
        'withQuickPromoteEligibilityTweetFields': False,
        'withVoice': True,
        'withV2Timeline': True,
    }


def _vars_reposts(user_id, count):
    return {'userId': user_id, 'count': count, 'includePromotedContent': True, 'withVoice': True}


def _vars_replies(user_id, count):
    return {'userId': user_id, 'count': count, 'includePromotedContent': True,
            'withCommunity': True, 'withVoice': True}


# keep= is a safety net so a "retweets only" / "replies only" feed really is
# only that, whatever the endpoint decides to mix in.
FEEDS = {
    'tweets': {'url': TWEETS_URL, 'variables': _vars_tweets, 'features': FEATURES_TWEETS,
               'toggles': None, 'label': '', 'keep': None},
    'all': {'url': TWEETS_AND_REPLIES_URL, 'variables': _vars_tweets, 'features': FEATURES_TWEETS,
            'toggles': None, 'label': ' (tweets & replies)', 'keep': None},
    'replies': {'url': REPLIES_URL, 'variables': _vars_replies, 'features': FEATURES_NEW,
                'toggles': FIELD_TOGGLES_NEW, 'label': ' (replies)',
                'keep': lambda t: t['is_reply']},
    'retweets': {'url': REPOSTS_URL, 'variables': _vars_reposts, 'features': FEATURES_NEW,
                 'toggles': FIELD_TOGGLES_NEW, 'label': ' (retweets)',
                 'keep': lambda t: t['is_retweet']},
}

_TYPE_ALIASES = {
    'tweets': 'tweets', 'posts': 'tweets',
    'all': 'all', 'with_replies': 'all', 'tweets_and_replies': 'all',
    'replies': 'replies', 'reply': 'replies',
    'retweets': 'retweets', 'reposts': 'retweets', 'rt': 'retweets',
}
_TRUE = ('1', 'true', 'yes', 'on')


def resolve_feed(params):
    """Map URL params to a FEEDS key. Precedence: type= > retweets=1 > replies=."""
    t = params.get('type', '').strip().lower()
    if t:
        if t not in _TYPE_ALIASES:
            raise ValueError("'type' must be one of: tweets, all, replies, retweets")
        return _TYPE_ALIASES[t]
    if params.get('retweets', '').strip().lower() in _TRUE:
        return 'retweets'
    r = params.get('replies', '0').strip().lower()
    if r == 'only':
        return 'replies'
    if r in _TRUE:
        return 'all'  # legacy: tweets + replies
    return 'tweets'


# --------------------------------------------------------------------------
# sessions
# --------------------------------------------------------------------------
_sessions_cache = {'path': None, 'mtime': None, 'sessions': []}


def configure(sessions=None, default_user=None):
    if sessions:
        CONFIG['sessions_file'] = sessions
    if default_user:
        CONFIG['default_user'] = default_user


def find_sessions_file():
    """Explicit path > ./sessions.jsonl > ~/.sessions.jsonl. None if nothing found."""
    explicit = CONFIG.get('sessions_file')
    if explicit:
        path = os.path.abspath(os.path.expanduser(explicit))
        if not os.path.isfile(path):
            raise ConfigError(f'sessions file not found: {explicit}')
        return path
    for cand in (os.path.join(os.getcwd(), 'sessions.jsonl'),
                 os.path.join(os.path.expanduser('~'), '.sessions.jsonl')):
        if os.path.isfile(cand):
            return cand
    return None


def _parse_sessions(path):
    out = []
    with open(path, encoding='utf-8') as fh:
        for n, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                log.warning('%s:%d: invalid JSON, skipped', path, n)
                continue
            if not isinstance(e, dict) or e.get('kind', 'cookie') != 'cookie' or not e.get('auth_token'):
                continue  # oauth-style entries can't be used for the web GraphQL API
            out.append({
                'username': e.get('username') or '?',
                'auth_token': str(e['auth_token']),
                'ct0': str(e.get('ct0') or os.urandom(16).hex()),
                'suspended': str(e.get('suspended', '')).strip().lower() == 'true',
            })
    return out


def load_sessions():
    """Session pool; re-read whenever the file changes. Falls back to $AUTH_TOKENS."""
    path = find_sessions_file()
    if path:
        mtime = os.path.getmtime(path)
        c = _sessions_cache
        if c['path'] != path or c['mtime'] != mtime:
            c.update(path=path, mtime=mtime, sessions=_parse_sessions(path))
            log.info('loaded %d sessions from %s', len(c['sessions']), path)
        if c['sessions']:
            return c['sessions']
        raise ConfigError(f'no usable cookie sessions in {path}')

    tokens = [t.strip() for t in os.environ.get('AUTH_TOKENS', '').split(',') if t.strip()]
    if tokens:
        return [{'username': '?', 'auth_token': t, 'ct0': os.urandom(16).hex(), 'suspended': False}
                for t in tokens]
    raise ConfigError('no sessions: put a sessions.jsonl in the working directory (or ~/.sessions.jsonl), '
                      'set SESSIONS_FILE / --sessions, or set AUTH_TOKENS')


def pick_session():
    s = random.choice(load_sessions())
    log.debug('session @%s%s', s['username'], ' (suspended)' if s['suspended'] else '')
    return s


def _headers(session):
    ct0 = session['ct0']
    return {
        'authorization': f'Bearer {BEARER_TOKEN}',
        'user-agent': USER_AGENT,
        'x-csrf-token': ct0,
        'x-twitter-auth-type': 'OAuth2Session',
        'x-twitter-active-user': 'yes',
        'x-twitter-client-language': 'en',
        'cookie': f'auth_token={session["auth_token"]}; ct0={ct0}',
    }


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------
_throttle_lock = threading.Lock()


def _throttle():
    """Jitter, not a minimum gap: every request waits a fresh random time, even the
    first one (under CGI each hit is a new process, so the first is often the only one)."""
    if DELAY_MAX <= 0:
        return
    with _throttle_lock:  # one sleeper at a time, so concurrent callers stay spaced out
        delay = random.uniform(max(0.0, min(DELAY_MIN, DELAY_MAX)), DELAY_MAX)
        log.info('delay %.1fs', delay)
        time.sleep(delay)


def _api_get(url, params, session):
    # plain requests.get on purpose: a Session cookie jar would overwrite our cookie header
    _throttle()
    t0 = time.monotonic()
    try:
        r = requests.get(url, params=params, headers=_headers(session), timeout=15)
    except requests.RequestException as exc:
        raise UpstreamError(f'request failed: {exc.__class__.__name__}') from exc
    log.info('GET %s -> %s (%.0fms) via @%s', url.rsplit('/', 1)[-1], r.status_code,
             (time.monotonic() - t0) * 1000, session['username'])
    if r.status_code != 200:
        raise UpstreamError(f'X returned HTTP {r.status_code}: {r.text[:200]!r}')
    try:
        data = r.json()
    except ValueError as exc:
        raise UpstreamError('X returned a non-JSON response') from exc
    if not data.get('data') and data.get('errors'):
        raise UpstreamError('X error: ' + str(data['errors'][0].get('message', data['errors'][0]))[:200])
    return data


def _user_fields(user_result):
    """Handle both user shapes: new (core.screen_name, no legacy) and old (legacy.screen_name)."""
    user_result = user_result or {}
    core = user_result.get('core') or {}
    legacy = user_result.get('legacy') or {}
    return {
        'id': user_result.get('rest_id'),
        'username': core.get('screen_name') or legacy.get('screen_name') or '',
        'name': core.get('name') or legacy.get('name') or '',
    }


_user_cache = {}


def get_user(username, session):
    key = username.lower()
    if key in _user_cache:
        return _user_cache[key]
    params = {
        'variables': json.dumps({'screen_name': username, 'withSafetyModeUserFields': True}),
        'features': FEATURES_USER,
    }
    data = _api_get(USER_URL, params, session)
    result = ((data.get('data') or {}).get('user') or {}).get('result') or {}
    info = _user_fields(result)
    if result.get('__typename') == 'UserUnavailable' or not info['id']:
        raise NotFoundError(f'@{username} does not exist or is unavailable (suspended?)')
    info['username'] = info['username'] or username
    _user_cache[key] = info  # user ids never change
    return info


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------
def _unwrap(result):
    if not isinstance(result, dict):
        return None
    if result.get('__typename') == 'TweetWithVisibilityResults':
        result = result.get('tweet') or {}
    return result if result.get('legacy') else None  # tombstones etc. have no legacy


def _full_text(result):
    note = ((result.get('note_tweet') or {}).get('note_tweet_results') or {}).get('result') or {}
    return note.get('text') or result['legacy'].get('full_text', '')


def _brief(result, with_quote=True):
    result = _unwrap(result)
    if not result:
        return None
    leg = result['legacy']
    u = _user_fields(((result.get('core') or {}).get('user_results') or {}).get('result'))
    quoted = None
    if with_quote:
        quoted = _brief((result.get('quoted_status_result') or {}).get('result'), with_quote=False)
    return {
        'id': leg.get('id_str'),
        'user_id': u['id'],
        'username': u['username'],
        'name': u['name'],
        'content': _full_text(result),
        'media': (leg.get('extended_entities') or {}).get('media', []),
        'quoted': quoted,
    }


def parse_tweet(item_content):
    result = _unwrap(item_content['tweet_results']['result'])
    if not result:
        return None
    leg = result['legacy']
    t = _brief(result)
    rt_raw = leg.get('retweeted_status_result')
    t.update({
        'published_at': leg.get('created_at'),
        'retweeted': _brief((rt_raw or {}).get('result')),
        'is_retweet': bool(rt_raw),
        'is_reply': bool(leg.get('in_reply_to_status_id_str')),
        'reply_to': [],
    })
    return t


def parse_timeline(data, user_id, limit, keep=None):
    result = ((data.get('data') or {}).get('user') or {}).get('result') or {}
    tl = result.get('timeline_v2') or result.get('timeline') or {}
    instructions = (tl.get('timeline') or {}).get('instructions', [])

    out, seen = [], {}

    def add(t):
        if keep and not keep(t):
            return
        if t['id'] in seen:
            out[seen[t['id']]] = t
        else:
            seen[t['id']] = len(out)
            out.append(t)

    for ins in instructions:
        for e in ins.get('entries', []):
            if len(out) >= limit:
                return out
            if 'cursor' in e.get('entryId', '').lower():
                continue
            try:
                content = e.get('content') or {}
                etype = content.get('entryType')
                if etype == 'TimelineTimelineItem':
                    ic = content.get('itemContent') or {}
                    if ic.get('itemType') != 'TimelineTweet':
                        continue
                    p = parse_tweet(ic)
                    if p:
                        add(p)
                elif etype == 'TimelineTimelineModule':
                    # conversation: context tweets first, the user's own tweet is the entry
                    items = []
                    for mi in content.get('items', []):
                        ic = (mi.get('item') or {}).get('itemContent') or {}
                        if ic.get('itemType') != 'TimelineTweet':
                            continue
                        p = parse_tweet(ic)
                        if p:
                            items.append(p)
                    if not items:
                        continue
                    idx = max((i for i, p in enumerate(items) if p['user_id'] == user_id),
                              default=len(items) - 1)
                    main = items[idx]
                    main['reply_to'] = items[:idx]
                    add(main)
            except Exception as exc:  # one bad entry shouldn't kill the feed
                log.debug('skipped entry %s: %s', e.get('entryId'), exc)
    return out[:limit]


def get_tweets(username, limit=DEFAULT_LIMIT, feed='tweets'):
    spec = FEEDS[feed]
    session = pick_session()
    user = get_user(username, session)
    params = {
        'variables': json.dumps(spec['variables'](user['id'], min(limit, 20)), separators=(',', ':')),
        'features': spec['features'],
    }
    if spec['toggles']:
        params['fieldToggles'] = spec['toggles']
    data = _api_get(spec['url'], params, session)
    return user, parse_timeline(data, user['id'], limit, spec['keep'])


# --------------------------------------------------------------------------
# RSS
# --------------------------------------------------------------------------
URL_RE = re.compile(r'(https?://[^\s]+)')


def linkify(text):
    return URL_RE.sub(lambda m: f'<a href="{m.group(0)}">{m.group(0)}</a>', text or '')


def to_rfc822(dt_str):
    dt = datetime.strptime(dt_str, '%a %b %d %H:%M:%S %z %Y')
    return dt.strftime('%a, %d %b %Y %H:%M:%S %z')


def cdata(s):
    return '<![CDATA[' + (s or '').replace(']]>', ']]]]><![CDATA[>') + ']]>'


def render_media(media_list):
    html = []
    for m in media_list or []:
        mtype = m.get('type')
        poster = m.get('media_url_https')
        if mtype == 'photo':
            if poster:
                html.append(f'<br/><img src="{poster}" loading="lazy" />')
        elif mtype in ('video', 'animated_gif'):
            mp4s = [v for v in (m.get('video_info') or {}).get('variants', [])
                    if v.get('content_type') == 'video/mp4']
            if mp4s:
                best = max(mp4s, key=lambda v: v.get('bitrate', 0))
                if best.get('url'):
                    html.append(f'<br/><video controls poster="{poster}" src="{best["url"]}"></video>')
    return ''.join(html)


def _turl(base, b):
    return f"{base}/{b['username']}/status/{b['id']}"


def _blockquote(b, base, extra=''):
    return (f'<blockquote><b><a href="{_turl(base, b)}">{b["name"]} @{b["username"]}</a></b><br/>'
            f'{linkify(b["content"])}{render_media(b["media"])}{extra}</blockquote>')


def _quote_html(b, base):
    return _blockquote(b, base) if b else ''


_BASE_RE = re.compile(r'^https?://[A-Za-z0-9._-]+(:\d{1,5})?$')


def normalize_base(value):
    """'n' -> http://n, 'nitter.local' -> http://nitter.local, 'https://x.y:8080/' kept."""
    value = (value or '').strip().rstrip('/')
    if not value:
        return TWEET_URL
    if '://' not in value:
        value = 'http://' + value
    if not _BASE_RE.match(value):
        raise ValueError("'d' must be a hostname (optionally with http(s):// and :port)")
    return value


def build_rss(username, items, label='', base=TWEET_URL):
    parts = []
    for t in items:
        rt = t.get('retweeted')
        if rt:
            title_text = f"RT @{rt['username']}: {rt['content']}"
            description_html = (
                f'<p><b>{t["name"]} @{t["username"]}</b> retweeted '
                f'<a href="{_turl(base, rt)}"><b>{rt["name"]} @{rt["username"]}</b></a>:</p>'
                f'<blockquote>{linkify(rt["content"])}{render_media(rt["media"])}'
                f'{_quote_html(rt["quoted"], base)}</blockquote>'
            )
        else:
            title_text = t['content']
            reply_to_html = ''.join(_blockquote(p, base, _quote_html(p['quoted'], base)) for p in t.get('reply_to', []))
            description_html = (f'{reply_to_html}{linkify(t["content"])}{render_media(t["media"])}'
                                f'{_quote_html(t["quoted"], base)}')
        parts.append(f"""
    <item>
      <title>{cdata(title_text)}</title>
      <description>{cdata(description_html)}</description>
      <link>{escape(_turl(base, t))}</link>
      <guid isPermaLink="false">{t['id']}</guid>
      <pubDate>{to_rfc822(t['published_at'])}</pubDate>
    </item>""")

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>@{escape(username)}{escape(label)}</title>
    <link>{escape(base)}/{escape(username)}</link>
    <description>Twitter feed for @{escape(username)}{escape(label)}</description>{''.join(parts)}
  </channel>
</rss>"""


# --------------------------------------------------------------------------
# request handling (transport independent)
# --------------------------------------------------------------------------
cache = {}
USERNAME_RE = re.compile(r'^[A-Za-z0-9_]{1,15}$')
RSS_HEADERS = [('Content-Type', 'application/rss+xml; charset=UTF-8')]
TEXT_HEADERS = [('Content-Type', 'text/plain; charset=UTF-8')]


def _text(status, msg):
    return status, list(TEXT_HEADERS), msg.encode()


def handle_request(query_string):
    """-> (status_line, [(header, value)], body_bytes)"""
    params = dict(urllib.parse.parse_qsl(query_string or '', keep_blank_values=True))

    username = (params.get('user') or CONFIG['default_user']).strip().lstrip('@')
    if not USERNAME_RE.match(username):
        return _text('400 Bad Request', "'user' must be a valid Twitter username")
    try:
        limit = max(1, min(int(params.get('limit', DEFAULT_LIMIT)), 100))
    except ValueError:
        return _text('400 Bad Request', "'limit' must be an integer")
    try:
        feed = resolve_feed(params)
        base = normalize_base(params.get('d') or params.get('domain'))
    except ValueError as exc:
        return _text('400 Bad Request', str(exc))

    key = f'{username.lower()}:{limit}:{feed}:{base}'
    now = time.time()
    hit = cache.get(key)
    if hit and now - hit[0] < CACHE_TTL:
        log.info('cache HIT %s', key)
        return '200 OK', list(RSS_HEADERS), hit[1]

    try:
        user, items = get_tweets(username, limit, feed)
        body = build_rss(user['username'] or username, items, FEEDS[feed]['label'], base).encode()
    except NotFoundError as exc:
        return _text('404 Not Found', str(exc))
    except UpstreamError as exc:
        return _text('502 Bad Gateway', str(exc))
    except ConfigError as exc:
        return _text('500 Internal Server Error', str(exc))
    except Exception as exc:
        log.exception('unhandled error for %s', key)
        return _text('500 Internal Server Error', f'{exc.__class__.__name__}: {exc}')

    if len(cache) >= MAX_CACHE_ENTRIES:
        for k in [k for k, (ts, _) in cache.items() if now - ts >= CACHE_TTL] or list(cache)[:50]:
            cache.pop(k, None)
    cache[key] = (time.time(), body)  # TTL starts after the delayed fetch
    return '200 OK', list(RSS_HEADERS), body


def application(environ, start_response):
    """WSGI entry point (also: gunicorn tw2rss_core:application)."""
    status, headers, body = handle_request(environ.get('QUERY_STRING', ''))
    start_response(status, headers + [('Content-Length', str(len(body)))])
    return [body]


app = application  # backwards compatible name
