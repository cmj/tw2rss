#!/usr/bin/env python3

# Twitter RSS generator - standalone WSGI server.
# Needs tw2rss_core.py in the same directory.

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

import tw2rss_core as core

# WSGI entry point, e.g. `gunicorn tw2rss_core:application` also works
app = application = core.application


def main():
    import argparse
    from wsgiref.simple_server import make_server

    parser = argparse.ArgumentParser(description='twitter2rss server')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8080)
    parser.add_argument('--user', default='NASA', help='Default Twitter username to fetch')
    parser.add_argument('--sessions', metavar='PATH',
                        help='sessions.jsonl to use (default: ./sessions.jsonl, then ~/.sessions.jsonl, then $AUTH_TOKENS)')
    args = parser.parse_args()

    core.configure(sessions=args.sessions, default_user=args.user)

    try:
        sessions = core.load_sessions()
    except core.ConfigError as exc:
        sys.exit(f'error: {exc}')
    src = core.find_sessions_file() or '$AUTH_TOKENS'
    suspended = sum(s['suspended'] for s in sessions)
    print(f'Sessions: {len(sessions)} from {src} ({suspended} suspended)')
    base = f'http://{args.host}:{args.port}/?user={args.user}'
    print(f'Serving on {base}')
    print(f'  retweets only: {base}&retweets=1')
    print(f'  replies only:  {base}&replies=only')
    print('Press Ctrl+C to stop.')

    with make_server(args.host, args.port, core.application) as httpd:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
