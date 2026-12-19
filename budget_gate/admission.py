"""Validate an owner-reviewed candidate. This module contains no uploader."""
from datetime import datetime, timezone
import hashlib
import json
import tempfile
import re
import subprocess
from pathlib import Path

from footage_guard import GateError, require, sha256, verify_against_current_manifest

REVIEW = ('decoded_audio','burned_captions','other_rendered_text','title','description','comment',
          'footage_licenses_and_relevance','within_channel_nonreuse')


def read_obj(p):
    try: v=json.loads(p if isinstance(p,bytes) else Path(p).read_bytes())
    except (OSError,ValueError) as exc: raise GateError('missing or unreadable exact evidence') from exc
    require(isinstance(v,dict),'invalid exact evidence object')
    return v


def parse_time(s):
    try:
        d=datetime.fromisoformat(s.replace('Z','+00:00'))
        require(d.tzinfo is not None,'timestamp without timezone')
        return d.astimezone(timezone.utc)
    except (TypeError,ValueError,AttributeError) as exc: raise GateError('invalid timestamp') from exc


def authorize(draft, ledger, channel, approval, signature, approved_signing_public_key, now, *, qualification=False):
    draft = Path(draft)
    require(all(Path(f).is_file() for f in (approval, signature, approved_signing_public_key)), 'missing independent signed review receipt')
    evidence=Path(approval).read_bytes()
    signature_bytes=Path(signature).read_bytes()
    require(0<len(evidence)<=16384 and len(signature_bytes)==64,'approval or its signature outside expected bounds')
    with tempfile.TemporaryDirectory(prefix='verify-budget-review-') as d:
        f=Path(d)/'receipt'; sf=Path(d)/'signature'; f.write_bytes(evidence); sf.write_bytes(signature_bytes)
        checked=subprocess.run(['openssl','pkeyutl','-verify','-pubin','-keyform','PEM','-inkey',str(approved_signing_public_key),
                                '-rawin','-in',str(f),'-sigfile',str(sf)],capture_output=True)
    require(checked.returncode==0,'review signature invalid')
    a=read_obj(evidence)
    require((a.get('qualification_only') is True) == qualification,'qualification cannot authorize production (or the inverse)')
    manifest=draft/'footage-manifest.json'; media=draft/'video.mp4'; meta=draft/'meta.json'
    mb=manifest.read_bytes(); tb=meta.read_bytes()
    require(0<len(mb)<=131072 and 0<len(tb)<=16384,'exact metadata or manifest exceeds expected bounds')
    m=read_obj(mb); text=read_obj(tb)
    require(a.get('schema')==1 and a.get('decision')=='approved-for-exact-release' and a.get('channel')==channel,
            'review is not scoped to a release on this channel')
    require(a.get('review')=={k:'pass' for k in REVIEW},'incomplete independent viewer-surface or footage review')
    require(a.get('manifest_sha256')==hashlib.sha256(mb).hexdigest() and a.get('meta_sha256')==hashlib.sha256(tb).hexdigest() and a.get('render_sha256')==sha256(media) and a.get('ledger_sha256')==sha256(ledger),
            'approval does not bind these exact files and ledger')
    require(a.get('topic_id')==m.get('topic_id') and 'publish_at' in text and a.get('publish_at')==text['publish_at'], 'topic or schedule changed')
    reviewed, expires=map(parse_time,(a.get('reviewed_at'),a.get('expires_at')))
    require(reviewed<=now<expires,'review receipt expired or timestamp is in the future')
    require((expires-reviewed).total_seconds()<=86400,'release approval too wide')
    require(text.get('privacy')=='public','release metadata not scoped to public')
    require(isinstance(text.get('title'),str) and isinstance(text.get('description'),str), 'exact viewer metadata invalid')
    require('comment' in text and (text['comment'] is None or isinstance(text['comment'],str)), 'comment not explicitly decided')
    verify_against_current_manifest(m,media,meta,ledger,channel)
    a['_verified_approval_sha256']=hashlib.sha256(evidence).hexdigest()
    return a,m,text


def enter_release(draft, ledger, channel, approval, signature, approved_key, now, reserve_if_current, *, qualification=False):
    """Production caller must supply an authenticated durable compare-and-swap.

    No retry or release is allowed without this exact new reservation. Only return
    release identity/data, not a publish call. A live reservation blocks a rerun
    until a signed-out and native reconciliation binds the matching video ID.
    """
    a,m,text=authorize(draft,ledger,channel,approval,signature,approved_key,now,qualification=qualification)
    token={'schema':1,'channel':channel,'topic_id':m['topic_id'],'manifest_sha256':a['manifest_sha256'],
           'render_sha256':a['render_sha256'],'meta_sha256':a['meta_sha256'],'approval_sha256':a['_verified_approval_sha256'],'qualification_only':qualification}
    require(reserve_if_current(a['ledger_sha256'],token) is True,'reservation missing or stale ledger; no release')
    return token,text
