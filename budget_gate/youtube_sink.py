"""YouTube publisher endpoint; reads or writes only after upstream exact admission."""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from footage_guard import GateError,require

OAUTH='https://oauth2.googleapis.com/token'
DATA='https://www.googleapis.com/youtube/v3'
UPLOAD='https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status'

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*a,**k):return None

class YouTube:
    def __init__(self):
        keys=('YT_CLIENT_ID','YT_CLIENT_SECRET','YT_REFRESH_TOKEN')
        require(all(os.environ.get(k) for k in keys),'missing approved Budget YouTube connection')
        self.op=urllib.request.build_opener(NoRedirect)
        cid,secret,rt=(os.environ[k] for k in keys)
        auth=urllib.parse.urlencode(dict(client_id=cid,client_secret=secret,refresh_token=rt,grant_type='refresh_token')).encode()
        self.access=self.request(OAUTH,'POST',auth,{'Content-Type':'application/x-www-form-urlencoded'},True)['access_token']
        require(isinstance(self.access,str) and bool(self.access),'no usable authorization')

    def request(self,url,method='GET',body=None,headers=None,json_body=True):
        req=urllib.request.Request(url,data=body,headers=headers or {},method=method)
        try:
            with self.op.open(req,timeout=50 if method!='PUT' else 120) as resp:
                return json.loads(resp.read(1024*1024)) if json_body else dict(resp.headers.items())
        except urllib.error.HTTPError as e:raise GateError(f'YouTube {method} rejected ({e.code}); hold') from e
        except (OSError,ValueError) as e:raise GateError(f'YouTube {method} did not verify; hold') from e

    def credentials(self):return {'Authorization':'Bearer '+self.access}
    def channel(self):
        a=self.request(DATA+'/channels?part=id&mine=true',headers=self.credentials())
        ids=[i.get('id') for i in a.get('items',[])]
        require(len(ids)==1 and isinstance(ids[0],str),'YouTube token is not bound to one known channel')
        return ids[0]

    def latest_upload_ids(self,expected_channel):
        source=self.request(DATA+'/channels?part=id,contentDetails&mine=true',headers=self.credentials())
        matches=[x for x in source.get('items',[]) if x.get('id')==expected_channel]
        require(len(matches)==1,'cannot resolve exact channel uploads source')
        pid=matches[0]['contentDetails']['relatedPlaylists']['uploads']
        require(isinstance(pid,str) and re.fullmatch('[A-Za-z0-9_-]{24}',pid),'invalid uploads playlist identity')
        query=urllib.parse.urlencode({'part':'contentDetails','playlistId':pid,'maxResults':10})
        result=self.request(DATA+'/playlistItems?'+query,headers=self.credentials())
        ids=[x.get('contentDetails',{}).get('videoId') for x in result.get('items',[])]
        require(len(ids)==10 and len(set(ids))==10 and all(isinstance(x,str) and re.fullmatch('[A-Za-z0-9_-]{11}',x) for x in ids),'could not read an exact latest ten')
        return ids

    def upload_once(self,media,meta):
        # Budget's approved educational pilot has no comment or paid promotion.
        # Refuse rather than omitting metadata that another lane may need.
        require(meta.get('comment') is None and meta.get('paid_promotion') is False,'this exact Budget lane has no comment or paid promotion pathway')
        require(meta['privacy']=='public' and isinstance(meta.get('description'),str),'publication metadata changed')
        status={'privacyStatus':'public','selfDeclaredMadeForKids':False}
        if meta.get('publish_at'):status.update(privacyStatus='private',publishAt=meta['publish_at'])
        body=dict(snippet=dict(title=meta['title'],description=meta['description'],categoryId='27',defaultLanguage='en'),status=status)
        heads=self.credentials();heads.update({'Content-Type':'application/json','X-Upload-Content-Type':'video/mp4','X-Upload-Content-Length':str(len(media))})
        res=self.request(UPLOAD,'POST',json.dumps(body).encode(),heads,False)
        loc=next((v for k,v in res.items() if k.casefold()=='location'),''); u=urllib.parse.urlparse(loc)
        require(u.scheme=='https' and u.hostname=='www.googleapis.com' and not (u.username or u.password or u.port or u.fragment) and u.path=='/upload/youtube/v3/videos','unrecognized upload session origin; never send media there')
        headers=self.credentials();headers.update({'Content-Type':'video/mp4','Content-Length':str(len(media))})
        r=self.request(loc,'PUT',media,headers,True)
        return r.get('id')
