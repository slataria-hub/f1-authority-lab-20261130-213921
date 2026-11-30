import copy,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import cloud02_verifier as cv

def sport(x):
    if isinstance(x,dict):return {k:sport(v) for k,v in x.items() if k not in ('sourceIds','sources','datasetStatus')}
    if isinstance(x,list):return [sport(v) for v in x]
    return x

def plan(**kw):
    p={k:[] for k in ('reviewRequired','compatibilityErrors','sessions','standings','fastestLaps','calendarYears','roster','entrants')};p.update(kw);return p

def fixture():
    d={'id':'f1db:kimi-antonelli','givenName':'Andrea Kimi','familyName':'Antonelli','birthDate':'2006-08-25','aliases':[]};t={'id':'f1db:mercedes','name':'Mercedes','aliases':[]}
    r={'driverId':d['id'],'constructorId':t['id'],'position':None,'positionText':'DNF','classified':False,'started':True,'status':'retired','rawStatus':'DNF: Accident','laps':10,'points':0,'gridPosition':1,'timeMs':None,'gapMs':None,'qualifyingTimesMs':None}
    e={'id':'2026-R19','season':2026,'round':19,'sessions':[{'id':'2026-R19-race','kind':'race','status':'final','results':[r]}]};old={'drivers':[d],'constructors':[t],'events':[e]};return old,copy.deepcopy(old)

def jol(**kw):
    r={'Driver':{'driverId':'antonelli','givenName':'Kimi','familyName':'Antonelli','dateOfBirth':'2006-08-25'},'Constructor':{'constructorId':'mercedes','name':'Mercedes'},'position':'1','positionText':'R','status':'Accident','points':'0','laps':'10','grid':'1'};r.update(kw);return r

class Tests(unittest.TestCase):
    def test_raw_only(self):
        a,b=fixture();b['events'][0]['sessions'][0]['results'][0]['rawStatus']='DNF: Suspension';p=plan(reviewRequired=['historical final session 2026-R19-race']);got=cv.classify(a,b,p,sport);self.assertEqual(got[0]['category'],'B');self.assertTrue(got[0]['reliabilityImpact']);self.assertTrue(p['reviewRequired'])
    def test_raw_and_new(self):
        a,b=fixture();b['events'][0]['sessions'][0]['results'][0]['rawStatus']='DNF: Suspension';got=cv.classify(a,b,plan(reviewRequired=['historical final session 2026-R19-race'],sessions=[('2026-R22','race')]),sport);self.assertEqual({x['category'] for x in got},{'A','B'})
    def test_dns_dsq(self):
        for status in ('dns','dsq'):
            a,b=fixture();b['events'][0]['sessions'][0]['results'][0].update(status=status,rawStatus=status.upper());self.assertEqual(cv.classify(a,b,plan(),sport)[0]['category'],'C')
    def test_historical_points(self):
        a,b=fixture();b['events'][0]['sessions'][0]['results'][0]['points']=1;self.assertEqual(cv.classify(a,b,plan(),sport)[0]['category'],'C')
    def test_classification_standings(self):
        a,b=fixture();b['events'][0]['sessions'][0]['results'][0].update(position=1,classified=True);x=cv.classify(a,b,plan(reviewRequired=['historical standings (2026, 19, drivers)']),sport);self.assertEqual([z['category'] for z in x],['C','C'])
    def test_confirmed_alias(self):
        a,b=fixture();cw=cv.Crosswalk(a,b);self.assertEqual(cw.driver(jol()),'f1db:kimi-antonelli');self.assertEqual(cw.team(jol(),2026,'f1db:kimi-antonelli'),'f1db:mercedes')
    def test_ambiguous_alias(self):
        a,b=fixture();b['drivers'].append(dict(b['drivers'][0],id='f1db:other',givenName='Kimi'))
        with self.assertRaisesRegex(cv.ReviewError,'DRIVER_ALIAS_CONFLICT'):cv.Crosswalk(a,b).driver(jol())
    def q(self):
        a,b=fixture();e=b['events'][0];s=e['sessions'][0];s['kind']='qualifying';s['id']='2026-R19-qualifying';s['results'][0].update(position=1,classified=True,status='finished',qualifyingTimesMs=[80000,81000,82000]);return a,b,e,s
    def test_missing_q(self):
        a,b,e,s=self.q();f=[]
        with self.assertRaises(cv.ReviewError):cv.compare_session(e,s,[jol(positionText='1')],cv.Crosswalk(a,b),f)
        self.assertEqual(sum(x['code']=='FIELD_MISSING' for x in f),3)
    def test_real_q_mismatch(self):
        a,b,e,s=self.q();f=[]
        with self.assertRaises(cv.ReviewError):cv.compare_session(e,s,[jol(positionText='1',Q1='1:20.001',Q2='1:21.000',Q3='1:22.000')],cv.Crosswalk(a,b),f)
        self.assertEqual([x['code'] for x in f if x['code']!='NOT_REPRESENTED'],['FIELD_MISMATCH'])
    def test_no_change(self):
        a,b=fixture();self.assertEqual(cv.classify(a,b,plan(),sport),[]);self.assertEqual(cv.safe_summary({'status':'NO_SPORTING_CHANGE'})['status'],'NO_SPORTING_CHANGE')
    def test_exact_delta_contract(self):
        a,b=fixture();b['events'][0]['sessions'][0]['results'][0]['rawStatus']='DNF: Suspension';p=plan(reviewRequired=['historical final session 2026-R19-race'],sessions=[('2026-R22','qualifying'),('2026-R22','race')],standings=[(2026,22,'drivers'),(2026,22,'constructors')],fastestLaps=['2026-R22-race']);out=cv.classify(a,b,p,sport);self.assertEqual(sum(x['category']=='A' for x in out),5);self.assertEqual(sum(x['category']=='B' for x in out),1)
    def test_retired_ordinal_and_classified_dnf(self):
        a,b=fixture();e=b['events'][0];s=e['sessions'][0];self.assertEqual(cv.compare_session(e,s,[jol()],cv.Crosswalk(a,b),[]),1);s['results'][0].update(position=1,classified=True);self.assertEqual(cv.compare_session(e,s,[jol(positionText='1')],cv.Crosswalk(a,b),[]),1)
    def test_grid_points_laps_and_status(self):
        a,b=fixture();e=b['events'][0];s=e['sessions'][0];f=[]
        with self.assertRaises(cv.ReviewError):cv.compare_session(e,s,[jol(points='1',laps='9',grid='2',status='Disqualified')],cv.Crosswalk(a,b),f)
        self.assertEqual({x['field'] for x in f if x['code']!='NOT_REPRESENTED'},{'points','laps','gridPosition','status','rawStatus'})
    def test_no_unsafe_public_logs(self):
        e={'status':'BLOCKED','checks':[{'status':'BLOCKED','code':'FIELD_MISSING','reason':'SECRET'}],'fieldFindings':[{'entity':'SECRET','code':'FIELD_MISSING'}],'changeClassification':[{'category':'B','old':'SECRET'}]};self.assertNotIn('SECRET',str(cv.safe_summary(e)))
    def test_duplicate_standings(self):
        a,b=fixture();x=copy.deepcopy(b['drivers'][0]);x.update(id='f1db:another',givenName='Another',familyName='Driver');b['drivers'].append(x);rows=[jol(position='1',points='2',wins='0'),jol(Driver={'driverId':'another','givenName':'Another','familyName':'Driver','dateOfBirth':'2006-08-25'},position='1',points='1',wins='0')];expected=[{'entityId':'f1db:kimi-antonelli','position':1,'points':2,'wins':0},{'entityId':'f1db:another','position':1,'points':1,'wins':0}];f=[]
        with self.assertRaises(cv.ReviewError):cv.compare_standings(2026,22,'drivers',expected,rows,cv.Crosswalk(a,b),f)
        self.assertIn('STANDING_ORDER_INVALID',[x['code'] for x in f])
    def test_wrong_team_season(self):
        a,b=fixture();b['constructors'].append({'id':'f1db:racing-bulls','name':'Racing Bulls'});cw=cv.Crosswalk(a,b)
        with self.assertRaisesRegex(cv.ReviewError,'TEAM_SEASON_UNCONFIRMED'):cw.team(jol(Constructor={'constructorId':'rb','name':'RB F1 Team'}),2026,'f1db:kimi-antonelli')
    def test_sainz_and_rb_exact(self):
        a,b=fixture();d=b['drivers'][0];d.update(id='f1db:carlos-sainz-jr',givenName='Carlos',familyName='Sainz Jr.',birthDate='1994-09-01');b['constructors'][0].update(id='f1db:racing-bulls',name='Racing Bulls');r=b['events'][0]['sessions'][0]['results'][0];r.update(driverId=d['id'],constructorId=b['constructors'][0]['id']);cw=cv.Crosswalk(b,b);row=jol(Driver={'driverId':'sainz','givenName':'Carlos','familyName':'Sainz','dateOfBirth':'1994-09-01'},Constructor={'constructorId':'rb','name':'RB F1 Team'});self.assertEqual(cw.driver(row),d['id']);self.assertEqual(cw.team(row,2026,d['id']),'f1db:racing-bulls')
if __name__=='__main__':unittest.main()
