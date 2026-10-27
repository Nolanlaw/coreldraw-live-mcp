import DOMPurify from 'dompurify';
import vivusSource from './vivus-source.js';

// This function runs only in an opaque-origin, network-disabled iframe.
function drawingFrame() {
  const data = window.FRAME_DATA;
  const svg = document.querySelector('svg');
  let mode = 'objects', instances = [], targets = [];
  const ns = 'http://www.w3.org/2000/svg';
  const elements = new Map();
  svg.querySelectorAll('[id]').forEach(el => {const list = elements.get(el.id) || []; list.push(el); elements.set(el.id, list);});
  const selected = new Set(data.order.flatMap(item => elements.get(item.name) || []));
  for (const item of data.order) {
    const nodes = (elements.get(item.name) || []).filter(el => {
      for(let p=el.parentElement;p && p!==svg;p=p.parentElement) if(selected.has(p)) return false;
      return !el.closest('defs');
    });
    if (nodes.length) targets.push({...item, nodes});
  }
  const overlay = document.createElementNS(ns, 'g'); svg.append(overlay);
  const pen = document.createElementNS(ns, 'circle');
  const vb = svg.viewBox.baseVal;
  pen.setAttribute('r', Math.max(vb.width,vb.height)/240); pen.setAttribute('fill','#245b91');
  pen.setAttribute('stroke','#fff'); pen.setAttribute('stroke-width',Math.max(vb.width,vb.height)/1100);
  pen.setAttribute('display','none'); svg.append(pen);
  const rootMatrix = () => svg.getScreenCTM().inverse();
  const styleKeys = ['stroke','stroke-width','stroke-linecap','stroke-linejoin','stroke-miterlimit','fill-rule'];
  for (const target of targets) {
    const trace = document.createElementNS(ns, 'svg');
    trace.setAttribute('viewBox',`${vb.x} ${vb.y} ${vb.width} ${vb.height}`);
    trace.setAttribute('x',vb.x); trace.setAttribute('y',vb.y); trace.setAttribute('width',vb.width); trace.setAttribute('height',vb.height);
    const paths = [];
    for (const node of target.nodes) {
      const shapes = node.matches('path,line,polyline,polygon,rect,circle,ellipse') ? [node] : [...node.querySelectorAll('path,line,polyline,polygon,rect,circle,ellipse')];
      for(const shape of shapes) {
        if(shape.closest('defs')) continue;
        const cs = getComputedStyle(shape), clone = shape.cloneNode(false), transform = rootMatrix().multiply(shape.getScreenCTM());
        clone.removeAttribute('id'); clone.removeAttribute('class'); clone.removeAttribute('style');
        clone.setAttribute('transform',`matrix(${transform.a} ${transform.b} ${transform.c} ${transform.d} ${transform.e} ${transform.f})`);
        for(const key of styleKeys) clone.style.setProperty(key,cs.getPropertyValue(key));
        clone.style.fill='none';
        if(cs.stroke==='none' || parseFloat(cs.strokeWidth)===0) {clone.style.stroke='#245b91';clone.style.strokeWidth=String(Math.max(vb.width,vb.height)/1300);}
        trace.append(clone); paths.push(clone);
      }
    }
    overlay.append(trace);
    let animation = null;
    if(paths.length) {
      try {animation = new window.Vivus(trace,{type:'oneByOne',start:'manual',duration:100,forceRender:false,animTimingFunction:window.Vivus.LINEAR,pathTimingFunction:window.Vivus.LINEAR});}
      catch {trace.replaceChildren();}
    }
    instances.push({target,trace,animation});
  }
  function seek(fraction, requestedMode) {
    mode=requestedMode; const amount=Math.max(0,Math.min(1,fraction))*targets.length;
    let current=''; pen.setAttribute('display','none');
    instances.forEach(({target,trace,animation},index)=>{
      const local=Math.max(0,Math.min(1,amount-index)); const done=local>=1;
      target.nodes.forEach(node=>{node.style.opacity=done?'1':'0';});
      trace.style.display=mode==='strokes' && !done && local>0 ? '' : 'none';
      if(animation) animation.setFrameProgress(local);
      if(local>0 && local<1) {
        current=target.name;
        if(mode==='strokes' && animation?.map.length) {
          let distance=animation.map.reduce((sum,p)=>sum+p.length,0)*local;
          let selected=animation.map.at(-1);
          for(const path of animation.map) {selected=path;if(distance<=path.length)break;distance-=path.length;}
          const point=selected.el.getPointAtLength(Math.min(selected.length,distance));
          const screen=point.matrixTransform(selected.el.getScreenCTM());
          const position=screen.matrixTransform(rootMatrix());
          pen.setAttribute('cx',position.x);pen.setAttribute('cy',position.y);pen.setAttribute('display','');
        }
      }
    });
    if(!current && targets.length) current=targets[Math.min(targets.length-1,Math.floor(amount))].name;
    parent.postMessage({type:'corel-frame-progress',token:data.token,count:targets.length,current,progress:fraction},'*');
  }
  window.addEventListener('message',event=>{if(event.source===parent && event.data?.token===data.token && event.data.type==='seek')seek(event.data.progress,event.data.mode);});
  seek(0,mode); parent.postMessage({type:'corel-frame-ready',token:data.token,count:targets.length},'*');
}

function escapeScript(value) {return value.replaceAll('<','\\u003c');}
function safeDeclarations(style) {
  // Reuse the browser's CSS parser; keep only native SVG presentation fields.
  // Remote paint servers/fonts and imports are unnecessary for recorded exports.
  const allowed=['fill','fill-rule','fill-opacity','stroke','stroke-width','stroke-opacity','stroke-linecap','stroke-linejoin','stroke-miterlimit','stroke-dasharray','stroke-dashoffset','opacity','font-family','font-size','font-weight','font-style','font-variant','letter-spacing','word-spacing','text-anchor','text-decoration','dominant-baseline','clip-path','mask','filter','visibility'];
  const result=document.createElement('span').style;
  for(const property of allowed) {
    const value=style.getPropertyValue(property);
    if(!value || /(?:var|attr|expression|image(?:-set)?)\s*\(|@/i.test(value))continue;
    const withoutFragments=value.replace(/url\(\s*(?:"#[^"]*"|'#[^']*'|#[^)\s]+)\s*\)/gi,'');
    if(/url\s*\(/i.test(withoutFragments))continue;
    result.setProperty(property,value,style.getPropertyPriority(property));
  }
  return result.cssText;
}
function frameDocument(frame, token) {
  const clean=DOMPurify.sanitize(frame.svg,{USE_PROFILES:{svg:true,svgFilters:true},FORBID_TAGS:['script','foreignObject','animate','animateMotion','animateTransform','set','a','image','use'],FORBID_ATTR:['onload','onclick'],ALLOW_DATA_ATTR:false});
  const parsed=new DOMParser().parseFromString(clean,'image/svg+xml');
  if(parsed.querySelector('parsererror') || parsed.documentElement.localName!=='svg') throw new Error('原生 SVG 无法安全解析');
  const root=parsed.documentElement;
  for(const style of root.querySelectorAll('style')) {
    const sheet=new CSSStyleSheet();sheet.replaceSync(style.textContent);
    style.textContent=[...sheet.cssRules].filter(rule=>rule.type===CSSRule.STYLE_RULE)
      .map(rule=>`${rule.selectorText}{${safeDeclarations(rule.style)}}`).join('\n');
  }
  for(const element of [root,...root.querySelectorAll('*')]) {
    for(const attr of [...element.attributes]) if(attr.localName==='href' && !attr.value.startsWith('#')) element.removeAttributeNode(attr);
    if(element.hasAttribute('style'))element.setAttribute('style',safeDeclarations(element.style));
    for(const property of ['fill','stroke','filter','clip-path','mask']) {
      const value=element.getAttribute(property);
      if(value && /url\s*\(/i.test(value) && !/^url\(\s*["']?#[^)'"\s]+["']?\s*\)$/i.test(value))element.removeAttribute(property);
    }
  }
  const nonce=document.documentElement.dataset.frameNonce || crypto.randomUUID().replaceAll('-','');
  const markup=new XMLSerializer().serializeToString(root);
  return `<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'nonce-${nonce}'; connect-src 'none'; font-src 'none'; base-uri 'none'; form-action 'none'"><style>html,body{margin:0;width:100%;height:100%;overflow:hidden;background:white}svg{width:100%;height:100%;display:block}</style></head><body>${markup}<script nonce="${nonce}">window.FRAME_DATA=${escapeScript(JSON.stringify({order:frame.order,token}))};${vivusSource.replaceAll('</script','<\\/script')};(${drawingFrame.toString()})();<\/script></body></html>`;
}

class CorelReplay {
  constructor(container,{onMode=()=>{}}={}) {
    this.container=container;this.frames=[];this.position=0;this.mode='quick';this.progress=1;this.playing=false;this.onMode=onMode;this.token='';this.ready=false;this.blob=null;this.loadGeneration=0;
    container.innerHTML=`<div class="viewer-toolbar"><div class="mode-buttons" role="group" aria-label="展示模式"><button data-mode="quick" aria-pressed="true">快速完成</button><button data-mode="objects" aria-pressed="false">按对象渐进</button><button data-mode="strokes" aria-pressed="false">保存笔画回放</button></div><span class="quiet">已确认的原生快照</span></div><div class="canvas"><img hidden alt="已确认的原生图稿预览"><iframe hidden title="已保存原生曲线的展示动画" sandbox="allow-scripts"></iframe><div class="empty">还没有已确认的过程快照。绑定图稿后，通过 Codex / DSH 选择渐进模式并绘制；或先读取当前原生预览。</div></div><div class="playback" role="group" aria-label="绘制批次"><button data-action="previous">上一步</button><button data-action="play" aria-pressed="false">播放</button><button data-action="next">下一步</button><input data-action="seek" type="range" min="0" max="0" value="0" step="1" aria-label="已确认批次"><output data-part="count"></output></div><div class="animation-seek"><label>本批展示进度</label><input data-action="progress" type="range" min="0" max="1000" value="1000" aria-label="本批展示进度"><output data-part="progress-label">100%</output></div><div class="frame-label" role="status"></div><div class="frame-detail"></div><div class="presentation-note">笔画模式是根据保存命令顺序与原生导出几何生成的展示动画，不代表真实手写轨迹。播放不会调用模型或修改 CorelDRAW。完成时显示原生 PNG。</div>`;
    this.iframe=container.querySelector('iframe');this.image=container.querySelector('img');
    this.seek=container.querySelector('[data-action=seek]');this.scrub=container.querySelector('[data-action=progress]');
    this.playButton=container.querySelector('[data-action=play]');
    container.querySelectorAll('[data-mode]').forEach(button=>button.onclick=()=>{this.setMode(button.dataset.mode);this.onMode(this.mode);});
    container.querySelector('[data-action=previous]').onclick=()=>this.show(this.position-1);
    container.querySelector('[data-action=next]').onclick=()=>this.show(this.position+1);
    this.seek.oninput=()=>this.show(Number(this.seek.value));
    this.scrub.oninput=()=>{this.pause();this.setProgress(Number(this.scrub.value)/1000);};
    this.playButton.onclick=()=>this.playing?this.pause():this.play();
    this.listener=event=>{
      if(event.source!==this.iframe.contentWindow || event.data?.token!==this.token)return;
      if(event.data.type==='corel-frame-ready') {this.ready=true;this.objectCount=event.data.count;this.setProgress(this.progress);if(this.continueWhenReady){this.continueWhenReady=false;this.play(true);}}
      if(event.data.type==='corel-frame-progress') {
        this.currentObject=event.data.current;
        const name=event.data.current?` · 当前对象：${event.data.current}`:'';
        container.querySelector('.frame-detail').textContent=(this.frames[this.position]?.description || '')+name;
      }
    };
    window.addEventListener('message',this.listener);document.addEventListener('visibilitychange',()=>{if(document.hidden)this.pause();});this.updateControls();
  }
  setFrames(frames) {
    const selected=this.frames[this.position]?.request_id;
    this.frames=frames;this.seek.max=Math.max(0,frames.length-1);
    const same=frames.findIndex(frame=>frame.request_id===selected);
    this.show(same>=0?same:Math.max(0,frames.length-1));
  }
  setPreview(image,label='当前原生预览') {this.pause();this.image.src=image;this.image.hidden=false;this.iframe.hidden=true;this.container.querySelector('.empty').hidden=true;this.container.querySelector('.frame-label').textContent=label;}
  setMode(mode) {
    this.pause();this.mode=mode;
    this.container.querySelectorAll('[data-mode]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.mode===mode)));
    this.show(mode==='quick'?Math.max(0,this.frames.length-1):0);return mode;
  }
  show(index) {
    this.pause();this.ready=false;this.loadGeneration++;
    this.position=Math.max(0,Math.min(Math.max(0,this.frames.length-1),index));
    const frame=this.frames[this.position];
    if(this.blob){URL.revokeObjectURL(this.blob);this.blob=null;}
    this.iframe.removeAttribute('src');this.iframe.hidden=true;
    this.image.hidden=!frame;this.container.querySelector('.empty').hidden=!!frame;
    this.progress=this.mode==='quick'?1:0;
    if(frame) {
      this.image.src=frame.image;this.container.querySelector('.frame-label').textContent=frame.label;
      this.container.querySelector('.frame-detail').textContent=frame.description;
      if(this.mode!=='quick' && frame.svg && frame.order?.length) {
        try {this.token=crypto.randomUUID();this.blob=URL.createObjectURL(new Blob([frameDocument(frame,this.token)],{type:'text/html'}));this.iframe.src=this.blob;this.iframe.hidden=false;this.image.hidden=true;}
        catch(error){this.container.querySelector('.frame-detail').textContent=error.message;this.progress=1;}
      } else if(this.mode!=='quick') {this.progress=1;this.container.querySelector('.frame-detail').textContent=frame.description+' · 此旧记录仅有 PNG，按批次展示；没有保存的笔画顺序。';}
    }
    this.setProgress(this.progress);this.updateControls();
  }
  setProgress(value) {
    this.progress=Math.max(0,Math.min(1,value));this.scrub.value=Math.round(this.progress*1000);
    this.container.querySelector('[data-part=progress-label]').textContent=`${Math.round(this.progress*100)}%`;
    const frame=this.frames[this.position], advanced=this.mode!=='quick'&&frame?.svg&&frame.order?.length;
    this.scrub.disabled=!advanced;
    if(advanced) {const end=this.progress>=1;this.image.hidden=!end;this.iframe.hidden=end;if(this.ready)this.iframe.contentWindow.postMessage({type:'seek',token:this.token,progress:this.progress,mode:this.mode},'*');}
  }
  updateControls() {
    const n=this.frames.length;
    this.seek.value=this.position;this.seek.disabled=n<2;
    this.container.querySelector('[data-part=count]').textContent=n?`${this.position+1} / ${n}`:'0 / 0';
    this.container.querySelector('[data-action=previous]').disabled=!n||this.position===0;
    this.container.querySelector('[data-action=next]').disabled=!n||this.position===n-1;
    this.playButton.disabled=!n;
  }
  play(continuing=false) {
    if(!this.frames.length)return;
    if(!continuing && this.mode==='quick' && this.position===this.frames.length-1)this.show(0);
    const frame=this.frames[this.position];
    if(this.mode!=='quick' && frame.svg && frame.order?.length && !this.ready)return;
    if(this.progress>=1 && this.mode!=='quick')this.setProgress(0);
    this.playing=true;this.playButton.textContent='暂停';this.playButton.setAttribute('aria-pressed','true');
    const start=performance.now(), initial=this.progress;
    const baseDuration=this.mode==='quick'?1400:Math.max(2400,Math.min(16000,(this.objectCount||6)*650));
    const duration=this.mode==='quick'?baseDuration:Math.max(80,baseDuration*(1-initial));
    const next=()=>{
      this.pause();
      if(this.position>=this.frames.length-1)return;
      this.show(this.position+1);
      const nextFrame=this.frames[this.position];
      if(this.mode!=='quick' && nextFrame.svg && nextFrame.order?.length) {
        this.continueWhenReady=true;this.playing=true;this.playButton.textContent='暂停';this.playButton.setAttribute('aria-pressed','true');
      } else this.play(true);
    };
    const tick=now=>{
      if(!this.playing)return;
      const elapsed=(now-start)/duration;
      if(this.mode==='quick' || !frame.svg || !frame.order?.length) {
        if(elapsed>=1){next();return;}
      } else {this.setProgress(initial+elapsed*(1-initial));if(this.progress>=1){next();return;}}
      this.animation=requestAnimationFrame(tick);
    };
    this.animation=requestAnimationFrame(tick);
  }
  pause() {this.playing=false;this.continueWhenReady=false;cancelAnimationFrame(this.animation);this.playButton.textContent='播放';this.playButton.setAttribute('aria-pressed','false');}
}
window.CorelReplay=CorelReplay;
