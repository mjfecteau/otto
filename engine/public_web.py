"""Bounded public official-source reads. No cookies, account login, or challenge bypass."""
import json,re,urllib.request,urllib.error
from html.parser import HTMLParser
from datetime import datetime,timezone
from urllib.parse import urlsplit
from web_safety import page_problem,clean_url
ALLOWED={'www.whitehouse.gov','whitehouse.gov','www.gov.uk','gov.uk','www.un.org','un.org','developers.openai.com','www.nasa.gov','nasa.gov'}
class Text(HTMLParser):
    def __init__(self):super().__init__();self.skip=0;self.parts=[];self.headings=[];self.heading=None
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style','noscript','svg'):self.skip+=1
        if not self.skip and tag in ('h1','h2','h3'):self.heading=[]
    def handle_endtag(self,tag):
        if tag in ('script','style','noscript','svg'):self.skip=max(0,self.skip-1)
        if tag in ('h1','h2','h3') and self.heading is not None:self.headings.append(' '.join(''.join(self.heading).split()));self.heading=None
        if tag in ('p','div','h1','h2','h3','li','br'):self.parts.append('\n')
    def handle_data(self,data):
        if not self.skip:
            self.parts.append(data)
            if self.heading is not None:self.heading.append(data)
class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        if urlsplit(newurl).scheme!='https' or urlsplit(newurl).hostname not in ALLOWED:raise ValueError('Redirect left the supported official sources.')
        return super().redirect_request(req,fp,code,msg,headers,newurl)
def fetch(args):
    url=args.get('url','');parts=urlsplit(url)
    if parts.scheme!='https' or parts.hostname not in ALLOWED or parts.username or parts.password or parts.port not in (None,443):return {'ok':False,'refused':True,'error':'Use a supported public official HTTPS source. This reader does not access private hosts or signed-in accounts; other sites need the browser tools.'}
    try:
        request=urllib.request.Request(url,headers={'User-Agent':'Otto/1.0 (public reference reader)','Accept':'text/html,text/plain'})
        with urllib.request.build_opener(Redirect()).open(request,timeout=8) as response:
            if response.headers.get_content_type() not in ('text/html','text/plain'):raise ValueError('Source was not a readable HTML/text page.')
            data=response.read(2_000_001)
            if len(data)>2_000_000:raise ValueError('Source exceeds this reader’s size limit.')
            raw=data.decode(response.headers.get_content_charset() or 'utf-8',errors='replace');final=response.url
        parser=Text();parser.feed(raw);text='\n'.join(x.strip() for x in ''.join(parser.parts).splitlines() if x.strip())
        problem=page_problem(final,'',text)
        if problem:return problem
        if len(text)<80:return {'ok':False,'unavailable':True,'url':clean_url(final),'error':'The returned page contained no useful readable evidence.'}
        return {'ok':True,'url':clean_url(final),'content':text[:20000],'headings':parser.headings,'retrieved_at':datetime.now(timezone.utc).isoformat(),'truncated':len(text)>20000}
    except urllib.error.HTTPError as e:return {'ok':False,'blocked':e.code in (401,403,429),'url':clean_url(url),'error':'The public source returned HTTP '+str(e.code)+'. Its requested facts were not verified; do not infer that browsing is unavailable.'}
    except Exception as e:return {'ok':False,'url':clean_url(url),'error':'Official source lookup failed ('+type(e).__name__+'). No current fact was verified. Other authorized lookup tools may still work.'}
def register():
    import tools
    tools.register_dynamic_tool({'type':'function','function':{'name':'fetch_official_page','description':'Read a public official HTTPS source without opening a browser. Supported hosts: whitehouse.gov, gov.uk, un.org, developers.openai.com, nasa.gov (including www). Useful for current officeholders and official information. No login/cookies or challenge bypass. A failed fetch does not mean all real-time access is unavailable.','parameters':{'type':'object','properties':{'url':{'type':'string'}},'required':['url'],'additionalProperties':False}}},fetch,approval=False)

def current_route(task,context=''):
    text=re.sub(r'[?.!]+$','',task.strip().casefold()).strip()
    if re.fullmatch(r'(?:who is|who[’\']s) (?:the )?(?:current )?(?:us|u\.s\.|united states|american) president|(?:who is|who[’\']s) (?:the )?(?:current )?president (?:of (?:the )?united states|of america|of the us)',text):return 'us_president'
    if re.fullmatch(r'(?:the )?(?:united states|us|usa|america)',text) and re.search(r'who (?:is|.s) (?:the )?(?:current )?president',context,re.I):return 'us_president'
    return None

def answer_current(task,context=''):
    if current_route(task,context)!='us_president':return None
    source=fetch({'url':'https://www.whitehouse.gov/administration/'})
    if not source.get('ok'):return 'I tried the official White House source, but could not verify the current officeholder: '+source.get('error','lookup failed')+' Source: https://www.whitehouse.gov/administration/'
    # Parse the live heading; no officeholder name is compiled into Otto.
    names=[re.sub(r'^President\s+','',h,flags=re.I).strip() for h in source.get('headings',[]) if re.match(r'^President\s+',h,re.I)]
    names=list(dict.fromkeys(n for n in names if 2<=len(n.split())<=8 and len(n)<100))
    if len(names)!=1:return 'I retrieved the official White House page but could not unambiguously identify the president from its headings. I won’t guess. Source: '+source['url']
    return 'The current president of the United States is '+names[0]+'. I checked the official White House page just now. Source: '+source['url']
