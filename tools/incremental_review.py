"""Conservative incremental comparison. No independent approval or public writes.
Jolpica is consulted only for changed calendar/session/standings records.
Unsupported/missing/mismatched evidence stays BLOCKED, never filled from F1DB.
"""
import collections
import hashlib
import json
import re
import time
from decimal import Decimal
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from compare_sources import norm, key
from check_update import check_update
from fetch_f1db import retry
from activate_update import json_bytes, parse
import cloud02_verifier as cv

BASE = 'https://api.jolpi.ca/ergast/f1/'
KINDS = {'race':('results','Results'), 'qualifying':('qualifying','QualifyingResults'), 'sprint':('sprint','SprintResults')}

def sporting(x):
    if isinstance(x, dict):
        return {k:sporting(v) for k,v in x.items() if k not in ('sourceIds','sources','datasetStatus')}
    if isinstance(x, list): return [sporting(v) for v in x]
    return x

def delta(old,new):
    """Existing final records are immutable for automatic authorization. No guess on ID changes."""
    errors=check_update(old,new)
    review=[]; calendar=set(); sessions=[]; standings=[]; laps=[]; roster=[]; entrant_checks=[]; ancillary=[]
    a={e['id']:e for e in old['events']};b={e['id']:e for e in new['events']}
    old_final={(e['season'],e['round']) for e in a.values() if e['status']=='completed' or any(s['status']=='final' for s in e['sessions'])}
    last_final=max(old_final,default=(0,0))
    last_completed=max(((e['season'],e['round']) for e in a.values() if e['status']=='completed'),default=(0,0))
    for eid,e in b.items():
        prev=a.get(eid); meta={k:v for k,v in e.items() if k not in ('sessions','sourceIds','status')}
        oldmeta={k:v for k,v in prev.items() if k not in ('sessions','sourceIds','status')} if prev else None
        if not prev or meta!=oldmeta:
            calendar.add(e['season'])
            if not prev and (e['season'],e['round'])<=last_final:review.append('new historical event '+eid)
            if prev and (prev['status']=='completed' or any(s['status']=='final' for s in prev['sessions'])): review.append('historical calendar '+eid)
        if prev and prev['status']!=e['status'] and e['status'] in ('unknown','cancelled'): review.append('calendar status requires review '+eid)
        if not prev and e['status'] in ('unknown','cancelled'): review.append('new unknown/cancelled event '+eid)
        ps={s['kind']:s for s in prev['sessions']} if prev else {}
        for s in e['sessions']:
            p=ps.get(s['kind'])
            if p and p['id']!=s['id']:review.append('session identity changed '+s['id']);continue
            if p is not None and sporting(p)==sporting(s):continue
            if p and p['status']=='final':review.append('historical final session '+s['id']);continue
            if s['status']=='final':
                if prev and prev['status']=='completed':review.append('new final historical session '+s['id'])
                else:sessions.append((eid,s['kind']))
            elif s['status'] in ('provisional','partial','pending_results','cancelled') or s['results']:review.append('incomplete or cancelled session '+s['id'])
            elif p and sporting(p)!=sporting(s):calendar.add(e['season'])
    for k in ('drivers','constructors','circuits'):
        oldrows={x['id']:x for x in old[k]}; newrows={x['id']:x for x in new[k]}
        for ident,x in oldrows.items():
            if ident in newrows and sporting(x)!=sporting(newrows[ident]):review.append('registry change '+k+' '+ident)
        # New entries may be confirmed by changed results; unmatched identities must be reviewed.
        linked=set()
        if k=='circuits':linked={e['circuitId'] for e in b.values() if e['season'] in calendar}
        else:
            field='driverId' if k=='drivers' else 'constructorId'
            linked={r[field] for eid,kind in sessions for ss in b[eid]['sessions'] if ss['kind']==kind for r in ss['results']}
        if k in ('drivers','constructors'):
            linked.update(r['entityId'] for snap in new['standings'] if (snap['season'],snap['afterRound'])>last_completed and snap['kind']==k for r in snap['rows'])
            # A roster-only identity can be accepted only with actual independent season evidence.
            # Calendar years may be future or the latest ongoing season, never historical backfill.
            years=sorted({e['season'] for e in b.values() if (e['season'],e['round'])>last_completed})
            for ident in sorted(newrows.keys()-oldrows.keys()-linked):
                if years:roster.append((k,ident,years))
                else:review.append('new identity without independent season '+k+' '+ident)
        else:
            for ident in newrows.keys()-oldrows.keys()-linked:review.append('new identity without changed calendar '+k+' '+ident)
    def snapshots(d):return {(x['season'],x['afterRound'],x['kind']):x for x in d['standings']}
    s0,s1=snapshots(old),snapshots(new)
    for k,v in s1.items():
        if k in s0 and sporting(s0[k])!=sporting(v):review.append('historical standings '+str(k))
        elif k not in s0:
            if k[:2]<=last_completed:review.append('new historical standings '+str(k))
            else:standings.append(k)
    a0={x['sessionId']:x for x in old['fastestLaps']};a1={x['sessionId']:x for x in new['fastestLaps']}
    for k,v in a0.items():
        if k not in a1 or sporting(v)!=sporting(a1[k]):review.append('historical fastest lap '+k)
    for k in a1.keys()-a0.keys():
        eid=k.removesuffix('-race')
        if eid not in b or (b[eid]['season'],b[eid]['round'])<=last_completed:review.append('new historical fastest lap '+k)
        else:laps.append(k)
    # Entrant identity/period must be independently corroborated. Never change an old entrant.
    oe={r['id']:r for r in old.get('entrants',[])};ne={r['id']:r for r in new.get('entrants',[])}
    for k,v in oe.items():
        if k not in ne or sporting(v)!=sporting(ne[k]):review.append('historical/changed entrant '+k)
    for k in sorted(ne.keys()-oe.keys()):
        v=ne[k];span=[(v['season'],rd) for rd in range(v['fromRound'],v['toRound']+1)]
        if any(x<=last_completed for x in span):review.append('historical entrant '+k)
        else:entrant_checks.append(k)
    # No independent adjustment or tyre/stint feed in this release. Classify, do not waive.
    for group,fields in [('adjustments',('season','afterRound','kind','entityId','pointsDelta')),('stints',('sessionId','driverId','number'))]:
        left={tuple(r[f] for f in fields):r for r in old.get(group,[])};right={tuple(r[f] for f in fields):r for r in new.get(group,[])}
        for k in sorted(left.keys()|right.keys(),key=str):
            if k in left and k in right and sporting(left[k])==sporting(right[k]):continue
            row=right.get(k) or left[k];e=b.get(row.get('sessionId','').rsplit('-',1)[0])
            slot=(row['season'],row['afterRound'] or 0) if group=='adjustments' else (e['season'],e['round']) if e else (0,0)
            category='historical_or_changed' if k in left or slot<=last_final else 'new_requires_independent_source'
            ancillary.append({'group':group,'key':list(k),'category':category})
            review.append(group+' '+category+' '+str(k))
    for k in set(old)|set(new):
        if k not in {'schemaVersion','datasetStatus','sources','drivers','constructors','circuits','events','standings','adjustments','entrants','fastestLaps','stints'} and sporting(old.get(k))!=sporting(new.get(k)):review.append('unsupported field '+k)
    if old['schemaVersion']!=new['schemaVersion']:review.append('schema version change')
    return {'compatibilityErrors':errors,'reviewRequired':sorted(review),'calendarYears':sorted(calendar),'sessions':sorted(sessions),'standings':sorted(standings),'fastestLaps':sorted(laps),'roster':roster,'entrants':entrant_checks,'ancillary':ancillary}

class Jolpica:
    def __init__(self):self.evidence=[];self.cache={};self.unavailable=False;self.requests=0
    def pages(self,path,table,group):
        # Public endpoint, no GitHub token, no redirects to a different origin.
        if not re.fullmatch(r'\d{4}(?:/\d{1,2})?/(?:races|results|qualifying|sprint|driverstandings|constructorstandings|drivers|constructors)',path):raise ValueError('invalid independent endpoint')
        if path in self.cache:return self.cache[path]
        if self.unavailable:raise ValueError('independent source unavailable in this run')
        out=[];offset=0;total=None
        for _ in range(20):
            url=BASE+path+'/?'+urlencode({'limit':100,'offset':offset})
            def get():
                with urlopen(Request(url,headers={'User-Agent':'F1Analytics-independent-review/1.0','Accept':'application/json'}),timeout=25) as f:
                    if not f.geturl().startswith(BASE):raise ValueError('unexpected independent redirect')
                    raw=f.read(4*1024*1024+1)
                if len(raw)>4*1024*1024:raise ValueError('independent response too large')
                return raw
            if self.requests>=45:raise ValueError('independent request budget exhausted')
            self.requests+=1
            try:raw=retry(get,attempts=2)
            except (HTTPError,URLError,TimeoutError,ConnectionError):
                self.unavailable=True;raise
            doc=parse(raw)['MRData'];n=int(doc['total'])
            if n<0 or n>2000 or int(doc['offset'])!=offset or (total is not None and total!=n):raise ValueError('unstable pagination')
            total=n;rows=doc[table][group]
            if not isinstance(rows,list):raise ValueError('invalid independent records')
            self.evidence.append({'url':url,'sha256':hashlib.sha256(raw).hexdigest(),'total':n,'offset':offset})
            # Calendar rows count as rows; session & standings endpoints paginate nested entries.
            if path.endswith(('/races','/drivers','/constructors')):count=len(rows)
            else:
                field={'results':'Results','qualifying':'QualifyingResults','sprint':'SprintResults','driverstandings':'DriverStandings','constructorstandings':'ConstructorStandings'}[path.rsplit('/',1)[1]]
                count=sum(len(r[field]) for r in rows)
            out.extend(rows);offset+=count
            if offset==total:break
            if count==0 or offset>total:raise ValueError('incomplete independent pagination')
            time.sleep(0.35)
        else:raise ValueError('independent page limit exceeded')
        self.cache[path]=out;return out

def millis(s):
    if not s:return None
    parts=s.split(':');return int(sum(Decimal(x)*60**(len(parts)-1-i) for i,x in enumerate(parts))*1000)

def review(old,new,client=None,*,diagnostics=False):
    plan=delta(old,new);client=client or Jolpica();issues=list(plan['reviewRequired'])+list(plan['compatibilityErrors']);checks=[]
    cw=cv.Crosswalk(old,new); field_findings=[]
    def driver(r):return cw.driver(r)
    def team(r):return cw.team(r)
    def check(label,fn):
        try:
            count=fn();checks.append({'target':label,'status':'PASS','compared':count})
        except Exception as exc:
            if isinstance(exc,cv.ReviewError):code=exc.code
            elif isinstance(exc,(HTTPError,URLError,TimeoutError,ConnectionError)):code='SOURCE_UNAVAILABLE'
            elif isinstance(exc,ValueError) and str(exc).startswith('OFFLINE_CACHE_'):code='SOURCE_UNAVAILABLE'
            elif isinstance(exc,ValueError) and str(exc)=='independent session endpoint unavailable':code='UNSUPPORTED_CHECK'
            elif isinstance(exc,ValueError) and str(exc).endswith(' mismatch'):code='FIELD_MISMATCH'
            elif isinstance(exc,(KeyError,TypeError)):code='SOURCE_INVALID'
            else:code='CHECK_FAILED'
            checks.append({'target':label,'status':'BLOCKED','code':code,'reason':code})
    def eq(a,b,label):
        if a!=b:raise ValueError(label+' mismatch')
    events={e['id']:e for e in new['events']};snap={(s['season'],s['afterRound'],s['kind']):s for s in new['standings']};fast={x['sessionId']:x for x in new['fastestLaps']}
    def calendar(year):
        rows=client.pages(f'{year}/races','RaceTable','Races');expected=[e for e in events.values() if e['season']==year];by={int(r['round']):r for r in rows}
        eq(len(by),len(rows),'calendar duplicates');eq(set(by),{e['round'] for e in expected},'calendar round coverage')
        for e in expected:
            r=by[e['round']];eq(r['season'],str(year),'season');eq(r['date'],e['date'],'race date');eq(norm(r['raceName']),norm(e['name']),'race name')
            c=next(x for x in new['circuits'] if x['id']==e['circuitId']);eq(norm(r['Circuit']['circuitName']),norm(c['name']),'circuit name')
        return len(expected)
    def session(eid,kind):
        if kind not in KINDS:raise ValueError('independent session endpoint unavailable')
        e=events[eid];ss=next(x for x in e['sessions'] if x['kind']==kind);endpoint,field=KINDS[kind];rr=client.pages(f"{e['season']}/{e['round']}/{endpoint}",'RaceTable','Races');rows=[]
        for r in rr:
            eq(r['season'],str(e['season']),'season');eq(int(r['round']),e['round'],'round');eq(r['date'],e['date'],'date');eq(norm(r['raceName']),norm(e['name']),'race name');rows.extend(r[field])
        return cv.compare_session(e,ss,rows,cw,field_findings)
    def standing(y,rd,k):
        endpoint='driverstandings' if k=='drivers' else 'constructorstandings';field='DriverStandings' if k=='drivers' else 'ConstructorStandings';rows=[]
        for r in client.pages(f'{y}/{rd}/{endpoint}','StandingsTable','StandingsLists'):
            eq(str(y),r['season'],'season');eq(rd,int(r['round']),'round');rows.extend(r[field])
        return cv.compare_standings(y,rd,k,snap[y,rd,k]['rows'],rows,cw,field_findings)
    def season_roster(kind,year):
        table,group=('DriverTable','Drivers') if kind=='drivers' else ('ConstructorTable','Constructors')
        rows=client.pages(f'{year}/{kind}',table,group)
        fn=driver if kind=='drivers' else lambda r:cw.team(r,year,roster=True)
        ids=[fn({'Driver' if kind=='drivers' else 'Constructor':r}) for r in rows]
        eq(len(set(ids)),len(ids),'roster duplicates');return set(ids)
    def roster(kind,ident,years):
        # Missing independent roster is not proof of a new identity. Require at least one exact match.
        for y in years:
            if ident in season_roster(kind,y):return 1
        raise ValueError('new identity absent from independent rosters')
    def entrant(ident):
        v=next(x for x in new.get('entrants',[]) if x['id']==ident)
        constructor=next(x for x in new['constructors'] if x['id']==v['constructorId'])
        eq(norm(v['name']),norm(constructor['name']),'entrant name not independently verifiable')
        # Per-round constructor listing independently checks the exact represented interval.
        for rd in range(v['fromRound'],v['toRound']+1):
            rr=client.pages(f"{v['season']}/{rd}/constructors",'ConstructorTable','Constructors')
            ids=[cw.team({'Constructor':r},v['season'],roster=True) for r in rr]
            eq(len(ids),len(set(ids)),'entrant coverage duplicates')
            if v['constructorId'] not in ids:raise ValueError('entrant not confirmed for round')
        return v['toRound']-v['fromRound']+1
    def lap(sid):
        eid=sid.removesuffix('-race');e=events[eid];rr=client.pages(f"{e['season']}/{e['round']}/results",'RaceTable','Races');rows=[]
        for r in rr:
            eq(r['season'],str(e['season']),'season');eq(int(r['round']),e['round'],'round');eq(r['date'],e['date'],'date');eq(norm(r['raceName']),norm(e['name']),'race name');rows.extend(r['Results'])
        return cv.compare_fastest(e,fast[sid],rows,cw,field_findings)
    for y in plan['calendarYears']:check('calendar '+str(y),lambda y=y:calendar(y))
    for eid,k in plan['sessions']:check(eid+' '+k,lambda eid=eid,k=k:session(eid,k))
    for y,r,k in plan['standings']:check(f'{y}/{r}/{k}',lambda y=y,r=r,k=k:standing(y,r,k))
    for sid in plan['fastestLaps']:check(sid+' fastest',lambda sid=sid:lap(sid))
    for kind,ident,years in plan['roster']:check('roster '+kind+' '+ident,lambda kind=kind,ident=ident,years=years:roster(kind,ident,years))
    for ident in plan['entrants']:check('entrant '+ident,lambda ident=ident:entrant(ident))
    if issues or any(c['status']!='PASS' for c in checks):status='BLOCKED'
    elif not checks:status='NO_SPORTING_CHANGE' if sporting(old)==sporting(new) else 'BLOCKED'
    else:status='PASS_SCOPE_ONLY'
    result=dict(status=status,plan=plan,checks=checks,evidence=client.evidence,publicationAuthorized=False,independentVerification='pending',scope='new/changed records only; external approval still required')
    changes=cv.classify(old,new,plan,sporting)
    result['diagnostics']=cv.safe_summary(dict(result,fieldFindings=field_findings,changeClassification=changes))
    if diagnostics:
        result.update(fieldFindings=field_findings,changeClassification=changes,crosswalkDiagnostics=cw.issues,aliasVersion=cv.VERSION)
    return result
