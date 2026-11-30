"""Targeted recovery guards; pure/fixture only. Actual signature transport in lab."""
import copy,json,sys,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import r054a_generation as g
import r054d_recovery as r
from datetime import datetime
AT='2026-11-30T00:00:00+00:00';LATER='2026-11-30T00:01:00+00:00';HEAD='1'*40;PIN='2'*64;CODE='3'*40

def canon(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def state(event='checked',status='MANUAL_CANDIDATE'):
    return dict(version=1,parent='4'*40,policySha256=PIN,trustedCommit=CODE,event=event,runId='12',at=AT,lastAttempt={'at':AT,'runId':'12','status':status},lastSuccessfulCheck=AT,current={'releaseCommit':'5'*40,'releaseId':'6'*64},previous={'releaseCommit':'7'*40,'releaseId':'8'*64})
class Tests(unittest.TestCase):
    def setUp(self):
        self.core=SimpleNamespace(canon=canon,parse_json=json.loads,p=SimpleNamespace(validate_time=lambda x:datetime.fromisoformat(x)),resolve_entry=Mock(),check=Mock());p=patch.object(g,'core',return_value=self.core);p.start();self.addCleanup(p.stop)
    def test_pending_candidates(self):
        for v in r.PENDING:self.assertTrue(r.unresolved(state(status=v)));self.assertRaises(ValueError,r.require_quiescent,state(status=v))
        for v in ('DRAFT_REVIEW_REQUIRED','CANDIDATE_BLOCKED_NO_RELEASE','NO_CHANGE','F1DB_NO_CHANGE_OPERATIONAL_DISABLED'):self.assertFalse(r.unresolved(state(status=v)))
    def test_started_or_recovering(self):
        for e in ('attempt','recovering'):self.assertTrue(r.unresolved(state(e,'STARTED')))
    def test_failed_live_unknown(self):
        for status in ('MISMATCH_MISMATCH','DEPLOY_FAILED_MISMATCH','UNAVAILABLE_UNAVAILABLE'):self.assertTrue(r.unresolved(state('failed',status)))
        self.assertFalse(r.unresolved(state('failed','DEPLOY_FAILED_PASS')))
    def test_recovery_preserves_current_previous_sport_check(self):
        old=state();n=r.start(old,HEAD,'13',LATER);self.assertEqual(n['event'],'recovering');final=r.finish(n,'9'*40,'13',LATER);self.assertEqual(final['event'],'recovered');self.assertFalse(r.unresolved(final))
        for k in ('current','previous','lastSuccessfulCheck','policySha256','trustedCommit'):self.assertEqual(final[k],old[k])
    def test_no_replay_or_quiescent_recovery(self):
        for args in [(state(),'12',LATER),(state(),'13','2026-11-29T00:00:00+00:00'),(state(status='NO_CHANGE'),'13',LATER)]:self.assertRaises(ValueError,r.start,args[0],HEAD,args[1],args[2])
    def test_recovery_restart_preserves_target(self):
        first=r.start(state(),HEAD,'13',LATER);second=r.start(first,'9'*40,'14',LATER);self.assertEqual(first['current'],second['current']);self.assertRaises(ValueError,r.finish,second,HEAD,'13',LATER)
    def test_exact_intent(self):
        s=state();doc=r.intent(HEAD,canon(s),s,PIN,CODE);pol={'version':2,'interruptedRecovery':r.RECOVERY_POLICY};env={'F1_R054D_RECOVER':'true','F1_AUTO_ENABLED':'false','GITHUB_EVENT_NAME':'workflow_dispatch','GITHUB_RUN_ATTEMPT':'1','F1_R054D_RECOVERY_INTENT_SHA256':g.sha(canon(doc))};r.require_owner(doc,pol,env)
        for k,v in [('stateCommit','a'*40),('restoreExactly',{}),('policySha256','b'*64),('stateSha256','c'*64)]:self.assertRaises(ValueError,r.require_owner,dict(doc,**{k:v}),pol,env)
        self.assertRaises(ValueError,r.require_owner,doc,pol,dict(env,F1_AUTO_ENABLED='true'));self.assertRaises(ValueError,r.require_owner,doc,pol,dict(env,F1_R054C_ROLLBACK='true'))
    def test_confirm_requires_exact_http(self):
        old=state();n=r.start(old,HEAD,'13',LATER);out=Mock();self.core.check.side_effect=ValueError('bad bytes')
        with patch.object(r,'verified_recovering',return_value=({},{})),patch.dict('os.environ',{'GITHUB_RUN_ID':'13'}),self.assertRaises(ValueError):r.confirm(Mock(),out,{},PIN,CODE,'9'*40,n)
        self.core.check.assert_called_once()
    def test_wrong_state_signature_never_resolves(self):
        with patch.object(r.c,'read_state',side_effect=ValueError('bad signature')),self.assertRaises(ValueError):r.verified_prior(Mock(),HEAD,state(),{},PIN,CODE)
        self.core.resolve_entry.assert_not_called()
if __name__=='__main__':unittest.main()
