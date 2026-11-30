"""Generation-2 policy, attested fast-forward migration, and code-only releases.
Production operations are invoked only by guarded auto_release CLI. No unsigned fallback.
"""
import os, re, json, hashlib
from datetime import datetime
from r054a_schedule import config

OLD_CODE='50f4fcf94e04467bcac7138d8ea2a633fb448d16'
OLD_PIN='b381c80333348066677bb2a8a6f44213c0fcc32c8fb0050676d18ac60ffacbce'
OLD_POLICY='references/F1-012.5_automation_policy.json'
NEW_POLICY='references/r054a-public-policy.json'
SAME=('dataCommit','sourceDataCommit','mediaCommit','officialSha256','dataManifestSha256','mediaSha256','mediaManifestSha256','rightsRegistrySha256','sourceTag','schemaVersion','mediaVersion')
CODE_FIELDS=('codeCommit','dataCommit','sourceDataCommit','mediaCommit','officialSha256','mediaSha256','rightsRegistrySha256')

def core():
    # CLI executes auto_release as __main__; reuse that module's exact verifier.
    import sys
    main=sys.modules.get('__main__')
    if main is not None and getattr(main,'__file__','').endswith('auto_release.py'):return main
    import auto_release
    return auto_release

def sha(raw):return hashlib.sha256(raw).hexdigest()
def hexid(value,n):
    if not isinstance(value,str) or not re.fullmatch('[0-9a-f]{'+str(n)+'}',value):raise ValueError('invalid authority digest')
    return value

def validate_policy(raw,pin,code,old_validator):
    a=core();hexid(pin,64);hexid(code,40)
    if sha(raw)!=pin:raise ValueError('new policy hash mismatch')
    d=a.parse_json(raw)
    if set(d)!={'version','previous','intervalMinutes','basePolicy','codeOnly','manualAdmission','ownerRollback','interruptedRecovery'} or d['version']!=2 or d['previous']!={'trustedCommit':OLD_CODE,'policySha256':OLD_PIN} or d['codeOnly']!='owner_dispatch_app_only' or d['manualAdmission']!='owner_pinned_A_B_only' or d['ownerRollback']!='exact_previous_attested' or d['interruptedRecovery']!='owner_pinned_exact_current_attested' or code==OLD_CODE:raise ValueError('generation policy contract')
    config(d['intervalMinutes']);base=a.canon(d['basePolicy']);old_validator(base,sha(base),OLD_CODE)
    # The seed and v1 policy semantics are also checked against exact old Git bytes in old_policy().
    return d

def old_policy(store,pol):
    a=core(); raw=store.git('show',OLD_CODE+':'+OLD_POLICY)
    old=a.policy_value(raw,OLD_PIN,OLD_CODE)
    if pol['basePolicy']!=old:raise ValueError('previous policy semantics changed')
    return old

def seed(pol):return pol['basePolicy']['seed'] if pol.get('version')==2 else pol['seed']

def intent(old_head,old_raw,new_code,new_pin):
    hexid(old_head,40);hexid(new_code,40);hexid(new_pin,64)
    if new_code==OLD_CODE or new_pin==OLD_PIN:raise ValueError('not a new generation')
    return {'kind':'F1_R054A_OWNER_MIGRATION_V2','oldStateCommit':old_head,'oldStateSha256':sha(old_raw),'oldTrustedCommit':OLD_CODE,'oldPolicySha256':OLD_PIN,'newTrustedCommit':new_code,'newPolicySha256':new_pin}

def owner_intent(old_head,old_raw,code,pin,env=None):
    a=core();env=os.environ if env is None else env
    doc=intent(old_head,old_raw,code,pin)
    if env.get('F1_R054A_OLD_STATE')!=old_head or env.get('F1_R054A_MIGRATION_SHA256')!=sha(a.canon(doc)):raise ValueError('owner migration pin missing or mismatch')
    return doc

def parent(store,h):
    x=store.git('rev-list','--parents','-n','1',h).decode().split()
    if len(x)!=2 or x[0]!=h:raise ValueError('state must have exactly one parent')
    return x[1]

def old_state(store,pol,pin,code,h,*,resolve=True):
    a=core();op=old_policy(store,pol);raw=a.p.tree_files(store.repo,h,{'state.json'})['state.json'];owner_intent(h,raw,code,pin)
    a.attest(raw,OLD_CODE);s=a.state_value(a.parse_json(raw),OLD_PIN,OLD_CODE)
    if parent(store,h)!=s['parent']:raise ValueError('old state parent mismatch')
    if s['event'] not in ('checked','published','restored','failed') or not s['lastAttempt'] or s['lastAttempt']['status']=='STARTED':raise ValueError('old state is not quiescent')
    # Failed deployments may leave live site different; create checks exact HTTP bytes.
    if resolve:
        for e in (s['current'],s['previous']):
            if e is not None:a.resolve_entry(store.repo,e,op,OLD_PIN,OLD_CODE)
    return raw,s

def migrated_state(old,h,pin,code,run,at):
    a=core();a.p.validate_time(at)
    if datetime.fromisoformat(at)<datetime.fromisoformat(old['at']):raise ValueError('migration time regresses')
    return dict(old,parent=h,policySha256=pin,trustedCommit=code,event='migrated',runId=run,at=at)

def validate_migrated(old,h,new,pin,code):
    a=core();a.state_value(new,pin,code)
    if new!=migrated_state(old,h,pin,code,new['runId'],new['at']):raise ValueError('migration changed history')
    if not re.fullmatch(r'[0-9]+',new['runId']):raise ValueError('migration run identity')
    return new

def migration_create(store,out,pol,pin,code):
    a=core();migration_context(pol)
    h=a.remote_head(store,a.STATE)
    if not h:raise ValueError('old state absent; no bootstrap permitted')
    _,s=old_state(store,pol,pin,code,h)
    files,_=a.resolve_entry(store.repo,s['current'],pol,pin,code);a.check(files)
    a.write_state(out/'state.json',migrated_state(s,h,pin,code,os.environ['GITHUB_RUN_ID'],a.stamp()))

def migration_context(pol):
    if pol.get('version')!=2 or os.environ.get('GITHUB_EVENT_NAME')!='workflow_dispatch' or os.environ.get('F1_R054A_MIGRATE')!='true' or os.environ.get('F1_AUTO_ENABLED')!='false':raise ValueError('migration requires explicit dispatch and paused automation')

def migration_commit(store,out,pol,pin,code):
    a=core();migration_context(pol);h=a.remote_head(store,a.STATE)
    _,old=old_state(store,pol,pin,code,h);raw=(out/'state.json').read_bytes();a.attest(raw,code)
    s=validate_migrated(old,h,a.parse_json(raw),pin,code)
    if s['runId']!=os.environ['GITHUB_RUN_ID']:raise ValueError('migration belongs to another run')
    # Re-check current live bytes immediately before append.
    files,_=a.resolve_entry(store.repo,old['current'],pol,pin,code);a.check(files)
    new=a.make_commit(store,a.STATE,{'state.json':raw},h);a.push_commits(store,{a.STATE:(h,new)})
    print('MIGRATION_ATTESTED_APPEND_PASS; publication unchanged')

def verify_lineage(store,head,pol,pin,code):
    a=core();anchor=hexid(os.environ.get('F1_R054A_OLD_STATE'),40)
    if head==anchor:raise ValueError('migration has not been committed')
    a.p.reachable(store.repo,anchor,head)
    # Walk only parent IDs, not sports data; exactly one first child of owner anchor.
    path=store.git('rev-list','--first-parent','--reverse',anchor+'..'+head).decode().splitlines()
    if not path or parent(store,path[0])!=anchor:raise ValueError('migration anchor not on first-parent path')
    _,old=old_state(store,pol,pin,code,anchor,resolve=False)
    raw=a.p.tree_files(store.repo,path[0],{'state.json'})['state.json'];a.attest(raw,code)
    validate_migrated(old,anchor,a.parse_json(raw),pin,code)
    # Every appended state must be of the new generation. Exact latest signature is checked by load_state.
    # Protected non-fast-forward/deletion rules are mandatory; trusted writer only appends signed states.
    return path[0]

def authority(root,commit,pol,pin,code):
    a=core();a.p.reachable(root,commit,'refs/remotes/origin/f1-releases');r=a.p.tree_files(root,commit,a.AUTO_FILES);ap=a.parse_json(r['auto-approval.json'])
    pair=(ap.get('trustedCommit'),ap.get('policySha256'))
    if pair==(code,pin):return pol,pin,code,ap
    if pol.get('version')==2 and pair==(OLD_CODE,OLD_PIN):
        old=old_policy(a.Store(root),pol);return old,OLD_PIN,OLD_CODE,ap
    raise ValueError('unknown release generation')

def verify_ancestor(root,baseline,current):
    a=core()
    if baseline==current:raise ValueError('self-referential release')
    a.p.reachable(root,baseline,current)

def code_descriptor(root,old,code,at):
    a=core();cand=a.p.describe(root,code_commit=code,data_commit=old['dataCommit'],source_data_commit=old['sourceDataCommit'],media_commit=old['mediaCommit'],formed_at=at)
    body=a.p.descriptor_body(cand);body.update(verificationStatus='passed',publicationAuthorized=True)
    d=dict(body,releaseId=sha(a.canon(body)))
    assert_code_delta(old,d)
    return d

def assert_code_delta(old,new):
    if new['codeCommit']==old['codeCommit'] or any(new[k]!=old[k] for k in SAME):raise ValueError('code-only release altered data or did not change code')
    f,g=old['fileManifest'],new['fileManifest']
    if set(f)!=set(g) or {k for k in f if f[k]!=g[k]}!={'app.mjs'}:raise ValueError('code-only scope must be exactly app.mjs')

def receipt(old,entry,new):
    return {'kind':'F1_CODE_ONLY_REVIEW_V2','baselineReleaseId':entry['releaseId'],'baselineReleaseCommit':entry['releaseCommit'],'oldCodeCommit':old['codeCommit'],'newCodeCommit':new['codeCommit'],'unchanged':{k:old[k] for k in SAME},'changedSiteFiles':['app.mjs']}

def prepare_code(store,out,pol,pin,code,h,s):
    a=core()
    if pol.get('version')!=2 or os.environ.get('GITHUB_EVENT_NAME')!='workflow_dispatch' or os.environ.get('F1_R054A_PUBLISH_CODE')!='true' or os.environ.get('F1_R054A_CODE_RELEASE')!='true':raise ValueError('owner code release not enabled')
    oldfiles,old=a.resolve_entry(store.repo,s['current'],pol,pin,code);a.check(oldfiles)
    if old['codeCommit']==code:return {'status':'CODE_ALREADY_CURRENT'},None
    d=code_descriptor(store.repo,old,code,a.stamp());pr=a.canon(receipt(old,s['current'],d))
    approval=dict(kind='F1_CODE_APPROVAL_V2',decision='publish_code_only',policySha256=pin,trustedCommit=code,releaseId=d['releaseId'],reviewSha256=sha(pr),baseline=s['current'],runId=os.environ['GITHUB_RUN_ID'],runAttempt=os.environ['GITHUB_RUN_ATTEMPT'],at=a.stamp(),stateCommit=h,**{k:d[k] for k in CODE_FIELDS})
    for n,raw in [('release.json',a.canon(d)),('auto-approval.json',a.canon(approval)),('review.json',pr),('plan.json',a.canon({}))]:(out/n).write_bytes(raw)
    return {'status':'CODE_CANDIDATE'},d

def code_files(root,commit,pol,pin,code,ap,*,expected_baseline=None,expected_run=None,expected_state=None,proof_verifier=None):
    a=core();r=a.p.tree_files(root,commit,a.AUTO_FILES);d=a.parse_json(r['release.json']);a.p.descriptor_body(d)
    if pol.get('version')!=2:raise ValueError('code release not permitted by v1')
    expected=dict(kind='F1_CODE_APPROVAL_V2',decision='publish_code_only',policySha256=pin,trustedCommit=code,releaseId=d['releaseId'],reviewSha256=sha(r['review.json']),**{k:d[k] for k in CODE_FIELDS})
    if set(ap)!=set(expected)|{'baseline','runId','runAttempt','at','stateCommit'} or any(ap.get(k)!=v for k,v in expected.items()) or a.canon(ap)!=r['auto-approval.json'] or d['codeCommit']!=code or (d['publicationAuthorized'],d['verificationStatus'],d['rightsStatus'])!=(True,'passed','verified'):raise ValueError('code approval binding mismatch')
    a.p.validate_time(ap['at']);a.p.commit_id(ap['stateCommit']);be=a.entry_valid(ap['baseline'])
    if not all(isinstance(ap[k],str) and re.fullmatch(r'[0-9]+',ap[k]) for k in ('runId','runAttempt')):raise ValueError('run identity')
    if expected_baseline is not None and be!=expected_baseline or expected_run is not None and (ap['runId'],ap['runAttempt'])!=expected_run or expected_state is not None and ap['stateCommit']!=expected_state:raise ValueError('code release run/state mismatch')
    (proof_verifier or a.attest)(r['auto-approval.json'],code)
    verify_ancestor(root,be['releaseCommit'],commit)
    _,old=a.resolve_entry(root,be,pol,pin,code)
    assert_code_delta(old,d)
    if r['review.json']!=a.canon(receipt(old,be,d)):raise ValueError('code-only receipt mismatch')
    c,df,mf=a.p.resolve_inputs(root,d)
    if sha(mf['manifest.json'])!=d['mediaManifestSha256']:raise ValueError('media manifest mismatch')
    files=a.p.materialize(c,df['official.json'],df['manifest.json'],mf['visual-media.json'],mf['rights-register.csv'],d)
    files['release-manifest.json']=a.canon({**d,'approvalRecord':ap,'approvalSha256':sha(r['auto-approval.json']),'releaseCommit':commit})
    if a.inspect_bytes('release-manifest.json',files['release-manifest.json']):raise ValueError('code release audit blocked')
    return files,d

def validate_append(old,head,new):
    """Reject replay, regression and unintended pointer mutations before an ordinary state append."""
    a=core();kind=new['event'];run=new['runId'];at=new['at']
    if new['parent']!=head or datetime.fromisoformat(at)<datetime.fromisoformat(old['at']):raise ValueError('state replay or time regression')
    if kind=='attempt':
        from r054d_recovery import require_quiescent
        require_quiescent(old)
        if old['lastAttempt'] and old['lastAttempt']['runId']==run:raise ValueError('attempt run replay')
        expected=a.transition(old,head,kind,run,at)
    elif kind=='checked':
        if old['event']!='attempt':raise ValueError('check must follow attempt')
        expected=a.transition(old,head,kind,run,at,status=new['lastAttempt']['status'],successful=new['lastSuccessfulCheck']==at)
    elif kind in ('published','reverted'):
        if old['event']!='checked':raise ValueError('publication must follow checked state')
        from r054c_continuity import same_entry
        if kind=='reverted':
            if old['lastAttempt']['status']!='ROLLBACK_CANDIDATE' or not same_entry(old['previous'],new['current']):raise ValueError('rollback pointer mismatch')
        elif old['lastAttempt']['status']=='ROLLBACK_CANDIDATE':raise ValueError('rollback must use reverted transition')
        if kind=='published' and ((new['current']['approvalType']=='manual')!=(old['lastAttempt']['status']=='MANUAL_CANDIDATE')):raise ValueError('manual publication requires manual decision')
        expected=a.transition(old,head,kind,run,at,entry=new['current'])
    elif kind=='failed':
        if old['event']!='checked':raise ValueError('failure must follow checked state')
        expected=a.transition(old,head,kind,run,at,status=new['lastAttempt']['status'])
    elif kind=='restored':
        if old['event']!='failed':raise ValueError('restore must follow failed state')
        expected=a.transition(old,head,kind,run,at,status=new['lastAttempt']['status'])
    elif kind in ('recovering','recovered'):
        expected=a.transition(old,head,kind,run,at)
    else:raise ValueError('ordinary append event unsupported')
    if expected!=new:raise ValueError('unintended state mutation')
