"""Generation 2 manual admission and deliberate rollback using the original attested pipeline.
No external source data, no unsigned authority, no self-issued owner pin.
"""
import os,re
from datetime import datetime
import r054a_generation as g

def a():return g.core()
MANUAL='F1_MANUAL_ADMISSION_V2'
ROLLBACK='F1_OWNER_ROLLBACK_V2'
IDENTITY=('releaseCommit','releaseId','approvalType','approvalSha256')

def same_entry(x,y):return bool(x and y) and all(x.get(k)==y.get(k) for k in IDENTITY)
def is_seed(pol,e):return e==g.seed(pol) if pol.get('version')!=2 else same_entry(e,g.seed(pol))
def canon(x):return a().canon(x)
def sha(b):return g.sha(b)

def read_state(store,h,pin,code):
    m=a();m.p.reachable(store.repo,h,'refs/remotes/origin/'+m.STATE)
    raw=m.p.tree_files(store.repo,h,{'state.json'})['state.json'];m.attest(raw,code);s=m.state_value(m.parse_json(raw),pin,code)
    if g.parent(store,h)!=s['parent']:raise ValueError('state parent mismatch')
    return raw,s

def prior_for_attempt(store,h,s,pin,code):
    m=a()
    if s['event']!='attempt' or not s['lastAttempt'] or s['lastAttempt']['status']!='STARTED' or s['lastAttempt']['runId']!=s['runId']:raise ValueError('not an attested attempt')
    raw,prior=read_state(store,s['parent'],pin,code)
    if s!=m.transition(prior,s['parent'],'attempt',s['runId'],s['at']) or g.parent(store,h)!=s['parent']:raise ValueError('attempt differs from prior state')
    if prior['event']=='attempt':raise ValueError('unresolved previous attempt')
    return raw,prior

def delta_receipt(root,old,new):
    """Manual scope: new results and individually reviewed descriptive changes only.
    Existing review_contract stays unchanged for automatic releases. C/D remain blocked.
    """
    m=a();from incremental_review import delta,sporting
    from cloud02_verifier import classify
    def data(desc):
        r=m.p.tree_files(root,desc['sourceDataCommit'],{'official.json','manifest.json'});return m.verify_draft(r['official.json'],m.parse_json(r['manifest.json']))
    left,right=data(old),data(new);plan=delta(left,right);classes=classify(left,right,plan,sporting)
    if plan['compatibilityErrors'] or any(x['category'] not in ('A','B') for x in classes):raise ValueError('manual scope includes C/D changes')
    bs=[x for x in classes if x['category']=='B']
    if set(plan['reviewRequired'])!={'historical final session '+x['target'] for x in bs}:raise ValueError('unreviewed policy changes')
    if not classes:raise ValueError('manual sporting release requires actual changes; use code-only mode')
    # full canonical correction, dependency delta and exact source commits bound by owner intent
    return {'oldSourceCommit':old['sourceDataCommit'],'newSourceCommit':new['sourceDataCommit'],'planSha256':sha(canon(plan)),'classificationsSha256':sha(canon(classes)),'descriptiveCorrections':bs}

def legacy(root,commit,approval_pin,code):
    m=a();m.p.reachable(root,commit,'refs/remotes/origin/f1-releases');files=m.p.tree_files(root,commit,m.p.INPUT_FILES);d=m.parse_json(files['release.json']);m.p.authorize(d,files['approval.json'],approval_pin)
    if d['codeCommit']!=code:raise ValueError('manual candidate must use active code')
    c,df,mf=m.p.resolve_inputs(root,d)
    if sha(mf['manifest.json'])!=d['mediaManifestSha256']:raise ValueError('manual media manifest mismatch')
    m.p.materialize(c,df['official.json'],df['manifest.json'],mf['visual-media.json'],mf['rights-register.csv'],d)
    receipt_sha=m.parse_json(df['manifest.json'])['independentReviewSha256'];m.require_id(receipt_sha)
    return d,receipt_sha

def make_intent(kind,prior_head,prior_raw,prior,pin,code,details):
    g.hexid(prior_head,40);g.hexid(pin,64);g.hexid(code,40)
    if kind not in (MANUAL,ROLLBACK):raise ValueError('unknown owner operation')
    return {'kind':kind,'priorStateCommit':prior_head,'priorStateSha256':sha(prior_raw),'baseline':prior['current'],'policySha256':pin,'trustedCommit':code,'details':details}

def require_owner(doc,env=None):
    env=os.environ if env is None else env
    if env.get('GITHUB_EVENT_NAME')!='workflow_dispatch' or env.get('F1_AUTO_ENABLED')!='false' or env.get('F1_R054C_OWNER_INTENT_SHA256')!=sha(canon(doc)):raise ValueError('owner intent pin absent or differs')

def manual_details(root,old,commit,approval_pin,code):
    m=a();g.hexid(approval_pin,64);d,receipt=legacy(root,commit,approval_pin,code);corr=delta_receipt(root,old,d)
    return d,{'manualCommit':commit,'manualApprovalSha256':approval_pin,'releaseId':d['releaseId'],'sourceDataCommit':d['sourceDataCommit'],'independentReviewSha256':receipt,'delta':corr}

def rollback_details(root,prior,pol,pin,code):
    if not prior.get('previous') or same_entry(prior['current'],prior['previous']):raise ValueError('no distinct previous release')
    _,d=a().resolve_entry(root,prior['previous'],pol,pin,code)
    return d,{'target':prior['previous']}

def preflight(store,pol,pin,code,h,s):
    m=a();kind=mode()
    if not kind or pol.get('version')!=2 or pol.get('manualAdmission')!='owner_pinned_A_B_only' or pol.get('ownerRollback')!='exact_previous_attested':raise ValueError('owner mode not permitted')
    raw,prior=read_state(store,h,pin,code)
    if prior!=s or prior['event']=='attempt':raise ValueError('non-quiescent or changed state')
    files,old=m.resolve_entry(store.repo,s['current'],pol,pin,code);m.check(files)
    if kind==MANUAL:_,details=manual_details(store.repo,old,os.environ.get('F1_R054C_MANUAL_COMMIT',''),os.environ.get('F1_APPROVAL_SHA256',''),code)
    else:_,details=rollback_details(store.repo,s,pol,pin,code)
    require_owner(make_intent(kind,h,raw,s,pin,code,details))

def prepare(store,out,pol,pin,code,h,s):
    m=a();kind=mode()
    if pol.get('version')!=2 or pol.get('manualAdmission')!='owner_pinned_A_B_only' or pol.get('ownerRollback')!='exact_previous_attested':raise ValueError('owner operation not permitted')
    if not kind:raise ValueError('owner mode missing')
    raw,prior=prior_for_attempt(store,h,s,pin,code);oldfiles,old=m.resolve_entry(store.repo,prior['current'],pol,pin,code);m.check(oldfiles)
    if kind==MANUAL:
        d,details=manual_details(store.repo,old,os.environ.get('F1_R054C_MANUAL_COMMIT',''),os.environ.get('F1_APPROVAL_SHA256',''),code)
    else:d,details=rollback_details(store.repo,prior,pol,pin,code)
    doc=make_intent(kind,s['parent'],raw,prior,pin,code,details);require_owner(doc)
    proof=canon({'intent':doc,'ownerIntentSha256':sha(canon(doc))})
    ap={'kind':kind,'decision':'publish_manual_reviewed' if kind==MANUAL else 'restore_previous','policySha256':pin,'trustedCommit':code,'releaseId':d['releaseId'],'reviewSha256':sha(proof),'baseline':s['current'],'runId':os.environ['GITHUB_RUN_ID'],'runAttempt':os.environ['GITHUB_RUN_ATTEMPT'],'at':m.stamp(),'stateCommit':h,**{k:d[k] for k in g.CODE_FIELDS}}
    for n,b in [('release.json',canon(d)),('auto-approval.json',canon(ap)),('review.json',proof),('plan.json',canon({}))]:(out/n).write_bytes(b)
    return {'status':'MANUAL_CANDIDATE' if kind==MANUAL else 'ROLLBACK_CANDIDATE'},d

def mode(env=None):
    env=os.environ if env is None else env
    manual=bool(env.get('F1_R054C_MANUAL_COMMIT'));rb=env.get('F1_R054C_ROLLBACK')=='true';co=env.get('F1_R054A_PUBLISH_CODE')=='true'
    if sum((manual,rb,co))>1:raise ValueError('exclusive dispatch modes')
    return MANUAL if manual else ROLLBACK if rb else None

def owner_files(root,commit,pol,pin,code,ap,*,expected_baseline=None,expected_run=None,expected_state=None,proof_verifier=None):
    m=a();kind=ap.get('kind')
    if pol.get('version')!=2 or pol.get('manualAdmission')!='owner_pinned_A_B_only' or pol.get('ownerRollback')!='exact_previous_attested' or kind not in (MANUAL,ROLLBACK):raise ValueError('owner authority not permitted')
    if kind==ROLLBACK and expected_run is None:raise ValueError('rollback decision is not a publication entry')
    r=m.p.tree_files(root,commit,m.AUTO_FILES);d=m.parse_json(r['release.json']);m.p.descriptor_body(d);proof=m.parse_json(r['review.json']);doc=proof['intent']
    required=dict(kind=kind,decision='publish_manual_reviewed' if kind==MANUAL else 'restore_previous',policySha256=pin,trustedCommit=code,releaseId=d['releaseId'],reviewSha256=sha(r['review.json']),**{k:d[k] for k in g.CODE_FIELDS})
    if set(ap)!=set(required)|{'baseline','runId','runAttempt','at','stateCommit'} or any(ap.get(k)!=v for k,v in required.items()) or canon(ap)!=r['auto-approval.json'] or canon(proof)!=r['review.json'] or set(proof)!={'intent','ownerIntentSha256'} or proof['ownerIntentSha256']!=sha(canon(doc)):raise ValueError('owner approval binding mismatch')
    if not all(isinstance(ap[k],str) and re.fullmatch(r'[0-9]+',ap[k]) for k in ('runId','runAttempt')):raise ValueError('owner run identity')
    m.p.validate_time(ap['at']);m.p.commit_id(ap['stateCommit']);be=m.entry_valid(ap['baseline'])
    if expected_baseline is not None and be!=expected_baseline or expected_run is not None and (ap['runId'],ap['runAttempt'])!=expected_run or expected_state is not None and ap['stateCommit']!=expected_state:raise ValueError('owner operation replay or different baseline')
    (proof_verifier or m.attest)(r['auto-approval.json'],code)
    store=m.Store(root);_,attempt=read_state(store,ap['stateCommit'],pin,code);raw,prior=prior_for_attempt(store,ap['stateCommit'],attempt,pin,code)
    if attempt['runId']!=ap['runId'] or attempt['current']!=be:raise ValueError('owner operation attempt mismatch')
    g.verify_ancestor(root,be['releaseCommit'],commit)
    _,old=m.resolve_entry(root,be,pol,pin,code)
    if kind==MANUAL:
        # The original owner-approved manual descriptor remains immutable, independently pinned.
        original=doc['details']['manualCommit'];g.verify_ancestor(root,original,commit)
        checked,details=manual_details(root,old,original,doc['details']['manualApprovalSha256'],code)
    else:checked,details=rollback_details(root,prior,pol,pin,code)
    expected=make_intent(kind,attempt['parent'],raw,prior,pin,code,details)
    if expected!=doc or checked!=d:raise ValueError('owner intent or descriptor mismatch')
    if expected_run is not None:require_owner(expected)  # external pin required again at every live gate
    if kind==ROLLBACK:return m.resolve_entry(root,details['target'],pol,pin,code)  # exact historic bytes, no wrapper manifest
    c,df,mf=m.p.resolve_inputs(root,d);site=m.p.materialize(c,df['official.json'],df['manifest.json'],mf['visual-media.json'],mf['rights-register.csv'],d)
    site['release-manifest.json']=canon({**d,'approvalRecord':ap,'approvalSha256':sha(r['auto-approval.json']),'releaseCommit':commit})
    if m.inspect_bytes('release-manifest.json',site['release-manifest.json']):raise ValueError('owner manifest audit blocked')
    return site,d

def published_entry(root,wrapper,files,d,pol,pin,code,s,run,deploy_at,smoke_at):
    """Only called after exact HTTP smoke of attested candidate. Rollback restores actual historic pointer."""
    m=a();r=m.p.tree_files(root,wrapper,m.AUTO_FILES);ap=m.parse_json(r['auto-approval.json']);kind=ap.get('kind')
    if kind==ROLLBACK:
        if s['lastAttempt']['status']!='ROLLBACK_CANDIDATE' or not s['previous'] or s['previous']['releaseId']!=d['releaseId']:raise ValueError('rollback target changed')
        return dict(s['previous'],deployedAt=deploy_at,smokeAt=smoke_at,runId=run)
    return dict(releaseCommit=wrapper,releaseId=d['releaseId'],approvalType='manual' if kind==MANUAL else 'automatic',approvalSha256=m.parse_json(files['release-manifest.json'])['approvalSha256'],deployedAt=deploy_at,smokeAt=smoke_at,runId=run)
