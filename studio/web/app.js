"use strict";
const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="studio"]').content;
const statusText = {queued:"排队中",running:"制作中",stopping:"停止中",failed:"未完成",cancelled:"已取消",done:"已完成"};
const pending = job => job && ["queued","running","stopping"].includes(job.status);
const keyText = n => n === 0 ? "原调" : (n > 0 ? "升 " : "降 ") + Math.abs(n) + " 半音";
const signed = n => n > 0 ? "+" + n : String(n);
const time = value => Math.floor((value || 0)/60) + ":" + String(Math.floor(value || 0)%60).padStart(2,"0");
const mode = () => sourceJob ? "reuse" : $("source").hidden ? "link" : "local";
let chosen = null, sourceJob = null, jobs = [], selectedId = null, config = null;
let busy = false, revision = 0, toastTimer = 0, previousId = null;
const current = () => jobs.find(job => job.id === selectedId);
const audio = $("audio");

async function api(path, options={}) {
  const response = await fetch("/api/"+path, {...options,headers:{"X-Studio":token,...options.headers}});
  if (response.status===403) throw Error("会话已改变，请刷新页面。");
  if (response.status===404) throw Error("任务已移除或程序已重启，请刷新页面。");
  const result = await response.json().catch(()=>null);
  if (!response.ok || !result) throw Error(result?.error || "操作未完成，请检查本机服务。");
  return result;
}
function jsonPost(data) {
  return {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)};
}
function message(text) {
  clearTimeout(toastTimer);
  $("notice").textContent=text;
  $("notice").hidden=false;
  toastTimer=setTimeout(()=>$("notice").hidden=true,3800);
}
function warn(text="") {
  $("error").textContent=text;
  $("error").hidden=!text;
}
function clearAuth() {
  $("permit").checked=false;
  $("profiles").replaceChildren();
  $("profiles").hidden=true;
  $("findProfiles").textContent="选择浏览器配置";
  $("authInfo").textContent="默认公开访问";
}
function setSource(name, job=null) {
  sourceJob=job;
  warn();
  if (name!=="link") clearAuth();
  $("source").hidden=name!=="local";
  $("remote").hidden=name!=="link";
  $("reuse").hidden=name!=="reuse";
  $("separation").hidden=Boolean(job);
  document.querySelector(".tabs").hidden=Boolean(job);
  for (const tab of ["local","link"]) $(tab).setAttribute("aria-pressed",String(tab===name));
  if (job) {
    $("baseName").textContent=job.title;
    $("editorTitle").textContent="再做一版";
    $("pitch").focus({preventScroll:true});
    $("editorTitle").scrollIntoView({block:"nearest",behavior:"smooth"});
  } else $("editorTitle").textContent="制作伴奏";
  updateSettings();
}
function setFile(file) {
  if (file && (!file.size || file.size>(config?.max_bytes ?? 2*1024**3))) {
    setFile(null);
    warn("请选择非空文件，大小不能超过 2 GiB。");
    return;
  }
  chosen=file;
  $("file").value="";
  warn();
  $("drop").title=file?.name || "";
  $("dropIcon").setAttribute("href",file?"#i-wave":"#i-upload");
  if (file) {
    $("dropTitle").textContent=file.name;
    $("dropInfo").textContent=(file.size/1048576).toFixed(1)+" MB  ·  点击更换文件";
  } else {
    $("dropTitle").innerHTML="拖入音视频，或<span>选择文件</span>";
    $("dropInfo").textContent="支持 MP4、M4A、MP3、WAV、FLAC 等格式";
  }
}
function updateSettings() {
  const steps=Number($("pitch").value);
  const pct=50+steps*100/24;
  $("pitch").style.setProperty("--lo",Math.min(50,pct)+"%");
  $("pitch").style.setProperty("--hi",Math.max(50,pct)+"%");
  $("pitch").setAttribute("aria-valuetext",keyText(steps));
  $("restore").textContent=steps ? signed(steps)+" 半音" : "原调";
  $("down").disabled=steps<=-12;
  $("up").disabled=steps>=12;
  $("large").hidden=Math.abs(steps)<4;
  const separating=mode()!=="reuse" && $("separate").checked;
  $("start").querySelector("span").textContent=busy ? "正在提交…" :
      mode()==="reuse" ? "生成新版本" : separating ? "开始制作" : steps ? "开始变调" : "提取并导出音频";
  const errors=config?.errors || {};
  const issue=errors.export || (steps && errors.pitch) || (separating && errors.separate)
    || (mode()!=="reuse" && errors.decode);
  $("unavailable").textContent=issue || "";
  $("unavailable").hidden=!issue;
  $("start").disabled=busy || !config || Boolean(issue);
  $("separateNote").textContent=separating ? "保留伴奏，已有伴奏时可关闭" : "保留全部声音，适合已有伴奏";
}
function reset() {
  $("url").value="";
  $("separate").checked=true;
  $("wav").checked=false;
  $("pitch").value=0;
  setFile(null);
  setSource("local");
}
function profileIds() {return Array.from($("profiles").querySelectorAll("input:checked"), e=>e.value)}
$("findProfiles").onclick=async ()=>{
  clearAuth();
  const button=$("findProfiles");
  button.disabled=true;
  try {
    const profiles=await api("profiles",{method:"POST"});
    if(mode()!=="link") return;
    button.textContent="重新查找";
    const box=$("profiles");
    box.hidden=false;
    for(const profile of profiles) {
      const label=document.createElement("label"), check=document.createElement("input");
      label.className="check";
      check.type="checkbox"; check.value=profile.key;
      check.onchange=()=>{
        const count=profileIds().length;
        $("authInfo").textContent=count?"本次已选 "+count+" 项":"默认公开访问";
      };
      label.append(check,document.createTextNode(profile.label));
      box.append(label);
    }
    const note=document.createElement("small");
    note.textContent=profiles.length?"只尝试勾选的配置，最后尝试公开访问。不会导出 Cookie。":"未找到可用的浏览器配置，可尝试公开访问或上传本地文件。";
    box.append(note);
  } catch(error) {warn(error.message)} finally {button.disabled=false}
};
$("drop").onclick=()=>$("file").click();
$("file").onchange=event=>{if(event.target.files.length) setFile(event.target.files[0])};
for (const event of ["dragover","drop"]) document.addEventListener(event,e=>e.preventDefault());
$("drop").ondragover=()=>$("drop").classList.add("over");
$("drop").ondragleave=()=>$("drop").classList.remove("over");
$("drop").ondrop=event=>{
  $("drop").classList.remove("over");
  if(event.dataTransfer.files.length!==1) return warn("一次拖入一个文件即可。");
  setFile(event.dataTransfer.files[0]);
};
$("url").oninput=()=>{
  warn();
  $("permit").checked=false;
  for (const choice of $("profiles").querySelectorAll("input:checked")) choice.checked=false;
  $("authInfo").textContent="默认公开访问";
};
$("link").onclick=()=>{setSource("link");$("url").focus()};
$("local").onclick=()=>setSource("local");
$("reset").onclick=reset;
$("newSource").onclick=reset;
$("pitch").oninput=updateSettings;
$("separate").onchange=updateSettings;
$("up").onclick=()=>{$("pitch").stepUp();updateSettings()};
$("down").onclick=()=>{$("pitch").stepDown();updateSettings()};
$("restore").onclick=()=>{$("pitch").value=0;updateSettings()};
$("help").onclick=()=>$("guide").showModal();
$("close").onclick=()=>$("guide").close();
$("again").onclick=()=>{
  const job=current();
  if(job?.can_reuse){
    $("wav").checked=Boolean(job.files.wav);
    $("pitch").value=job.semitones;
    setSource("reuse",job);
  }
};
$("start").onclick=async ()=>{
  if (busy || !config) return;
  warn();
  busy=true;
  updateSettings();
  const options={semitones:Number($("pitch").value),wav:$("wav").checked};
  const from=mode();
  try {
    let job;
    if(from==="reuse"){
      job=await api("jobs/"+sourceJob.id+"/retune",jsonPost(options));
    } else {
      options.separate=$("separate").checked;
      if(from==="link"){
        const url=$("url").value.trim();
        if(!url) throw Error("请先粘贴视频链接。");
        if(!$("permit").checked) throw Error("请确认你有权下载这条视频。");
        job=await api("jobs",jsonPost({...options,url,authorized:true,profiles:profileIds()}));
        clearAuth();
      } else {
        if(!chosen) throw Error("请先选择音频或视频文件。");
        job=await api("jobs",{method:"POST",headers:{"Content-Type":"application/octet-stream",
          "X-Name":encodeURIComponent(chosen.name),"X-Settings":encodeURIComponent(JSON.stringify(options))},body:chosen});
      }
    }
    revision++;
    jobs=[job,...jobs.filter(item=>item.id!==job.id)];
    choose(job.id);
    if(matchMedia("(max-width:780px)").matches) $("preview").scrollIntoView({behavior:"smooth"});
    await refresh();
  } catch(error) {warn(error.message)}
  finally {busy=false;updateSettings()}
};

function paintWave(){
  const canvas=$("wave"), pen=canvas.getContext("2d");
  const w=canvas.clientWidth, h=canvas.clientHeight, ratio=window.devicePixelRatio || 1;
  if(!w || !h) return;
  if(canvas.width!==Math.round(w*ratio)||canvas.height!==Math.round(h*ratio)){
    canvas.width=Math.round(w*ratio); canvas.height=Math.round(h*ratio);
  }
  pen.setTransform(ratio,0,0,ratio,0,0);
  pen.clearRect(0,0,w,h);
  const levels=current()?.playback?.peaks;
  const pieces=Math.floor(w/4);
  const cursor=Number($("seek").value)/1000;
  for(let i=0;i<pieces;i++){
    const level=levels ? levels[Math.floor(i*levels.length/pieces)]/100 :
      .14+.27*Math.pow(Math.sin(.45*i+.2),2)*(.6+Math.sin(.21*i)**2)+.11*Math.sin(3.3*i);
    const height=Math.max(3,(h-6)*level);
    pen.fillStyle=levels ? (i/pieces<cursor?"#ff7445":"#d7d9d4"):"#60635f";
    pen.beginPath();
    pen.roundRect(i*w/pieces+1,(h-height)/2,2.3,height,1.15);
    pen.fill();
  }
}
function playing(on){
  $("preview").classList.toggle("playing",on);
  $("playIcon").setAttribute("href",on?"#i-pause":"#i-play");
  $("play").setAttribute("aria-label",on?"暂停":"播放");
}
$("play").onclick=async ()=>{
  if(!audio.paused) return audio.pause();
  try {await audio.play()} catch {message("浏览器无法播放此音轨，请下载后试听。")}
};
audio.onplay=()=>playing(true);
audio.onpause=()=>playing(false);
audio.ontimeupdate=()=>{
  $("position").textContent=time(audio.currentTime);
  $("seek").setAttribute("aria-valuetext",time(audio.currentTime)+" / "+time(audio.duration));
  $("seek").value=audio.duration ? 1000*audio.currentTime/audio.duration:0;
  paintWave();
};
$("seek").oninput=()=>{
  if(Number.isFinite(audio.duration)) audio.currentTime=audio.duration*Number($("seek").value)/1000;
  paintWave();
};
new ResizeObserver(paintWave).observe($("wave").parentElement);
function paired(job) {
  if(job?.status!=="done") return;
  const peers=jobs.filter(item=>item.family===job.family && item.status==="done" && item.semitones!==job.semitones);
  return peers.find(item=>item.id===previousId) || peers.find(item=>!item.semitones) || peers[0];
}
$("compare").onclick=()=>{
  const target=paired(current());
  if(target) choose(target.id);
};
function showPlayer(job){
  const ready=job?.status==="done", running=pending(job), stats=job?.playback;
  const url=ready ? "/media/"+job.id+"/" : "";
  if((audio.getAttribute("src") || "") !== (url?url+"m4a":"")){
    audio.pause();
    if(url) audio.src=url+"m4a";
    else audio.removeAttribute("src");
    audio.load();
    $("seek").value=0; $("position").textContent="0:00";
  }
  $("state").dataset.state=job?.status || "";
  $("state").querySelector("span").textContent=job ? statusText[job.status] : "待机";
  $("track").textContent=job?.title || "等待制作";
  $("track").title=job?.title || "";
  $("stickerKey").textContent=signed(job?.semitones || 0);
  $("summary").textContent=!job ? "完成后可在这里试听和下载" :
    ready ? [keyText(job.semitones),stats.rate/1000+" kHz",stats.kbps+" kbps","立体声"].join("  ·  ") :
    running ? (job.index+1)+" / "+job.labels.length+"  ·  "+job.labels[job.index] : job.detail;
  $("duration").textContent=time(stats?.seconds);
  $("seek").disabled=$("play").disabled=!ready;
  $("downloads").hidden=Boolean(job && !ready);
  $("again").hidden=!job?.can_reuse;
  const other=paired(job);
  $("compare").hidden=!other;
  $("compare").textContent=other?"同段对比 · "+keyText(other.semitones):"";
  for (const [kind,link] of [["m4a",$("m4a")],["wav",$("wavFile")]]){
    const file=job?.files[kind];
    link.hidden=kind==="wav"&&!file;
    link.setAttribute("aria-disabled",String(!file));
    if(file){
      link.href=url+kind+"?download=1";
      link.download=file.name;
      link.title=file.name+" · "+(file.bytes/1048576).toFixed(1)+" MB";
    } else {
      link.removeAttribute("href");
      link.removeAttribute("download");
      link.removeAttribute("title");
    }
  }
  $("preview").classList.toggle("working",job?.status==="running");
  $("work").hidden=!running;
  if(running){
    $("workText").textContent=job.detail;
    $("progress").style.width=((job.index+job.fraction)/job.labels.length*100)+"%";
    $("stop").disabled=job.status==="stopping";
  }
  $("notes").hidden=!job?.notes.length;
  $("notes").textContent=job?.notes.join("  ") || "";
  paintWave();
}
async function removeOrCancel(job) {
  if(!job || job.status==="stopping") return;
  const cancelling=pending(job);
  if(!cancelling && job.can_reuse && !confirm("移除这条任务和临时母带？已下载的成品不受影响。"))return;
  try{
    const base="jobs/"+job.id;
    if(cancelling) await api(base+"/cancel",{method:"POST"});
    else {
      if(job.id===selectedId) audio.pause();
      await api(base,{method:"DELETE"});
      if(sourceJob?.id===job.id) reset();
    }
    await refresh();
  }catch(error){message(error.message)}
}
$("stop").onclick=()=>removeOrCancel(current());
function list(){
  $("count").textContent=jobs.length;
  const box=$("list");
  box.replaceChildren();
  if(!jobs.length){
    const empty=document.createElement("div");
    empty.className="empty"; empty.textContent="本次还没有制作任务"; box.append(empty);
    return;
  }
  for (const job of jobs){
    const row=document.createElement("div");
    row.className="job"+(job.id===selectedId?" active":"");
    row.innerHTML='<button class="item"><span class="circle"><svg><use href="#i-wave"/></svg></span><span class="meta"><strong></strong><small></small></span></button><span class="badge"></span><button class="action"><svg><use/></svg></button>';
    row.querySelector("strong").textContent=job.title;
    row.querySelector("small").textContent=(job.separate?"伴奏":"保留全部声音")+" · "+keyText(job.semitones)+(pending(job)?" · "+job.detail:"");
    const badge=row.querySelector(".badge"),button=row.querySelector(".action");
    badge.textContent=statusText[job.status];badge.classList.add(job.status);
    row.querySelector(".item").onclick=()=>{
      choose(job.id);
      $("preview").scrollIntoView({behavior:"smooth",block:"nearest"});
    };
    button.querySelector("use").setAttribute("href",pending(job)?"#i-x":"#i-trash");
    button.title=pending(job)?"取消任务":"移除任务";
    button.setAttribute("aria-label",button.title+" "+job.title);
    button.onclick=()=>removeOrCancel(job);
    box.append(row);
  }
}
function choose(id){
  const before=current(), next=jobs.find(job=>job.id===id);
  const related=before?.status==="done" && next?.status==="done"
      && before.id!==id && before.family===next.family;
  const at=related && !audio.ended ? audio.currentTime : 0;
  const resume=related && !audio.paused && !audio.ended;
  if(before?.status==="done" && before.id!==id) previousId=before.id;
  selectedId=id;
  showPlayer(next);
  if(at>0) audio.currentTime=Math.min(at,next.playback.seconds);
  if(resume) audio.play().catch(()=>message("已切换版本，点击播放继续。"));
  list();
}
async function refresh(){
  const seq=++revision;
  const data=await api("jobs");
  if(seq!==revision) return;
  if(JSON.stringify(data)===JSON.stringify(jobs) && $("list").children.length) return;
  jobs=data;
  if(sourceJob&&!jobs.some(j=>j.id===sourceJob.id))reset();
  choose(current()?.id || jobs[0]?.id || null);
}
async function poll(){
  try {
    if(!config){
      config=await api("setup");
      $("limits").textContent=config.max_bytes/1024**3+" GiB，"+config.max_minutes+" 分钟";
      $("env").textContent=Object.values(config.engines).join(" · ");
      if(Object.keys(config.errors).length) $("env").textContent+=" · "+Object.values(config.errors).join(" ");
      updateSettings();
    }
    await refresh();
    $("online").classList.remove("offline");
    $("online").lastChild.textContent="本机运行";
  } catch (error) {
    $("online").classList.add("offline");
    $("online").lastChild.textContent="连接中断";
    if(!config)warn("连接本机程序失败，确认启动窗口仍然打开后刷新网页。");
  } finally {
    setTimeout(poll,jobs.some(pending)?850:4000);
  }
}
updateSettings();
poll();
