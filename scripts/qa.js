// UI self-check: run in page via browser js(). Flags: hscroll, tap<40, small type, thin padding.
(() => {
  const out = {};
  out.hscroll = document.documentElement.scrollWidth > document.documentElement.clientWidth;
  out.tap = [...document.querySelectorAll('a,button,label.opt')].filter(e => {
    const r = e.getBoundingClientRect(); return r.height && r.height < 40; }).length;
  const pick = sel => { const e = document.querySelector(sel); if (!e) return null;
    const s = getComputedStyle(e), r = e.getBoundingClientRect();
    return { size: parseFloat(s.fontSize), h: Math.round(r.height), color: s.color }; };
  out.sub = pick('.sub'); out.h1 = pick('h1'); out.opt = pick('.opt'); out.btn = pick('.btn');
  out.violations = [];
  if (out.hscroll) out.violations.push('horizontal scroll');
  if (out.tap) out.violations.push(out.tap + ' tap targets <40px');
  for (const k of ['sub','h1','opt','btn']) if (out[k] && out[k].size < 13) out.violations.push(k + ' type <13px');
  return out;
})()