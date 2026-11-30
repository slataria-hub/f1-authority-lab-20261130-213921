import copy,sys,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
from validate_data import read
from incremental_review import delta,review

class FixtureClient:
    def __init__(self,rows):self.rows=rows;self.evidence=[]
    def pages(self,path,table,group):
        self.evidence.append({'url':'https://example.invalid/'+path,'sha256':'a'*64,'fixture':True})
        return self.rows[path]

class IncrementalTests(unittest.TestCase):
    def setUp(self):
        self.old=read(ROOT/'examples/synthetic-dataset.json');self.old['datasetStatus']='draft';e=self.old['events'][0];e.update(externalEventId='f1db:race-1',grandPrixKey='f1db:gp');e['status']='scheduled';self.results=e['sessions'][0]['results'];e['sessions'][0].update(status='scheduled',results=[])
        for i,d in enumerate(self.old['drivers']):d.update(givenName='Test',familyName='ab'[i],birthDate='1999-01-01')
        self.new=copy.deepcopy(self.old)
    def event(self,y):
        e=copy.deepcopy(self.old['events'][0]);e.update(id=f'{y}-R01',season=y,date=f'{y}-03-01',externalEventId=f'f1db:race-{y}');e['sessions'][0]['id']=f'{y}-R01-race';return e
    def test_new_seasons_calendar_only(self):
        self.new['events'] += [self.event(2027),self.event(2028)];p=delta(self.old,self.new);self.assertEqual(p['calendarYears'],[2027,2028]);self.assertFalse(p['sessions']);self.assertFalse(p['reviewRequired']);self.assertFalse(p['compatibilityErrors'])
        rows={f'{y}/races':[dict(season=str(y),round='1',date=f'{y}-03-01',raceName='Synthetic Grand Prix',Circuit={'circuitName':'Test Track'})] for y in (2027,2028)}
        r=review(self.old,self.new,FixtureClient(rows));self.assertEqual(r['status'],'PASS_SCOPE_ONLY');self.assertFalse(r['publicationAuthorized']);self.assertEqual(r['independentVerification'],'pending')
    def test_no_change(self):self.assertEqual(review(self.old,self.new,FixtureClient({}))['status'],'NO_SPORTING_CHANGE')
    def test_reschedule(self):
        self.new['events'][0]['date']='2026-01-03';self.assertEqual(delta(self.old,self.new)['calendarYears'],[2026])
    def test_removed_event_blocked(self):
        self.new['events']=[self.event(2027)];r=delta(self.old,self.new);self.assertTrue(r['compatibilityErrors'])
    def test_round_identity_change(self):
        self.new['events'][0]['externalEventId']='f1db:race-2';self.assertTrue(delta(self.old,self.new)['compatibilityErrors'])
    def test_cancelled_requires_review(self):
        self.new['events'][0]['status']='cancelled';self.assertTrue(delta(self.old,self.new)['reviewRequired'])
    def complete(self):
        self.new['events'][0]['status']='completed';self.new['events'][0]['sessions'][0].update(status='final',results=copy.deepcopy(self.results))
        def row(z,i):return dict(Driver={'driverId':'ab'[i],'givenName':'Test','familyName':'ab'[i],'dateOfBirth':'1999-01-01'},Constructor={'constructorId':'team','name':'Test Team'},position=str(z['position']),positionText=str(z['position']),points=str(z['points']),laps=str(z['laps']),grid=str(z['gridPosition']),status='Finished')
        return {'2026/1/results':[dict(season='2026',round='1',date='2026-01-01',raceName='Synthetic Grand Prix',Results=[row(z,i) for i,z in enumerate(self.results)])]}
    def test_race_independent(self):
        r=review(self.old,self.new,FixtureClient(self.complete()));self.assertEqual(r['status'],'PASS_SCOPE_ONLY');self.assertEqual(r['checks'][0]['compared'],2)
    def test_wrong_points_blocked(self):
        rows=self.complete();rows['2026/1/results'][0]['Results'][0]['points']='100';self.assertEqual(review(self.old,self.new,FixtureClient(rows))['status'],'BLOCKED')
    def test_incomplete_source_blocked(self):
        rows=self.complete();rows['2026/1/results'][0]['Results'].pop();self.assertEqual(review(self.old,self.new,FixtureClient(rows))['status'],'BLOCKED')
    def test_unavailable_source_blocked(self):
        self.complete();self.assertEqual(review(self.old,self.new,FixtureClient({}))['status'],'BLOCKED')
    def test_historical_results_blocked(self):
        self.complete();old=copy.deepcopy(self.new);self.new['events'][0]['sessions'][0]['results'][0]['points']=3;self.assertTrue(delta(old,self.new)['reviewRequired'])
    def test_new_driver_and_team_not_confirmed(self):
        d=copy.deepcopy(self.new['drivers'][0]);d['id']='test:c';d['name']='Test c';d['familyName']='c';self.new['drivers'].append(d)
        self.assertTrue(delta(self.old,self.new)['roster']);self.assertEqual(review(self.old,self.new,FixtureClient({}))['status'],'BLOCKED')
    def test_new_2027_2028_entrants_and_rosters(self):
        self.new['events'] += [self.event(2027),self.event(2028)]
        self.new['entrants']=[];rows={}
        for y,letter in ((2027,'c'),(2028,'d')):
            d=copy.deepcopy(self.new['drivers'][0]);d.update(id='test:'+letter,name='Test '+letter,familyName=letter);self.new['drivers'].append(d)
            t=copy.deepcopy(self.new['constructors'][0]);t.update(id='test:team-'+letter,name='Team '+letter);self.new['constructors'].append(t)
            self.new['entrants'].append(dict(id='entrant:test-'+letter,name=t['name'],constructorId=t['id'],season=y,fromRound=1,toRound=1,sourceIds=d['sourceIds']))
            rows[f'{y}/races']=[dict(season=str(y),round='1',date=f'{y}-03-01',raceName='Synthetic Grand Prix',Circuit={'circuitName':'Test Track'})]
            rows[f'{y}/drivers']=[dict(driverId=letter,givenName='Test',familyName=letter,dateOfBirth='1999-01-01')]
            rows[f'{y}/constructors']=rows[f'{y}/1/constructors']=[dict(constructorId='team-'+letter,name=t['name'])]
        rows['2026/drivers']=[];rows['2026/constructors']=[]
        r=review(self.old,self.new,FixtureClient(rows));self.assertEqual(r['status'],'PASS_SCOPE_ONLY',r);self.assertEqual(len(r['plan']['roster']),4);self.assertEqual(len(r['plan']['entrants']),2)
        del rows['2028/1/constructors'];self.assertEqual(review(self.old,self.new,FixtureClient(rows))['status'],'BLOCKED')
    def test_historical_entrant_not_accepted(self):
        self.complete();old=copy.deepcopy(self.new);self.new['entrants']=[dict(id='entrant:test-x',name='Test Team',constructorId='test:team',season=2026,fromRound=1,toRound=1,sourceIds=self.new['constructors'][0]['sourceIds'])]
        self.assertTrue(any('historical entrant' in r for r in delta(old,self.new)['reviewRequired']))
    def test_adjustments_stints_classified_without_independent_evidence(self):
        self.complete();sid=self.new['events'][0]['sessions'][0]['id'];src=self.new['drivers'][0]['sourceIds']
        self.new['adjustments']=[dict(season=2026,afterRound=1,kind='driver',entityId='test:a',pointsDelta=-1,reason='synthetic test',sourceIds=src)]
        self.new['stints']=[dict(sessionId=sid,driverId='test:a',number=1,lapFrom=1,lapTo=5,compound='SOFT',tyreAgeAtStart=0,sourceIds=src)]
        plan=delta(self.old,self.new);self.assertEqual({x['category'] for x in plan['ancillary']},{'new_requires_independent_source'});self.assertEqual(review(self.old,self.new,FixtureClient({}))['status'],'BLOCKED')
        old=copy.deepcopy(self.new);old['adjustments']=[];old['stints']=[];self.assertEqual({x['category'] for x in delta(old,self.new)['ancillary']},{'historical_or_changed'})
    def test_session_identity_change_blocked(self):
        self.new['events'][0]['sessions'][0]['id']='changed-race';self.assertTrue(delta(self.old,self.new)['reviewRequired'])
    def test_qualifying_and_sprint_kind_discovery(self):
        for k in ('qualifying','sprint','sprint_qualifying'):
            ss=copy.deepcopy(self.new['events'][0]['sessions'][0]);ss.update(id='2026-R01-'+k,kind=k,status='final',results=copy.deepcopy(self.results))
            if k in ('qualifying','sprint_qualifying'):
                for z in ss['results']:z.update(points=None,started=None,laps=None,gridPosition=None,qualifyingTimesMs=[80000,None,None])
            self.new['events'][0]['sessions'].append(ss)
        self.new['events'][0]['status']='in_progress';r=delta(self.old,self.new);self.assertEqual({k for _,k in r['sessions']},{'qualifying','sprint','sprint_qualifying'});self.assertEqual(review(self.old,self.new,FixtureClient({}))['status'],'BLOCKED')
if __name__=='__main__':unittest.main()
