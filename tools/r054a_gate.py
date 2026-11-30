"""Read-only standard-library scheduling pre-gate; never grants publication authority."""
import json, hashlib, os, re, subprocess, tempfile, time
from pathlib import Path
from datetime import datetime,timezone
from r054a_schedule import due
ROOT=Path(__file__).resolve().parents[1]
REPO='slataria-hub/formula1'
WORKFLOW='.github/workflows/f1-draft-update.yml'
def sha(b):return hashlib.sha256(b).hexdigest()
def canon(o):return json.dumps(o,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
def hexid(x,n):
    if not isinstance(x,str) or not re.fullmatch('[a-f0-9]{'+str(n)+'}',x):raise ValueError('bad digest')
    return x
def git(*args):return subprocess.check_output(['git','-C',str(ROOT),*args],stderr=subprocess.DEVNULL,timeout=60)
def read_tip(branch):
    ref='refs/heads/'+branch
    row=git('ls-remote','--exit-code','origin',ref).decode().split()
    if len(row)!=2 or row[1]!=ref:raise ValueError('remote head mismatch')
    h=hexid(row[0],40);git('fetch','--no-tags','origin',ref)
    if git('rev-parse','FETCH_HEAD').decode().strip()!=h:raise ValueError('remote advanced')
    return h
def attest(raw,code):
    with tempfile.TemporaryDirectory() as td:
        p=Path(td)/'state.json';p.write_bytes(raw)
        subprocess.run(['gh','attestation','verify',str(p),'--repo',REPO,'--signer-workflow',REPO+'/'+WORKFLOW,'--signer-digest',code,'--source-digest',code,'--source-ref','refs/heads/main','--deny-self-hosted-runners'],check=True,timeout=90,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def gate():
    e=os.environ;code=hexid(e.get('F1_AUTO_TRUSTED_COMMIT'),40);pin=hexid(e.get('F1_AUTO_POLICY_SHA256'),64)
    expected={'GITHUB_ACTIONS':'true','GITHUB_REPOSITORY':REPO,'GITHUB_REPOSITORY_ID':'1473346830','GITHUB_REF':'refs/heads/main','GITHUB_SHA':code,'GITHUB_WORKFLOW_SHA':code,'GITHUB_WORKFLOW_REF':REPO+'/'+WORKFLOW+'@refs/heads/main','RUNNER_ENVIRONMENT':'github-hosted','F1_AUTO_ENABLED':'true','F1_AUTO_PROTECTION_CONFIRMED':'true'}
    if e.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and e.get('F1_AUTO_ENABLED')=='false' and (e.get('F1_R054C_MANUAL_COMMIT') or e.get('F1_R054C_ROLLBACK')=='true'):
        expected['F1_AUTO_ENABLED']='false'
    if any(e.get(k)!=v for k,v in expected.items()) or git('rev-parse','HEAD').decode().strip()!=code:raise ValueError('untrusted pre-gate context')
    if git('remote','get-url','origin').decode().strip() not in ('https://github.com/'+REPO,'https://github.com/'+REPO+'.git'):raise ValueError('origin mismatch')
    polraw=(ROOT/'references/r054a-public-policy.json').read_bytes()
    if sha(polraw)!=pin:raise ValueError('policy mismatch')
    pol=json.loads(polraw)
    if pol['version']!=2:raise ValueError('migration required')
    if e.get('GITHUB_EVENT_NAME')=='workflow_dispatch':return True,'MANUAL'
    if e.get('GITHUB_EVENT_NAME')!='schedule':raise ValueError('event type')
    h=read_tip('f1-publication-state');raw=git('show',h+':state.json');attest(raw,code);s=json.loads(raw)
    if s['version']!=1 or s['trustedCommit']!=code or s['policySha256']!=pin:raise ValueError('state generation mismatch')
    if git('rev-list','--parents','-n','1',h).decode().split()!=[h,s['parent']]:raise ValueError('state parent mismatch')
    anchor=hexid(e.get('F1_R054A_OLD_STATE'),40)
    if anchor==h:raise ValueError('migration absent')
    git('merge-base','--is-ancestor',anchor,h)
    # A signed pointer to an already published release determines the calendar. No archive download.
    cur=s['current'];rc=hexid(cur['releaseCommit'],40);rr=read_tip('f1-releases');git('merge-base','--is-ancestor',rc,rr)
    d=json.loads(git('show',rc+':release.json'));body={k:v for k,v in d.items() if k!='releaseId'}
    if d['releaseId']!=cur['releaseId'] or sha(canon(body))!=cur['releaseId']:raise ValueError('release identity mismatch')
    dc=hexid(d['dataCommit'],40);dh=read_tip('f1-approved-data');git('merge-base','--is-ancestor',dc,dh)
    data=git('show',dc+':official.json')
    if len(data)>=90*1024*1024 or sha(data)!=d['officialSha256']:raise ValueError('calendar data hash mismatch')
    events=json.loads(data)['events'];last=(s['lastAttempt'] or {}).get('at')
    return due(last,datetime.now(timezone.utc),events,pol['intervalMinutes']),'CALENDAR'
def main():
    start=time.perf_counter();cpu=time.process_time()
    try:
        result,reason=gate();duration=time.perf_counter()-start
        with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as f:f.write('due='+str(result).lower()+'\n')
        print(f'R054A_GATE {reason} due={str(result).lower()} wallSeconds={duration:.3f} pythonCpuSeconds={time.process_time()-cpu:.3f}; no archive download')
    except Exception as exc:
        print('R054A_GATE_BLOCKED:',type(exc).__name__);return 1
    return 0
if __name__=='__main__':raise SystemExit(main())
