{
const FILES=document.currentScript.src.replace(/[^/]*$/,'');
// Tell Discord the guide is open. It waits for this after opening an activity.
const frame=new URLSearchParams(location.search).get('frame_id');
if(frame&&parent!==window)(parent.opener??parent).postMessage([0,{v:1,encoding:'json',client_id:location.hostname.split('.')[0],frame_id:frame}],document.referrer||'*');
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const store={get(k,d){try{return JSON.parse(localStorage.getItem('oybguide-'+k))??d}catch{return d}},set(k,v){try{localStorage.setItem('oybguide-'+k,JSON.stringify(v))}catch{}}};
async function copy(text,el,ok){
  let done=true;
  try{await navigator.clipboard.writeText(text)}catch{
    // Discord can refuse the clipboard, so fall back to copying a selection.
    const t=document.createElement('textarea');t.value=text;t.style.cssText='position:fixed;top:0;left:0;opacity:0';document.body.append(t);t.select();
    try{done=document.execCommand('copy')}catch{done=false}
    t.remove();
  }
  el.textContent=done?ok:"Couldn't copy. Select the text and copy it yourself.";
}

// coloured code
function hl(t){return t.replace(/(\/\/[^\n]*)|("(?:[^"\\\n]|\\.)*"(?=\s*:)|--[\w-]+|\b[\w-]+(?=:\s))|("(?:[^"\\\n]|\\.)*"|`[^`]*`)|\b(const|await|let|return|if|else|new|true|false|null)\b|(#[\da-f]{6}\b|\b\d+(?:\.\d+)?(?:px)?\b)|[&<>]/gi,(m,c,f,s,k,n)=>c?`<span class="c">${esc(c)}</span>`:f?`<span class="f">${esc(f)}</span>`:s?`<span class="s">${esc(s)}</span>`:k?`<span class="k">${k}</span>`:n?`<span class="n">${n}</span>`:esc(m))}

// steps
const STEPS=[['ai','Your AI'],['parts','Parts'],['looks','Looks'],['code','Code'],['ask','Ask and check'],['data','The API'],['first','First change']];
let seen=store.get('seen',[]),at='ai';if(!Array.isArray(seen))seen=[];
function show(id,move){
  if(!STEPS.some(s=>s[0]===id))id='ai';at=id;
  for(const [k] of STEPS)$('#'+k).hidden=k!==id;
  const i=STEPS.findIndex(s=>s[0]===id);
  $('#steps').innerHTML=STEPS.map(([k,n],j)=>`<li><a href="#${k}" ${k===id?'aria-current="step"':seen.includes(k)?'class="done"':''}><i>${seen.includes(k)&&k!==id?'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3"><path d="M5 12l5 5 9-10"/></svg>':j+1}</i>${n}</a></li>`).join('');
  $('#count').textContent=`Step ${i+1} of ${STEPS.length}`;$('#prog').style.width=(i+1)/STEPS.length*100+'%';
  $('#prev').disabled=!i;$('#nxt').hidden=i===STEPS.length-1;$('#nxt').textContent='Next: '+(STEPS[i+1]?.[1]??'');
  const li=$('#steps [aria-current]').parentElement,ol=$('#steps');ol.scrollLeft=li.offsetLeft-ol.offsetLeft-16;
  if(move)scrollTo(0,0);if(id==='data'&&!$('#a-raw').textContent)open('kills');
}
function go(d){const i=STEPS.findIndex(s=>s[0]===at);if(d>0&&!seen.includes(at)){seen.push(at);store.set('seen',seen)}location.hash=STEPS[i+d][0]}
$('#prev').onclick=()=>go(-1);$('#nxt').onclick=()=>go(1);
addEventListener('hashchange',()=>show(location.hash.slice(1),true));

// ai
let FILE='';
fetch(FILES+'AGENTS.md').then(r=>r.ok?r.text():Promise.reject()).then(t=>{FILE=t;$('#filetext').textContent=t}).catch(()=>{$('#filetext').textContent="Couldn't load the file. Refresh the page."});
$('#which').onclick=e=>{const n=e.target.dataset.ai;if(!n)return;$$('#which button').forEach(b=>b.setAttribute('aria-pressed',b===e.target));$$('[data-ainame]').forEach(x=>x.textContent=n)};
$('#copyfile').onclick=()=>FILE?copy(FILE,$('#copymsg'),'Copied. Now paste it into a new chat.'):$('#copymsg').textContent="The file hasn't loaded. Refresh the page.";

// parts
const PARTS={
header:['Header','The bar across the top, with the logo.','Every page. It stays at the top while you scroll.','In the header, make the logo a bit bigger.'],
menu:['Menu','The links to the other pages.','Inside the header. On a phone it folds away behind a button.','In the menu, add a link to the ranks page.'],
hero:['Hero','The big first thing you see.','The home page, with "Old Young Bastards" and the Browse live servers button.','In the hero on the home page, change the line under the title.'],
section:['Section','One block of the page, about one subject.','The home page has Live servers, About, the toolkit, This week\'s leaders and Events.','On the home page, move the This week\'s leaders section above the toolkit section.'],
card:['Card','A box about one thing.','One per server on the home page and the Servers page.','On the server cards, make the player count easier to read.'],
button:['Button','Something you press to do or open something.','Browse live servers, Join Discord and Full leaderboard.','Change the words on the Join Discord button to "Join us".'],
tabs:['Tabs','Switch between two views of the same thing.','This week and All time on the Players page.','On the Players page, make the tab you\'re on stand out more.'],
search:['Search box','Type to find something.','Above the leaderboard on the Players page.','On the Players page, make the search box full width on a phone.'],
table:['Table','Rows and columns.','The leaderboard: place, player, kills, deaths, K/D.','In the leaderboard table, make the top three rows stand out.'],
footer:['Footer','The strip at the very bottom.','Every page. It has the links, the Discord and the small print.','In the footer, add a link to the rules.']};
$('#names').innerHTML=Object.entries(PARTS).map(([k,p])=>`<button data-k="${k}">${p[0]}</button>`).join('');
function part(k){const p=PARTS[k];$$('#names button').forEach(b=>b.setAttribute('aria-pressed',b.dataset.k===k));$$('#mini [data-part]').forEach(x=>x.classList.toggle('on',x.dataset.part===k));$('#pname').textContent=p[0];$('#pwhat').textContent=p[1];$('#pwhere').textContent=p[2];$('#psay').textContent=p[3]}
$('#names').onclick=e=>e.target.dataset.k&&part(e.target.dataset.k);
$('#mini').onclick=e=>{const t=e.target.closest('[data-part]');if(t)part(t.dataset.part)};part('card');

// looks
const START={pad:16,mar:16,bor:1,siz:16,bgc:'#19191e',txc:'#d3d3d8'};
const SAY={pad:v=>`Set the padding inside the server cards to ${v}px.`,mar:v=>`Set the margin around the server cards to ${v}px.`,bor:v=>+v?`Make the border on the server cards ${v}px thick.`:'Take the border off the server cards.',siz:v=>`Make the text in the server cards ${v}px.`,bgc:v=>`Change the background of the server cards to ${v}.`,txc:v=>`Change the text colour in the server cards to ${v}.`};
function look(id){const v=Object.fromEntries(Object.keys(START).map(k=>[k,$('#'+k).value]));for(const k of ['pad','mar','bor','siz'])$('#o-'+k).textContent=v[k]+'px';
  Object.assign($('#demo').style,{padding:v.pad+'px',margin:v.mar+'px',border:`${v.bor}px solid #7a7a86`,fontSize:v.siz+'px',background:v.bgc,color:v.txc});
  $('#lcss').innerHTML=hl(`.card {\n  padding: ${v.pad}px;\n  margin: ${v.mar}px;\n  border: ${v.bor}px solid #7a7a86;\n  font-size: ${v.siz}px;\n  background: ${v.bgc};\n  color: ${v.txc};\n}`);
  if(id)$('#lsay').textContent=SAY[id](v[id])+" Don't change anything else."}
$('#ctl').oninput=e=>look(e.target.id);$('#lreset').onclick=()=>{for(const k in START)$('#'+k).value=START[k];look();$('#lsay').textContent="Move something and I'll show you how to ask for it."};look();

const COLS=[['--bg','#09090b','The page behind everything'],['--panel','#19191e','Server cards'],['--line','#303037','Lines around boxes'],['--ink','#f5f5f4','Titles'],['--muted','#b0b0b8','Small print'],['--red-fill','#d63c41','Main buttons'],['--red','#e5484d','Small red labels and icons'],['--ok','#3fb871','A server that\'s online']];
$('#cols').innerHTML=COLS.map(([n,c,w])=>`<div><i style="background:${c}"></i><span><b>${w}</b><code>${n}</code> ${c}</span></div>`).join('');

// code
const H0='<h2>Classic</h2>\n<p>18 playing</p>\n<a class="button">Join Discord</a>',C0='.button {\n  background: red;\n  color: white;\n  padding: 10px;\n}';
const root=$('#out').attachShadow({mode:'open'});
root.innerHTML='<style>:host{display:block;color:#d3d3d8;font:16px/1.5 system-ui,sans-serif}h2{margin:0;color:#f5f5f4;font-size:1.4em}p{margin:6px 0 16px}a{display:inline-block;cursor:pointer}</style><style id="u"></style><div id="b"></div>';
const TASKS=[['Make the button blue','Change the word red.',r=>{const m=getComputedStyle(r.b).backgroundColor.match(/[\d.]+/g)?.map(Number)??[];return m[2]>100&&m[2]>m[0]+40&&m[2]>=m[1]}],['Change the words on the button','They\'re in the HTML, between > and <.',r=>{const t=r.b.textContent.trim();return t&&t!=='Join Discord'}],['Give the button more space inside','That\'s the padding.',r=>parseFloat(getComputedStyle(r.b).paddingTop)>10]];
function clean(s){const d=new DOMParser().parseFromString(s,'text/html');d.querySelectorAll('script,iframe,object,embed,link,meta,base,style,form').forEach(x=>x.remove());d.querySelectorAll('*').forEach(x=>[...x.attributes].forEach(a=>{if(/^on/i.test(a.name)||/^(href|src|srcset|action)$/i.test(a.name))x.removeAttribute(a.name)}));return d.body.innerHTML}
function run(){root.getElementById('u').textContent=$('#css').value.replace(/@import|url\(/gi,'');root.getElementById('b').innerHTML=clean($('#html').value);const b=root.querySelector('.button');
  $('#tasks').innerHTML=TASKS.map(([t,h,f])=>{const ok=!!b&&f({b});return `<p style="margin:12px 0"><b class="${ok?'good':''}">${ok?'Done: ':''}${t}</b><br>${h}</p>`}).join('')+(b?'':'<p class="bad">The button has gone. It needs class="button" in the HTML, or press Start again.</p>')}
function codeReset(){$('#html').value=H0;$('#css').value=C0;run()}
$('#html').oninput=$('#css').oninput=run;$('#creset').onclick=codeReset;codeReset();

// ask
const VAGUE=/\b(better|nicer?|cool(er)?|good|improve|fix it|modern|clean(er)?|professional|pop)\b/i;
function build(){const w=$('#q-what').value.trim().replace(/[.\s]+$/,''),n=$('#q-not').value.trim().replace(/[.\s]+$/,'');
  $('#q-out').textContent=`On the ${$('#q-page').value}, for the ${$('#q-part').value}: ${w||'...'}.${n?` Don't change ${n}.`:''}\nTell me what you're going to do first.`;
  const v=w.match(VAGUE),t=$('#q-tip');t.className='msg '+(!w||v||!n?'bad':'good');
  t.textContent=!w?'Say what should change.':v?`"${v[0]}" could mean anything, so the AI will guess. Say what you'd see, like "make the background darker".`:!n?'Say what to leave alone, or it may change more than you wanted.':"That's clear. The AI doesn't have to guess."}
$('#ask .two').oninput=build;$('#q-copy').onclick=()=>copy($('#q-out').textContent,$('#q-msg'),'Copied');build();
const READY=[['Colour','On the Servers page, make the green for online servers a bit brighter. Only the server cards, nothing else. Tell me what you\'re going to do first.'],['Words','On the Ranks page, reword the line under the title so it\'s shorter. Give me three options and don\'t change anything until I pick.'],['Layout','On the home page, show the server cards in one column on a phone and two on a computer. Don\'t change what\'s inside the cards.'],['New section','On the home page, add a section under This week\'s leaders that shows the last 5 games, using /api/v1/matches. Copy the style of the sections around it. Show a message if there are none, or if it can\'t load.'],['Something broken','On the Players page on my phone, the table is cut off on the right. Find out why and explain it before you fix it.']];
$('#ready').innerHTML=READY.map(([t,x],i)=>`<div class="rd"><div><b>${t}</b><p>${esc(x)}</p></div><button data-r="${i}">Copy</button></div>`).join('');
$('#ready').onclick=e=>{const b=e.target,i=b.dataset.r;if(i!==undefined)copy(READY[i][1],b,'Copied')};
const cards=(p,g,bg)=>`<div style="display:grid;grid-template-columns:1fr 1fr;gap:${g}px">${['3x Everon','Classic'].map(n=>`<div class="sv" style="padding:${p}px;background:${bg}"><b>${n}</b>Playing</div>`).join('')}</div>`;
const btns=(a,b)=>`<div class="row" style="margin:0"><span class="fakebtn" style="background:${a}">Join Discord</span><span class="fakebtn" style="background:${b}">View servers</span></div>`;
const QUIZ=[{ask:'Put more space between the server cards.',m:'.card { padding: 12px; }',p:'.card { padding: 26px; }',a:cards(12,8,'#19191e'),b:cards(26,8,'#19191e'),ok:false,why:"Padding is the space inside a card, so the cards got roomier inside. The space between them didn't change."},
{ask:'Make the Join Discord button blue.',m:'.button { background: red; }',p:'.button { background: blue; }',a:btns('#d63c41','#d63c41'),b:btns('#2f5fd0','#2f5fd0'),ok:false,why:'Every button uses .button, so they all went blue. It should have changed only the Join Discord one.'},
{ask:'Make the background of the server cards darker.',m:'.card { background: #33333c; }',p:'.card { background: #19191e; }',a:cards(12,8,'#33333c'),b:cards(12,8,'#19191e'),ok:true,why:'It changed the background, only on the cards, and nothing else.'}];
let q=0,score=0;
function quiz(){const z=QUIZ[q],el=$('#quiz');if(!z){el.innerHTML=`<div><h3>You got ${score} of ${QUIZ.length}</h3><p style="margin:12px 0 18px">Look at what changed, not at what the AI says changed.</p><button id="again">Go again</button></div>`;$('#again').onclick=()=>{q=score=0;quiz()};return}
  el.innerHTML=`<div><small class="cap">${q+1} of ${QUIZ.length}. You asked</small><p class="say">${esc(z.ask)}</p><small class="cap">The AI changed</small><pre><span class="diff"><span class="m">- ${esc(z.m)}</span>\n<span class="p">+ ${esc(z.p)}</span></span></pre></div><div><small class="cap">Before</small>${z.a}<small class="cap" style="margin-top:16px">After</small>${z.b}<div class="row" id="qa" style="margin:20px 0 0"><button data-a="1">It got it right</button><button data-a="0">Something's wrong</button></div><p id="qw" class="msg" aria-live="polite" style="margin-top:14px"></p></div>`;
  $('#qa').onclick=e=>{const a=e.target.dataset.a;if(a===undefined)return;const right=!!+a===z.ok;score+=right;$('#qw').innerHTML=`<b class="${right?'good':'bad'}">${right?'Yes.':'Not quite.'}</b> ${esc(z.why)}`;$('#qa').innerHTML=`<button class="main" id="qn">${q<QUIZ.length-1?'Next one':'Finish'}</button>`;$('#qa').onclick=null;$('#qn').onclick=()=>{q++;quiz()}}}
quiz();

// data
const API='https://oybgaming.com/api/v1/',HERE='/api/v1/';
const NOW=Math.floor(Date.now()/1000),A='00000000-0000-4000-8000-000000000001',B='00000000-0000-4000-8000-000000000002';
const list=x=>Array.isArray(x)?x:[];
const table=(h,rows,none='Nothing to show right now.')=>rows.length?`<table><thead><tr>${h.map(x=>`<th>${x}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr>${r.map(c=>`<td>${esc(c)}</td>`).join('')}</tr>`).join('')}</tbody></table>`:`<p>${none}</p>`;
const when=t=>t?new Date(t*1000).toLocaleString([],{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'}):'';
const hrs=s=>Math.round((+s||0)/3600)+' hours';
const SRV={type:'select',label:'Server',v:'',of:[['','All servers'],['server-1','Classic'],['server-2','3x Everon']]};
const lim=v=>({type:'number',label:'How many',v,min:1,max:50});
const code=(u,l)=>`const reply = await fetch("${u}");\nconst data = await reply.json();\n\n${l}`;
const EP={
servers:{g:'Servers',n:'Servers',what:'Every server: is it on, how many are playing, and what it\'s running.',where:'The server cards on the home page and the Servers page, and each server\'s own page.',
 ex:{online:2,playing:60,slots:192,health:'healthy',servers:[{id:'server-2',name:'3x Everon',online:true,players:42,game:'Arma Reforger',slots:96,map:'Everon',mode:'Conflict',setup:'',version:'',join:'',address:'',slug:'3x-everon'},{id:'server-1',name:'Classic',online:true,players:18,game:'Arma Reforger',slots:96,map:'Everon',mode:'Conflict',setup:'',version:'',join:'',address:'',slug:'classic'}]},
 f:[['online','At the top: how many servers are on. Inside a server: yes or no'],['playing','Everyone playing, all servers together'],['players','How many are on that server'],['slots','The most it can hold. Can be empty'],['health','healthy, partial, down or unknown']],
 nice:d=>table(['Server','Status','Playing'],list(d.servers).map(s=>[s.name,s.online?'Online':'Offline',s.players+(s.slots?' / '+s.slots:'')])),
 js:'box.innerHTML = data.servers\n  .map(s => `<li>${esc(s.name)}: ${s.online ? s.players + " playing" : "offline"}</li>`)\n  .join("");',
 ai:'On the home page, show the total number of people playing next to the Live servers title, using "playing" from /api/v1/servers. If every server is off, say "No servers online right now".'},
history:{g:'Servers',n:'Players over time',path:o=>`servers/${o.server}/history?hours=${o.hours}`,what:'How many were on one server over the last hours or days.',where:'Not on the site yet. It would make a good graph on each server\'s page.',
 o:{server:{...SRV,v:'server-1',of:SRV.of.slice(1)},hours:{type:'number',label:'Hours back',v:24,min:1,max:168}},
 ex:o=>({server:o.server,hours:+o.hours,samples:Array.from({length:24},(_,i)=>({at:NOW-(23-i)*3600,players:Math.round(28+26*Math.sin((i-6)/24*6.28))}))}),
 f:[['samples','The list of readings, oldest first'],['at','When, in seconds since 1970. Computers count time that way'],['players','How many were on at that moment']],
 nice:d=>{const x=list(d.samples),step=Math.ceil(x.length/48)||1,p=x.filter((_,i)=>i%step===0),m=Math.max(1,...p.map(s=>+s.players||0));return x.length?`<div class="graph" role="img" aria-label="Players over time, most ${m}">${p.map(s=>`<i style="height:${(+s.players||0)/m*100}%"></i>`).join('')}</div><p style="margin:10px 0 0">Most at once: ${m}</p>`:'<p>No readings for that time.</p>'},
 js:'const most = Math.max(0, ...data.samples.map(s => s.players));\nbox.textContent = `Most players at once: ${most}`;',
 ai:'On each server\'s page, add a small graph of players over the last 24 hours, using /api/v1/servers/{id}/history?hours=24. Draw it with plain HTML and CSS, no chart library. If there are no readings, hide the graph.'},
leaderboard:{g:'Players',n:'Leaderboard',path:o=>`leaderboard?board=${o.board}&limit=${o.limit}`,what:'The top players by kills. Only people who linked their game account are on it.',where:'This week\'s leaders on the home page, and the whole Players page.',
 o:{board:{type:'select',label:'Which board',v:'weekly',of:[['weekly','This week'],['lifetime','All time']]},limit:lim(5)},
 ex:o=>({board:o.board,since:'',players:3,rows:[{place:1,name:'Example One',kills:84,deaths:42,kd:2},{place:2,name:'Example Two',kills:60,deaths:40,kd:1.5},{place:3,name:'Example Three',kills:33,deaths:44,kd:.75}].slice(0,o.limit)}),
 f:[['place','1 is top'],['kd','Kills divided by deaths'],['players','How many people are on the board'],['since','The Monday this week\'s board started']],
 nice:d=>table(['#','Player','Kills','K/D'],list(d.rows).map(r=>[r.place,r.name,r.kills,r.kd]),'No kills yet. The weekly board starts again every Monday.'),
 js:'box.innerHTML = data.rows\n  .map(r => `<li>${r.place}. ${esc(r.name)}: ${r.kills} kills</li>`)\n  .join("");',
 ai:'On the home page, show the top 10 in This week\'s leaders instead of the top 5, using /api/v1/leaderboard?board=weekly&limit=10. Keep the same style.'},
search:{g:'Players',n:'Find a player',path:o=>`players?q=${encodeURIComponent(o.q)}`,what:'Search everyone who has played on our servers. You need at least 2 letters.',where:'Not on the site yet. The search on the Players page only looks through the leaderboard.',
 o:{q:{type:'text',label:'Name',v:'example'}},ex:{players:[{identity:A,name:'Example One'},{identity:B,name:'Example Two'}]},
 f:[['name','The name they play under'],['identity','Their player ID. Use it to get their full stats']],
 nice:d=>list(d.players).length?list(d.players).slice(0,8).map(p=>`<div class="rd"><b>${esc(p.name)}</b><button data-p="${esc(p.identity)}">Stats</button></div>`).join(''):'<p>Nobody found.</p>',
 js:'box.innerHTML = data.players\n  .map(p => `<li>${esc(p.name)}</li>`)\n  .join("") || "Nobody found";',
 ai:'Make a player search that uses /api/v1/players?q=name. Wait until there are at least 2 letters. Show the names as a list, and "Nobody found" if it\'s empty.'},
player:{g:'Players',n:'One player',path:o=>`players/${encodeURIComponent(o.id)}`,what:'Everything we show about one player. Find them with the search first to get their ID.',where:'Not on the site yet. It\'s what a player profile page would use.',
 o:{id:{type:'text',label:'Player ID',v:A}},ex:o=>({id:o.id,name:'Example One',playtime:444600,servers:[{server:'server-1',seconds:300600},{server:'server-2',seconds:144000}],kills:512,deaths:301,teamkills:4,matches:[{name:'Classic',started:NOW-86400,kills:14,deaths:9}],sides:[{side:'US',kills:310,deaths:170,teamkills:2}],kd:1.7,names:['Example One']}),
 f:[['playtime','Time played, in seconds. Divide by 3600 for hours'],['teamkills','Kills on their own side'],['matches','Their last few games'],['sides','Kills and deaths on each side'],['names','Every name we\'ve seen them use']],
 nice:d=>table(['Stat',''],[['Name',d.name],['Played',hrs(d.playtime)],['Kills',d.kills],['Deaths',d.deaths],['K/D',d.kd],['Teamkills',d.teamkills]]),
 js:'const hours = Math.round(data.playtime / 3600);\nbox.innerHTML = `<h2>${esc(data.name)}</h2>\n  <p>${data.kills} kills, ${data.deaths} deaths, ${hours} hours played</p>`;',
 ai:'Plan a player profile page that uses /api/v1/players/{id}. It should show name, hours played, kills, deaths, K/D and their last few games. Tell me the plan and which files, and don\'t write any code yet.'},
kills:{g:'Games',n:'Kill feed',path:o=>`kills?limit=${o.limit}${o.server?'&server='+o.server:''}`,what:'The newest kills: who, whom, how far and what with.',where:'Not on the site yet. It would make a live kill feed.',
 o:{server:SRV,limit:lim(5)},ex:o=>({kills:[{server:o.server||'server-1',at:NOW-40,killer:A,killer_name:'Example One',victim:B,victim_name:'Example Two',kind:'kill',distance:212,damage:'KINETIC'},{server:o.server||'server-2',at:NOW-95,killer:B,killer_name:'Example Two',victim:A,victim_name:'Example One',kind:'kill',distance:31,damage:'EXPLOSIVE'},{server:o.server||'server-1',at:NOW-160,killer:null,killer_name:'',victim:B,victim_name:'Example Two',kind:'kill',distance:null,damage:''}].slice(0,o.limit)}),
 f:[['killer_name','Who did it. Empty when it was the AI or the world'],['victim_name','Who died'],['kind','kill, teamkill or suicide'],['distance','In metres. Can be empty'],['damage','KINETIC is bullets, EXPLOSIVE is things that go bang']],
 nice:d=>list(d.kills).length?`<div class="kf">${list(d.kills).map(k=>`<div><b>${esc(k.killer_name||(k.kind==='suicide'?k.victim_name:'AI or the world'))}</b> ${k.kind==='teamkill'?'teamkilled':k.kind==='suicide'?'took themselves out':'killed'} ${k.kind==='suicide'?'':`<b>${esc(k.victim_name||'someone')}</b>`}${k.distance!=null&&k.kind!=='suicide'?` from ${esc(k.distance)}m`:''}</div>`).join('')}</div>`:'<p>No kills yet.</p>',
 js:'box.innerHTML = data.kills\n  .map(k => `<li>${esc(k.killer_name || "The AI")} killed ${esc(k.victim_name)}${k.distance === null ? "" : ` from ${k.distance}m`}</li>`)\n  .join("");',
 ai:'On the home page, add a kill feed section with the last 10 kills from /api/v1/kills?limit=10. Show who, whom and the distance. Leave the distance out when it\'s empty, and mark teamkills. Refresh every 30 seconds.'},
matches:{g:'Games',n:'Past games',path:o=>`matches?limit=${o.limit}${o.server?'&server='+o.server:''}`,what:'The games we\'ve recorded, newest first.',where:'Not on the site yet. It would make a recent games list.',
 o:{server:SRV,limit:lim(5)},ex:o=>({matches:[{server:o.server||'server-2',started:NOW-18000,ended:NOW-3000,name:'3x',number:12},{server:o.server||'server-1',started:NOW-50000,ended:NOW-9000,name:'Classic',number:34}].slice(0,o.limit)}),
 f:[['started','When it began, in seconds since 1970'],['ended','When it finished'],['number','Which game it was on that server']],
 nice:d=>table(['Game','Started','Lasted'],list(d.matches).map(m=>[`${m.name} #${m.number??''}`,when(m.started),((m.ended-m.started)/3600).toFixed(1)+' hours'])),
 js:'box.innerHTML = data.matches\n  .map(m => `<li>${esc(m.name)}, ${new Date(m.started * 1000).toLocaleDateString()}</li>`)\n  .join("");',
 ai:'On each server\'s page, add a list of its last 5 games using /api/v1/matches?server={id}&limit=5. Show the date and how long each one lasted.'},
ranks:{g:'The rest',n:'Ranks',what:'The rank ladder, and what earns XP.',where:'The Ranks page.',
 ex:{ranks:[['Renegade',0,0],['Private',250,42],['Corporal',750,125],['Sergeant',1750,292],['Lieutenant',3250,542],['Captain',5500,917],['Major',8500,1417]].map(([name,threshold,hours])=>({name,slug:name.toLowerCase(),threshold,hours})),xp:{minutes_per_xp:10,kill:2,teamkill:-15,match:5}},
 f:[['threshold','XP you need for that rank'],['hours','About how long that takes from playing alone'],['xp','What you earn: per kill, per match, and what a teamkill costs']],
 nice:d=>table(['Rank','XP needed'],list(d.ranks).map(r=>[r.name,r.threshold])),
 js:'box.innerHTML = data.ranks\n  .map(r => `<li>${esc(r.name)}: ${r.threshold} XP</li>`)\n  .join("");',
 ai:'On the Ranks page, make the top rank stand out from the others. The ranks come from /api/v1/ranks, so don\'t type the numbers into the page.'},
rules:{g:'The rest',n:'Rules',what:'The server rules, one line each.',where:'The Servers page and each server\'s page. They\'re the same rules the bot posts in Discord.',
 ex:{rules:['Example rule one','Example rule two','Example rule three']},f:[['rules','A list of lines, in order']],
 nice:d=>table(['Rule'],list(d.rules).map(x=>[x])),js:'box.innerHTML = data.rules\n  .map(line => `<li>${esc(line)}</li>`)\n  .join("");',
 ai:'On the Servers page, number the rules and give them a bit more space. The rules come from /api/v1/rules, so don\'t change the words.'},
site:{g:'The rest',n:'Site words',what:'Our name, tagline, about text and Discord link.',where:'The About section, the footer and every Join Discord button.',
 ex:{name:'OYB',tagline:'Old Young Bastards.',about:'Old heads and young guns, same squad.',discord:'https://discord.gg/oyb'},f:[['tagline','The short line under the name'],['about','The About text'],['discord','The invite link']],
 nice:d=>table(['',''],[['Name',d.name],['Tagline',d.tagline],['Discord',d.discord]]),js:'box.textContent = data.tagline;',
 ai:'In the footer, show the tagline from /api/v1/site under our name.'}};
function tab(t){$$('#a-tabs button').forEach(b=>b.setAttribute('aria-selected',b.dataset.t===t));for(const x of ['nice','raw','words','use'])$('#t-'+x).hidden=x!==t}
$('#a-tabs').onclick=e=>e.target.dataset.t&&tab(e.target.dataset.t);tab('nice');
const pick={};let cur='kills',turn=0,wait;
{let g='';$('#apis').innerHTML=Object.entries(EP).map(([k,e])=>{const h=e.g!==g?`<small>${g=e.g}</small>`:'';pick[k]=Object.fromEntries(Object.entries(e.o??{}).map(([n,o])=>[n,o.v]));return h+`<button data-u="${k}">${e.n}</button>`}).join('')}
function open(k){cur=k;const e=EP[k];$$('#apis button').forEach(b=>b.setAttribute('aria-pressed',b.dataset.u===k));
  $('#a-name').textContent=e.n;$('#a-what').textContent=e.what;$('#a-where').textContent=e.where;$('#a-ai').textContent=e.ai;
  $('#a-fields').innerHTML=e.f.map(([n,w])=>`<tr><td style="width:9em"><code>${n}</code></td><td>${esc(w)}</td></tr>`).join('');
  $('#a-opts').innerHTML=Object.entries(e.o??{}).map(([n,o])=>`<label>${o.label}${o.type==='select'?`<select id="o_${n}">${o.of.map(([v,t])=>`<option value="${v}" ${v===pick[k][n]?'selected':''}>${t}</option>`).join('')}</select>`:`<input id="o_${n}" type="${o.type}" value="${esc(pick[k][n])}" ${o.min?`min="${o.min}" max="${o.max}"`:''} autocomplete="off">`}</label>`).join('');ask()}
async function ask(){const me=++turn,k=cur,e=EP[k],o=pick[k],url=API+(e.path?e.path(o):k),src=$('#a-src');
  $('#a-url').textContent=url;$('#a-code').innerHTML=hl(code(url,e.js));src.className='msg';src.textContent='Asking...';let d,note='';
  try{const c=new AbortController(),t=setTimeout(()=>c.abort(),5000);const r=await fetch(url.replace(API,HERE),{signal:c.signal});d=await r.json();clearTimeout(t);if(!r.ok)note=d?.error||'It said no.'}catch{d=typeof e.ex==='function'?e.ex(o):e.ex;note=null}
  if(me!==turn)return;src.className='msg '+(note===''?'good':note?'bad':'');src.textContent=note===''?'Live answer from our API.':note?`The API answered: ${note}`:"Example answer: the API didn't answer just now.";
  $('#a-raw').innerHTML=hl(JSON.stringify(d,null,2));$('#a-nice').innerHTML=note?`<p>${esc(note)}</p>`:e.nice(d)}
$('#apis').onclick=e=>{const b=e.target;if(b.dataset.u){open(b.dataset.u);if(innerWidth<900)b.scrollIntoView({block:'nearest',inline:'center'})}};
$('#a-opts').oninput=e=>{const n=e.target.id.slice(2),o=EP[cur].o[n];let v=e.target.value;if(o.type==='number')v=Math.min(o.max,Math.max(o.min,parseInt(v)||o.min));pick[cur][n]=v;clearTimeout(wait);wait=setTimeout(ask,350)};
$('#a-nice').onclick=e=>{const p=e.target.dataset.p;if(p){pick.player.id=p;open('player')}};
$('#a-cc').onclick=e=>copy($('#a-code').textContent,e.target,'Copied');$('#a-ca').onclick=e=>copy($('#a-ai').textContent,e.target,'Copied');

// first change
const CK=[['Open the website project on GitHub','github.com/OYB-Gaming/oyb-website. Ask a main dev if you can\'t see it.'],['Press Fork','That makes your own copy.'],['Give your AI the file','Step 1 has it.'],['Ask for its plan, then the change','One change at a time.'],['Look at it yourself','On a phone width and a computer width.'],['Read the diff','Can you say what it does in one sentence?'],['Send it to us','That\'s a pull request. Say what changed and add a screenshot. Your AI can walk you through it.']];
let done=store.get('done',[]);if(!Array.isArray(done))done=[];
$('#checks').innerHTML=CK.map(([t,s],i)=>`<label class="ck"><input type="checkbox" id="ck${i}" ${done.includes(i)?'checked':''}><span><b>${t}</b>${s}</span></label>`).join('');
$('#checks').onchange=()=>{done=CK.map((_,i)=>i).filter(i=>$('#ck'+i).checked);store.set('done',done)};
show(location.hash.slice(1));
}
