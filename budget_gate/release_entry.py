"""Native isolated Budget publisher. Fail closed unless one exact permit is valid."""
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from urllib.parse import urlencode
import urllib.request

from dry_run import check_private_not_public,MEDIA_COMMIT,MEDIA_SHA,TOPIC
from footage_guard import require,sha256,GateError
from one_run_permit import verify,hash_bytes
from ssh_reader import SSHReader,CHANNEL
from youtube_sink import YouTube

HERE=Path(__file__).resolve().parent

def accessible_video(yt,video,meta):
    q=urlencode({'id':video,'part':'snippet,status'})
    j=yt.request('https://www.googleapis.com/youtube/v3/videos?'+q,headers=yt.credentials())
    items=j.get('items',[])
    if len(items)!=1:return False
    x=items[0]; snippet=x.get('snippet',{})
    if not (snippet.get('channelId')==CHANNEL and snippet.get('title')==meta['title'] and snippet.get('description')==meta['description'] and x.get('status',{}).get('privacyStatus')=='public'):return False
    q=urlencode({'url':'https://www.youtube.com/watch?v='+video,'format':'json'})
    try:
        with urllib.request.urlopen('https://www.youtube.com/oembed?'+q,timeout=12) as r:
            data=json.loads(r.read(16384)); return data.get('title')==meta['title'] and data.get('author_name')=='Budget Tools Editorial'
    except (OSError,ValueError):return False


def run(root):
    mode=os.environ.get('BUDGET_GATE_MODE');require(mode in ('qualification','release'),'invalid publisher mode')
    proving=mode=='qualification'
    check_private_not_public()
    key=Path(root)/'deploy';key.write_text(os.environ.pop('BUDGET_REVIEW_REPO_SSH_KEY').strip()+'\n');key.chmod(0o600)
    journal=SSHReader(root/'git',key,HERE/'known_hosts')
    revision=journal.fetch(f'review-topic-{TOPIC}');require(revision==MEDIA_COMMIT,'incorrect exact private video revision')
    draft=root/'artifact';draft.mkdir(mode=0o700)
    for file,cap in [('video.mp4',32*1024*1024),('meta.json',16384),('footage-manifest.json',131072)]:
        (draft/file).write_bytes(journal.blob(revision,f'review/topic-{TOPIC}/{file}',cap))
    require(sha256(draft/'video.mp4')==MEDIA_SHA,'exact reviewed media changed')
    permit_ref=f'approval-topic-{TOPIC}-'+('wire-qualification' if proving else 'release')
    # Only allow a short arming period after the run ID becomes visible, with no writes while waiting.
    ref=None
    for i in range(9):
        try:ref=journal.fetch(permit_ref)
        except GateError:
            if i==8:raise GateError('no exact private permit appeared; did not start upload')
            time.sleep(12)
        else:break
    prefix=f'approval/topic-{TOPIC}/'
    permit=root/'permit.json';permit.write_bytes(journal.blob(ref,prefix+'one-run.json',16384)); sig=root/'permit.sig';sig.write_bytes(journal.blob(ref,prefix+'one-run.sig',1024)); before=root/'ledger-snapshot.json';before.write_bytes(journal.blob(ref,prefix+'ledger-snapshot.json',2*1024*1024))
    branch='wire-qualification-ledger' if proving else 'release-ledger'
    live,live_rev,live_hash,raw=journal.read(branch)
    media,meta,reservation=verify(draft=draft,ledger_snapshot=before,channel=CHANNEL,permit=permit,sig=sig,reviewer=HERE/'reviewer-public.pem',live_ledger=live,live_ref=live_rev,runner=os.environ,now=datetime.now(timezone.utc),media_revision=revision,qualification=proving)
    actual=YouTube(); ids=actual.latest_upload_ids(CHANNEL); expected=[x['video_id'] for x in reversed(live['videos'][-10:])]
    require(ids==expected,'live YouTube uploads differ from the exact ten on the private ledger; hold')
    if proving:
        # The test branch's pending reservation is synthetic; the actual production lane must stay untouched.
        owned,prod_rev,prod_hash,_=journal.read('release-ledger')
        require(owned['pending'] is None and prod_hash==sha256(before),'qualification found a production reservation or history change')
        require(journal.read(branch)[1:3]==(live_rev,live_hash),'qualification fixture reservation changed')
        print('Budget one-run wired no-write proof passed: exact native run ID, signature, bytes, pinned reviewer, actual uploads, private reservation and unchanged production ledger; zero upload or backup calls')
        return
    # Last provider check immediately before the only native upload call; never retry on any response.
    require(journal.read(branch)[1:3]==(live_rev,live_hash),'live reservation changed before upload; hold')
    video=actual.upload_once(media,meta)
    if not (isinstance(video,str) and len(video)==11 and all(c.isalnum() or c in '-_' for c in video)):
        raise GateError('upload result uncertain, keep the reservation and reconcile independently; never retry')
    if accessible_video(actual,video,meta):
        print('Exact public receipt verified: https://www.youtube.com/watch?v='+video)
    else:
        raise GateError('provider returned an upload ID but exact public readback is not yet verified; keep reservation and never retry')

if __name__=='__main__':
    try:
        with tempfile.TemporaryDirectory(prefix='budget-native-publish-',dir=os.environ.get('RUNNER_TEMP')) as t:run(Path(t))
    except (GateError,ValueError,KeyError,OSError) as e:
        print('Budget publisher stopped: '+(e.args[0] if isinstance(e,GateError) and e.args else type(e).__name__))
        raise SystemExit(2)
