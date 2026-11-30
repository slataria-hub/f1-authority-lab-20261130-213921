"""Synthetic Git and independent-source fixtures; signature transport is explicitly mocked.
Actual GitHub OIDC/attestation and Pages deployment require an owner-enabled cloud rehearsal.
"""
import copy,json,os,sys,tempfile,unittest,subprocess
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
import auto_release as a
import pages_release as p
from persist_draft import Store,manifest
from static_build import sha
from release_store import canon
from test_public_profile_refresh import ProfileFixture,FLAGS,AT
from incremental_review import review
from prepare_approved_inputs import project_verified
class Client:
    def __init__(self,rows):self.rows=rows;self.evidence=[]
    def pages(self,path,table,group):
        rows=self.rows[path];self.evidence.append({'url':'https://api.jolpi.ca/ergast/f1/'+path,'sha256':sha(canon(rows))});return rows

class AutoTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.repo=self.root/'repo';self.repo.mkdir();self.s=Store(self.repo);self.s.git('init');self.f=ProfileFixture(self.root)
        self.code=self.commit('main',{'web/preview/'+n:b for n,b in self.f.code().items()})
        f=self.f;self.oldsource=self.commit('f1-data',{'official.json':f.oldraw,'manifest.json':f.oldmeta});old=project_verified(f.oldraw,f.oldmeta,f.media,f.reg,FLAGS,self.oldsource,sha(b'fixture'),b'fixture');self.olddata=self.commit('f1-approved-data',self.split(old,'data/'));self.oldmedia=self.commit('f1-media',self.split(old,'media/'))
        cand=p.describe(self.repo,code_commit=self.code,data_commit=self.olddata,source_data_commit=self.oldsource,media_commit=self.oldmedia,formed_at=AT);d,ap=p.finalize(cand,cand['releaseId'],'fixture owner','fixture architect','test only',AT);self.oldrelease=self.commit('f1-releases',{'release.json':canon(d),'approval.json':ap});self.seed=dict(releaseCommit=self.oldrelease,releaseId=d['releaseId'],approvalType='manual',approvalSha256=sha(ap),deployedAt=AT,smokeAt=AT,runId='1');self.pol=json.loads(a.POLICY.read_bytes());self.pol['seed']=self.seed;self.pin=sha(canon(self.pol));self.assertEqual(a.policy_value(canon(self.pol),self.pin,self.code),self.pol)
        self.state=dict(version=1,policySha256=self.pin,trustedCommit=self.code,parent=None,lastAttempt=None,lastSuccessfulCheck=None,current=self.seed,previous=None,event='bootstrap',runId='1',at=AT)
    def split(self,x,pre):return {k.removeprefix(pre):v for k,v in x.items() if k.startswith(pre)}
    def commit(self,branch,files,parent=None):
        if branch=='main':
            for n,b in files.items():q=self.repo/n;q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes(b)
            self.s.git('add','web/preview');tree=self.s.git('write-tree').decode().strip();c=self.s.git('commit-tree',tree,data=b'fixture code\n').decode().strip()
        else:c=a.make_commit(self.s,branch,files,parent)
        self.s.git('update-ref','refs/remotes/origin/'+branch,c);return c
    def candidate(self):
        f=self.f;md=canon(manifest(f.raw,{'tag':'v2027.1.0','sha256':f.newhash},self.oldsource));source=self.commit('f1-data',{'official.json':f.raw,'manifest.json':md},self.oldsource)
        rows={f'{y}/races':[dict(season=str(y),round='1',date=f'{y}-03-01',raceName='Synthetic Grand Prix',Circuit={'circuitName':'Test Track'})] for y in (2027,2028)}
        proof=review(f.old,f.new,Client(rows));proof.update(approvedCommit=self.olddata,approvedSourceCommit=self.oldsource,candidateSha256=sha(f.raw),sourceRelease=json.loads(md)['release'],checkedAt=AT);pr=canon(proof);self.assertEqual(proof['status'],'PASS_SCOPE_ONLY')
        media,reg,_,r=f.refresh();self.assertEqual(r['status'],'MEDIA_CANDIDATE_ONLY');res=project_verified(f.raw,md,media,reg,FLAGS,source,sha(pr),pr);data=self.commit('f1-approved-data',self.split(res,'data/'),self.olddata);mc=self.commit('f1-media',self.split(res,'media/'),self.oldmedia)
        cand=p.describe(self.repo,code_commit=self.code,data_commit=data,source_data_commit=source,media_commit=mc,formed_at=AT);body=p.descriptor_body(cand);body.update(verificationStatus='passed',publicationAuthorized=True);d=dict(body,releaseId=sha(canon(body)));ap=dict(kind='F1_AUTO_APPROVAL_V1',decision='publish_sports_only',policySha256=self.pin,trustedCommit=self.code,releaseId=d['releaseId'],reviewSha256=sha(pr),baseline=self.seed,runId='2',runAttempt='1',at=AT,stateCommit='d'*40,**{k:d[k] for k in ('codeCommit','dataCommit','sourceDataCommit','mediaCommit','officialSha256','mediaSha256','rightsRegistrySha256')});self.ap=canon(ap);self.files={'release.json':canon(d),'auto-approval.json':self.ap,'review.json':pr};c=self.commit('f1-releases',self.files,self.oldrelease);return c,d
    def verify(self,raw,code):
        if raw!=self.ap or code!=self.code:raise ValueError('fixture signature mismatch')
    def resolve(self,c,**kw):return a.automatic_files(self.repo,c,self.pol,self.pin,self.code,proof_verifier=self.verify,**kw)
    def test_auto_release_and_two_builds(self):
        c,d=self.candidate();f,got=self.resolve(c,expected_baseline=self.seed,expected_run=('2','1'),expected_state='d'*40);self.assertEqual(got,d);self.assertEqual(f,self.resolve(c)[0]);a.stage_site(self.root/'site',f);self.assertEqual((self.root/'site/official.json').read_bytes(),f['official.json']);self.assertEqual(len(json.loads(f['official.json'])['events']),3)
    def test_wrong_policy_or_changed_workflow(self):
        with self.assertRaises(ValueError):a.policy_value(canon(self.pol),'0'*64,self.code)
        env=dict(F1_AUTO_ENABLED='true',F1_AUTO_PROTECTION_CONFIRMED='true',GITHUB_ACTIONS='true',GITHUB_REPOSITORY=a.REPO,GITHUB_REPOSITORY_ID='1473346830',GITHUB_REF=a.BRANCH,GITHUB_SHA=self.code,GITHUB_WORKFLOW_SHA=self.code,GITHUB_WORKFLOW_REF=a.REPO+'/'+a.WORKFLOW+'@'+a.BRANCH,RUNNER_ENVIRONMENT='github-hosted',GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ID='2',GITHUB_RUN_ATTEMPT='1');a.run_context(self.code,env)
        for k in ('GITHUB_WORKFLOW_SHA','F1_AUTO_ENABLED','RUNNER_ENVIRONMENT','GITHUB_REF'):
            with self.assertRaises(ValueError):a.run_context(self.code,dict(env,**{k:'bad'}))
    def test_tamper_evidence_and_signature(self):
        c,_=self.candidate();r=json.loads(self.files['review.json']);r['checks'][0]['compared']=999;bad=self.commit('f1-releases',dict(self.files,**{'review.json':canon(r)}),c)
        with self.assertRaises(ValueError):self.resolve(bad)
        bad_a=json.loads(self.ap);bad_a['reviewSha256']=sha(canon(r));bad=self.commit('f1-releases',dict(self.files,**{'review.json':canon(r),'auto-approval.json':canon(bad_a)}),bad)
        with self.assertRaisesRegex(ValueError,'signature'):self.resolve(bad)
    def test_failed_head_not_baseline(self):
        c,d=self.candidate();old=a.manual_files(self.repo,self.seed)[0];bad=self.commit('f1-releases',{'release.json':b'{}'},c);self.assertNotEqual(bad,self.seed['releaseCommit']);self.assertEqual(a.resolve_entry(self.repo,self.state['current'],self.pol,self.pin,self.code)[0],old)
        with self.assertRaises(ValueError):self.resolve(bad)
    def test_failure_state_and_successful_smoke(self):
        s=a.transition(self.state,None,'attempt','2',AT);s=a.transition(s,'a'*40,'checked','2',AT,status='PASS_SCOPE_ONLY',successful=True);before=s['current']
        for result in ('DEPLOY_FAILED_PASS','MISMATCH_MISMATCH','UNAVAILABLE_PASS'):
            failed=a.transition(s,'b'*40,'failed','2',AT,status=result);self.assertEqual(failed['current'],before);self.assertIsNone(failed['previous'])
        c,d=self.candidate();e=dict(releaseCommit=c,releaseId=d['releaseId'],approvalType='automatic',approvalSha256=sha(self.ap),deployedAt=AT,smokeAt=AT,runId='2');published=a.transition(s,'b'*40,'published','2',AT,entry=e);self.assertEqual(published['previous'],before);self.assertEqual(published['current'],e)
        with patch.object(a,'check',side_effect=ValueError('wrong bytes')):self.assertEqual(a.smoke_result({}),'MISMATCH')
        with patch.object(a,'check',side_effect=OSError('offline')):self.assertEqual(a.smoke_result({}),'UNAVAILABLE')
        with patch.object(a,'check',return_value=None):self.assertEqual(a.smoke_result({}),'PASS')
    def test_durable_state_append_and_replay_rejected(self):
        remote=self.root/'remote.git';subprocess.check_call(['git','init','--bare',str(remote)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);self.s.git('remote','add','origin',str(remote));path=self.root/'state.json';first=a.transition(self.state,None,'attempt','2',AT);a.write_state(path,first)
        with patch.dict(os.environ,{'GITHUB_RUN_ID':'2'}),patch.object(a,'attest',return_value=None):
            h=a.commit_state(self.s,path,self.pol,self.pin,self.code);self.assertEqual(a.remote_head(self.s,a.STATE),h);self.assertEqual(a.load_state(self.s,self.pol,self.pin,self.code),(h,first))
            with self.assertRaises(ValueError):a.commit_state(self.s,path,self.pol,self.pin,self.code)
            checked=a.transition(first,h,'checked','2',AT,status='NO_CHANGE',successful=True);a.write_state(path,checked);next_h=a.commit_state(self.s,path,self.pol,self.pin,self.code);self.assertNotEqual(h,next_h);self.assertEqual(a.load_state(self.s,self.pol,self.pin,self.code),(next_h,checked));self.assertEqual(checked['current'],self.seed)
    def test_real_attestation_required(self):
        c,_=self.candidate()
        with patch.object(a.subprocess,'run',side_effect=FileNotFoundError('gh')):
            with self.assertRaises(FileNotFoundError):a.automatic_files(self.repo,c,self.pol,self.pin,self.code)
if __name__=='__main__':unittest.main()
