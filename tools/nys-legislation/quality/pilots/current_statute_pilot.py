"""Pilot: does the sentence a record quotes still stand in today's consolidated statute? 100 random laws, one record each."""
import sys,json,re,random
sys.path.insert(0,'pipeline'); import openleg, extract_duties as ed
from difflib import SequenceMatcher
n=lambda s:re.sub(r'\W+',' ',re.sub(r'(\w)-\s*\n\s*(\w)',r'\1\2',s or '')).lower().strip()
laws={re.sub(r'[^a-z]','',x['name'].lower()):x['lawId'] for x in openleg.get('/api/3/laws',{'limit':1000})['result']['items']}
def lid(name):
    k=re.sub(r'[^a-z]','',name.lower())
    return laws.get(k) or laws.get(k[:-3] if k.endswith('law') else k) or laws.get(k+'law')
random.seed(20261224); B={}
miss={}
for y in range(2009,2027,2):
    for k,f in (('duties','obligations'),('powers','powers')):
        for r in json.load(open(f'data/{k}/{y}.json'))[f]:
            m=re.match(r'(.+?)\s*§+\s*([\w.-]+(?:-[a-z0-9]+)?)',r.get('citation') or '')
            if not m or 'act' in m[1].lower() and not lid(m[1]): continue
            i=lid(m[1])
            if i: B.setdefault(r['matter_id'],[]).append((r,i,m[2].upper()))
            else: miss[m[1]]=miss.get(m[1],0)+1
print('laws with a coded section',len(B),'unmapped',sorted(miss.items(),key=lambda x:-x[1])[:8])
out=[]
for law in random.sample(sorted(B),100):
    r,i,s=random.choice(B[law])
    d=openleg.get(f'/api/3/laws/{i}/{s}',{},retries=2)
    x=(d or {}).get('result') or {}
    t,q=n((x.get('text') or '').replace('\\n','\n')),n(r['quote'])
    if not t: v='section not found'; sc=0
    else:
        if q in t: v,sc='same text',1.0
        else:
            w=q.split(); g=[' '.join(w[a:a+4]) for a in range(max(1,len(w)-3))]; sc=sum(z in t for z in g)/len(g)
            v='nearly same' if sc>=.85 else 'changed' if sc>=.4 else 'gone from section'
    out.append(dict(id=r['obligation_id'],y=law[:4],cite=r['citation'],lawId=i,sec=s,verdict=v,score=round(sc,2),active=x.get('activeDate'),repealed=x.get('repealed'),quote=r['quote'][:260],url=f"https://www.nysenate.gov/legislation/laws/{i}/{s}"))
json.dump(out,open(sys.argv[1],'w'),indent=1)
from collections import Counter
print(Counter(o['verdict'] for o in out)); print(sorted(Counter((o['y'],o['verdict']) for o in out).items()))
for o in out:
    if o['verdict']!='same text': print(o['id'],o['verdict'],o['score'],o['cite'],o['active'],o['repealed'],'|',o['quote'][:120])
