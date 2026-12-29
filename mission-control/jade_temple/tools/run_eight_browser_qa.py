#!/usr/bin/env python3
"""Local HTTP real-CSP, three-viewport interactive JADE eight-point QA."""
from __future__ import annotations
import functools
import hashlib
import http.server
import json
import os
import threading
from pathlib import Path
from playwright.sync_api import sync_playwright
def _require(condition, message):
    """Preserve evidence validation even under python -O."""
    if not condition:
        raise AssertionError(message)


ROOT=Path(__file__).resolve().parents[1]
SITE=ROOT/'site'
OUT=ROOT/'qa/nplus3'
OUT.mkdir(parents=True,exist_ok=True)
class Quiet(http.server.SimpleHTTPRequestHandler):
 def log_message(self,*args):pass
 def do_GET(self):
  if self.path == '/favicon.ico':
   self.send_response(204);self.end_headers();return
  return super().do_GET()
handler=functools.partial(Quiet,directory=str(SITE))
server=http.server.ThreadingHTTPServer(('127.0.0.1',0),handler)
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
base=f'http://127.0.0.1:{server.server_port}/'
report={'schema':'jade.temple.eightpoint_browser.v3','source':'site/eightpoint.html',
 'evidence_level':'LOCAL_HTTP_CSP_PRESENTATION_QA_ONLY','hosted_github_pages_qualified':False,
 'authorities_unchanged':True,'viewports':{},'errors':[]}
try:
 with sync_playwright() as pw:
  kwargs={'headless':True,'args':['--no-sandbox']}
  if Path('/usr/bin/chromium').is_file():kwargs['executable_path']='/usr/bin/chromium'
  browser=pw.chromium.launch(**kwargs)
  try:
   for name,width,height in [('desktop',1440,1000),('laptop',1280,800),('mobile',390,844)]:
    page=browser.new_page(viewport={'width':width,'height':height},device_scale_factor=1)
    errors=[];external=[]
    page.on('pageerror',lambda e:errors.append('JS '+str(e)))
    page.on('console',lambda m:errors.append('CONSOLE '+m.text) if m.type=='error' else None)
    page.on('request',lambda req:external.append(req.url) if not req.url.startswith(base) else None)
    try:
     if os.environ.get('JADE_SKIP_HTTP')=='1':
      from playwright.sync_api import Error as PlaywrightError
      raise PlaywrightError('net::ERR_BLOCKED_BY_ADMINISTRATOR; offline rendering mode')
     response=page.goto(base+'eightpoint.html',wait_until='load',timeout=9000)
     _require((response.status==200), (name,response.status))
     real_csp=True
    except Exception as exc:
     # Local sandbox administrators may block 127.0.0.1 and file: navigation.
     # Fall back to byte-identical HTML/CSS/JS content only; this never
     # earns production CSP or hosted HTTP parity credit.
     from playwright.sync_api import Error as PlaywrightError
     if not isinstance(exc,PlaywrightError) or 'BLOCKED_BY_ADMINISTRATOR' not in str(exc):raise
     html=(SITE/'eightpoint.html').read_text(encoding='utf-8')
     _require(("script-src 'self'; style-src 'self'" in html), 'run_eight_browser_qa: invariant at source line 55')
     html=html.replace("script-src 'self'; style-src 'self'","script-src 'unsafe-inline'; style-src 'unsafe-inline'")
     html=html.replace('<link rel="stylesheet" href="eightpoint.css">',
           '<style>'+(SITE/'eightpoint.css').read_text(encoding='utf-8')+'</style>')
     html=html.replace('<script src="eightpoint-data.js"></script>',
           '<script>'+(SITE/'eightpoint-data.js').read_text(encoding='utf-8')+'</script>')
     html=html.replace('<script src="eightpoint.js" defer></script>',
           '<script>'+(SITE/'eightpoint.js').read_text(encoding='utf-8')+'</script>')
     page.set_content(html,wait_until='load')
     real_csp=False
     report['evidence_level']='LOCAL_RENDERED_SOURCE_BYTES_CSP_ADJUSTED'
    _require((page.title()=='JADE_CASTE | N+3 eight-point MIP'), 'run_eight_browser_qa: invariant at source line 66')
    _require((page.locator('.axis').count()==8), ('AXES',name,page.locator('.axis').count()))
    _require((page.locator('#repo-body tr[data-repo]').count()==21), 'run_eight_browser_qa: invariant at source line 68')
    _require((page.locator('.event').count()==6), 'run_eight_browser_qa: invariant at source line 69')
    _require((page.locator('.gate').count()==9), 'run_eight_browser_qa: invariant at source line 70')
    _require((page.locator('.wave').count()==5), 'run_eight_browser_qa: invariant at source line 71')
    _require((page.locator('#decision').inner_text()=='OWNER_BLOCKED'), 'run_eight_browser_qa: invariant at source line 72')
    _require((page.locator('#k-repos').inner_text()=='21/21'), 'run_eight_browser_qa: invariant at source line 73')
    _require((page.locator('#k-drift').inner_text()=='4/21'), 'run_eight_browser_qa: invariant at source line 74')
    _require((page.locator('#k-open').inner_text()=='21 OPEN'), 'run_eight_browser_qa: invariant at source line 75')
    _require((not page.evaluate('document.documentElement.scrollWidth>document.documentElement.clientWidth || document.body.scrollWidth>document.body.clientWidth')), (name,'overflow'))
    page.screenshot(path=str(OUT/(name+'.png')),full_page=True)
    page.locator('#axis-filter').fill('J02');_require((page.locator('.axis').count()==1), 'run_eight_browser_qa: invariant at source line 78')
    page.locator('.axis').first.click();_require(('Cohort population' in page.locator('#axis-detail').inner_text()), 'run_eight_browser_qa: invariant at source line 79')
    page.locator('#axis-filter').fill('');_require((page.locator('.axis').count()==8), 'run_eight_browser_qa: invariant at source line 80')
    page.locator('#repo-search').fill('CODEX');_require((page.locator('#repo-body tr[data-repo]').count()==1), 'run_eight_browser_qa: invariant at source line 81')
    page.locator('#reset').click();_require((page.locator('#repo-body tr[data-repo]').count()==21), 'run_eight_browser_qa: invariant at source line 82')
    page.locator('#p-filter').select_option('P0');_require((page.locator('#repo-body tr[data-repo]').count()==5), 'run_eight_browser_qa: invariant at source line 83')
    page.locator('#p-filter').select_option('ALL')
    page.locator('#d-filter').select_option('CHANGED');_require((page.locator('#repo-body tr[data-repo]').count()==4), 'run_eight_browser_qa: invariant at source line 85')
    page.locator('#d-filter').select_option('STABLE');_require((page.locator('#repo-body tr[data-repo]').count()==17), 'run_eight_browser_qa: invariant at source line 86')
    page.locator('#reset').click();_require((page.locator('#repo-body tr[data-repo]').count()==21), 'run_eight_browser_qa: invariant at source line 87')
    page.locator('#repo-body tr[data-repo]').first.locator('td').last.click()
    _require(('GBOGEB/ABACUS' in page.locator('#repo-detail').inner_text()), 'run_eight_browser_qa: invariant at source line 89')
    _require((not errors), (name,errors))
    _require((not external), (name,external))
    report['viewports'][name]={'width':width,'height':height,'status':'PASS','no_console_errors':True,
     'external_requests':0,'horizontal_overflow':False,'sections':8,'repos':21,
     'P0':5,'head_changed':4,'reset':True,'click_details':'PASS',
     'local_real_csp':real_csp,'screenshot':f'qa/nplus3/{name}.png'}
    page.close()
  finally:browser.close()
finally:server.shutdown();server.server_close();thread.join(timeout=3)
(OUT/'receipt.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n',encoding='utf-8',newline="\n")
print(json.dumps({'status':'PASS','viewports':len(report['viewports']),
 'source_sha256':hashlib.sha256((SITE/'eightpoint.html').read_bytes()).hexdigest(),
 'local_real_csp':all(x['local_real_csp'] for x in report['viewports'].values()),'hosted_GitHub_Pages_qualified':False},sort_keys=True))
