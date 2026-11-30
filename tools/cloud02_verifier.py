"""Conservative crosswalk and field-level evidence, CLOUD-02B candidate.
No external payload is emitted by safe_summary. No authorization or policy change.
"""
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import re, unicodedata
VERSION=2
DRIVER_ALIASES={
 'antonelli':('f1db:kimi-antonelli',{'kimi','andreakimi'},{'antonelli'},'2006-08-25'),
 'sainz':('f1db:carlos-sainz-jr',{'carlos'},{'sainz','sainzjr','sainzvazquezdecastro'},'1994-09-01'),
}
# Each period is explicit, inclusive; extend only with reviewed evidence, not future guesses.
# 2026 entries corroborated by FIA Qatar entry list and the canonical F1DB constructor registry.
TEAM_ALIASES={
 'rb':[(2025,2026,'f1db:racing-bulls',{'rb','racingbulls','rbf1team','racingbullsf1team','visacashappracingbulls','visacashappracingbullsf1team'})],
 'haas':[(2026,2026,'f1db:haas',{'haas','haasf1team','tgrhaasf1team'})],
 'red_bull':[(2026,2026,'f1db:red-bull',{'redbull','redbullracing','oracleredbullracing'})],
 'alpine':[(2026,2026,'f1db:alpine',{'alpine','alpinef1team','bwtalpinef1team','alpinemercedes'})],
 'cadillac':[(2026,2026,'f1db:cadillac',{'cadillac','cadillacf1team','cadillacformula1team','cadillacferrari'})],
}
def team_rule(ext,year):
    rules=[(tid,names) for lo,hi,tid,names in TEAM_ALIASES.get(ext,[]) if year is not None and lo<=year<=hi]
    if len(rules)>1:raise ReviewError('TEAM_CROSSWALK_AMBIGUOUS')
    return rules[0] if rules else None

CODES={'DRIVER_CROSSWALK_MISSING','DRIVER_CROSSWALK_AMBIGUOUS','DRIVER_ALIAS_CONFLICT','TEAM_CROSSWALK_MISSING','TEAM_CROSSWALK_AMBIGUOUS','TEAM_ALIAS_CONFLICT','TEAM_SEASON_UNCONFIRMED','TEAM_MEMBERSHIP_MISMATCH','DUPLICATE_IDENTITY','COVERAGE_MISMATCH','FIELD_MISSING','FIELD_UNCONFIRMED','FIELD_MISMATCH','CANDIDATE_FIELD_MISSING','SOURCE_UNAVAILABLE','SOURCE_INVALID','EXCEPTIONAL_CLASSIFICATION','STANDING_ORDER_INVALID','POLICY_REVIEW_REQUIRED','COMPATIBILITY_ERROR','UNSUPPORTED_CHECK','CHECK_FAILED'}
BLOCKING={'FIELD_MISSING','FIELD_UNCONFIRMED','FIELD_MISMATCH','CANDIDATE_FIELD_MISSING','EXCEPTIONAL_CLASSIFICATION','STANDING_ORDER_INVALID'}
class ReviewError(ValueError):
    def __init__(self,code):self.code=code;super().__init__(code)
def norm(v):return ''.join(c for c in unicodedata.normalize('NFKD',str(v or '').casefold()) if c.isalnum())
def names(row):return norm(row.get('givenName')),norm(row.get('familyName'))
def aliases(row,ext):return any(str(a.get('provider','')).casefold() in ('jolpica','ergast') and a.get('externalId')==ext for a in row.get('aliases',[]))
def external_key(row):return norm(row['id'].split(':',1)[-1])
class Crosswalk:
    def __init__(self,old,new):
        self.drivers=new['drivers'];self.teams=new['constructors'];self.season_teams=defaultdict(set);self.pairs=defaultdict(set);self.prior_pairs=defaultdict(set)
        for dataset,prior in ((old,True),(new,False)):
            for e in dataset['events']:
                for s in e['sessions']:
                    if s['status']!='final' or s['kind'] not in ('qualifying','race','sprint'):continue
                    for r in s['results']:
                        y=e['season'];tid=r['constructorId'];did=r['driverId'];self.season_teams[y].add(tid);self.pairs[y,did].add(tid)
                        if prior:self.prior_pairs[y,did].add(tid)
        self.issues=[]
    def driver(self,r):
        d=r['Driver'];ext=d.get('driverId');dob=d.get('dateOfBirth');n=names(d)
        if not ext or not dob or not all(n):raise ReviewError('DRIVER_CROSSWALK_MISSING')
        exact={x['id'] for x in self.drivers if x.get('birthDate')==dob and names(x)==n}
        bound={x['id'] for x in self.drivers if aliases(x,ext) or external_key(x)==norm(ext)}
        rule=DRIVER_ALIASES.get(ext)
        if rule:
            did,g,f,birth=rule
            ok=[x for x in self.drivers if x['id']==did and x.get('birthDate')==birth and names(x)[0] in g and names(x)[1] in f]
            if dob!=birth or n[0] not in g or n[1] not in f or len(ok)!=1 or exact-{did} or bound-{did}:raise ReviewError('DRIVER_ALIAS_CONFLICT')
            return did
        if len(exact)>1:raise ReviewError('DRIVER_CROSSWALK_AMBIGUOUS')
        if not exact:raise ReviewError('DRIVER_CROSSWALK_MISSING')
        if bound-exact:raise ReviewError('DRIVER_ALIAS_CONFLICT')
        return next(iter(exact))
    def team(self,r,year=None,did=None,*,roster=False):
        t=r['Constructor'];ext=t.get('constructorId');name=norm(t.get('name'))
        if not ext or not name:raise ReviewError('TEAM_CROSSWALK_MISSING')
        exact={x['id'] for x in self.teams if norm(x.get('name'))==name}
        bound={x['id'] for x in self.teams if aliases(x,ext) or external_key(x)==norm(ext)}
        # Historical RB can be a different canonical entity. Scope aliases to verified season.
        active=self.season_teams[year] if year is not None else set()
        if active and not roster:
            exact &= active;bound &= active
        rule=team_rule(ext,year)
        if rule:
            tid,allowed=rule
            ok=[x for x in self.teams if x['id']==tid and norm(x.get('name')) in allowed]
            if name not in allowed or len(ok)!=1 or exact-{tid} or bound-{tid}:raise ReviewError('TEAM_ALIAS_CONFLICT')
        else:
            # Exact normalized name and no contradictory external-ID binding.
            if len(exact)>1:raise ReviewError('TEAM_CROSSWALK_AMBIGUOUS')
            if not exact:raise ReviewError('TEAM_CROSSWALK_MISSING')
            tid=next(iter(exact))
            if bound-{tid}:raise ReviewError('TEAM_ALIAS_CONFLICT')
        if year is not None and not roster:
            if tid not in self.season_teams[year]:raise ReviewError('TEAM_SEASON_UNCONFIRMED')
            if did is not None and tid not in self.pairs[year,did]:raise ReviewError('TEAM_MEMBERSHIP_MISMATCH')
            # Alias for an existing driver must have consistent prior membership, or the change needs review.
            if rule and did is not None and self.prior_pairs[year,did] and tid not in self.prior_pairs[year,did]:raise ReviewError('TEAM_MEMBERSHIP_MISMATCH')
        return tid
    def scan(self,rows,year,kind):
        """Exhaustive per-record diagnostic, including old crosswalk failures, never fuzzy matching."""
        out=[];mapped=[]
        for r in rows:
            rec={};did=None
            if 'Driver' in r:
                d=r['Driver'];rec['driverExternalId']=d.get('driverId');rec['observedDriverName']=[d.get('givenName'),d.get('familyName')];rec['legacyDriverCandidates']=[x['id'] for x in self.drivers if x.get('birthDate')==d.get('dateOfBirth') and norm((x.get('givenName') or '')+' '+(x.get('familyName') or ''))==norm((d.get('givenName') or '')+' '+(d.get('familyName') or ''))]
                try:did=self.driver(r);rec['driverId']=did
                except ReviewError as e:rec['driverCode']=e.code
            if 'Constructor' in r:
                t=r['Constructor'];rec['teamExternalId']=t.get('constructorId');rec['observedTeamName']=t.get('name');rec['legacyTeamCandidates']=[x['id'] for x in self.teams if norm(x.get('name'))==norm(t.get('name'))]
                try:rec['constructorId']=self.team(r,year,did)
                except ReviewError as e:rec['teamCode']=e.code
            rec['target']=kind;out.append(rec);mapped.append((rec,r))
        self.issues.extend(out);return mapped

def millis(v):
    if v in (None,''):return None
    if not isinstance(v,str) or not re.fullmatch(r'\+?\d+(?::\d+){0,2}(?:\.\d{1,3})?',v):raise ReviewError('FIELD_UNCONFIRMED')
    n=sum(Decimal(x)*60**(len(v.lstrip('+').split(':'))-1-i) for i,x in enumerate(v.lstrip('+').split(':')))*1000
    if n!=n.to_integral_value():raise ReviewError('FIELD_UNCONFIRMED')
    return int(n)
def intvalue(v):
    if isinstance(v,bool):raise ValueError('boolean is not integer')
    x=Decimal(str(v));
    if not x.is_finite() or x!=x.to_integral_value():raise ValueError('non-integral field')
    return int(x)
def decimal(v):
    if isinstance(v,bool):raise ValueError('boolean points')
    x=Decimal(str(v));
    if not x.is_finite():raise ValueError('non-finite field')
    return x

class Findings:
    def __init__(self,target,output):self.target=target;self.output=output;self.codes=[];self.matched=0;self.notRepresented=0
    def issue(self,entity,field,code):
        self.codes.append(code);self.output.append({'target':self.target,'entity':entity,'field':field,'code':code})
    def eq(self,entity,field,expected,observed,convert=lambda x:x,*,allow_both_absent=False):
        if observed is None or observed=='':
            if expected is None and allow_both_absent:self.skip(entity,field)
            else:self.issue(entity,field,'FIELD_MISSING' if expected is not None else 'FIELD_UNCONFIRMED')
            return
        if expected is None:self.issue(entity,field,'CANDIDATE_FIELD_MISSING');return
        try:a,b=convert(expected),convert(observed)
        except (ValueError,TypeError,ArithmeticError,ReviewError):self.issue(entity,field,'FIELD_UNCONFIRMED');return
        if a!=b:self.issue(entity,field,'FIELD_MISMATCH')
        else:self.matched+=1
    def skip(self,entity,field):
        self.notRepresented+=1;self.output.append({'target':self.target,'entity':entity,'field':field,'code':'NOT_REPRESENTED'})
    def finish(self,count):
        if self.codes:raise ReviewError(self.codes[0])
        if count<=0:raise ReviewError('COVERAGE_MISMATCH')
        return count

def compare_session(e,s,rows,cw,findings):
    label=e['id']+' '+s['kind'];f=Findings(label,findings);mapped=cw.scan(rows,e['season'],label);by={}
    for rec,r in mapped:
        did=rec.get('driverId')
        for k in ('driverCode','teamCode'):
            if k in rec:f.issue(did or rec.get('driverExternalId'),k,rec[k])
        if did is None or 'constructorId' not in rec:continue
        if did in by:f.issue(did,'driver','DUPLICATE_IDENTITY')
        else:by[did]=(rec,r)
    expected={z['driverId']:z for z in s['results']}
    if len(expected)!=len(s['results']) or set(by)!=set(expected):f.issue(None,'roster','COVERAGE_MISMATCH')
    race=s['kind'] in ('race','sprint')
    winners=[r for r in rows if str(r.get('position'))=='1' and str(r.get('positionText'))=='1' and r.get('status')=='Finished']
    try: leader_laps=intvalue(winners[0]['laps']) if len(winners)==1 else None
    except (ValueError,TypeError,ArithmeticError,KeyError):leader_laps=None
    for did in sorted(set(by)&set(expected)):
        rec,r=by[did];z=expected[did];f.eq(did,'constructorId',z['constructorId'],rec['constructorId']);pt=r.get('positionText');status=r.get('status')
        if z['classified'] is True and z['position'] is not None:
            f.eq(did,'position',z['position'],r.get('position'),intvalue)
            if race:f.eq(did,'positionText',str(z['position']),pt)
            elif pt not in (None,''):f.eq(did,'positionText',str(z['position']),pt)
            if z['status'] not in ('finished','retired'):f.issue(did,'classification','EXCEPTIONAL_CLASSIFICATION')
        elif race and z['classified'] is False and z['position'] is None:
            marker={'retired':'R','dns':'W','not_classified':'N'}.get(z['status'])
            if marker is None:f.issue(did,'classification','EXCEPTIONAL_CLASSIFICATION')
            else:f.eq(did,'positionText',marker,pt) # numeric row ordinal is not sporting position
        else:f.issue(did,'classification','EXCEPTIONAL_CLASSIFICATION')
        if race:
            for k,src,conv in [('points','points',decimal),('laps','laps',intvalue),('gridPosition','grid',intvalue)]:f.eq(did,k,z[k],r.get(src),conv)
            t=r.get('Time') or {}
            if not isinstance(t,dict):f.issue(did,'time','FIELD_UNCONFIRMED');t={}
            if z['timeMs'] is not None:f.eq(did,'timeMs',z['timeMs'],t.get('millis'),intvalue)
            else:f.skip(did,'timeMs')
            if z['gapMs'] is not None and z['position']!=1:
                v=t.get('time');
                if not v:f.issue(did,'gapMs','FIELD_MISSING')
                elif not isinstance(v,str) or not v.startswith('+'):f.issue(did,'gapMs','FIELD_UNCONFIRMED')
                else:
                    try:f.eq(did,'gapMs',z['gapMs'],millis(v),intvalue)
                    except ReviewError:f.issue(did,'gapMs','FIELD_UNCONFIRMED')
            else:f.skip(did,'gapMs')
            if not status:f.issue(did,'status','FIELD_MISSING')
            else:
                finished=status=='Finished' or bool(re.fullmatch(r'\+\d+ Laps?',str(status)))
                if status=='Lapped':
                    try:finished=(z['classified'] is True and z['position'] is not None and intvalue(r['position'])>1 and pt==str(r['position']) and leader_laps is not None and 0<intvalue(r['laps'])<leader_laps)
                    except (ValueError,TypeError,ArithmeticError,KeyError):finished=False
                if z['status']=='finished':
                    if finished:f.matched+=1
                    elif status in {'Retired','Accident','Collision','Collision damage','Engine','Suspension','Disqualified','Excluded','Did not start','Withdrawn','Not classified','Did not qualify'}:f.issue(did,'status','FIELD_MISMATCH')
                    else:f.issue(did,'status','FIELD_UNCONFIRMED')
                elif z['status']=='retired':
                    if finished or status in ('Disqualified','Excluded','Did not start','Withdrawn','Not classified','Did not qualify'):f.issue(did,'status','FIELD_MISMATCH')
                    elif status not in {'Retired','Accident','Collision','Collision damage','Engine','Suspension','Gearbox','Hydraulics','Mechanical','Battery','Injury','Electrical','Brakes','Transmission','Power Unit','Power unit','Puncture'}:f.issue(did,'status','FIELD_UNCONFIRMED')
                    else:f.matched+=1
                    raw=z.get('rawStatus') or ''
                    if ': ' in raw:
                        cause=raw.split(': ',1)[1]
                        if status=='Retired':f.issue(did,'rawStatus','FIELD_UNCONFIRMED')
                        elif norm(cause)!=norm(status):f.issue(did,'rawStatus','FIELD_UNCONFIRMED')
                        else:f.matched+=1
                elif z['status']=='dns':f.eq(did,'status',True,status in ('Did not start','Withdrawn','Did not qualify'))
                elif z['status']=='not_classified':f.eq(did,'status','Not classified',status)
                else:f.issue(did,'status','EXCEPTIONAL_CLASSIFICATION')
                if z['status'] in ('finished','retired','dns'):f.eq(did,'started',z.get('started'),z['status']!='dns')
        else:
            q=z['qualifyingTimesMs'] or []
            if not isinstance(q,list) or len(q)>3:f.issue(did,'qualifyingTimesMs','FIELD_UNCONFIRMED');continue
            for i,v in enumerate((q+[None]*3)[:3],1):
                name='Q'+str(i);raw=r.get(name)
                try:obs=millis(raw)
                except ReviewError:f.issue(did,name,'FIELD_UNCONFIRMED');continue
                # Both absent is not confirmation; eliminated segment has no recorded value.
                f.eq(did,name,v,obs,intvalue,allow_both_absent=True)
    if not race and not any(any(t is not None for t in (z['qualifyingTimesMs'] or [])) for z in s['results']):f.issue(None,'qualifyingTimesMs','FIELD_UNCONFIRMED')
    return f.finish(len(rows))

def compare_standings(y,rd,kind,expected,rows,cw,findings):
    label=f'{y}/{rd}/{kind}';f=Findings(label,findings);by={};key='driverId' if kind=='drivers' else 'constructorId'
    for rec,r in cw.scan(rows,y,label):
        for k in ('driverCode','teamCode'):
            if k in rec:f.issue(rec.get('driverExternalId') or rec.get('teamExternalId'),k,rec[k])
        ident=rec.get(key)
        if ident is None:continue
        if ident in by:f.issue(ident,key,'DUPLICATE_IDENTITY')
        else:by[ident]=r
    exp={z['entityId']:z for z in expected}
    if len(exp)!=len(expected) or set(exp)!=set(by):f.issue(None,'roster','COVERAGE_MISMATCH')
    try:
        positions=[intvalue(r['position']) for r in rows];ep=[intvalue(r['position']) for r in expected]
        if set(positions)!=set(range(1,len(rows)+1)) or set(ep)!=set(range(1,len(expected)+1)):raise ValueError()
        for rr in (sorted(rows,key=lambda x:intvalue(x['position'])),sorted(expected,key=lambda x:intvalue(x['position']))):
            pts=[decimal(r['points']) for r in rr]
            if any(x<z for x,z in zip(pts,pts[1:])):raise ValueError()
    except (ValueError,TypeError,ArithmeticError,KeyError):f.issue(None,'position','STANDING_ORDER_INVALID')
    for ident in sorted(set(exp)&set(by)):
        for field,conv in [('position',intvalue),('points',decimal),('wins',intvalue)]:f.eq(ident,field,exp[ident][field],by[ident].get(field),conv)
    return f.finish(len(rows))

def compare_fastest(e,z,rows,cw,findings):
    f=Findings(e['id']+'-race fastest',findings);rr=[r for r in rows if str((r.get('FastestLap') or {}).get('rank'))=='1']
    if len(rr)!=1:f.issue(None,'FastestLap','FIELD_MISSING' if not rr else 'COVERAGE_MISMATCH');return f.finish(len(rr))
    rec,r=cw.scan(rr,e['season'],f.target)[0]
    for k in ('driverCode','teamCode'):
        if k in rec:f.issue(rec.get('driverExternalId'),k,rec[k])
    f.eq(z['driverId'],'driverId',z['driverId'],rec.get('driverId'));lap=r.get('FastestLap') or {};f.eq(z['driverId'],'lap',z['lap'],lap.get('lap'),intvalue)
    try:obs=millis((lap.get('Time') or {}).get('time'))
    except ReviewError:f.issue(z['driverId'],'timeMs','FIELD_UNCONFIRMED');obs=None
    f.eq(z['driverId'],'timeMs',z['timeMs'],obs,intvalue);return f.finish(len(rr))

def classify(old,new,plan,sporting):
    """Advisory classification only. The original plan and approval policy remain unchanged."""
    out=[];descriptive=set();old_sessions={s['id']:s for e in old['events'] for s in e['sessions']};new_sessions={s['id']:s for e in new['events'] for s in e['sessions']}
    for sid,a in old_sessions.items():
        if a['status']!='final' or sid not in new_sessions:continue
        b=new_sessions[sid]
        if sporting(a)==sporting(b):continue
        aa={r['driverId']:r for r in a['results']};bb={r['driverId']:r for r in b['results']}
        def rest(s):return sporting({k:v for k,v in s.items() if k!='results'})
        dif=[];only=rest(a)==rest(b) and len(aa)==len(a['results']) and len(bb)==len(b['results']) and set(aa)==set(bb)
        if only:
            # Preserve row order as part of the old contract; no unconditional removal of rawStatus.
            only=[r['driverId'] for r in a['results']]==[r['driverId'] for r in b['results']]
            for did,x in aa.items():
                y=bb[did];fields={k for k in set(x)|set(y) if sporting(x.get(k))!=sporting(y.get(k)) and k!='sourceIds'}
                if fields and fields!={'rawStatus'}:only=False
                if fields=={'rawStatus'}:
                    if not isinstance(x.get('rawStatus'),str) or not isinstance(y.get('rawStatus'),str) or x.get('status')!='retired' or y.get('status')!='retired' or not x['rawStatus'].startswith('DNF: ') or not y['rawStatus'].startswith('DNF: '):only=False
                    dif.append({'driverId':did,'old':x.get('rawStatus'),'new':y.get('rawStatus'),'oldSourceIds':x.get('sourceIds',a.get('sourceIds',[])),'newSourceIds':y.get('sourceIds',b.get('sourceIds',[]))})
        if only and dif:descriptive.add(sid);out.append({'category':'B','target':sid,'changes':dif,'status':'OWNER_REVIEW_REQUIRED','reliabilityImpact':True})
        else:out.append({'category':'C','target':sid,'status':'DEPENDENCY_REVIEW_REQUIRED'})
    for msg in plan['compatibilityErrors']:out.append({'category':'D','target':msg,'status':'BLOCKED'})
    for msg in plan['reviewRequired']:
        if msg.startswith('historical final session ') and msg.removeprefix('historical final session ') in old_sessions:continue
        category='C' if msg.startswith(('historical standings ','historical fastest lap ','new historical standings ','new historical fastest lap ','adjustments ')) else 'D'
        out.append({'category':category,'target':msg,'status':'BLOCKED'})
    for e,k in plan['sessions']:out.append({'category':'A','target':e+' '+k,'status':'INDEPENDENT_REVIEW_REQUIRED'})
    for name in ('standings','fastestLaps','calendarYears','roster','entrants'):
        for key in plan[name]:out.append({'category':'A','target':name+' '+str(key),'status':'INDEPENDENT_REVIEW_REQUIRED'})
    return out

def safe_summary(evidence):
    codes=Counter()
    for x in evidence.get('fieldFindings',[]):
        c=x.get('code')
        if c!='NOT_REPRESENTED':codes[c if c in CODES else 'CHECK_FAILED']+=1
    field_targets={x.get('target') for x in evidence.get('fieldFindings',[]) if x.get('code')!='NOT_REPRESENTED'}
    check_codes=Counter()
    for x in evidence.get('checks',[]):
        if x.get('status')!='PASS':
            c=x.get('code');c=c if c in CODES else 'CHECK_FAILED';check_codes[c]+=1
            if x.get('target') not in field_targets:codes[c]+=1
    if evidence.get('plan',{}).get('reviewRequired'):codes['POLICY_REVIEW_REQUIRED']+=len(evidence['plan']['reviewRequired'])
    if evidence.get('plan',{}).get('compatibilityErrors'):codes['COMPATIBILITY_ERROR']+=len(evidence['plan']['compatibilityErrors'])
    cats=Counter(x['category'] for x in evidence.get('changeClassification',[]) if x.get('category') in ('A','B','C','D'))
    status=evidence.get('status');status=status if status in ('PASS_SCOPE_ONLY','NO_SPORTING_CHANGE','BLOCKED') else 'BLOCKED'
    if status=='BLOCKED' and not codes:codes['CHECK_FAILED']=1
    return {'status':status,'notRepresentedFields':sum(x.get('code')=='NOT_REPRESENTED' for x in evidence.get('fieldFindings',[])),'blockedChecks':sum(x.get('status')!='PASS' for x in evidence.get('checks',[])),'codes':dict(codes),'blockedCheckCodes':dict(check_codes),'categories':dict(cats),'publicationAuthorized':False}
