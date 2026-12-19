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

