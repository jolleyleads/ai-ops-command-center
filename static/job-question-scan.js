// Shared by the desktop extension and the optional Safari Shortcut.
function scanJobQuestions() {
  const visible = el => el.getClientRects().length && !el.closest("[hidden],[inert],[aria-hidden=true]") &&
    getComputedStyle(el).visibility === "visible";
  const normalize = x => String(x || "").replace(/\s+/g," ").trim().slice(0,650);
  const questions = [];
  const seen = new Set();
  for (const el of document.querySelectorAll("textarea,input[type=text],select,input[type=radio]")) {
    if (!visible(el) || el.disabled) continue;
    const group = el.closest("fieldset,[role=group],[role=radiogroup]");
    const groupLabel = group?.querySelector("legend")?.innerText;
    const label = Array.from(el.labels || [], node => node.innerText).join(" ");
    const referenced = (el.getAttribute("aria-labelledby") || "").split(/\s+/)
      .map(id=>id && document.getElementById(id)?.innerText).filter(Boolean).join(" ");
    const prompt = normalize((el.type==="radio"?groupLabel:"") || referenced || label ||
      el.getAttribute("aria-label") || groupLabel || el.placeholder);
    if (prompt.length < 10 || seen.has(prompt.toLowerCase())) continue;
    if (el.tagName !== "TEXTAREA" &&
        !/(\?|^(?:describe|explain|tell us|list|summarize|share|provide an example)\b)/i.test(prompt)) continue;
    // Never copy existing input values. Avoid secrets and obvious personalized labels.
    if (/\b(ssn|social security|password|passcode|one.time code|bank account)\b|[^\s@]+@[^\s@]+\.[a-z]+|\b\d{3}-\d{2}-\d{4}\b/i.test(prompt)) continue;
    seen.add(prompt.toLowerCase());questions.push(prompt);
    if(questions.length>=10)break;
  }
  const page = new URL(location.href);
  const keep = new Set(["gh_jid","jobid","job_id","requisitionid","reqid","jk"]);
  for (const name of [...page.searchParams.keys()]) {
    if (!keep.has(name.toLowerCase()) || !/^[A-Za-z0-9_-]{1,100}$/.test(page.searchParams.get(name))) page.searchParams.delete(name);
  }
  page.hash = "";
  return {title:normalize(document.title).slice(0,180),url:page.href,questions};
}
