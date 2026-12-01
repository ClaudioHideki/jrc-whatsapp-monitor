import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { overviewRows, compactQueueName, count } from "../static/pabx-overview-model.mjs";

const stateOf = row => row.in_call === true ? "in_call" : row.status;
const make = (extension, status, in_call = false) => ({ extension: String(extension), name: "Ramal " + extension, status, in_call, registered: status !== "unregistered", queues: [] });
const rows = [
  ...Array.from({length: 29}, (_, i) => make(200 + i, "unregistered")),
  ...Array.from({length: 11}, (_, i) => make(100 + i, "available")),
];
test("TV shows every one of 11 available extensions, not pages of 5 or 8", () => {
  assert.equal(overviewRows(rows, "", "operational", stateOf, true).length, 11);
  assert.equal(overviewRows(rows, "", "available", stateOf, true).length, 11);
  assert.equal(overviewRows(rows, "", "", stateOf, true).length, 40);
  assert.deepEqual(overviewRows(rows, "", "operational", stateOf, true).map(r => r.extension), rows.slice(29).map(r => r.extension));
});
test("priority, explicit all, site order and search", () => {
  const roster = [make(1, "unknown"), make(2, "available"), make(3, "busy"), make(4, "ringing"), make(5, "busy", true), make(6, "registered"), make(7, "unregistered")];
  assert.deepEqual(overviewRows(roster, "", "operational", stateOf, true).map(r => r.extension), ["5","4","2","3","6"]);
  assert.equal(overviewRows(roster, "", "", stateOf, true).length, 7);
  assert.deepEqual(overviewRows(roster, "", "", stateOf, false), roster);
  assert.deepEqual(overviewRows(roster, "Ramal 5", "operational", stateOf, true).map(r => r.extension), ["5"]);
});
test("queue labels keep meaningful qualifiers", () => {
  assert.equal(compactQueueName("Financeiro Operadora (0800 203 3333 / 0800 940 9990 / 1148004100)"), "Financeiro Operadora");
  assert.equal(compactQueueName("Suporte (Nível 2)"), "Suporte (Nível 2)");
  assert.equal(compactQueueName("Financeiro - Construtora JRC"), "Financeiro - Construtora JRC");
  assert.equal(compactQueueName("(0800 203 3333)"), "(0800 203 3333)");
});
// Exercise the actual overview renderer with a minimal DOM double; no network,
// credentials, or production data. Browser geometry is a separate check.
class Element {
  constructor(tag = "div") { this.tagName = tag; this.children = []; this.dataset = {}; this.attrs = {}; this.events = {}; this.value = ""; this.textContent = ""; this.hidden = false; }
  append(...els) { this.children.push(...els); for(const el of els) el.parent=this; }
  closest(tag) { return this.tagName===tag ? this : this.parent?.closest(tag) || null; }
  replaceChildren(...els) { this.children = els; }
  setAttribute(k,v) { this.attrs[k] = String(v); }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(k,fn) { this.events[k] = fn; }
  emit(k,e={}) { this.events[k]?.(e); }
  focus() {}
  querySelector(s) { return this.querySelectorAll(s)[0]; }
  querySelectorAll(s) {
    if (s === "span" || s === "input") return this.children.flatMap(c => [...(c.tagName === s ? [c] : []), ...c.querySelectorAll(s)]);
    return [];
  }
}
function renderHarness(tv) {
  const elements = new Map();
  const byId = id => {
    if (id === "pabx-day-refresh") return null;
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  };
  const overview = byId("pabx-overview");
  const dashboard = new Element();
  const link = new Element("a"); link.href = "https://example.test/tv/pabx?visao=geral";
  const filters = (tv ? ["operational", "", "available", "in_call"] : ["", "available", "in_call"]).map(state => {
    const el = new Element("button"); el.dataset.overviewFilter = state; el.append(new Element("span")); return el;
  });
  const metrics = ["extensions_in_call","available","received_today","answered_today","abandoned","average_wait","total_wait","average_handle","total_handle"].map(key=>{const card=new Element("article");const el=new Element("strong");el.dataset.overviewMetric=key;card.append(el);return el;});
  overview.querySelectorAll = s => s === "[data-overview-filter]" ? filters : s === "[data-overview-metric]" ? metrics : [];
  dashboard.querySelectorAll = () => [];
  const document = { body: {classList: {contains: () => tv}}, getElementById: byId, createElement: tag => new Element(tag), querySelector: s => s === "[data-status-url]" ? dashboard : link, addEventListener() {}, fullscreenEnabled: false };
  const window = {addEventListener() {}, setInterval() {throw Error("TV rotation must not be scheduled");}};
  const location = {search:"", hash:""};
  class Option extends Element {constructor(label){super("option");this.textContent=label;}}
  const source = readFileSync(new URL("../static/pabx-overview.js", import.meta.url), "utf8").replace(/^import[^\n]+\n/, "");
  new Function("count", "overviewRows", "compactQueueName", "document", "window", "location", "Option", source)(count, overviewRows, compactQueueName, document, window, location, Option);
  const queues = Array.from({length:9}, (_, i) => ({code: String(i+1), name:"Fila "+(i+1)+" (0800 123 4567)", monitored:true, members:[]}));
  queues[0].members = [{name:"Pessoa teste", extension:"1501", status:"available", in_call:false, paused:false}];
  const extensions = rows.map((r,i)=>({...r,queues:[queues[i%9]]}));
  dashboard.emit("pabx:snapshot", {detail:{networkError:false,snapshot:{state:"connected",stale:false,last_success:"2026-11-30T20:00:00Z",company:"Fixture",data:{queues,extensions,indicators:{available:11,extensions_in_call:0,ringing:0,unregistered:29}}}}});
  return {byId,filters,queues,extensions,metrics};
}
test("TV renderer shows 11 active and all 9 queue cards, all 40 on demand, selection still works", () => {
  const {byId,filters} = renderHarness(true);
  assert.equal(byId("pabx-overview-extensions").children.length,11);
  assert.equal(byId("pabx-overview-queues").children.length,9);
  assert.match(byId("pabx-overview-alert").textContent,/9 de 9 filas exibidas/);
  assert.equal(byId("pabx-overview-queues").children[0].children[0].title,"Fila 1 (0800 123 4567)");
  const member = byId("pabx-overview-queues").children[0].children[2].children[0];
  assert.equal(member.children[0].children[0].textContent,"1501");
  assert.equal(member.children[0].children[1].textContent,"Pessoa teste");
  const first=byId("pabx-overview-extensions").children[0];
  assert.equal(first.children.length,3);
  assert.equal(first.children[0].children[0].children[0].textContent,"100");
  assert.equal(first.children[0].children[0].children[1].textContent,"Ramal 100");
  assert.equal(member.children[1].textContent,"Disponível");
  filters.find(f=>f.dataset.overviewFilter==="").emit("click");
  assert.equal(byId("pabx-overview-extensions").children.length,40);
  const check=byId("pabx-overview-queue-options").querySelectorAll("input")[0];
  check.checked=true;
  byId("pabx-overview-queue").emit("change",{target:check});
  assert.equal(byId("pabx-overview-queues").children.length,1);
});
test("site retains all 40 extensions, 9 full queue names", () => {
  const {byId}=renderHarness(false);
  assert.equal(byId("pabx-overview-extensions").children.length,40);
  assert.equal(byId("pabx-overview-queues").children.length,9);
  assert.equal(byId("pabx-overview-queues").children[0].children[0].textContent,"Fila 1 (0800 123 4567)");
});

test("keep nine cards visible with unavailable values and valid zero",()=>{
  const {metrics}=renderHarness(true);
  const get=key=>metrics.find(el=>el.dataset.overviewMetric===key);
  assert.equal(get("extensions_in_call").textContent,"0");
  assert.equal(get("extensions_in_call").parent.hidden,false);
  assert.equal(get("available").textContent,"11");
  for(const key of ["received_today","answered_today","abandoned","average_wait","total_wait","average_handle","total_handle"])
    {assert.equal(get(key).parent.hidden,false);assert.equal(get(key).textContent,"—");}
});
