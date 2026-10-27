import {Client} from '@modelcontextprotocol/sdk/client/index.js';
import {StreamableHTTPClientTransport} from '@modelcontextprotocol/sdk/client/streamableHttp.js';

const $=id=>document.getElementById(id);
const client=new Client({name:'coreldraw-local-workspace',version:'0.4.0'},{capabilities:{}});
let sessionId='', replaySession='', busy=false, state=null, lastReplayKey='';
const viewer=new window.CorelReplay($('viewer'),{onMode:mode=>{if(sessionId)act(async()=>{await call('set_display_mode',{session_id:sessionId,mode});await poll();});}});
window.replayViewer=viewer;
function message(text,error=false){$('notice').textContent=text;$('notice').classList.toggle('error',error);}
async function call(name,args={}) {
  const raw=await client.callTool({name,arguments:args},undefined,{timeout:400000});
  let value=raw.structuredContent;
  if(value && !('success' in value) && value.result)value=value.result;
  if(!value) {const text=raw.content?.find(item=>item.type==='text');if(text)value=JSON.parse(text.text);}
  if(raw.isError || !value?.success)throw new Error(value?.error || value?.message || 'MCP 操作没有返回成功回执');
  return value.data;
}
function enabled(){const s=state?.sessions.find(s=>s.session_id===sessionId);for(const id of ['pause','resume','inspect','save','save-as','checkpoint','reload-replay','export-replay','bind-page'])$(id).disabled=!s||busy;$('pause').disabled=!s||s.paused;$('resume').disabled=!s||!s.paused||busy;$('undo').disabled=!s?.can_undo||busy;$('redo').disabled=!s?.can_redo||busy;$('restore').disabled=!s||!$('checkpoints').value||busy;}
async function act(action){if(busy)return;busy=true;enabled();message('正在读取或执行，请等待原生回执…');try{await action();message('操作已完成并收到回执。');}catch(error){message(error.message+'；写入超时时先查询原 request_id，避免重复提交。',true);}finally{busy=false;enabled();}}
function option(value,label){const item=document.createElement('option');item.value=value;item.textContent=label;return item;}
async function documents(){const data=await call('list_open_documents');const old=$('documents').value;$('documents').replaceChildren(...data.documents.map(doc=>option(doc.path||doc.name,`${doc.name}${doc.modified?' · 有未保存修改':''}`)));if([...$('documents').options].some(item=>item.value===old))$('documents').value=old;}
async function poll(){
  const data=await call('get_execution_state',sessionId?{session_id:sessionId}:{});state=data;
  if(!sessionId && data.sessions.length) {sessionId=data.sessions.at(-1).session_id;return poll();}
  const all=data.all_sessions || data.sessions;
  $('sessions').replaceChildren(...all.map(s=>option(s.session_id,`${s.document_name} · ${s.session_id.slice(-6)}`)));
  if(!all.length)$('sessions').append(option('','先绑定图稿'));
  $('sessions').value=sessionId;
  const records=data.recorded_sessions || [];
  $('recordings').replaceChildren(option(sessionId,'当前编辑会话'),...records.filter(r=>r.session_id!==sessionId).map(r=>option(r.session_id,`${r.document_name} · ${r.frames} 批 · ${r.session_id.slice(-6)}`)));
  if(!replaySession)replaySession=sessionId || records[0]?.session_id || '';
  $('recordings').value=replaySession;
  const s=data.sessions.find(s=>s.session_id===sessionId);
  if(s){$('bound').textContent=`第 ${s.page_index} 页 · 已确认版本 ${s.revision} · ${s.display_mode==='quick'?'快速模式':'记录过程'}`;$('page').value=s.page_index;$('execution').textContent=s.paused?'已暂停后续批次，可在 CorelDRAW 接管。':`已绑定 ${s.document_name}，等待下一批。`;const target=[...$('documents').options].find(o=>o.value.toLowerCase()===s.file_path.toLowerCase()||o.value===s.document_name);if(target)$('documents').value=target.value;}
  const pending=data.history.find(row=>['running','queued','outcome_unknown','outcome_unknown_after_restart'].includes(row.status));
  if(pending){$('execution').textContent=`${pending.label} · ${pending.status}`;const p=pending.progress;$('native-progress').max=p?.total||1;$('native-progress').value=p?.completed||0;$('current-object').textContent=p?`${p.object_name||p.phase} · ${p.completed||0} / ${p.total||'?'}`:'等待原生读回；结果不明时不要重发。';}
  else{$('native-progress').value=0;$('current-object').textContent='没有正在执行的批次';}
  const previous=$('checkpoints').value;
  $('checkpoints').replaceChildren(option('','选择已验证检查点'),...data.checkpoints.map(c=>option(c.checkpoint_id,`${new Date(c.created).toLocaleTimeString()} · ${(c.receipt.requested_path||c.receipt.path).split(/[\\/]/).at(-1)}`)));
  if(data.checkpoints.some(c=>c.checkpoint_id===previous))$('checkpoints').value=previous;
  else if(data.checkpoints.length)$('checkpoints').value=data.checkpoints[0].checkpoint_id;
  $('history').replaceChildren(...data.history.map(row=>{const li=document.createElement('li');li.textContent=`${row.label} · ${row.status}${row.replayable?' · 可回放':''}`;return li;}));
  if(!data.history.length){const li=document.createElement('li');li.textContent='本会话尚无批次';$('history').append(li);}
  enabled();
  const key=data.history.filter(r=>r.replayable).map(r=>r.request_id+':'+r.updated).join('|');
  if(key!==lastReplayKey){lastReplayKey=key;await replay();}
}
async function replay(){if(!replaySession)return;const response=await fetch('/studio/replay?session_id='+encodeURIComponent(replaySession));const data=await response.json();if(!response.ok)throw new Error(data.error);viewer.setFrames(data.frames);}
async function preview(){const raw=await client.callTool({name:'view_document',arguments:{session_id:sessionId,width_px:1200}},undefined,{timeout:400000});if(raw.isError)throw new Error('原生预览失败');const image=raw.content.find(c=>c.type==='image');if(!image)throw new Error('没有原生图片回执');viewer.setPreview(`data:${image.mimeType};base64,${image.data}`);}
async function selectSession(id){sessionId=id;replaySession=id;lastReplayKey='';await poll();await replay();}
$('attach').onclick=()=>act(async()=>{if(!$('documents').value)throw new Error('先在 CorelDRAW 打开图稿');const s=await call('attach_open_document',{name_or_path:$('documents').value});await selectSession(s.session_id);await preview();});
$('refresh').onclick=()=>act(async()=>{await documents();await poll();});
$('sessions').onchange=()=>act(()=>selectSession($('sessions').value));
$('recordings').onchange=()=>act(async()=>{replaySession=$('recordings').value;await replay();});
$('bind-page').onclick=()=>act(async()=>{await call('bind_document_page',{session_id:sessionId,page_index:Number($('page').value)});await poll();await preview();});
// Pause remains available while another MCP client is executing a native batch.
$('pause').onclick=async()=>{try{await call('set_execution_paused',{session_id:sessionId,paused:true});await poll();message('已暂停后续批次。当前批次完成后可接管。');}catch(e){message(e.message,true);}};
$('resume').onclick=()=>act(async()=>{await call('set_execution_paused',{session_id:sessionId,paused:false});await poll();await preview();});
$('inspect').onclick=()=>act(async()=>{await call('inspect_document',{session_id:sessionId,include_shapes:false});await poll();await preview();});
for(const [id,name] of [['undo','undo_last_edit'],['redo','redo_last_edit']])$(id).onclick=()=>act(async()=>{await call(name,{session_id:sessionId});await poll();await preview();});
$('save').onclick=()=>act(async()=>{await call('save_current_document',{session_id:sessionId});await poll();});
$('save-as').onclick=()=>act(async()=>{if(!$('save-path').value.trim())throw new Error('请输入新 CDR 的绝对路径');await call('save_document_as',{session_id:sessionId,destination_path:$('save-path').value.trim()});await documents();await poll();});
$('checkpoint').onclick=()=>act(async()=>{const args={session_id:sessionId};if($('checkpoint-path').value.trim())args.destination_path=$('checkpoint-path').value.trim();const saved=await call('save_document_copy',args);await poll();$('checkpoints').value=saved.result.checkpoint_id;enabled();});
$('checkpoints').onchange=enabled;
$('restore').onclick=()=>act(async()=>{const request_id='studio-restore-'+crypto.randomUUID();message(`正在恢复，request_id=${request_id}`);const data=await call('restore_checkpoint',{session_id:sessionId,checkpoint_id:$('checkpoints').value,request_id});await documents();await selectSession(data.result.new_session.session_id);await preview();});
$('reload-replay').onclick=()=>act(replay);
$('export-replay').onclick=()=>act(async()=>{const args={session_id:replaySession};if($('replay-path').value.trim())args.destination_path=$('replay-path').value.trim();const result=await call('export_process_replay',args);$('replay-path').value=result.path;message(`离线回放已导出：${result.path}`);});
async function start(){try{await client.connect(new StreamableHTTPClientTransport(new URL('/mcp',location.href)));$('connection').textContent='本机 MCP 已连接 · 单写入者';await documents();await poll();message('核对图稿与页码后即可查看或接管。');}catch(error){$('connection').textContent='连接失败';message(error.message,true);}}
start();let polling=false;setInterval(async()=>{if(!sessionId || polling || document.hidden)return;polling=true;try{await poll();}catch(error){message(error.message,true);}finally{polling=false;}},1800);
