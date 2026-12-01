"""Daytona V3 public room service. Run one Python process per service."""
import json
import os
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

rooms = {}
lock = Lock()
serial = 0
capacity = 4


class ClientError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def info(room):
    return dict(version=3, code=room['code'], number=room['number'],
                players=len(room['members']), capacity=capacity)


def vehicle(state):
    if not isinstance(state, dict) or not isinstance(state.get('car'), str) or not 0 < len(state['car']) <= 100:
        raise ClientError(400, 'Invalid vehicle state')
    for field, axes, limit in [('pos', 'xyz', 1000000), ('rot', 'xyzw', 1.01)]:
        vector = state.get(field)
        if not isinstance(vector, dict):
            raise ClientError(400, 'Invalid vehicle state')
        for axis in axes:
            value = vector.get(axis)
            if type(value) not in (float, int) or not -limit <= value <= limit:
                raise ClientError(400, 'Invalid vehicle state')
    return {k: state[k] for k in ('pos','rot','car','horn','lights','finish','drop','ready','done','chat') if k in state}


def race(room, now):
    members = room['members']
    tickets = tuple((key, p['state'].get('ready')) for key, p in members.items())
    ready = len(tickets) >= 2 and all(isinstance(t, str) and len(t) == 32 for _, t in tickets)
    if room['start'] and (not ready or tickets != room['ticket'] or now-room['start'] > 75000 or
                          all(p['state'].get('done') == room['round'] for p in members.values())):
        room['start'] = 0
    if not room['start'] and ready and tickets != room['ticket']:
        room.update(start=now+3000, ticket=tickets, round=room['round']+1)
    return dict(round=room['round'], ms=room['start']-now) if room['start'] else dict(round=0, ms=0)


def action(path, body):
    global serial
    now = time.monotonic_ns() // 1000000
    for key, room in list(rooms.items()):
        for token, player in list(room['members'].items()):
            if now - player['seen'] > 60000:
                del room['members'][token]
                room['start'] = 0
        if not room['members']:
            del rooms[key]
    track = body.get('track') or 'city'
    if track not in ('city', 'drag', 'highland'):
        raise ClientError(400, 'Invalid track')
    if path == '/list':
        return dict(version=3, rooms=[info(r) for r in rooms.values() if r['track'] == track])
    if path not in ('/create', '/join', '/tick', '/leave'):
        raise ClientError(404, 'Unknown endpoint')
    state = vehicle(body.get('state')) if path != '/leave' else {}
    code = body.get('code')
    if path == '/create':
        if len(rooms) >= 300:
            raise ClientError(503, 'Room limit reached')
        serial += 1
        code = secrets.token_hex(16)
        rooms[code] = dict(code=code, number=serial, track=track, members={}, start=0, ticket=(), round=0)
    room = rooms.get(code) if isinstance(code, str) else None
    if not room or room['track'] != track:
        raise ClientError(404, 'Room not found' if path == '/join' else 'Session expired')
    members = room['members']
    if path in ('/create', '/join'):
        if room['start'] and now-room['start'] <= 75000:
            raise ClientError(409, 'Race in progress')
        if len(members) >= capacity:
            raise ClientError(409, 'Room is full')
        slot = min(set(range(capacity)) - {p['state']['slot'] for p in members.values()})
        token = secrets.token_hex(24)
        members[token] = dict(state=dict(state, slot=slot), seen=now)
        return dict(info(room), token=token, slot=slot)
    token = body.get('token')
    if not isinstance(token, str) or token not in members:
        raise ClientError(403, 'Session expired')
    if path == '/leave':
        del members[token]
        room['start'] = 0
        if not members:
            del rooms[code]
        return dict(ok=True)
    state['slot'] = members[token]['state']['slot']
    members[token] = dict(state=state, seen=now)
    return dict(info(room), **race(room, now), peers=[p['state'] for t,p in members.items() if t != token])


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def reply(self, status, data=None):
        payload = json.dumps(data, separators=(',', ':')).encode() if data is not None else b''
        self.send_response(status)
        for k,v in [('Content-Type','application/json'), ('Access-Control-Allow-Origin','*'),
                    ('Access-Control-Allow-Headers','Content-Type'), ('Access-Control-Allow-Methods','GET, POST, OPTIONS'),
                    ('Cache-Control','no-store'), ('Content-Length',str(len(payload)))]:
            self.send_header(k,v)
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path == '/':
            self.reply(200, dict(service='Daytona public rooms', version=3))
        else:
            self.reply(404, dict(error='Unknown endpoint'))

    def do_OPTIONS(self):
        self.reply(204)

    def do_POST(self):
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 8192:
                raise ClientError(413, 'Invalid request size')
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ClientError(400, 'Invalid request')
            with lock:
                result = action(self.path, body)
        except ClientError as error:
            self.reply(error.status, dict(error=str(error)))
        except (ValueError, RecursionError):
            self.reply(400, dict(error='Invalid JSON'))
        else:
            self.reply(200, result)

    def log_request(self, code='-', size='-'):
        if code != 200 and code != 204:
            super().log_request(code, size)


if __name__ == '__main__':
    port = int(os.environ.get('PORT', '10000'))
    print(f'Daytona room protocol V3 listening on port {port}', flush=True)
    ThreadingHTTPServer(('0.0.0.0', port), Handler).serve_forever()
