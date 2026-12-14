'use strict';
const $=id=>document.getElementById(id), $$=s=>document.querySelectorAll(s);
let key=location.hash.slice(1)||sessionStorage.getItem('session');
if(key)sessionStorage.setItem('session',key);
history.replaceState(null,'','/');
const labels={pull:'开始下载 ↓',inspect:'查询摘要',check:'开始校验',download:'官方下载 ↓',import:'导入文件',share:'开始分享'};
const statusNames={complete:'完成',failed:'失败',cancelled:'已取消',running:'进行中',stopping:'停止中'};
const verdict={sdk_only:'官方 SDK 下载完成',bytes_match_both:'文件与双源一致',bytes_match_hf:'文件与 HF 一致',bytes_match_witness:'文件与见证清单一致',witness_metadata:'见证签名有效',metadata_only:'仅比较平台摘要'};
function error(e){$('notice').hidden=false;$('notice').textContent=e.message||String(e)}
function clear(){ $('notice').hidden=true }
function el(tag,text,cls){const e=document.createElement(tag);if(text!=null)e.textContent=text;if(cls)e.className=cls;return e}
function button(title,fn){const e=el('button',title);e.onclick=async()=>{clear();e.disabled=true;try{await fn()}catch(x){error(x)}finally{e.disabled=false}};return e}
const size=x=>x>=1073741824?(x/1073741824).toFixed(2)+' GiB':x>=1048576?(x/1048576).toFixed(1)+' MiB':x>=1024?(x/1024).toFixed(1)+' KiB':x+' B';
async function api(path,method='GET',data){
 const r=await fetch('/v1/'+path,{method,headers:{Authorization:'Bearer '+key,'Content-Type':'application/json'},body:data?JSON.stringify(data):undefined});
 if(!r.ok)throw Error(r.status===401?'请使用本次核心启动时返回的完整链接。':'操作未完成，请检查参数。');
 return await r.json();
}
const job=body=>api('jobs','POST',body);
async function once(body){
 const {id}=await job(body);
 for(;;){
  await new Promise(resolve=>setTimeout(resolve,380));
  const j=await api('jobs/'+id);
  if(j.state==='complete')return j.result;
  if(j.state!=='running')throw Error(j.error||'操作失败');
 }
}
function list(id,items,label,callback){
 const root=$(id);root.replaceChildren();
 for(const s of items){const row=el('div',null,'row item');row.append(el('strong',id==='mirrors'&&!root.childElementCount?'主镜像 · '+s:s));if(id==='mirrors'&&root.childElementCount)row.append(button('设为主镜像',async()=>{await once({action:'mirror',operation:'primary',value:s});await network()}));row.append(button(label,()=>callback(s)));root.append(row)}
 if(!items.length)root.append(el('p','暂无记录'));
}
async function network(){
 const [{peers},{mirrors}]=await Promise.all([once({action:'peer',operation:'list'}),once({action:'mirror',operation:'list'})]);
 $('mirrorN').textContent=mirrors.length;$('peerN').textContent=peers.length;
 for(const [name,values] of [['mirror',mirrors],['peer',peers]])list(name+'s',values,'移除',async value=>{await once({action:name,operation:'remove',value});await network()})
}
async function accounts(){
 const {platforms}=await once({action:'status'});
 $('users').replaceChildren();
 for(const [platform,p] of Object.entries(platforms)){
  const row=el('div',null,'item row');
  row.append(el('strong',(platform==='hf'?'Hugging Face':'ModelScope')+' · '+(p.environment?'环境变量':p.saved?p.storage==='keychain'?'钥匙串':'已保存':'未登录')));
  if(p.saved)row.append(button('退出',async()=>{await once({action:'logout',platform});await accounts()}));
  $('users').append(row)
 }
}
function form(id,callback){
 $(id).onsubmit=async e=>{e.preventDefault();clear();const b=$(id).querySelector('button');b.disabled=true;try{await callback()}catch(x){error(x)}finally{b.disabled=false}}
}
form('login',async()=>{const token=$('token').value;$('token').value='';await once({action:'login',platform:$('platform').value,token,keychain:$('vault').checked});await accounts()});
for(const [id,name] of [['addMirror','mirror'],['addPeer','peer']])form(id,async()=>{await once({action:name,operation:'add',value:$(name).value.trim()});$(name).value='';await network()});
$('find').onclick=async()=>{clear();$('find').disabled=true;$('found').textContent='正在发现…';try{const r=await once({action:'peer',operation:'discover'});list('found',r.peers,'填入',v=>{$('peer').value=v})}catch(e){error(e)}finally{$('find').disabled=false}};
for(const b of $$('nav button'))b.onclick=()=>{
 clear();for(const n of $$('nav button'))n.classList.toggle('active',n===b);
 for(const s of $$('section'))s.hidden=s.id!==b.dataset.page;
 if(b.dataset.page==='accounts')accounts().catch(error);
};
let folder='';
function renderForm(){
 const action=$('action').value, kind=$('kind').value, mode=$('mode').value;
 const local=['check','import'].includes(action);
 $('modelabel').hidden=action!=='pull';$('folderlabel').hidden=['inspect','share'].includes(action);
 $('foldertext').textContent=local?'已有文件目录':'保存到新目录';
 $('folder').required=local;$('folder').placeholder=local?'/path/to/files':folder+'/仓库名';
 $('file').placeholder=['inspect','download'].includes(action)?'全部文件':kind==='model'?'*.safetensors':'指定路径或通配符';
 $('file').required=kind==='dataset'&&!['inspect','download'].includes(action);
 $('bindlabel').hidden=action!=='share';$('seedlabel').hidden=!$('wan').checked;
 $('submit').textContent=labels[action];
 $('basis').textContent=action==='download'?'官方 SDK':action==='pull'&&mode==='peers'?'见证签名':action==='pull'&&mode==='mirrors'?'HF 摘要':'官方双源';
 $('hint').textContent=action==='pull'?'仅选中所需文件。下载完成后校验 SHA-256。':action==='share'?'能连到该地址的节点可读取所选缓存。':action==='inspect'?'只查询摘要，不下载文件正文。':action==='download'?'留空文件名会下载完整仓库。':'核对所选文件的实际字节。';
}
for(const id of ['kind','action','mode','wan','lan'])$(id).onchange=()=>{if(id==='wan'&&$('wan').checked)$('lan').checked=false;if(id==='lan'&&$('lan').checked)$('wan').checked=false;renderForm()};
$('demo').onclick=()=>{$('kind').value='dataset';$('repo').value='Qwen/DeepPlanning';$('file').value='database_level3.tar.gz';$('action').value='pull';$('mode').value='auto';$('folder').value='';renderForm()};
form('task',async()=>{
 const action=$('action').value,options={kind:$('kind').value,origin:$('origin').value,jobs:Number($('jobs').value)};
 if($('file').value)options.file=$('file').value.trim();
 if(!$('folderlabel').hidden&&$('folder').value)options[['check','import'].includes(action)?'from-dir':'out']=$('folder').value.trim();
 if(action==='pull')options.mode=$('mode').value;
 if(action==='share')options.bind=$('bind').value;
 if(['share','pull'].includes(action)&&options.mode!=='mirrors'){
  if($('lan').checked)options.lan=true;
  if($('wan').checked){options.wan=true;if($('seed').value.trim())options.bootstrap=$('seed').value.trim().split(/\s+/)}
 }
 await job({action,repo:$('repo').value.trim(),options});
 await refresh()
});
const details=new Map();
async function refresh(){
 const jobs=(await api('jobs')).filter(j=>labels[j.action]);
 $('count').textContent=jobs.length;
 if(!jobs.length)return;
 const nodes=[];
 for(const j of jobs){
  if(j.state==='complete'&&!details.has(j.id))details.set(j.id,(await api('jobs/'+j.id)).result);
  const info=details.get(j.id),active=j.state==='running';
  const row=el('div',null,'item row'),left=el('div');
  left.append(el('strong',j.repo));
  const total=j.plan?.bytes;
  if(active&&total){const bar=el('progress');bar.max=total;bar.value=j.received;left.append(bar)}
  const parts=Object.entries(info?.source_bytes||j.sources).map(([k,v])=>k+' '+size(v));
  left.append(el('p',[labels[j.action].replace('↓',''),statusNames[j.state],j.error||verdict[info?.alignment]||j.listening?.peer||'',total?(active?size(j.received)+' / ':'')+size(total):'',...parts].filter(Boolean).join('  ·  ')));
  row.append(left,button('详情',async()=>{document.querySelector('pre').textContent=JSON.stringify(await api('jobs/'+j.id),null,2);document.querySelector('dialog').showModal()}));
  if(active)row.append(button('取消',async()=>{await api('jobs/'+j.id,'DELETE');await refresh()}));
  nodes.push(row)
 }
 $('queue').replaceChildren(...nodes)
}
$('close').onclick=()=>document.querySelector('dialog').close();
async function boot(){
 const info=await api('info');folder=info.folder;$('status').textContent='Core '+info.version+' · 在线';$('vaultlabel').hidden=!info.keychain;$('vault').checked=info.keychain;
 renderForm();await Promise.all([network(),refresh()]);
 async function poll(){try{await refresh();setTimeout(poll,1200)}catch(e){$('status').textContent='连接断开';error(e)}}
 setTimeout(poll,1200)
}
boot().catch(error)

$('lookup').onclick=async()=>{clear();$('lookup').disabled=true;try{const r=await once({action:'mirror',operation:'discover'});list('routers',r.routers,'填入路由',v=>{$('seed').value=v;$('wan').checked=true;$('lan').checked=false;renderForm();document.querySelector('details').open=true;document.querySelector('[data-page=desk]').click()});if(!r.routers.length)$('routers').textContent='没有找到有效路由入口。镜像仍可作为 HTTP 文件源。'}catch(e){error(e)}finally{$('lookup').disabled=false}};
