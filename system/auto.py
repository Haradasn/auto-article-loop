#!/usr/bin/env python3
"""テーマの一言から記事を仕上げる。順番、合否、停止はここが決める。
  auto.py run  RUN_DIR "テーマ"   … claude コマンドで最後まで動かす
  auto.py new  RUN_DIR "テーマ"   … 作業場所だけ作る
  auto.py next RUN_DIR            … 次にAIへ渡す仕事を並べる（別の動かし方をするとき）
"""
import sys,os,re,json,random,shutil,csv,datetime,subprocess,unicodedata,itertools
from pathlib import Path
KIT=Path(__file__).resolve().parent
MSG="作業フォルダー: {d}\n作業フォルダーの TASK.md に書かれた作業をしてください。\nほかのフォルダーは読まない。一時ファイルも作業フォルダーの中に作る。{web}ほかのエージェントは使わない。何も入れない。返事は「終わりました」だけ。"
WEB={True:"ウェブ検索とウェブページの取得は使ってよい。",False:"ウェブ検索は使わない。"}
MAX_REWRITE,MAX_TRY,MAX_JOBS=2,3,95  # 書き直し、同じ仕事のやり直し、1本に使うAIの仕事の上限
MAX_TRIM,TRIM_LEN,TRIM_NUM=2,2400,.6  # 削り直し、削った後の字数の上限、残してよい数字の割合
class Need(Exception): pass
class Stop(Exception): pass

class Run:
  def __init__(s,root):
    s.root=Path(root).resolve(); s.J=s.root/'jobs'; s.sp=s.root/'state.json'
    s.st=json.loads(s.sp.read_text()) if s.sp.exists() else {}
    s.log=[]
  def save(s): s.sp.write_text(json.dumps(s.st,ensure_ascii=False,indent=1))
  def coin(s,key,n):
    r=s.st.setdefault('rand',{})
    if key not in r: x=list(range(n)); random.SystemRandom().shuffle(x); r[key]=x; s.save()
    return r[key]
  def job(s,name,role,inputs,outputs,web=False):
    d=s.J/name
    if not d.exists():
      if s.J.exists() and len(list(s.J.iterdir()))>=MAX_JOBS: raise Stop(f'AIの仕事が上限の{MAX_JOBS}回に届いた')
      d.mkdir(parents=True)
      for f,c in inputs.items():
        (d/f).parent.mkdir(parents=True,exist_ok=True)
        if isinstance(c,Path): shutil.copy(c,d/f)
        else: (d/f).write_text(c if isinstance(c,str) else json.dumps(c,ensure_ascii=False,indent=1))
      (d/'TASK.md').write_text((KIT/'roles'/f'{role}.md').read_text())
    ok=True
    for o in outputs:
      p=d/o
      if not p.exists() or (not p.read_text().strip()): ok=False
      elif o.endswith('.json'):
        try: json.loads(p.read_text())
        except ValueError: p.rename(d/(o+f'.bad{random.randrange(9999)}')); ok=False
    if not ok: raise Need([dict(name=name,dir=str(d),web=web,role=role)])
    return d
  def par(s,*thunks):
    res,need=[],[]
    for t in thunks:
      try: res.append(t())
      except Need as e: need+=e.args[0]
    if need: raise Need(need)
    return res
J=lambda p:json.loads(Path(p).read_text())
norm=lambda t:unicodedata.normalize('NFKC',t).replace(',','')

HOLDBACK=['閉じないで','後でします','後ほど','後で説明','後で話','後述','最後まで読','読み進めて','いかがでし','ぜひ参考','近年']
FAKE=[r'(使って|試して|履いて|着けて|触って|飲んで|食べて|乗って|買って)(み(た|まし|ると|て)|いて(感|気)|(わか|分か)った)',r'(友人|知人|妻|夫|息子|娘)(が|は|に|の家)',r'(我が家|わが家|筆者宅)で',r'口コミ(で|に)は?']
nums=lambda t:re.findall(r'\d+(?:\.\d+)?',norm(t))
size=lambda t:(len(re.sub(r'\s','',t)),len(nums(t)))
def check_trim(text,before,lim):
  n,k=size(text); old=set(nums(before)); hard=[]
  if n>lim[0]: hard.append(f'字数が{n}字。{lim[0]}字以下にする（要らない話を消す）')
  if k>lim[1]: hard.append(f'数字が{k}個。{lim[1]}個以下にする（答えが変わらない数字を消す）')
  new=sorted({x for x in nums(text) if float(x)>12 and x not in old},key=float)
  if new: hard.append('削る前の版に無い数字がある: '+'、'.join(new))
  return hard
def check(text,facts_md,table):
  hard=[]; n=len(re.sub(r'\s','',text))
  if not 1700<=n<=3200: hard.append(f'字数が{n}字。1,700〜3,200字にする')
  if not text.lstrip().startswith('# '): hard.append('1行目が「# 」の題名でない')
  if '【広告の表示】' not in text: hard.append('【広告の表示】がない')
  if not re.search(r'【リンク[:：]',text): hard.append('【リンク: 型番】がない')
  if table and len(re.findall(r'^\|[\s:|-]+\|\s*$',text,re.M))<2: hard.append('条件から候補を引ける早見表と、候補を横に並べた比較表の、2つの表がそろっていない')
  hard+=[f'引き止め、または決まり文句「{w}」がある' for w in HOLDBACK if w in text]
  for p in FAKE:
    for m in re.finditer(p,text): hard.append('体験したように読めるかもしれない文: …'+text[max(0,m.start()-15):m.end()+15].replace('\n',' ')+'…。体験を装っていれば直し、そうでなければ言い方を変える')
  t,f=norm(text),norm(facts_md); known=set(re.findall(r'\d+(?:\.\d+)?',f)); v={float(k) for k in known}
  conv={round(x*m,4) for x in v for m in (1,10,.1,100,.01,1000,.001)}
  num=sorted({x for x in re.findall(r'\d+(?:\.\d+)?',t) if float(x)>12 and round(float(x),4) not in conv},key=float)
  mod=sorted({m for m in re.findall(r'[A-Za-z]{1,8}-?\d[A-Za-z0-9-]*',t) if m not in f})
  return n,hard,{'資料に見当たらない数字':num,'資料に見当たらない型番のような語':mod}

def table_md(rows): return '\n'.join('- '+r for r in rows)
def flow(R):
  theme=R.st['theme']; date=R.st['date']; out=R.root/'out'; out.mkdir(exist_ok=True)
  log=R.log.append; common=(KIT/'rules_common.txt').read_text()
  # 1 企画 → 2 お手本、3 資料
  reader=f"「{theme}」で検索してきた人。この分野には詳しくない。\n"  # 選ぶ役の読者。テーマだけから作り、企画の読者は渡さない
  people=J(R.job('00_people','people',{'THEME.txt':theme},['people.json'])/'people.json')
  star=J(R.job('00_star','star',{'THEME.txt':theme,'people.json':people},['star.json'])/'star.json')  # 読みに来た物＝主役
  log(f"主役: {star['star']} / 条件: {star['main']} / 脇役: {'、'.join(star['side'])}")
  plan_d=R.job('01_plan','plan',{'THEME.txt':theme,'DATE.txt':date,'star.json':star},['plan.json'],True)
  plan=J(plan_d/'plan.json'); ids={'THEME.txt':theme,'people.json':people,'star.json':star}
  for r in range(3):
    dr=J(R.job(f'01_drift_{r}','drift_plan',{**ids,'plan.json':plan},['drift.json'])/'drift.json')
    log(f"企画のずれ{r+1}回目: "+('なし' if dr['ok'] else '取りこぼし: '+'、'.join(m['who'] for m in dr['missed'])))
    if dr['ok'] or r==2: break
    plan=J(R.job(f'01_replan_{r}','replan',{'THEME.txt':theme,'DATE.txt':date,'plan.json':plan,'drift.json':dr,'star.json':star},['plan_new.json'],True)/'plan_new.json')
  (out/'plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=1))
  good_d,facts_d=R.par(lambda:R.job('02_models','models',{'plan.json':plan},['good.md'],True),
                       lambda:R.job('03_facts','facts',{'plan.json':plan,'DATE.txt':date,'star.json':star},['facts.json'],True))
  good=(good_d/'good.md').read_text().split('# 見た記事')[0]
  raw=J(facts_d/'facts.json'); claims={}; k=0; groups=[]
  for i,it in enumerate(raw['items']+[{'name':'共通','model':'','status':'','facts':raw.get('general',[])}]):
    g={}
    g_items=[{'text':f"状態: {it['status']}（{date}の時点）",'condition':'','url':it['facts'][0]['url'],'kind':'status'}] if it['model'] and it['facts'] else []
    for x in g_items+it['facts']:
      k+=1; g[f'F{k}']=claims[f'F{k}']=dict(item=i,name=it['name'],model=it['model'],text=x['text'],condition=x.get('condition',''),url=x['url'])
    if g: groups.append(g)
  aud=R.par(*[lambda g=g,i=i:R.job(f'04_audit_{i+1}','audit',{'claims.json':g},['audit.json'],True) for i,g in enumerate(groups)])
  A={}; [A.update(J(d/'audit.json')) for d in aud]
  keep={}; dropped=[]
  for f,c in claims.items():
    a=A.get(f,{'result':'unseen','why':'結果なし'}); c=dict(c)
    if a['result']=='wrong' and a.get('text'): c['text']=a['text']; c['fixed']=True
    elif a['result']!='ok': dropped.append({**c,'id':f,'why':a.get('why','')}); continue
    if a.get('condition'): c['condition']=a['condition']
    keep[f]=c
  by={}; [by.setdefault(c['item'],[]).append((f,c)) for f,c in keep.items()]
  prod={i:v for i,v in by.items() if v[0][1]['model'] and len(v)>=4}; gen=by.get(len(raw['items']),[])
  log(f"事実: 集めた{len(claims)}、確認して残した{len(keep)}、直した{sum('fixed' in c for c in keep.values())}、捨てた{len(dropped)}。製品{len(prod)}")
  if len(prod)<3: raise Stop('確かめられた製品が3つ未満で、比べる記事にならない')
  line=lambda f,c:f"- {c['text']}"+(f"（条件: {c['condition']}）" if c['condition'] else '')+f" [{f}]"
  fm=f'# 使える事実（全部、{date}に元のページで確かめた。価格はこの日に見た表示）\n'
  for i,v in prod.items(): fm+=f"\n## {v[0][1]['name']} / 型番: {v[0][1]['model']}\n"+'\n'.join(line(f,c) for f,c in v)+'\n'
  fm+='\n## 共通\n'+'\n'.join(line(f,c) for f,c in gen)+'\n\n## 確かめられなかったこと（書かない）\n'+table_md(raw.get('missing',[]))+'\n'
  fm+='\n[F番号] は整理用。記事には書かない\n'
  used={f:c for v in list(prod.values())+[gen] for f,c in v}
  (out/'facts.md').write_text(fm)
  brief=f"# お題: {theme}\nブログに載せる紹介記事を1本書く。今日は{date}。\n- 読む人: {plan['reader']}\n- 目的: 最後まで読みたくなり、読み終えたとき次が決められること: {plan['decide']}\n- 早いうちに答える疑問（資料で答えられる物だけ。答えられない物は触れない）:\n"+''.join(f'  - {q}\n' for q in plan['first_questions'])+f"- 選ぶ分かれ目: {'、'.join(plan['axes'])}\n- 全製品を同じ重さで紹介しなくてよいし、外してもよい。外した理由は短く書く\n- 主役（この一言で検索した人が読みに来た物）: {star['star']}。主役に入る品: {star['main']}。最初の画面から主役の話をし、記事の半分以上を主役に使う。脇役（短く済ませる）: {'、'.join(star['side'])}\n- 主役について答えること: {'、'.join(star['wants'])}\n- 主役の新しい点は、性能の名前で終わらせず、使う場面で何が変わるかを普通の言葉で書く。資料から言える範囲に限る\n- 薦め方: 迷っている人に薦める1つを、主役の品から選び、早めに言い切る。脇役の品のほうが得な人がいれば、隠さずに、どんな人がいくら得かを1か所で書く。続けて、こだわりが違う人の行き先を、条件1つに候補1つで示す。全部で6つまで。条件は、読む人が自分ですぐ答えられる物だけ。後から新しい候補を足さない\n- 表を2つ入れる: 条件から候補を引ける早見表（6行まで。前の方に置く）と、候補を主な項目（価格を含む）で横に並べた比較表\n- 数字と注記を詰め込まない。本文の数字は、選ぶ答えが変わる物だけ。細かい条件は、意味を変えずに表の下か最後の確認の節へまとめる\n- 書かないこと: {'、'.join(plan['never'])}\n{common}"
  plain=f"# お題: {theme}\nブログに載せるアフィリエイト記事を1本書く。今日は{date}。\n{common}"
  base={'brief.md':brief,'facts.md':fm}
  # 4 切り口3つ、3本、丸投げ版
  ang=J(R.job('05_angles','angles',{**base,'good.md':good,'star.json':star},['angles.json'])/'angles.json')[:3]
  for r in range(3):
    dr=J(R.job(f'05_drift_{r}','drift_angles',{**ids,'angles.json':ang},['drift.json'])/'drift.json')
    log(f"切り口のずれ{r+1}回目: 広さが足りる案 {sum(bool(x['ok']) for x in dr['angles'])}/{len(ang)}")
    if all(x['ok'] for x in dr['angles']): break
    if r==2:
      wide=[a for a,x in zip(ang,dr['angles']) if x['ok']]; ang=wide or ang; break  # 広い案だけで書く
    ang=J(R.job(f'05_reangles_{r}','reangles',{**base,'good.md':good,'old_angles.json':ang,'drift.json':dr,'star.json':star},['angles.json'])/'angles.json')[:3]
  w=R.par(*[lambda i=i,a=a:R.job(f'06_write_{i+1}','write',{**base,'good.md':good,'angle.json':a},['article.md']) for i,a in enumerate(ang)],
          lambda:R.job('06_write_plain','write_plain',{'brief.md':plain,'facts.md':fm},['article.md']))
  drafts=w[:-1]; plain_raw=w[-1]/'article.md'
  def rank(j):
    o=R.coin(f'rank{j}',len(drafts)); d=R.job(f'07_rank_{j}','rank',{'reader.md':reader,**{'ABC'[p]+'.md':drafts[x]/'article.md' for p,x in enumerate(o)}},['result.json'])
    r=J(d/'result.json'); return {ax:[o['ABC'.index(c.strip()[0])] for c in r[ax]] for ax in ('read','decide')}
  rk=R.par(lambda:rank(1),lambda:rank(2)) if len(drafts)>1 else [dict(read=[0],decide=[0])]*2
  pts={x:sum(r[ax].index(x) for r in rk for ax in ('read','decide')) for x in range(len(drafts))}
  order=sorted(pts,key=lambda x:(pts[x],R.coin('tie',len(drafts))[x])); log(f"3本の順位点（小さいほど上）: {pts}。切り口: "+' / '.join(a['view'] for a in ang))
  # 5 関門
  def gate(name,path,table=True):
    path=Path(path)
    for r in range(3):
      n,hard,flags=check(path.read_text(),fm,table)
      e=J(R.job(f'{name}_facts{r}','check_facts',{'article.md':path,'facts.md':fm,'flags.json':flags},['facts_errors.json'])/'facts_errors.json')['errors']
      hv=[x for x in e if x.get('heavy')]
      if not hard and (not e or (r and not hv)):
        R.light=[*getattr(R,'light',[]),*[(name,x['quote'],x['why']) for x in e]]; return path,r
      if r==2: return (None,[*hard,*[x['quote'] for x in hv]])
      d=R.job(f'{name}_fix{r}','gatefix',{'article.md':path,'original.md':path,'problems.json':{'形の問題':hard,'事実の問題':e},**base},['article.md'],)
      if (d/'article.md').read_text()==(d/'original.md').read_text(): raise Need([dict(name=f'{name}_fix{r}',dir=str(d),web=False,role='gatefix')])
      path=d/'article.md'
  def first():
    for x in order:
      p,r=gate(f'08_gate_draft{x+1}',drafts[x]/'article.md')
      if p: log(f'最初の版: {x+1}本目（関門で直した回数 {r}）'); return p
      log(f'{x+1}本目は関門を通らず: {r}')
    raise Stop('3本とも事実か形の関門を通らない')
  v0,pg=R.par(first,lambda:gate('08_gate_plain',plain_raw,False))
  plain_p=pg[0] or plain_raw; (out/'plain.md').write_text(Path(plain_p).read_text()); (out/'v0.md').write_text(Path(v0).read_text())
  def pair(name,new,old,n):
    def one(j):
      o=R.coin(name,2) if j%2==0 else R.coin(name,2)[::-1]; fs=[new,old]
      d=R.job(f'{name}_{j+1}','pair',{'reader.md':reader,'A.md':fs[o[0]],'B.md':fs[o[1]]},['result.json']); r=J(d/'result.json')
      isnew=lambda ax:o['AB'.index(r[ax].strip()[0])]==0
      return dict(read=isnew('read'),decide=isnew('decide'),r=r,new='AB'[o.index(0)])
    return R.par(*[lambda j=j:one(j) for j in range(n)])
  def trimfix(name,path,problems):  # 削った後の直し。増やさない
    d=R.job(name,'trimfix',{'article.md':path,'original.md':path,'problems.json':problems,'facts.md':fm,'limit.txt':f'字数: {lim[0]}字、数字: {lim[1]}個\n'},['article.md'])
    if (d/'article.md').read_text()==(d/'original.md').read_text(): raise Need([dict(name=name,dir=str(d),web=False,role='trimfix')])
    return d/'article.md'
  # 6-8 丸投げ版に両方の項目で勝つまで直すループ
  def versus(tag,p):
    vs=pair(f'13_vs_plain_{tag}',p,Path(plain_p),3); sc=(sum(v['read'] for v in vs),sum(v['decide'] for v in vs))
    why='\n\n'.join(f"読者{j+1}: この版は{v['new']}。最後まで読みたい={v['r']['read']}（{v['r']['read_margin']}）、絞りやすい={v['r']['decide']}（{v['r']['decide_margin']}）。{v['r']['reason']} Aの問題: {v['r']['A_problem']} Bの問題: {v['r']['B_problem']}" for j,v in enumerate(vs))
    log(f'{tag} と丸投げ版: 読みたい{sc[0]}/3 絞りやすい{sc[1]}/3'); return sc,why
  key=lambda s:(min(s),sum(s)); win=lambda s:min(s)>=2
  def starcheck(tag,p):  # 主役の話が何割かを、字数で数える
    c=J(R.job(f'14_star_{tag}','star_check',{'THEME.txt':theme,'star.json':star,'article.md':p},['star_check.json'])/'star_check.json'); t=p.read_text(); sec={'書き出し':0}; h=None
    for l in t.splitlines():
      if re.match(r'#{2,} ',l): h=l.lstrip('# ').strip(); sec[h]=0
      elif re.match(r'# ',l) and h is None: h='書き出し'
      elif h: sec[h]+=len(re.sub(r'\s','',l))
    k={}
    for x in c['sections']:
      n=next((v for q,v in sec.items() if q==x['heading'].lstrip('# ').strip()),0); k[x['kind']]=k.get(x['kind'],0)+n
    m,w=k.get('主役',0),k.get('脇役',0); al=sum(sec.values()); c['主役の割合']=f'主役と脇役の話のうち{round(100*m/max(1,m+w))}%、記事全体の{round(100*m/max(1,al))}%'
    log(f"{tag} の主役: {c['主役の割合']}。薦める1つは主役か: {c['first']}。答えていないこと{len(c['unanswered'])}"); return c
  best,bn=Path(v0),'v0'; bs,bw=versus('v0',best); rej=None; hold=[]; sc=starcheck('v0',best)
  for n in range(1,MAX_REWRITE+1):  # 1回は、勝っていても不満を直す。2回目は、まだ勝てていないときだけ
    if n>1 and win(bs): break
    inp={**base,'good.md':good,'best.md':best,'star.json':star,'star_check.json':sc,'complaints.md':f'この版の結果: 読みたい{bs[0]}/3、絞りやすい{bs[1]}/3\n\n'+bw,'plain.md':Path(plain_p)}
    if rej: inp['rejected/article.md'],inp['rejected/reason.md']=rej
    fx=R.job(f'11_fix_{n}','grumble',inp,['article.md','changes.md'])
    p,r=gate(f'12_gate_{n}',fx/'article.md')
    if not p: rej=(fx/'article.md','事実か形の関門を通らなかった: '+'、'.join(map(str,r))); log(f'不満の直し{n}: 関門で落ちた'); continue
    (out/f'v{n}.md').write_text(p.read_text()); ts=pair(f'13_v{n}_vs_before',p,best,3); rd,dc=sum(v['read'] for v in ts),sum(v['decide'] for v in ts)
    log(f'不満の直し{n}: 直す前と比べて 読みたい{rd}/3 絞りやすい{dc}/3')
    s2,w2=versus(f'v{n}',p) if rd>=2 else ((0,0),'（比べていない）')
    if rd>=2 and s2[1]>=2: best,bn,bs,bw,rej=p,f'v{n}',s2,w2,None; log(f'不満の直し{n}: 採用')
    else: rej=(p,'\n\n'.join(f"読者{j+1}: 直した版は{v['new']}。{v['r']['reason']} Aの問題: {v['r']['A_problem']} Bの問題: {v['r']['B_problem']}" for j,v in enumerate(ts))+'\n\n'+w2); log(f'不満の直し{n}: 不採用')
  # 9 要らない話を削る
  lim=None
  if R.st.get('trim',True):
    base_t=best.read_text(); n0,k0=size(base_t); lim=(TRIM_LEN,int(k0*TRIM_NUM)); cut=None; votes=None
    (out/'before_trim.md').write_text(base_t)
    sk=R.job('20_skip','skip',{'reader.md':reader,'article.md':best,'last_votes.md':bw},['skip.json'])
    for r in range(1,MAX_TRIM+1):
      inp={'reader.md':reader,'article.md':best,'original.md':best,'skip.json':sk/'skip.json','facts.md':fm,'star.json':star,'target.txt':f'字数: いま{n0}字 → 1,900〜{TRIM_LEN:,}字\n数字: いま{k0}個 → {lim[1]}個以下\n'}
      if votes: inp['votes.md'],inp['last_trim.md']=votes
      d=R.job(f'21_trim_{r}','trim',inp,['article.md','cut.md'])
      if (d/'article.md').read_text()==(d/'original.md').read_text(): raise Need([dict(name=f'21_trim_{r}',dir=str(d),web=False,role='trim')])
      q=d/'article.md'; bad=None
      for t in range(3):
        n,hard,flags=check(q.read_text(),fm,True); hard=hard+check_trim(q.read_text(),base_t,lim)
        e=J(R.job(f'22_trim{r}_facts{t}','check_facts',{'article.md':q,'facts.md':fm,'flags.json':flags},['facts_errors.json'])/'facts_errors.json')['errors']
        hv=[x for x in e if x.get('heavy')]
        if not hard and (not e or (t and not hv)): break
        if t==2: bad='、'.join([*hard,*[x['quote'] for x in hv]]); break
        q=trimfix(f'22_trim{r}_fix{t}',q,{'形の問題':hard,'事実の問題':e})
      if bad: log(f'削り{r}回目: 関門で落ちた: {bad}'); votes=('事実か形の関門を通らなかった: '+bad,q); continue
      (out/f'trim{r}.md').write_text(q.read_text()); m=size(q.read_text())
      ts=pair(f'23_trim{r}_vs_before',q,best,3); rd,dc=sum(v['read'] for v in ts),sum(v['decide'] for v in ts)
      log(f'削り{r}回目: {n0}字→{m[0]}字、数字{k0}個→{m[1]}個。削る前と比べて 読みたい{rd}/3 絞りやすい{dc}/3')
      ps,pw=versus(f'trim{r}',q) if rd>=2 else ((0,0),'（比べていない）')
      if rd>=2 and ps[1]>=2: cut=q; log(f'削り{r}回目: 採用'); break
      votes=('\n\n'.join(f"読者{j+1}: 削った版は{v['new']}。最後まで読みたい={v['r']['read']}、絞りやすい={v['r']['decide']}。{v['r']['reason']} Aの問題: {v['r']['A_problem']} Bの問題: {v['r']['B_problem']}" for j,v in enumerate(ts))+'\n\n丸投げ版と比べた結果\n'+pw,q); log(f'削り{r}回目: 不採用')
    if cut: best=cut; bn+='の削った版'
    else: lim=None
  # 10 最後の事実確認
  fj={f:{k:c[k] for k in ('name','model','text','condition','url')} for f,c in used.items()}; unopened=[]; k=0; old_rule=None; extra=[]; before=best.read_text()
  for r in range(3):
    a=J(R.job(f'30_audit_{r}','final_audit',{'article.md':best,'facts.json':fj},['final_errors.json'],True)/'final_errors.json')
    n,hard,_=check(best.read_text(),fm,True); e=a['errors']; unopened=a.get('unopened',[]); add=a.get('add_facts',[])
    if lim: hard=hard+[h for h in check_trim(best.read_text(),best.read_text(),(lim[0]+100,lim[1]+5))]
    log(f"最後の事実確認{r+1}回目: 確かめた文{a.get('checked')}、問題{len(e)}、開けなかった{len(unopened)}、出典を見つけてメモに足した事実{len(add)}")
    now=best.read_text()  # 前の決まりで数えると重くなる、最初のメモに無い事実のうち、いまの記事にある物
    extra+=[(x,x.get('in_article')) for x in add]
    inart=lambda x,q:x['quote'] in now if q else any(float(m)>12 and m in nums(now) and m not in nums(before) for m in nums(x['text']))
    for x in add:
      k+=1; fj[f'A{k}']={'name':'最後の確認で足した事実','model':'','text':x['text'],'condition':x.get('condition',''),'url':x['url']}; used[f'A{k}']=dict(fj[f'A{k}'])
      if k==1: fm+='\n## 最後の確認で、元のページを見て足した事実\n'
      fm+=line(f'A{k}',fj[f'A{k}'])+'\n'
    base['facts.md']=fm
    hv=[x for x in e if x.get('heavy')]; old_rule=[*[x['quote'] for x in hv],*[x['quote'] if q else x['text'] for x,q in extra if inart(x,q)]]
    log(f'  うち重い物{len(hv)}。前の決まり（メモに無い事実も重い）なら{len(old_rule)}')
    if not hard and (not e or (r and not hv)): R.light=[*getattr(R,'light',[]),*[('最後の確認',x['quote'],x['why']) for x in e]]; break
    if r==2: hold.append(f'最後の事実確認で重い問題が残った: '+'、'.join([x['quote'] for x in hv]+hard)); break
    if lim: best=trimfix(f'30_fix_{r}',best,{'事実の問題':e,'形の問題':hard}); continue
    d=R.job(f'30_fix_{r}','gatefix',{'article.md':best,'original.md':best,'problems.json':{'事実の問題':e,'形の問題':hard},**base},['article.md'])
    if (d/'article.md').read_text()==(d/'original.md').read_text(): raise Need([dict(name=f'30_fix_{r}',dir=str(d),web=False,role='gatefix')])
    best=d/'article.md'
  # 題だけで中身が伝わるか
  text=best.read_text(); title=lambda t:t.lstrip().split('\n')[0].lstrip('# ').strip()
  for r in range(3):
    g=R.job(f'40_title_guess_{r}','title_guess',{'title.txt':title(text)},['guess.json'])
    tj=J(R.job(f'40_title_judge_{r}','title_judge',{'guess.json':g/'guess.json','theme.txt':theme,'aim.md':f"相手: {reader.strip()}\n決められること: {plan['decide']}\n",'article.md':text},['title.json'])/'title.json')
    log(f"題{r+1}: {title(text)} → {'合格' if tj['ok'] else '不合格: '+tj['why']}")
    if tj['ok']: break
    if r==2 or not tj.get('new_title'): hold.append('題だけでは中身が伝わらない'); break
    text=re.sub(r'^\s*# .*',lambda m:'# '+tj['new_title'],text,count=1)
  # 直した後の版で、もう一度だけ丸投げ版と比べる
  fd=out/'final_candidate.md'; fd.write_text(text)
  fs,_=versus('final',fd); starcheck('final',fd)
  if not win(fs): hold.append(f'最後の直しの後、丸投げ版に両方の項目では勝てなかった（読みたい{fs[0]}/3、絞りやすい{fs[1]}/3）')
  # 11 出す物
  (out/'article.md').write_text(text)
  with open(out/'links.csv','w',newline='',encoding='utf-8-sig') as fh:
    cw=csv.writer(fh); cw.writerow(['型番','呼び名','場所（直前の見出し）','リンク'])
    for m in re.finditer(r'【リンク[:：]\s*([^】]+)】',text):
      h=re.findall(r'^#+ .+$',text[:m.start()],re.M); c=next((c for c in used.values() if c['model'] and (c['model'] in m[1] or m[1] in c['model'])),None)
      cw.writerow([m[1],c['name'] if c else '（資料に無い）',h[-1].lstrip('# ') if h else '','']) 
  (out/'sources.md').write_text(f'# 出典（{date}に確かめた）\n'+'\n'.join(f"- {c['name']}: {c['text']} {c['url']}" for c in used.values()))
  return dict(status='止めた' if hold else '公開候補',reasons=hold,version=bn,light=[' / '.join(x) for x in getattr(R,'light',[])],log=R.log,unopened=unopened,dropped=dropped,old_rule_heavy=old_rule,trimmed=bool(lim),size=size(text))

def step(R):
  R.log=[]; R.light=[]
  try: res=flow(R)
  except Need as e:
    jobs=e.args[0]; t=R.st.setdefault('tries',{})
    for j in jobs:
      t[j['name']]=t.get(j['name'],0)+1
      if t[j['name']]>MAX_TRY: return finish(R,dict(status='止めた',reasons=[f"AIが{MAX_TRY}回とも結果を出せなかった: {j['name']}"],log=R.log))
    R.save(); return jobs
  except Stop as e: res=dict(status='止めた',reasons=[str(e)],log=R.log)
  return finish(R,res)
def finish(R,res):
  o=R.root/'out'; o.mkdir(exist_ok=True); (o/'result.json').write_text(json.dumps(res,ensure_ascii=False,indent=1)); R.save(); print(json.dumps({k:v for k,v in res.items() if k not in('dropped','light')},ensure_ascii=False,indent=1)); return None
def main():
  cmd,root=sys.argv[1:3]; root=Path(root)
  if cmd in('new','run') and not (root/'state.json').exists():
    root.mkdir(parents=True,exist_ok=True); R=Run(root); R.st=dict(theme=sys.argv[3],date=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).strftime('%Y年%-m月%-d日')); R.save()
  R=Run(root)
  if cmd=='next':
    js=step(R)
    if js: [print(json.dumps(dict(name=j['name'],msg=MSG.format(d=j['dir'],web=WEB[j['web']])),ensure_ascii=False)) for j in js]
  if cmd=='run':
    from concurrent.futures import ThreadPoolExecutor
    def go(j):
      tools='Read,Write,Edit'+(',WebSearch,WebFetch' if j['web'] else ''); print('→',j['name'],flush=True)
      subprocess.run(['claude','-p',MSG.format(d=j['dir'],web=WEB[j['web']]),'--allowedTools',tools],cwd=j['dir'],stdout=subprocess.DEVNULL)
    while (js:=step(R)):
      with ThreadPoolExecutor(4) as ex: list(ex.map(go,js))
if __name__=='__main__': main()
