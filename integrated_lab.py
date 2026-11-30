"""Synthetic local Git/HTTP fixture, actual R054A/R054C authority modules, real cloud attestations.
No production data, no production remote, no Pages. Lab-specific transport maps synthetic code
commits to two actual lab signer commits. Record phases are NOT cryptographic acceptance.
"""
import argparse,copy,hashlib,json,os,re,subprocess,sys,tempfile,zipfile
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'tests')]
import auto_release as a
import r054a_generation as g
import r054c_continuity as c
import r054d_recovery as recovery
import test_automatic_release as fixture
import persist_draft
from release_store import canon
from static_build import sha
PROD='slataria-hub/formula1';WF='.github/workflows/integrated-authority.yml';AT=fixture.AT

def need(ok,msg):
    if not ok:raise ValueError(msg)
def hexid(x,n):
    need(isinstance(x,str) and re.fullmatch('[a-f0-9]{'+str(n)+'}',x),'invalid digest');return x

def check_context():
    repo=os.environ['GITHUB_REPOSITORY'];code=hexid(os.environ['GITHUB_SHA'],40)
    need(repo.lower()!=PROD.lower() and re.fullmatch(r'[^/]+/f1-authority-lab-[a-z0-9-]+',repo) and os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted' and os.environ.get('GITHUB_REF')=='refs/heads/main' and os.environ.get('GITHUB_WORKFLOW_REF')==repo+'/'+WF+'@refs/heads/main' and os.environ.get('GITHUB_WORKFLOW_SHA')==code,'isolated lab context required');return repo,code

def gh_verify(path,repo,signer):
    return subprocess.run(['gh','attestation','verify',str(path),'--repo',repo,'--signer-workflow',repo+'/'+WF,'--signer-digest',signer,'--source-digest',signer,'--source-ref','refs/heads/main','--deny-self-hosted-runners'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=90,check=False).returncode==0

class Transport:
    def __init__(self,out,mode,repo,oldsigner,newsigner):self.out=out;self.mode=mode;self.repo=repo;self.signers={'old':oldsigner,'new':newsigner};self.logical={};self.seen={};self.verified=set()
    def bind(self,old,new):self.logical={old:'old',new:'new'}
    def __call__(self,raw,code):
        kind=self.logical.get(code);need(kind in ('old','new'),'unknown fixture generation');h=sha(raw);key=(kind,h);self.seen[key]=len(raw)
        folder=self.out/kind;folder.mkdir(parents=True,exist_ok=True);p=folder/(h+'.json')
        if self.mode=='record':
            if p.exists():need(p.read_bytes()==raw,'subject collision')
            else:p.write_bytes(raw)
        else:
            # Files from deterministic record stage are immutable; no unsigned fallback.
            if p.exists():need(p.read_bytes()==raw,'recorded subject differs')
            else:p.write_bytes(raw) # old subject was signed in first run, never attest it in new run
            if key not in self.verified:
                need(gh_verify(p,self.repo,self.signers[kind]),'REAL_ATTESTATION_FAILED '+kind+' '+h);self.verified.add(key)
    def negative(self):
        need(self.mode=='verify','negative requires real verification');old=next(self.out.joinpath('old').glob('*.json'));new=next(self.out.joinpath('new').glob('*.json'))
        need(gh_verify(old,self.repo,self.signers['old']) and gh_verify(new,self.repo,self.signers['new']),'positive signature control failed')
        need(not gh_verify(old,self.repo,self.signers['new']),'wrong new signer accepted old subject');need(not gh_verify(new,self.repo,self.signers['old']),'wrong old signer accepted new subject')
        bad=self.out/'tamper.json';bad.write_bytes(new.read_bytes()+b' ');need(not gh_verify(bad,self.repo,self.signers['new']),'tampered bytes accepted')
        need(gh_verify(new,self.repo,self.signers['new']),'positive control after negative tests failed')

def rejects(fn,label):
    try:fn()
    except (ValueError,KeyError,subprocess.CalledProcessError):return label
    raise ValueError('negative accepted: '+label)

def stable_zip(self,zinfo_or_arcname,data,*args,**kw):
    if isinstance(zinfo_or_arcname,str):zinfo_or_arcname=zipfile.ZipInfo(zinfo_or_arcname,(2026,1,1,0,0,0));zinfo_or_arcname.compress_type=self.compression
    return ORIGINAL_ZIP(self,zinfo_or_arcname,data,*args,**kw)
ORIGINAL_ZIP=zipfile.ZipFile.writestr

def scenario(t,approve_lab_pin=None):
    # Exact fixture only: deterministic Git commit dates and fixture archive bytes.
    f=fixture.AutoTests('test_auto_release_and_two_builds');checks=[];env=dict(GIT_AUTHOR_DATE=AT,GIT_COMMITTER_DATE=AT,GIT_NO_REPLACE_OBJECTS='1',F1_PUBLIC_PROFILE='circuits-only')
    with patch.dict(os.environ,env),patch.object(zipfile.ZipFile,'writestr',stable_zip),patch.object(persist_draft,'stamp',lambda:AT),patch.object(a,'stamp',lambda:AT):
        f.setUp()
        try:
            store=f.s;repo=f.repo
            # Seed code predates old authority. Old and new policy bytes are real Git blobs.
            def child(parent,files):
                for name,raw in files.items():p=repo/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw);store.git('add','--',name)
                tree=store.git('write-tree').decode().strip();h=store.git('commit-tree',tree,'-p',parent,data=b'lab authority fixture\n').decode().strip();store.git('update-ref','refs/remotes/origin/main',h);return h
            oldraw=canon(f.pol);oldpin=sha(oldraw);oldcode=child(f.code,{g.OLD_POLICY:oldraw});f.code=oldcode;f.pin=oldpin
            # Historical V1 automatic decision, separately resolved later using its actual old signer.
            hist,histdesc=f.candidate();histap=f.ap
            pol={'version':2,'previous':{'trustedCommit':oldcode,'policySha256':oldpin},'intervalMinutes':{'weekend':15,'afterRace':30,'between':360,'offseason':1440},'basePolicy':f.pol,'codeOnly':'owner_dispatch_app_only','manualAdmission':'owner_pinned_A_B_only','ownerRollback':'exact_previous_attested','interruptedRecovery':recovery.RECOVERY_POLICY}
            polraw=canon(pol);pin=sha(polraw);code=child(oldcode,{g.NEW_POLICY:polraw,'web/preview/app.mjs':(repo/'web/preview/app.mjs').read_bytes()+b'\n// isolated lab interface\n'})
            t.bind(oldcode,code)
            with patch.object(g,'OLD_CODE',oldcode),patch.object(g,'OLD_PIN',oldpin),patch.object(a,'attest',side_effect=t):
                need(a.policy_value(oldraw,oldpin,oldcode)==f.pol,'old policy contract');need(a.policy_value(polraw,pin,code)==pol and g.old_policy(store,pol)==f.pol,'new policy contract');checks+=['OLD_POLICY_EXACT','NEW_POLICY_EXACT'];checks.append(rejects(lambda:a.policy_value(polraw+b' ',pin,code),'POLICY_TAMPER_REJECTED'))
                # Local bare remote ONLY. Never add a GitHub remote to this fixture.
                bare=f.root/'lab-local.git';subprocess.check_call(['git','init','--bare',str(bare)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);store.git('remote','add','origin',str(bare));need(store.git('remote','get-url','origin').decode().strip()==str(bare),'non-local remote')
                seed=dict(f.state,trustedCommit=oldcode,policySha256=oldpin);s0=f.commit(a.STATE,{'state.json':canon(seed)});attempt=a.transition(seed,s0,'attempt','10',AT);s1=f.commit(a.STATE,{'state.json':canon(attempt)},s0);old=a.transition(attempt,s1,'checked','10',AT,status='NO_CHANGE',successful=True);head=f.commit(a.STATE,{'state.json':canon(old)},s1);store.git('push','origin',head+':refs/heads/'+a.STATE)
                # Old proof includes a real old-state subject and an old V1 release decision.
                oldsite,_=a.resolve_entry(repo,old['current'],f.pol,oldpin,oldcode);live=dict(oldsite)
                def check_site(files):need(files==live,'synthetic HTTP bytes differ')
                intent=g.intent(head,canon(old),code,pin);intentpin=sha(canon(intent));
                # Owner pins the exact deterministic fixture transition, separate from prod.
                if approve_lab_pin is not None:need(approve_lab_pin==intentpin,'lab owner approval differs')
                with patch.object(a,'check',side_effect=check_site),patch.dict(os.environ,{'F1_R054A_OLD_STATE':head,'F1_R054A_MIGRATION_SHA256':intentpin,'F1_R054A_MIGRATE':'true','F1_AUTO_ENABLED':'false','GITHUB_EVENT_NAME':'workflow_dispatch','GITHUB_RUN_ID':'11','GITHUB_RUN_ATTEMPT':'1','F1_R054C_MANUAL_COMMIT':'','F1_R054C_ROLLBACK':'false','F1_R054A_PUBLISH_CODE':'false','F1_R054D_RECOVER':'false'}):
                    out=f.root/'migration';out.mkdir();g.migration_create(store,out,pol,pin,code);g.migration_commit(store,out,pol,pin,code);h,s=a.load_state(store,pol,pin,code);need(s['parent']==head and s['current']==old['current'] and s['previous']==old['previous'],'migration discontinuity');checks+=['EXACT_PARENT','OWNER_INTENT','MIGRATION_APPEND','OLD_STATE_VERIFIED','NEW_STATE_VERIFIED'];checks.append(rejects(lambda:g.migration_commit(store,out,pol,pin,code),'MIGRATION_REPLAY_REJECTED'));checks.append(rejects(lambda:g.validate_migrated(old,head,dict(s,trustedCommit=oldcode),pin,code),'DOWNGRADE_REJECTED'));checks.append(rejects(lambda:g.validate_migrated(old,head,dict(s,current=dict(s['current'],releaseId='0'*64)),pin,code),'STATE_TAMPER_REJECTED'))
                    hist_site,got=a.automatic_files(repo,hist,pol,pin,code);need(got==histdesc and hist_site['official.json'],'historic old signer release failed');checks.append('HISTORICAL_V1_RELEASE_RESOLVED')
                    def append_state(raw_state):
                        p=f.root/'state-next.json';a.write_state(p,raw_state);newh=a.commit_state(store,p,pol,pin,code);return newh,raw_state
                    def operate(kind,h,s,parent,run,manual=None,approval=None):
                        nonlocal live
                        params={'GITHUB_RUN_ID':run,'GITHUB_RUN_ATTEMPT':'1','F1_R054A_MIGRATE':'false','F1_R054A_PUBLISH_CODE':'true' if kind=='code' else 'false','F1_R054A_CODE_RELEASE':'true','F1_R054C_MANUAL_COMMIT':manual or '', 'F1_R054C_ROLLBACK':'true' if kind=='rollback' else 'false','F1_APPROVAL_SHA256':approval or ''}
                        if kind!='code':
                            _,prior_desc=a.resolve_entry(repo,s['current'],pol,pin,code)
                            _,details=c.manual_details(repo,prior_desc,manual,approval,code) if kind=='manual' else c.rollback_details(repo,s,pol,pin,code)
                            doc=c.make_intent(c.MANUAL if kind=='manual' else c.ROLLBACK,h,canon(s),s,pin,code,details);params['F1_R054C_OWNER_INTENT_SHA256']=sha(canon(doc))
                        with patch.dict(os.environ,params):
                            if kind!='code':c.preflight(store,pol,pin,code,h,s)
                            ah,ats=append_state(a.transition(s,h,'attempt',run,AT));out=f.root/('operation-'+run);out.mkdir()
                            result,d=g.prepare_code(store,out,pol,pin,code,ah,ats) if kind=='code' else c.prepare(store,out,pol,pin,code,ah,ats)
                            wrapper=f.commit('f1-releases',{n:(out/n).read_bytes() for n in a.AUTO_FILES},parent)
                            ch,cs=append_state(a.transition(ats,ah,'checked',run,AT,status=result['status']));kw={'expected_baseline':s['current'],'expected_run':(run,'1'),'expected_state':ah}
                            files,got=a.automatic_files(repo,wrapper,pol,pin,code,**kw);need(got==d,'descriptor mismatch');need(a.automatic_files(repo,wrapper,pol,pin,code,**kw)[0]==files,'build mismatch')
                            checks.append(rejects(lambda:a.automatic_files(repo,wrapper,pol,pin,code,**dict(kw,expected_run=('999','1'))),'RELEASE_REPLAY_REJECTED_'+run))
                            if kind!='code':
                                with patch.dict(os.environ,{'F1_R054C_OWNER_INTENT_SHA256':'0'*64}):checks.append(rejects(lambda:a.automatic_files(repo,wrapper,pol,pin,code,**kw),'OWNER_PIN_TAMPER_REJECTED_'+run))
                            # Simulated deployment ONLY. Actual state validation & commit uses exact local bytes.
                            live=dict(files);check_site(files);entry=c.published_entry(repo,wrapper,files,d,pol,pin,code,cs,run,AT,AT);nh,ns=append_state(a.transition(cs,ch,'reverted' if kind=='rollback' else 'published',run,AT,entry=entry));need(a.resolve_entry(repo,ns['current'],pol,pin,code)[0]==live,'state does not resolve deployed fixture');need(c.same_entry(ns['previous'],s['current']),'previous lost');return wrapper,nh,ns,files,d
                    codewrap,h,s,codefiles,codedesc=operate('code',h,s,hist,'12');need(codefiles['official.json']==oldsite['official.json'] and codefiles['visual-media.json']==oldsite['visual-media.json'] and codefiles['app.mjs']!=oldsite['app.mjs'],'code release changed sport');checks.append('CODE_ONLY_IMMUTABLE_SPORT')
                    r1,h,s,restored,_=operate('rollback',h,s,codewrap,'13');need(restored==oldsite,'old restore bytes differ');checks.append('RESTORE_OLD_GENERATION')
                    r2,h,s,restored,_=operate('rollback',h,s,r1,'14');need(restored==codefiles,'new restore bytes differ');checks.append('RESTORE_NEW_GENERATION')
                    d=a.p.describe(repo,code_commit=code,data_commit=histdesc['dataCommit'],source_data_commit=histdesc['sourceDataCommit'],media_commit=histdesc['mediaCommit'],formed_at=AT);desc,ap=a.p.finalize(d,d['releaseId'],'synthetic owner','synthetic architect','lab only',AT);manual=f.commit('f1-releases',{'release.json':canon(desc),'approval.json':ap},r2)
                    mw,h,s,manualfiles,md=operate('manual',h,s,manual,'15',manual,sha(ap));need(s['current']['approvalType']=='manual' and a.baseline(store,pol,pin,code,s)[1]==md['sourceDataCommit'],'manual baseline not accepted');checks+=['MANUAL_ENTRY_ACCEPTED','AUTOMATIC_BASELINE_AFTER_MANUAL']
                    r3,h,s,restored,_=operate('rollback',h,s,mw,'16');need(restored==codefiles,'manual rollback differs');checks.append('MANUAL_ROLLBACK_EXACT')
                    r4,h,s,restored,_=operate('rollback',h,s,r3,'17');need(restored==manualfiles,'manual restoration differs');checks.append('MANUAL_RESTORED_EXACT')
                    # Actual signed state chain with simulated interruption after deployment.
                    with patch.dict(os.environ,{'GITHUB_RUN_ID':'18','GITHUB_RUN_ATTEMPT':'1','F1_R054A_MIGRATE':'false'}):
                        ah,ats=append_state(a.transition(s,h,'attempt','18',AT));ch,cs=append_state(a.transition(ats,ah,'checked','18',AT,status='MANUAL_CANDIDATE'))
                    live=dict(codefiles)  # synthetic served bytes no longer equal signed current
                    checks.append(rejects(lambda:g.validate_append(cs,ch,a.transition(cs,ch,'attempt','19',AT)),'INTERRUPTED_ATTEMPT_BLOCKS_NORMAL_REPLAY'))
                    def recover(h0,s0,run,complete):
                        nonlocal live
                        doc=recovery.intent(h0,canon(s0),s0,pin,code);params={'GITHUB_RUN_ID':run,'GITHUB_RUN_ATTEMPT':'1','F1_R054A_MIGRATE':'false','F1_R054A_PUBLISH_CODE':'false','F1_R054C_MANUAL_COMMIT':'','F1_R054C_ROLLBACK':'false','F1_R054D_RECOVER':'true','F1_R054D_RECOVERY_INTENT_SHA256':sha(canon(doc))}
                        with patch.dict(os.environ,params):
                            out=f.root/('recover-'+run);out.mkdir();recovery.create(store,out,pol,pin,code,h0,s0);rh=a.commit_state(store,out/'state.json',pol,pin,code);_,rs=a.load_state(store,pol,pin,code);need(rs['event']=='recovering','recovery state missing')
                            if not complete:return rh,rs
                            recovery.build(store,out,pol,pin,code,rh,rs)
                            checks.append(rejects(lambda:recovery.confirm(store,out,pol,pin,code,rh,rs),'RECOVERY_WRONG_HTTP_REJECTED'))
                            live=dict(manualfiles);recovery.confirm(store,out,pol,pin,code,rh,rs);nh=a.commit_state(store,out/'state.json',pol,pin,code);_,ns=a.load_state(store,pol,pin,code);need(ns['event']=='recovered','recovery confirmation absent');return nh,ns
                    rh,rs=recover(ch,cs,'19',False);h,s=recover(rh,rs,'20',True)
                    for k in ('current','previous','lastSuccessfulCheck'):need(s[k]==cs[k],'recovery mutated confirmed pointer '+k)
                    need(not recovery.unresolved(s),'recovery did not unblock');checks+=['RECOVERY_RESTART_EXACT_CURRENT','RECOVERY_CONFIRMED_APPEND']
                    # Reject changed release tree, even if copied valid signature.
                    rr=a.p.tree_files(repo,mw,a.AUTO_FILES);bad=json.loads(rr['release.json']);bad['officialSha256']='0'*64;tampered=f.commit('f1-releases',dict(rr,**{'release.json':canon(bad)}),r4);checks.append(rejects(lambda:a.automatic_files(repo,tampered,pol,pin,code),'RELEASE_TAMPER_REJECTED'))
                    t(canon(old),oldcode);t(histap,oldcode);t(polraw,code);t(oldraw,oldcode);checks.append('POLICY_SUBJECTS_BOUND')
                    return {'checks':checks,'fixtureOwnerIntent':intent,'fixtureOwnerPin':intentpin,'oldLogicalCode':oldcode,'newLogicalCode':code,'oldPolicySha256':oldpin,'newPolicySha256':pin,'oldStateCommit':head,'lastStateCommit':h,'subjects':{k:sorted(h for (kind,h) in t.seen if kind==k) for k in ('old','new')}}
        finally:f.doCleanups()

def main():
    p=argparse.ArgumentParser();p.add_argument('stage',choices=['record','verify','local-plan']);p.add_argument('--old-signer',default='');p.add_argument('--owner-pin',default='');x=p.parse_args();out=ROOT/'lab-evidence';out.mkdir(exist_ok=True)
    if x.stage=='local-plan':repo='local-fixture';signer='0'*40;old='1'*40
    else:repo,signer=check_context();old=hexid(x.old_signer,40) if x.old_signer else signer
    if x.stage=='verify':
        need(old!=signer,'distinct cloud signers required');hexid(x.owner_pin,64)
        recorded=json.loads((out/'result.json').read_bytes());doc={'kind':'ISOLATED_LAB_OWNER_TRANSITION','repository':repo,'oldSigner':old,'newSigner':signer,'fixtureOwnerPin':recorded['fixtureOwnerPin'],'labSourceManifestSha256':sha((ROOT/'LAB_SOURCE_MANIFEST.json').read_bytes())}
        need(sha(canon(doc))==x.owner_pin,'exact lab owner pin differs before replay')
    t=Transport(out,'verify' if x.stage=='verify' else 'record',repo,old,signer);result=scenario(t);owner_doc={'kind':'ISOLATED_LAB_OWNER_TRANSITION','repository':repo,'oldSigner':old,'newSigner':signer,'fixtureOwnerPin':result['fixtureOwnerPin'],'labSourceManifestSha256':sha((ROOT/'LAB_SOURCE_MANIFEST.json').read_bytes())};result['cloudOwnerIntent']=owner_doc;result['cloudOwnerIntentSha256']=sha(canon(owner_doc));
    if x.stage=='verify':need(x.owner_pin==result['cloudOwnerIntentSha256'],'exact lab owner pin differs')
    result.update(mode=x.stage,repository=repo,cloudOldSigner=old,cloudNewSigner=signer,runId=os.environ.get('GITHUB_RUN_ID'),publicationAuthorized=False,productionMutation=False,realCrypto=False)
    if x.stage=='verify':
        t.negative();result['checks']+=['WRONG_SIGNER_REJECTED','SUBJECT_TAMPER_REJECTED'];need(len(t.verified)==len(t.seen),'not all subjects verified');result['realCrypto']=True;result['verifiedSubjects']=len(t.verified)
    (out/'result.json').write_bytes(canon(result));print('LAB_RESULT',json.dumps(result,sort_keys=True),flush=True)
if __name__=='__main__':main()
