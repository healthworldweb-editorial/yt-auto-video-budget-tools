"""Manual proof only. No upload or remote ledger write can be performed by this entry point."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import tempfile
import urllib.error
import urllib.request

from admission import authorize
from footage_guard import blocked_assets,eligible,load_ledger,require,sha256,GateError
from ssh_reader import SSHReader,CHANNEL
from youtube_reader import YouTube

HERE=Path(__file__).resolve().parent
TOPIC=48
MEDIA_COMMIT='49bc2a25167664816ebd17cb76d71578f76f56ff'
MEDIA_SHA='49bd79db69ac5963e7c68d8048fc0cb93446429e9227139880304854244efe45'
PROD='healthworldweb-editorial/yt-auto-video-budget-tools'


def check_private_not_public():
    target='https://api.github.com/repos/healthworldweb-editorial/budget-footage-review-private'
    req=urllib.request.Request(target,headers={'Accept':'application/vnd.github+json','User-Agent':'BudgetPrivateReviewPublisherProof/1.0'})
    try:
        with urllib.request.urlopen(req,timeout=15):
            raise GateError('review repository is visible without private credentials; hold')
    except urllib.error.HTTPError as err:
        require(err.code==404,'review repository privacy probe could not verify')

def run(root):
    require(os.environ.get('GITHUB_REPOSITORY')==PROD and os.environ.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and os.environ.get('GITHUB_REF')=='refs/heads/main',
            'not the approved Budget manual dry-run path')
    check_private_not_public()
    private_key=root/'deploy-key'; private_key.write_text(os.environ['BUDGET_REVIEW_REPO_SSH_KEY'].strip()+'\n'); private_key.chmod(0o600)
    os.environ.pop('BUDGET_REVIEW_REPO_SSH_KEY')
    j=SSHReader(root/'git',private_key,HERE/'known_hosts')
    m=j.fetch(f'review-topic-{TOPIC}');require(m==MEDIA_COMMIT,'private review packet tip changed')
    artifact=root/'artifact';artifact.mkdir(mode=0o700)
    for file,max_bytes in [('video.mp4',32*1024*1024),('meta.json',16384),('footage-manifest.json',131072)]:
        (artifact/file).write_bytes(j.blob(m,f'review/topic-{TOPIC}/{file}',max_bytes))
    require(sha256(artifact/'video.mp4')==MEDIA_SHA,'exact reviewed media changed')
    a=j.fetch(f'approval-topic-{TOPIC}-qualification'); receipt=root/'receipt.json'; sig=root/'receipt.sig'
    receipt.write_bytes(j.blob(a,f'approval/topic-{TOPIC}/qualification.json',16384)); sig.write_bytes(j.blob(a,f'approval/topic-{TOPIC}/qualification.sig',1024))
    l,ref,digest,raw=j.read();lock=root/'ledger.json';lock.write_bytes(raw)
    reviewed,manifest,txt=authorize(artifact,lock,CHANNEL,receipt,sig,HERE/'reviewer-public.pem',datetime.now(timezone.utc),qualification=True)
    require(l['pending'] is None and reviewed['ledger_sha256']==digest,'dry run could not validate current reservation preconditions')
    require(txt['comment'] is None and txt.get('paid_promotion') is False,'Budget educational/no-comment rule mismatch')
    live=YouTube(); require(live.channel()==CHANNEL,'existing connection does not bind to Budget Tools Editorial')
    # Tamper on a local copy and require rejection before any upload path could use it.
    m=artifact/'meta.json'; old=m.read_bytes(); body=json.loads(old); body['description']+='\nfixture-only altered QA text'; m.write_text(json.dumps(body));
    try:
        try:authorize(artifact,lock,CHANNEL,receipt,sig,HERE/'reviewer-public.pem',datetime.now(timezone.utc),qualification=True)
        except GateError:pass
        else:raise GateError('the wired tampered metadata test did not stop')
    finally: m.write_bytes(old)
    recent=load_ledger(lock,CHANNEL)
    require(not eligible(recent[-1]['assets'][0],blocked_assets(recent)),'the wired last-ten repeat test did not stop')
    # Confirm unchanged state on the provider. Never call journal.transaction or YouTube.upload_once in qualification.
    _,second_ref,second_digest,_=j.read()
    require((second_ref,second_digest)==(ref,digest),'private ledger moved during the wired proof')
    print('Budget no-write proof passed: exact private media and signed qualification; channel read verified; tamper and repeat refused; private ledger unchanged; no upload or backup call')

if __name__=='__main__':
    try:
        with tempfile.TemporaryDirectory(prefix='budget-publisher-',dir=os.environ.get('RUNNER_TEMP')) as tmp:
            run(Path(tmp))
    except (ValueError,KeyError,GateError,OSError) as e:
        # Public job output must not contain private file paths, titles, receipts, secret values or remote response text.
        print('Budget gate held: '+(e.args[0] if isinstance(e,GateError) and e.args else type(e).__name__))
        raise SystemExit(2)
