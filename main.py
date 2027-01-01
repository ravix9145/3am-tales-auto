import json, math, os, random, re, subprocess, time, wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
import requests
from PIL import Image, ImageDraw, ImageFont
import numpy as np

ROOT=Path(__file__).parent
OUT=ROOT/'output'; OUT.mkdir(exist_ok=True)
STATE_FILE=ROOT/'state.json'
W,H,FPS=720,1280,24
BEAT_SECONDS=4.0
END_SECONDS=1.4
LOCATIONS={'bedroom','corridor','lift','station','bathroom','staircase','kitchen','street'}
ACTIONS={'sleep_phone','sit','stand','walk','run','point','scared','hide','phone_closeup','door_open','look_back','mirror','knock','ghost_closeup','duplicate','fall'}
SPEAKERS={'hero','friend','mother','ghost','duplicate','none'}
IST=timezone(timedelta(hours=5,minutes=30))
SLOTS=[(13,0),(19,30),(22,30)]

# ---------------- state and schedule ----------------

def load_state():
    if STATE_FILE.exists():
        try:
            s=json.loads(STATE_FILE.read_text(encoding='utf-8'))
            if isinstance(s,dict): return s
        except Exception: pass
    return {'used_titles':[],'current_series':None,'last_slot':'','history':[]}

def save_state(state):
    STATE_FILE.write_text(json.dumps(state,indent=2,ensure_ascii=False),encoding='utf-8')

def current_slot(now=None):
    """Next slot if within 15 min (early trigger), else most recent slot however late."""
    now=now or datetime.now(IST)
    cands=[(now-timedelta(days=d)).replace(hour=h,minute=m,second=0,microsecond=0) for d in (-1,0,1) for h,m in SLOTS]
    upcoming=[x for x in cands if 0<(x-now).total_seconds()<=15*60]
    if upcoming: return min(upcoming).strftime('%Y-%m-%d-%H:%M')
    return max(x for x in cands if x<=now).strftime('%Y-%m-%d-%H:%M')

def env_clean(name):
    return os.environ.get(name,'').strip().strip('"').strip("'").strip()

# ---------------- story data ----------------

def beat(location,action,speaker='none',dialogue='',prop='',ghost=0):
    return {'location':location,'action':action,'speaker':speaker,'dialogue':dialogue,'prop_text':prop,'ghost':ghost}

def fallback_series(used):
    stories=[
      {'title':'Unknown Number','parts':[
        [beat('bedroom','sleep_phone','hero','Just five more minutes.','2:59 AM'),beat('bedroom','phone_closeup','none','','I am inside your room.'),beat('bedroom','sit','hero','Who is there?'),beat('bedroom','stand','none','','',1),beat('bedroom','door_open','hero','Mom, is that you?','',2),beat('bedroom','scared','ghost','Behind you.','',2),beat('bedroom','hide','hero','Please go away.'),beat('bedroom','door_open','none','','PART 2',3)],
        [beat('bedroom','door_open','hero','Come out.','',2),beat('bedroom','stand','duplicate','I am already out.','',1),beat('bedroom','scared','hero','That is my voice.'),beat('bedroom','hide','none','','',2),beat('bedroom','phone_closeup','friend','Do not answer yourself.','CALL'),beat('bedroom','stand','hero','What do you mean?'),beat('bedroom','duplicate','duplicate','He means me.','',2),beat('bedroom','ghost_closeup','none','','PART 3',3)],
        [beat('bedroom','duplicate','hero','Who are you?','',2),beat('corridor','run','friend','Run to the stairs.','',2),beat('staircase','run','hero','I am trying.'),beat('staircase','look_back','ghost','Wrong way.','',3),beat('corridor','walk','none','','404',2),beat('corridor','knock','hero','Open the door.'),beat('bedroom','door_open','duplicate','You never left.','',3),beat('bedroom','ghost_closeup','none','','PART 4',3)],
        [beat('bedroom','scared','hero','Let me go.'),beat('bedroom','phone_closeup','none','','Delete my number.'),beat('bedroom','stand','hero','I will.'),beat('bedroom','duplicate','duplicate','Then who will call you?','',2),beat('corridor','run','none','','',3),beat('street','run','hero','I am outside.'),beat('street','phone_closeup','ghost','Now I am outside too.','3:01 AM'),beat('street','ghost_closeup','hero','Like and subscribe.','THE END',3)]]},
      {'title':'Room 404','parts':[
        [beat('corridor','walk','hero','Room 403. Room 405.'),beat('corridor','stand','hero','Where is 404?','404'),beat('corridor','knock','none','','404'),beat('corridor','door_open','ghost','You found it.','404',2),beat('corridor','scared','hero','Who said that?'),beat('lift','stand','friend','Do not enter.','CALL'),beat('corridor','look_back','none','','',2),beat('corridor','door_open','none','','PART 2',3)],
        [beat('corridor','door_open','hero','I am not entering.','404',2),beat('lift','stand','none','','13',2),beat('lift','scared','hero','There is no floor 13.'),beat('lift','phone_closeup','friend','Press nothing.','13'),beat('lift','stand','ghost','Going down.','404',3),beat('corridor','run','hero','Open. Open.'),beat('corridor','look_back','duplicate','You pressed it.','',2),beat('lift','ghost_closeup','none','','PART 3',3)],
        [beat('lift','scared','hero','Who are you?'),beat('lift','duplicate','duplicate','The previous tenant.','',2),beat('corridor','walk','none','','404',2),beat('bedroom','stand','hero','This is my room.'),beat('bedroom','phone_closeup','mother','You left yesterday.','MOM'),beat('bedroom','hide','ghost','Stay one more night.','',3),beat('corridor','run','hero','No.'),beat('corridor','door_open','none','','PART 4',3)],
        [beat('corridor','run','friend','Find room 403.'),beat('corridor','knock','hero','Please open.'),beat('bedroom','stand','mother','Who is outside?'),beat('corridor','scared','hero','Mom, it is me.'),beat('corridor','duplicate','duplicate','No. I am inside.','',3),beat('lift','stand','ghost','Choose one.','404',3),beat('corridor','door_open','hero','Like and subscribe.','403'),beat('corridor','ghost_closeup','none','','THE END',3)]]},
      {'title':'Mirror Delay','parts':[
        [beat('bathroom','stand','hero','Why am I late?'),beat('bathroom','mirror','none','','',1),beat('bathroom','point','hero','Did you move?'),beat('bathroom','mirror','duplicate','Did you move?','',2),beat('bathroom','scared','hero','Stop copying me.'),beat('bedroom','sit','friend','Cover the mirror.','CALL'),beat('bathroom','look_back','none','','',2),beat('bathroom','mirror','none','','PART 2',3)],
        [beat('bathroom','mirror','hero','I covered you.','',2),beat('bedroom','stand','ghost','I can still see.','',2),beat('kitchen','walk','hero','Who is here?'),beat('kitchen','look_back','none','','',2),beat('bathroom','mirror','duplicate','Let me out.','',3),beat('bathroom','scared','friend','Do not touch it.','CALL'),beat('bathroom','point','hero','You touched first.'),beat('bathroom','ghost_closeup','none','','PART 3',3)],
        [beat('bathroom','mirror','duplicate','Your turn inside.','',3),beat('bathroom','fall','hero','No.'),beat('bedroom','stand','mother','Why are you shouting?'),beat('bathroom','duplicate','duplicate','I am fine, Mom.','',2),beat('corridor','walk','hero','Mom, wait.'),beat('bathroom','mirror','ghost','She cannot hear.','',3),beat('bedroom','door_open','mother','Who locked this?','',2),beat('bathroom','mirror','none','','PART 4',3)],
        [beat('bathroom','mirror','hero','Break it, Mom.'),beat('bedroom','knock','mother','Stand back.'),beat('bathroom','scared','duplicate','Do not.','',3),beat('bathroom','fall','none','','',3),beat('bedroom','stand','mother','Are you okay?'),beat('bedroom','duplicate','duplicate','Yes, Mom.','',1),beat('bathroom','mirror','hero','Like and subscribe.','HELP'),beat('bathroom','ghost_closeup','none','','THE END',3)]]}
    ]
    fresh=[s for s in stories if s['title'] not in used] or stories
    return random.choice(fresh)

def normalize_series(data):
    if not isinstance(data,dict): raise ValueError('series not object')
    title=re.sub(r'\s+',' ',str(data.get('title',''))).strip()[:42]
    parts=data.get('parts')
    if not title or not isinstance(parts,list) or len(parts)!=4: raise ValueError('need title and 4 parts')
    clean_parts=[]
    for pi,part in enumerate(parts):
        beats=part.get('beats') if isinstance(part,dict) else part
        if not isinstance(beats,list) or len(beats)<6: raise ValueError('part needs beats')
        clean=[]; dialogue_count=0
        for b in beats[:8]:
            if not isinstance(b,dict): continue
            loc=str(b.get('location','bedroom')).lower().strip()
            act=str(b.get('action','stand')).lower().strip()
            sp=str(b.get('speaker','none')).lower().strip()
            dia=re.sub(r'\s+',' ',str(b.get('dialogue',''))).strip()[:55]
            if dia and dialogue_count>=3: dia=''; sp='none'
            if dia: dialogue_count+=1
            clean.append(beat(loc if loc in LOCATIONS else 'bedroom',act if act in ACTIONS else 'stand',sp if sp in SPEAKERS else 'none',dia,str(b.get('prop_text',''))[:42],max(0,min(3,int(b.get('ghost',0) or 0)))))
        while len(clean)<8:
            clean.append(beat(clean[-1]['location'],'scared','none','',f'PART {pi+2}' if pi<3 else 'THE END',3))
        clean_parts.append(clean)
    return {'title':title,'parts':clean_parts}

def gemini_series(used):
    key=env_clean('GEMINI_API_KEY')
    if not key: raise RuntimeError('GEMINI_API_KEY missing')
    prompt=f'''Create one original 4-part visual horror Shorts series for 3AM Tales Vault.
Used titles, do not repeat: {used[-50:]}
Rules:
- Title 2 to 4 words, searchable, no Part word.
- Exactly 4 parts. Each part exactly 8 visual beats. Each beat is 4 seconds.
- Story is shown by action. No narrator. No story explanation dialogue.
- Only 1 to 3 short dialogue lines per part. Each line maximum 7 words.
- Speakers only: hero, friend, mother, ghost, duplicate, none.
- Locations only: bedroom, corridor, lift, station, bathroom, staircase, kitchen, street.
- Actions only: sleep_phone, sit, stand, walk, run, point, scared, hide, phone_closeup, door_open, look_back, mirror, knock, ghost_closeup, duplicate, fall.
- Part 1 hook and suspense cut. Part 2 starts from Part 1 ending, small answer, bigger danger. Part 3 twist and trap. Part 4 payoff, final twist, last beat dialogue exactly "Like and subscribe."
- Every part uses at least 3 different actions. Do not repeat same location/action in consecutive beats unless it is the direct continuation.
- prop_text only for phone message, sign, room number, clock, or PART label. Maximum 6 words.
- ghost is 0 none, 1 far, 2 clear, 3 close.
Return JSON only: {{"title":"...","parts":[{{"beats":[{{"location":"bedroom","action":"stand","speaker":"hero","dialogue":"Who is there?","prop_text":"","ghost":1}}]}}]}}'''
    models=['gemini-3.5-flash-lite','gemini-3.1-flash-lite','gemini-2.5-flash-lite','gemini-2.5-flash']
    last=None
    for model in models:
        try:
            r=requests.post(f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent',headers={'x-goog-api-key':key,'Content-Type':'application/json'},json={'contents':[{'parts':[{'text':prompt}]}],'generationConfig':{'temperature':0.95,'maxOutputTokens':2600,'responseMimeType':'application/json'}},timeout=90)
            r.raise_for_status(); text=r.json()['candidates'][0]['content']['parts'][0]['text']
            text=re.sub(r'^```json|```$','',text.strip(),flags=re.M).strip()
            series=normalize_series(json.loads(text)); print('Series ready from',model,series['title']); return series
        except Exception as e:
            last=e; print('Gemini failed',model,e); time.sleep(4)
    raise RuntimeError(f'All Gemini models failed: {last}')

# ---------------- drawing ----------------
FONT_CACHE={}
def font(size,bold=True):
    key=(size,bold)
    if key not in FONT_CACHE:
        paths=['/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf' if bold else '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf','/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf']
        for p in paths:
            try: FONT_CACHE[key]=ImageFont.truetype(p,size); break
            except Exception: pass
        else: FONT_CACHE[key]=ImageFont.load_default()
    return FONT_CACHE[key]
def clamp(x): return max(0,min(1,x))
def lerp(a,b,p): return a+(b-a)*p
def ease(p): p=clamp(p); return p*p*(3-2*p)

def base(wall=(38,42,68),floor=(52,38,32),floor_y=900):
    img=Image.new('RGB',(W,H),wall); d=ImageDraw.Draw(img,'RGBA')
    for y in range(floor_y):
        p=y/floor_y; d.line([(0,y),(W,y)],fill=tuple(int(lerp(wall[i]*1.25,wall[i]*0.65,p)) for i in range(3)))
    d.polygon([(0,floor_y),(W,floor_y),(W,H),(0,H)],fill=floor)
    for i in range(7): d.line([(0,floor_y+35+i*52),(W,floor_y+5+i*58)],fill=tuple(max(0,c-14) for c in floor),width=4)
    return img,d

def draw_ghost(d,x,ground,scale=1,alpha=225,red=False,float_y=0):
    cy=ground-330*scale+float_y; s=scale
    pts=[]
    for a in range(0,181,10):
        r=math.radians(a); pts.append((x+math.cos(r)*92*s,cy-math.sin(r)*112*s))
    pts+=[(x+92*s,ground-72*s),(x+60*s,ground-112*s),(x+30*s,ground-68*s),(x-2*s,ground-114*s),(x-36*s,ground-68*s),(x-64*s,ground-112*s),(x-92*s,ground-72*s)]
    d.polygon(pts,fill=(235,245,255,alpha),outline=(175,205,235,alpha))
    for sx in (-34,34):
        d.ellipse([x+sx*s-15*s,cy-48*s,x+sx*s+15*s,cy+4*s],fill=(190,20,25,alpha) if red else (5,5,12,alpha))
    d.ellipse([x-17*s,cy+28*s,x+17*s,cy+82*s],fill=(5,5,12,alpha))
    d.line([x-82*s,cy+55*s,x-128*s,cy+105*s],fill=(235,245,255,alpha),width=max(5,int(18*s)))
    d.line([x+82*s,cy+55*s,x+128*s,cy+105*s],fill=(235,245,255,alpha),width=max(5,int(18*s)))

def draw_hero(d,x,ground,t,pose='stand',mouth=0,expr='scared',scale=1,flip=1,phone=False,duplicate=False):
    s=scale; bob=abs(math.sin(t*9))*10*s if pose in ('walk','run') else math.sin(t*2.2)*3*s
    hip_y=ground-205*s-bob; shoulder_y=ground-355*s-bob; head_y=ground-455*s-bob; r=72*s
    swing=math.sin(t*(11 if pose=='run' else 8))*62*s if pose in ('walk','run') else 0
    if pose=='fall': hip_y+=85*s; shoulder_y+=105*s; head_y+=120*s
    if pose=='hide': hip_y+=55*s; shoulder_y+=70*s; head_y+=75*s
    # legs
    if pose in ('walk','run'):
        d.line([x,hip_y,x+swing,ground-8],fill=(28,32,48),width=max(6,int(17*s)))
        d.line([x,hip_y,x-swing,ground-8],fill=(28,32,48),width=max(6,int(17*s)))
    elif pose=='sit':
        d.line([x,hip_y,x+105*s*flip,hip_y+8*s],fill=(28,32,48),width=max(6,int(17*s)))
        d.line([x+105*s*flip,hip_y,x+105*s*flip,ground-5],fill=(28,32,48),width=max(6,int(17*s)))
        d.line([x,hip_y,x+65*s*flip,hip_y+25*s],fill=(28,32,48),width=max(6,int(15*s)))
    else:
        d.line([x,hip_y,x-48*s,ground-5],fill=(28,32,48),width=max(6,int(17*s)))
        d.line([x,hip_y,x+52*s,ground-5],fill=(28,32,48),width=max(6,int(17*s)))
    # body
    shirt=(70,70,85) if duplicate else (235,238,242)
    d.line([x,shoulder_y,x,hip_y],fill=shirt,width=max(8,int(34*s)))
    d.line([x,shoulder_y+18*s,x,hip_y],fill=(205,35,40) if not duplicate else (25,25,35),width=max(4,int(8*s)))
    # arms
    arm=math.sin(t*(11 if pose=='run' else 8))*48*s if pose in ('walk','run') else 0
    if pose=='point':
        d.line([x,shoulder_y+25*s,x+135*s*flip,shoulder_y+5*s],fill=(245,240,230),width=max(5,int(15*s)))
        d.line([x,shoulder_y+25*s,x-58*s*flip,hip_y-15*s],fill=(245,240,230),width=max(5,int(15*s)))
    elif pose=='scared':
        d.line([x,shoulder_y+25*s,x-82*s,shoulder_y-35*s],fill=(245,240,230),width=max(5,int(15*s)))
        d.line([x,shoulder_y+25*s,x+82*s,shoulder_y-35*s],fill=(245,240,230),width=max(5,int(15*s)))
    elif pose=='hide':
        d.line([x,shoulder_y+25*s,x-45*s,head_y+45*s],fill=(245,240,230),width=max(5,int(15*s)))
        d.line([x,shoulder_y+25*s,x+45*s,head_y+45*s],fill=(245,240,230),width=max(5,int(15*s)))
    elif phone:
        d.line([x,shoulder_y+25*s,x+92*s*flip,shoulder_y+55*s],fill=(245,240,230),width=max(5,int(15*s)))
        d.line([x,shoulder_y+25*s,x-58*s*flip,hip_y-10*s],fill=(245,240,230),width=max(5,int(15*s)))
        px=x+92*s*flip; d.rounded_rectangle([px-24*s,shoulder_y+18*s,px+24*s,shoulder_y+92*s],radius=int(8*s),fill=(12,14,22),outline=(180,205,230),width=3)
        d.rectangle([px-16*s,shoulder_y+28*s,px+16*s,shoulder_y+80*s],fill=(145,190,230))
    else:
        d.line([x,shoulder_y+25*s,x-72*s-arm*0.4,hip_y-12*s],fill=(245,240,230),width=max(5,int(15*s)))
        d.line([x,shoulder_y+25*s,x+72*s+arm*0.4,hip_y-12*s],fill=(245,240,230),width=max(5,int(15*s)))
    # head
    d.ellipse([x-r,head_y-r,x+r,head_y+r],fill=(245,240,230),outline=(20,20,25),width=max(3,int(6*s)))
    cap=(35,35,45) if duplicate else (205,30,35)
    d.pieslice([x-r,head_y-r-8*s,x+r,head_y+r*0.35],180,360,fill=cap,outline=(70,15,20),width=3)
    d.rounded_rectangle([x+r*0.22*flip if flip>0 else x-r*1.45,head_y-r*0.62,x+r*1.45 if flip>0 else x-r*0.22,head_y-r*0.32],radius=int(11*s),fill=cap,outline=(70,15,20),width=3)
    look=10*s*flip
    for sx in (-27,27):
        ex=x+sx*s+look; ey=head_y+5*s
        if expr=='sleepy':
            d.arc([ex-17*s,ey-13*s,ex+17*s,ey+17*s],15,165,fill=(20,20,25),width=max(3,int(5*s)))
        else:
            d.ellipse([ex-18*s,ey-23*s,ex+18*s,ey+23*s],fill='white',outline=(20,20,25),width=3)
            d.ellipse([ex-5*s,ey-4*s,ex+5*s,ey+7*s],fill=(190,20,25) if duplicate else (10,10,15))
    my=head_y+43*s
    if mouth>0.08:
        mh=(8+28*mouth)*s; d.ellipse([x-17*s,my-mh/2,x+17*s,my+mh/2],fill=(80,25,30),outline=(20,20,25),width=3)
    elif expr=='scared':
        d.ellipse([x-13*s,my-15*s,x+13*s,my+18*s],fill=(80,25,30),outline=(20,20,25),width=3)
    else:
        d.arc([x-22*s,my-18*s,x+22*s,my+18*s],200,340,fill=(20,20,25),width=max(3,int(5*s)))
    return head_y

def location_bg(loc,t,prop=''):
    if loc=='bedroom':
        img,d=base((42,44,72),(52,38,32),900)
        d.rounded_rectangle([48,115,238,385],12,fill=(12,20,45),outline=(95,65,40),width=12)
        d.line([(143,115),(143,385)],fill=(95,65,40),width=8); d.line([(48,250),(238,250)],fill=(95,65,40),width=8)
        d.ellipse([160,145,220,205],fill=(235,240,220)); d.ellipse([140,135,200,200],fill=(12,20,45))
        d.rounded_rectangle([292,120,452,295],10,fill=(225,215,195),outline=(90,60,35),width=8)
        d.ellipse([322,140,422,240],outline=(35,35,40),width=6); d.line([(372,190),(372,158)],fill=(35,35,40),width=6); d.line([(372,190),(402,190)],fill=(190,30,35),width=6)
        d.text((372,265),'3AM',font=font(30),fill=(160,25,30),anchor='mm')
        d.rectangle([535,285,678,900],fill=(8,8,15),outline=(105,70,42),width=12)
        d.rectangle([548,305,665,880],fill=(105,68,42),outline=(60,38,24),width=5); d.ellipse([568,585,590,607],fill=(220,180,80))
        d.rectangle([25,835,150,1045],fill=(105,70,42),outline=(55,35,22),width=5)
        d.line([(88,835),(88,745)],fill=(40,35,35),width=8); d.polygon([(52,745),(126,745),(108,675),(70,675)],fill=(255,190,90),outline=(70,45,25))
        d.ellipse([-70,590,250,940],fill=(255,180,80,38))
        d.rounded_rectangle([105,620,285,1010],32,fill=(120,72,40),outline=(65,38,22),width=7)
        d.polygon([(145,800),(610,800),(650,1015),(120,1015)],fill=(55,95,150),outline=(30,55,90))
        d.rounded_rectangle([150,705,335,805],34,fill=(190,215,230),outline=(110,145,170),width=5)
        d.polygon([(205,805),(610,825),(650,1015),(150,1015)],fill=(42,48,78),outline=(20,25,45))
        return img,d,1015
    if loc=='corridor':
        img,d=base((45,48,58),(42,40,42),880)
        d.polygon([(0,0),(210,180),(210,880),(0,1120)],fill=(58,60,70)); d.polygon([(W,0),(510,180),(510,880),(W,1120)],fill=(52,54,64))
        d.rectangle([210,180,510,880],fill=(28,30,42))
        for i,y in enumerate([250,430,610]):
            d.rectangle([55,y,165,y+145],fill=(95,62,38),outline=(45,30,20),width=6)
            d.rectangle([555,y,665,y+145],fill=(95,62,38),outline=(45,30,20),width=6)
            d.text((110,y-22),str(401+i),font=font(24),fill=(230,225,205),anchor='mm')
            d.text((610,y-22),str(404+i),font=font(24),fill=(230,225,205),anchor='mm')
        flick=0 if int(t*13)%7==0 else 1
        d.rounded_rectangle([255,95,465,125],14,fill=(230,245,255) if flick else (90,100,110))
        if flick: d.polygon([(255,125),(465,125),(610,880),(110,880)],fill=(220,240,255,28))
        d.rectangle([300,430,420,880],fill=(8,8,14),outline=(105,70,42),width=10)
        if prop: d.text((360,390),prop,font=font(42),fill=(255,220,120),anchor='mm')
        return img,d,1080
    if loc=='lift':
        img,d=base((48,54,62),(35,38,44),930)
        d.rectangle([150,210,570,930],fill=(95,105,118),outline=(35,40,48),width=14)
        d.line([(360,210),(360,930)],fill=(35,40,48),width=10)
        for x in range(190,560,55): d.line([(x,230),(x,910)],fill=(120,132,145),width=4)
        d.rounded_rectangle([285,105,435,185],14,fill=(10,12,18),outline=(150,165,180),width=5)
        d.text((360,145),prop or '3',font=font(54),fill=(255,55,55),anchor='mm')
        for i in range(5): d.ellipse([610,390+i*72,652,432+i*72],fill=(255,190,70) if i==2 else (190,200,210),outline=(40,45,55),width=4)
        return img,d,1080
    if loc=='station':
        img=Image.new('RGB',(W,H),(18,25,48)); d=ImageDraw.Draw(img,'RGBA')
        d.ellipse([545,90,650,195],fill=(235,240,220)); d.ellipse([520,80,625,190],fill=(18,25,48))
        d.rectangle([0,760,W,900],fill=(58,58,66)); d.rectangle([0,900,W,H],fill=(30,30,36))
        for y in [960,1060,1170]: d.line([(0,y),(W,y)],fill=(170,180,190),width=8)
        for x in range(-50,780,95): d.line([(x,930),(x-55,1240)],fill=(95,65,40),width=16)
        d.rounded_rectangle([105,190,615,300],16,fill=(25,70,105),outline=(210,225,235),width=6)
        d.text((360,245),prop or 'LAST TRAIN',font=font(48),fill='white',anchor='mm')
        d.line([(105,300),(105,760)],fill=(80,90,100),width=12); d.line([(615,300),(615,760)],fill=(80,90,100),width=12)
        d.rectangle([120,700,430,745],fill=(120,75,42)); d.rectangle([145,745,175,850],fill=(70,45,28)); d.rectangle([375,745,405,850],fill=(70,45,28))
        d.line([(590,760),(590,430)],fill=(45,50,60),width=12); d.ellipse([545,360,635,450],fill=(255,205,105)); d.ellipse([470,300,710,540],fill=(255,190,80,35))
        return img,d,900
    if loc=='bathroom':
        img,d=base((62,82,92),(42,58,66),930)
        for x in range(0,W,90): d.line([(x,0),(x,930)],fill=(82,105,116),width=4)
        for y in range(0,930,90): d.line([(0,y),(W,y)],fill=(82,105,116),width=4)
        d.rounded_rectangle([215,130,505,610],28,fill=(165,205,220),outline=(225,240,245),width=12)
        d.polygon([(255,580),(420,160),(480,160),(320,580)],fill=(230,248,255,75))
        d.rectangle([205,690,515,760],fill=(235,240,242),outline=(120,140,150),width=6)
        d.polygon([(275,760),(445,760),(405,900),(315,900)],fill=(220,228,232),outline=(120,140,150))
        d.arc([330,610,390,700],180,360,fill=(170,185,195),width=12)
        return img,d,1080
    if loc=='staircase':
        img,d=base((44,42,58),(48,38,34),980)
        for i in range(8):
            x=40+i*78; y=980-i*82; d.rectangle([x,y,x+150,y+42],fill=(105,78,55),outline=(55,38,26),width=5)
        d.line([(35,900),(665,285)],fill=(170,180,190),width=14)
        for i in range(7): d.line([(90+i*82,875-i*82),(90+i*82,745-i*82)],fill=(130,140,150),width=8)
        d.rectangle([520,120,665,430],fill=(8,8,14),outline=(105,70,42),width=10)
        d.rounded_rectangle([70,130,245,285],12,fill=(225,215,195),outline=(90,60,35),width=7)
        d.text((157,207),prop or '3AM',font=font(42),fill=(160,25,30),anchor='mm')
        return img,d,1040
    if loc=='kitchen':
        img,d=base((52,58,66),(48,42,38),920)
        d.rounded_rectangle([455,150,650,760],22,fill=(190,200,205),outline=(90,105,115),width=8)
        d.line([(455,365),(650,365)],fill=(90,105,115),width=7); d.line([(625,230),(625,330)],fill=(70,82,92),width=9)
        d.rectangle([35,650,455,920],fill=(105,78,55),outline=(55,38,26),width=7); d.rectangle([20,620,475,665],fill=(225,220,205),outline=(120,110,95),width=5)
        d.rounded_rectangle([70,170,300,430],12,fill=(12,20,45),outline=(95,65,40),width=11)
        d.line([(185,170),(185,430)],fill=(95,65,40),width=8); d.ellipse([215,205,275,265],fill=(235,240,220)); d.ellipse([195,195,255,260],fill=(12,20,45))
        for x in [90,190,290]: d.ellipse([x,555,x+72,627],fill=(35,38,45),outline=(150,160,170),width=5)
        if prop: d.text((552,285),prop,font=font(34),fill=(190,30,35),anchor='mm')
        return img,d,1080
    # street
    img=Image.new('RGB',(W,H),(16,24,48)); d=ImageDraw.Draw(img,'RGBA')
    d.ellipse([540,80,650,190],fill=(235,240,220)); d.ellipse([515,70,625,185],fill=(16,24,48))
    for x,w,h,c in [(0,210,520,(35,38,58)),(190,190,430,(42,40,60)),(500,220,560,(32,36,55))]:
        d.rectangle([x,820-h,x+w,820],fill=c)
        for yy in range(820-h+55,760,105):
            for xx in range(x+28,x+w-45,72): d.rectangle([xx,yy,xx+38,yy+52],fill=(255,190,90) if (xx+yy)%3==0 else (20,28,45))
    d.polygon([(0,820),(W,820),(W,H),(0,H)],fill=(28,30,38))
    d.polygon([(300,1280),(390,820),(455,820),(560,1280)],fill=(42,44,52))
    for y in range(880,1260,105): d.line([(405,y),(430,y+55)],fill=(235,225,180),width=9)
    d.line([(105,900),(105,500)],fill=(45,50,60),width=12); d.ellipse([62,425,148,511],fill=(255,205,105)); d.ellipse([-20,350,230,600],fill=(255,190,80,35))
    if prop: d.rounded_rectangle([455,610,665,690],12,fill=(25,70,105),outline=(210,225,235),width=5); d.text((560,650),prop,font=font(32),fill='white',anchor='mm')
    return img,d,1080

def phone_closeup(t,prop,speaker):
    img=Image.new('RGB',(W,H),(16,20,36)); d=ImageDraw.Draw(img,'RGBA')
    d.ellipse([-90,760,260,1130],fill=(8,8,14)); d.ellipse([470,760,820,1130],fill=(8,8,14))
    sh=math.sin(t*45)*2
    x0,y0,x1,y1=140+sh,175,580+sh,1100
    d.rounded_rectangle([x0,y0,x1,y1],48,fill=(8,10,16),outline=(175,195,215),width=6)
    d.rounded_rectangle([x0+18,y0+18,x1-18,y1-18],38,fill=(18,28,48))
    d.text((360+sh,345),'3:00',font=font(84),fill=(240,245,255),anchor='mm')
    d.text((360+sh,420),'Unknown' if speaker!='friend' else 'Friend',font=font(34,False),fill=(170,190,215),anchor='mm')
    text=prop or '...'
    words=text.split(); lines=[]; cur=''
    for w in words:
        if len(cur+' '+w)>18: lines.append(cur); cur=w
        else: cur=(cur+' '+w).strip()
    if cur: lines.append(cur)
    bh=65+len(lines)*52
    d.rounded_rectangle([185+sh,500,550+sh,500+bh],28,fill=(55,65,88))
    for i,line in enumerate(lines): d.text((215+sh,538+i*52),line,font=font(38),fill=(245,248,255),anchor='lm')
    d.text((360+sh,560+bh),'now',font=font(28,False),fill=(150,170,200),anchor='mm')
    return img

def draw_beat(series_title,part_no,b,t,p,speaking):
    loc,act=b['location'],b['action']; prop=b['prop_text']; ghost_level=b['ghost']
    if act=='phone_closeup':
        img=phone_closeup(t,prop,b['speaker'])
    else:
        img,d,ground=location_bg(loc,t,prop)
        mouth=(0.35+0.65*abs(math.sin(t*17))) if speaking and b['speaker'] in ('hero','duplicate') else 0
        expr='sleepy' if act=='sleep_phone' else 'scared'
        # ghost behind / far
        if ghost_level==1 and act not in ('duplicate','mirror'):
            draw_ghost(d,610,ground,0.68,150,False,math.sin(t*2)*8)
        if act=='sleep_phone':
            # hero head and arm above blanket
            draw_hero(d,255,1015,t,'sit',mouth,'sleepy',0.95,1,True)
            d.polygon([(190,815),(610,835),(650,1015),(150,1015)],fill=(42,48,78),outline=(20,25,45))
        elif act=='hide':
            if loc=='bedroom':
                d.ellipse([175,625,350,765],fill=(42,48,78),outline=(20,25,45),width=5)
                d.polygon([(190,730),(610,805),(650,1015),(150,1015)],fill=(42,48,78),outline=(20,25,45))
                for ex in (232,288):
                    d.ellipse([ex-24,682,ex+24,730],fill='white',outline=(20,20,25),width=4); d.ellipse([ex-6,700,ex+6,714],fill=(10,10,15))
            else:
                draw_hero(d,330,ground,t,'hide',mouth,'scared',1,1,False)
        elif act=='mirror':
            draw_hero(d,245,ground,t,'point' if p<0.45 else 'scared',mouth,'scared',1,1,False)
            # reflection inside mirror, delayed arm by using pose change later
            draw_hero(d,405,610,t-0.7,'stand' if p<0.55 else 'point',mouth if b['speaker']=='duplicate' else 0,'scared',0.72,-1,False,True)
            d.rounded_rectangle([215,130,505,610],28,outline=(225,240,245),width=8)
        elif act=='duplicate':
            draw_hero(d,255,ground,t,'scared',mouth,'scared',1,1,False)
            draw_hero(d,485,ground,t,'point',mouth if b['speaker']=='duplicate' else 0,'scared',1,-1,False,True)
        elif act=='door_open':
            # open dark doorway on right for most locations
            open_p=ease(p)
            dx=lerp(535,625,open_p)
            d.rectangle([520,285,678,900],fill=(4,4,10),outline=(105,70,42),width=10)
            d.polygon([(dx,300),(668,330),(668,885),(dx,900)],fill=(105,68,42),outline=(60,38,24))
            if ghost_level>=2: draw_ghost(d,548,900,0.74,int(235*clamp((p-0.25)/0.5)),ghost_level>=3,math.sin(t*2)*7)
            draw_hero(d,285,ground,t,'scared',mouth,'scared',1,1,False)
        elif act=='ghost_closeup':
            draw_ghost(d,360+math.sin(t*55)*6*p,1080,lerp(1.25,1.85,ease(p)),245,True,0)
            draw_hero(d,360,1245,t,'scared',mouth,'scared',0.72,1,False)
        elif act=='walk':
            x=lerp(175,430,ease(p)); draw_hero(d,x,ground,t,'walk',mouth,'scared',1,1,b['speaker']=='friend')
            if ghost_level>=2: draw_ghost(d,x-205,ground,0.9,205,False,math.sin(t*2.4)*8)
        elif act=='run':
            x=lerp(220,520,ease(p)); draw_hero(d,x,ground,t,'run',mouth,'scared',1,1,False)
            if ghost_level>=2: draw_ghost(d,x-225,ground,1.02,225,ghost_level>=3,math.sin(t*3)*9)
        elif act=='look_back':
            x=lerp(250,390,ease(p)); draw_hero(d,x,ground,t,'walk',mouth,'scared',1,-1,False)
            if ghost_level>=1: draw_ghost(d,x+215,ground,0.95,220,ghost_level>=3,math.sin(t*2.2)*8)
        elif act=='knock':
            draw_hero(d,390,ground,t,'point',mouth,'scared',1,1,False)
            if p>0.35:
                for i in range(3): d.arc([500-i*18,500-i*18,590+i*18,590+i*18],300,60,fill=(255,220,130),width=5)
            if ghost_level>=2: draw_ghost(d,610,ground,0.8,180,False)
        elif act=='sit':
            draw_hero(d,285,ground,t,'sit',mouth,'scared',1,1,b['speaker']=='friend')
            if ghost_level>=2: draw_ghost(d,585,ground,0.9,215,False)
        elif act=='fall':
            draw_hero(d,360,ground,t,'fall',mouth,'scared',1,1,False)
            if ghost_level>=2: draw_ghost(d,590,ground,1.0,225,True)
        elif act=='point':
            draw_hero(d,285 if loc=='bathroom' else 315,ground,t,'point',mouth,'scared',1,1,False)
            if ghost_level>=2: draw_ghost(d,590,ground,0.95,220,ghost_level>=3)
        elif act=='scared':
            draw_hero(d,(285 if loc=='bathroom' else 320)+math.sin(t*42)*3,ground,t,'scared',mouth,'scared',1,1,False)
            if ghost_level>=2: draw_ghost(d,590,ground,1.0,225,ghost_level>=3)
        else:
            draw_hero(d,285 if loc=='bathroom' else 330,ground,t,'stand',mouth,'scared',1,1,b['speaker']=='friend')
            if ghost_level>=2: draw_ghost(d,590,ground,0.95,220,ghost_level>=3)
        if loc=='bathroom' and act!='mirror':
            draw_hero(d,405,610,t-0.7,'stand',0,'scared',0.72,-1,False,True)
            d.rounded_rectangle([215,130,505,610],28,outline=(225,240,245),width=8)
        if loc=='bedroom' and act in ('sleep_phone','sit','stand','scared','point','door_open'):
            d.polygon([(190,820),(610,840),(650,1015),(150,1015)],fill=(42,48,78),outline=(20,25,45))
            for x in range(275,610,85): d.line([(x,855),(x+32,995)],fill=(58,66,100),width=5)
        # fog
        for i in range(4):
            y=1060+i*48; x=math.sin(t*0.7+i)*55
            d.ellipse([-130+x,y,350+x,y+62],fill=(180,200,225,16)); d.ellipse([340-x,y+12,820-x,y+74],fill=(180,200,225,13))
        if ghost_level>=2: d.rectangle([0,0,W,H],fill=(0,0,12,34))
    d=ImageDraw.Draw(img,'RGBA')
    # part label only at start of each part, handled by caller through prop? small corner label first beat
    # dialogue subtitle only
    if speaking and b['dialogue']:
        text=b['dialogue']; f=font(40)
        bbox=d.textbbox((0,0),text,font=f); tw=bbox[2]-bbox[0]
        x0=max(28,(W-tw)//2-24); x1=min(W-28,(W+tw)//2+24)
        d.rounded_rectangle([x0,1115,x1,1195],24,fill=(0,0,0,175),outline=(255,255,255,90),width=2)
        d.text((W//2,1155),text,font=f,fill=(255,240,170),anchor='mm')
    return img

def draw_end(series_title,part_no,t,p):
    img=Image.new('RGB',(W,H),(5,6,12)); d=ImageDraw.Draw(img,'RGBA')
    draw_ghost(d,360,900,1.35,235,part_no<4,math.sin(t*2)*6)
    label=f'PART {part_no+1}' if part_no<4 else 'THE END'
    d.rounded_rectangle([170,960,550,1075],28,fill=(0,0,0,190),outline=(255,210,90),width=5)
    d.text((360,1018),label,font=font(64),fill=(255,220,120),anchor='mm')
    d.text((360,1135),series_title.upper(),font=font(34),fill=(235,240,248),anchor='mm')
    if part_no<4: d.text((360,1190),'Search in feed',font=font(30,False),fill=(180,195,215),anchor='mm')
    return img

# ---------------- audio ----------------
VOICES={'hero':'am_adam','friend':'af_heart','mother':'bf_emma','ghost':'bm_george','duplicate':'am_adam'}
SPEEDS={'hero':0.96,'friend':0.98,'mother':0.94,'ghost':0.80,'duplicate':0.86}

def dialogue_clips(beats):
    lines=[(i,b) for i,b in enumerate(beats) if b['dialogue'] and b['speaker']!='none']
    clips={}
    if os.environ.get('DRY_RUN')=='1':
        sr=44100
        for i,b in lines:
            dur=max(0.8,min(2.6,0.35+len(b['dialogue'].split())*0.34)); x=np.arange(int(sr*dur))/sr
            clips[i]=(0.12*np.sin(2*np.pi*(150 if b['speaker']!='ghost' else 90)*x)*np.sin(np.pi*x/dur)).astype(np.float32)
        return clips
    import torch
    if not hasattr(torch.jit,'script'):
        torch.jit.script=lambda fn=None,*a,**k: fn if fn is not None else (lambda f:f)
    from kokoro import KPipeline
    pipeline=KPipeline(lang_code='a')
    for i,b in lines:
        text=re.sub(r"[^A-Za-z0-9 .,!?'-]",' ',b['dialogue'])
        chunks=[]
        for _,_,audio in pipeline(text,voice=VOICES.get(b['speaker'],'am_adam'),speed=SPEEDS.get(b['speaker'],0.95)):
            if hasattr(audio,'numpy'): audio=audio.numpy()
            chunks.append(np.asarray(audio,dtype=np.float32))
        if chunks:
            audio=np.concatenate(chunks)
            # Kokoro 24k -> 44.1k
            old=np.arange(len(audio)); new=np.linspace(0,len(audio)-1,int(len(audio)*44100/24000))
            clips[i]=np.interp(new,old,audio).astype(np.float32)
            print('Dialogue ready',b['speaker'],b['dialogue'])
    return clips

def make_audio(beats,clips,duration,path):
    sr=44100; n=int(sr*duration); tt=np.arange(n)/sr
    audio=0.030*np.sin(2*np.pi*52*tt)+0.015*np.sin(2*np.pi*78*tt)+0.005*np.random.randn(n)
    def add(start,samples,vol=1.0,echo=False):
        i0=int(start*sr); i1=min(n,i0+len(samples))
        if i1>i0: audio[i0:i1]+=samples[:i1-i0]*vol
        if echo:
            j0=i0+int(0.18*sr); j1=min(n,j0+len(samples))
            if j1>j0: audio[j0:j1]+=samples[:j1-j0]*vol*0.35
    def tone(start,dur,freq,amp=0.16):
        x=np.arange(int(sr*dur))/sr; add(start,(amp*np.sin(2*np.pi*freq*x)*(np.sin(np.pi*x/dur)**2)).astype(np.float32))
    for i,b in enumerate(beats):
        start=i*BEAT_SECONDS
        if b['action']=='phone_closeup': tone(start+0.25,0.16,880,0.14); tone(start+0.5,0.16,880,0.14)
        if b['action']=='knock':
            for k in range(3): tone(start+1.0+k*0.42,0.14,72,0.34)
        if b['action']=='door_open':
            x=np.arange(int(sr*2.2))/sr; f=185-80*x/2.2+15*np.sin(2*np.pi*7*x)
            add(start+0.7,(0.04*np.sin(2*np.pi*np.cumsum(f)/sr)*np.sin(np.pi*x/2.2)).astype(np.float32))
        if b['ghost']>=2:
            for s in np.arange(start+0.5,start+BEAT_SECONDS,0.85): tone(s,0.15,55,0.28); tone(s+0.2,0.12,50,0.20)
        if i in clips:
            add(start+0.75,clips[i],0.95,b['speaker'] in ('ghost','duplicate'))
    # suspense sting at end
    start=duration-END_SECONDS
    x=np.arange(int(sr*1.1))/sr
    add(start,(0.20*np.sin(2*np.pi*110*x)+0.16*np.sin(2*np.pi*116*x)+0.10*np.random.randn(len(x)))*np.exp(-x*2.4))
    audio=np.clip(audio,-0.94,0.94)
    with wave.open(str(path),'wb') as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr); wf.writeframes((audio*32767).astype(np.int16).tobytes())

def ffmpeg_encoder():
    try:
        out=subprocess.run(['ffmpeg','-hide_banner','-encoders'],capture_output=True,text=True).stdout
        return 'libx264' if 'libx264' in out else 'mpeg4'
    except Exception: return 'mpeg4'

def render(series,part_no):
    beats=series['parts'][part_no-1]
    duration=len(beats)*BEAT_SECONDS+END_SECONDS
    clips=dialogue_clips(beats)
    audio_path=OUT/'audio.wav'; make_audio(beats,clips,duration,audio_path)
    final=OUT/'final.mp4'; enc=ffmpeg_encoder()
    codec=['-c:v','libx264','-preset','veryfast','-crf','20'] if enc=='libx264' else ['-c:v','mpeg4','-q:v','3']
    cmd=['ffmpeg','-loglevel','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s',f'{W}x{H}','-r',str(FPS),'-i','-','-i',str(audio_path),'-map','0:v','-map','1:a']+codec+['-pix_fmt','yuv420p','-c:a','aac','-b:a','160k','-shortest','-movflags','+faststart',str(final)]
    proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    previews=[]
    try:
        for frame in range(int(duration*FPS)):
            t=frame/FPS
            if t>=len(beats)*BEAT_SECONDS:
                img=draw_end(series['title'],part_no,t,clamp((t-len(beats)*BEAT_SECONDS)/END_SECONDS))
            else:
                i=min(len(beats)-1,int(t//BEAT_SECONDS)); local=t-i*BEAT_SECONDS; p=local/BEAT_SECONDS
                speaking=i in clips and 0.75<=local<=3.55
                img=draw_beat(series['title'],part_no,beats[i],t,p,speaking)
                if i==0 and local<1.6:
                    d=ImageDraw.Draw(img,'RGBA'); label=f"{series['title'].upper()}  •  PART {part_no}"
                    d.rounded_rectangle([28,34,28+min(610,28+len(label)*19),102],20,fill=(0,0,0,165),outline=(255,210,90,180),width=3)
                    d.text((48,68),label,font=font(31),fill=(255,225,150),anchor='lm')
            if frame%(FPS*4)==FPS: previews.append(img.resize((180,320)))
            proc.stdin.write(img.tobytes())
    finally:
        if proc.stdin: proc.stdin.close()
    err=proc.stderr.read().decode() if proc.stderr else ''
    if proc.wait()!=0: raise RuntimeError('Render failed: '+err[-1500:])
    if previews:
        sheet=Image.new('RGB',(180*len(previews),320),(0,0,0))
        for i,im in enumerate(previews): sheet.paste(im,(i*180,0))
        sheet.save(OUT/'preview.jpg',quality=88)
    print('Video ready',final,round(duration,1),'seconds')
    return final

# ---------------- YouTube ----------------

def youtube_client():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds=Credentials(None,refresh_token=env_clean('YT_REFRESH_TOKEN'),client_id=env_clean('YT_CLIENT_ID'),client_secret=env_clean('YT_CLIENT_SECRET'),token_uri='https://oauth2.googleapis.com/token',scopes=['https://www.googleapis.com/auth/youtube.upload'])
    return build('youtube','v3',credentials=creds)

def check_login():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    creds=Credentials(None,refresh_token=env_clean('YT_REFRESH_TOKEN'),client_id=env_clean('YT_CLIENT_ID'),client_secret=env_clean('YT_CLIENT_SECRET'),token_uri='https://oauth2.googleapis.com/token',scopes=['https://www.googleapis.com/auth/youtube.upload'])
    creds.refresh(Request()); print('YouTube login OK')

def upload(series,part_no,video_path,state):
    from googleapiclient.http import MediaFileUpload
    yt=youtube_client(); title_base=series['title']
    title=f"{title_base} | Part {part_no}" + (' Final' if part_no==4 else '') + ' 😱 #Shorts'
    next_line=f"Search: {title_base} Part {part_no+1}" if part_no<4 else 'Full story complete. New story next.'
    description=(f"{title_base} Part {part_no} of 4\n{next_line}\nWatch all parts in order on 3AM Tales Vault (@3AMTalesVault).\n\n#Shorts #3AMTalesVault #3AMTales #HorrorShorts #ScaryStory #Part{part_no}")
    body={'snippet':{'title':title[:100],'description':description,'tags':['3AM Tales Vault','3AMTalesVault','horror shorts','scary story',title_base,f'{title_base} Part {part_no}'],'categoryId':'24','defaultLanguage':'en'},'status':{'privacyStatus':'public','selfDeclaredMadeForKids':False,'containsSyntheticMedia':True}}
    media=MediaFileUpload(str(video_path),mimetype='video/mp4',resumable=True,chunksize=8*1024*1024)
    req=yt.videos().insert(part='snippet,status',body=body,media_body=media); resp=None; attempts=0
    while resp is None:
        try: _,resp=req.next_chunk()
        except Exception as e:
            if 'invalid_grant' in str(e): raise
            attempts+=1; print('Upload retry',attempts,e)
            if attempts>=5: raise
            time.sleep(10*attempts)
    video_id=resp['id']; print('Uploaded',f'https://youtube.com/shorts/{video_id}')
    # playlist + comment are best effort; upload scope/token may not allow them
    try:
        current=state.get('current_series') or {}; playlist_id=current.get('playlist_id')
        if not playlist_id:
            pl=yt.playlists().insert(part='snippet,status',body={'snippet':{'title':f'{title_base} | 3AM Tales Vault','description':f'Watch {title_base} Part 1 to Part 4 in order.'},'status':{'privacyStatus':'public'}}).execute()
            playlist_id=pl['id']; current['playlist_id']=playlist_id; state['current_series']=current
        yt.playlistItems().insert(part='snippet',body={'snippet':{'playlistId':playlist_id,'resourceId':{'kind':'youtube#video','videoId':video_id}}}).execute()
        print('Added to playlist',playlist_id)
    except Exception as e: print('Playlist skipped:',e)
    try:
        comment=(f'Part {part_no+1} is next. Search: {title_base} Part {part_no+1} 👀' if part_no<4 else 'Story complete. Which part scared you most?')
        yt.commentThreads().insert(part='snippet',body={'snippet':{'videoId':video_id,'topLevelComment':{'snippet':{'textOriginal':comment}}}}).execute()
        print('Comment posted')
    except Exception as e: print('Comment skipped:',e)
    return video_id,title

def notify(text):
    topic=env_clean('NTFY_TOPIC')
    if not topic: print('Notification skipped: NTFY_TOPIC secret not set'); return
    try:
        requests.post(f'https://ntfy.sh/{topic}',data=text.encode('utf-8'),headers={'Title':'3AM Tales Vault','Priority':'high','Tags':'ghost'},timeout=20)
        print('Phone notification sent')
    except Exception as e: print('Notification failed:',e)

# ---------------- main ----------------

def main():
    state=load_state(); state.setdefault('used_titles',[]); state.setdefault('history',[])
    event=os.environ.get('GITHUB_EVENT_NAME','manual')
    slot=current_slot()
    if event=='schedule' and os.environ.get('DRY_RUN')!='1':
        if not slot:
            print('Scheduled run outside posting window. Skipping duplicate/late run.'); return
        if state.get('last_slot')==slot:
            print('This slot already posted:',slot); return
    current=state.get('current_series')
    if not current or not current.get('series') or int(current.get('next_part',1))>4:
        used=state.get('used_titles',[])
        try: series=fallback_series(used) if os.environ.get('DRY_RUN')=='1' else gemini_series(used)
        except Exception as e:
            print('Using fallback series:',e); series=fallback_series(used)
        current={'series':series,'next_part':1,'playlist_id':None,'video_ids':[]}
        state['current_series']=current; save_state(state)
    series=current['series']; part_no=int(current.get('next_part',1))
    print('Posting series:',series['title'],'Part',part_no,'of 4')
    if os.environ.get('DRY_RUN')!='1': check_login()
    video=render(series,part_no)
    if os.environ.get('DRY_RUN')=='1':
        print('DRY RUN complete. No upload.'); return
    video_id,title=upload(series,part_no,video,state)
    current.setdefault('video_ids',[]).append(video_id)
    state['history'].append({'title':title,'video_id':video_id,'part':part_no,'date':datetime.now(timezone.utc).isoformat()})
    state['history']=state['history'][-200:]
    if slot: state['last_slot']=slot
    if part_no>=4:
        if series['title'] not in state['used_titles']: state['used_titles'].append(series['title'])
        state['used_titles']=state['used_titles'][-200:]
        state['current_series']=None
        notify(f"Posted: {title}\nStory complete. New story next.\nhttps://youtube.com/shorts/{video_id}")
    else:
        current['next_part']=part_no+1; state['current_series']=current
        notify(f"Posted: {title}\nNext: {series['title']} Part {part_no+1}\nhttps://youtube.com/shorts/{video_id}")
    save_state(state)
    print('Done. Next run posts the next part automatically.')

if __name__=='__main__':
    main()
