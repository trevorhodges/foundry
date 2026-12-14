"""A review page for golden answers: ``foundry golden-review --vendor costco``.

Serves on 127.0.0.1 only. Products with disputed answers come first; each field
shows every proposal with its quote and whether the quote was found in the
page. Accepting, editing or marking a field unknown writes the answer file at
once with status ``verified`` (or ``unknown``), which re-drafts never change.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from foundry import golden
from foundry.golden_answers import FIELDS, Answer, AnswerStore, Proposal, settle
from foundry.golden_draft import page_text

ORDER = {"disputed": 0, "draft": 1, "agreed": 2, "unknown": 3, "verified": 4}


def _summary(product) -> dict:
    statuses = [a.status for a in product.answers.values()]
    return {
        "url_key": product.url_key,
        "title": product.title,
        "group": product.group,
        "reason": product.reason,
        "counts": {s: statuses.count(s) for s in ORDER if s in statuses},
        "rank": min((ORDER[s] for s in statuses), default=9),
    }


def apply(store: AnswerStore, body: dict, reviewer: str = "review") -> dict:
    """One review action on one field: accept a value, mark unknown, or reset."""
    product = store.get(body["url_key"])
    if product is None:
        raise KeyError(body["url_key"])
    field = body["field"]
    if field not in FIELDS:
        raise ValueError(f"unknown field {field!r}")
    answer = product.answers.setdefault(field, Answer())
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    action = body["action"]
    if action == "accept":
        answer.value = body.get("value")
        answer.status = "verified"
        answer.verified_by, answer.verified_at = reviewer, now
        answer.proposals.append(Proposal(source=reviewer, value=answer.value))
    elif action == "unknown":
        answer.value, answer.status = None, "unknown"
        answer.verified_by, answer.verified_at = reviewer, now
    elif action == "reset":
        answer.status, answer.verified_by, answer.verified_at = "draft", None, None
        answer.proposals = [p for p in answer.proposals if p.source != reviewer]
        settle(field, answer)
    else:
        raise ValueError(f"unknown action {action!r}")
    if body.get("note") is not None:
        answer.note = body["note"] or None
    store.put(product)
    return product.model_dump(mode="json")


def make_server(vendor: str, folder: Path, port: int = 8765) -> ThreadingHTTPServer:
    store = AnswerStore(folder / "products")
    records = golden.pinned_records(vendor, folder / "pages")

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, kind: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data, code: int = 200) -> None:
            self._send(code, json.dumps(data).encode(), "application/json")

        def log_message(self, *args) -> None:  # quiet
            pass

        def do_GET(self) -> None:
            if self.path == "/":
                self._send(200, PAGE.encode(), "text/html; charset=utf-8")
            elif self.path == "/api/products":
                items = sorted(
                    (_summary(p) for p in store.all()),
                    key=lambda s: (s["rank"], s["title"] or ""),
                )
                self._json(items)
            elif self.path.startswith("/api/product/"):
                key = self.path.rsplit("/", 1)[-1]
                product, record = store.get(key), records.get(key)
                if product is None or record is None:
                    self._json({"error": "not found"}, 404)
                    return
                self._json(
                    {
                        "product": product.model_dump(mode="json"),
                        "fields": list(FIELDS),
                        "text": page_text(record),
                        "images": [i.url for i in record.images]
                        + [i.url for v in record.variants for i in v.images],
                    }
                )
            else:
                self._json({"error": "not found"}, 404)

        def do_POST(self) -> None:
            if self.path != "/api/answer":
                self._json({"error": "not found"}, 404)
                return
            length = int(self.headers.get("Content-Length") or 0)
            try:
                self._json(apply(store, json.loads(self.rfile.read(length))))
            except (KeyError, ValueError) as exc:
                self._json({"error": str(exc)}, 400)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(vendor: str, folder: Path, port: int = 8765) -> None:
    server = make_server(vendor, folder, port)
    print(f"golden review: http://127.0.0.1:{port}/  (Ctrl-C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Golden review</title>
<style>
body{font:14px/1.4 system-ui,sans-serif;margin:0;display:flex;height:100vh;color:#222}
#list{width:340px;overflow:auto;border-right:1px solid #ddd}
#list div{padding:8px 10px;border-bottom:1px solid #eee;cursor:pointer}
#list div.on{background:#eef4ff}
#main{flex:1;overflow:auto;padding:16px 22px}
.chip{display:inline-block;padding:1px 6px;border-radius:9px;font-size:11px;margin-right:4px}
.disputed{background:#fde2e1}.draft{background:#fff3cd}.agreed{background:#d9f2e3}
.verified{background:#cfe3ff}.unknown{background:#e8e8e8}
table{border-collapse:collapse;width:100%}td{border-top:1px solid #eee;padding:6px;vertical-align:top}
.prop{margin:2px 0}.q{color:#555;font-style:italic}.bad{color:#b00}.ok{color:#080}
button{font-size:12px;margin:1px}input{width:260px;font:12px monospace}
.imgs img{height:110px;margin:0 4px 4px 0;border:1px solid #ddd}
pre{white-space:pre-wrap;background:#fafafa;padding:8px;max-height:360px;overflow:auto}
small{color:#666}
</style></head><body>
<div id="list"></div><div id="main"><p>Pick a product.</p></div>
<script>
const el=(t,a={},...k)=>{const e=document.createElement(t);Object.assign(e,a);
  k.forEach(c=>e.append(c));return e};
const show=v=>v===null||v===undefined?'∅':JSON.stringify(v);
let current=null;
async function loadList(){
  const items=await (await fetch('/api/products')).json();
  const list=document.getElementById('list');list.innerHTML='';
  for(const p of items){
    const d=el('div',{onclick:()=>open(p.url_key)});
    d.dataset.key=p.url_key;
    d.append(el('b',{textContent:p.title||p.url_key}),el('br'),
      el('small',{textContent:p.group+' · '+p.reason}),el('br'));
    for(const [s,n] of Object.entries(p.counts))d.append(el('span',{className:'chip '+s,textContent:s+' '+n}));
    if(p.url_key===current)d.className='on';list.append(d);
  }
}
async function post(body){
  const r=await fetch('/api/answer',{method:'POST',body:JSON.stringify(body)});
  if(!r.ok){alert((await r.json()).error);return}
  await open(current);await loadList();
}
async function open(key){
  current=key;
  const data=await (await fetch('/api/product/'+key)).json();
  const p=data.product,main=document.getElementById('main');main.innerHTML='';
  main.append(el('h2',{textContent:p.title}),
    el('a',{href:p.url,target:'_blank',textContent:p.url}),
    el('p',{},el('small',{textContent:p.group+' · '+p.reason+' · '+p.url_key})));
  const imgs=el('div',{className:'imgs'});
  data.images.forEach(u=>imgs.append(el('a',{href:u,target:'_blank'},el('img',{src:u+'?width=300',loading:'lazy'}))));
  main.append(imgs);
  const t=el('table');
  for(const f of data.fields){
    const a=p.answers[f]||{status:'draft',proposals:[]};
    const props=el('td');
    for(const pr of a.proposals){
      const found=pr.evidence_found===true?el('span',{className:'ok',textContent:' ✓'}):
        pr.evidence_found===false?el('span',{className:'bad',textContent:' ✗ quote not in page'}):'';
      props.append(el('div',{className:'prop'},el('b',{textContent:pr.source+': '}),show(pr.value),' ',
        pr.evidence?el('span',{className:'q',textContent:'“'+pr.evidence+'”'}):'',found,' ',
        el('button',{textContent:'accept',onclick:()=>post({url_key:key,field:f,action:'accept',value:pr.value})})));
    }
    const input=el('input',{value:show(a.value)==='∅'?'null':JSON.stringify(a.value)});
    const act=el('td',{},input,el('br'),
      el('button',{textContent:'save as verified',onclick:()=>{let v;try{v=JSON.parse(input.value)}catch(e){alert('Not JSON: '+e);return}
        post({url_key:key,field:f,action:'accept',value:v})}}),
      el('button',{textContent:'unknown',onclick:()=>post({url_key:key,field:f,action:'unknown'})}),
      el('button',{textContent:'reset',onclick:()=>post({url_key:key,field:f,action:'reset'})}));
    t.append(el('tr',{},el('td',{},el('b',{textContent:f}),el('br'),el('span',{className:'chip '+a.status,textContent:a.status})),
      el('td',{textContent:show(a.value)}),props,act));
  }
  main.append(t);
  const notes=[...new Set(Object.values(p.answers).flatMap(a=>a.proposals.filter(x=>x.reasoning).map(x=>x.source+': '+x.reasoning)))];
  if(notes.length)main.append(el('h3',{textContent:'Model notes'}),...notes.map(n=>el('p',{textContent:n})));
  main.append(el('h3',{textContent:'What the models read'}),el('pre',{textContent:data.text}));
  document.querySelectorAll('#list div').forEach(d=>d.className=d.dataset.key===key?'on':'');
}
loadList();
</script></body></html>
"""
