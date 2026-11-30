"""Calendar-only gate. No live adapters and no external network."""
from datetime import date, datetime, timedelta, timezone

DEFAULT={'weekend':15,'afterRace':30,'between':360,'offseason':1440}

def config(value):
    if set(value)!=set(DEFAULT) or any(type(n) is not int or not 15<=n<=1440 or n%15 for n in value.values()):
        raise ValueError('invalid interval configuration')
    return value

def interval(now, events, intervals):
    cfg=config(intervals); day=now.astimezone(timezone.utc).date()
    dates=[date.fromisoformat(x['date']) for x in events if x.get('date') and x.get('status')!='cancelled']
    # Until an exact race finish is known, use calendar UTC day conservatively.
    if any(d-timedelta(days=3)<=day<=d for d in dates):return cfg['weekend']
    if any(d<day<=d+timedelta(days=3) for d in dates):return cfg['afterRace']
    if any(abs((day-d).days)<=45 for d in dates):return cfg['between']
    return cfg['offseason']

def due(last,now,events,intervals,force=False):
    if force or last is None:return True
    t=datetime.fromisoformat(last.replace('Z','+00:00')) if isinstance(last,str) else last
    if t.tzinfo is None or now.tzinfo is None:raise ValueError('timezone required')
    if t>now:raise ValueError('future attempt time')
    return now-t>=timedelta(minutes=interval(now,events,intervals))
