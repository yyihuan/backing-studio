"use strict";

// 文件大小均按十进制标注，便于用 kbps 和秒数直接对照。
function sizeText(bytes) {
  if (!bytes) return "大小未知";
  if (bytes < 1000) return bytes+" B";
  if (bytes < 1000000) return Math.round(bytes/1000)+" KB";
  return (bytes/1000000).toFixed(1)+" MB";
}

function createSourcePanel({$, api, jsonPost, time, warn, onChange}) {
  const url=$("url"), button=$("inspect"), info=$("sourceInfo"), tracks=$("audioOptions");
  const permit=$("permit"), status=$("inspectStatus"), profiles=$("profiles");
  const defaultHint=status.textContent;
  const keys=()=>Array.from(profiles.querySelectorAll("input:checked"), box=>box.value);
  const format=()=>tracks.querySelector(":checked")?.value;
  let receipt=null, request=null, scheduled=0, scan=null;

  function indicate(text, state="") {
    status.hidden=!text;
    status.textContent=text;
    status.dataset.state=state;
    button.textContent=request?"取消解析":receipt?"重新解析":"解析链接";
    button.disabled=!url.value.trim();
    button.setAttribute("aria-busy",String(Boolean(request)));
  }

  function invalidate(hint=defaultHint) {
    clearTimeout(scheduled);
    request?.abort();
    request=receipt=null;
    tracks.onchange=null;
    tracks.replaceChildren();
    info.hidden=true;
    permit.checked=false;
    permit.closest("label").hidden=true;
    $("outputHint").textContent="高码率 M4A";
    warn();
    indicate(hint);
    onChange();
  }

  function reset() {
    scan?.abort();
    scan=null;
    profiles.replaceChildren();
    profiles.hidden=true;
    $("findProfiles").disabled=false;
    $("findProfiles").textContent="选择浏览器配置";
    $("authInfo").textContent="默认公开访问";
    invalidate();
  }

  function bitrate(item) {
    if (!item.kbps) return "码率未知";
    const value=Math.round(item.kbps*10)/10;
    return (item.kbps_estimated?"约 ":"")+value+" kbps";
  }

  function row(item, index, duplicate) {
    const label=document.createElement("label");
    label.className="audioOption";
    const choice=document.createElement("input");
    choice.type="radio";
    choice.name="audioFormat";
    choice.value=item.id;
    choice.checked=index===0;
    const rate=document.createElement("strong"), details=document.createElement("small");
    const size=document.createElement("span");
    rate.textContent=bitrate(item);
    const parts=[item.codec, item.container!==item.codec && item.container,
      item.rate && (item.rate/1000)+" kHz", item.language,
      item.channels && item.channels!==2 && item.channels+" 声道", duplicate && "#"+item.id];
    details.textContent=parts.filter(Boolean).join(" · ");
    size.textContent=(item.size_estimated?"约 ":"")+sizeText(item.size_bytes);
    label.title="音轨 "+item.id+" · "+details.textContent;
    label.append(choice,rate,details,size);
    return label;
  }

  function explain(data) {
    const item=data.source.formats.find(option=>option.id===format());
    const size=item.size_bytes?(item.size_estimated?"约 ":"为 ")+sizeText(item.size_bytes):"未知";
    const selected=(item.includes_video?"含画面下载量":"所选音源大小")+size+"。";
    const seconds=data.source.seconds;
    const projection=seconds
      ? "按 "+Number(seconds.toFixed(3))+" 秒 × "+data.target_kbps+" kbps ÷ 8 计算，预计导出约 "+sizeText(data.m4a_bytes)+"。"
      : "平台未提供时长，暂时无法估算成品大小。";
    $("sizeExplanation").textContent=selected+projection+
      "换档会影响下载量和听感。时长相同，导出估算就相同。更高的编码码率无法恢复已丢失的细节，实际大小以成品为准。";
  }

  function render(data) {
    const song=data.source, formats=song.formats, best=formats[0];
    const title=[song.track || song.title, song.artist].filter(Boolean).join(" · ");
    $("songName").textContent=title;
    $("videoName").hidden=!song.track || song.title===song.track;
    $("videoName").textContent="视频 · "+song.title;
    const via=song.profile_index==null?"公开访问":"已选配置 "+(song.profile_index+1);
    $("songMeta").textContent=[song.platform,song.seconds?time(song.seconds):"时长未知",
      song.uploader && "发布者 "+song.uploader,via].filter(Boolean).join(" · ");
    $("sourceCount").textContent="可选音源 · "+formats.length+" 档";
    const incomplete=formats.some(item=>!item.kbps);
    const highest=(incomplete?"已知最高":"最高")+(best.kbps_estimated?"":" ");
    $("topRate").textContent=best.kbps ? highest+bitrate(best) : "平台未提供音频码率";
    const names=formats.map(item=>[bitrate(item),item.codec,item.container,item.rate,item.language,item.channels].join("/"));
    tracks.replaceChildren(...formats.map((item,i)=>row(item,i,names.indexOf(names[i])!==names.lastIndexOf(names[i]))));
    tracks.scrollTop=0;
    $("streamNote").hidden=!best.includes_video;
    $("streamNote").textContent="仅有带画面的音源，右侧大小包含视频。制作时只保留声音。";
    $("estimated").textContent=data.m4a_bytes?"约 "+sizeText(data.m4a_bytes):"暂无法估算";
    $("estimateBasis").textContent=data.m4a_bytes?"按 "+data.target_kbps+" kbps 估算":"平台未提供时长";
    $("calculation").open=false;
    tracks.onchange=()=>explain(data);
    explain(data);
    $("outputHint").textContent="M4A · 目标 "+data.target_kbps+" kbps";
    info.hidden=false;
    permit.closest("label").hidden=false;
  }

  async function inspect() {
    if (request) return invalidate("已取消解析，可以重新解析。");
    const value=url.value.trim();
    if (!value) return;
    invalidate("");
    const controller=request=new AbortController();
    indicate("正在读取标题和可选音轨，尚未下载音频…","loading");
    try {
      const data=await api("inspect",{...jsonPost({url:value,profiles:keys()}),signal:controller.signal});
      if (request!==controller) return;
      render(data);
      receipt=data.preview_id;
      request=null;
      indicate("");
      onChange();
    } catch (error) {
      if (request!==controller) return;
      request=null;
      indicate(error.message,"error");
    }
  }

  url.oninput=event=>{
    for (const box of profiles.querySelectorAll("input:checked")) box.checked=false;
    $("authInfo").textContent="默认公开访问";
    invalidate(url.value.trim()?"按回车或点「解析链接」查看可选音源。":defaultHint);
    if (url.value.trim() && event.inputType==="insertFromPaste") scheduled=setTimeout(inspect,250);
  };
  url.onkeydown=event=>{
    if (event.key==="Enter" && !event.isComposing && !request) {
      event.preventDefault();
      inspect();
    }
  };
  button.onclick=inspect;
  permit.onchange=()=>warn();
  profiles.onchange=()=>{
    const count=keys().length;
    $("authInfo").textContent=count?"本次已选 "+count+" 项":"默认公开访问";
    invalidate("浏览器配置已变更，请点击「解析链接」。");
  };
  $("findProfiles").onclick=async ()=>{
    reset();
    const find=$("findProfiles"), controller=scan=new AbortController();
    find.disabled=true;
    try {
      const list=await api("profiles",{method:"POST",signal:controller.signal});
      if (scan!==controller) return;
      find.textContent="重新查找";
      profiles.hidden=false;
      for (const profile of list) {
        const label=document.createElement("label"), check=document.createElement("input");
        label.className="check";
        check.type="checkbox";
        check.value=profile.key;
        label.append(check,document.createTextNode(profile.label));
        profiles.append(label);
      }
      const note=document.createElement("small");
      note.textContent=list.length?"解析和制作时只尝试勾选的配置，最后尝试公开访问。不会导出 Cookie。":"未找到可用的浏览器配置，可尝试公开访问或上传本地文件。";
      profiles.append(note);
    } catch (error) {
      if (scan===controller) indicate(error.message,"error");
    } finally {
      if (scan===controller) {scan=null;find.disabled=false}
    }
  };

  function selection() {
    if (!receipt || !format()) throw Error("请先解析链接并选择音轨。");
    if (!permit.checked) throw Error("请确认你有权下载这条视频。");
    return {url:url.value.trim(),profiles:keys(),authorized:true,preview_id:receipt,format_id:format()};
  }

  return {reset,selection,ready:()=>Boolean(receipt && format()),
    submitted:id=>{if (id===receipt) reset()}};
}
