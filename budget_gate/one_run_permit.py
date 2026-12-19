"""Verify a separately signed, pre-reserved permit for one immutable Actions run.

An Actions runner needs only the review repository's read-only key. The separate
signing gate writes a reservation once to the private ledger before it exposes a
permit. A rerun cannot acquire authority, and an ambiguous write stays held.
"""
import hashlib
import json
import re
from datetime import timedelta
from pathlib import Path

from admission import authorize,parse_time
from footage_guard import require,GateError

REPOSITORY='healthworldweb-editorial/yt-auto-video-budget-tools'
REPO_ID='1483251174'
WORKFLOW='.github/workflows/gated-publisher-release.yml'
CLOCK_SLOTS_UTC=((5,30),(11,30),(17,30))
HEX40=re.compile('[0-9a-f]{40}')
MAX_MEDIA=32*1024*1024


def canonical(v):return (json.dumps(v,ensure_ascii=False,indent=2)+'\n').encode()

def hash_bytes(v):return hashlib.sha256(v).hexdigest()


def verify(*,draft,ledger_snapshot,channel,permit,sig,reviewer,live_ledger,live_ref,runner,now,media_revision,qualification=False):
    require(runner.get('GITHUB_REPOSITORY')==REPOSITORY and runner.get('GITHUB_REPOSITORY_ID')==REPO_ID,
            'not the exact Budget publisher repository')
    require(runner.get('GITHUB_REF')=='refs/heads/main' and runner.get('GITHUB_EVENT_NAME')=='workflow_dispatch',
            'not the owner-controlled manual publisher path')
    require(runner.get('GITHUB_RUN_ATTEMPT')=='1','a replayed native run can never publish')
    require(runner.get('GITHUB_WORKFLOW_REF')==f'{REPOSITORY}/{WORKFLOW}@refs/heads/main','wrong publisher workflow')
    require(runner.get('GITHUB_ACTOR')=='healthworldweb-editorial','unexpected dispatch actor')
    a,m,meta=authorize(draft,ledger_snapshot,channel,permit,sig,reviewer,now,qualification=qualification)
    require(a.get('native_run_id')==runner.get('GITHUB_RUN_ID') and re.fullmatch('[1-9][0-9]{2,20}',a.get('native_run_id','')),
            'permit is for a different native run')
    require(a.get('publisher_sha')==runner.get('GITHUB_SHA') and HEX40.fullmatch(a.get('publisher_sha','')),
            'publisher has changed since approval')
    require(a.get('media_revision')==media_revision and HEX40.fullmatch(media_revision),'different private media revision')
    require(a.get('reservation_commit')==live_ref and HEX40.fullmatch(live_ref),'current private reservation changed')
    require(live_ledger.get('schema')==1 and live_ledger.get('channel')==channel,'private ledger mismatch')
    require(live_ledger=={**json.loads(Path(ledger_snapshot).read_text()),'pending':live_ledger.get('pending')},'private ledger history changed after the approved snapshot')
    r=live_ledger.get('pending')
    require(isinstance(r,dict) and r.get('state')==('reserved-for-native-no-write-proof' if qualification else 'reserved-for-one-native-publish') and r.get('qualification_only') is qualification,'no exact live reservation')
    require(r.get('channel')==channel and r.get('topic_id')==m['topic_id'] and r.get('native_run_id')==a['native_run_id'],
            'reserved candidate or native run does not match')
    require(r.get('render_sha256')==a['render_sha256'] and r.get('manifest_sha256')==a['manifest_sha256'] and r.get('meta_sha256')==a['meta_sha256'] and r.get('preledger_sha256')==a['ledger_sha256'],
            'private reservation does not bind the same exact output')
    require(r.get('publisher_sha')==a['publisher_sha'] and r.get('media_revision')==media_revision,'reservation has alternate code or media')
    slot,start,end=map(parse_time,(a.get('slot_at'),a.get('upload_window_start'),a.get('upload_window_end')))
    require(r.get('slot_at')==a.get('slot_at') and slot<=start<=now<=end<=slot+timedelta(minutes=12),'expired, early, late or mismatched release window')
    if not qualification:
        require((slot.hour,slot.minute) in CLOCK_SLOTS_UTC and slot.second==0 and slot.microsecond==0,
                'not one of the established channel slots')
        require(slot.isoformat()!='2026-12-19T11:30:00+00:00','the 14:30 Riyadh slot stays intentionally held')
    require(meta.get('publish_at') is None and meta.get('comment') is None and meta.get('paid_promotion') is False,
            'first exact Budget admission has no scheduled override, comment or affiliate metadata')
    with (Path(draft)/'video.mp4').open('rb') as f: media=f.read(MAX_MEDIA+1)
    require(0<len(media)<=MAX_MEDIA and hash_bytes(media)==a['render_sha256'],'media changed before handoff')
    return media,meta,r
