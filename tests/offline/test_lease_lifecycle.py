# -*- coding: utf-8 -*-
"""Lease lifecycle (11-29 22:05 / 22:07 / 22:16).

Three live failures are pinned here:

* a script and the MCP server clobbered each other's token -> every action silently refused;
* a 600 s TTL expired during a turn where the model thought between actions;
* the refusal text ("no lease") never said who held it or when it expired.

Behaviour now: a valid lease held by the SAME owner is JOINED (same token, `adopted: true`), so a
helper can take the lease without rotating it; `force=True` rotates explicitly; refusal messages
carry owner + expiry time.
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT))
import mcp_server_v2 as M  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = '') -> None:
    RESULTS.append((name, bool(ok), str(detail)))


def test_ttl_is_long_enough() -> None:
    check('ttl: at least 20 minutes', M.LEASE_TTL >= 1200, str(M.LEASE_TTL))


def test_join_keeps_the_token() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        original_dir = M._dir
        M._dir = lambda: Path(tmp)  # type: ignore[assignment]
        try:
            first = M.lease_acquire(force=True, reason='unit test')
            token = first['lease']['token']
            M._RUNTIME.lease_token = None          # what a freshly started script sees
            second = M.lease_acquire()
            check('join: ok', second.get('ok') is True, str(second)[:120])
            check('join: adopted flag set', second.get('adopted') is True, str(second)[:120])
            check('join: SAME token kept', second['lease']['token'] == token, str(second['lease']))
            check('join: it did not claim a takeover', second.get('took_over') is False,
                  str(second.get('took_over')))
        finally:
            M._dir = original_dir  # type: ignore[assignment]
            M._RUNTIME.lease_token = None


def test_force_rotates() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        original_dir = M._dir
        M._dir = lambda: Path(tmp)  # type: ignore[assignment]
        try:
            first = M.lease_acquire(force=True, reason='unit test')
            old = first['lease']['token']
            second = M.lease_acquire(force=True, reason='explicit takeover')
            check('force: token rotated', second['lease']['token'] != old, str(second['lease']))
            check('force: reported as takeover', second.get('took_over') is True,
                  str(second.get('took_over')))
        finally:
            M._dir = original_dir  # type: ignore[assignment]
            M._RUNTIME.lease_token = None


def test_require_lease_messages_are_specific() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        original_dir = M._dir
        M._dir = lambda: Path(tmp)  # type: ignore[assignment]
        try:
            M.lease_acquire(force=True)
            token = M._RUNTIME.lease_token
            # 1) another writer rotated it: the message must say so and carry the expiry line
            path = Path(tmp) / 'lease.json'
            lease = json.loads(path.read_text(encoding='utf-8'))
            lease['token'] = 'somebody-else'
            path.write_text(json.dumps(lease), encoding='utf-8')
            try:
                M._require_lease()
                mismatch = ''
            except RuntimeError as exc:
                mismatch = str(exc)
            check('message: mismatch names the takeover', 'another writer took over' in mismatch,
                  mismatch)
            check('message: mismatch carries expiry', 'expires in' in mismatch or 'expired' in mismatch,
                  mismatch)
            # 2) expired lease: the message must carry the expiry line too
            M._RUNTIME.lease_token = token
            lease['token'] = token
            lease['expires_at'] = time.time() - 30
            path.write_text(json.dumps(lease), encoding='utf-8')
            try:
                M._require_lease()
                expired = ''
            except RuntimeError as exc:
                expired = str(exc)
            check('message: expiry reported', 'expired' in expired and 'ago' in expired, expired)
        finally:
            M._dir = original_dir  # type: ignore[assignment]
            M._RUNTIME.lease_token = None



def test_second_call_in_same_process_keeps_token() -> None:
    """Live 11-29 23:04: the server's own second call rotated its token and broke itself."""
    with tempfile.TemporaryDirectory() as tmp:
        original_dir = M._dir
        M._dir = lambda: Path(tmp)  # type: ignore[assignment]
        try:
            first = M.lease_acquire(force=True)
            token = first['lease']['token']
            second = M.lease_acquire()
            check('same process: token kept', second['lease']['token'] == token, str(second['lease']))
            check('same process: adopted flag', second.get('adopted') is True, str(second)[:100])
        finally:
            M._dir = original_dir  # type: ignore[assignment]
            M._RUNTIME.lease_token = None

def main() -> int:
    test_ttl_is_long_enough()
    test_join_keeps_the_token()
    test_force_rotates()
    test_require_lease_messages_are_specific()
    test_second_call_in_same_process_keeps_token()
    failures = 0
    for name, ok, detail in RESULTS:
        print(('PASS ' if ok else 'FAIL ') + name + (f'  ({detail})' if detail else ''))
        if not ok:
            failures += 1
    print(f'{len(RESULTS) - failures}/{len(RESULTS)} checks passed')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
