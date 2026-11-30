"""Owner-pinned automatic release authority; manual pages_release.authorize is unchanged.
Only a GitHub-hosted, exact pinned workflow can attest a decision. No self-issued manual pin.
All mutable refs contain only data; no checkout/execution from them. CLI writes require CI guard.
"""
import argparse, csv, io, json, os, re, subprocess, tempfile, time
from pathlib import Path
from activate_update import stamp, private_path
from static_build import sha, parse_json, write_assets
from release_store import canon, require_id, load_files, record
from persist_draft import Store, verify as verify_draft
import pages_release as p
from prepare_approved_inputs import project_verified
from post_deploy_smoke import check
from repository_audit import inspect_bytes
from validate_data import ROOT
import r054a_generation as generation
import r054c_continuity as continuity
import r054d_recovery as recovery

REPO='slataria-hub/formula1'
WORKFLOW='.github/workflows/f1-draft-update.yml'
BRANCH='refs/heads/main'
STATE='f1-publication-state'
REFS=('main','f1-data','f1-approved-data','f1-media','f1-releases',STATE)
POLICY=ROOT/'references/F1-012.5_automation_policy.json'
ACTIVE_POLICY=ROOT/generation.NEW_POLICY
ALLOWED={'new_sessions','new_standings','new_calendars','new_seasons','confirmed_participants','compatible_future_schedule','existing_media_rebinding'}
AUTO_FILES={'release.json','auto-approval.json','review.json'}
ENTRY={'releaseCommit','releaseId','approvalType','approvalSha256','deployedAt','smokeAt','runId'}
STATE_FIELDS={'version','policySha256','trustedCommit','parent','lastAttempt','lastSuccessfulCheck','current','previous','event','runId','at'}

def entry_valid(e):
    if not isinstance(e,dict) or set(e)!=ENTRY:raise ValueError('publication entry shape')
    p.commit_id(e['releaseCommit']);require_id(e['releaseId']);require_id(e['approvalSha256'])
    if e['approvalType'] not in ('manual','automatic') or not re.fullmatch(r'[0-9]+',e['runId']):raise ValueError('publication entry authority')
    p.validate_time(e['deployedAt']);p.validate_time(e['smokeAt'])
    from datetime import datetime
    if datetime.fromisoformat(e['smokeAt'])<datetime.fromisoformat(e['deployedAt']):raise ValueError('smoke precedes deploy')
    return e

def policy_v1(raw,pin,code):
    require_id(pin);p.commit_id(code)
    if sha(raw)!=pin:raise ValueError('owner policy SHA differs')
    d=parse_json(raw)
    if set(d)!={'version','repository','repositoryId','workflow','branch','allowed','independentSource','mediaProfile','seed'} or d['version']!=1 or d['repository']!=REPO or d['repositoryId']!='1473346830' or d['workflow']!=WORKFLOW or d['branch']!=BRANCH or set(d['allowed'])!=ALLOWED or len(d['allowed'])!=len(ALLOWED) or d['mediaProfile']!='circuits-only' or d['independentSource']!='https://api.jolpi.ca/ergast/f1/':raise ValueError('unsupported policy contract')
    entry_valid(d['seed'])
    if d['seed']['approvalType']!='manual':raise ValueError('bootstrap requires exact manual seed')
    return d

def policy_value(raw,pin,code):
    if parse_json(raw).get('version')==2:return generation.validate_policy(raw,pin,code,policy_v1)
    return policy_v1(raw,pin,code)

def run_context(code,env=None,*,rehearsal=False):
    e=os.environ if env is None else env
    recovery_requested=recovery.mode(e)
    owner_operation=(continuity.mode(e) is not None or recovery_requested) and e.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and e.get('F1_AUTO_ENABLED')=='false'
    if (not rehearsal and not owner_operation and e.get('F1_AUTO_ENABLED')!='true') or e.get('F1_AUTO_PROTECTION_CONFIRMED')!='true':raise ValueError('owner enable/protection confirmation missing')
    expected={'GITHUB_ACTIONS':'true','GITHUB_REPOSITORY':REPO,'GITHUB_REPOSITORY_ID':'1473346830','GITHUB_REF':BRANCH,'GITHUB_SHA':code,'GITHUB_WORKFLOW_SHA':code,'GITHUB_WORKFLOW_REF':REPO+'/'+WORKFLOW+'@'+BRANCH,'RUNNER_ENVIRONMENT':'github-hosted'}
    if any(e.get(k)!=v for k,v in expected.items()) or e.get('GITHUB_EVENT_NAME') not in ('workflow_dispatch','schedule') or not re.fullmatch(r'[0-9]+',e.get('GITHUB_RUN_ID','')) or not re.fullmatch(r'[0-9]+',e.get('GITHUB_RUN_ATTEMPT','')):raise ValueError('untrusted GitHub Actions context')

def gh_json(path):
    return parse_json(subprocess.check_output(['gh','api','--hostname','github.com',path],timeout=45,stderr=subprocess.DEVNULL))

def guard(store,*,rehearsal=False):
    pin=os.environ.get('F1_AUTO_POLICY_SHA256','');code=os.environ.get('F1_AUTO_TRUSTED_COMMIT','')
    pol=policy_value(ACTIVE_POLICY.read_bytes(),pin,code);run_context(code,rehearsal=rehearsal)
    if pol['version']!=2:raise ValueError('generation 2 policy required')
    generation.old_policy(store,pol)
    p.reachable(store.repo,generation.OLD_CODE,code)
    if store.git('rev-parse','HEAD').decode().strip()!=code or store.git('status','--porcelain','--untracked-files=no').strip():raise ValueError('untrusted checkout or modified tracked files')
    info=gh_json('repos/'+REPO+'/branches/main')
    if info['commit']['sha']!=code or info['protected'] is not True:raise ValueError('main not protected or pin outdated')
    # Effective active rules, not just a protected badge. Owner separately verifies no bypass
    # actors and Pages environment main-only; these administrative settings may not be visible to CI.
    for branch in REFS:
        rules=gh_json('repos/'+REPO+'/rules/branches/'+branch)
        kinds={x['type'] for x in rules}
        expected={'deletion','non_fast_forward'}|({'pull_request'} if branch=='main' else set())
        if not expected<=kinds:raise ValueError('required active rules missing for '+branch)
    return pol,pin,code

def attest(raw,code):
    """Verify signature, repository, signer workflow, source ref and both exact digests.
    No local/unsigned fallback, even if JSON and SHA match. gh absence is a hard blocker.
    """
    p.commit_id(code)
    with tempfile.TemporaryDirectory() as td:
        f=Path(td)/'subject.json';f.write_bytes(raw)
        subprocess.run(['gh','attestation','verify',str(f),'--repo',REPO,'--signer-workflow',REPO+'/'+WORKFLOW,'--signer-digest',code,'--source-digest',code,'--source-ref',BRANCH,'--deny-self-hosted-runners'],check=True,timeout=90,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def remote_head(store,branch):
    if branch not in REFS:raise ValueError('unexpected branch')
    ref='refs/heads/'+branch
    r=store.call('ls-remote','--exit-code','origin',ref)
    if r.returncode==2:return None
    if r.returncode:raise ValueError('remote ref unavailable')
    x=r.stdout.decode().split()
    if len(x)!=2 or x[1]!=ref:raise ValueError('unexpected remote ref')
    return p.commit_id(x[0])

def fetch_refs(store):
    for b in REFS:
        h=remote_head(store,b)
        if h is None:
            if b==STATE:continue
            raise ValueError('required branch missing: '+b)
        store.git('fetch','--no-tags','origin',f'+refs/heads/{b}:refs/remotes/origin/{b}')
        if store.git('rev-parse','refs/remotes/origin/'+b).decode().strip()!=h:raise ValueError('ref advanced during fetch')

def make_commit(store,branch,files,parent):
    if branch not in REFS or branch=='main':raise ValueError('unexpected write target')
    if any(inspect_bytes(n,b) for n,b in files.items()):raise ValueError('publication record audit blocked')
    if any('/' in n or not re.fullmatch(r'[A-Za-z0-9_.-]+',n) for n in files):raise ValueError('unsafe Git tree')
    tree=store.git('mktree',data=''.join('100644 blob '+store.git('hash-object','-w','--stdin',data=b).decode().strip()+'\t'+n+'\n' for n,b in sorted(files.items())).encode()).decode().strip()
    return p.commit_id(store.git('commit-tree',tree,*(['-p',parent] if parent else []),data=('F1 automation '+branch+'\n').encode()).decode().strip())

def push_commits(store,commits):
    # All children must extend exact current heads; ordinary fast-forward atomic push, no force.
    for branch,(parent,new) in commits.items():
        if branch not in REFS or branch=='main' or remote_head(store,branch)!=parent:raise ValueError('stale/unexpected publication ref')
        parents=store.git('rev-list','--parents','-n','1',new).decode().split()[1:]
        if parents!=([parent] if parent else []):raise ValueError('non fast-forward candidate')
    store.git('push','--atomic','origin',*(new+':refs/heads/'+b for b,(_,new) in commits.items()))
    for branch,(_,new) in commits.items():
        if remote_head(store,branch)!=new:raise ValueError('post-push ref mismatch')
        store.git('update-ref','refs/remotes/origin/'+branch,new)

def review_contract(proof,old,new,raw,meta):
    from incremental_review import delta
    if proof.get('status')!='PASS_SCOPE_ONLY' or proof.get('publicationAuthorized') is not False or proof.get('independentVerification')!='pending' or proof.get('candidateSha256')!=sha(raw) or proof.get('sourceRelease')!=parse_json(meta)['release']:raise ValueError('independent evidence incomplete or mismatched')
    plan=delta(old,new)
    if plan['reviewRequired'] or plan['compatibilityErrors'] or canon(plan)!=canon(proof.get('plan')):raise ValueError('independent review scope differs')
    expected=(['calendar '+str(y) for y in plan['calendarYears']]+[eid+' '+k for eid,k in plan['sessions']]+[f'{y}/{r}/{k}' for y,r,k in plan['standings']]+[sid+' fastest' for sid in plan['fastestLaps']]+['roster '+k+' '+i for k,i,_ in plan['roster']]+['entrant '+i for i in plan['entrants']])
    checks=proof.get('checks',[])
    if not expected or sorted(expected)!=sorted(x.get('target','') for x in checks) or any(x.get('status')!='PASS' or type(x.get('compared')) is not int or x['compared']<=0 for x in checks):raise ValueError('independent check coverage incomplete')
    evidence=proof.get('evidence',[])
    if not evidence or any(not x.get('url','').startswith('https://api.jolpi.ca/ergast/f1/') or not re.fullmatch(r'[0-9a-f]{64}',x.get('sha256','')) or x.get('fixture') for x in evidence):raise ValueError('independent source evidence absent')
    # Authenticity comes from attestation of trusted verifier, NOT from these self-reported hashes.
    return plan

def media_reuse(old_media,new_media,old_flags,new_flags,old_registry,new_registry,old_data,new_data):
    if new_flags!=old_flags or b'export const FLAGS={};' not in new_flags or b'data:image/' in new_flags:raise ValueError('media code or rights expansion requires manual approval')
    a=parse_json(old_media);b=parse_json(new_media)
    if a['photos'] or a['logos'] or b['photos'] or b['logos']:raise ValueError('policy permits circuits-only')
    if any(k not in a['circuits'] or item!=a['circuits'][k] for k,item in b['circuits'].items()):raise ValueError('new or modified image requires separate approval')
    if any(b['countryCodes'].get(k)!=v for k,v in a['countryCodes'].items()):raise ValueError('country mapping changed; review required')
    oldrows=p.rights_check(old_media,old_flags,old_registry,old_data)
    # Candidate registry is not yet approved. Compare exact image rights; no new grant.
    nr={(r['objectType'],r['objectId']):r for r in csv.DictReader(io.StringIO(new_registry.decode('utf-8-sig')))}
    for key,r in nr.items():
        if key[0]=='circuits':
            old=oldrows.get(key)
            if not old or any(r[k]!=old[k] for k in ('sha256','bytes','source','author','license','licenseUrl','attribution','periodStatus')):raise ValueError('image provenance or rights changed')
            # refresh must have actually verified new tag source, not merely copied old image.
            if r.get('candidateEligible')!='YES' or not r['evidence'].startswith('https://github.com/f1db/f1db/blob/'):raise ValueError('new-tag circuit proof missing')
        elif key[0]!='countryCodeMapping':raise ValueError('unsupported media object')
    # New mappings may be added, but all event layouts must be valid, with exact existing bytes.
    if set(b.get('eventLayouts',{}))!={e['externalEventId'] for e in new_data['events']}:raise ValueError('new layout is not confirmed')

def manual_files(root,e):
    p.reachable(root,e['releaseCommit'],'refs/remotes/origin/f1-releases')
    r=p.tree_files(root,e['releaseCommit'],p.INPUT_FILES);d=parse_json(r['release.json']);a=p.authorize(d,r['approval.json'],e['approvalSha256'])
    if d['releaseId']!=e['releaseId']:raise ValueError('manual baseline identity mismatch')
    code,df,mf=p.resolve_inputs(root,d)
    if sha(mf['manifest.json'])!=d['mediaManifestSha256']:raise ValueError('media manifest mismatch')
    files=p.materialize(code,df['official.json'],df['manifest.json'],mf['visual-media.json'],mf['rights-register.csv'],d)
    files['release-manifest.json']=canon({**d,'approvalRecord':a,'approvalSha256':e['approvalSha256'],'releaseCommit':e['releaseCommit']})
    return files,d

def automatic_files(root,commit,pol,pin,code,*,expected_baseline=None,expected_run=None,expected_state=None,proof_verifier=None):
    pp,ph,pc,ap=generation.authority(root,commit,pol,pin,code)
    if expected_run is not None and (ph,pc)!=(pin,code):raise ValueError('new release must use current generation')
    kw=dict(expected_baseline=expected_baseline,expected_run=expected_run,expected_state=expected_state,proof_verifier=proof_verifier)
    if ap.get('kind') in (continuity.MANUAL,continuity.ROLLBACK):return continuity.owner_files(root,commit,pp,ph,pc,ap,**kw)
    if ap.get('kind')=='F1_CODE_APPROVAL_V2':return generation.code_files(root,commit,pp,ph,pc,ap,**kw)
    return _sport_files(root,commit,pp,ph,pc,**kw)

def _sport_files(root,commit,pol,pin,code,*,expected_baseline=None,expected_run=None,expected_state=None,proof_verifier=None):
    p.reachable(root,commit,'refs/remotes/origin/f1-releases');r=p.tree_files(root,commit,AUTO_FILES);d=parse_json(r['release.json']);a=parse_json(r['auto-approval.json']);proof=parse_json(r['review.json'])
    p.descriptor_body(d)
    expected={'kind':'F1_AUTO_APPROVAL_V1','decision':'publish_sports_only','policySha256':pin,'trustedCommit':code,'releaseId':d['releaseId'],'reviewSha256':sha(r['review.json']),'codeCommit':d['codeCommit'],'dataCommit':d['dataCommit'],'sourceDataCommit':d['sourceDataCommit'],'mediaCommit':d['mediaCommit'],'officialSha256':d['officialSha256'],'mediaSha256':d['mediaSha256'],'rightsRegistrySha256':d['rightsRegistrySha256']}
    if set(a)!=set(expected)|{'baseline','runId','runAttempt','at','stateCommit'} or any(a.get(k)!=v for k,v in expected.items()) or canon(a)!=r['auto-approval.json'] or d['codeCommit']!=code or (d['publicationAuthorized'],d['verificationStatus'],d['rightsStatus'])!=(True,'passed','verified'):raise ValueError('automatic decision binding mismatch')
    entry_valid(a['baseline']);p.commit_id(a['stateCommit']);p.validate_time(a['at'])
    if not all(re.fullmatch(r'[0-9]+',str(a[k])) for k in ('runId','runAttempt')):raise ValueError('run identity invalid')
    if expected_baseline is not None and a['baseline']!=expected_baseline:raise ValueError('candidate baseline is not current published')
    if expected_run is not None and (a['runId'],a['runAttempt'])!=expected_run:raise ValueError('automatic decision belongs to another run')
    if expected_state is not None and a['stateCommit']!=expected_state:raise ValueError('automatic decision belongs to another state')
    proof_verifier=proof_verifier or attest
    proof_verifier(r['auto-approval.json'],code)  # mandatory actual cryptographic verification in CLI
    # Attestation binds exact input commits and evidence. Verify source projection and file hashes again.
    c,df,mf=p.resolve_inputs(root,d)
    if sha(mf['manifest.json'])!=d['mediaManifestSha256'] or parse_json(df['manifest.json']).get('independentReviewSha256')!=a['reviewSha256']:raise ValueError('media or review binding mismatch')
    original=p.tree_files(root,d['sourceDataCommit'],{'official.json','manifest.json'})
    # Resolve baseline descriptor without trusting HEAD. Previous auto decision also needs provenance.
    be=a['baseline'];generation.verify_ancestor(root,be['releaseCommit'],commit)
    if pol.get('version')==2:
        _,bd=resolve_entry(root,be,pol,pin,code)
    else:
        p.reachable(root,be['releaseCommit'],'refs/remotes/origin/f1-releases');rr=p.tree_files(root,be['releaseCommit'],p.INPUT_FILES if be['approvalType']=='manual' else AUTO_FILES);bd=parse_json(rr['release.json']);p.descriptor_body(bd)
        if bd['releaseId']!=be['releaseId']:raise ValueError('baseline release mismatch')
        if be['approvalType']=='manual':
            if be!=generation.seed(pol):raise ValueError('manual baseline not owner-pinned seed')
            p.authorize(bd,rr['approval.json'],be['approvalSha256'])
        else:
            if sha(rr['auto-approval.json'])!=be['approvalSha256']:raise ValueError('prior authority differs')
            ba=parse_json(rr['auto-approval.json'])
            if ba.get('releaseId')!=bd['releaseId'] or ba.get('policySha256')!=pin or ba.get('trustedCommit')!=code:raise ValueError('prior authority policy mismatch')
            proof_verifier(rr['auto-approval.json'],code)
    old=p.tree_files(root,bd['sourceDataCommit'],{'official.json','manifest.json'})
    if proof.get('approvedCommit')!=bd['dataCommit'] or proof.get('approvedSourceCommit')!=bd['sourceDataCommit']:raise ValueError('review baseline mismatch')
    review_contract(proof,verify_draft(old['official.json'],parse_json(old['manifest.json'])),verify_draft(original['official.json'],parse_json(original['manifest.json'])),original['official.json'],original['manifest.json'])
    _,old_df,old_mf=p.resolve_inputs(root,bd)
    media_reuse(old_mf['visual-media.json'],mf['visual-media.json'],p.git(root,'show',bd['codeCommit']+':web/preview/media.mjs'),c['media.mjs'],old_mf['rights-register.csv'],mf['rights-register.csv'],parse_json(old_df['official.json']),parse_json(df['official.json']))
    files=p.materialize(c,df['official.json'],df['manifest.json'],mf['visual-media.json'],mf['rights-register.csv'],d)
    files['release-manifest.json']=canon({**d,'approvalRecord':a,'approvalSha256':sha(r['auto-approval.json']),'releaseCommit':commit})
    if inspect_bytes('release-manifest.json',files['release-manifest.json']):raise ValueError('site manifest audit blocked')
    return files,d

def resolve_entry(root,e,pol,pin,code):
    entry_valid(e)
    if e['approvalType']=='manual' and continuity.is_seed(pol,e):return manual_files(root,generation.seed(pol))
    if e['approvalType']=='manual':
        if pol.get('version')!=2:raise ValueError('manual state differs from pinned seed')
        r=p.tree_files(root,e['releaseCommit'],AUTO_FILES)
        if parse_json(r['auto-approval.json']).get('kind')!=continuity.MANUAL:raise ValueError('manual pointer not attested admission')
    if e['approvalType']=='automatic' and pol.get('version')==2:
        r=p.tree_files(root,e['releaseCommit'],AUTO_FILES)
        if parse_json(r['auto-approval.json']).get('kind') in (continuity.MANUAL,continuity.ROLLBACK):raise ValueError('automatic entry has wrong decision kind')
    f,d=automatic_files(root,e['releaseCommit'],pol,pin,code)
    if d['releaseId']!=e['releaseId'] or parse_json(f['release-manifest.json'])['approvalSha256']!=e['approvalSha256']:raise ValueError('state pointer differs from authorized release')
    return f,d

def state_value(s,pin,code):
    if set(s)!=STATE_FIELDS or s['version']!=1 or s['policySha256']!=pin or s['trustedCommit']!=code:raise ValueError('state policy mismatch')
    if s['parent'] is not None:p.commit_id(s['parent'])
    entry_valid(s['current'])
    if s['previous'] is not None:entry_valid(s['previous'])
    if s['lastAttempt'] is not None:
        if set(s['lastAttempt'])!={'at','runId','status'}:raise ValueError('attempt contract')
        p.validate_time(s['lastAttempt']['at'])
    if s['lastSuccessfulCheck'] is not None:p.validate_time(s['lastSuccessfulCheck'])
    p.validate_time(s['at'])
    if s['event'] not in ('bootstrap','attempt','checked','published','failed','restored','migrated','reverted','recovering','recovered'):raise ValueError('unknown state event')
    return s

def load_state(store,pol,pin,code):
    h=remote_head(store,STATE)
    if h is None:
        if pol.get('version')==2:raise ValueError('generation 2 requires existing state')
        # Owner's policy fixes the initial known good release. Verify actual served bytes before using it.
        files,_=resolve_entry(store.repo,pol['seed'],pol,pin,code);check(files)
        return None,dict(version=1,policySha256=pin,trustedCommit=code,parent=None,lastAttempt=None,lastSuccessfulCheck=None,current=pol['seed'],previous=None,event='bootstrap',runId=pol['seed']['runId'],at=stamp())
    if pol.get('version')==2:generation.verify_lineage(store,h,pol,pin,code)
    raw=p.tree_files(store.repo,h,{'state.json'})['state.json'];attest(raw,code);s=state_value(parse_json(raw),pin,code)
    parents=store.git('rev-list','--parents','-n','1',h).decode().split()[1:]
    if parents!=([s['parent']] if s['parent'] else []):raise ValueError('state replay or wrong parent')
    return h,s

def transition(s,parent,kind,run,at,*,status=None,entry=None,successful=False):
    # Pure transition: deploy/HTTP callers provide an entry ONLY after successful exact smoke.
    n=dict(s,parent=parent,event=kind,runId=run,at=at)
    if kind=='attempt':n['lastAttempt']={'at':at,'runId':run,'status':'STARTED'}
    elif kind=='checked':
        if not s['lastAttempt'] or s['lastAttempt']['runId']!=run:raise ValueError('attempt not current')
        n['lastAttempt']=dict(s['lastAttempt'],status=status)
        if successful:n['lastSuccessfulCheck']=at
    elif kind in ('published','reverted'):
        entry_valid(entry)
        if entry['runId']!=run or not s['lastAttempt'] or s['lastAttempt']['runId']!=run:raise ValueError('publish does not match attempt')
        if entry['releaseId']!=s['current']['releaseId']:n['previous']=s['current'];n['current']=entry
        if kind=='reverted' and (not continuity.same_entry(s['previous'],entry) or s['lastAttempt']['status']!='ROLLBACK_CANDIDATE'):raise ValueError('unapproved rollback target')
        n['lastAttempt']=dict(s['lastAttempt'],status='OWNER_ROLLBACK_HTTP_PASS' if kind=='reverted' else 'POST_DEPLOY_HTTP_PASS')
    elif kind in ('failed','restored'):
        if not s['lastAttempt'] or s['lastAttempt']['runId']!=run:raise ValueError('attempt not current')
        n['lastAttempt']=dict(s['lastAttempt'],status=status or kind.upper())
    elif kind=='recovering':return recovery.start(s,parent,run,at)
    elif kind=='recovered':return recovery.finish(s,parent,run,at)
    else:raise ValueError('bad transition')
    return n

def baseline(store,pol,pin,code,state):
    files,d=resolve_entry(store.repo,state['current'],pol,pin,code)
    check(files) # manual deploy or partial deploy not recorded => stop, never adopt candidate HEAD
    origin=p.tree_files(store.repo,d['sourceDataCommit'],{'official.json','manifest.json'})
    _,df,mf=p.resolve_inputs(store.repo,d)
    old=verify_draft(origin['official.json'],parse_json(origin['manifest.json']))
    return d['dataCommit'],d['sourceDataCommit'],old,dict(releaseCommit=state['current']['releaseCommit'],releaseId=d['releaseId'],official=df['official.json'],media=mf['visual-media.json'],registry=mf['rights-register.csv'],flags=files['media.mjs'],manifest=mf['manifest.json'])

def outvar(**kw):
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as f:
            for k,v in kw.items():
                v=str(v)
                if '\n' in v or '\r' in v:raise ValueError('unsafe output')
                f.write(k+'='+v+'\n')

def write_state(path,s):path.write_bytes(canon(s))

def commit_state(store,path,pol,pin,code):
    raw=path.read_bytes();s=state_value(parse_json(raw),pin,code);attest(raw,code)
    if s['runId']!=os.environ['GITHUB_RUN_ID']:raise ValueError('state not this run')
    h=remote_head(store,STATE)
    if h!=s['parent']:raise ValueError('state advanced')
    if pol.get('version')==2:
        if s['event']=='migrated':raise ValueError('use explicit migration workflow')
        _,prior=load_state(store,pol,pin,code)
        generation.validate_append(prior,h,s)
        if recovery.mode() and s['event'] not in ('recovering','recovered'):raise ValueError('recovery cannot append ordinary state')
        if s['event'] in ('recovering','recovered'):recovery.validate_commit(store,prior,h,s,pol,pin,code)
        if s['event'] in ('published','reverted'):
            files,_=resolve_entry(store.repo,s['current'],pol,pin,code);check(files)
    new=make_commit(store,STATE,{'state.json':raw},h);push_commits(store,{STATE:(h,new)});return new

def prepare_candidate(store,out,pol,pin,code,h,s):
    from auto_update import run
    from persist_draft import check_release
    prev=baseline(store,pol,pin,code,s)
    report=run(store,out/'inspect',persist=True,baseline_override=prev,require_media=True)
    if report['status']=='NO_CHANGE':return report,None
    if report.get('reviewStatus')!='PASS_SCOPE_ONLY' or report.get('mediaStatus')!='MEDIA_CANDIDATE_ONLY':return report,None
    source,raw,meta=store.load();metadata=canon(meta)
    # persist_draft uses compact sorted JSON (same canonical representation).
    original=p.tree_files(store.repo,source,{'official.json','manifest.json'});metadata=original['manifest.json']
    if source!=report['draftAfter'] or sha(raw)!=report['candidateSha256'] or original['official.json']!=raw:raise ValueError('draft changed after independent review')
    proof_raw=(out/'inspect/independent-review.json').read_bytes();proof=parse_json(proof_raw);d=verify_draft(raw,meta)
    if proof.get('approvedCommit')!=prev[0] or proof.get('approvedSourceCommit')!=prev[1]:raise ValueError('wrong independent baseline')
    review_contract(proof,prev[2],d,raw,metadata)
    media=(out/'inspect/media-candidate/visual-media.json').read_bytes();reg=(out/'inspect/media-candidate/rights-register-candidate.csv').read_bytes();flags=store.git('show',code+':web/preview/media.mjs')
    media_reuse(prev[3]['media'],media,prev[3]['flags'],flags,prev[3]['registry'],reg,parse_json(prev[3]['official']),d)
    result=project_verified(raw,metadata,media,reg,flags,source,sha(proof_raw),proof_raw)
    # Approved refs still not written. Construct local Git commits to get exact descriptor.
    commits={};datafiles={k.removeprefix('data/'):v for k,v in result.items() if k.startswith('data/')};mediafiles={k.removeprefix('media/'):v for k,v in result.items() if k.startswith('media/')}
    for branch,files in [('f1-approved-data',datafiles),('f1-media',mediafiles)]:
        parent=remote_head(store,branch);new=make_commit(store,branch,files,parent);commits[branch]=[parent,new];store.git('update-ref','refs/remotes/origin/'+branch,new)
    store.git('update-ref','refs/remotes/origin/f1-data',source)
    cand=p.describe(store.repo,code_commit=code,data_commit=commits['f1-approved-data'][1],source_data_commit=source,media_commit=commits['f1-media'][1],formed_at=stamp())
    body=p.descriptor_body(cand);body.update(verificationStatus='passed',publicationAuthorized=True);desc=dict(body,releaseId=sha(canon(body)))
    approval=dict(kind='F1_AUTO_APPROVAL_V1',decision='publish_sports_only',policySha256=pin,trustedCommit=code,releaseId=desc['releaseId'],reviewSha256=sha(proof_raw),baseline=s['current'],runId=os.environ['GITHUB_RUN_ID'],runAttempt=os.environ['GITHUB_RUN_ATTEMPT'],at=stamp(),stateCommit=h,**{k:desc[k] for k in ('codeCommit','dataCommit','sourceDataCommit','mediaCommit','officialSha256','mediaSha256','rightsRegistrySha256')})
    (out/'release.json').write_bytes(canon(desc));(out/'auto-approval.json').write_bytes(canon(approval));(out/'review.json').write_bytes(proof_raw);(out/'plan.json').write_bytes(canon(commits))
    return report,desc

def publish_candidate(store,out,pol,pin,code):
    raw=(out/'auto-approval.json').read_bytes();a=parse_json(raw);attest(raw,code)
    h,s=load_state(store,pol,pin,code)
    if s['parent']!=a['stateCommit'] or s['current']!=a['baseline'] or s['lastAttempt']['runId']!=os.environ['GITHUB_RUN_ID'] or a['runId']!=os.environ['GITHUB_RUN_ID']:raise ValueError('state or run changed after candidate')
    commits=parse_json((out/'plan.json').read_bytes());parent=remote_head(store,'f1-releases');files={n:(out/n).read_bytes() for n in AUTO_FILES};c=make_commit(store,'f1-releases',files,parent)
    for branch,(_,new) in commits.items():store.git('update-ref','refs/remotes/origin/'+branch,new)
    store.git('update-ref','refs/remotes/origin/f1-releases',c)
    automatic_files(store.repo,c,pol,pin,code,expected_baseline=s['current'],expected_run=(os.environ['GITHUB_RUN_ID'],os.environ['GITHUB_RUN_ATTEMPT']),expected_state=s['parent'])
    commits['f1-releases']=[parent,c];push_commits(store,commits);return c

def stage_site(path,files):
    if path.exists():raise FileExistsError('fresh site required')
    path.mkdir(parents=True,exist_ok=False)
    write_assets(path,files,p.SITE)
    if load_files(path,p.SITE)!=files:raise ValueError('site bytes differ')

def smoke_result(files):
    # Distinguish confirmed payload mismatch from connectivity failure.
    try:check(files);return 'PASS'
    except ValueError:
        # A second independently attempted exact check is required before rollback.
        try:check(files,attempts=2);return 'PASS'
        except ValueError:return 'MISMATCH'
        except OSError:return 'UNAVAILABLE'
    except OSError:return 'UNAVAILABLE'

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('stage',choices=['guard','recover-create','recover-build','recover-confirm','migrate-create','migrate-commit','rehearsal-create','rehearsal-verify','begin','prepare','commit-state','publish','build','smoke','rollback-build','rollback-smoke']);ap.add_argument('--output',default='private/automation');ap.add_argument('--release-commit');ap.add_argument('--deploy-result',choices=['success','failure','cancelled','skipped']);ap.add_argument('--deploy-at');a=ap.parse_args()
    try:
        store=Store();rehearsal=a.stage.startswith('rehearsal-');pol,pin,code=guard(store,rehearsal=rehearsal or a.stage.startswith('migrate-'));fetch_refs(store);out=private_path(a.output);out.mkdir(parents=True,exist_ok=True);run=os.environ['GITHUB_RUN_ID'];now=stamp()
        if rehearsal:
            raw=canon(dict(kind='F1_SYNTHETIC_REHEARSAL_NOT_AUTHORITY',policySha256=pin,codeCommit=code,runId=run,runAttempt=os.environ['GITHUB_RUN_ATTEMPT']))
            if a.stage=='rehearsal-create':(out/'rehearsal.json').write_bytes(raw)
            else:
                if (out/'rehearsal.json').read_bytes()!=raw:raise ValueError('rehearsal bytes changed')
                attest(raw,code);print('ATTESTATION_REHEARSAL_PASS; no release authorization')
            return 0
        if a.stage=='guard':print('TRUSTED_POLICY_CONTEXT_PASS');return 0
        if a.stage=='migrate-create':generation.migration_create(store,out,pol,pin,code);return 0
        if a.stage=='migrate-commit':generation.migration_commit(store,out,pol,pin,code);return 0
        if a.stage=='commit-state':commit_state(store,out/'state.json',pol,pin,code);return 0
        h,s=load_state(store,pol,pin,code)
        if recovery.mode() and a.stage not in ('recover-create','recover-build','recover-confirm'):raise ValueError('wrong stage for recovery')
        if a.stage=='recover-create':recovery.create(store,out,pol,pin,code,h,s);return 0
        if a.stage=='recover-build':recovery.build(store,out,pol,pin,code,h,s);return 0
        if a.stage=='recover-confirm':recovery.confirm(store,out,pol,pin,code,h,s);return 0
        if a.stage=='begin':
            if pol.get('version')==2:
                recovery.require_quiescent(s)
                live,_=resolve_entry(store.repo,s['current'],pol,pin,code);check(live)
            if continuity.mode():continuity.preflight(store,pol,pin,code,h,s)
            write_state(out/'state.json',transition(s,h,'attempt',run,now));return 0
        if a.stage=='prepare':
            try:
                if continuity.mode():r,d=continuity.prepare(store,out,pol,pin,code,h,s)
                elif os.environ.get('F1_R054A_PUBLISH_CODE')=='true':r,d=generation.prepare_code(store,out,pol,pin,code,h,s)
                else:r,d=prepare_candidate(store,out,pol,pin,code,h,s)
                status=r['status'];success=status=='NO_CHANGE' or r.get('reviewStatus')=='PASS_SCOPE_ONLY'
                if status=='NO_CHANGE':status='F1DB_NO_CHANGE_OPERATIONAL_DISABLED'
                if d is None and status in recovery.PENDING:status='CANDIDATE_BLOCKED_NO_RELEASE'

            except Exception as exc:
                print('AUTOMATIC_CANDIDATE_BLOCKED:',type(exc).__name__);status='BLOCKED';success=False;d=None
            write_state(out/'state.json',transition(s,h,'checked',run,stamp(),status=status,successful=success));outvar(candidate='true' if d else 'false',status=status);return 0
        if a.stage=='publish':outvar(release_commit=publish_candidate(store,out,pol,pin,code));return 0
        if a.stage=='build':
            if s['lastAttempt']['runId']!=run:raise ValueError('stale automatic attempt')
            files,d=automatic_files(store.repo,a.release_commit,pol,pin,code,expected_baseline=s['current'],expected_run=(os.environ['GITHUB_RUN_ID'],os.environ['GITHUB_RUN_ATTEMPT']),expected_state=s['parent']);stage_site(out/'site-a',files);stage_site(out/'site-b',files);return 0
        if a.stage=='rollback-build':
            if s['lastAttempt']['runId']!=run or s['event']!='failed' or s['lastAttempt']['status'] not in ('MISMATCH_MISMATCH','DEPLOY_FAILED_MISMATCH'):raise ValueError('stale/unconfirmed rollback attempt')
            f,_=resolve_entry(store.repo,s['current'],pol,pin,code);stage_site(out/'rollback-site',f);return 0
        if a.stage=='rollback-smoke':
            f,_=resolve_entry(store.repo,s['current'],pol,pin,code);check(f)
            write_state(out/'state.json',transition(s,h,'restored',run,stamp(),status='ROLLBACK_HTTP_PASS'));return 0
        if a.stage=='smoke':
            files,d=automatic_files(store.repo,a.release_commit,pol,pin,code,expected_baseline=s['current'],expected_run=(os.environ['GITHUB_RUN_ID'],os.environ['GITHUB_RUN_ATTEMPT']),expected_state=s['parent'])
            if a.deploy_result=='success':result=smoke_result(files)
            else:result='DEPLOY_FAILED' if a.deploy_result=='failure' else 'DEPLOY_NOT_CONFIRMED'
            if result=='PASS':
                entry=continuity.published_entry(store.repo,a.release_commit,files,d,pol,pin,code,s,run,a.deploy_at,stamp())
                event='reverted' if s['lastAttempt']['status']=='ROLLBACK_CANDIDATE' else 'published'
                write_state(out/'state.json',transition(s,h,event,run,stamp(),entry=entry));outvar(rollback='false',result='PASS');return 0
            old,_=resolve_entry(store.repo,s['current'],pol,pin,code);prior=smoke_result(old)
            rollback=result=='MISMATCH' and prior=='MISMATCH' or result=='DEPLOY_FAILED' and prior=='MISMATCH'
            write_state(out/'state.json',transition(s,h,'failed',run,stamp(),status=result+'_'+prior));outvar(rollback=str(rollback).lower(),result=result);return 0
        raise ValueError('unsupported stage')
    except Exception as exc:print('AUTOMATIC_RELEASE_BLOCKED:',type(exc).__name__);return 1
if __name__=='__main__':raise SystemExit(main())
