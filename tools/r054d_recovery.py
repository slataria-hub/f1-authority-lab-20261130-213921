"""Owner-pinned recovery of exact current confirmed release after interrupted deployment.
No arbitrary target, no change to sporting check time, no new sporting publication.
Called only by guarded generation-2 workflow. Real signature verification remains mandatory.
"""
import os,re
from datetime import datetime
import r054a_generation as g
import r054c_continuity as c
RECOVERY_POLICY='owner_pinned_exact_current_attested'
PENDING={'DRAFT_CANDIDATE_ONLY','CODE_CANDIDATE','MANUAL_CANDIDATE','ROLLBACK_CANDIDATE'}
SAFE_FAILED={'MISMATCH_PASS','DEPLOY_FAILED_PASS','UNAVAILABLE_PASS','DEPLOY_NOT_CONFIRMED_PASS'}

def a():return g.core()

def mode(env=None):
    env=os.environ if env is None else env
    if env.get('F1_R054D_RECOVER')!='true':return False
    if c.mode(env) or env.get('F1_R054A_PUBLISH_CODE')=='true' or env.get('F1_R054A_MIGRATE')=='true':raise ValueError('recovery cannot combine with another operation')
    return True

def unresolved(state):
    event=state.get('event');status=(state.get('lastAttempt') or {}).get('status')
    return event in ('attempt','recovering') or event=='checked' and status in PENDING or event=='failed' and status not in SAFE_FAILED

def require_quiescent(state):
    if unresolved(state):raise ValueError('INTERRUPTED_PUBLICATION_REQUIRES_OWNER_RECOVERY')

def run_identity(run):
    if not isinstance(run,str) or not re.fullmatch(r'[0-9]+',run):raise ValueError('invalid recovery run identity')

def start(s,parent,run,at):
    g.hexid(parent,40);run_identity(run);a().p.validate_time(at)
    if not unresolved(s) or s['runId']==run or datetime.fromisoformat(at)<datetime.fromisoformat(s['at']):raise ValueError('no unresolved attempt or recovery replay')
    return dict(s,parent=parent,event='recovering',runId=run,at=at,lastAttempt={'at':at,'runId':run,'status':'RECOVERY_STARTED'})

def finish(s,parent,run,at):
    g.hexid(parent,40);run_identity(run);a().p.validate_time(at)
    if s['event']!='recovering' or s['runId']!=run or s['lastAttempt']!={'at':s['at'],'runId':run,'status':'RECOVERY_STARTED'} or datetime.fromisoformat(at)<datetime.fromisoformat(s['at']):raise ValueError('not current recovery attempt')
    return dict(s,parent=parent,event='recovered',runId=run,at=at,lastAttempt=dict(s['lastAttempt'],status='RECOVERY_HTTP_PASS'))

def intent(head,raw,state,pin,code):
    g.hexid(head,40);g.hexid(pin,64);g.hexid(code,40)
    if not unresolved(state) or a().parse_json(raw)!=state or state['trustedCommit']!=code or state['policySha256']!=pin:raise ValueError('recovery state mismatch')
    return {'kind':'F1_R054D_OWNER_RECOVERY_V2','stateCommit':head,'stateSha256':g.sha(raw),'trustedCommit':code,'policySha256':pin,'interruptedEvent':state['event'],'interruptedAttempt':state['lastAttempt'],'restoreExactly':state['current'],'preservePrevious':state['previous'],'preserveLastSuccessfulCheck':state['lastSuccessfulCheck']}

def require_owner(doc,pol,env=None):
    env=os.environ if env is None else env
    if pol.get('version')!=2 or pol.get('interruptedRecovery')!=RECOVERY_POLICY or not mode(env) or env.get('F1_AUTO_ENABLED')!='false' or env.get('GITHUB_EVENT_NAME')!='workflow_dispatch' or env.get('GITHUB_RUN_ATTEMPT')!='1' or env.get('F1_R054D_RECOVERY_INTENT_SHA256')!=g.sha(a().canon(doc)):raise ValueError('owner recovery approval missing or differs')

def verified_prior(store,h,s,pol,pin,code):
    raw,prior=c.read_state(store,h,pin,code)
    if prior!=s:raise ValueError('recovery state changed')
    require_owner(intent(h,raw,prior,pin,code),pol)
    files,d=a().resolve_entry(store.repo,s['current'],pol,pin,code)
    return files,d

def verified_recovering(store,h,s,pol,pin,code,run):
    if s['event']!='recovering' or s['runId']!=run:raise ValueError('stale recovery attempt')
    raw,prior=c.read_state(store,s['parent'],pin,code)
    if s!=start(prior,s['parent'],run,s['at']) or g.parent(store,h)!=s['parent']:raise ValueError('recovery ancestry differs')
    require_owner(intent(s['parent'],raw,prior,pin,code),pol)
    return a().resolve_entry(store.repo,s['current'],pol,pin,code)

def create(store,out,pol,pin,code,h,s):
    verified_prior(store,h,s,pol,pin,code);a().write_state(out/'state.json',start(s,h,os.environ['GITHUB_RUN_ID'],a().stamp()))

def build(store,out,pol,pin,code,h,s):
    files,_=verified_recovering(store,h,s,pol,pin,code,os.environ['GITHUB_RUN_ID']);a().stage_site(out/'recovery-site-a',files);a().stage_site(out/'recovery-site-b',files)

def confirm(store,out,pol,pin,code,h,s):
    run=os.environ['GITHUB_RUN_ID'];files,_=verified_recovering(store,h,s,pol,pin,code,run);a().check(files);a().write_state(out/'state.json',finish(s,h,run,a().stamp()))

def validate_commit(store,prior,h,new,pol,pin,code):
    if new['event']=='recovering':
        verified_prior(store,h,prior,pol,pin,code)
        if new!=start(prior,h,new['runId'],new['at']):raise ValueError('recovery start differs')
    elif new['event']=='recovered':
        files,_=verified_recovering(store,h,prior,pol,pin,code,new['runId'])
        if new!=finish(prior,h,new['runId'],new['at']):raise ValueError('recovery outcome differs')
        a().check(files) # exact current bytes, re-checked immediately before state append
    else:raise ValueError('invalid recovery event')
