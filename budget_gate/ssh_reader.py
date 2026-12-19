"""Pinned private repo reader and fast-forward-only journal for a scoped SSH key."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
from datetime import datetime,timezone

from footage_guard import require,GateError

JOURNAL='content/footage-ledger.json'; BRANCH='release-ledger'; CHANNEL='UCY7KUK_a39BsQ2ohaFUc6jQ'
REMOTE='ssh://git@github.com/healthworldweb-editorial/budget-footage-review-private.git'
REF=re.compile(r'(?:review-topic-[0-9]+|approval-topic-[0-9]+-qualification|approval-topic-[0-9]+-wire-qualification|approval-topic-[0-9]+-release|wire-qualification-ledger|release-ledger)')
SHA=re.compile(r'[a-f0-9]{40}')


class SSHReader:
    branch=BRANCH
    def __init__(self, directory, key, known_hosts):
        self.d=Path(directory); self.d.mkdir(mode=0o700); self.env=os.environ.copy()
        for k in list(self.env):
            if k.startswith('GIT_'):self.env.pop(k)
        self.env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL='/dev/null',GIT_TERMINAL_PROMPT='0',
                        GIT_SSH_COMMAND=shlex.join(['ssh','-F','/dev/null','-i',str(key),'-o','IdentitiesOnly=yes',
                                 '-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o',f'UserKnownHostsFile={known_hosts}',
                                 '-o','GlobalKnownHostsFile=/dev/null','-o','HostKeyAlgorithms=ssh-ed25519','-o','ConnectTimeout=12']))
        self.git('init','--quiet')
        self.env.update(GIT_AUTHOR_NAME='Budget release reservation',GIT_AUTHOR_EMAIL='healthworldweb-editorial@users.noreply.github.com',
                        GIT_COMMITTER_NAME='Budget release reservation',GIT_COMMITTER_EMAIL='healthworldweb-editorial@users.noreply.github.com')

    def git(self,*args,raw=None):
        try:
            p=subprocess.run(['git',*args],input=raw,cwd=self.d,env=self.env,capture_output=True,check=False,timeout=90)
        except (OSError,subprocess.TimeoutExpired) as e:
            raise GateError('scoped Git operation incomplete; hold') from e
        require(p.returncode==0,f'scoped Git {args[0]} failed; hold')
        return p.stdout

    def fetch(self,ref):
        require(REF.fullmatch(ref),'not an approved private ref')
        self.git('fetch','--quiet','--no-tags','--depth=1','--no-recurse-submodules',REMOTE,'refs/heads/'+ref)
        c=self.git('rev-parse','FETCH_HEAD').decode().strip()
        require(SHA.fullmatch(c),'unknown private revision')
        return c

    def blob(self,commit,path,cap):
        require(SHA.fullmatch(commit) and re.fullmatch(r'(?:[a-z0-9_.-]+/)*[a-z0-9_.-]+',path) and '..' not in Path(path).parts,'unexpected object path')
        obj=f'{commit}:{path}'
        n=int(self.git('cat-file','-s',obj))
        require(0<n<=cap,'private object exceeds expected size')
        data=self.git('cat-file','blob',obj)
        require(len(data)==n,'private object data incomplete')
        return data

    def read(self,branch=BRANCH):
        require(branch in (BRANCH,'wire-qualification-ledger'),'unexpected ledger branch')
        commit=self.fetch(branch)
        b=self.blob(commit,JOURNAL,2*1024*1024)
        l=json.loads(b)
        require(l.get('schema')==1 and l.get('channel')==CHANNEL and 'pending' in l,'wrong private ledger identity')
        return l,commit,hashlib.sha256(b).hexdigest(),b

