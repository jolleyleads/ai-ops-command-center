"use strict";
const $=id=>document.getElementById(id);
const root="/api/operator/job-apply";
let csrf, rows=[];
const notice=text=>$("notice").textContent=text;

function prefill(){
  if (!location.hash.startsWith("#review=")) return;
  const data=location.hash.slice(8);
  history.replaceState(null,"",location.pathname+location.search);
  if(data.length>33000)return;
  try{
    const p=JSON.parse(decodeURIComponent(data));
    if(typeof p.title==="string")$("title").value=p.title.slice(0,180);
    if(typeof p.url==="string"&&p.url.startsWith("https://"))$("url").value=p.url.slice(0,1500);
    if(Array.isArray(p.questions))$("questions").value=p.questions.filter(q=>typeof q==="string")
      .slice(0,12).map(q=>q.replace(/\s+/g," ").slice(0,700)).join("\n");
  }catch{}
}

async function requestJSON(path="", payload){
  const opts={cache:"no-store",credentials:"same-origin"};
  if(payload!==undefined){
    opts.method="POST";
    opts.headers={"Content-Type":"application/json","X-CSRF-Token":csrf};
    opts.body=JSON.stringify(payload);
  }
  const response=await fetch(root+path,opts);
  let data={};
  try{data=await response.json();}catch{}
  if (!response.ok||!data.ok) {
    const err=new Error(data.error||"AutoMake couldn’t complete that step.");
    err.status=response.status;throw err;
  }
  return data;
}
function make(tag,text,cls){
  const el=document.createElement(tag);el.textContent=text;
  if(cls)el.className=cls;
  return el;
}
function upsert(job){rows=[job,...rows.filter(other=>other.id!==job.id)];renderJobs();}
function renderJobs(){
  const items=rows.map(job=>{
    const li=make("li",""), name=make("b",job.title+" · "+job.company);
    li.append(name, make("span",job.status==="applied"?"Applied":"In review","badge"));
    if(job.url){
      try{
        const url=new URL(job.url);
        if(url.protocol==="https:"){
          const a=make("a","Open employer’s form");a.href=url.href;a.rel="noopener noreferrer";a.target="_blank";
          const p=make("p","");p.append(a);li.append(p);
        }
      }catch{}
    }
    if(job.status!=="applied"){
      const button=make("button","Mark applied");button.type="button";li.append(button);
      button.onclick=async()=>{
        if(!window.confirm("Did you already submit this application on the employer’s site?"))return;
        button.disabled=true;
        try{const data=await requestJSON("/"+encodeURIComponent(job.id)+"/applied",{submitted:true});
          upsert(data.application);notice("Marked applied in your tracker. No application was sent by AutoMake.");
        }catch(e){notice(e.message);button.disabled=false;}
      };
    }
    return li;
  });
  $("jobs").replaceChildren(...(items.length?items:[make("li","No applications tracked yet.")]));
}
function renderDrafts(items){
  $("drafts").replaceChildren(...items.map(item=>{
    const card=make("article","");
    card.append(make("p",item.question,"question"));
    if(item.answer){
      const box=document.createElement("textarea");box.value=item.answer;box.rows=4;
      box.setAttribute("aria-label","Draft answer: "+item.question);
      const copy=make("button","Copy answer");copy.type="button";
      copy.onclick=async()=>{
        try{await navigator.clipboard.writeText(box.value);copy.textContent="Copied";}
        catch{box.focus();box.select();copy.textContent="Select and copy the answer";}
      };
      card.append(box,copy);
    }
    card.append(make("p",item.note,"small"));return card;
  }));
  $("review").hidden=false;$("review").scrollIntoView({block:"start"});
}
async function load(){
  try{
    const data=await requestJSON();csrf=data.csrf;rows=data.rows;renderJobs();
    $("signin").hidden=true;$("job").hidden=false;$("tracker").hidden=false;
    $("resume").textContent=data.has_saved_resume?"Uses the private résumé already saved in AutoMake.":"No résumé found here. Add your professional experience above.";
    notice(data.ai_available?"Ready. Nothing goes to the employer until you submit.":"AI drafting isn’t configured on this server.");
  }catch(e){
    $("signin").hidden=![401,403].includes(e.status);
    notice([401,403].includes(e.status)?"Sign in as the AutoMake owner to start.":e.message);
  }
}
$("recheck").onclick=load;
$("job").addEventListener("submit",async e=>{
  e.preventDefault();
  const btn=$("activate");
  if(btn.disabled)return;
  const questions=$("questions").value.split(/\n/).map(q=>q.trim()).filter(Boolean);
  if(!questions.length||questions.length>12||questions.some(q=>q.length>700)){
    notice("Use 1–12 questions, one per line and no more than 700 characters each.");return;
  }
  btn.disabled=true;btn.textContent="Drafting answers…";notice("Preparing drafts from your professional experience.");
  $("review").hidden=true;
  try{
    const data=await requestJSON("/activate",{title:$("title").value,company:$("company").value,url:$("url").value,
      questions,facts:$("facts").value});
    upsert(data.application);renderDrafts(data.drafts);
    notice("Drafts ready to review. Nothing was submitted.");
  }catch(e){notice(e.message);}
  finally{btn.disabled=false;btn.textContent="Activate answer workflow";}
});
prefill();load();
