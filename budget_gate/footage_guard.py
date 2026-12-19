"""Fail-closed, channel-local stock footage validation, without API or upload access."""
import hashlib
import json
import re
from pathlib import Path

SCHEMA = 1
WINDOW = 10
LICENSES = {'pixabay':'https://pixabay.com/service/license-summary/', 'mixkit':'https://mixkit.co/license/#videoFree', 'pexels':'https://www.pexels.com/license/'}
SOURCES = frozenset(LICENSES)
SHA = re.compile(r'[0-9a-f]{64}')
VIDEO = re.compile(r'[A-Za-z0-9_-]{11}')
ASSET = re.compile(r'[1-9][0-9]{0,19}')


class GateError(RuntimeError):
    pass


def require(value, message):
    if not value:
        raise GateError(message)


def sha256(path):
    dig = hashlib.sha256()
    with open(path, 'rb') as source:
        for part in iter(lambda: source.read(1024 * 1024), b''):
            dig.update(part)
    return dig.hexdigest()


def validate_asset(asset):
    require(isinstance(asset, dict), 'invalid asset object')
    source, aid, digest = (asset.get(k) for k in ('source', 'asset_id', 'sha256'))
    require(source in SOURCES, 'unrecognized source library')
    require(isinstance(aid, str) and ASSET.fullmatch(aid), 'invalid provider asset ID')
    require(isinstance(digest, str) and SHA.fullmatch(digest), 'invalid SHA-256')
    return (source, aid), digest


def load_ledger(path, channel):
    try:
        ledger = json.loads(Path(path).read_bytes())
    except (OSError, ValueError) as err:
        raise GateError('missing or unreadable footage ledger') from err
    require(isinstance(ledger, dict) and ledger.get('schema') == SCHEMA and ledger.get('channel') == channel,
            'footage ledger schema or channel mismatch')
    require(ledger.get('pending') is None and 'pending' in ledger, 'unresolved or unknown earlier upload reservation')
    rows = ledger.get('videos')
    require(isinstance(rows, list) and len(rows) >= WINDOW, 'last ten videos not accounted for')
    prior = set()
    for row in rows:
        require(isinstance(row, dict), 'invalid video row')
        vid = row.get('video_id')
        require(isinstance(vid, str) and VIDEO.fullmatch(vid) and vid not in prior, 'invalid or duplicate video ID')
        prior.add(vid)
        require(row.get('completeness') in ('exact-render-manifest', 'conservative-selected-superset'), 'unknown footage coverage')
        require(isinstance(row.get('render_sha256'), str) and SHA.fullmatch(row['render_sha256']), 'missing render identity')
        if row['completeness'] == 'conservative-selected-superset':
            require(all(isinstance(row.get(k), str) and row[k].isdigit() for k in ('workflow_run_id','artifact_id')),
                    'missing legacy evidence references')
        require(isinstance(row.get('assets'), list) and row['assets'], 'empty/unknown historic scene set')
        for asset in row['assets']:
            validate_asset(asset)
    return rows


def blocked_assets(rows):
    indexes = [validate_asset(a) for row in rows[-WINDOW:] for a in row['assets']]
    return ({p for p, _ in indexes}, {h for _, h in indexes})


def eligible(asset, blocked):
    ident, digest = validate_asset(asset)
    return ident not in blocked[0] and digest not in blocked[1]


def validate_sequence(seq, provenance, rows, channels=('pixabay','mixkit')):
    excluded = blocked_assets(rows)
    used_ids, used_hashes = set(), set()
    records = []
    for path, seconds in seq:
        asset = provenance.get(path)
        require(asset is not None, 'render input has no stock provenance')
        ident, digest = validate_asset(asset)
        require(eligible(asset, excluded), 'footage present in one of the last ten videos')
        require(ident not in used_ids and digest not in used_hashes, 'same footage appears twice in the render')
        require(sha256(path) == digest, 'render input changed after footage selection')
        require(isinstance(seconds, (float,int)) and 0 < seconds < 600, 'invalid scene duration')
        require(asset.get('license_url') == LICENSES[ident[0]], 'missing provider license evidence')
        require(bool(asset.get('query')), 'missing scene relevance search term')
        used_ids.add(ident)
        used_hashes.add(digest)
        records.append({**asset,'scene':len(records)+1,'seconds':round(seconds,3)})
    require(len(records)>=3 and set(channels).issubset({r['source'] for r in records}), 'multiple free libraries not represented')
    require(all(a['source'] != b['source'] for a,b in zip(records,records[1:])), 'adjacent stock scenes must switch libraries')
    return records


def verify_against_current_manifest(manifest, mp4, meta, ledger, channel):
    require(manifest.get('schema') == SCHEMA and manifest.get('channel') == channel, 'manifest schema/channel mismatch')
    require(manifest.get('render_sha256') == sha256(mp4), 'final render changed')
    require(manifest.get('meta_sha256') == sha256(meta), 'viewer metadata changed')
    require(manifest.get('ledger_sha256') == sha256(ledger), 'ledger moved since exact draft review; readmission required')
    rows = load_ledger(ledger,channel)
    seen_ids, seen_hashes, providers = set(), set(), set()
    prev = None
    scenes = manifest.get('scenes')
    require(isinstance(scenes,list) and len(scenes)>=3,'missing exact scene manifest')
    for number, asset in enumerate(scenes,1):
        ident, dig=validate_asset(asset)
        require(asset.get('scene')==number and eligible(asset,blocked_assets(rows)), 'scene index or history mismatch')
        require(asset.get('license_url')==LICENSES[ident[0]] and bool(asset.get('query')), 'missing source license or scene search')
        require(ident not in seen_ids and dig not in seen_hashes and ident[0]!=prev,'repeated scene or adjacent source')
        prev=ident[0]
        providers.add(prev)
        seen_ids.add(ident)
        seen_hashes.add(dig)
    require(len(providers)>=2,'multisource coverage missing')
